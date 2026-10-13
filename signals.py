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
import math
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, FrozenSet, List, Optional, Tuple

from indicators import Features, clip
from regime import Profile

try:
    from zoneinfo import ZoneInfo

    _LON: Any = ZoneInfo("Europe/London")
    _NY: Any = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - ohne tz-Datenbank: London = UTC (Winterzeit), NY = UTC-5
    _LON = timezone.utc
    _NY = timezone(timedelta(hours=-5))

# --- Modellnamen (stabil: Schatten-Datei, Journal, UI) ---------------------------
BREAKOUT = "Breakout"
REVERSION = "Reversion"
PULLBACK = "Pullback"
RANGE = "Range-Ausbruch"
NEWS_MOMENTUM = "News-Momentum"
NEWS_FADE = "News-Fade"
# v4
SWEEP = "Liquiditäts-Sweep"
SQUEEZE = "Squeeze-Ausbruch"
TREND_DIP = "Trend-Dip"
SESSION_MEAN = "Sitzungs-Mittel"
NY_OPEN = "NY-Eröffnung"
LEVEL = "Marken-Abpraller"
INSIDE_BAR = "Inside-Bar"
DIVERGENCE = "RSI-Divergenz"
ALL_MODELS: Tuple[str, ...] = (BREAKOUT, REVERSION, PULLBACK, RANGE, SWEEP, SQUEEZE, TREND_DIP, SESSION_MEAN,
                               NY_OPEN, LEVEL, INSIDE_BAR, DIVERGENCE, NEWS_MOMENTUM, NEWS_FADE)
NEWS_MODELS: FrozenSet[str] = frozenset((NEWS_MOMENTUM, NEWS_FADE))
# Trendfilter (guard.py): Trendfolge-Methoden nur MIT dem Trend (M15 bzw. M5+M15),
# alle anderen (Umkehr/Ausbruch aus Spannen) nur nie GEGEN einen klaren M15-Trend.
TREND_FOLLOW: FrozenSet[str] = frozenset((BREAKOUT, PULLBACK, TREND_DIP, INSIDE_BAR))
NOT_AGAINST_M15: FrozenSet[str] = frozenset((REVERSION, RANGE, SWEEP, SQUEEZE, SESSION_MEAN, NY_OPEN, LEVEL,
                                             DIVERGENCE))
