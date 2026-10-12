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

v3 - weitere Methoden (jede = eigenes Modell mit Namen für Schatten-Gate, Journal, UI):

3. Pullback (Trendfolge mit Rücksetzer)
   M5- UND M15-Trend gleichgerichtet; der Kurs ist in den letzten 15 Min bis in die
   Zone EMA20(M5) ± 0,3 ATR(M5) zurückgekommen (keine M1-Schlusskurse jenseits der Zone,
   Rücksetzer mind. 0,5 ATR(M5) tief); Einstieg, wenn imb_fast >= 0,2 und mom_z >= 0,3 wieder
   in Trendrichtung zeigen. SL hinter dem Rücksetzer-Extrem (+0,1 ATR, mind. 1,0 ATR(M1),
   max. 3 ATR), TP = max(Profil-TP, MIN_RR x SL). Gewicht: London/Overlap 1,0, NY 0,9, Asien 0,6.
   ATR der Zone = ATR(M5), weil auch die EMA aus M5-Kerzen stammt.
4. Range-Ausbruch (Asien-Range / London-Open)
   Hoch/Tief der M1-Kerzen 00:00-07:00 London-Zeit (mind. 60 % der Minuten vorhanden),
   gehandelt nur 07:00-10:00 London: M1-Schlusskurs über Hoch (unter Tief) + 0,1 ATR,
   bestätigt durch 2 Schlusskurse in Folge oder Retest der Marke. SL in der Range (Mitte;
   bei sehr enger Range das gegenüberliegende Drittel), TP 1,0-1,5 x Range-Höhe (nie mehr).
   Max. 1 Trade je Tag und Richtung (setup_id, auch Schattentrades zählen).
5. News-Momentum (nur mit NEWS_TRADING): 2-20 Min nach einer wichtigen US-Daten-Veröffentlichung
   (news.recent_release, kind "data"): Ausbruch aus der Kursspanne der ersten 2 Min IN Richtung
   der Überraschung (|surprise_bias| >= 0,4) mit mom_z >= 1,5. SL mind. 1,5 ATR und mindestens
   hinter die Mitte der Release-Spanne (+0,1 ATR) - die ATR(M1) steigt nach einem Sprung nur
   langsam (Wilder), ein SL hinter der ganzen Spanne wäre meist > 6 ATR; SL > 8 ATR -> kein Trade,
   TP = max(2, MIN_RR) x SL, Risiko-Faktor 0,5. Einmal je Veröffentlichung und Richtung.
6. News-Fade (nur mit NEWS_TRADING): Bewegung > 2,5 ATR(M1, vor der Meldung) innerhalb von 3 Min
   nach wichtiger Meldung/Veröffentlichung, danach Erschöpfung (mom_z und imb_fast drehen gegen
   die Bewegung, Kurs mind. 0,25 ATR vom Extrem weg, < 30 % zurückgelaufen) -> Gegenposition.
   SL hinter dem Extrem + 0,3 ATR, TP = 38,2 % Retracement (50 %, wenn sonst MIN_RR verfehlt),
   Risiko-Faktor 0,5. Nie gegen eine News-Tendenz >= 0,6. Einmal je Meldung.

Ursachen-Logik (route): Normalmarkt -> Breakout/Reversion/Pullback/Range nach Sitzung;
News-Fenster (bis 20 Min nach wichtigen Daten, NEWS_TRADING an) -> NUR News-Methoden;
News-VORSICHT durch Schlagzeile/Trump mit Tendenz -> nur Trades in Richtung der Tendenz (halbes
Risiko wie bisher); Nacht (Asien) -> nur Reversion/Pullback mit halbem Einsatz (Range ab 07:00 London).
Die Gewichte sind feste, begründete Startwerte - NICHT auf historische Daten optimiert.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from indicators import Features, clip
from regime import Profile

try:
    from zoneinfo import ZoneInfo

    _LON: Any = ZoneInfo("Europe/London")
except Exception:  # pragma: no cover - ohne tz-Datenbank: London = UTC (Winterzeit)
    _LON = timezone.utc

# --- Modellnamen (stabil: Schatten-Datei, Journal, UI) ---------------------------
BREAKOUT = "Breakout"
REVERSION = "Reversion"
PULLBACK = "Pullback"
RANGE = "Range-Ausbruch"
NEWS_MOMENTUM = "News-Momentum"
NEWS_FADE = "News-Fade"
ALL_MODELS: Tuple[str, ...] = (BREAKOUT, REVERSION, PULLBACK, RANGE, NEWS_MOMENTUM, NEWS_FADE)
NEWS_MODELS: FrozenSet[str] = frozenset((NEWS_MOMENTUM, NEWS_FADE))
MODEL_LABELS = {
    BREAKOUT: "Ausbruch", REVERSION: "Rückkehr zum Mittelwert", PULLBACK: "Pullback im Trend",
    RANGE: "Asien-Range-Ausbruch", NEWS_MOMENTUM: "News-Momentum", NEWS_FADE: "News-Fade (Überreaktion)",
}
# Config-Feld je Methode (METHOD_* in .env / Einstellungen)
METHOD_FIELDS = {
    BREAKOUT: "method_breakout", REVERSION: "method_reversion", PULLBACK: "method_pullback",
    RANGE: "method_range", NEWS_MOMENTUM: "method_news_momentum", NEWS_FADE: "method_news_fade",
}

