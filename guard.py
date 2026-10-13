from __future__ import annotations

# guard.py - TradeGovernor: "nur handeln, wenn es wirklich passt".
#
# Reine Entscheidungslogik ohne Netzwerk und ohne versteckte Uhr: Jede Methode
# bekommt die Zeit als Parameter (`now` = Unix-Sekunden). Dadurch nutzt der
# Offline-Vergleich (backtest.py) exakt denselben Code wie der Live-Bot.
#
# Was der Governor prüft (Reihenfolge in review()):
#
#   1. Signal-Qualität     Mindest-Score (Profil + Aufschlag der Vorsichtsstufe),
#                          Chance/Risiko (TP/SL >= MIN_RR, TP wird nie künstlich gestreckt),
#                          Trendfilter M15 (bzw. M5+M15): Ausbruch nur mit dem Trend,
#                          Rückkehr-zum-Mittelwert nie gegen einen klaren M15-Trend.
#   2. Bestätigung         Der Kandidat (Seite + Modell) muss CONFIRM_SEC lang auf jedem
#                          Tick gültig bleiben (signals.signal_holds) - sonst verfällt er.
#                          Ein bestätigter Kandidat verfällt nach CONFIRM_SEC + 15 s, damit
#                          nie ein altes Signal nachträglich gehandelt wird.
#   3. Schattenhandel      Jedes bestätigte Signal wird virtuell mit seinem SL/TP verfolgt
#                          (max. 1 offener Schattentrade je Modell). Ergebnis in R:
#                          TP = +TP/SL, SL = -1 (bei Kurslücke schlechter, max. -2),
#                          Zeitablauf (Profil-Zeit-Stopp bzw. 20 min) = aktueller Stand in R
#                          (begrenzt auf -1..+TP/SL). Hinweis: Die Spezifikation nennt für den
#                          Zeitablauf "0"; der aktuelle Stand ist ehrlicher, weil auch der
#                          Live-Zeit-Stopp zum Marktkurs schließt.
#   4. Betriebsregeln      News-STOPP, Schluss für den Tag nach Verlustserie, Pause nach
#                          Verlustserie, Abkühlphase nach Verlust, max. Trades pro Stunde
#                          (gleitend 60 min) und pro Kalendertag, bei News-VORSICHT: Score
#                          +0,10 und keine Trades gegen eine deutliche News-Tendenz (|bias| >= 0,5).
#   5. Qualitätskontrolle  Ein Modell wird erst live gehandelt, wenn >= SHADOW_MIN_SAMPLES
#                          Schatten-Ergebnisse vorliegen UND Ø R der letzten 20 > 0,05 UND
#                          Trefferquote der letzten 20 >= 1/(1+CRV) + 0,05.
#
# v3 – mehrere Methoden (signals.ALL_MODELS), jede mit eigenem Schatten-Gate:
#   * Trendfilter je Methode: Trendfolge (Breakout, Pullback, Trend-Dip, Inside-Bar) nur mit dem
#     Trend (M15 bzw. M5+M15), alle übrigen (signals.NOT_AGAINST_M15: Reversion, Range, Sweep,
#     Squeeze, Sitzungs-Mittel, NY-Eröffnung, Marken-Abpraller, RSI-Divergenz) nie gegen einen
#     klaren M15-Trend, News-Methoden ohne Trendfilter (die Nachricht bestimmt die Richtung).
#   * News-STOPP: Im Fenster NACH einer wichtigen Veröffentlichung (nur Bedingungen
#     "calendar_post"/"headline_burst"/"headline_severe") dürfen News-Momentum (bis 20 Min)
#     und News-Fade (bis 15 Min) trotzdem handeln, wenn NEWS_TRADING an ist – mit halbem
#     News-Faktor wie bei VORSICHT. Vor einem Termin ("calendar_pre") handelt niemand.
#   * Setups mit setup_id (Range-Ausbruch je Tag+Richtung, News je Veröffentlichung) werden
#     nur einmal genutzt (Schatten- ODER Live-Trade); im Zustand gespeichert.
#   * Einsatz (auto_risk_pct): Grund = Sitzungs-Einsatz. Mit AUTO_RISK und nachgewiesener
#     Stärke (Schatten-Gate mit mind. max(SHADOW_MIN_SAMPLES, 10) Ergebnissen bestanden):
#     halbes Kelly aus den letzten 30 Schatten-Ergebnissen (Trefferquote Laplace-geglättet,
#     b = Ø Gewinn-R / Ø Verlust-R), skaliert mit dem Signal-Score (voll ab Mindest-Score + 0,2),
#     nie unter dem Grund-Einsatz und nie über max(Grund, AUTO_RISK_MAX_PCT). Schatten-Ergebnisse
#     sind eine Messung der Vergangenheit – keine Garantie.
#
# v5 – Lernen aus Erfahrung (learner.py, optional): Jedes bestätigte Signal wird – wie ein
#   Schattentrade – als "Erfahrung" mitverfolgt (inkl. einer Reihe alternativer SL/TP-Varianten).
#   Gelerntes wirkt erst NACH dem Schattentrade und nur auf den Live-Handel: Sperre in Lagen, in denen
#   eine Methode nachweislich verliert, kleiner Score-Zu-/Abschlag, angepasste SL/TP-Faktoren (nur wenn
#   das CRV weiter MIN_RR erfüllt). So sammelt der Bot auch in gesperrten Lagen weiter Erfahrung, kann
#   eine Sperre also wieder aufheben. Der Auto-Einsatz rechnet weiter mit dem UNVERÄNDERTEN Score.
#   Lern-Fehler stoppen nie den Handel (werden abgefangen).
#
# Manuelle Trades zählen nicht für die Frequenz und nicht für die Verlustserie.
# Zustand (Trades heute, Verlustserie, Pausen) wird optional in einer kleinen
# JSON-Datei gespeichert, damit ein Neustart die Bremsen nicht aushebelt.
#
# API (Präzisierung der Spezifikation):
#     gov = TradeGovernor(cfg, data_path=Path("logs/shadow.jsonl"), state_path=Path("logs/guard_state.json"))
#     gov.on_bar_data(rates_m1)                      # Trend vorbefüllen (M1-Zeilen time,o,h,l,c,...)
#     gov.on_tick(now, bid, ask, t_ms)               # Schattentrades + Trend (t_ms = Server-Zeit)
#     d = gov.review(plan_or_None, f, prof, news, now)   # Decision; d.plan = zu handelnder Plan
#     d = gov.review_classic(side, news, now)        # klassischer Modus: nur Frequenz/Serie/News
#     gov.on_trade_opened(now, manual=False)
#     gov.on_trade_closed(now, profit, r_multiple, manual=False)
#     gov.snapshot(now) -> dict                      # für den "guard"-Snapshot

import json
import math
import os
from collections import deque
from dataclasses import dataclass, replace
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from indicators import TrendTracker
from signals import (ALL_MODELS, FADE_BIAS_BLOCK, FADE_WINDOW_MIN, MODEL_LABELS, NEWS_FADE, NEWS_MODELS,
                     NEWS_MOMENTUM, NEWS_WINDOW_MIN, NOT_AGAINST_M15, MarketContext, methods_from_cfg, release_of,
                     signal_holds)

CAUTION_LEVELS = ("normal", "vorsichtig", "sehr_vorsichtig")
CAUTION_LABELS = {"normal": "Normal", "vorsichtig": "Vorsichtig", "sehr_vorsichtig": "Sehr vorsichtig"}

# Standardwerte je Vorsichtsstufe (Spezifikation v2, Abschnitt 2)
PRESETS: Dict[str, Dict[str, Any]] = {
    "normal": {
        "min_score_bonus": 0.00, "max_trades_per_hour": 4, "max_trades_per_day": 15, "confirm_sec": 2.0,
        "min_rr": 1.2, "cooldown_after_loss_min": 5.0, "loss_streak_pause": 3, "loss_pause_min": 30.0,
        "trend_frames": (15,), "shadow_min_samples": 0, "day_stop_streak": 3, "flat_breakout_ok": True,
    },
    "vorsichtig": {
        "min_score_bonus": 0.10, "max_trades_per_hour": 2, "max_trades_per_day": 8, "confirm_sec": 3.0,
        "min_rr": 1.5, "cooldown_after_loss_min": 15.0, "loss_streak_pause": 2, "loss_pause_min": 60.0,
        "trend_frames": (15,), "shadow_min_samples": 8, "day_stop_streak": 3, "flat_breakout_ok": False,
    },
    "sehr_vorsichtig": {
        "min_score_bonus": 0.15, "max_trades_per_hour": 1, "max_trades_per_day": 4, "confirm_sec": 5.0,
        "min_rr": 2.0, "cooldown_after_loss_min": 30.0, "loss_streak_pause": 2, "loss_pause_min": 120.0,
        "trend_frames": (5, 15), "shadow_min_samples": 12, "day_stop_streak": 2, "flat_breakout_ok": False,
    },
}

