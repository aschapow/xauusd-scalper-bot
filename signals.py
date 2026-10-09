"""
signals.py - Adaptive Signal-Modelle (Ensemble) für Minuten-Scalping.

Zwei Modelle bewerten jeden Tick mit einem Score 0..1 je Richtung; das aktive
Sitzungsprofil (regime.py) gewichtet sie. Gehandelt wird nur das stärkste
Signal oberhalb der Mindest-Signalstärke - und nur, wenn die Kosten (Spread)
im Verhältnis zur erwarteten Bewegung (ATR) tragbar sind.

1. Breakout/Momentum  (Tag, Trendphasen)
   Auslöser: Ask > Hoch / Bid < Tief des Fensters + Puffer (in ATR)
   Bestätigung: Momentum-Z-Score, Tick-Richtungs-Ungleichgewicht,
                Efficiency Ratio (Trendstärke), EMA-Ausrichtung

2. Mean-Reversion  (Nacht, Seitwärtsphasen)
   Auslöser: Bollinger-Z(M1, 20) <= -Schwelle (Long) / >= +Schwelle (Short)
             bei niedriger Efficiency Ratio (kein Trend)
   Bestätigung: kurzfristige Tick-Umkehr (Momentum dreht), nachlassender
                Verkaufs-/Kaufdruck
   Ziel: zurück Richtung Mittelwert

Spread-Logik ("hohe Spreads in gewisser Art ignorieren"):
   * Nicht der absolute Spread zählt, sondern Spread / Take-Profit-Abstand.
     Nachts ist der Spread hoch - wenn die Volatilität (ATR) entsprechend
     groß ist, wird trotzdem gehandelt.
   * Spread-Spitzen gegenüber dem gleitenden Normal-Niveau (Z-Score) werden
     übersprungen, weil sie meist Sekunden später wieder verschwinden.

Bestätigung (v2, guard.py): Ein Signal wird erst gehandelt, wenn es einige
Sekunden "hält" (signal_holds): Ausbruch = Kurs bleibt außerhalb der alten
Spanne und das Momentum zeigt weiter in die Richtung; Rückkehr = Kurs bleibt
gedehnt, die Umkehr bleibt sichtbar und es geht nicht weiter gegen uns.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from indicators import Features, clip
from regime import Profile


@dataclass
class Plan:
    side: str
    model: str
    score: float
    sl_dist: float
    tp_dist: float
    details: dict = field(default_factory=dict)
    blocked: str = ""

    @property
    def rr(self) -> float:
        """Chance/Risiko-Verhältnis (TP-Abstand / SL-Abstand)."""
        return self.tp_dist / self.sl_dist if self.sl_dist > 0 else 0.0

    @property
    def weighted(self) -> float:
        """Gewichteter Score (Profil-Gewicht x Roh-Score) - Basis für den Mindest-Score."""
        return float(self.details.get("weighted", self.score))


@dataclass
class Scores:
    bo_long: float = 0.0
    bo_short: float = 0.0
    mr_long: float = 0.0
    mr_short: float = 0.0
    regime: str = "-"
    cost: float = 0.0
    blocked: str = ""


class AdaptiveModel:
    def __init__(self, cfg, point: float) -> None:
        self.cfg = cfg
        self.point = point
        self.mr_z = 2.0
        self.last = Scores()

    # --- Einzelmodelle ----------------------------------------------------------
    @staticmethod
    def _breakout(f: Features, side: str) -> float:
        if f.hi is None or f.lo is None or not f.window_warm:
            return 0.0
        rng = f.hi - f.lo
        buf = max(0.05 * f.atr, 0.02)
        if rng < 0.25 * f.atr:
            return 0.0
        sgn = 1.0 if side == "BUY" else -1.0
        if side == "BUY" and f.ask <= f.hi + buf:
            return 0.0
        if side == "SELL" and f.bid >= f.lo - buf:
            return 0.0
        mom = clip(sgn * f.mom_z / 2.5, -1, 1)
        if mom <= 0:
            return 0.0
        flow = clip(sgn * f.imb, -1, 1)
        trend = clip((f.er - 0.25) / 0.40, 0, 1)
        align = 1.0 if sgn * (f.ema_fast - f.ema_slow) > 0 else 0.0
        return clip(0.35 * mom + 0.25 * max(flow, 0) + 0.25 * trend + 0.15 * align, 0, 1)

    def _reversion(self, f: Features, side: str) -> float:
        sgn = 1.0 if side == "BUY" else -1.0
        stretch_z = -sgn * f.bb_z            # BUY: Preis weit UNTER dem Mittel
        if stretch_z < self.mr_z or f.er > 0.45:
            return 0.0
        turn = sgn * f.imb_fast               # kurzfristige Umkehr schon sichtbar?
        if turn < 0.2:
            return 0.0                        # nicht ins fallende Messer greifen
        stretch = clip((stretch_z - self.mr_z) / 1.5, 0, 1)
        calm = clip((0.45 - f.er) / 0.35, 0, 1)
        fading = 1.0 if -sgn * f.mom_z < 1.5 else 0.0   # Gegen-Momentum lässt nach
        return clip(0.30 + 0.25 * stretch + 0.25 * clip(turn, 0, 1) + 0.10 * calm + 0.10 * fading, 0, 1)

    # --- Ensemble -----------------------------------------------------------------
    def evaluate(self, f: Features, prof: Profile) -> Plan | None:
        s = Scores(regime="TREND" if f.er >= 0.45 else "RANGE" if f.er <= 0.30 else "NEUTRAL")
        self.last = s
        if not f.ready:
            # Nach jedem Trade wird das Breakout-Fenster bewusst neu aufgebaut
            s.blocked = "Neues Marktfenster nach Trade" if f.data_ready else "Warm-up"
            return None
        s.bo_long, s.bo_short = self._breakout(f, "BUY"), self._breakout(f, "SELL")
        s.mr_long, s.mr_short = self._reversion(f, "BUY"), self._reversion(f, "SELL")

        cands = [
            ("BUY", "Breakout", s.bo_long * prof.w_breakout, s.bo_long),
            ("SELL", "Breakout", s.bo_short * prof.w_breakout, s.bo_short),
            ("BUY", "Reversion", s.mr_long * prof.w_reversion, s.mr_long),
            ("SELL", "Reversion", s.mr_short * prof.w_reversion, s.mr_short),
        ]
        side, model, weighted, raw = max(cands, key=lambda c: c[2])
        min_score = self.cfg.min_signal_score if self.cfg.min_signal_score is not None else prof.min_score
        if weighted < min_score:
            return None

        # --- Risiko-Abstände aus Volatilität -------------------------------------
        atr = f.atr
        sl = max(prof.sl_atr * atr, 1.5 * f.spread + 5 * self.point)
        if model == "Breakout":
            tp = prof.tp_atr * atr
        else:
            to_mean = abs(f.bb_mean - f.mid)
            tp = clip(0.8 * to_mean, 0.6 * atr, 2.0 * atr)
        tp = max(tp, 0.8 * sl)  # Chance/Risiko nicht schlechter als 0.8

        # --- Kosten-Filter (Spread relativ zur erwarteten Bewegung) ----------------
        max_cost = self.cfg.max_cost_ratio if self.cfg.max_cost_ratio is not None else prof.max_cost
        s.cost = f.spread / tp if tp > 0 else 9.9
        if s.cost > max_cost:
            s.blocked = "Spread/Ziel zu teuer"
            return Plan(side, model, raw, sl, tp, {"cost": s.cost}, blocked=s.blocked)
        if f.spread_z > self.cfg.spread_spike_z:
            s.blocked = "Spread-Spitze"
            return Plan(side, model, raw, sl, tp, {"spread_z": f.spread_z}, blocked=s.blocked)

        return Plan(side, model, raw, sl, tp, {
            "weighted": weighted, "atr": atr, "er": f.er, "mom_z": f.mom_z, "imb": f.imb,
            "bb_z": f.bb_z, "cost": s.cost, "spread_z": f.spread_z,
            # gebrochene Marke (Ausbruch) bzw. Referenzkurs - für die Bestätigung im TradeGovernor
            "level": (f.hi if side == "BUY" else f.lo) if model == "Breakout" else None,
            "ref": f.bid if side == "BUY" else f.ask,
        })

    def min_score(self, prof: Profile) -> float:
        """Mindest-Score ohne Vorsichts-Aufschlag (MIN_SIGNAL_SCORE oder Profilwert)."""
        return self.cfg.min_signal_score if self.cfg.min_signal_score is not None else prof.min_score


def signal_holds(f: Features, side: str, model: str, level: float | None, ref: float | None,
                 sl_dist: float, spike_z: float = 3.0, mr_z: float = 2.0) -> bool:
    """Ist ein Signal-Kandidat auf diesem Tick noch gültig (für die Bestätigungszeit)?

    Breakout:  Kurs bleibt jenseits der gebrochenen Marke (BUY: Ask > altes Hoch,
               SELL: Bid < altes Tief) und das Momentum zeigt weiter in die Richtung.
    Reversion: Kurs bleibt gedehnt (|Bollinger-Z| >= 75 % der Einstiegsschwelle),
               die kurzfristige Umkehr bleibt sichtbar und der Kurs ist seit dem
               Signal nicht um mehr als einen halben Stop-Abstand weiter gegen uns gelaufen.
    Immer: Indikatoren bereit, keine Spread-Spitze."""
    if not f.data_ready or f.spread_z > spike_z:
        return False
    sgn = 1.0 if side == "BUY" else -1.0
    if model == "Breakout":
        if level is None:
            return False
        beyond = f.ask > level if side == "BUY" else f.bid < level
        return beyond and sgn * f.mom_z > 0
    if model == "Reversion":
        stretched = -sgn * f.bb_z >= 0.75 * mr_z
        turning = sgn * f.imb_fast > 0
        price = f.bid if side == "BUY" else f.ask
        not_worse = True if ref is None else sgn * (price - ref) > -0.5 * sl_dist
        return stretched and turning and not_worse
    return False