# --- Ursachen-Logik / Router -------------------------------------------------------
PULLBACK_WEIGHT = {"ASIA": 0.6, "LONDON": 1.0, "OVERLAP": 1.0, "NY": 0.9}
NIGHT_RISK = 0.5             # ruhige Nacht: Reversion/Pullback mit halbem Einsatz
NEWS_RISK = 0.5              # News-Methoden: halber Einsatz (Schlupf/Spread)
NEWS_WINDOW_MIN = 20.0       # News-Fenster nach wichtigen Daten: nur News-Methoden
NEWS_MOM_START_MIN = 2.0     # Release-Spanne = erste 2 Minuten
NEWS_MOM_BIAS = 0.4          # Mindest-Überraschung
NEWS_MOM_Z = 1.5             # Mindest-Momentum
FADE_SPIKE_MIN = 3.0         # Bewegung innerhalb von 3 Min nach der Meldung ...
FADE_SPIKE_ATR = 2.5         # ... größer als 2,5 ATR(M1)
FADE_WINDOW_MIN = 15.0       # Fade-Einstieg bis 15 Min nach der Meldung
FADE_BIAS_BLOCK = 0.6        # nie gegen eine News-Tendenz >= 0,6
VORSICHT_SIDE_BIAS = 0.15    # bei Schlagzeilen-/Trump-VORSICHT: nur in Richtung der Tendenz
HEADLINE_KINDS = frozenset(("headline", "headline_severe", "headline_burst", "trump", "trump_market"))
RANGE_START_H, RANGE_END_H, RANGE_TRADE_END_H = 0, 7, 10   # London-Zeit
RANGE_MIN_COVER = 0.6
PULLBACK_LOOKBACK = 15       # M1-Kerzen für den Rücksetzer
PULLBACK_SWING = 30          # M1-Kerzen für das letzte Hoch/Tief
TIME_STOP = {PULLBACK: 15.0, RANGE: 45.0, NEWS_MOMENTUM: 20.0, NEWS_FADE: 15.0}   # Minuten


def methods_from_cfg(cfg: Any) -> FrozenSet[str]:
    """Eingeschaltete Methoden aus der Config (fehlende Felder = an)."""
    return frozenset(m for m, fld in METHOD_FIELDS.items() if bool(getattr(cfg, fld, True)))


def _de(x: float, digits: int = 1) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


def _news_level(news: Any) -> str:
    if news is None:
        return "NORMAL"
    return str(getattr(news, "level", "NORMAL") or "NORMAL").upper()


def release_of(news: Any) -> Optional[Dict[str, Any]]:
    """Veröffentlichung aus einer NewsAssessment (Feld release) - tolerant gegenüber alten Objekten."""
    rel = getattr(news, "release", None) if news is not None else None
    if not isinstance(rel, dict):
        return None
    try:
        float(rel.get("time"))
    except (TypeError, ValueError):
        return None
    return rel


def london_time(now_utc: float) -> datetime:
    return datetime.fromtimestamp(now_utc, _LON)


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
    models: Dict[str, Tuple[float, float]] = field(default_factory=dict)   # v3: (Kauf, Verkauf) je Modell


@dataclass
class MarketContext:
    """Zusatz-Kontext für die v3-Methoden (ohne Kontext: nur Breakout/Reversion wie v2)."""
    now: float                                   # Unix-Sekunden UTC
    trend: Dict[str, Optional[str]] = field(default_factory=dict)   # {"m5": "UP"|"DOWN"|"FLAT"|None, "m15": ...}
    m5_ema: Optional[float] = None               # EMA20 der M5-Schlusskurse
    m5_atr: Optional[float] = None               # ATR(14) der M5-Kerzen
    tape: Any = None                             # indicators.BarTape
    news: Any = None                             # NewsAssessment (oder None = News aus)
    news_trading: bool = True                    # NEWS_TRADING
    methods: FrozenSet[str] = frozenset(ALL_MODELS)
    min_rr: float = 1.5
    used: FrozenSet[str] = frozenset()           # bereits genutzte Setups (setup_id)


@dataclass
class Route:
    weight: float = 0.0
    risk: float = 1.0
    sides: Tuple[str, ...] = ("BUY", "SELL")
    why: str = ""