NEWS_SCORE_BONUS = 0.10      # Aufschlag auf den Mindest-Score bei News-VORSICHT
NEWS_BIAS_BLOCK = 0.5        # bei VORSICHT: keine Trades gegen |bias| >= 0.5
SHADOW_WINDOW = 20           # Ø R / Trefferquote über die letzten N Schatten-Ergebnisse
SHADOW_MIN_EXPECTANCY = 0.05
SHADOW_WINRATE_MARGIN = 0.05
SHADOW_KEEP = 200            # so viele Ergebnisse werden JE MODELL gespeichert (seltene News-Methoden
                             # werden so nicht von häufigen Methoden aus dem Speicher verdrängt)
SHADOW_DEFAULT_TIMEOUT_MIN = 20.0
CAND_MAX_GAP_SEC = 10.0      # länger kein Tick -> Kandidat verfällt
CAND_MAX_EXTRA_SEC = 15.0    # bestätigter Kandidat verfällt nach CONFIRM_SEC + 15 s
MODELS = ALL_MODELS
NEWS_EXEMPT_STOP_KINDS = frozenset(("calendar_post", "headline_burst", "headline_severe"))
USED_KEEP_SEC = 3 * 86400.0  # genutzte Setups so lange merken
AUTO_RISK_WINDOW = 30        # Kelly aus den letzten 30 Schatten-Ergebnissen
AUTO_RISK_MIN_SAMPLES = 10   # mindestens so viele Ergebnisse (bzw. SHADOW_MIN_SAMPLES, falls größer)
AUTO_RISK_SCORE_SPAN = 0.2   # volle Kelly-Größe ab Mindest-Score + 0,2
TREND_DE = {"UP": "aufwärts", "DOWN": "abwärts", "FLAT": "seitwärts"}


def _de_num(x: float, digits: int = 2) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


def de_pct(x: float) -> str:
    """Prozentwert deutsch, ohne überflüssige Nullen (3,2 / 1 / 0,25)."""
    v = round(float(x), 2 if abs(x) < 1 else 1)
    return f"{v:g}".replace(".", ",")


def _de_pair(a: float, b: float) -> Tuple[str, str]:
    """Zwei Zahlen so genau formatieren, dass ein Unterschied sichtbar bleibt (nie "0,65 < 0,65")."""
    for d in (2, 3, 4):
        if round(a, d) != round(b, d):
            return _de_num(a, d), _de_num(b, d)
    return _de_num(a, 4), _de_num(b, 4)


# =============================================================================
#  Parameter
# =============================================================================
@dataclass(frozen=True)
class GuardParams:
    level: str
    min_score_bonus: float
    max_trades_per_hour: int
    max_trades_per_day: int
    confirm_sec: float
    min_rr: float
    cooldown_after_loss_min: float
    loss_streak_pause: int
    loss_pause_min: float
    trend_filter: bool
    trend_frames: Tuple[int, ...]
    shadow_quality: bool
    shadow_min_samples: int
    day_stop_streak: int
    flat_breakout_ok: bool

    @property
    def label(self) -> str:
        return CAUTION_LABELS.get(self.level, self.level)


def resolve_params(cfg: Any) -> GuardParams:
    """Vorsichtsstufe + einzelne Overrides (None/fehlend = "Auto (Stufe)")."""
    level = str(getattr(cfg, "caution_level", "vorsichtig") or "vorsichtig").lower()
    if level not in PRESETS:
        level = "vorsichtig"
    pre = PRESETS[level]

    def pick(name: str, conv: Any) -> Any:
        v = getattr(cfg, name, None)
        return conv(pre[name]) if v is None else conv(v)

    return GuardParams(
        level=level,
        min_score_bonus=pick("min_score_bonus", float),
        max_trades_per_hour=pick("max_trades_per_hour", int),
        max_trades_per_day=pick("max_trades_per_day", int),
        confirm_sec=pick("confirm_sec", float),
        min_rr=pick("min_rr", float),
        cooldown_after_loss_min=pick("cooldown_after_loss_min", float),
        loss_streak_pause=pick("loss_streak_pause", int),
        loss_pause_min=pick("loss_pause_min", float),
        trend_filter=bool(getattr(cfg, "trend_filter", True)),
        trend_frames=tuple(pre["trend_frames"]),
        shadow_quality=bool(getattr(cfg, "shadow_quality", True)),
        shadow_min_samples=pick("shadow_min_samples", int),
        day_stop_streak=int(pre["day_stop_streak"]),
        flat_breakout_ok=bool(pre["flat_breakout_ok"]),
    )


# =============================================================================
#  Positionsgröße nach Risiko
# =============================================================================
def floor_volume(volume: float, volume_step: float, volume_max: float = 1e9) -> float:
    """Auf volume_step ABrunden (nie aufrunden), auf volume_max begrenzen."""
    if volume <= 0 or volume_step <= 0:
        return 0.0
    steps = math.floor(volume / volume_step + 1e-9)
    vol = min(steps * volume_step, volume_max)
    decimals = max(0, -int(math.floor(math.log10(volume_step)))) if volume_step < 1 else 0
    return round(vol, decimals)


def risk_lot(equity: float, risk_pct: float, risk_mult: float, sl_dist: float, spread: float,
             value_per_unit: float, volume_min: float, volume_step: float, volume_max: float = 100.0) -> float:
    """Lot-Größe, bei der ein Stop-Loss (inkl. Spread) höchstens risk_pct % des Eigenkapitals
    (x risk_mult) kostet:  equity * pct/100 * mult / ((sl + spread) * Wert pro 1.00 je Lot).

    Abgerundet auf volume_step. Liegt das Ergebnis unter volume_min -> 0.0 (kein Trade;
    es wird NIE auf die Mindestgröße aufgerundet)."""
    budget = float(equity) * float(risk_pct) / 100.0 * max(float(risk_mult), 0.0)
    per_lot = (max(float(sl_dist), 0.0) + max(float(spread), 0.0)) * float(value_per_unit)
    if budget <= 0 or per_lot <= 0:
        return 0.0
    vol = floor_volume(budget / per_lot, volume_step, volume_max)
    if vol < volume_min - 1e-12:
        return 0.0
    return vol


# =============================================================================
#  Auto-Einsatz (halbes Kelly aus dem Schattenhandel)
# =============================================================================
def kelly_fraction(p: float, b: float) -> float:
    """Kelly-Anteil f* = p - (1-p)/b  (p = Trefferquote, b = Ø Gewinn-R / Ø Verlust-R).
    b unendlich (keine Verluste) -> p; b <= 0 -> -1 (kein Einsatz)."""
    if b <= 0:
        return -1.0
    if math.isinf(b):
        return float(p)
    return float(p) - (1.0 - float(p)) / float(b)