MODEL_LABELS = {
    BREAKOUT: "Ausbruch", REVERSION: "Rückkehr zum Mittelwert", PULLBACK: "Pullback im Trend",
    RANGE: "Asien-Range-Ausbruch", NEWS_MOMENTUM: "News-Momentum", NEWS_FADE: "News-Fade (Überreaktion)",
    SWEEP: "Stop-Jagd-Umkehr (Liquiditäts-Sweep)", SQUEEZE: "Ausbruch nach Ruhephase (Squeeze)",
    TREND_DIP: "Kurzer Dip im Trend (RSI-2)", SESSION_MEAN: "Rückkehr zum Sitzungs-Mittel",
    NY_OPEN: "Ausbruch der NY-Eröffnung", LEVEL: "Abpraller an runder Marke / Pivot",
    INSIDE_BAR: "Inside-Bar-Ausbruch (M5)", DIVERGENCE: "RSI-Divergenz (Umkehr)",
}
# Config-Feld je Methode (METHOD_* in .env / Einstellungen)
METHOD_FIELDS = {
    BREAKOUT: "method_breakout", REVERSION: "method_reversion", PULLBACK: "method_pullback",
    RANGE: "method_range", NEWS_MOMENTUM: "method_news_momentum", NEWS_FADE: "method_news_fade",
    SWEEP: "method_sweep", SQUEEZE: "method_squeeze", TREND_DIP: "method_trend_dip",
    SESSION_MEAN: "method_session_mean", NY_OPEN: "method_ny_open", LEVEL: "method_level",
    INSIDE_BAR: "method_inside_bar", DIVERGENCE: "method_divergence",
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
TIME_STOP = {PULLBACK: 15.0, RANGE: 45.0, NEWS_MOMENTUM: 20.0, NEWS_FADE: 15.0,   # Minuten
             SWEEP: 20.0, SQUEEZE: 25.0, TREND_DIP: 15.0, SESSION_MEAN: 30.0, NY_OPEN: 45.0, LEVEL: 15.0,
             INSIDE_BAR: 20.0, DIVERGENCE: 20.0}
# v4: Gewicht und Einsatz-Faktor je Sitzung (fehlt eine Sitzung = Methode ruht dort)
SESSION_WEIGHTS: Dict[str, Dict[str, Tuple[float, float]]] = {
    SWEEP: {"ASIA": (0.7, NIGHT_RISK), "LONDON": (1.0, 1.0), "OVERLAP": (1.0, 1.0), "NY": (1.0, 1.0)},
    SQUEEZE: {"LONDON": (1.0, 1.0), "OVERLAP": (0.9, 1.0), "NY": (0.9, 1.0)},
    TREND_DIP: {"ASIA": (0.6, NIGHT_RISK), "LONDON": (1.0, 1.0), "OVERLAP": (1.0, 1.0), "NY": (0.9, 1.0)},
    SESSION_MEAN: {"ASIA": (0.9, NIGHT_RISK), "LONDON": (0.8, 1.0), "OVERLAP": (0.7, 1.0), "NY": (0.8, 1.0)},
    LEVEL: {"ASIA": (0.8, NIGHT_RISK), "LONDON": (0.9, 1.0), "OVERLAP": (0.9, 1.0), "NY": (0.9, 1.0)},
    INSIDE_BAR: {"LONDON": (0.9, 1.0), "OVERLAP": (0.9, 1.0), "NY": (0.9, 1.0)},
    DIVERGENCE: {"ASIA": (0.8, NIGHT_RISK), "LONDON": (0.85, 1.0), "OVERLAP": (0.85, 1.0), "NY": (0.85, 1.0)},
}
NIGHT_REST_WHY = "Nacht: Ausbrüche ruhen"
# Konsens: zeigen weitere Methoden in dieselbe Richtung, steigt der Score des besten Signals
CONFLUENCE_BONUS = 0.04      # je zustimmender Methode (max. 3)
CONFLICT_MALUS = 0.06        # je Methode mit Gegen-Signal (max. 2)
NY_OR_START, NY_OR_END, NY_TRADE_END = (9, 30), (9, 45), (11, 30)   # New-York-Zeit
SWEEP_LEVEL_WEIGHT = {"Vortag": 1.0, "Asien": 0.8, "60 Min": 0.5}
REV_MIN_SL_ATR = 1.5         # Umkehr-Methoden: Stop mind. 1,5 ATR (Gold rauscht in 15 Min oft > 2 ATR)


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


def ny_window(now_utc: float) -> Tuple[float, float, float, str]:
    """(09:30, 09:45, 11:30 New York) als UTC-Zeitstempel + Datum (NY) für now."""
    ny = datetime.fromtimestamp(now_utc, _NY)
    day = ny.date()

    def at(hm: Tuple[int, int]) -> float:
        return datetime(day.year, day.month, day.day, hm[0], hm[1], tzinfo=_NY).timestamp()
    return at(NY_OR_START), at(NY_OR_END), at(NY_TRADE_END), day.isoformat()


def rsi_series(closes: List[float], period: int) -> List[Optional[float]]:
    """RSI nach Wilder für jede Schlusskurs-Position (None, solange zu wenig Daten)."""
    out: List[Optional[float]] = [None] * len(closes)
    if period <= 0 or len(closes) <= period:
        return out
    gain = loss = 0.0
    for i in range(1, period + 1):
        d = closes[i] - closes[i - 1]
        gain += max(d, 0.0)
        loss += max(-d, 0.0)
    ag, al = gain / period, loss / period

    def val(a: float, b: float) -> float:
        if b <= 1e-12:
            return 50.0 if a <= 1e-12 else 100.0
        return 100.0 - 100.0 / (1.0 + a / b)
    out[period] = val(ag, al)
    for i in range(period + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        ag = (ag * (period - 1) + max(d, 0.0)) / period
        al = (al * (period - 1) + max(-d, 0.0)) / period
        out[i] = val(ag, al)
    return out


def _true_ranges(rows: List[tuple]) -> List[float]:
    out = []
    for i, r in enumerate(rows):
        if i == 0:
            out.append(r[2] - r[3])
        else:
            pc = rows[i - 1][4]
            out.append(max(r[2] - r[3], abs(r[2] - pc), abs(r[3] - pc)))
    return out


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
    _n930, n945, n1130, _nd = ny_window(ctx.now)
    in_ny_window = n945 <= ctx.now < n1130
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
        if m == NY_OPEN:
            r = Route(1.0) if in_ny_window else \
                Route(0.0, why="Nur 09:45–11:30 Uhr New York (Ausbruch der Eröffnungs-Spanne)")
        elif m in SESSION_WEIGHTS:
            w = SESSION_WEIGHTS[m].get(prof.key)
            if w is None or w[0] <= 0:
                r = Route(0.0, why=NIGHT_REST_WHY if night else f"{prof.label}: ruht")
            else:
                r = Route(w[0], w[1], why="Nacht: halber Einsatz" if w[1] < 1.0 else "")
        elif m == RANGE:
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
        if sl > 8.0 * atr:
            self._note(RANGE, "Asien-Range zu breit für einen sinnvollen Stop")
            return None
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

    # --- v4: gemeinsame Kerzen-Daten (je abgeschlossener M1-Kerze einmal berechnet) ----------
    def _rows(self, tape: Any, n: int = 300) -> List[tuple]:
        key = (tape.closed_count, tape.utc_offset)
        hit = self._cache.get("rows")
        if hit is None or hit[0] != key:
            hit = (key, tape.last_closed(300))
            self._cache["rows"] = hit
        return hit[1][-n:]

    def _bar_atr(self, rows: List[tuple], n: int = 14) -> float:
        tr = _true_ranges(rows[-(n + 1):])[1:]
        return sum(tr) / len(tr) if tr else 0.0

    def _prev_day(self, ctx: MarketContext) -> Optional[Dict[str, float]]:
        """Hoch/Tief/Schluss des letzten Handelstags (Tageswechsel 17:00 New York)."""
        tape = ctx.tape
        ny = datetime.fromtimestamp(ctx.now, _NY)
        start = datetime(ny.year, ny.month, ny.day, 17, 0, tzinfo=_NY)
        if ny.hour < 17:
            start -= timedelta(days=1)
        t_start = start.timestamp()
        key = (int(t_start), tape.utc_offset, tape.closed_count if ctx.now - t_start < 600 else -1)
        hit = self._cache.get("pday")
        if hit is not None and hit[0] == key:
            return hit[1]
        rows = tape.bars_between(t_start - 4 * 86400.0, t_start)
        res = None
        if rows:
            last_t = rows[-1][0]
            day = [r for r in rows if r[0] > last_t - 86400.0]
            if len(day) >= 300:
                res = {"hi": max(r[2] for r in day), "lo": min(r[3] for r in day), "close": day[-1][4]}
        self._cache["pday"] = (key, res)
        return res

    @staticmethod
    def _turn_ok(f: Features, sgn: float, imb: float = 0.2) -> bool:
        return sgn * f.imb_fast >= imb and sgn * f.mom_z >= -0.3

    @staticmethod
    def _confirm_bar(rows: List[tuple], sgn: float) -> bool:
        """Bestätigungs-Kerze: letzte M1-Kerze schließt in Handelsrichtung (BUY: Schluss > Eröffnung und
        über dem Schluss der Kerze davor)."""
        if len(rows) < 2:
            return False
        b, p = rows[-1], rows[-2]
        return sgn * (b[4] - b[1]) > 0 and sgn * (b[4] - p[4]) > 0

    # --- v4: Liquiditäts-Sweep (Stop-Jagd-Umkehr) ------------------------------------------------
    def _sweep(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        tape = ctx.tape
        if tape is None:
            return None
        rows = self._rows(tape, 70)
        if len(rows) < 40:
            self._note(SWEEP, "Zu wenig M1-Kerzen")
            return None
        atr = f.atr
        sgn = 1.0 if side == "BUY" else -1.0
        # BUY = Tief wurde kurz unterschritten und zurückerobert, SELL = Hoch kurz überschritten
        levels: List[Tuple[str, float]] = []
        pd = self._prev_day(ctx)
        if pd:
            levels.append(("Vortag", pd["lo"] if side == "BUY" else pd["hi"]))
        info = self._asian(ctx) if ctx.now >= range_window(ctx.now)[1] else None
        if info and info.get("ok"):
            levels.append(("Asien", info["lo"] if side == "BUY" else info["hi"]))
        base = rows[-63:-3]
        levels.append(("60 Min", min(r[3] for r in base) if side == "BUY" else max(r[2] for r in base)))
        last3 = rows[-3:]
        cur = tape.current()
        ext = min(r[3] for r in last3) if side == "BUY" else max(r[2] for r in last3)
        if cur:
            ext = min(ext, cur[3]) if side == "BUY" else max(ext, cur[2])
        close = rows[-1][4]
        best = None
        for name, lvl in levels:
            poke = sgn * (lvl - ext)                       # wie weit über/unter die Marke gestochen
            if poke < 0.05 * atr or poke > 1.5 * atr:
                continue
            before = rows[-33:-3]
            if side == "BUY":
                intact = all(r[3] >= lvl - 0.05 * atr for r in before)
            else:
                intact = all(r[2] <= lvl + 0.05 * atr for r in before)
            if name != "60 Min" and not intact:
                continue
            back = sgn * (close - lvl)                     # Schlusskurs wieder auf der richtigen Seite?
            if back < 0.05 * atr:
                continue
            w = SWEEP_LEVEL_WEIGHT[name]
            if best is None or w > best[2]:
                best = (name, lvl, w, back)
        if best is None:
            self._note(SWEEP, "Keine Stop-Jagd an Vortag/Asien/60-Min-Marke")
            return None
        name, lvl, w, back = best
        price = f.mid
        if sgn * (price - lvl) <= 0:
            self._note(SWEEP, f"Sweep {name} erkannt – Kurs wieder jenseits der Marke")
            return None
        if sgn * (price - lvl) > 1.2 * atr:
            self._note(SWEEP, "Sweep schon zu weit gelaufen")
            return None
        if not self._turn_ok(f, sgn) or not self._confirm_bar(rows, sgn):
            self._note(SWEEP, f"Sweep {name} erkannt – wartet auf Bestätigungs-Kerze")
            return None
        setup = f"sweep|{name}|{lvl:.1f}|{side}"
        if setup in ctx.used:
            self._note(SWEEP, "Dieser Sweep wurde schon gehandelt")
            return None
        entry = f.ask if side == "BUY" else f.bid
        sl = max(sgn * (entry - ext) + 0.15 * atr, REV_MIN_SL_ATR * atr, self._min_sl(f))
        if sl > 3.0 * atr:
            self._note(SWEEP, "Sweep-Extrem zu weit weg für einen engen Stop")
            return None
        tp = max(ctx.min_rr * sl, 1.2 * atr)
        opp = max(r[2] for r in base) if side == "BUY" else min(r[3] for r in base)
        if sgn * (opp - entry) < 0.8 * tp:
            self._note(SWEEP, "Zu wenig Platz bis zur Gegenseite")
            return None
        raw = clip(0.58 + 0.12 * w + 0.15 * clip(back / (0.5 * atr), 0, 1) + 0.15 * clip(sgn * f.imb_fast, 0, 1), 0, 1)
        return raw, sl, tp, {"level": ext, "swept": lvl, "swept_name": name, "setup_id": setup,
                             "time_stop_min": TIME_STOP[SWEEP], "why": f"Stop-Jagd unter/über {name}-Marke"}

    # --- v4: Squeeze-Ausbruch ---------------------------------------------------------------------
    def _squeeze_box(self, tape: Any) -> Optional[Dict[str, float]]:
        key = (tape.closed_count, tape.utc_offset)
        hit = self._cache.get("sqz")
        if hit is not None and hit[0] == key:
            return hit[1]
        rows = self._rows(tape, 50)
        res = None
        if len(rows) >= 50:
            tr = _true_ranges(rows)
            n_sq = 0
            for k in range(len(rows) - 15, len(rows)):
                cl = [r[4] for r in rows[k - 19:k + 1]]
                mean = sum(cl) / 20.0
                sd = math.sqrt(sum((c - mean) ** 2 for c in cl) / 20.0)
                atr14 = sum(tr[k - 13:k + 1]) / 14.0
                if atr14 > 0 and 2.0 * sd < 1.5 * atr14:
                    n_sq += 1
            box = rows[-15:]
            res = {"n": n_sq, "hi": max(r[2] for r in box), "lo": min(r[3] for r in box)}
        self._cache["sqz"] = (key, res)
        return res

    def _squeeze(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        tape = ctx.tape
        if tape is None:
            return None
        box = self._squeeze_box(tape)
        if box is None:
            self._note(SQUEEZE, "Zu wenig M1-Kerzen")
            return None
        if box["n"] < 10:
            self._note(SQUEEZE, f"Keine Ruhephase ({box['n']}/15 Kerzen eng)")
            return None
        atr = f.atr
        hi, lo = box["hi"], box["lo"]
        h = hi - lo
        if h > 3.0 * atr or h <= 0:
            self._note(SQUEEZE, "Ruhephase zu breit")
            return None
        sgn = 1.0 if side == "BUY" else -1.0
        edge = hi if side == "BUY" else lo
        beyond = (f.ask > hi + 0.1 * atr) if side == "BUY" else (f.bid < lo - 0.1 * atr)
        if not beyond:
            self._note(SQUEEZE, f"Ruhephase {_de(lo, 2)}–{_de(hi, 2)} – wartet auf Ausbruch")
            return None
        if sgn * (f.mid - edge) > 1.0 * atr:
            self._note(SQUEEZE, "Ausbruch schon zu weit gelaufen")
            return None
        if sgn * f.mom_z < 1.0 or sgn * f.imb < 0.2:
            self._note(SQUEEZE, "Ausbruch ohne Schwung")
            return None
        setup = f"squeeze|{hi:.1f}|{lo:.1f}|{side}"
        if setup in ctx.used:
            return None
        entry = f.ask if side == "BUY" else f.bid
        sl = max(sgn * (entry - (hi + lo) / 2.0), 1.0 * atr, self._min_sl(f))
        if sl > 3.0 * atr:
            return None
        tp = max(ctx.min_rr * sl, 1.5 * h)
        raw = clip(0.60 + 0.15 * clip((sgn * f.mom_z - 1.0) / 1.5, 0, 1) + 0.15 * clip(sgn * f.imb, 0, 1)
                   + 0.10 * box["n"] / 15.0, 0, 1)
        return raw, sl, tp, {"level": edge, "box_hi": hi, "box_lo": lo, "setup_id": setup,
                             "time_stop_min": TIME_STOP[SQUEEZE], "trail_min_r": 0.3,
                             "why": f"Ausbruch nach {box['n']} ruhigen Minuten"}

    # --- v4: Trend-Dip (RSI-2 im Trend) -------------------------------------------------------------
    def _trend_dip(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        want = "UP" if side == "BUY" else "DOWN"
        m5, m15 = ctx.trend.get("m5"), ctx.trend.get("m15")
        if m5 != want or m15 != want:
            if not (m5 == m15 and m5 in ("UP", "DOWN")):
                self._note(TREND_DIP, "Kein gleichgerichteter M5/M15-Trend")
            return None
        tape, ema, a5 = ctx.tape, ctx.m5_ema, ctx.m5_atr
        if tape is None or not ema or not a5:
            self._note(TREND_DIP, "M5-Kerzen fehlen noch")
            return None
        rows = self._rows(tape, 30)
        if len(rows) < 20:
            return None
        rsi = rsi_series([r[4] for r in rows], 2)
        sgn = 1.0 if side == "BUY" else -1.0
        hit_i = None
        for i in (len(rows) - 1, len(rows) - 2):
            v = rsi[i]
            if v is not None and ((side == "BUY" and v <= 10.0) or (side == "SELL" and v >= 90.0)):
                hit_i = i
                break
        if hit_i is None:
            self._note(TREND_DIP, "Trend ok – wartet auf kurzen Dip (RSI-2)")
            return None
        rv = float(rsi[hit_i] or 50.0)
        atr = f.atr
        last3 = rows[-3:]
        ext = min(r[3] for r in last3) if side == "BUY" else max(r[2] for r in last3)
        if sgn * (f.mid - ema) < -1.0 * a5:
            self._note(TREND_DIP, "Dip zu tief – Trend wackelt")
            return None
        if not self._turn_ok(f, sgn) or sgn * f.mom_z < 0 or not self._confirm_bar(rows, sgn):
            self._note(TREND_DIP, "Dip erkannt – wartet auf Drehung (Bestätigungs-Kerze)")
            return None
        setup = f"dip|{int(rows[hit_i][0])}|{side}"
        if setup in ctx.used:
            return None
        entry = f.ask if side == "BUY" else f.bid
        sl = max(sgn * (entry - ext) + 0.1 * atr, REV_MIN_SL_ATR * atr, self._min_sl(f))
        if sl > 3.0 * atr:
            self._note(TREND_DIP, "Dip-Tief zu weit weg")
            return None
        tp = max(ctx.min_rr * sl, 1.2 * atr)
        depth = (10.0 - rv) / 10.0 if side == "BUY" else (rv - 90.0) / 10.0
        raw = clip(0.55 + 0.15 * clip(depth, 0, 1) + 0.15 * clip(sgn * f.imb_fast, 0, 1)
                   + 0.15 * clip(f.er / 0.5, 0, 1), 0, 1)
        return raw, sl, tp, {"level": ext, "rsi2": round(rv, 1), "setup_id": setup,
                             "time_stop_min": TIME_STOP[TREND_DIP], "why": f"RSI-2 bei {_de(rv, 0)} im Trend"}

    # --- v4: Rückkehr zum Sitzungs-Mittel (TWAP-Band) ------------------------------------------------
    def _twap(self, ctx: MarketContext) -> Optional[Dict[str, float]]:
        tape = ctx.tape
        anchors = []
        lon = london_time(ctx.now)
        ny = datetime.fromtimestamp(ctx.now, _NY)
        utc = datetime.fromtimestamp(ctx.now, timezone.utc)
        anchors.append(datetime(utc.year, utc.month, utc.day, 0, 0, tzinfo=timezone.utc).timestamp())
        anchors.append(datetime(lon.year, lon.month, lon.day, 7, 0, tzinfo=_LON).timestamp())
        anchors.append(datetime(ny.year, ny.month, ny.day, 8, 0, tzinfo=_NY).timestamp())
        ok = [a for a in anchors if a <= ctx.now - 30 * 60.0]
        if not ok:
            return None
        anchor = max(ok)
        key = (int(anchor), tape.closed_count, tape.utc_offset)
        hit = self._cache.get("twap")
        if hit is not None and hit[0] == key:
            return hit[1]
        rows = tape.bars_between(anchor, ctx.now)
        res = None
        if len(rows) >= 25:
            tp = [(r[2] + r[3] + r[4]) / 3.0 for r in rows]
            mean = sum(tp) / len(tp)
            sd = math.sqrt(sum((x - mean) ** 2 for x in tp) / len(tp))
            if sd > 0:
                res = {"mean": mean, "sd": sd, "n": len(rows), "anchor": anchor}
        self._cache["twap"] = (key, res)
        return res

    def _session_mean(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        tape = ctx.tape
        if tape is None:
            return None
        tw = self._twap(ctx)
        if tw is None:
            self._note(SESSION_MEAN, "Sitzungs-Mittel bildet sich noch")
            return None
        sgn = 1.0 if side == "BUY" else -1.0
        z = (f.mid - tw["mean"]) / tw["sd"]
        if -sgn * z < 2.0:
            self._note(SESSION_MEAN, f"Kurs nah am Sitzungs-Mittel (z {_de(z, 1)})")
            return None
        if -sgn * z > 4.0:
            self._note(SESSION_MEAN, "Zu weit weg – Trendtag, kein Rücklauf")
            return None
        if f.er > 0.40:
            self._note(SESSION_MEAN, "Zu starker Kurztrend")
            return None
        atr = f.atr
        rows = self._rows(tape, 5)
        if not self._turn_ok(f, sgn) or not self._confirm_bar(rows, sgn):
            self._note(SESSION_MEAN, "Gedehnt – wartet auf Drehung (Bestätigungs-Kerze)")
            return None
        cur = tape.current()
        pts = rows + ([cur] if cur else [])
        ext = min(r[3] for r in pts) if side == "BUY" else max(r[2] for r in pts)
        entry = f.ask if side == "BUY" else f.bid
        sl = max(sgn * (entry - ext) + 0.25 * atr, REV_MIN_SL_ATR * atr, self._min_sl(f))
        if sl > 3.5 * atr:
            return None
        tp = 0.8 * sgn * (tw["mean"] - entry)
        if tp < ctx.min_rr * sl:
            self._note(SESSION_MEAN, "Ziel (Sitzungs-Mittel) zu nah für den Stop")
            return None
        raw = clip(0.58 + 0.17 * clip((abs(z) - 2.0) / 1.5, 0, 1) + 0.15 * clip(sgn * f.imb_fast, 0, 1)
                   + 0.10 * clip((0.40 - f.er) / 0.3, 0, 1), 0, 1)
        return raw, sl, tp, {"level": ext, "twap": tw["mean"], "z": round(z, 2),
                             "time_stop_min": TIME_STOP[SESSION_MEAN],
                             "why": f"{_de(abs(z), 1)} Standardabw. vom Sitzungs-Mittel"}

    # --- v4: Ausbruch der NY-Eröffnung (Opening Range 09:30–09:45 New York) -------------------------
    def _ny_open(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        tape = ctx.tape
        if tape is None:
            return None
        t930, t945, t1130, day = ny_window(ctx.now)
        if not t945 <= ctx.now < t1130:
            return None
        key = (int(t930), tape.utc_offset)
        hit = self._cache.get("nyor")
        if hit is not None and hit[0] == key and hit[1] is not None:
            rng = hit[1]
        else:
            rows = tape.bars_between(t930, t945)
            rng = {"hi": max(r[2] for r in rows), "lo": min(r[3] for r in rows)} if len(rows) >= 12 else None
            self._cache["nyor"] = (key, rng)
        if rng is None:
            self._note(NY_OPEN, "Eröffnungs-Spanne unvollständig")
            return None
        atr = f.atr
        hi, lo = rng["hi"], rng["lo"]
        h = hi - lo
        if h < 0.8 * atr or h > 6.0 * atr:
            self._note(NY_OPEN, "Eröffnungs-Spanne zu eng/zu breit")
            return None
        sgn = 1.0 if side == "BUY" else -1.0
        setup = f"nyorb|{day}|{side}"
        if setup in ctx.used:
            self._note(NY_OPEN, "Heute schon gehandelt")
            return None
        edge = hi if side == "BUY" else lo
        rows = self._rows(tape, 2)
        if not rows or sgn * (rows[-1][4] - edge) < 0.05 * atr or sgn * (f.mid - edge) <= 0:
            self._note(NY_OPEN, f"Spanne {_de(lo, 2)}–{_de(hi, 2)} – wartet auf Schlusskurs außerhalb")
            return None
        if sgn * (f.mid - edge) > max(1.2 * atr, 0.5 * h):
            self._note(NY_OPEN, "Ausbruch schon zu weit gelaufen")
            return None
        if sgn * f.mom_z < 0.5:
            self._note(NY_OPEN, "Ausbruch ohne Schwung")
            return None
        entry = f.ask if side == "BUY" else f.bid
        sl = max(sgn * (entry - (hi + lo) / 2.0), 1.0 * atr, self._min_sl(f))
        if sl > 3.5 * atr:
            return None
        tp = max(ctx.min_rr * sl, 1.0 * h)
        raw = clip(0.62 + 0.18 * clip(sgn * f.mom_z / 2.0, 0, 1) + 0.10 * clip(sgn * f.imb, 0, 1)
                   + 0.10 * clip(f.er / 0.5, 0, 1), 0, 1)
        return raw, sl, tp, {"level": edge, "range_hi": hi, "range_lo": lo, "setup_id": setup,
                             "time_stop_min": TIME_STOP[NY_OPEN], "trail_min_r": 0.3,
                             "why": "Ausbruch der NY-Eröffnungs-Spanne"}

    # --- v4: Abpraller an runder Marke / Pivot --------------------------------------------------------
    def _level(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        tape = ctx.tape
        if tape is None:
            return None
        rows = self._rows(tape, 9)
        if len(rows) < 9:
            return None
        atr = f.atr
        sgn = 1.0 if side == "BUY" else -1.0
        bar = rows[-2]                                  # Ablehnungs-Kerze, rows[-1] = Bestätigung
        t, o, h, lo, c = bar
        rng = h - lo
        if rng < 0.5 * atr:
            self._note(LEVEL, "Keine Ablehnungs-Kerze")
            return None
        levels: List[Tuple[str, float, float]] = []
        base5 = math.floor(f.mid / 5.0) * 5.0
        for k in (-1, 0, 1, 2):
            v = base5 + 5.0 * k
            levels.append((f"{v:.0f}", v, 0.9 if abs(v % 10.0) < 1e-6 else 0.6))
        pd = self._prev_day(ctx)
        if pd:
            pp = (pd["hi"] + pd["lo"] + pd["close"]) / 3.0
            levels += [("Pivot", pp, 1.0), ("R1", 2 * pp - pd["lo"], 1.0), ("S1", 2 * pp - pd["hi"], 1.0)]
        wick = (min(o, c) - lo) if side == "BUY" else (h - max(o, c))
        ratio = wick / rng
        if ratio < 0.5:
            self._note(LEVEL, "Keine Ablehnungs-Kerze an einer Marke")
            return None
        tip = lo if side == "BUY" else h
        best = None
        for name, v, w in levels:
            touch = sgn * (v - tip)                         # BUY: Tief knapp an/unter der Marke
            if touch < -0.15 * atr or touch > 0.4 * atr:
                continue
            if sgn * (c - v) < 0.25 * atr:
                continue
            if any(sgn * (r[4] - v) < 0 for r in rows[-7:-2]):
                continue                                    # Marke muss von der richtigen Seite kommen
            if best is None or w > best[2]:
                best = (name, v, w)
        if best is None:
            self._note(LEVEL, "Keine runde Marke / kein Pivot in Reichweite")
            return None
        name, v, w = best
        if sgn * (f.mid - v) <= 0 or sgn * (f.mid - c) > 0.6 * atr:
            self._note(LEVEL, f"Abpraller an {name} – Kurs passt nicht mehr")
            return None
        if sgn * f.imb_fast < 0.15 or not self._confirm_bar(rows, sgn) or sgn * (rows[-1][4] - c) <= 0:
            self._note(LEVEL, f"Abpraller an {name} – wartet auf Bestätigungs-Kerze")
            return None
        setup = f"level|{name}|{v:.1f}|{int(t)}|{side}"
        if setup in ctx.used:
            return None
        entry = f.ask if side == "BUY" else f.bid
        sl = max(sgn * (entry - tip) + 0.15 * atr, REV_MIN_SL_ATR * atr, self._min_sl(f))
        if sl > 3.0 * atr:
            return None
        tp = max(ctx.min_rr * sl, 1.2 * atr)
        raw = clip(0.56 + 0.12 * w + 0.17 * clip((ratio - 0.5) / 0.4, 0, 1) + 0.15 * clip(sgn * f.imb_fast, 0, 1), 0, 1)
        return raw, sl, tp, {"level": tip, "mark": v, "mark_name": name, "setup_id": setup,
                             "time_stop_min": TIME_STOP[LEVEL], "why": f"Abpraller an {name}"}

    # --- v4: Inside-Bar-Ausbruch (M5) -------------------------------------------------------------
    def _m5_bars(self, tape: Any) -> List[Tuple[float, float, float, float, float]]:
        key = (tape.closed_count, tape.utc_offset)
        hit = self._cache.get("m5")
        if hit is not None and hit[0] == key:
            return hit[1]
        groups: Dict[int, List[tuple]] = {}
        for r in self._rows(tape, 40):
            groups.setdefault(int(r[0] // 300), []).append(r)
        out = []
        for g in sorted(groups):
            rs = groups[g]
            if len(rs) >= 4 and int(rs[-1][0]) % 300 == 240:
                out.append((g * 300.0, rs[0][1], max(r[2] for r in rs), min(r[3] for r in rs), rs[-1][4]))
        self._cache["m5"] = (key, out)
        return out

    def _inside_bar(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        want = "UP" if side == "BUY" else "DOWN"
        m5, m15 = ctx.trend.get("m5"), ctx.trend.get("m15")
        if m5 != want or m15 != want:
            if not (m5 == m15 and m5 in ("UP", "DOWN")):
                self._note(INSIDE_BAR, "Kein gleichgerichteter M5/M15-Trend")
            return None
        tape = ctx.tape
        if tape is None:
            return None
        bars = self._m5_bars(tape)
        if len(bars) < 2:
            return None
        mother, inside = bars[-2], bars[-1]
        if ctx.now > inside[0] + 300.0 + 600.0:
            self._note(INSIDE_BAR, "Keine frische Inside-Bar (M5)")
            return None
        m_rng = mother[2] - mother[3]
        i_rng = inside[2] - inside[3]
        a5 = ctx.m5_atr or 0.0
        if not (inside[2] <= mother[2] and inside[3] >= mother[3]) or m_rng <= 0 or i_rng > 0.6 * m_rng \
                or (a5 and m_rng < 0.8 * a5):
            self._note(INSIDE_BAR, "Keine Inside-Bar (M5)")
            return None
        atr = f.atr
        sgn = 1.0 if side == "BUY" else -1.0
        edge = inside[2] if side == "BUY" else inside[3]
        beyond = (f.ask > edge + 0.05 * atr) if side == "BUY" else (f.bid < edge - 0.05 * atr)
        if not beyond:
            self._note(INSIDE_BAR, "Inside-Bar – wartet auf Ausbruch")
            return None
        if sgn * (f.mid - edge) > 1.0 * atr or sgn * f.mom_z < 0.5 or sgn * f.imb < 0.1:
            self._note(INSIDE_BAR, "Ausbruch ohne Schwung oder zu weit")
            return None
        setup = f"ib|{int(inside[0])}|{side}"
        if setup in ctx.used:
            return None
        entry = f.ask if side == "BUY" else f.bid
        stop_px = inside[3] - 0.1 * atr if side == "BUY" else inside[2] + 0.1 * atr
        sl = max(sgn * (entry - stop_px), 1.0 * atr, self._min_sl(f))
        if sl > 3.0 * atr:
            return None
        tp = max(ctx.min_rr * sl, m_rng)
        raw = clip(0.58 + 0.17 * clip(sgn * f.mom_z / 2.0, 0, 1) + 0.15 * clip(sgn * f.imb, 0, 1)
                   + 0.10 * clip(1.0 - i_rng / m_rng, 0, 1), 0, 1)
        return raw, sl, tp, {"level": edge, "setup_id": setup, "time_stop_min": TIME_STOP[INSIDE_BAR],
                             "trail_min_r": 0.3, "why": "Ausbruch aus M5-Inside-Bar im Trend"}

    # --- v4: RSI-Divergenz ----------------------------------------------------------------------------
    def _divergence(self, f: Features, prof: Profile, ctx: MarketContext, side: str) -> Optional[Tuple]:
        tape = ctx.tape
        if tape is None:
            return None
        rows = self._rows(tape, 60)
        if len(rows) < 60:
            return None
        key = (tape.closed_count, tape.utc_offset, side)
        hit = self._cache.get("div:" + side)
        if hit is not None and hit[0] == key:
            div = hit[1]
        else:
            rsi = rsi_series([r[4] for r in rows], 14)
            div = None
            n = len(rows)
            sel = (lambda r: r[3]) if side == "BUY" else (lambda r: -r[2])     # kleiner = extremer
            recent = range(n - 5, n)
            i2 = min(recent, key=lambda i: sel(rows[i]))
            older = range(n - 40, n - 8)
            i1 = min(older, key=lambda i: sel(rows[i]))
            r1, r2 = rsi[i1], rsi[i2]
            new_ext = sel(rows[i2]) <= min(sel(rows[i]) for i in range(n - 40, n - 5))
            if r1 is not None and r2 is not None and new_ext:
                if side == "BUY" and r1 <= 35.0 and r2 >= r1 + 5.0:
                    div = (i2, r1, r2)
                elif side == "SELL" and r1 >= 65.0 and r2 <= r1 - 5.0:
                    div = (i2, r1, r2)
            if div is not None:
                div = (rows[div[0]], div[1], div[2])
            self._cache["div:" + side] = (key, div)
        if div is None:
            self._note(DIVERGENCE, "Keine RSI-Divergenz")
            return None
        bar, r1, r2 = div
        atr = f.atr
        sgn = 1.0 if side == "BUY" else -1.0
        ext = bar[3] if side == "BUY" else bar[2]
        if sgn * (f.mid - bar[4]) < 0.2 * atr:
            self._note(DIVERGENCE, "Divergenz erkannt – wartet auf Drehung")
            return None
        if not self._turn_ok(f, sgn) or sgn * f.mom_z < 0 or not self._confirm_bar(rows, sgn):
            self._note(DIVERGENCE, "Divergenz erkannt – wartet auf Bestätigungs-Kerze")
            return None
        setup = f"div|{int(bar[0])}|{side}"
        if setup in ctx.used:
            return None
        entry = f.ask if side == "BUY" else f.bid
        sl = max(sgn * (entry - ext) + 0.15 * atr, REV_MIN_SL_ATR * atr, self._min_sl(f))
        if sl > 3.5 * atr:
            return None
        tp = max(ctx.min_rr * sl, 1.5 * atr)
        raw = clip(0.56 + 0.20 * clip((abs(r2 - r1) - 5.0) / 15.0, 0, 1) + 0.14 * clip(sgn * f.imb_fast, 0, 1)
                   + 0.10 * (1.0 if f.er < 0.45 else 0.0), 0, 1)
        return raw, sl, tp, {"level": ext, "rsi_old": round(r1, 1), "rsi_new": round(r2, 1), "setup_id": setup,
                             "time_stop_min": TIME_STOP[DIVERGENCE],
                             "why": f"RSI-Divergenz ({_de(r1, 0)} → {_de(r2, 0)})"}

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
               NEWS_FADE: self._news_fade, SWEEP: self._sweep, SQUEEZE: self._squeeze, TREND_DIP: self._trend_dip,
               SESSION_MEAN: self._session_mean, NY_OPEN: self._ny_open, LEVEL: self._level,
               INSIDE_BAR: self._inside_bar, DIVERGENCE: self._divergence}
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
        # Konsens: weitere Methoden in dieselbe Richtung heben den Score (max. +0,12),
        # Gegen-Signale anderer Methoden senken ihn (max. -0,12).
        by_side = {"BUY": {c[1] for c in cands if c[0] == "BUY"}, "SELL": {c[1] for c in cands if c[0] == "SELL"}}
        best = None
        for c in cands:
            agree = sorted(by_side[c[0]] - {c[1]})
            oppose = sorted(by_side["SELL" if c[0] == "BUY" else "BUY"] - {c[1]})
            adj = c[2] + CONFLUENCE_BONUS * min(3, len(agree)) - CONFLICT_MALUS * min(2, len(oppose))
            if best is None or adj > best[0]:
                best = (adj, c, agree, oppose)
        adj, (side, model, weighted, raw, sl, tp, det), agree, oppose = best
        det = dict(det)
        det.update(confluence=agree, opposed=oppose, base_weighted=round(weighted, 3))
        weighted = clip(adj, 0, 1)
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
        details["max_cost"] = max_cost
        if not details.get("why"):
            details["why"] = self._default_why(model, side, f, details)
        return Plan(side, model, raw, sl, tp, details)

    @staticmethod
    def _default_why(model: str, side: str, f: Features, d: dict) -> str:
        """Kurzer deutscher Auslöser-Text für die älteren Methoden (Anzeige "Auslöser")."""
        up = side == "BUY"
        if model == BREAKOUT:
            return f"Ausbruch {'über das Hoch' if up else 'unter das Tief'} mit Schwung (Momentum {_de(f.mom_z, 1)})"
        if model == REVERSION:
            return f"Übertreibung {'nach unten' if up else 'nach oben'} (Bollinger-Z {_de(f.bb_z, 1)}) dreht"
        if model == PULLBACK:
            return "Rücksetzer zur EMA20 (M5) im Trend dreht"
        if model == RANGE:
            return f"Asien-Range-Ausbruch ({d.get('confirm') or 'bestätigt'})"
        if model in NEWS_MODELS:
            rel = str(d.get("release") or "Nachricht")
            return (f"Nach {rel}: in Richtung der Überraschung" if model == NEWS_MOMENTUM
                    else f"Nach {rel}: Überreaktion zurück")
        return MODEL_LABELS.get(model, model)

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
    if model in (PULLBACK, NEWS_FADE, SWEEP, TREND_DIP, SESSION_MEAN, LEVEL, DIVERGENCE):
        intact = True if level is None else sgn * (f.mid - level) > 0
        return intact and sgn * f.imb_fast > 0 and not_worse
    if model in (RANGE, NEWS_MOMENTUM, SQUEEZE, NY_OPEN, INSIDE_BAR):
        if level is None:
            return False
        beyond = sgn * (f.mid - level) > 0
        return beyond and not_worse and (model in (RANGE, NY_OPEN) or sgn * f.mom_z > 0)
    return False