def range_window(now_utc: float) -> Tuple[float, float, float, str]:
    """(Beginn Asien-Range, 07:00, 10:00 London) als UTC-Zeitstempel + Datum (London) für now."""
    lon = london_time(now_utc)
    day = lon.date()

    def at(h: int) -> float:
        dt = datetime(day.year, day.month, day.day, h, 0, tzinfo=_LON)
        return dt.timestamp()
    return at(RANGE_START_H), at(RANGE_END_H), at(RANGE_TRADE_END_H), day.isoformat()


def route(prof: Profile, ctx: MarketContext) -> Dict[str, Route]:
    """Ursachen-Logik: welche Methode darf in der aktuellen Lage mit welchem Gewicht/Einsatz handeln."""
    out: Dict[str, Route] = {}
    news = ctx.news
    lvl = _news_level(news)
    rel = release_of(news)
    rel_min = (ctx.now - float(rel["time"])) / 60.0 if rel else None
    rel_title = str(rel.get("title") or "Veröffentlichung") if rel else ""
    news_methods = bool(ctx.news_trading and (NEWS_MOMENTUM in ctx.methods or NEWS_FADE in ctx.methods))
    window = bool(news is not None and news_methods and rel is not None and rel.get("kind") == "data"
                  and rel_min is not None and -0.5 <= rel_min < NEWS_WINDOW_MIN)
    sides: Tuple[str, ...] = ("BUY", "SELL")
    side_note = ""
    kinds = set(getattr(news, "kinds", None) or []) if news is not None else set()
    if lvl == "VORSICHT" and kinds & HEADLINE_KINDS:
        try:
            bias = float(getattr(news, "bias", 0.0) or 0.0)
        except (TypeError, ValueError):
            bias = 0.0
        if abs(bias) >= VORSICHT_SIDE_BIAS:
            sides = ("BUY",) if bias > 0 else ("SELL",)
            side_note = "News-Vorsicht: nur " + ("Käufe (Tendenz positiv)" if bias > 0
                                                  else "Verkäufe (Tendenz negativ)")
    t0, t7, t10, _ = range_window(ctx.now)
    in_range_window = t7 <= ctx.now < t10
    night = prof.key == "ASIA"
    for m in ALL_MODELS:
        if m not in ctx.methods:
            out[m] = Route(0.0, why="Aus (Einstellungen)")
            continue
        if not prof.trade:
            out[m] = Route(0.0, why=f"{prof.label} – keine neuen Einstiege")
            continue
        if m in NEWS_MODELS:
            if news is None or getattr(news, "enabled", True) is False:
                out[m] = Route(0.0, why="News ausgeschaltet")
            elif not ctx.news_trading:
                out[m] = Route(0.0, why="News-Handel aus (bei News nur Pause)")
            elif m == NEWS_MOMENTUM:
                if window and rel_min is not None:
                    out[m] = Route(1.0, NEWS_RISK, why=f"News-Fenster: {rel_title} vor {_de(max(rel_min, 0.0), 0)} Min")
                else:
                    out[m] = Route(0.0, why="Nur 2–20 Min nach wichtigen US-Daten")
            else:
                if rel is not None and rel_min is not None and -0.5 <= rel_min <= FADE_WINDOW_MIN:
                    out[m] = Route(1.0, NEWS_RISK, why=f"Nach {rel_title} vor {_de(max(rel_min, 0.0), 0)} Min")
                else:
                    out[m] = Route(0.0, why="Nur bis 15 Min nach wichtiger Meldung")
            continue
        if window:
            out[m] = Route(0.0, why=f"News-Fenster ({rel_title}): nur News-Methoden")
            continue
        if m == RANGE:
            r = Route(1.0) if in_range_window else \
                Route(0.0, why="Nur 07–10 Uhr London (Ausbruch der Asien-Range)")
        elif night:
            if m == BREAKOUT:
                r = Route(0.0, why="Nacht: Ausbrüche ruhen – nur Rückkehr/Pullback (klein)")
            elif m == REVERSION:
                r = Route(float(prof.w_reversion), NIGHT_RISK, why="Nacht: halber Einsatz")
            else:
                r = Route(PULLBACK_WEIGHT.get("ASIA", 0.6), NIGHT_RISK, why="Nacht: schwach, halber Einsatz")
        else:
            if m == BREAKOUT:
                r = Route(float(prof.w_breakout))
            elif m == REVERSION:
                r = Route(float(prof.w_reversion))
            else:
                r = Route(PULLBACK_WEIGHT.get(prof.key, 0.9))
        if r.weight > 0 and len(sides) == 1:
            r.sides = sides
            r.why = side_note
        out[m] = r
    return out