def auto_risk_pct(base_pct: float, r_values: List[float], live: bool, min_samples: int,
                  score: Optional[float] = None, min_score: Optional[float] = None, enabled: bool = True,
                  max_pct: float = 5.0) -> Tuple[float, str, Dict[str, Any]]:
    """Effektiver Einsatz je Trade in % (rein, zeitlos).

    base_pct: Sitzungs-Einsatz; r_values: Schatten-Ergebnisse des Modells in R (alt -> neu);
    live: Modell hat das Schatten-Gate mit min_samples bestanden. Rückgabe (Prozent, deutscher Grund, Details).
    effektiv = clamp(max(base, f_scaled), base, max(base, max_pct)) mit
    f = max(0, Kelly/2) x 100 und f_scaled = f x clip((score - min_score) / 0.2, 0, 1)."""
    base = float(base_pct)
    cap = max(base, float(max_pct))
    need = max(int(min_samples), AUTO_RISK_MIN_SAMPLES)
    n = len(r_values)
    info: Dict[str, Any] = {"n": n, "need": need, "p": None, "b": None, "kelly": None, "half_pct": None,
                            "scale": None, "cap": cap}
    if not enabled:
        return base, f"Einsatz {de_pct(base)} % (Auto-Einsatz aus)", info
    if n < need:
        return base, f"Einsatz {de_pct(base)} % (Grund-Einsatz – erst {n}/{need} Schatten-Ergebnisse)", info
    if not live:
        return base, f"Einsatz {de_pct(base)} % (Grund-Einsatz – Modell im Schattenhandel nicht stark genug)", info
    last = [float(r) for r in r_values[-AUTO_RISK_WINDOW:]]
    wins = [r for r in last if r > 0]
    losses = [-r for r in last if r < 0]
    p = (len(wins) + 1.0) / (len(last) + 2.0)                 # Laplace-geglättet
    if not wins:
        b = 0.0
    elif not losses:
        b = math.inf
    else:
        b = (sum(wins) / len(wins)) / (sum(losses) / len(losses))
    k = kelly_fraction(p, b)
    half = max(0.0, k / 2.0) * 100.0
    scale = 1.0
    if score is not None and min_score is not None:
        scale = clip01((float(score) - float(min_score)) / AUTO_RISK_SCORE_SPAN)
    scaled = half * scale
    eff = min(max(base, scaled), cap)
    eff = round(eff, 2)
    info.update(p=p, b=b, kelly=k, half_pct=half, scale=scale, scaled_pct=scaled)
    wr = 100.0 * len(wins) / len(last)
    if eff > base + 1e-9:
        txt = f"Einsatz {de_pct(eff)} % (Kelly ½ aus {len(last)} Schatten-Trades, {wr:.0f} % Treffer"
        if scaled > cap + 1e-9:
            txt += f", gedeckelt auf {de_pct(cap)} %"
        elif scale < 0.999:
            txt += f", Signal-Score {scale * 100:.0f} %"
        return eff, txt + ")", info
    return base, (f"Einsatz {de_pct(base)} % (Kelly ½ = {de_pct(scaled)} % aus {len(last)} Schatten-Trades – "
                  f"nicht über dem Grund-Einsatz)"), info


def clip01(x: float) -> float:
    return 0.0 if x < 0 else 1.0 if x > 1 else float(x)


# =============================================================================
#  Entscheidung
# =============================================================================
@dataclass
class Decision:
    allow: bool
    reason: str = ""            # deutsch, kurz (für Log / "letzte Entscheidung")
    risk_mult: float = 1.0      # Faktor auf das Risiko pro Trade (News-VORSICHT = 0.5)
    min_score: float = 0.0      # effektiver Mindest-Score (Profil + Aufschlag [+ News])
    key: str = ""               # feste Kategorie (Statistik "Verworfen"); "" = nichts zu melden
    plan: Any = None            # bei allow: der zu handelnde Plan (bestätigter Kandidat)
    pending: bool = False       # Kandidat wartet noch auf Bestätigung (kein Fehler)


@dataclass
class _Candidate:
    side: str
    model: str
    plan: Any
    t0: float
    last: float
    level: Optional[float]
    ref: Optional[float]
    timeout_sec: float
    session: str = ""
    obs: int = 1
    advice: Any = None            # v5: Lern-Empfehlung (einmal je Kandidat berechnet)
    learned: bool = False         # Erfahrung für diesen Kandidaten schon angelegt


# =============================================================================
#  Schattenhandel
# =============================================================================
@dataclass
class ShadowTrade:
    model: str
    side: str
    entry: float
    sl_dist: float
    tp_dist: float
    opened: float
    timeout_sec: float
    session: str = ""

    @property
    def rr(self) -> float:
        return self.tp_dist / self.sl_dist if self.sl_dist > 0 else 0.0


class ShadowBook:
    """Virtuelle Trades je Modell + gespeicherte Ergebnisse (JSON Lines, letzte 200)."""

    def __init__(self, path: Optional[Path] = None, keep: int = SHADOW_KEEP) -> None:
        self.path = Path(path) if path is not None else None
        self.keep = keep
        # alle Modelle zusammen, alt -> neu; je Modell höchstens `keep` Ergebnisse (siehe _trim)
        self.records: Deque[Dict[str, Any]] = deque()
        self.open: Dict[str, ShadowTrade] = {}
        self._lines = 0
        self.load()

    # --- Persistenz -----------------------------------------------------------
    def load(self) -> None:
        if self.path is None or not self.path.exists():
            return
        try:
            with self.path.open("r", encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    self._lines += 1
                    try:
                        rec = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(rec, dict) and rec.get("model") in MODELS and \
                            isinstance(rec.get("r"), (int, float)) and math.isfinite(float(rec["r"])):
                        self.records.append(rec)
        except OSError:
            pass
        self._trim()

    def _trim(self) -> None:
        """Je Modell nur die letzten `keep` Ergebnisse behalten (Reihenfolge bleibt erhalten)."""
        counts: Dict[str, int] = {}
        for r in self.records:
            counts[r["model"]] = counts.get(r["model"], 0) + 1
        if all(n <= self.keep for n in counts.values()):
            return
        drop = {m: n - self.keep for m, n in counts.items() if n > self.keep}
        kept: Deque[Dict[str, Any]] = deque()
        for r in self.records:
            m = r["model"]
            if drop.get(m, 0) > 0:
                drop[m] -= 1
                continue
            kept.append(r)
        self.records = kept

    def _append(self, rec: Dict[str, Any]) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self._lines >= 2 * max(self.keep, len(self.records)):
                tmp = self.path.with_name(self.path.name + ".tmp")
                with tmp.open("w", encoding="utf-8") as fh:
                    for r in self.records:
                        fh.write(json.dumps(r, separators=(",", ":")) + "\n")
                os.replace(str(tmp), str(self.path))
                self._lines = len(self.records)
            else:
                with self.path.open("a", encoding="utf-8") as fh:
                    fh.write(json.dumps(rec, separators=(",", ":")) + "\n")
                self._lines += 1
        except OSError:
            pass  # Schatten-Statistik ist nie wichtiger als der Handel

    # --- Schattentrades -------------------------------------------------------
    def has_open(self, model: str) -> bool:
        return model in self.open

    def open_trade(self, model: str, side: str, entry: float, sl_dist: float, tp_dist: float,
                   now: float, timeout_sec: float, session: str = "") -> bool:
        if model in self.open or sl_dist <= 0 or tp_dist <= 0:
            return False
        self.open[model] = ShadowTrade(model, side, entry, sl_dist, tp_dist, now, timeout_sec, session)
        return True

    def on_tick(self, now: float, bid: float, ask: float, continuous: bool = False) -> List[Dict[str, Any]]:
        """continuous=True: Kurs lief seit dem letzten Tick lückenlos (künstliche Backtest-Ticks
        innerhalb einer Kerze) -> SL wird genau auf dem SL-Kurs gefüllt (-1 R). Live (echte Ticks)
        zählt der tatsächliche Kurs, bei einer Kurslücke also schlechter als -1 R (max. -2 R)."""
        if not self.open:
            return []
        done = []
        for model, st in list(self.open.items()):
            is_buy = st.side == "BUY"
            price = bid if is_buy else ask           # Ausstieg zur Gegenseite
            move = (price - st.entry) if is_buy else (st.entry - price)
            r = move / st.sl_dist
            outcome = None
            if move <= -st.sl_dist:
                outcome, r = "SL", (-1.0 if continuous else max(r, -2.0))   # Kurslücke: schlechter als -1R
            elif move >= st.tp_dist:
                outcome, r = "TP", st.rr              # TP ohne positive Kursverbesserung
            elif now - st.opened >= st.timeout_sec:
                outcome, r = "Zeit", max(-1.0, min(st.rr, r))
            if outcome is None:
                continue
            del self.open[model]
            rec = {"ts": round(now, 3), "opened": round(st.opened, 3), "model": model, "side": st.side,
                   "r": round(r, 4), "rr": round(st.rr, 4), "exit": outcome, "session": st.session}
            self.records.append(rec)
            self._trim()
            self._append(rec)
            done.append(rec)
        return done

    # --- Auswertung --------------------------------------------------------------
    def stats(self, model: str, window: int = SHADOW_WINDOW) -> Dict[str, Any]:
        recs = [r for r in self.records if r.get("model") == model]
        last = recs[-window:]
        n = len(recs)
        if not last:
            return {"n": n, "winrate": None, "expectancy_r": None, "rr": None, "window": 0}
        wins = sum(1 for r in last if float(r["r"]) > 0)
        rr_vals = [float(r.get("rr") or 0.0) for r in last if float(r.get("rr") or 0.0) > 0]
        return {"n": n, "winrate": wins / len(last), "expectancy_r": sum(float(r["r"]) for r in last) / len(last),
                "rr": (sum(rr_vals) / len(rr_vals)) if rr_vals else None, "window": len(last)}

    def gate(self, model: str, min_samples: int) -> Tuple[bool, str]:
        """(live erlaubt?, deutscher Status-Text)."""
        st = self.stats(model)
        if min_samples <= 0:
            return True, "freigegeben (Qualitätskontrolle aus)"
        if st["n"] < min_samples:
            return False, f"lernt noch ({st['n']}/{min_samples})"
        exp, wr, rr = st["expectancy_r"] or 0.0, st["winrate"] or 0.0, st["rr"] or 1.0
        need_wr = 1.0 / (1.0 + rr) + SHADOW_WINRATE_MARGIN
        if exp <= SHADOW_MIN_EXPECTANCY:
            return False, f"gesperrt: Ø {_de_num(exp)} R zu schwach (letzte {st['window']})"
        if wr < need_wr:
            return False, (f"gesperrt: Trefferquote {wr * 100:.0f} % < {need_wr * 100:.0f} % "
                           f"(letzte {st['window']})")
        return True, f"freigegeben (Ø {_de_num(exp)} R, {wr * 100:.0f} % Treffer)"


# =============================================================================
#  TradeGovernor
# =============================================================================
class TradeGovernor:
    def __init__(self, cfg: Any, data_path: Optional[Path] = None, state_path: Optional[Path] = None,
                 tz: Any = None, learn_path: Optional[Path] = None, learning: bool = True) -> None:
        self.cfg = cfg
        self.params = resolve_params(cfg)
        self.tz = tz                      # None = Ortszeit des Rechners (wie das Tagesverlust-Limit)
        self.trend = TrendTracker(frames=(5, 15))
        self.shadow = ShadowBook(data_path)
        self.state_path = Path(state_path) if state_path is not None else None
        self._opened: Deque[Tuple[float, str]] = deque(maxlen=1000)   # (Zeit, Tag) automatischer Einstiege
        self.loss_streak = 0
        self.blocked_until = 0.0
        self.block_reason = ""
        self.block_key = ""
        self.day_stopped: Optional[str] = None   # Tag (ISO), an dem nach der Verlustserie Schluss ist
        self._day: Optional[str] = None
        self._cand: Optional[_Candidate] = None
        self.last_decision = ""
        self.last_decision_ts = 0.0
        self.shadow_done: List[Dict[str, Any]] = []   # zuletzt abgeschlossene Schattentrades (für Logs)
        self._used: Dict[str, float] = {}             # genutzte Setups (setup_id -> Zeit)
        self.method_status: Dict[str, Dict[str, Any]] = {}   # vom Modell (signals.AdaptiveModel.status)
        self.last_risk_pct: Optional[float] = None
        self.last_risk_reason = ""
        self.last_risk_base: Optional[float] = None    # Sitzungs-Einsatz, mit dem last_risk_pct gerechnet wurde
        self._news_seen: Any = None                   # letzte News-Bewertung (für den Methoden-Status)
        self.learn_done: List[Dict[str, Any]] = []    # zuletzt abgeschlossene Erfahrungen (für Logs)
        self._learn_err_logged = False
        self._learn_err_count = 0                     # aufeinanderfolgende Lern-Fehler (Sicherung)
        self._learn_err_t = 0.0
        self.learner_suspended = False
        self.learning_error = ""
        self.learn_extra: Dict[str, Any] = {}         # von der Engine je Tick (exec_slip, close_at, lot_steps)
        self.learner: Any = None
        if learning:
            try:
                from learner import Learner
                self.learner = Learner(learn_path,
                                       enabled=lambda: bool(getattr(self.cfg, "learning_enabled", True)),
                                       adjust_sltp=lambda: bool(getattr(self.cfg, "learning_sltp", True)))
            except Exception as exc:  # pragma: no cover - Lernen ist optional
                self.learner = None
                self._learn_error("Lernmodul nicht verfügbar", exc)
        self._load_state()

    # --- Zeit-Helfer ----------------------------------------------------------------
    def day_key(self, now: float) -> str:
        dt = datetime.fromtimestamp(now, self.tz) if self.tz is not None else datetime.fromtimestamp(now)
        return dt.date().isoformat()

    def _next_midnight(self, now: float) -> float:
        dt = datetime.fromtimestamp(now, self.tz) if self.tz is not None else datetime.fromtimestamp(now)
        nxt = datetime.combine(dt.date() + timedelta(days=1), datetime.min.time())
        if self.tz is not None:
            nxt = nxt.replace(tzinfo=self.tz)
        return nxt.timestamp()

    def _roll(self, now: float) -> None:
        day = self.day_key(now)
        if self._day is None:
            self._day = day
            return
        if day != self._day:
            self._day = day
            if self.loss_streak or self.day_stopped:
                self.loss_streak = 0
                self.day_stopped = None
                self._save_state()

    def _iso(self, t: float) -> str:
        dt = datetime.fromtimestamp(t, self.tz) if self.tz is not None else datetime.fromtimestamp(t).astimezone()
        return dt.isoformat(timespec="seconds")

    def _hhmm(self, t: float) -> str:
        dt = datetime.fromtimestamp(t, self.tz) if self.tz is not None else datetime.fromtimestamp(t)
        return dt.strftime("%H:%M")

    # --- Daten ---------------------------------------------------------------------
    def on_bar_data(self, rates: Any) -> int:
        """Trend mit M1-Kerzen (time, open, high, low, close, ...) alt -> neu vorbefüllen."""
        try:
            return self.trend.seed(rates or [])
        except Exception:
            return 0

    def on_tick(self, now: float, bid: float, ask: float, t_ms: Optional[int] = None,
                continuous: bool = False) -> List[Dict[str, Any]]:
        """Pro Tick: Trend fortschreiben (Server-Zeit t_ms) und Schattentrades auswerten.
        continuous: siehe ShadowBook.on_tick (nur für künstliche Backtest-Ticks)."""
        self.trend.update(int(t_ms if t_ms is not None else now * 1000), (bid + ask) / 2.0)
        done = self.shadow.on_tick(now, bid, ask, continuous=continuous)
        if done:
            self.shadow_done.extend(done)
            del self.shadow_done[:-20]
        if self._learner_ok():
            try:
                fin = self.learner.on_tick(now, bid, ask, continuous=continuous)
                if fin:
                    self.learn_done.extend(fin)
                    del self.learn_done[:-20]
                self._learn_err_count = 0
            except Exception as exc:  # pragma: no cover - Lernen darf den Handel nie stören
                self._learn_error("Lernen (Tick) fehlgeschlagen", exc)
        return done

    # --- Lernen (v5) -------------------------------------------------------------------
    def _learn_error(self, text: str, exc: Exception) -> None:
        """Lern-Fehler zählen; nach 20 Fehlern in Folge pausiert das Lernen (Handel läuft weiter)."""
        import logging
        import time as _time
        self._learn_err_count += 1
        if self._learn_err_count >= 20 and not self.learner_suspended:
            self.learner_suspended = True
            self.learning_error = "Lernen pausiert wegen eines internen Fehlers – Handel läuft normal weiter"
        mono = _time.monotonic()
        if not self._learn_err_logged or mono - self._learn_err_t > 3600.0:
            self._learn_err_logged = True
            self._learn_err_t = mono
            logging.getLogger("guard").warning("%s: %r", text, exc)

    def _learner_ok(self) -> bool:
        return self.learner is not None and not self.learner_suspended

    def learning_on(self) -> bool:
        return self._learner_ok() and bool(getattr(self.cfg, "learning_enabled", True))

    def _learn_ctx_extra(self, c: "_Candidate", f: Any, base_min: float) -> Dict[str, Any]:
        """Zusatz-Kontext für den Lerner (Verwaltung wie live, Einstellungen, Spread)."""
        cfg = self.cfg
        extra: Dict[str, Any] = dict(self.learn_extra or {})
        extra.update(
            mgmt={"be_on": bool(getattr(cfg, "breakeven_enabled", True)),
                  "trail_on": bool(getattr(cfg, "trailing_enabled", True)),
                  "ts_on": bool(getattr(cfg, "time_stop_enabled", True))},
            min_rr=self.params.min_rr, caution=self.params.level,
            lot_mode=str(getattr(cfg, "lot_mode", "risk") or "risk"), base_min=base_min)
        if f is not None:
            try:
                extra["spread"] = max(0.0, float(f.ask) - float(f.bid))
            except (TypeError, ValueError, AttributeError):
                pass
        return extra

    def _learn_signal(self, c: "_Candidate", f: Any, news: Any, now: float, open_exp: bool = True,
                      base_min: float = 0.0) -> None:
        """Einmal je bestätigtem Kandidaten: Kontext + Empfehlung berechnen und – wenn auch ein
        Schattentrade geöffnet wurde (bzw. ohne Schattenhandel) – die Erfahrung anlegen."""
        if not self._learner_ok() or c.learned:
            return
        c.learned = True
        plan = c.plan
        try:
            lvl = str(getattr(news, "level", "NORMAL") or "NORMAL").upper() if news is not None else "NORMAL"
            ctx = self.learner.context_of(plan, f, self.trend.states(), lvl, c.session, now)
            ctx.update(self._learn_ctx_extra(c, f, base_min))
            c.advice = self.learner.advise(c.model, c.side, ctx)
            if f is not None and open_exp:
                entry = f.ask if c.side == "BUY" else f.bid
                self.learner.on_signal(c.model, c.side, entry, plan.sl_dist, plan.tp_dist, plan.sl_dist,
                                       plan.tp_dist, ctx, now, c.timeout_sec, applied=c.advice)
            self._learn_err_count = 0
        except Exception as exc:  # pragma: no cover
            c.advice = None
            self._learn_error("Lernen (Signal) fehlgeschlagen", exc)

    def _variant_live(self, model: str, slf: float, tpf: float, need: int, window: int = 30) -> Tuple[bool, List[float]]:
        """Variante wie ein eigenes Modell prüfen (gleiches Schatten-Gate wie das Modell selbst)."""
        try:
            rv = [float(r) for r in (self.learner.variant_r_values(model, slf, tpf, window) or [])]
        except Exception:
            return False, []
        rv = [r for r in rv if math.isfinite(r)]
        if len(rv) < max(1, need):
            return False, rv
        last = rv[-SHADOW_WINDOW:]
        mean = sum(last) / len(last)
        wr = sum(1 for r in last if r > 0) / len(last)
        rr_v = max(1e-9, tpf / slf)
        return mean > SHADOW_MIN_EXPECTANCY and wr >= 1.0 / (1.0 + rr_v) + SHADOW_WINRATE_MARGIN, rv

    def _apply_learning(self, c: "_Candidate", plan: Any, weighted: float, need: float) -> Tuple[Any, Optional[Decision]]:
        """Gelerntes auf den LIVE-Plan anwenden. Rückgabe (Plan, Ablehnung oder None)."""
        adv = c.advice
        if adv is None or not self.learning_on():
            return plan, None
        veto = str(getattr(adv, "veto", "") or "")
        if veto:
            return plan, Decision(False, f"Signal {c.side} {c.model} nicht live: {veto}", key="Gelernt: gesperrt",
                                  min_score=need)
        try:
            adj = float(getattr(adv, "score_adj", 0.0) or 0.0)
        except (TypeError, ValueError):
            adj = 0.0
        adj = max(-0.08, min(0.06, adj)) if math.isfinite(adj) else 0.0
        notes = [str(n) for n in (getattr(adv, "notes", None) or []) if n][:4]
        if adj < 0 and weighted + adj < need - 1e-9:
            a, b = _de_pair(weighted + adj, need)
            return plan, Decision(False, f"Signal {c.side} {c.model} nicht live: gelernt – in dieser Lage schwächer "
                                         f"({a} < {b})", key="Gelernt: zu schwach", min_score=need)
        try:
            slf = float(getattr(adv, "sl_factor", 1.0) or 1.0)
            tpf = float(getattr(adv, "tp_factor", 1.0) or 1.0)
            lm = float(getattr(adv, "risk_mult", 1.0) or 1.0)
        except (TypeError, ValueError):
            slf = tpf = lm = 1.0
        if not (math.isfinite(slf) and math.isfinite(tpf)):
            slf = tpf = 1.0
        lm = max(0.5, min(1.0, lm)) if math.isfinite(lm) else 1.0
        # Grenzen (doppelt gesichert): Stop nur weiter (1-1,5x), Ziel mind. so weit wie der Stop (bis 2x)
        slf = max(1.0, min(1.5, slf))
        tpf = max(slf, min(2.0, tpf))
        if str(getattr(self.cfg, "lot_mode", "risk")) != "risk" or not bool(getattr(self.cfg, "learning_sltp", True)):
            slf = tpf = 1.0
        details = dict(getattr(plan, "details", {}) or {})
        details["learn_adj"] = round(adj, 3)
        details["learn_risk_mult"] = lm
        if lm < 1.0:
            notes.append("halber Einsatz (gelernt)")
        skip = ""
        if (abs(slf - 1.0) > 1e-9 or abs(tpf - 1.0) > 1e-9) and plan.sl_dist > 0:
            sl, tp = plan.sl_dist * slf, plan.tp_dist * tpf
            atr = float(details.get("atr") or 0.0)
            cap = 99.0
            try:
                from learner import SL_CAP_ATR
                cap = float(SL_CAP_ATR.get(c.model, 3.0))
            except Exception:
                pass
            max_cost = details.get("max_cost")
            if tp / sl < self.params.min_rr - 1e-9:
                skip = "CRV zu klein"
            elif max_cost is not None and float(details.get("cost", 0.0) or 0.0) / tpf > float(max_cost) + 1e-12:
                skip = "Spread zu teuer"
            elif atr > 0 and sl > cap * atr + 1e-9:
                skip = "Stop zu weit"
            elif self.params.shadow_quality and self.params.shadow_min_samples > 0 and \
                    not self._variant_live(c.model, slf, tpf, self.params.shadow_min_samples)[0]:
                skip = "Variante im Schatten noch nicht bewährt"
            if skip:
                notes = [n for n in notes if "Stop" not in n and "Ziel" not in n]
                notes.append(f"SL/TP-Anpassung übersprungen ({skip})")
                plan = replace(plan, details=details)
            else:
                details.update(base_sl=plan.sl_dist, base_tp=plan.tp_dist, sl_factor=slf, tp_factor=tpf)
                plan = replace(plan, sl_dist=sl, tp_dist=tp, details=details)
        else:
            plan = replace(plan, details=details)
        plan.details["learned"] = notes
        return plan, None

    def has_candidate(self) -> bool:
        return self._cand is not None

    def clear_candidate(self) -> None:
        self._cand = None

    # --- Zähler ----------------------------------------------------------------------
    def trades_last_hour(self, now: float) -> int:
        return sum(1 for t, _ in self._opened if 0 <= now - t < 3600)

    def trades_today(self, now: float) -> int:
        day = self.day_key(now)
        return sum(1 for _, d in self._opened if d == day)

    def is_day_stopped(self, now: float) -> bool:
        return self.day_stopped is not None and self.day_stopped == self.day_key(now)

    def base_min_score(self, prof: Any) -> float:
        base = getattr(self.cfg, "min_signal_score", None)
        base = float(base) if base is not None else float(getattr(prof, "min_score", 0.5))
        return min(0.95, base + self.params.min_score_bonus)

    # --- Prüfungen ---------------------------------------------------------------------
    def _set_last(self, text: str, now: float) -> None:
        if text:
            self.last_decision, self.last_decision_ts = text, now

    def _trend_check(self, side: str, model: str) -> Optional[Tuple[str, str]]:
        """None = ok, sonst (Grund, Kategorie)."""
        p = self.params
        if not p.trend_filter:
            return None
        strict = p.level != "normal"
        want = "UP" if side == "BUY" else "DOWN"
        against = "DOWN" if side == "BUY" else "UP"
        if model in NEWS_MODELS:
            return None                      # die Nachricht bestimmt die Richtung
        if model in NOT_AGAINST_M15:
            s = self.trend.state(15)
            if s is None:
                return ("M15-Trend noch unbekannt (zu wenig Kursdaten)", "Trend unbekannt") if strict else None
            if s == against:
                return f"gegen den M15-Trend ({TREND_DE[s]})", "Trendfilter"
            return None
        for m in p.trend_frames:
            s = self.trend.state(m)
            if s is None:
                if strict:
                    return f"M{m}-Trend noch unbekannt (zu wenig Kursdaten)", "Trend unbekannt"
                continue
            if s == want:
                continue
            if s == "FLAT":
                if p.flat_breakout_ok:
                    continue
                return f"kein klarer M{m}-Trend (seitwärts)", "Trendfilter"
            return f"gegen den M{m}-Trend ({TREND_DE[s]})", "Trendfilter"
        return None

    def _quality(self, plan: Any, base_min: float) -> Optional[Decision]:
        side, model = plan.side, plan.model
        weighted = float(getattr(plan, "details", {}).get("weighted", plan.score))
        if weighted < base_min - 1e-9:
            a, b = _de_pair(weighted, base_min)
            return Decision(False, f"Signal {side} {model} zu schwach ({a} < {b})",
                            key="Signal zu schwach", min_score=base_min)
        rr = plan.tp_dist / plan.sl_dist if plan.sl_dist > 0 else 0.0
        if rr < self.params.min_rr - 1e-9:
            a, b = _de_pair(rr, self.params.min_rr)
            return Decision(False, f"Signal {side} {model} abgelehnt: Chance/Risiko {a} < {b}",
                            key="Chance/Risiko zu klein", min_score=base_min)
        tr = self._trend_check(side, model)
        if tr is not None:
            return Decision(False, f"Signal {side} {model} abgelehnt: {tr[0]}", key=tr[1], min_score=base_min)
        return None

    def news_trade_window(self, news: Any, model: str, now: float) -> bool:
        """Darf eine News-Methode trotz News-STOPP handeln? Nur mit NEWS_TRADING, nur NACH einer
        Veröffentlichung (keine "calendar_pre"-Sperre aktiv) und nur im Fenster der Methode."""
        if model not in NEWS_MODELS or not bool(getattr(self.cfg, "news_trading", True)) or news is None:
            return False
        rel = release_of(news)
        kinds = getattr(news, "stop_kinds", None)
        if rel is None or kinds is None or not set(kinds) <= NEWS_EXEMPT_STOP_KINDS:
            return False
        if model == NEWS_MOMENTUM and rel.get("kind") != "data":
            return False
        mins = (now - float(rel["time"])) / 60.0
        return -0.5 <= mins <= (NEWS_WINDOW_MIN if model == NEWS_MOMENTUM else FADE_WINDOW_MIN)

    def _operational(self, now: float, news: Any, side: str, score: Optional[float],
                     base_min: float, model: str = "") -> Optional[Decision]:
        """Betriebsregeln (auch im klassischen Modus). None = alles frei."""
        p = self.params
        self._roll(now)
        lvl = str(getattr(news, "level", "NORMAL") or "NORMAL").upper() if news is not None else "NORMAL"
        nreason = str(getattr(news, "reason", "") or "") if news is not None else ""
        if lvl == "STOPP":
            if not (model and self.news_trade_window(news, model, now)):
                return Decision(False, f"News-Stopp: {nreason or 'wichtige Nachrichten'}", key="News-Stopp",
                                min_score=base_min)
            lvl = "VORSICHT"             # News-Methode im Fenster nach der Veröffentlichung: wie VORSICHT
        if self.is_day_stopped(now):
            return Decision(False, f"Schluss für heute: {self.loss_streak} Verluste in Folge", key="Tagesstopp",
                            min_score=base_min)
        if now < self.blocked_until:
            mins = max(1, int(math.ceil((self.blocked_until - now) / 60.0)))
            return Decision(False, f"{self.block_reason} – noch {mins} Min", key=self.block_key or "Pause",
                            min_score=base_min)
        n_h = self.trades_last_hour(now)
        if n_h >= p.max_trades_per_hour:
            oldest = min((t for t, _ in self._opened if 0 <= now - t < 3600), default=now)
            return Decision(False, f"Max. {p.max_trades_per_hour} Trade(s) pro Stunde erreicht – wieder ab "
                                   f"{self._hhmm(oldest + 3600)}", key="Max. Trades/Stunde", min_score=base_min)
        if self.trades_today(now) >= p.max_trades_per_day:
            return Decision(False, f"Tageslimit von {p.max_trades_per_day} Trades erreicht", key="Max. Trades/Tag",
                            min_score=base_min)
        if lvl == "VORSICHT":
            need = min(0.95, base_min + NEWS_SCORE_BONUS)
            if score is not None and score < need - 1e-9:
                a, b = _de_pair(score, need)
                return Decision(False, f"News-Vorsicht: Signal zu schwach ({a} < {b})",
                                key="News-Vorsicht", min_score=need)
            try:
                bias = float(getattr(news, "bias", 0.0) or 0.0)
            except (TypeError, ValueError):
                bias = 0.0
            block = FADE_BIAS_BLOCK if model == NEWS_FADE else NEWS_BIAS_BLOCK
            if (side == "BUY" and bias <= -block) or (side == "SELL" and bias >= block):
                arrow = "▼ fallend" if bias < 0 else "▲ steigend"
                return Decision(False, f"{side} gegen die News-Tendenz (Gold {arrow})", key="News-Tendenz",
                                min_score=need)
        return None

    @staticmethod
    def _risk_mult(news: Any) -> float:
        if news is None:
            return 1.0
        lvl = str(getattr(news, "level", "NORMAL") or "NORMAL").upper()
        try:
            mult = float(getattr(news, "risk_mult", 1.0))
        except (TypeError, ValueError):
            mult = 1.0
        if lvl == "VORSICHT":
            mult = min(mult, 0.5) if mult > 0 else 0.5
        return max(0.0, min(1.0, mult))

    # --- Hauptprüfung (adaptiver Modus) ----------------------------------------------
    def review(self, plan: Any, f: Any, prof: Any, news: Any, now: float) -> Decision:
        """plan: neues Signal dieses Ticks (oder None). Prüft Qualität, führt den
        Bestätigungs-Kandidaten fort, startet Schattentrades und wendet Betriebsregeln
        und Qualitätskontrolle an. Bei allow=True steht der zu handelnde Plan in .plan."""
        p = self.params
        self._roll(now)
        base_min = self.base_min_score(prof)
        rejected: Optional[Decision] = None
        refreshed = False
        if plan is not None and not getattr(plan, "blocked", ""):
            rejected = self._quality(plan, base_min)
            c = self._cand
            same = c is not None and c.side == plan.side and c.model == plan.model
            if rejected is None:
                if same and c is not None and now - c.last <= CAND_MAX_GAP_SEC:
                    c.plan, c.last, c.obs = plan, now, c.obs + 1
                else:
                    details = getattr(plan, "details", {}) or {}
                    ts_min = details.get("time_stop_min") or getattr(prof, "time_stop_min", 0) or 0
                    timeout = (float(ts_min) * 60.0 if getattr(self.cfg, "time_stop_enabled", True) else 0.0)
                    self._cand = _Candidate(plan.side, plan.model, plan, now, now, details.get("level"),
                                            details.get("ref"), timeout or SHADOW_DEFAULT_TIMEOUT_MIN * 60.0,
                                            str(getattr(prof, "key", "")))
                refreshed = True
            elif same:
                self._cand = None
        c = self._cand
        if c is None:
            if rejected is not None:
                self._set_last(rejected.reason, now)
                return rejected
            return Decision(False, "", min_score=base_min)

        if not refreshed:
            spike = float(getattr(self.cfg, "spread_spike_z", 3.0))
            if now - c.last > CAND_MAX_GAP_SEC or f is None or not signal_holds(
                    f, c.side, c.model, c.level, c.ref, c.plan.sl_dist, spike_z=spike):
                self._cand = None
                d = Decision(False, f"Signal {c.side} {c.model} nicht bestätigt – Kurs hat nicht gehalten",
                             key="Nicht bestätigt", min_score=base_min)
                self._set_last(d.reason, now)
                return d
            c.last, c.obs = now, c.obs + 1

        age = now - c.t0
        if age > p.confirm_sec + CAND_MAX_EXTRA_SEC:
            self._cand = None
            return Decision(False, f"Signal {c.side} {c.model} veraltet – warte auf neues Signal",
                            key="Signal veraltet", min_score=base_min)
        if p.confirm_sec > 0 and (age < p.confirm_sec or c.obs < 2):
            d = Decision(False, f"Signal {c.side} {c.model}: warte auf Bestätigung "
                                f"({_de_num(age, 1)}/{_de_num(p.confirm_sec, 0)} s)",
                         key="Bestätigung", min_score=base_min, pending=True)
            self._set_last(d.reason, now)
            return d

        # --- bestätigt: Schattentrade (unabhängig davon, ob live gehandelt wird) ---------
        plan = c.plan
        details = getattr(plan, "details", {}) or {}
        setup = str(details.get("setup_id") or "")
        if setup and setup in self._used:
            self._cand = None
            return Decision(False, f"Signal {c.side} {c.model}: Setup schon genutzt", key="Setup genutzt",
                            min_score=base_min)
        opened = False
        if p.shadow_quality and not self.shadow.has_open(c.model) and f is not None:
            entry = f.ask if c.side == "BUY" else f.bid
            opened = self.shadow.open_trade(c.model, c.side, entry, plan.sl_dist, plan.tp_dist, now, c.timeout_sec,
                                            c.session)
            if opened and setup:
                self.mark_used(setup, now)
        if not c.learned:
            self._learn_signal(c, f, news, now, open_exp=opened or not p.shadow_quality, base_min=base_min)

        weighted = float(details.get("weighted", plan.score))
        op = self._operational(now, news, c.side, weighted, base_min, model=c.model)
        if op is not None:
            op.reason = f"Signal {c.side} {c.model} abgelehnt: {op.reason}"
            self._set_last(op.reason, now)
            return op

        if p.shadow_quality and p.shadow_min_samples > 0:
            live, text = self.shadow.gate(c.model, p.shadow_min_samples)
            if not live:
                d = Decision(False, f"Signal {c.side} {c.model} nicht live: Modell {text}",
                             key="Modell lernt noch" if text.startswith("lernt") else "Modell-Qualität zu schwach",
                             min_score=base_min)
                self._set_last(d.reason, now)
                return d

        # News-Faktor: im STOPP-Fenster nach einer Veröffentlichung (nur News-Methoden) wie VORSICHT = 0,5;
        # ohne STOPP gilt der normale News-Faktor (NORMAL 1,0 / VORSICHT 0,5) - der Methoden-Faktor kommt extra.
        stopp = news is not None and str(getattr(news, "level", "") or "").upper() == "STOPP"
        mult = 0.5 if stopp and self.news_trade_window(news, c.model, now) else self._risk_mult(news)
        try:
            factor = max(0.0, min(1.0, float(details.get("risk_factor", 1.0) or 1.0)))
        except (TypeError, ValueError):
            factor = 1.0
        need = base_min + (NEWS_SCORE_BONUS if mult < 1.0 else 0.0)
        try:
            plan, learned_block = self._apply_learning(c, plan, weighted, need)
        except Exception as exc:  # pragma: no cover - Lernen darf den Handel nie stören
            self._learn_error("Lernen (Anwenden) fehlgeschlagen", exc)
            plan, learned_block = c.plan, None
        if learned_block is not None:
            self._set_last(learned_block.reason, now)
            return learned_block
        try:
            learn_mult = float((getattr(plan, "details", {}) or {}).get("learn_risk_mult", 1.0) or 1.0)
        except (TypeError, ValueError):
            learn_mult = 1.0
        learn_mult = max(0.5, min(1.0, learn_mult)) if math.isfinite(learn_mult) else 1.0
        notes = []
        if mult < 1.0:
            notes.append("halbes Risiko wegen News")
        if factor < 1.0:
            notes.append(f"Methode × {_de_num(factor, 1)}")
        learned = (getattr(plan, "details", {}) or {}).get("learned") or []
        if learned:
            notes.append("gelernt: " + ", ".join(learned[:2]))
        d = Decision(True, f"Signal {c.side} {c.model} freigegeben (Score {_de_num(weighted)}, "
                           f"CRV {_de_num(plan.tp_dist / plan.sl_dist if plan.sl_dist else 0, 1)}"
                           f"{', ' + ', '.join(notes) if notes else ''})",
                     risk_mult=mult * factor * learn_mult, min_score=min(0.95, need), key="Freigabe", plan=plan)
        self._set_last(d.reason, now)
        return d

    # --- klassischer Modus ---------------------------------------------------------------
    def review_classic(self, side: str, news: Any, now: float) -> Decision:
        """Klassischer Breakout: nur Frequenz, Verlustserie/Abkühlphase und News."""
        op = self._operational(now, news, side, None, 0.0)
        if op is not None:
            op.reason = f"Ausbruch {side} abgelehnt: {op.reason}"
            self._set_last(op.reason, now)
            return op
        mult = self._risk_mult(news)
        d = Decision(True, f"Ausbruch {side} freigegeben" + (" (halbes Risiko wegen News)" if mult < 1 else ""),
                     risk_mult=mult, key="Freigabe")
        self._set_last(d.reason, now)
        return d

    def entry_block(self, now: float, news: Any = None) -> str:
        """Aktuelle Betriebs-Sperre als Text ("" = frei) - z. B. für Hinweise bei manuellen Trades."""
        op = self._operational(now, news, "", None, 0.0)
        return op.reason if op is not None else ""

    # --- Trade-Ereignisse ------------------------------------------------------------------
    def on_trade_opened(self, now: float, manual: bool = False, plan: Any = None) -> None:
        self._roll(now)
        self._cand = None
        if manual:
            return
        setup = str((getattr(plan, "details", None) or {}).get("setup_id") or "") if plan is not None else ""
        if setup:
            self._used[setup] = now
        self._opened.append((now, self.day_key(now)))
        self._save_state()

    # --- Setups / Kontext / Einsatz (v3) ------------------------------------------------
    def mark_used(self, setup: str, now: float) -> None:
        if not setup:
            return
        for k in [k for k, t in self._used.items() if now - t > USED_KEEP_SEC]:
            del self._used[k]
        self._used[setup] = now
        self._save_state()

    def used_setups(self) -> frozenset:
        return frozenset(self._used)

    def context(self, now: float, news: Any, tape: Any, cfg: Any = None) -> MarketContext:
        """Kontext für signals.AdaptiveModel.evaluate (Trend, M5-EMA, Kurs-Gedächtnis, News, Methoden)."""
        cfg = cfg if cfg is not None else self.cfg
        self._news_seen = news
        fr5 = self.trend.frames.get(5)
        ema = fr5.ema_fast if fr5 is not None and fr5.n >= fr5.fast else None
        atr5 = fr5.atr if fr5 is not None and fr5.n >= fr5.fast else None
        return MarketContext(now=now, trend=self.trend.states(), m5_ema=ema, m5_atr=atr5, tape=tape, news=news,
                             news_trading=bool(getattr(cfg, "news_trading", True)),
                             methods=methods_from_cfg(cfg), min_rr=self.params.min_rr,
                             used=frozenset(self._used))

    def model_r_values(self, model: str) -> List[float]:
        return [float(r["r"]) for r in self.shadow.records if r.get("model") == model]

    def auto_risk(self, model: str, base_pct: float, score: Optional[float] = None,
                  min_score: Optional[float] = None, cfg: Any = None, plan: Any = None) -> Tuple[float, str]:
        """Einsatz für einen Trade dieses Modells (siehe auto_risk_pct). Merkt sich das Ergebnis
        für den Snapshot (auto_risk.last_pct / last_reason)."""
        cfg = cfg if cfg is not None else self.cfg
        p = self.params
        need = max(p.shadow_min_samples, AUTO_RISK_MIN_SAMPLES)
        enabled = bool(getattr(cfg, "auto_risk", True))
        if str(getattr(cfg, "lot_mode", "risk")) != "risk":
            pct, reason = float(base_pct), "Auto-Einsatz nur bei Positionsgröße 'Risiko pro Trade'"
        else:
            live = bool(p.shadow_quality) and self.shadow.gate(model, need)[0]
            max_pct = float(getattr(cfg, "auto_risk_max_pct", 5.0) or 5.0)
            pct, reason, _ = auto_risk_pct(base_pct, self.model_r_values(model), live, need, score, min_score,
                                           enabled, max_pct)
            det = (getattr(plan, "details", None) or {}) if plan is not None else {}
            slf, tpf = float(det.get("sl_factor", 1.0) or 1.0), float(det.get("tp_factor", 1.0) or 1.0)
            if pct > base_pct + 1e-9 and (abs(slf - 1.0) > 1e-9 or abs(tpf - 1.0) > 1e-9) and self._learner_ok():
                # gelernte SL/TP-Variante: Einsatz nie höher als das, was die Variante selbst belegt
                live_v, rv = self._variant_live(model, slf, tpf, need, AUTO_RISK_WINDOW)
                pct_v = auto_risk_pct(base_pct, rv, live_v, need, score, min_score, enabled, max_pct)[0] \
                    if len(rv) >= need else float(base_pct)
                if pct_v < pct:
                    pct, reason = pct_v, f"Einsatz {de_pct(pct_v)} % (gelernte SL/TP-Variante – vorsichtig gerechnet)"
        self.last_risk_pct, self.last_risk_reason = pct, f"{model}: {reason}"
        self.last_risk_base = float(base_pct)
        return pct, reason

    def on_trade_closed(self, now: float, profit: float, r_multiple: Optional[float] = None,
                        manual: bool = False) -> str:
        """Ergebnis eines geschlossenen Trades. Rückgabe: neuer Sperr-Hinweis ("" = keiner)."""
        self._roll(now)
        if manual:
            return ""
        p = self.params
        note = ""
        if profit < 0:
            self.loss_streak += 1
            if p.cooldown_after_loss_min > 0:
                until = now + p.cooldown_after_loss_min * 60.0
                if until > self.blocked_until:
                    self.blocked_until, self.block_key = until, "Abkühlphase"
                    self.block_reason = "Abkühlphase nach Verlust"
                    note = f"Abkühlphase nach Verlust bis {self._hhmm(until)}"
            if p.loss_streak_pause > 0 and self.loss_streak >= p.loss_streak_pause and p.loss_pause_min > 0:
                until = now + p.loss_pause_min * 60.0
                if until >= self.blocked_until:
                    self.blocked_until, self.block_key = until, "Verlust-Pause"
                    self.block_reason = f"Pause nach {self.loss_streak} Verlusten in Folge"
                    note = f"Pause nach {self.loss_streak} Verlusten in Folge bis {self._hhmm(until)}"
            if p.day_stop_streak > 0 and self.loss_streak >= p.day_stop_streak:
                self.day_stopped = self.day_key(now)
                note = f"Schluss für heute: {self.loss_streak} Verluste in Folge"
        else:
            self.loss_streak = 0
        self._save_state()
        return note

    # --- Snapshot ------------------------------------------------------------------------
    def quality(self) -> List[Dict[str, Any]]:
        p = self.params
        out = []
        for model in MODELS:
            st = self.shadow.stats(model)
            if p.shadow_quality and p.shadow_min_samples > 0:
                live, text = self.shadow.gate(model, p.shadow_min_samples)
            elif p.shadow_quality:
                live, text = True, "freigegeben (Qualitätskontrolle aus bei Stufe Normal)"
            else:
                live, text = True, "Qualitätskontrolle ausgeschaltet"
            out.append({
                "model": model, "n": st["n"], "need": p.shadow_min_samples if p.shadow_quality else 0,
                "winrate": None if st["winrate"] is None else round(st["winrate"], 3),
                "expectancy_r": None if st["expectancy_r"] is None else round(st["expectancy_r"], 3),
                "rr": None if st["rr"] is None else round(st["rr"], 2),
                "live": bool(live), "status": text, "shadow_open": self.shadow.has_open(model),
            })
        return out

    def methods(self, status: Optional[Dict[str, Dict[str, Any]]] = None,
                now: Optional[float] = None) -> List[Dict[str, Any]]:
        """Je Methode: eingeschaltet, aktiv, warum (deutsch), Schatten-Statistik, live.
        state: "aus" | "lernt" | "gesperrt" (Qualität oder Betriebsregel, z. B. News-Stopp/Pause) |
        "wartet" (in dieser Lage nicht vorgesehen, z. B. nachts / außerhalb des News-Fensters) | "live"."""
        status = self.method_status if status is None else status
        enabled_set = methods_from_cfg(self.cfg)
        out = []
        for q in self.quality():
            model = q["model"]
            st = status.get(model) or {}
            enabled = model in enabled_set
            route_ok = bool(st.get("route"))
            why = str(st.get("why") or "")
            block = None
            if now is not None and enabled and route_ok:
                try:
                    block = self._operational(now, self._news_seen, "", None, 0.0, model=model)
                except Exception:  # pragma: no cover - Snapshot darf nie scheitern
                    block = None
            if not enabled:
                state, why = "aus", "Aus (Einstellungen)"
            elif not q["live"]:
                state = "lernt" if q["need"] and q["n"] < q["need"] else "gesperrt"
                text = str(q["status"])
                text = text[:1].upper() + text[1:]
                why = text if not why or why.startswith("Aktiv") else f"{text} · {why}"
                if block is not None:
                    why = f"{block.reason} · {why}"
            elif not route_ok:
                state = "wartet"
                why = why or "Gerade nicht aktiv"
            elif block is not None:
                state, why = "gesperrt", block.reason
            else:
                state = "live"
                why = why or "Aktiv – wartet auf Signal"
            out.append({
                "model": model, "label": MODEL_LABELS.get(model, model), "enabled": enabled,
                "active": bool(enabled and route_ok and q["live"] and block is None), "state": state, "why": why,
                "n": q["n"], "need": q["need"], "winrate": q["winrate"], "expectancy_r": q["expectancy_r"],
                "rr": q["rr"], "live": q["live"], "news": model in NEWS_MODELS,
                "risk_factor": st.get("risk_factor"), "score": st.get("score"), "shadow_open": q["shadow_open"],
            })
        return out

    def snapshot(self, now: float) -> Dict[str, Any]:
        p = self.params
        self._roll(now)
        day_stop = self.is_day_stopped(now)
        if day_stop:
            until: Optional[float] = self._next_midnight(now)
            reason = f"Schluss für heute: {self.loss_streak} Verluste in Folge"
        elif now < self.blocked_until:
            until, reason = self.blocked_until, self.block_reason
        else:
            until, reason = None, ""
        trends = self.trend.states()
        c = self._cand
        pending = ""
        if c is not None:
            pending = f"{c.side} {c.model} ({_de_num(max(0.0, now - c.t0), 1)}/{_de_num(p.confirm_sec, 0)} s)"
        return {
            "caution": p.level, "caution_label": p.label,
            "trades_hour": self.trades_last_hour(now), "max_trades_hour": p.max_trades_per_hour,
            "trades_today": self.trades_today(now), "max_trades_day": p.max_trades_per_day,
            "loss_streak": self.loss_streak, "loss_streak_pause": p.loss_streak_pause,
            "day_stop_streak": p.day_stop_streak, "day_stopped": day_stop,
            "blocked_until": self._iso(until) if until else None, "block_reason": reason,
            "trend": {"m5": trends.get("m5"), "m15": trends.get("m15")},
            "trend_filter": p.trend_filter, "trend_frames": [f"M{m}" for m in p.trend_frames],
            "confirm_sec": p.confirm_sec, "min_rr": p.min_rr, "min_score_bonus": p.min_score_bonus,
            "cooldown_after_loss_min": p.cooldown_after_loss_min, "loss_pause_min": p.loss_pause_min,
            "shadow_quality": p.shadow_quality, "shadow_min_samples": p.shadow_min_samples,
            "quality": self.quality(), "methods": self.methods(now=now), "pending": pending,
            "learning_on": self.learning_on(),
            "last_decision": self.last_decision,
        }

    # --- Persistenz des Zustands ------------------------------------------------------------
    def _save_state(self) -> None:
        if self.state_path is None:
            return
        data = {
            "version": 1,
            "opened": [[round(t, 3), d] for t, d in list(self._opened)[-200:]],
            "loss_streak": self.loss_streak, "day": self._day,
            "blocked_until": self.blocked_until, "block_reason": self.block_reason, "block_key": self.block_key,
            "day_stopped": self.day_stopped,
            "used": {k: round(t, 3) for k, t in self._used.items()},
        }
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps(data), encoding="utf-8")
            os.replace(str(tmp), str(self.state_path))
        except OSError:
            pass

    def _load_state(self) -> None:
        if self.state_path is None or not self.state_path.exists():
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                return
            for item in data.get("opened") or []:
                try:
                    self._opened.append((float(item[0]), str(item[1])))
                except (TypeError, ValueError, IndexError):
                    continue
            self.loss_streak = max(0, int(data.get("loss_streak") or 0))
            self._day = data.get("day") or None
            self.blocked_until = float(data.get("blocked_until") or 0.0)
            self.block_reason = str(data.get("block_reason") or "")
            self.block_key = str(data.get("block_key") or "")
            ds = data.get("day_stopped")
            self.day_stopped = str(ds) if ds else None
            used = data.get("used")
            if isinstance(used, dict):
                for k, t in used.items():
                    try:
                        self._used[str(k)] = float(t)
                    except (TypeError, ValueError):
                        continue
        except (OSError, ValueError, TypeError):
            pass