class AdaptiveModel:
    def __init__(self, cfg, point: float) -> None:
        self.cfg = cfg
        self.point = point
        self.mr_z = 2.0
        self.last = Scores()
        # v3: Zustand je Methode für das Dashboard {Modell: {"route": bool, "why": str, "score": float}}
        self.status: Dict[str, Dict[str, Any]] = {}
        self._notes: Dict[str, str] = {}
        self._cache: Dict[str, Tuple[Any, Any]] = {}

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

    def _legacy_sltp(self, model: str, f: Features, prof: Profile) -> Tuple[float, float]:
        atr = f.atr
        sl = max(prof.sl_atr * atr, 1.5 * f.spread + 5 * self.point)
        if model == BREAKOUT:
            tp = prof.tp_atr * atr
        else:
            to_mean = abs(f.bb_mean - f.mid)
            tp = clip(0.8 * to_mean, 0.6 * atr, 2.0 * atr)
        return sl, max(tp, 0.8 * sl)   # Chance/Risiko nicht schlechter als 0.8

    def _min_sl(self, f: Features) -> float:
        return 1.5 * f.spread + 5 * self.point

    def _note(self, model: str, text: str) -> None:
        if model not in self._notes:
            self._notes[model] = text

    # --- v3: Pullback ------------------------------------------------------------------
    def _pb_stats(self, tape: Any) -> Optional[Dict[str, Any]]:
        key = (tape.closed_count, tape.utc_offset)
        hit = self._cache.get("pb")
        if hit is not None and hit[0] == key:
            return hit[1]
        rows = tape.last_closed(PULLBACK_SWING)
        res = None
        if len(rows) >= PULLBACK_LOOKBACK:
            pb = rows[-PULLBACK_LOOKBACK:]
            res = {"lo": min(r[3] for r in pb), "hi": max(r[2] for r in pb),
                   "cmin": min(r[4] for r in pb), "cmax": max(r[4] for r in pb),
                   "swing_hi": max(r[2] for r in rows), "swing_lo": min(r[3] for r in rows)}
        self._cache["pb"] = (key, res)
        return res

    def _pullback(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        sgn = 1.0 if side == "BUY" else -1.0
        want = "UP" if side == "BUY" else "DOWN"
        m5, m15 = ctx.trend.get("m5"), ctx.trend.get("m15")
        if m5 is None or m15 is None:
            self._note(PULLBACK, "M5/M15-Trend noch unbekannt")
            return None
        if m5 != want or m15 != want:
            if m5 == m15 and m5 in ("UP", "DOWN"):
                return None                       # Trend in die andere Richtung - die Gegenseite prüft
            self._note(PULLBACK, "Kein gleichgerichteter M5/M15-Trend")
            return None
        ema, a5, tape = ctx.m5_ema, ctx.m5_atr, ctx.tape
        if not ema or not a5 or tape is None:
            self._note(PULLBACK, "M5-Kerzen fehlen noch")
            return None
        st = self._pb_stats(tape)
        if st is None:
            self._note(PULLBACK, "Zu wenig M1-Kerzen")
            return None
        cur = tape.current()
        lo = min(st["lo"], cur[3]) if cur else st["lo"]
        hi = max(st["hi"], cur[2]) if cur else st["hi"]
        ext = lo if side == "BUY" else hi                      # Rücksetzer-Extrem
        ext_close = st["cmin"] if side == "BUY" else st["cmax"]
        swing = max(st["swing_hi"], hi) if side == "BUY" else min(st["swing_lo"], lo)
        atr = f.atr
        if sgn * (ext - ema) > 0.3 * a5:
            self._note(PULLBACK, "Trend ok – wartet auf Rücksetzer zur EMA20 (M5)")
            return None
        if sgn * (ext_close - ema) < -0.3 * a5:
            self._note(PULLBACK, "Rücksetzer zu tief (unter der EMA-Zone geschlossen)")
            return None
        depth = sgn * (swing - ext)
        if depth < 0.5 * a5:
            self._note(PULLBACK, "Kein echter Rücksetzer")
            return None
        price = f.mid
        if sgn * (price - ext) < 0.2 * atr or sgn * (price - ema) > 1.0 * a5:
            self._note(PULLBACK, "Rücksetzer erkannt – wartet auf Drehung")
            return None
        if sgn * f.imb_fast < 0.2 or sgn * f.mom_z < 0.3:
            self._note(PULLBACK, "Rücksetzer erkannt – Momentum dreht noch nicht")
            return None
        entry = f.ask if side == "BUY" else f.bid
        sl = max(sgn * (entry - ext) + 0.1 * atr, 1.0 * atr, self._min_sl(f))
        if sl > 3.0 * atr:
            self._note(PULLBACK, "Rücksetzer-Extrem zu weit weg für einen engen Stop")
            return None
        tp = max(prof.tp_atr * atr, ctx.min_rr * sl)
        raw = clip(0.45 + 0.20 * clip((sgn * f.mom_z - 0.3) / 1.7, 0, 1) + 0.15 * clip(sgn * f.imb_fast, 0, 1)
                   + 0.10 * clip(depth / (1.5 * a5), 0, 1) + 0.10 * clip(f.er / 0.5, 0, 1), 0, 1)
        return raw, sl, tp, {"level": ext, "ema_m5": ema, "atr_m5": a5, "time_stop_min": TIME_STOP[PULLBACK]}

    # --- v3: Range-Ausbruch ------------------------------------------------------------
    def _asian(self, ctx: MarketContext) -> Dict[str, Any]:
        tape = ctx.tape
        t0, t7, t10, day = range_window(ctx.now)
        key = (t0, tape.utc_offset, tape.closed_count if ctx.now < t7 + 120 else -1)
        hit = self._cache.get("asia")
        if hit is not None and hit[0] == key:
            return hit[1]
        rows = tape.bars_between(t0, t7)
        need = (t7 - t0) / 60.0
        info: Dict[str, Any] = {"t0": t0, "t7": t7, "t10": t10, "day": day, "n": len(rows), "ok": False}
        if rows and len(rows) >= RANGE_MIN_COVER * need:
            info.update(ok=True, hi=max(r[2] for r in rows), lo=min(r[3] for r in rows))
        self._cache["asia"] = (key, info)
        return info

    def _range(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        tape = ctx.tape
        if tape is None:
            return None
        info = self._asian(ctx)
        if not info["ok"]:
            self._note(RANGE, f"Asien-Range unvollständig ({info['n']} von 420 Minuten)")
            return None
        if not info["t7"] <= ctx.now < info["t10"]:
            return None
        hi, lo = info["hi"], info["lo"]
        h = hi - lo
        atr = f.atr
        if h < 1.0 * atr:
            self._note(RANGE, f"Asien-Range zu eng ({_de(h, 2)} USD)")
            return None
        sgn = 1.0 if side == "BUY" else -1.0
        setup = f"range|{info['day']}|{side}"
        if setup in ctx.used:
            self._note(RANGE, "Heute schon gehandelt (max. 1 Trade je Richtung)")
            return None
        level = hi + 0.1 * atr if side == "BUY" else lo - 0.1 * atr
        ckey = (tape.closed_count, tape.utc_offset, info["t7"], side, round(level, 3))
        hit = self._cache.get("range:" + side)
        if hit is not None and hit[0] == ckey:
            conf = hit[1]
        else:
            rows = tape.bars_between(info["t7"], ctx.now)
            conf = None
            first = next((i for i, r in enumerate(rows) if sgn * (r[4] - level) > 0), None)
            if first is not None and rows and sgn * (rows[-1][4] - level) > 0:
                two = len(rows) >= 2 and sgn * (rows[-2][4] - level) > 0
                retest = any(sgn * ((r[3] if side == "BUY" else r[2]) - level) <= 0.15 * atr
                             for r in rows[first + 1:])
                if retest:
                    conf = "Retest"
                elif two:
                    conf = "2 Schlusskurse"
            self._cache["range:" + side] = (ckey, conf)
        if conf is None:
            self._note(RANGE, f"Asien-Range {_de(lo, 2)}–{_de(hi, 2)} – wartet auf bestätigten Ausbruch")
            return None
        price = f.mid
        ext = sgn * (price - level)
        if ext <= 0:
            self._note(RANGE, "Ausbruch bestätigt – Kurs zurück in der Range")
            return None
        if ext > max(1.5 * atr, 0.35 * h):
            self._note(RANGE, "Ausbruch schon zu weit gelaufen")
            return None
        entry = f.ask if side == "BUY" else f.bid
        mid = (hi + lo) / 2.0
        sl = sgn * (entry - mid)
        if sl < 1.0 * atr:                      # sehr enge Range: gegenüberliegendes Drittel
            third = lo + h / 3.0 if side == "BUY" else hi - h / 3.0
            sl = sgn * (entry - third)
        sl = max(sl, 1.0 * atr, self._min_sl(f))
        tp = 1.0 * h
        if tp < ctx.min_rr * sl:
            tp = min(1.5 * h, ctx.min_rr * sl)
        quality = 1.0 if conf == "Retest" else 0.6
        raw = clip(0.62 + 0.10 * quality + 0.18 * clip(sgn * f.mom_z / 2.0, 0, 1) + 0.10 * clip(sgn * f.imb, 0, 1),
                   0, 1)
        return raw, sl, tp, {"level": hi if side == "BUY" else lo, "range_hi": hi, "range_lo": lo,
                             "confirm": conf, "setup_id": setup, "time_stop_min": TIME_STOP[RANGE],
                             "trail_min_r": 0.3}

    # --- v3: News-Momentum ---------------------------------------------------------------
    def _news_momentum(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        rel = release_of(ctx.news)
        tape = ctx.tape
        if rel is None or rel.get("kind") != "data" or tape is None:
            return None
        t_rel = float(rel["time"])
        mins = (ctx.now - t_rel) / 60.0
        if mins < NEWS_MOM_START_MIN:
            self._note(NEWS_MOMENTUM, f"Release-Spanne bildet sich ({_de(max(mins, 0.0), 1)}/2 Min)")
            return None
        if mins > NEWS_WINDOW_MIN:
            return None
        try:
            bias = float(rel.get("surprise_bias") or 0.0)
        except (TypeError, ValueError):
            bias = 0.0
        if abs(bias) < NEWS_MOM_BIAS:
            self._note(NEWS_MOMENTUM, "Keine klare Überraschung in den Daten")
            return None
        if (side == "BUY") != (bias > 0):
            return None
        sgn = 1.0 if side == "BUY" else -1.0
        setup = f"newsmom|{int(t_rel)}|{side}"
        if setup in ctx.used:
            self._note(NEWS_MOMENTUM, "Diese Veröffentlichung wurde schon gehandelt")
            return None
        rng = tape.price_range(t_rel, t_rel + NEWS_MOM_START_MIN * 60.0)
        if rng is None:
            self._note(NEWS_MOMENTUM, "Keine Kursdaten zur Veröffentlichung")
            return None
        r_hi, r_lo = rng
        atr = f.atr
        edge = r_hi if side == "BUY" else r_lo
        beyond = (f.ask > r_hi + 0.05 * atr) if side == "BUY" else (f.bid < r_lo - 0.05 * atr)
        if not beyond:
            self._note(NEWS_MOMENTUM, f"Wartet auf Ausbruch der Release-Spanne {_de(r_lo, 2)}–{_de(r_hi, 2)}")
            return None
        if sgn * (f.mid - edge) > max(1.5 * atr, 0.5 * (r_hi - r_lo)):
            self._note(NEWS_MOMENTUM, "Ausbruch schon zu weit gelaufen")
            return None
        if sgn * f.mom_z < NEWS_MOM_Z:
            self._note(NEWS_MOMENTUM, f"Ausbruch ohne Momentum (mom_z {_de(f.mom_z, 1)} < 1,5)")
            return None
        entry = f.ask if side == "BUY" else f.bid
        mid_r = (r_hi + r_lo) / 2.0
        sl = max(1.5 * atr, sgn * (entry - mid_r) + 0.1 * atr, self._min_sl(f))
        if sl > 8.0 * atr:
            self._note(NEWS_MOMENTUM, "Release-Spanne zu groß für einen sinnvollen Stop")
            return None
        tp = max(2.0, ctx.min_rr) * sl
        raw = clip(0.60 + 0.20 * clip((sgn * f.mom_z - NEWS_MOM_Z) / 1.5, 0, 1) + 0.20 * clip(abs(bias), 0, 1), 0, 1)
        return raw, sl, tp, {"level": edge, "release": str(rel.get("title") or ""), "surprise": bias,
                             "setup_id": setup, "time_stop_min": TIME_STOP[NEWS_MOMENTUM], "trail_min_r": 0.3}

    # --- v3: News-Fade -------------------------------------------------------------------
    def _pre_atr(self, tape: Any, t_rel: float, fallback: float) -> float:
        key = (int(t_rel), tape.utc_offset)
        hit = self._cache.get("pre_atr")
        if hit is not None and hit[0] == key:
            return hit[1]
        rows = tape.bars_between(t_rel - 15 * 60.0, t_rel // 60 * 60)
        val = sum(r[2] - r[3] for r in rows[-14:]) / len(rows[-14:]) if len(rows) >= 5 else 0.0
        val = val if val > 0 else fallback
        self._cache["pre_atr"] = (key, val)
        return val

    def _news_fade(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        rel = release_of(ctx.news)
        tape = ctx.tape
        if rel is None or tape is None:
            return None
        t_rel = float(rel["time"])
        mins = (ctx.now - t_rel) / 60.0
        if mins < 0.5 or mins > FADE_WINDOW_MIN:
            return None
        setup = f"newsfade|{int(t_rel)}"
        if setup in ctx.used:
            self._note(NEWS_FADE, "Diese Meldung wurde schon gehandelt")
            return None
        p0 = tape.price_at(t_rel)
        spike = tape.price_range(t_rel, min(ctx.now, t_rel + FADE_SPIKE_MIN * 60.0))
        whole = tape.price_range(t_rel, ctx.now)
        if p0 is None or spike is None or whole is None:
            self._note(NEWS_FADE, "Keine Kursdaten zur Meldung")
            return None
        atr_ref = self._pre_atr(tape, t_rel, f.atr)
        # SELL = eine Aufwärts-Übertreibung zurückhandeln, BUY = eine Abwärts-Übertreibung
        move = (spike[0] - p0) if side == "SELL" else (p0 - spike[1])
        if move <= FADE_SPIKE_ATR * atr_ref:
            if side == "SELL":
                self._note(NEWS_FADE, "Keine Übertreibung (> 2,5 ATR in 3 Min)")
            return None
        ext = whole[0] if side == "SELL" else whole[1]
        move = abs(ext - p0)
        sgn = 1.0 if side == "BUY" else -1.0
        biases = []
        for b in (rel.get("surprise_bias"), getattr(ctx.news, "bias", 0.0)):
            try:
                biases.append(float(b or 0.0))
            except (TypeError, ValueError):
                pass
        if any(-sgn * b >= FADE_BIAS_BLOCK for b in biases):
            self._note(NEWS_FADE, "Nicht gegen eine starke News-Tendenz")
            return None
        atr = f.atr
        price = f.mid
        off_ext = sgn * (price - ext)              # wie weit schon vom Extrem weg (in unsere Richtung)
        if off_ext < 0.25 * atr:
            self._note(NEWS_FADE, "Übertreibung erkannt – wartet auf Erschöpfung")
            return None
        if off_ext / move >= 0.30:
            self._note(NEWS_FADE, "Schon zu weit zurückgelaufen")
            return None
        if sgn * f.mom_z <= 0 or sgn * f.imb_fast < 0.2:
            self._note(NEWS_FADE, "Übertreibung erkannt – Momentum dreht noch nicht")
            return None
        entry = f.ask if side == "BUY" else f.bid
        stop_px = ext - sgn * 0.3 * atr
        sl = max(sgn * (entry - stop_px), 0.5 * atr, self._min_sl(f))
        tp = sgn * ((ext + sgn * 0.382 * move) - entry)
        if tp < ctx.min_rr * sl:
            tp = sgn * ((ext + sgn * 0.5 * move) - entry)
        if tp <= 0:
            return None
        raw = clip(0.60 + 0.15 * clip((move / atr_ref - FADE_SPIKE_ATR) / 2.5, 0, 1)
                   + 0.15 * clip(sgn * f.imb_fast, 0, 1) + 0.10 * clip(sgn * f.mom_z / 1.5, 0, 1), 0, 1)
        return raw, sl, tp, {"level": ext, "release": str(rel.get("title") or ""), "spike": round(move, 3),
                             "setup_id": setup, "time_stop_min": TIME_STOP[NEWS_FADE]}

    # --- Ensemble -----------------------------------------------------------------
    def evaluate(self, f: Features, prof: Profile, ctx: Optional[MarketContext] = None) -> Plan | None:
        s = Scores(regime="TREND" if f.er >= 0.45 else "RANGE" if f.er <= 0.30 else "NEUTRAL")
        self.last = s
        if not f.ready:
            # Nach jedem Trade wird das Breakout-Fenster bewusst neu aufgebaut
            s.blocked = "Neues Marktfenster nach Trade" if f.data_ready else "Warm-up"
            if ctx is not None:
                why = "Warm-up – Indikatoren laden" if not f.data_ready else "Neues Marktfenster nach Trade"
                for m in ALL_MODELS:
                    self.status[m] = {"route": False, "why": why if m in ctx.methods else "Aus (Einstellungen)",
                                      "score": 0.0}
            return None
        s.bo_long, s.bo_short = self._breakout(f, "BUY"), self._breakout(f, "SELL")
        s.mr_long, s.mr_short = self._reversion(f, "BUY"), self._reversion(f, "SELL")
        s.models = {BREAKOUT: (s.bo_long, s.bo_short), REVERSION: (s.mr_long, s.mr_short)}
        if ctx is None:
            return self._evaluate_legacy(f, prof, s)

        routes = route(prof, ctx)
        self._notes = {}
        cands: List[Tuple[str, str, float, float, float, float, dict]] = []
        legacy = {(BREAKOUT, "BUY"): s.bo_long, (BREAKOUT, "SELL"): s.bo_short,
                  (REVERSION, "BUY"): s.mr_long, (REVERSION, "SELL"): s.mr_short}
        fns = {PULLBACK: self._pullback, RANGE: self._range, NEWS_MOMENTUM: self._news_momentum,
               NEWS_FADE: self._news_fade}
        for m in ALL_MODELS:
            r = routes[m]
            scores = {"BUY": 0.0, "SELL": 0.0}
            if m in ctx.methods and r.weight > 0:
                for side in r.sides:
                    if m in (BREAKOUT, REVERSION):
                        raw = legacy[(m, side)]
                        if raw <= 0:
                            continue
                        sl, tp = self._legacy_sltp(m, f, prof)
                        det: dict = {}
                    else:
                        try:
                            res = fns[m](f, prof, ctx, side)
                        except Exception as exc:  # pragma: no cover - ein Modell darf nie den Bot stoppen
                            self._note(m, f"Fehler im Modell: {exc!r}"[:80])
                            res = None
                        if res is None:
                            continue
                        raw, sl, tp, det = res
                    scores[side] = raw
                    det = dict(det)
                    det["risk_factor"] = r.risk
                    cands.append((side, m, raw * r.weight, raw, sl, tp, det))
            if m not in (BREAKOUT, REVERSION):
                s.models[m] = (scores["BUY"], scores["SELL"])
            active = m in ctx.methods and r.weight > 0
            if active:
                why = " · ".join(x for x in (self._notes.get(m, ""), r.why) if x) or "Aktiv – wartet auf Signal"
            else:
                why = r.why
            self.status[m] = {"route": active, "why": why, "score": round(max(scores.values()), 3),
                              "risk_factor": r.risk if active else None}
        if not cands:
            return None
        side, model, weighted, raw, sl, tp, det = max(cands, key=lambda c: c[2])
        min_score = self.cfg.min_signal_score if self.cfg.min_signal_score is not None else prof.min_score
        if weighted < min_score:
            return None
        return self._finish(f, prof, s, side, model, weighted, raw, sl, tp, det)

    def _finish(self, f: Features, prof: Profile, s: Scores, side: str, model: str, weighted: float, raw: float,
                sl: float, tp: float, det: dict) -> Plan:
        # --- Kosten-Filter (Spread relativ zur erwarteten Bewegung) ----------------
        max_cost = self.cfg.max_cost_ratio if self.cfg.max_cost_ratio is not None else prof.max_cost
        s.cost = f.spread / tp if tp > 0 else 9.9
        if s.cost > max_cost:
            s.blocked = "Spread/Ziel zu teuer"
            return Plan(side, model, raw, sl, tp, {"cost": s.cost}, blocked=s.blocked)
        if f.spread_z > self.cfg.spread_spike_z:
            s.blocked = "Spread-Spitze"
            return Plan(side, model, raw, sl, tp, {"spread_z": f.spread_z}, blocked=s.blocked)
        details = {
            "weighted": weighted, "atr": f.atr, "er": f.er, "mom_z": f.mom_z, "imb": f.imb,
            "bb_z": f.bb_z, "cost": s.cost, "spread_z": f.spread_z,
            # gebrochene Marke (Ausbruch) bzw. Referenzkurs - für die Bestätigung im TradeGovernor
            "level": (f.hi if side == "BUY" else f.lo) if model == BREAKOUT else None,
            "ref": f.bid if side == "BUY" else f.ask,
        }
        details.update(det)
        return Plan(side, model, raw, sl, tp, details)

    def _evaluate_legacy(self, f: Features, prof: Profile, s: Scores) -> Plan | None:
        """v2-Verhalten (ohne Kontext): nur Breakout/Reversion mit Profil-Gewichten."""
        cands = [
            ("BUY", BREAKOUT, s.bo_long * prof.w_breakout, s.bo_long),
            ("SELL", BREAKOUT, s.bo_short * prof.w_breakout, s.bo_short),
            ("BUY", REVERSION, s.mr_long * prof.w_reversion, s.mr_long),
            ("SELL", REVERSION, s.mr_short * prof.w_reversion, s.mr_short),
        ]
        side, model, weighted, raw = max(cands, key=lambda c: c[2])
        min_score = self.cfg.min_signal_score if self.cfg.min_signal_score is not None else prof.min_score
        if weighted < min_score:
            return None
        sl, tp = self._legacy_sltp(model, f, prof)
        return self._finish(f, prof, s, side, model, weighted, raw, sl, tp, {})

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
    Pullback / News-Fade: Rücksetzer- bzw. Spitzen-Extrem (level) bleibt unberührt, die Drehung
               (imb_fast) bleibt sichtbar, nicht mehr als ein halber Stop gegen uns.
    Range-Ausbruch / News-Momentum: Kurs bleibt jenseits der Range- bzw. Release-Marke (level);
               News-Momentum zusätzlich Momentum weiter in Richtung.
    Immer: Indikatoren bereit, keine Spread-Spitze."""
    if not f.data_ready or f.spread_z > spike_z:
        return False
    sgn = 1.0 if side == "BUY" else -1.0
    price = f.bid if side == "BUY" else f.ask
    not_worse = True if ref is None else sgn * (price - ref) > -0.5 * sl_dist
    if model == BREAKOUT:
        if level is None:
            return False
        beyond = f.ask > level if side == "BUY" else f.bid < level
        return beyond and sgn * f.mom_z > 0
    if model == REVERSION:
        stretched = -sgn * f.bb_z >= 0.75 * mr_z
        turning = sgn * f.imb_fast > 0
        return stretched and turning and not_worse
    if model in (PULLBACK, NEWS_FADE):
        intact = True if level is None else sgn * (f.mid - level) > 0
        return intact and sgn * f.imb_fast > 0 and not_worse
    if model in (RANGE, NEWS_MOMENTUM):
        if level is None:
            return False
        beyond = sgn * (f.mid - level) > 0
        return beyond and not_worse and (model == RANGE or sgn * f.mom_z > 0)
    return False
