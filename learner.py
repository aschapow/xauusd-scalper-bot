from __future__ import annotations

# learner.py - "Lernen aus Erfahrung" (v5), reines Python, kein numpy.
#
# Jedes bestätigte Signal, das auch einen Schattentrade öffnet, wird als "Erfahrung" Tick für Tick
# mitverfolgt - mit 20 SL/TP-Varianten (SL x {0,75; 1; 1,25; 1,5}, TP x {0,75; 1; 1,25; 1,5; 2}), die
# genau wie die Live-Verwaltung behandelt werden (Einstand, Trailing, Zeit-Stopp unter 0,25 R, harte
# Obergrenze, News-Schließen), plus eine 21. "einfache" Basis, die das ShadowBook exakt kopiert.
# Alle Entscheidungen rechnen in Budget-R (Geld / Risiko-Budget inkl. Spread und Schlupf).
#
# Was daraus gelernt wird (ehrlich, robust, begrenzt - Regeln siehe ADDENDUM §6-§10):
#   * Sperre / halber Einsatz für eine Lage (Sitzung, Trend, Marktlage, Spread), in der eine Methode
#     nachweislich verliert (strenge Beweis-Hürde, Kontrast zum Rest, Erklär-Weg-Logik, Hysterese).
#   * Methode insgesamt schwach -> halber Einsatz (nie Sperre).
#   * SL/TP-Faktoren nur aus {1; 1,25; 1,5} mit TP-Faktor >= SL-Faktor (CRV und Kosten werden nie
#     schlechter), erst nach einer vorausschauenden Probe über 20 Erfahrungen, schnelle Rückkehr.
#   * Treffer-Modell (logistische Regression mit Versatz): darf Signale nur strenger machen.
#   Positives wird nur angezeigt ("nur Info") und lockert nie eine Regel.
#
# Öffentliche Schnittstelle (Vertrag): Advice, Learner(path, enabled, adjust_sltp) mit context_of,
# advise, on_signal, on_tick, snapshot, summary, reset, save, variant_r_values, on_live_trade.
# Learner(path=None) arbeitet nur im Speicher (keinerlei Datei-Zugriff).

import json
import logging
import math
import os
import re
import secrets
import shutil
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Sequence, Tuple

try:
    from zoneinfo import ZoneInfo

    _LON: Any = ZoneInfo("Europe/London")
    _NY: Any = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - ohne tz-Datenbank: London = UTC, NY = UTC-5
    _LON = timezone.utc
    _NY = timezone(timedelta(hours=-5))

try:  # Modellnamen aus signals.py (eine Quelle der Wahrheit)
    from signals import ALL_MODELS, NEWS_MODELS, TREND_FOLLOW
except Exception:  # pragma: no cover - Fallback, falls signals.py nicht importierbar ist
    ALL_MODELS = ("Breakout", "Reversion", "Pullback", "Range-Ausbruch", "Liquiditäts-Sweep", "Squeeze-Ausbruch",
                  "Trend-Dip", "Sitzungs-Mittel", "NY-Eröffnung", "Marken-Abpraller", "Inside-Bar", "RSI-Divergenz",
                  "News-Momentum", "News-Fade")
    NEWS_MODELS = frozenset(("News-Momentum", "News-Fade"))
    TREND_FOLLOW = frozenset(("Breakout", "Pullback", "Trend-Dip", "Inside-Bar"))

try:
    from regime import PROFILES as _PROFILES
except Exception:  # pragma: no cover
    _PROFILES = {}

log = logging.getLogger("learner")

# =============================================================================
#  Konstanten (Namen verbindlich, ADDENDUM §2)
# =============================================================================
GRID_SL = (0.75, 1.0, 1.25, 1.5)
GRID_TP = (0.75, 1.0, 1.25, 1.5, 2.0)        # 20 Varianten, Index = i_sl * 5 + i_tp
BASE_IDX = 6                                  # (1.0, 1.0)
ADOPTABLE = {(s, t) for s in (1.0, 1.25, 1.5) for t in GRID_TP if t >= s}    # 9 inkl. Basis
HL_N = 150.0
HL_DAYS = 45.0
CAUTION_MISMATCH_W = 0.5
KEEP_PER_MODEL = 400
PRIOR_K = 10.0
SD_FLOOR = 0.6
CLUSTER_MIN_DAYS = 8
MAX_DAY_SHARE = 0.35
MAX_BUCKET_WEIGHT = 0.80
FLAG_N = 20
FLAG_DAYS = 5
FLAG_T = -3.0
FLAG_C = -2.5
FLAG_M = -0.12
VETO_M = -0.25
VETO_M_OFF = -0.20
FLAG_KEEP_T = -2.0
FLAG_KEEP_M = -0.08
DWELL = 10
MAX_FLAGS = 2
ML_N = 40
ML_DAYS = 8
ML_M = -0.15
ML_T = -3.0
ML_KEEP_T = -2.0
ML_KEEP_M = -0.05
ML_SREF = 0.8
BONUS_N = 30
BONUS_DAYS = 8
BONUS_M = 0.15
BONUS_T = 3.0
BONUS_C = 2.5
SLTP_N = 60
SLTP_DAYS = 8
SLTP_EFF = 0.10
SLTP_T = 2.5
PROBE_LEN = 20
PROBE_KEEP_EFF = 0.08
PROBE_KEEP_T = 2.0
SLTP_DWELL = 20
REVERT_EFF = 0.03
REVERT_T = 1.0
ADMISSIBLE_SHARE = 0.80
MIN_RR_EPS = 0.05
PM_NEED = 300
PM_WINDOW = 300
PM_EDGE = 0.01
PM_SE_INFL = 1.5
PM_SE_K = 2.0
PM_CAL = 0.05
PM_CAL_OFF = 0.08
PM_CONFIRM = 25
PM_OFF_WINDOW = 100
PM_REARM = 100
PM_LR = 0.01
PM_L2 = 1e-3
PM_SCALE = 1.5
PM_ADJ_MIN = -0.05
WIN_R = 0.20                       # Label des Treffer-Modells: Basis (verwaltet) Budget-R >= +0,20
ENTRY_SLIP_DEFAULT = 0.03          # USD je Unze
SL_SLIP = 0.05
NEWS_SLIP_MULT = 3.0
GAP_FLOOR_R = -2.0
GAP_FLOOR_R_NEWS = -3.0
TICK_GAP_SEC = 120.0
MAX_OPEN_TOTAL = 40
SAVE_MIN_INTERVAL = 120.0
SL_CAP_ATR: Dict[str, float] = {
    "Breakout": 3.0, "Pullback": 3.0, "Liquiditäts-Sweep": 3.0, "Trend-Dip": 3.0, "Squeeze-Ausbruch": 3.0,
    "Marken-Abpraller": 3.0, "Inside-Bar": 3.0, "Reversion": 3.0, "Sitzungs-Mittel": 3.5, "NY-Eröffnung": 3.5,
    "RSI-Divergenz": 3.5, "Range-Ausbruch": 8.0,
}
TP_CAP: Dict[str, float] = {"Range-Ausbruch": 1.0, "Reversion": 1.25, "Sitzungs-Mittel": 1.25}   # sonst 2.0
NO_LEARN_MODELS = frozenset(NEWS_MODELS)      # News-Methoden: nur Statistik, keine Flags/SLTP/Treffer-Modell

FILE_VERSION = 1
MAX_FILE_BYTES = 16 * 1024 * 1024
BAK_INTERVAL = 3600.0
TMP_MAX_AGE = 3600.0
LIVE_LINK_SEC = 5.0
N_FEAT = 10
N_W = 2 * N_FEAT + 4 + 3                      # 27 Gewichte
R_MIN, R_MAX = -3.5, 10.0
ATR_RESERVOIR = 300
ATR_MIN_N = 30
FEAT_MIN_N = 30

VARIANTS: Tuple[Tuple[float, float], ...] = tuple((s, t) for s in GRID_SL for t in GRID_TP)
N_VAR = len(VARIANTS)
SESSIONS = ("ASIA", "LONDON", "OVERLAP", "NY")
PHASES = ("eröffnung", "kern", "spät")
DIMS: Tuple[Tuple[str, str, Tuple[str, ...]], ...] = (
    ("session", "ses", SESSIONS),
    ("trend", "tr", ("mit", "neutral", "gegen")),
    ("vol", "vol", ("ruhig", "normal", "lebhaft")),
    ("cost", "cost", ("niedrig", "mittel", "hoch")),
)
BUCKETS: Tuple[str, ...] = tuple(f"{d}:{lab}" for d, _k, labs in DIMS for lab in labs)   # 13 getestete Lagen
N_BUCKETS = len(BUCKETS)
_BUCKET_ID = {b: i for i, b in enumerate(BUCKETS)}
BUCKET_TEXT: Dict[str, str] = {
    "session:ASIA": "in Asien (nachts)", "session:LONDON": "in London",
    "session:OVERLAP": "zur London+New-York-Zeit", "session:NY": "abends (New York)",
    "trend:mit": "mit dem Trend", "trend:neutral": "ohne klaren Trend", "trend:gegen": "gegen den M5-Trend",
    "vol:ruhig": "bei ruhigem Markt", "vol:normal": "bei normalem Markt", "vol:lebhaft": "bei lebhaftem Markt",
    "cost:niedrig": "bei kleinem Spread", "cost:mittel": "bei mittlerem Spread", "cost:hoch": "bei hohem Spread",
}
_KIND_ORDER = {"veto": 0, "half": 1, "model": 2, "sltp": 3, "probe": 4, "info": 5}
_LN2 = math.log(2.0)
_INF = float("inf")
_ALL = frozenset(ALL_MODELS)
_EPOCH_RE = re.compile(rb'"epoch"\s*:\s*"([0-9a-f]{16})"')
_SL_IDX = {s: i for i, s in enumerate(GRID_SL)}
_TP_IDX = {t: i for i, t in enumerate(GRID_TP)}
_ADOPT_IDX = tuple(i for i, v in enumerate(VARIANTS) if v in ADOPTABLE)
_R_MARKS = (300.0, 600.0, 900.0)


def _var_index(sf: Any, tf: Any) -> Optional[int]:
    try:
        sf, tf = float(sf), float(tf)
    except (TypeError, ValueError):
        return None
    for i, (s, t) in enumerate(VARIANTS):
        if abs(s - sf) < 1e-9 and abs(t - tf) < 1e-9:
            return i
    return None


def _neighbours(j: int) -> List[int]:
    """Übernehmbare Nachbarn (±1 Rasterschritt in SL und/oder TP)."""
    s, t = VARIANTS[j]
    si, ti = _SL_IDX[s], _TP_IDX[t]
    return [k for k in _ADOPT_IDX if k != j and abs(_SL_IDX[VARIANTS[k][0]] - si) <= 1
            and abs(_TP_IDX[VARIANTS[k][1]] - ti) <= 1]


_NEIGH = {j: _neighbours(j) for j in _ADOPT_IDX}


# =============================================================================
#  Kleine Helfer
# =============================================================================
def _fnum(x: Any, default: float = 0.0) -> float:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return default
    return v if math.isfinite(v) else default


def _clip(x: float, lo: float, hi: float) -> float:
    return lo if x < lo else hi if x > hi else x


def _de(x: float, digits: int = 2, sign: bool = False) -> str:
    """Deutsche Zahl mit echtem Minuszeichen: _de(-0.42) -> '−0,42'."""
    s = f"{x:+.{digits}f}" if sign else f"{x:.{digits}f}"
    return s.replace("-", "−").replace(".", ",")


def _pct(f: float) -> str:
    v = int(round((f - 1.0) * 100))
    return (f"+{v} %" if v >= 0 else f"−{-v} %")


def variant_text(sf: float, tf: float) -> str:
    """'Stop und Ziel +25 %', 'Stop +25 %, Ziel +50 %', 'Ziel doppelt so weit'."""
    if abs(sf - 1.0) < 1e-9 and abs(tf - 1.0) < 1e-9:
        return "Standard-Stop und -Ziel"
    if abs(sf - tf) < 1e-9:
        return f"Stop und Ziel {_pct(sf)}"
    parts = []
    if abs(sf - 1.0) > 1e-9:
        parts.append(f"Stop {_pct(sf)}")
    if abs(tf - 1.0) > 1e-9:
        parts.append("Ziel doppelt so weit" if abs(tf - 2.0) < 1e-9 else f"Ziel {_pct(tf)}")
    return ", ".join(parts)


def _evidence(n: int, days: int, mean: float) -> str:
    return f"({n}× an {days} Tagen, Ø {_de(mean, 2, sign=True)} R)"


def _london_day(now: float) -> int:
    try:
        d = datetime.fromtimestamp(now, _LON)
    except (OverflowError, OSError, ValueError):
        return 0
    return d.year * 10000 + d.month * 100 + d.day


def _ny_hour(now: float) -> Tuple[int, float]:
    d = datetime.fromtimestamp(now, _NY)
    return d.weekday(), d.hour + d.minute / 60.0


def _sunday_reopen(now: float) -> bool:
    try:
        wd, h = _ny_hour(now)
    except (OverflowError, OSError, ValueError):
        return False
    return wd == 6 and 18.25 <= h < 18.75


def _phase(now: float) -> str:
    try:
        lon = datetime.fromtimestamp(now, _LON)
        _wd, ny_h = _ny_hour(now)
    except (OverflowError, OSError, ValueError):
        return "kern"
    lon_h = lon.hour + lon.minute / 60.0
    if 7.0 <= lon_h < 8.5 or 8.25 <= ny_h < 10.0:
        return "eröffnung"
    if 13.5 <= ny_h < 16.75 or 18.25 <= ny_h < 20.0:
        return "spät"
    return "kern"


def _logit(p: float) -> float:
    p = _clip(p, 1e-4, 1.0 - 1e-4)
    return math.log(p / (1.0 - p))


def _sigmoid(z: float) -> float:
    z = _clip(z, -30.0, 30.0)
    return 1.0 / (1.0 + math.exp(-z))


def _ll(p: float, y: float) -> float:
    p = _clip(p, 1e-4, 1.0 - 1e-4)
    return -(y * math.log(p) + (1.0 - y) * math.log(1.0 - p))


def _jsonable(x: Any) -> Any:
    """Nicht-endliche Zahlen -> None (für json.dumps(allow_nan=False))."""
    if isinstance(x, float):
        return x if math.isfinite(x) else None
    if isinstance(x, dict):
        return {str(k): _jsonable(v) for k, v in x.items()}
    if isinstance(x, (list, tuple, deque)):
        return [_jsonable(v) for v in x]
    return x


# =============================================================================
#  Öffentlicher Vertrag
# =============================================================================
@dataclass
class Advice:
    veto: str = ""                 # "" = ok, sonst deutscher Grund
    score_adj: float = 0.0         # Lerner liefert nur Werte in [-0.08, 0]
    sl_factor: float = 1.0         # nur {1.0, 1.25, 1.5}
    tp_factor: float = 1.0         # nur Werte >= sl_factor
    notes: List[str] = field(default_factory=list)
    p_win: Optional[float] = None
    risk_mult: float = 1.0         # 0.5 (halber Einsatz, gelernt) oder 1.0; nie > 1


# =============================================================================
#  Statistik (eine Definition für alles, ADDENDUM §6)
# =============================================================================
def eligible(rec: Dict[str, Any]) -> bool:
    """Zählt die Erfahrung für Statistiken? (nicht STOPP, echte Sitzung, keine News-Methode)"""
    return (rec.get("news") != "stopp" and rec.get("ses") in SESSIONS and rec.get("m") not in NO_LEARN_MODELS
            and not rec.get("void"))


def record_admissible(rec: Dict[str, Any], vi: int) -> bool:
    """Variante vi für diese (abgeschlossene) Erfahrung zulässig? (§8.1)"""
    if vi == BASE_IDX:
        return True
    sf, tf = VARIANTS[vi]
    if (sf, tf) not in ADOPTABLE or rec.get("nv"):
        return False
    m = rec.get("m")
    if m in NO_LEARN_MODELS:
        return False
    atr = rec.get("atr") or 0.0
    if atr <= 0 or (rec.get("sl") or 0.0) * sf > SL_CAP_ATR.get(m, 3.0) * atr + 1e-12:
        return False
    return tf <= TP_CAP.get(m, 2.0) + 1e-12


def _weights(E: Sequence[Dict[str, Any]], now: float, caution: Optional[str]) -> List[float]:
    n = len(E)
    out = []
    for i, rec in enumerate(E):
        a = n - 1 - i
        d = max(0.0, now - rec["t"]) / 86400.0
        w = math.exp(-_LN2 * (a / HL_N + d / HL_DAYS))
        if caution is not None and rec.get("cau") != caution:
            w *= CAUTION_MISMATCH_W
        out.append(w)
    return out


def _sd_w(rs: Sequence[float], ws: Sequence[float]) -> float:
    W = sum(ws)
    if W <= 0:
        return 1.0
    W2 = sum(w * w for w in ws)
    mu = sum(w * r for w, r in zip(ws, rs)) / W
    den = W - W2 / W
    if den <= 0:
        return 1.0
    v = sum(w * (r - mu) * (r - mu) for w, r in zip(ws, rs)) / den
    return math.sqrt(v) if v > 0 else 0.0


class _St:
    """Gewichtete Kennzahlen einer Teilmenge (§6)."""
    __slots__ = ("cnt", "W", "n", "mean", "m", "se", "t", "G", "share")

    def __init__(self, cnt: int, W: float, n: float, mean: float, m: float, se: float, t: float, G: int,
                 share: float) -> None:
        self.cnt, self.W, self.n, self.mean, self.m, self.se, self.t, self.G, self.share = \
            cnt, W, n, mean, m, se, t, G, share


def _wstats(rs: Sequence[float], ws: Sequence[float], ds: Sequence[int], s: float) -> Optional[_St]:
    """W, Kish-n, Mittel, geschrumpftes Mittel m, se (mit Tages-Cluster), t, Tage G, größter Tagesanteil."""
    W = sum(ws)
    if not rs or W <= 0:
        return None
    W2 = sum(w * w for w in ws)
    WR = sum(w * r for w, r in zip(ws, rs))
    n = W * W / W2 if W2 > 0 else 0.0
    mean = WR / W
    m = WR / (W + PRIOR_K)
    se = s / math.sqrt(n) if n > 0 else _INF
    g: Dict[int, List[float]] = {}
    for r, w, d in zip(rs, ws, ds):
        a = g.get(d)
        if a is None:
            g[d] = [w, w * (r - mean)]
        else:
            a[0] += w
            a[1] += w * (r - mean)
    G = len(g)
    share = max(a[0] for a in g.values()) / W
    if G >= CLUSTER_MIN_DAYS:
        sc = sum(a[1] * a[1] for a in g.values())
        se = max(se, math.sqrt(G / (G - 1) * sc) / W)
    if not se > 0:
        se = 1e-9
    return _St(len(rs), W, n, mean, m, se, mean / se, G, share)


def _contrast(a: _St, b: _St, s: float) -> float:
    if a.n <= 0 or b.n <= 0 or s <= 0:
        return 0.0
    return (a.mean - b.mean) / (s * math.sqrt(1.0 / a.n + 1.0 / b.n))


def _paired_stats(E: Sequence[Dict[str, Any]], ws: Sequence[float], idx: Sequence[int], cand: int, frm: int
                  ) -> Optional[_St]:
    """Gepaarte Differenzen d = r[cand] - r[frm] (beide zulässig), eigene sd (§6)."""
    ds_, ws_, days = [], [], []
    for i in idx:
        rec = E[i]
        if record_admissible(rec, cand) and record_admissible(rec, frm):
            r = rec["r"]
            ds_.append(r[cand] - r[frm])
            ws_.append(ws[i])
            days.append(rec["day"])
    if len(ds_) < 2:
        return None
    s = _sd_w(ds_, ws_)
    return _wstats(ds_, ws_, days, s)


def new_model_state(model: str) -> Dict[str, Any]:
    return {"model": model, "k": 0, "bc": {}, "flags": {}, "cool": {},
            "ml": {"on": False, "k0": -1000000, "since": None},
            "bonus": None, "bq": [], "cur": BASE_IDX, "probe": None, "last_switch_k": 0, "adopted": None,
            "sltp_note": None}


def register_record(state: Dict[str, Any], rec: Dict[str, Any]) -> None:
    """Zähler fortschreiben (monoton): k = geeignete Erfahrungen der Methode, bc = je Lage."""
    if not eligible(rec):
        rec["k"] = None
        return
    state["k"] = int(state.get("k", 0)) + 1
    rec["k"] = state["k"]
    bc = state.setdefault("bc", {})
    for _d, key, labs in DIMS:
        lab = rec.get(key)
        if lab in labs:
            b = f"{_d}:{lab}"
            bc[b] = int(bc.get(b, 0)) + 1


def _rec_buckets(rec: Dict[str, Any]) -> List[int]:
    out = []
    for d, key, labs in DIMS:
        lab = rec.get(key)
        if lab in labs:
            out.append(_BUCKET_ID[f"{d}:{lab}"])
    return out


def _sums(sel: Sequence[int], rs: Sequence[float], ws: Sequence[float], bks: Sequence[List[int]]
          ) -> Tuple[List[List[float]], List[float]]:
    """Ein Durchlauf: je Lage [Anzahl, W, W2, WR] + Gesamtsumme über die Auswahl."""
    acc = [[0, 0.0, 0.0, 0.0] for _ in range(N_BUCKETS)]
    tot = [0, 0.0, 0.0, 0.0]
    for i in sel:
        w = ws[i]
        ww = w * w
        wr = w * rs[i]
        tot[0] += 1
        tot[1] += w
        tot[2] += ww
        tot[3] += wr
        for b in bks[i]:
            a = acc[b]
            a[0] += 1
            a[1] += w
            a[2] += ww
            a[3] += wr
    return acc, tot


def _sub(sel: Sequence[int], bks: Sequence[List[int]], b: int, inside: bool) -> List[int]:
    return [i for i in sel if (b in bks[i]) == inside]


def _subset_stats(sel: Sequence[int], rs: Sequence[float], ws: Sequence[float], dys: Sequence[int], s: float
                  ) -> Optional[_St]:
    return _wstats([rs[i] for i in sel], [ws[i] for i in sel], [dys[i] for i in sel], s)


def _recompute_model(records: Sequence[Dict[str, Any]], state: Dict[str, Any], now: float,
                     caution: Optional[str] = None, min_rr: Optional[float] = None,
                     lot_mode: Optional[str] = None, sltp_on: bool = True) -> None:
    """Regeln einer Methode neu bewerten (§7 Lagen/Methode/Bonus, §8 SL/TP). Ändert `state`."""
    model = state.get("model") or (records[0].get("m") if records else "")
    k = int(state.get("k", 0))
    if model in NO_LEARN_MODELS:
        fresh = new_model_state(model)
        fresh["k"], fresh["bc"] = k, state.get("bc", {})
        state.clear()
        state.update(fresh)
        return
    E = [r for r in records if eligible(r)]
    N = len(E)
    ws = _weights(E, now, caution)

    # ---------------- §8 SL/TP --------------------------------------------------------------------------
    cur = int(state.get("cur", BASE_IDX))
    if cur not in _NEIGH:
        cur = BASE_IDX
    probe = state.get("probe")
    adopted = state.get("adopted")
    last_switch = int(state.get("last_switch_k", 0))
    if min_rr is None:
        epoch = list(range(N))
    else:
        epoch = [i for i in range(N) if abs(_fnum(E[i].get("mrr"), 0.0) - min_rr) <= MIN_RR_EPS]
    # SL/TP wirkt nur bei "Risiko pro Trade" (gleicher Geld-Einsatz) -> sonst weder testen noch übernehmen
    sltp_ok = sltp_on and lot_mode in (None, "risk")
    # 0) Einstellung geändert -> zurück auf Standard
    if adopted and (cur != BASE_IDX or probe):
        changed = ((caution is not None and adopted.get("caution") != caution)
                   or (lot_mode is not None and adopted.get("lot_mode") != lot_mode)
                   or (min_rr is not None and abs(_fnum(adopted.get("min_rr"), min_rr) - min_rr) > MIN_RR_EPS)
                   or not sltp_on)
        if changed:
            cur, probe, last_switch, adopted = BASE_IDX, None, k, None
            state["sltp_note"] = {"text": "SL/TP zurück auf Standard (Einstellung geändert)", "ts": now}
    # 1) schnelle Rückkehr
    if cur != BASE_IDX:
        st = _paired_stats(E, ws, epoch, cur, BASE_IDX)
        if st is None or st.mean < REVERT_EFF or st.t < REVERT_T:
            cur, probe, last_switch, adopted = BASE_IDX, None, k, None
    # 2) laufende Probe / 3) neue Probe
    if probe:
        if int(probe.get("frm", -1)) != cur:
            probe = None
        elif k - int(probe.get("k0", k)) >= PROBE_LEN:
            cand, k0 = int(probe["cand"]), int(probe["k0"])
            oos_v = [E[i]["r"][cand] - E[i]["r"][cur] for i in epoch
                     if (E[i].get("k") or 0) > k0 and record_admissible(E[i], cand)
                     and record_admissible(E[i], cur)]
            oos = sum(oos_v) / len(oos_v) if oos_v else 0.0
            st = _paired_stats(E, ws, epoch, cand, cur)
            if st is not None and oos > 0 and st.mean >= PROBE_KEEP_EFF and st.t >= PROBE_KEEP_T and sltp_ok:
                cur = cand
                adopted = {"ts": now, "k": k, "min_rr": min_rr, "caution": caution, "lot_mode": lot_mode,
                           "gain_r": round(st.mean, 4), "n": st.cnt, "days": st.G}
                state["sltp_note"] = None
            probe = None
            last_switch = k
    elif k - last_switch >= SLTP_DWELL and sltp_ok and N >= SLTP_N:
        last50 = E[-50:]
        best = None
        for c in _NEIGH.get(cur, ()):
            if last50 and sum(1 for rec in last50 if record_admissible(rec, c)) < ADMISSIBLE_SHARE * len(last50):
                continue
            st = _paired_stats(E, ws, epoch, c, cur)
            if st is None:
                continue
            if st.n >= SLTP_N and st.G >= SLTP_DAYS and st.mean >= SLTP_EFF and st.t >= SLTP_T:
                if best is None or st.t > best[0]:
                    best = (st.t, c)
        if best is not None:
            probe = {"cand": best[1], "frm": cur, "k0": k}
    state["cur"], state["probe"], state["adopted"], state["last_switch_k"] = cur, probe, adopted, last_switch

    # ---------------- §7 Lagen, Methode, Bonus ----------------------------------------------------------
    flags: Dict[str, Dict[str, Any]] = state.setdefault("flags", {})
    cool: Dict[str, int] = state.setdefault("cool", {})
    bc: Dict[str, int] = state.setdefault("bc", {})
    ml = state.setdefault("ml", {"on": False, "k0": -1000000, "since": None})
    if N == 0:
        state["bonus"], state["bq"] = None, []
        return
    rs = [rec["r"][cur] if record_admissible(rec, cur) else rec["r"][BASE_IDX] for rec in E]
    dys = [rec["day"] for rec in E]
    bks = [_rec_buckets(rec) for rec in E]
    s_model = max(_sd_w(rs, ws), SD_FLOOR)
    S = list(range(N))
    # 1) bestehende Flags (älteste zuerst): halten / Stufe ändern / fallen lassen
    for key in list(flags):
        b = _BUCKET_ID.get(key)
        if b is None:
            del flags[key]
            continue
        fl = flags[key]
        A = _sub(S, bks, b, True)
        st = _subset_stats(A, rs, ws, dys, s_model) if A else None
        cnt = int(bc.get(key, 0))
        keep = cnt - int(fl.get("cnt0", 0)) < DWELL or (st is not None and st.t <= FLAG_KEEP_T
                                                         and st.m <= FLAG_KEEP_M)
        if keep:
            if st is not None:
                if fl.get("tier") == "half" and st.m <= VETO_M:
                    fl["tier"] = "veto"
                elif fl.get("tier") == "veto" and st.m > VETO_M_OFF:
                    fl["tier"] = "half"
                fl.update(n=st.cnt, G=st.G, mean=round(st.mean, 4), m=round(st.m, 4), n_eff=round(st.n, 1))
            S = _sub(S, bks, b, False)
        else:
            del flags[key]
            cool[key] = cnt
    # 2) neue Flags, gierig mit Erklär-Weg
    acc, tot = _sums(S, rs, ws, bks)
    while len(flags) < MAX_FLAGS:
        best = None
        WS = tot[1]
        for b, key in enumerate(BUCKETS):
            if key in flags or int(bc.get(key, 0)) - int(cool.get(key, -1000000)) < DWELL:
                continue
            ca, WA, W2A, WRA = acc[b]
            cb = tot[0] - ca
            if ca < 5 or cb < 5 or WA > MAX_BUCKET_WEIGHT * WS or WA <= 0 or W2A <= 0:
                continue
            nA = WA * WA / W2A
            if nA < FLAG_N or WRA / (WA + PRIOR_K) > FLAG_M:
                continue
            if (WRA / WA) / (s_model / math.sqrt(nA)) > FLAG_T:     # Cluster-se macht |t| nur kleiner
                continue
            A = _sub(S, bks, b, True)
            a = _subset_stats(A, rs, ws, dys, s_model)
            if a is None or not (a.G >= FLAG_DAYS and a.share <= MAX_DAY_SHARE and a.m <= FLAG_M and a.t <= FLAG_T):
                continue
            Bs = _sub(S, bks, b, False)
            bb = _subset_stats(Bs, rs, ws, dys, s_model)
            if bb is None or _contrast(a, bb, s_model) > FLAG_C:
                continue
            if best is None or a.t < best[0]:
                best = (a.t, key, a)
        if best is None:
            break
        _t, key, a = best
        flags[key] = {"tier": "veto" if a.m <= VETO_M else "half", "cnt0": int(bc.get(key, 0)), "since": now,
                      "n": a.cnt, "G": a.G, "mean": round(a.mean, 4), "m": round(a.m, 4), "n_eff": round(a.n, 1)}
        S = _sub(S, bks, _BUCKET_ID[key], False)
        acc, tot = _sums(S, rs, ws, bks)
    # 3) Methode insgesamt (auf dem Rest, schiefe-robuste sd)
    ms = None
    if len(S) > 5:
        rS = [rs[i] for i in S]
        wS = [ws[i] for i in S]
        WSs = sum(wS)
        sref = ML_SREF * math.sqrt(max(0.0, sum(ws[i] * _fnum(E[i].get("rr"), 1.0) for i in S) / WSs)) \
            if WSs > 0 else 0.0
        s_ml = max(_sd_w(rS, wS), sref, SD_FLOOR)
        ms = _wstats(rS, wS, [dys[i] for i in S], s_ml)
    k0 = int(ml.get("k0", -1000000))
    if ml.get("on"):
        if ms is None or (k - k0 >= DWELL and (ms.m > ML_KEEP_M or ms.t > ML_KEEP_T)):
            ml.update(on=False, k0=k, since=None)
    elif ms is not None and k - k0 >= DWELL and ms.n >= ML_N and ms.G >= ML_DAYS and ms.m <= ML_M \
            and ms.t <= ML_T:
        ml.update(on=True, k0=k, since=now)
    if ms is not None and ml.get("on"):
        ml.update(n=ms.cnt, G=ms.G, mean=round(ms.mean, 4), n_eff=round(ms.n, 1))
    # 4) Bonus (nur Info) - nur anzeigen, wenn er schon beim letzten Mal gereicht hätte
    qual: List[Tuple[float, str, _St]] = []
    WS = tot[1]
    for b, key in enumerate(BUCKETS):
        ca, WA, W2A, WRA = acc[b]
        if ca < 5 or tot[0] - ca < 5 or WA > MAX_BUCKET_WEIGHT * WS or WA <= 0 or W2A <= 0:
            continue
        nA = WA * WA / W2A
        if nA < BONUS_N or WRA / (WA + PRIOR_K) < BONUS_M:
            continue
        if (WRA / WA) / (s_model / math.sqrt(nA)) < BONUS_T:
            continue
        a = _subset_stats(_sub(S, bks, b, True), rs, ws, dys, s_model)
        if a is None or not (a.G >= BONUS_DAYS and a.m >= BONUS_M and a.t >= BONUS_T):
            continue
        bb = _subset_stats(_sub(S, bks, b, False), rs, ws, dys, s_model)
        if bb is None or _contrast(a, bb, s_model) < BONUS_C:
            continue
        qual.append((a.t, key, a))
    prev = set(state.get("bq") or [])
    state["bq"] = [q[1] for q in qual]
    state["bonus"] = None
    if qual:
        _t, key, a = max(qual, key=lambda q: q[0])
        if key in prev:
            state["bonus"] = {"key": key, "n": a.cnt, "G": a.G, "mean": round(a.mean, 4), "n_eff": round(a.n, 1)}


# =============================================================================
#  Treffer-Modell (ADDENDUM §9)
# =============================================================================
class PModel:
    """Logistische Regression mit Versatz (Basis = geschrumpfte Trefferquote der Methode)."""

    def __init__(self) -> None:
        self.w: List[float] = [0.0] * N_W
        self.n = 0
        self.d: Deque[float] = deque(maxlen=PM_WINDOW)
        self.p: Deque[float] = deque(maxlen=PM_WINDOW)
        self.y: Deque[float] = deque(maxlen=PM_WINDOW)
        self.ok_at: Optional[int] = None
        self.off_at: Optional[int] = None
        self.active = False

    @staticmethod
    def offsets(trend_family: bool, ses: str, ph: str) -> Tuple[int, int, int]:
        return (0 if trend_family else N_FEAT,
                2 * N_FEAT + SESSIONS.index(ses) if ses in SESSIONS else -1,
                2 * N_FEAT + 4 + PHASES.index(ph) if ph in PHASES else -1)

    def dot(self, x: Sequence[float], trend_family: bool, ses: str, ph: str) -> float:
        off, i_s, i_p = self.offsets(trend_family, ses, ph)
        w = self.w
        z = 0.0
        for j in range(N_FEAT):
            z += w[off + j] * x[j]
        if i_s >= 0:
            z += w[i_s]
        if i_p >= 0:
            z += w[i_p]
        return z

    def predict(self, x: Sequence[float], trend_family: bool, ses: str, ph: str, p_base: float) -> float:
        return _sigmoid(_logit(p_base) + self.dot(x, trend_family, ses, ph))

    def learn(self, x: Sequence[float], trend_family: bool, ses: str, ph: str, p_pred: float, p_base: float,
              y: float) -> None:
        """Vorhersage (zum Signalzeitpunkt) bewerten, dann ein SGD-Schritt, dann Aktivierung prüfen."""
        pp, pb = _clip(p_pred, 1e-4, 1 - 1e-4), _clip(p_base, 1e-4, 1 - 1e-4)
        self.d.append(_ll(pb, y) - _ll(pp, y))
        self.p.append(pp)
        self.y.append(y)
        self.n += 1
        p_now = self.predict(x, trend_family, ses, ph, pb)
        g = p_now - y
        w = self.w
        for j in range(N_W):
            w[j] -= PM_LR * PM_L2 * w[j]
        off, i_s, i_p = self.offsets(trend_family, ses, ph)
        for j in range(N_FEAT):
            w[off + j] -= PM_LR * g * x[j]
        if i_s >= 0:
            w[i_s] -= PM_LR * g
        if i_p >= 0:
            w[i_p] -= PM_LR * g
        self._check()

    def _cal_gap(self) -> float:
        if not self.p:
            return 0.0
        return abs(sum(self.p) / len(self.p) - sum(self.y) / len(self.y))

    def edge(self) -> float:
        return sum(self.d) / len(self.d) if self.d else 0.0

    def _check(self) -> None:
        if self.active:
            last = list(self.d)[-PM_OFF_WINDOW:]
            if (last and sum(last) / len(last) < 0) or self._cal_gap() > PM_CAL_OFF:
                self.active, self.off_at, self.ok_at = False, self.n, None
            return
        if self.n < PM_NEED or (self.off_at is not None and self.n - self.off_at < PM_REARM):
            return
        dl = list(self.d)
        L = len(dl)
        if L < 2:
            self.ok_at = None
            return
        mean = sum(dl) / L
        sd = math.sqrt(sum((v - mean) ** 2 for v in dl) / (L - 1))
        cond = (mean >= PM_EDGE and mean - PM_SE_K * PM_SE_INFL * sd / math.sqrt(L) >= 0
                and self._cal_gap() <= PM_CAL)
        if cond:
            if self.ok_at is None:
                self.ok_at = self.n
            elif self.n - self.ok_at >= PM_CONFIRM:
                self.active = True
        else:
            self.ok_at = None

    def text(self) -> str:
        if self.active:
            return "Treffer-Modell: aktiv – sortiert schwache Signale etwas strenger aus"
        if self.n < PM_NEED:
            return f"Treffer-Modell: lernt noch ({self.n}/{PM_NEED})"
        return "Treffer-Modell: bisher kein Vorteil erkennbar – bleibt aus"

    def public(self) -> Dict[str, Any]:
        return {"active": bool(self.active), "n": self.n, "need": PM_NEED, "edge": round(self.edge(), 4),
                "text": self.text()}

    def to_json(self) -> Dict[str, Any]:
        return {"w": [round(v, 8) for v in self.w], "n": self.n, "d": [round(v, 6) for v in self.d],
                "p": [round(v, 6) for v in self.p], "y": list(self.y), "ok_at": self.ok_at, "off_at": self.off_at,
                "active": self.active}

    @classmethod
    def from_json(cls, data: Any) -> "PModel":
        pm = cls()
        if not isinstance(data, dict):
            return pm
        try:
            w = [float(v) for v in data.get("w") or []]
            d = [float(v) for v in data.get("d") or []]
            p = [float(v) for v in data.get("p") or []]
            y = [float(v) for v in data.get("y") or []]
            if len(w) != N_W or not all(math.isfinite(v) for v in w + d + p) or not (len(d) == len(p) == len(y)):
                return pm
            if not all(v in (0.0, 1.0) for v in y) or not all(0.0 < v < 1.0 for v in p):
                return pm
            pm.w = w
            pm.d.extend(d)
            pm.p.extend(p)
            pm.y.extend(y)
            pm.n = max(int(data.get("n") or 0), len(d))
            pm.ok_at = int(data["ok_at"]) if data.get("ok_at") is not None else None
            pm.off_at = int(data["off_at"]) if data.get("off_at") is not None else None
            pm.active = bool(data.get("active"))
        except (TypeError, ValueError):
            return cls()
        return pm


# =============================================================================
#  Erfahrung (offen)
# =============================================================================
class _Exp:
    __slots__ = ("id", "model", "side", "buy", "sgn", "entry", "opened", "day", "base_sl", "base_tp", "rr", "spread",
                 "atr", "lab", "x", "raw", "pp", "pb", "entry_slip", "sl_slip", "floor_r", "timeout", "cap",
                 "close_at", "be_on", "lock_r", "trail_on", "step", "ts_on", "cau", "mrr", "lm", "adv",
                 "sl", "tp", "stop", "be_v", "ts_v", "td_v", "be_done", "trailing", "done", "pend", "r_exit",
                 "e_exit", "live_n", "lo", "hi", "t_next", "vlo", "vhi", "vt", "p_live", "p_r", "p_e", "mfe", "mae",
                 "tm", "mb", "half", "rmarks", "live", "mgmt")


# =============================================================================
#  Learner
# =============================================================================
class Learner:
    """Lernt nebenbei aus jedem bestätigten Signal (siehe Kopf der Datei)."""

    GATING = True    # nur für Tests abschaltbar (Gating ist exakt, nicht genähert)

    def __init__(self, path: Optional[Path] = None, enabled: Callable[[], bool] = lambda: True,
                 adjust_sltp: Callable[[], bool] = lambda: True) -> None:
        self.path = Path(path) if path is not None else None
        self._enabled_fn = enabled
        self._sltp_fn = adjust_sltp
        self.sim = False
        self.learning_error = ""
        self._err_logged: Dict[str, bool] = {}
        self._last_save = time.monotonic()
        self._last_bak = 0.0
        self._clear()
        if self.path is not None:
            self._load()

    # ------------------------------------------------------------------ Zustand
    def _clear(self) -> None:
        self._recs: Dict[str, List[Dict[str, Any]]] = {}
        self._rec_json: Dict[int, str] = {}      # Datensatz-id -> fertiger JSON-Text (Datensätze ändern sich kaum)
        self._ms: Dict[str, Dict[str, Any]] = {}
        self._agg: Dict[str, Dict[str, Any]] = {}
        self._open: List[_Exp] = []
        self._slot: Dict[str, _Exp] = {}
        self._atr: Dict[str, Deque[float]] = {s: deque(maxlen=ATR_RESERVOIR) for s in SESSIONS}
        self._atr_med: Dict[str, Optional[float]] = {}
        self._feat = {"n": 0, "mean": [0.0] * N_FEAT, "m2": [0.0] * N_FEAT}
        self._pm = PModel()
        self._live: Dict[str, Deque[float]] = {}
        self._pall = [0, 0]                   # [Treffer, Anzahl] über alle geeigneten Erfahrungen
        self._total = 0
        self._n_void = 0
        self._next_id = 1
        self._epoch = secrets.token_hex(8)
        self._dirty = False
        self._last_tick: Optional[float] = None
        self._last_bid = 0.0
        self._last_ask = 0.0
        self._minute_mode = False
        self._cur: Dict[str, Any] = {"caution": None, "min_rr": None, "lot_mode": None}
        self._updated: Optional[float] = None
        self._snap: Optional[Dict[str, Any]] = None

    def _err(self, where: str, exc: BaseException) -> None:
        if not self._err_logged.get(where):
            self._err_logged[where] = True
            log.warning("Lernen (%s): %s", where, type(exc).__name__, exc_info=True)

    def _is_enabled(self) -> bool:
        try:
            return bool(self._enabled_fn())
        except Exception:
            return False

    def _sltp_on(self) -> bool:
        try:
            return bool(self._sltp_fn())
        except Exception:
            return False

    # ------------------------------------------------------------------ Kontext (§4)
    def _atr_median(self, ses: str) -> Optional[float]:
        if ses not in self._atr_med:
            res = self._atr.get(ses)
            if res is None or len(res) < ATR_MIN_N:
                self._atr_med[ses] = None
            else:
                v = sorted(res)
                n = len(v)
                self._atr_med[ses] = v[n // 2] if n % 2 else 0.5 * (v[n // 2 - 1] + v[n // 2])
        return self._atr_med[ses]

    def _z(self, raw: Sequence[float]) -> List[float]:
        n = self._feat["n"]
        if n < FEAT_MIN_N:
            return [0.0] * N_FEAT
        mean, m2 = self._feat["mean"], self._feat["m2"]
        out = []
        for j in range(N_FEAT):
            var = m2[j] / (n - 1)
            sd = math.sqrt(var) if var > 0 else 0.0
            out.append(round(_clip((raw[j] - mean[j]) / sd, -4.0, 4.0), 3) if sd > 1e-12 else 0.0)
        return out

    def context_of(self, plan: Any, f: Any, trend: Dict[str, Optional[str]], news_level: str, session: str,
                   now: float) -> Dict[str, Any]:
        """Lage-Etiketten + seitenbezogene Merkmale. Liest nur den Zustand VOR dieser Erfahrung."""
        model = str(getattr(plan, "model", "") or "")
        side = "SELL" if str(getattr(plan, "side", "BUY")).upper() == "SELL" else "BUY"
        det = getattr(plan, "details", None) or {}
        sgn = 1.0 if side == "BUY" else -1.0
        sl = _fnum(getattr(plan, "sl_dist", 0.0))
        tp = _fnum(getattr(plan, "tp_dist", 0.0))
        ses = session if session in SESSIONS else "andere"
        tr = trend or {}
        want, against = ("UP", "DOWN") if side == "BUY" else ("DOWN", "UP")
        m5, m15 = tr.get("m5"), tr.get("m15")
        if m5 == want and m15 == want:
            trend_lab = "mit"
        elif m5 == against or m15 == against:
            trend_lab = "gegen"
        else:
            trend_lab = "neutral"

        def dv(key: str) -> float:
            v = det.get(key) if isinstance(det, dict) else None
            if v is None and f is not None:
                v = getattr(f, key, None)
            return _fnum(v, 0.0)

        atr = dv("atr")
        bid = _fnum(getattr(f, "bid", None), 0.0) if f is not None else 0.0
        ask = _fnum(getattr(f, "ask", None), 0.0) if f is not None else 0.0
        spread = max(0.0, ask - bid) if (bid > 0 and ask > 0) else max(0.0, _fnum(det.get("spread"), 0.0))
        med = self._atr_median(ses) if ses in SESSIONS else None
        ratio = atr / med if (med and med > 0 and atr > 0) else None
        if ratio is None:
            vol = "unbekannt"
        elif ratio < 0.8:
            vol = "ruhig"
        elif ratio > 1.25:
            vol = "lebhaft"
        else:
            vol = "normal"
        c = spread / sl if sl > 0 else 0.0
        cost = "niedrig" if c < 0.08 else ("mittel" if c <= 0.15 else "hoch")
        lvl = str(news_level or "NORMAL").upper()
        if model in NEWS_MODELS:
            news = "news"
        elif lvl == "STOPP":
            news = "stopp"
        elif lvl == "VORSICHT":
            news = "vorsicht"
        else:
            news = "normal"
        conf, opp = det.get("confluence"), det.get("opposed")
        conf_n = len(conf) if isinstance(conf, (list, tuple, set, frozenset)) else _fnum(conf, 0.0)
        opp_n = len(opp) if isinstance(opp, (list, tuple, set, frozenset)) else _fnum(opp, 0.0)
        weighted = _fnum(det.get("weighted"), _fnum(getattr(plan, "score", 0.0)))
        imb_fast = _fnum(getattr(f, "imb_fast", None), 0.0) if f is not None else _fnum(det.get("imb_fast"), 0.0)
        raw = [sgn * dv("mom_z") / 3.0, sgn * dv("imb"), sgn * imb_fast, sgn * dv("bb_z") / 3.0, dv("er"),
               (spread / sl) if sl > 0 else 0.0, dv("spread_z"), math.log(ratio) if ratio else 0.0,
               weighted, float(conf_n) - float(opp_n)]
        raw = [v if math.isfinite(v) else 0.0 for v in raw]
        ctx: Dict[str, Any] = {
            "model": model, "side": side, "session": ses, "trend": trend_lab, "vol": vol, "cost": cost,
            "news": news, "phase": _phase(now), "group": "Nacht" if ses == "ASIA" else "Tag",
            "atr": atr, "spread": spread, "base_sl": sl, "base_tp": tp,
            "trail_min_r": _fnum(det.get("trail_min_r"), 0.0), "raw": raw, "_w": weighted, "_xb": 0.0,
        }
        ctx["x"] = self._z(raw)
        return ctx

    def _ensure_x(self, ctx: Dict[str, Any]) -> List[float]:
        """x hängt von base_min ab, das die Wache erst nach context_of ergänzt -> bei Bedarf neu."""
        bm = _fnum(ctx.get("base_min"), 0.0)
        x = ctx.get("x")
        if isinstance(x, list) and len(x) == N_FEAT and ctx.get("_xb") == bm:
            return x
        raw = ctx.get("raw")
        raw = [_fnum(v) for v in raw] if isinstance(raw, (list, tuple)) and len(raw) == N_FEAT else [0.0] * N_FEAT
        if "_w" in ctx:
            raw[8] = _fnum(ctx.get("_w")) - bm
        ctx["raw"] = raw
        x = self._z(raw)
        ctx["x"], ctx["_xb"] = x, bm
        ctx.pop("_pm", None)
        return x

    def _note_settings(self, ctx: Dict[str, Any]) -> None:
        """Vorsichtsstufe / Lot-Modus / MIN_RR aus dem Kontext; Änderung -> alle Methoden neu bewerten."""
        changed = False
        for key in ("caution", "lot_mode"):
            if key in ctx and ctx[key] is not None:
                v = str(ctx[key])
                if self._cur[key] is not None and self._cur[key] != v:
                    changed = True
                self._cur[key] = v
        if ctx.get("min_rr") is not None:
            v = _fnum(ctx.get("min_rr"), 0.0)
            if self._cur["min_rr"] is not None and abs(self._cur["min_rr"] - v) > 1e-9:
                changed = True
            self._cur["min_rr"] = v
        if changed:
            now = self._last_tick if self._last_tick is not None else time.time()
            for m in list(self._recs):
                self._recompute(m, now)

    # ------------------------------------------------------------------ Treffer-Modell-Vorhersage
    def _p_base(self, model: str) -> float:
        wins, n = self._pall
        p_all = (wins + 1.0) / (n + 2.0)
        agg = self._agg.get(model) or {}
        wy, w = agg.get("p_wy", 0.0), agg.get("p_w", 0.0)
        return _clip((wy + 10.0 * p_all) / (w + 10.0), 0.02, 0.98)

    def _predict(self, model: str, ctx: Dict[str, Any]) -> Tuple[Optional[float], Optional[float]]:
        c = ctx.get("_pm")
        if isinstance(c, tuple) and len(c) == 3 and c[0] == model:
            return c[1], c[2]
        if model in NO_LEARN_MODELS or ctx.get("session") not in SESSIONS or ctx.get("news") == "stopp":
            res: Tuple[Optional[float], Optional[float]] = (None, None)
        else:
            x = self._ensure_x(ctx)
            pb = self._p_base(model)
            p = self._pm.predict(x, model in TREND_FOLLOW, ctx.get("session", ""), ctx.get("phase", ""), pb)
            res = (p, pb)
        ctx["_pm"] = (model, res[0], res[1])
        return res

    # ------------------------------------------------------------------ advise (§10)
    def _live_admissible(self, model: str, vi: int, ctx: Dict[str, Any]) -> bool:
        sf, tf = VARIANTS[vi]
        if (sf, tf) not in ADOPTABLE or model in NO_LEARN_MODELS:
            return False
        if str(ctx.get("lot_mode")) != "risk" or not self._sltp_on():
            return False
        ls = ctx.get("lot_steps")
        if ls is not None and _fnum(ls, 0.0) < 5:
            return False
        atr, bsl = _fnum(ctx.get("atr")), _fnum(ctx.get("base_sl"))
        if atr <= 0 or bsl <= 0 or bsl * sf > SL_CAP_ATR.get(model, 3.0) * atr + 1e-12:
            return False
        return tf <= TP_CAP.get(model, 2.0) + 1e-12

    def advise(self, model: str, side: str, ctx: Dict[str, Any]) -> Advice:
        try:
            return self._advise(model, side, ctx or {})
        except Exception as exc:
            self._err("advise", exc)
            return Advice()

    def _advise(self, model: str, side: str, ctx: Dict[str, Any]) -> Advice:
        if not self._is_enabled() or model not in _ALL or model in NO_LEARN_MODELS:
            return Advice()
        if ctx.get("news") == "stopp" or ctx.get("session") not in SESSIONS:
            return Advice()
        self._note_settings(ctx)
        st = self._ms.get(model)
        adv = Advice()
        notes: List[str] = []
        if st is not None:
            labels = {f"{d}:{ctx.get(d)}" for d, _k, _l in DIMS}
            half = False
            for key, fl in (st.get("flags") or {}).items():
                if key not in labels:
                    continue
                txt = BUCKET_TEXT.get(key, key)
                if fl.get("tier") == "veto":
                    if not adv.veto:
                        adv.veto = (f"gelernt: {model} verliert {txt} "
                                    f"{_evidence(int(fl.get('n', 0)), int(fl.get('G', 0)), _fnum(fl.get('mean')))}")
                        notes.append(f"gesperrt {txt} (gelernt)")
                else:
                    half = True
                    notes.append(f"halber Einsatz {txt} (gelernt)")
            if (st.get("ml") or {}).get("on"):
                half = True
                notes.append("Methode insgesamt schwach – halber Einsatz (gelernt)")
            if half:
                adv.risk_mult = 0.5
            cur = int(st.get("cur", BASE_IDX))
            if cur != BASE_IDX and 0 <= cur < N_VAR and self._live_admissible(model, cur, ctx):
                adv.sl_factor, adv.tp_factor = VARIANTS[cur]
                notes.append(f"{variant_text(*VARIANTS[cur])} (gelernt)")
        if self._pm.active:
            p, pb = self._predict(model, ctx)
            if p is not None and pb is not None:
                adj = _clip(PM_SCALE * (p - pb), PM_ADJ_MIN, 0.0)
                adv.score_adj = _clip(adj, -0.08, 0.0)
                adv.p_win = round(p, 3)
                if adv.score_adj < -0.005:
                    notes.append("Treffer-Modell: Chance unter Schnitt")
        adv.notes = notes[:4]
        return adv

    # ------------------------------------------------------------------ on_signal (§3)
    def on_signal(self, model: str, side: str, entry: float, sl_dist: float, tp_dist: float, base_sl: float,
                  base_tp: float, ctx: Dict[str, Any], now: float, timeout_sec: float,
                  applied: Optional[Advice] = None) -> bool:
        try:
            return self._on_signal(model, side, entry, sl_dist, tp_dist, base_sl, base_tp, ctx or {}, now,
                                   timeout_sec, applied)
        except Exception as exc:
            self._err("on_signal", exc)
            return False

    def _on_signal(self, model: str, side: str, entry: float, sl_dist: float, tp_dist: float, base_sl: float,
                   base_tp: float, ctx: Dict[str, Any], now: float, timeout_sec: float,
                   applied: Optional[Advice]) -> bool:
        if model not in _ALL or str(side).upper() not in ("BUY", "SELL"):
            return False
        vals = []
        for v in (entry, sl_dist, tp_dist, base_sl, base_tp, now, timeout_sec):
            try:
                vals.append(float(v))
            except (TypeError, ValueError):
                return False
        entry, sl_dist, tp_dist, base_sl, base_tp, now, timeout_sec = vals
        if not all(math.isfinite(v) for v in vals):
            return False
        if sl_dist <= 0 or tp_dist <= 0 or base_sl <= 0 or base_tp <= 0 or timeout_sec <= 0 or entry <= 0:
            return False
        if model in self._slot:
            return False
        if _sunday_reopen(now):
            return False
        self._note_settings(ctx)
        if len(self._open) >= MAX_OPEN_TOTAL:
            for old in self._open:
                if not old.p_live:
                    self._void(old)
                    break
            if len(self._open) >= MAX_OPEN_TOTAL:
                return False
        side = str(side).upper()
        e = _Exp()
        e.id = self._next_id
        self._next_id += 1
        e.model, e.side = model, side
        e.buy = side == "BUY"
        e.sgn = 1.0 if e.buy else -1.0
        e.entry, e.opened, e.day = entry, now, _london_day(now)
        e.base_sl, e.base_tp = base_sl, base_tp
        e.rr = base_tp / base_sl
        e.spread = max(0.0, _fnum(ctx.get("spread"), 0.0))
        atr = _fnum(ctx.get("atr"), 0.0)
        e.atr = atr if atr > 0 else 0.0
        ses = ctx.get("session") if ctx.get("session") in SESSIONS else "andere"
        e.lab = {"ses": ses, "tr": str(ctx.get("trend") or "neutral"), "vol": str(ctx.get("vol") or "unbekannt"),
                 "cost": str(ctx.get("cost") or "niedrig"), "news": str(ctx.get("news") or "normal"),
                 "ph": str(ctx.get("phase") or "kern"), "grp": str(ctx.get("group") or "Tag")}
        e.x = list(self._ensure_x(ctx))
        e.raw = list(ctx.get("raw") or [0.0] * N_FEAT)
        e.pp, e.pb = self._predict(model, ctx)
        e.entry_slip = _clip(_fnum(ctx.get("exec_slip", ENTRY_SLIP_DEFAULT), ENTRY_SLIP_DEFAULT), 0.0, 0.5)
        news_m = model in NEWS_MODELS
        e.sl_slip = SL_SLIP * (NEWS_SLIP_MULT if news_m else 1.0)
        e.floor_r = GAP_FLOOR_R_NEWS if news_m else GAP_FLOOR_R
        # Verwaltung (§5.1)
        mg = ctx.get("mgmt") if isinstance(ctx.get("mgmt"), dict) else {}
        prof = _PROFILES.get(ses) or _PROFILES.get("NY")
        be_r = _fnum(mg.get("be_r"), _fnum(getattr(prof, "be_r", 0.5), 0.5))
        ts_r = _fnum(mg.get("trail_start_r"), _fnum(getattr(prof, "trail_start_r", 0.8), 0.8))
        tr_atr = _fnum(mg.get("trail_atr"), _fnum(getattr(prof, "trail_atr", 0.8), 0.8))
        tmin_r = _fnum(mg.get("trail_min_r"), _fnum(ctx.get("trail_min_r"), 0.0))
        m_atr = _fnum(mg.get("atr"), atr)
        if m_atr <= 0:
            m_atr = base_sl
        e.be_on = bool(mg.get("be_on", True))
        e.trail_on = bool(mg.get("trail_on", True))
        e.ts_on = bool(mg.get("ts_on", True))
        e.lock_r = _fnum(mg.get("lock_r"), 0.05)
        e.step = _fnum(mg.get("step"), max(0.05 * m_atr, 0.02))
        e.timeout = timeout_sec
        e.cap = max(3.0 * timeout_sec, 2700.0) if e.ts_on else max(timeout_sec, 3600.0)
        ca = ctx.get("close_at")
        e.close_at = _fnum(ca, 0.0) if ca is not None and _fnum(ca, 0.0) > 0 else None
        e.mgmt = {"be_on": e.be_on, "be_r": be_r, "trail_on": e.trail_on, "trail_start_r": ts_r,
                  "trail_atr": tr_atr, "trail_min_r": tmin_r, "atr": m_atr, "step": e.step, "ts_on": e.ts_on}
        e.cau = str(ctx.get("caution")) if ctx.get("caution") is not None else None
        e.mrr = _fnum(ctx.get("min_rr"), 0.0) if ctx.get("min_rr") is not None else None
        e.lm = str(ctx.get("lot_mode")) if ctx.get("lot_mode") is not None else None
        f_idx = BASE_IDX
        v_flag = h_flag = 0
        if applied is not None:
            vi = _var_index(getattr(applied, "sl_factor", 1.0), getattr(applied, "tp_factor", 1.0))
            f_idx = vi if vi is not None else BASE_IDX
            v_flag = 1 if getattr(applied, "veto", "") else 0
            h_flag = 1 if _fnum(getattr(applied, "risk_mult", 1.0), 1.0) < 1.0 else 0
        e.adv = {"v": v_flag, "h": h_flag, "f": f_idx}
        # Varianten (§5.2)
        e.sl, e.tp, e.stop, e.be_v, e.ts_v, e.td_v = [], [], [], [], [], []
        for sf, tf in VARIANTS:
            slv = base_sl * sf
            e.sl.append(slv)
            e.tp.append(base_tp * tf)
            e.stop.append(-slv)
            e.be_v.append(be_r * slv)
            e.ts_v.append(ts_r * slv)
            e.td_v.append(max(tr_atr * m_atr, tmin_r * slv))
        e.be_done = [False] * N_VAR
        e.trailing = [False] * N_VAR
        e.done = [False] * N_VAR
        e.pend = [None] * N_VAR
        e.r_exit = [0.0] * N_VAR
        e.e_exit = ["?"] * N_VAR
        e.live_n = N_VAR
        e.p_live, e.p_r, e.p_e = True, 0.0, ""
        e.mfe = e.mae = 0.0
        e.tm, e.mb, e.half = 0.0, None, False
        e.rmarks = [None, None, None]
        e.live = None
        self._regate(e, now)
        self._open.append(e)
        self._slot[model] = e
        return True

    # ------------------------------------------------------------------ on_tick (§5)
    def on_tick(self, now: float, bid: float, ask: float, continuous: bool = False) -> List[Dict[str, Any]]:
        try:
            if not (0.0 < bid <= ask < _INF and -_INF < now < _INF):
                return []
        except TypeError:
            return []
        last = self._last_tick
        self._last_tick = now
        if not self._open:
            self._last_bid, self._last_ask = bid, ask
            if self._dirty and self.path is not None:
                self._autosave()
            return []
        try:
            return self._tick(now, bid, ask, bool(continuous), last)
        except Exception as exc:  # pragma: no cover - Lernen darf den Handel nie stören
            self._err("on_tick", exc)
            return []

    def _tick(self, now: float, bid: float, ask: float, cont: bool, last: Optional[float]) -> List[Dict[str, Any]]:
        if cont:
            self._minute_mode = True
        fin: List[_Exp] = []
        if last is not None and now - last > TICK_GAP_SEC:
            fin.extend(self._gap(now))
        self._last_bid, self._last_ask = bid, ask
        gating = self.GATING
        bad: List[_Exp] = []
        for e in self._open:
            if now < e.opened:
                continue
            move = (bid - e.entry) if e.buy else (e.entry - ask)
            if gating and e.lo < move < e.hi and now < e.t_next:
                continue
            try:
                if self._process(e, move, now, cont, gating):
                    fin.append(e)
            except Exception as exc:  # Gift-Schutz: nur diese Erfahrung verwerfen
                self._err("Erfahrung", exc)
                bad.append(e)
        for e in bad:
            self._void(e)
        out: List[Dict[str, Any]] = []
        for e in fin:
            rec = self._finish(e, now)
            if rec is not None:
                out.append(rec)
        if self._dirty and self.path is not None:
            self._autosave()
        return out

    def _process(self, e: _Exp, move: float, now: float, cont: bool, gating: bool = True) -> bool:
        """Varianten dieses Ticks auswerten. True = Erfahrung komplett abgeschlossen."""
        age = now - e.opened
        if not e.done[BASE_IDX]:
            if move > e.mfe:
                e.mfe = move
                e.tm = age
            if move < e.mae:
                e.mae = move
            if not e.half and move >= 0.5 * e.base_sl:
                e.half = True
                e.mb = e.mae
            rm = e.rmarks
            for j in range(3):
                if rm[j] is None and age >= _R_MARKS[j]:
                    rm[j] = round(move / e.base_sl, 3)
        if gating and e.vlo < move < e.vhi and now < e.vt:
            e.lo = e.vlo if e.done[BASE_IDX] or e.vlo > e.mae else e.mae
            e.hi = e.vhi if e.done[BASE_IDX] or e.vhi < e.mfe else e.mfe
            return False
        # --- einfache Basis (ShadowBook-Kopie) ---
        if e.p_live:
            r = move / e.base_sl
            out = ""
            if move <= -e.base_sl:
                out, r = "SL", (-1.0 if cont else max(r, -2.0))
            elif move >= e.base_tp:
                out, r = "TP", e.rr
            elif now - e.opened >= e.timeout:
                out, r = "Zeit", max(-1.0, min(e.rr, r))
            if out:
                e.p_live, e.p_r, e.p_e = False, round(r, 4), out
                if self._slot.get(e.model) is e:
                    del self._slot[e.model]
        # --- verwaltete Varianten ---
        if e.live_n:
            ts_hit = e.ts_on and age >= e.timeout
            cap_hit = age >= e.cap
            close_hit = e.close_at is not None and now >= e.close_at
            mm = self._minute_mode
            minute = int(now // 60)
            done, stop_l, tp_l, sl_l = e.done, e.stop, e.tp, e.sl
            for i in range(N_VAR):
                if done[i]:
                    continue
                stop = stop_l[i]
                pm = e.pend[i]
                if pm is not None:
                    if minute > pm:
                        self._exit(e, i, tp_l[i], "T")
                    elif move <= stop:
                        self._exit(e, i, stop - 0.05, "S" if stop < 0 else "B")
                    continue
                slv = sl_l[i]
                if move <= stop:
                    fill = stop if cont else (move if move < stop else stop)
                    floor = e.floor_r * slv
                    if fill < floor:
                        fill = floor
                    self._exit(e, i, fill, "S" if stop < 0 else "B")
                    continue
                if move >= tp_l[i]:
                    if mm:
                        e.pend[i] = minute
                    else:
                        self._exit(e, i, tp_l[i], "T")
                    continue
                if close_hit:
                    self._exit(e, i, move, "N")
                    continue
                if ts_hit and move < 0.25 * slv:
                    self._exit(e, i, move, "Z")
                    continue
                if cap_hit:
                    self._exit(e, i, _clip(move, -slv, tp_l[i]), "K")
                    continue
                target = -_INF
                if e.be_on and move >= e.be_v[i]:
                    e.be_done[i] = True
                    target = e.lock_r * slv
                if e.trail_on and move >= e.ts_v[i]:
                    e.trailing[i] = True
                    t2 = move - e.td_v[i]
                    if t2 > target:
                        target = t2
                if target >= stop + e.step:
                    stop_l[i] = target
        if not e.p_live and not e.live_n:
            return True
        self._regate(e, now)
        return False

    def _exit(self, e: _Exp, i: int, fill: float, code: str) -> None:
        e.done[i] = True
        e.r_exit[i] = fill
        e.e_exit[i] = code
        e.pend[i] = None
        e.live_n -= 1

    def _regate(self, e: _Exp, now: float) -> None:
        """Schwellen neu setzen: solange lo < move < hi und now < t_next, ändert ein Tick nichts (exakt)."""
        vlo, vhi, vt = -_INF, _INF, _INF
        age = now - e.opened
        if e.live_n:
            vt = e.opened + e.cap
            ts_wait = e.ts_on and age < e.timeout
            if ts_wait:
                vt = min(vt, e.opened + e.timeout)
            if e.close_at is not None:
                vt = min(vt, e.close_at)
            ts_act = e.ts_on and not ts_wait
            for i in range(N_VAR):
                if e.done[i]:
                    continue
                st = e.stop[i]
                if st > vlo:
                    vlo = st
                pm = e.pend[i]
                if pm is not None:
                    t_min = (pm + 1) * 60.0
                    if t_min < vt:
                        vt = t_min
                    continue
                if ts_act:
                    q = 0.25 * e.sl[i]
                    if q > vlo:
                        vlo = q
                h = e.tp[i]
                if e.be_on and not e.be_done[i] and e.be_v[i] < h:
                    h = e.be_v[i]
                if e.trail_on:
                    q = (st + e.step + e.td_v[i]) if e.trailing[i] else e.ts_v[i]
                    if q < h:
                        h = q
                if h < vhi:
                    vhi = h
        if e.p_live:
            if -e.base_sl > vlo:
                vlo = -e.base_sl
            if e.base_tp < vhi:
                vhi = e.base_tp
            vt = min(vt, e.opened + e.timeout)
        if not e.done[BASE_IDX]:
            for j in range(3):
                if e.rmarks[j] is None:
                    vt = min(vt, e.opened + _R_MARKS[j])
            e.lo = vlo if vlo > e.mae else e.mae
            e.hi = vhi if vhi < e.mfe else e.mfe
        else:
            e.lo, e.hi = vlo, vhi
        e.vlo, e.vhi, e.vt, e.t_next = vlo, vhi, vt, vt

    def _gap(self, now: float) -> List[_Exp]:
        """Tick-Lücke (Wochenende, Verbindung weg): fällige Erfahrungen zum letzten Kurs schließen, Rest verwerfen."""
        fin: List[_Exp] = []
        bid, ask = self._last_bid, self._last_ask
        for e in list(self._open):
            if e.opened + e.cap <= now and bid > 0:
                move = (bid - e.entry) if e.buy else (e.entry - ask)
                for i in range(N_VAR):
                    if e.done[i]:
                        continue
                    if e.pend[i] is not None:
                        self._exit(e, i, e.tp[i], "T")
                    else:
                        self._exit(e, i, _clip(move, -e.sl[i], e.tp[i]), "K")
                if e.p_live:
                    e.p_live, e.p_r, e.p_e = False, round(max(-1.0, min(e.rr, move / e.base_sl)), 4), "Zeit"
                if self._slot.get(e.model) is e:
                    del self._slot[e.model]
                self._open.remove(e)
                fin.append(e)
            else:
                self._void(e)
        return fin

    def _void(self, e: _Exp) -> None:
        if e in self._open:
            self._open.remove(e)
        if self._slot.get(e.model) is e:
            del self._slot[e.model]
        self._n_void += 1

    # ------------------------------------------------------------------ Abschluss (§3.3)
    def _build_record(self, e: _Exp, now: float) -> Dict[str, Any]:
        spread = e.spread
        r_list = []
        for i in range(N_VAR):
            code = e.e_exit[i]
            cost = e.entry_slip + (e.sl_slip if code in ("S", "B") else 0.0)
            rb = (e.r_exit[i] - cost) / (e.sl[i] + spread)
            r_list.append(round(_clip(rb, R_MIN, R_MAX), 3) if math.isfinite(rb) else 0.0)
        bsl = e.base_sl
        rec: Dict[str, Any] = {
            "id": e.id, "t": round(e.opened, 3), "te": round(now, 3), "day": e.day, "m": e.model, "s": e.side,
            "sl": round(e.base_sl, 5), "tp": round(e.base_tp, 5), "rr": round(e.rr, 4), "atr": round(e.atr, 5),
            "sp": round(spread / bsl, 5), "xc": round(e.entry_slip / bsl, 5), "xs": round(e.sl_slip / bsl, 5),
            "ses": e.lab["ses"], "tr": e.lab["tr"], "vol": e.lab["vol"], "cost": e.lab["cost"],
            "news": e.lab["news"], "ph": e.lab["ph"], "grp": e.lab["grp"],
            "x": e.x, "pp": None if e.pp is None else round(e.pp, 5), "pb": None if e.pb is None else round(e.pb, 5),
            "cau": e.cau, "mrr": e.mrr, "lm": e.lm, "adv": dict(e.adv),
            "r": r_list, "e": "".join(e.e_exit), "p": e.p_r, "pe": e.p_e,
            "mfe": round(e.mfe / bsl, 3), "mae": round(e.mae / bsl, 3), "tm": round(e.tm, 1),
            "mb": round((e.mb if e.mb is not None else e.mae) / bsl, 3),
            "r5": e.rmarks[0], "r10": e.rmarks[1], "r15": e.rmarks[2], "k": None,
        }
        return rec

    def _finish(self, e: _Exp, now: float) -> Optional[Dict[str, Any]]:
        if e in self._open:
            self._open.remove(e)
        if self._slot.get(e.model) is e:
            del self._slot[e.model]
        rec = None
        appended = False
        try:
            rec = self._build_record(e, now)
            m = e.model
            st = self._ms.get(m)
            if st is None:
                st = self._ms[m] = new_model_state(m)
            lst = self._recs.setdefault(m, [])
            lst.append(rec)
            appended = True
            self._trim(m)
            register_record(st, rec)
            elig = eligible(rec)
            if elig:
                y = 1 if rec["r"][BASE_IDX] >= WIN_R else 0
                self._pall[0] += y
                self._pall[1] += 1
                self._welford(e.raw)
                if e.atr > 0 and rec["ses"] in SESSIONS:
                    self._atr[rec["ses"]].append(e.atr)
                    self._atr_med.pop(rec["ses"], None)
                if e.pp is not None and e.pb is not None and m not in NO_LEARN_MODELS:
                    self._pm.learn(e.x, m in TREND_FOLLOW, rec["ses"], rec["ph"], e.pp, e.pb, float(y))
            if e.live is not None:
                rec["lg"] = 1
                self._add_live_gap(m, e.live - rec["r"][int(rec["adv"]["f"])])
            self._recompute(m, now)
            self._total += 1
            self._updated = now
        except Exception as exc:
            self._err("Abschluss", exc)
            if appended and rec is not None:
                lst = self._recs.get(e.model, [])
                if rec in lst:
                    lst.remove(rec)
            self._snap = None
            return None
        self._dirty = True
        self._snap = None
        return rec

    def _trim(self, m: str) -> None:
        lst = self._recs.get(m, [])
        while len(lst) > KEEP_PER_MODEL:
            old = lst.pop(0)
            self._rec_json.pop(int(old.get("id") or 0), None)
            if eligible(old):
                self._pall[0] -= 1 if old["r"][BASE_IDX] >= WIN_R else 0
                self._pall[1] -= 1

    def _welford(self, raw: Sequence[float]) -> None:
        f = self._feat
        f["n"] += 1
        n = f["n"]
        mean, m2 = f["mean"], f["m2"]
        for j in range(N_FEAT):
            v = _fnum(raw[j] if j < len(raw) else 0.0)
            d = v - mean[j]
            mean[j] += d / n
            m2[j] += d * (v - mean[j])

    def _add_live_gap(self, m: str, gap: float) -> None:
        if math.isfinite(gap):
            self._live.setdefault(m, deque(maxlen=50)).append(round(gap, 4))

    def _recompute(self, m: str, now: float) -> None:
        st = self._ms.get(m)
        if st is None:
            st = self._ms[m] = new_model_state(m)
        _recompute_model(self._recs.get(m, []), st, now, caution=self._cur["caution"], min_rr=self._cur["min_rr"],
                         lot_mode=self._cur["lot_mode"], sltp_on=self._sltp_on())
        self._aggregate(m, now)
        self._snap = None

    def _aggregate(self, m: str, now: float) -> None:
        """Anzeige-Kennzahlen + Basis-Trefferquote je Methode (Cache für advise/snapshot)."""
        recs = self._recs.get(m, [])
        E = [r for r in recs if eligible(r)]
        ws = _weights(E, now, self._cur["caution"])
        agg: Dict[str, Any] = {"n": len(E), "n_stopp": sum(1 for r in recs if r.get("news") == "stopp")}
        if E:
            base = [r["r"][BASE_IDX] for r in E]
            agg["exp_r"] = round(sum(base) / len(base), 3)
            agg["winrate"] = round(sum(1 for v in base if v > 0) / len(base), 3)
            agg["exp_r_plain"] = round(sum(_fnum(r.get("p")) for r in E) / len(E), 3)
            W = sum(ws)
            W2 = sum(w * w for w in ws)
            agg["n_eff"] = round(W * W / W2, 1) if W2 > 0 else 0.0
            agg["days"] = len({r["day"] for r in E})
            agg["p_wy"] = sum(w for w, r in zip(ws, E) if r["r"][BASE_IDX] >= WIN_R)
            agg["p_w"] = W
        else:
            agg.update(exp_r=None, winrate=None, exp_r_plain=None, n_eff=0.0, days=0, p_wy=0.0, p_w=0.0)
        # Wirkung der Sperren / des halben Einsatzes seit Beginn
        st = self._ms.get(m) or {}
        imp: Dict[str, Tuple[float, int]] = {}
        for key, fl in (st.get("flags") or {}).items():
            d, lab = key.split(":", 1)
            rk = dict((dd, kk) for dd, kk, _l in DIMS).get(d, d)
            since = _fnum(fl.get("since"), _INF)
            tot, cnt = 0.0, 0
            for r in E:
                if r["t"] >= since and r.get(rk) == lab and (r.get("adv") or {}).get("v" if fl.get("tier") == "veto"
                                                                                       else "h"):
                    tot += r["r"][BASE_IDX]
                    cnt += 1
            imp[key] = (round(tot, 2), cnt)
        ml = st.get("ml") or {}
        if ml.get("on"):
            since = _fnum(ml.get("since"), _INF)
            tot, cnt = 0.0, 0
            for r in E:
                if r["t"] >= since and (r.get("adv") or {}).get("h"):
                    tot += r["r"][BASE_IDX]
                    cnt += 1
            imp["_model"] = (round(tot, 2), cnt)
        agg["impact"] = imp
        self._agg[m] = agg

    # ------------------------------------------------------------------ Live-Abgleich (§3.6)
    def on_live_trade(self, model: str, opened: float, r_budget: float) -> None:
        try:
            opened, r_budget = float(opened), float(r_budget)
            if not (math.isfinite(opened) and math.isfinite(r_budget)):
                return
            for e in self._open:
                if e.model == model and abs(e.opened - opened) <= LIVE_LINK_SEC:
                    e.live = r_budget
                    return
            for rec in reversed(self._recs.get(model, [])):
                if abs(rec["t"] - opened) <= LIVE_LINK_SEC:
                    if rec.get("lg") is None:
                        rec["lg"] = 1
                        self._rec_json.pop(int(rec.get("id") or 0), None)
                        self._add_live_gap(model, r_budget - rec["r"][int((rec.get("adv") or {}).get("f",
                                                                                                    BASE_IDX))])
                        self._dirty = True
                        self._snap = None
                    return
        except Exception as exc:
            self._err("on_live_trade", exc)

    def variant_r_values(self, model: str, sl_f: float, tp_f: float, n: int = 30) -> List[float]:
        """Verwaltete R (in Einheiten des SL DIESER Variante) der letzten n geeigneten Erfahrungen, alt -> neu."""
        try:
            vi = _var_index(sl_f, tp_f)
            if vi is None or model not in self._recs or n <= 0:
                return []
            sf = VARIANTS[vi][0]
            out = []
            for rec in reversed(self._recs[model]):
                if not eligible(rec) or (vi != BASE_IDX and not record_admissible(rec, vi)):
                    continue
                rb = rec["r"][vi]
                code = rec["e"][vi] if len(rec.get("e", "")) == N_VAR else ""
                rsl = (rb * (sf + rec.get("sp", 0.0)) + rec.get("xc", 0.0)
                       + (rec.get("xs", 0.0) if code in ("S", "B") else 0.0)) / sf
                out.append(round(rsl, 4))
                if len(out) >= n:
                    break
            out.reverse()
            return out
        except Exception as exc:
            self._err("variant_r_values", exc)
            return []

    # ------------------------------------------------------------------ Anzeige
    def _per_model(self, m: str) -> Dict[str, Any]:
        st = self._ms.get(m) or new_model_state(m)
        agg = self._agg.get(m) or {}
        cur = int(st.get("cur", BASE_IDX))
        sf, tf = VARIANTS[cur] if 0 <= cur < N_VAR else (1.0, 1.0)
        flags = st.get("flags") or {}
        probe = st.get("probe")
        live = self._live.get(m)
        bonus = st.get("bonus")
        out = {
            "n": agg.get("n", 0), "exp_r": agg.get("exp_r"), "winrate": agg.get("winrate"),
            "sl_factor": sf, "tp_factor": tf,
            "vetoes": [BUCKET_TEXT.get(k, k) for k, fl in flags.items() if fl.get("tier") == "veto"],
            "half": [BUCKET_TEXT.get(k, k) for k, fl in flags.items() if fl.get("tier") != "veto"],
            "bonus": [BUCKET_TEXT.get(bonus["key"], bonus["key"])] if bonus else [],
            "model_note": "Methode insgesamt schwach" if (st.get("ml") or {}).get("on") else "",
            "probe": ({"text": f"testet: {variant_text(*VARIANTS[int(probe['cand'])])}",
                       "k": max(0, int(st.get("k", 0)) - int(probe.get("k0", 0))), "need": PROBE_LEN}
                      if probe else None),
            "n_eff": agg.get("n_eff", 0.0), "days": agg.get("days", 0), "exp_r_plain": agg.get("exp_r_plain"),
            "n_stopp": agg.get("n_stopp", 0),
            "live_gap_r": round(sum(live) / len(live), 3) if live else None, "n_live": len(live) if live else 0,
        }
        return out

    def _adjustments(self) -> List[Dict[str, Any]]:
        adj: List[Dict[str, Any]] = []
        for m in ALL_MODELS:
            st = self._ms.get(m)
            if st is None:
                continue
            agg = self._agg.get(m) or {}
            imp = agg.get("impact") or {}
            n_eff = float(agg.get("n_eff") or 0.0)
            conf = "vorläufig" if n_eff < 40 else "deutlich"
            for key, fl in (st.get("flags") or {}).items():
                txt = BUCKET_TEXT.get(key, key)
                n, G, mean = int(fl.get("n", 0)), int(fl.get("G", 0)), _fnum(fl.get("mean"))
                fc = "vorläufig" if _fnum(fl.get("n_eff"), 0.0) < 40 else "deutlich"
                ir, nb = imp.get(key, (0.0, 0))
                if fl.get("tier") == "veto":
                    a = {"model": m, "kind": "veto", "text": f"{txt} gesperrt {_evidence(n, G, mean)}"}
                else:
                    a = {"model": m, "kind": "half", "text": f"halber Einsatz {txt} {_evidence(n, G, mean)}"}
                a.update(n=n, days=G, mean_r=round(mean, 3), confidence=fc, since=fl.get("since"),
                         impact_r=ir, n_blocked=nb)
                adj.append(a)
            ml = st.get("ml") or {}
            if ml.get("on"):
                n, G, mean = int(ml.get("n", 0)), int(ml.get("G", 0)), _fnum(ml.get("mean"))
                ir, nb = imp.get("_model", (0.0, 0))
                adj.append({"model": m, "kind": "model",
                            "text": f"Methode insgesamt schwach – halber Einsatz {_evidence(n, G, mean)}",
                            "n": n, "days": G, "mean_r": round(mean, 3),
                            "confidence": "vorläufig" if _fnum(ml.get("n_eff"), 0.0) < 40 else "deutlich",
                            "since": ml.get("since"), "impact_r": ir, "n_blocked": nb})
            cur = int(st.get("cur", BASE_IDX))
            ad = st.get("adopted") or {}
            if cur != BASE_IDX and 0 <= cur < N_VAR:
                n, G, gain = int(ad.get("n", 0)), int(ad.get("days", 0)), _fnum(ad.get("gain_r"))
                adj.append({"model": m, "kind": "sltp",
                            "text": f"{variant_text(*VARIANTS[cur])} – besser {_evidence(n, G, gain)}",
                            "n": n, "days": G, "mean_r": round(gain, 3), "confidence": conf,
                            "since": ad.get("ts")})
            probe = st.get("probe")
            if probe:
                k = max(0, int(st.get("k", 0)) - int(probe.get("k0", 0)))
                adj.append({"model": m, "kind": "probe",
                            "text": f"testet: {variant_text(*VARIANTS[int(probe['cand'])])} ({k}/{PROBE_LEN})",
                            "confidence": "vorläufig"})
            note = st.get("sltp_note")
            if note and cur == BASE_IDX:
                adj.append({"model": m, "kind": "info", "text": str(note.get("text", "")), "since": note.get("ts")})
            bonus = st.get("bonus")
            if bonus:
                adj.append({"model": m, "kind": "info",
                            "text": (f"läuft besser {BUCKET_TEXT.get(bonus['key'], bonus['key'])} "
                                     f"{_evidence(int(bonus.get('n', 0)), int(bonus.get('G', 0)), _fnum(bonus.get('mean')))}"
                                     " – nur Info"),
                            "n": int(bonus.get("n", 0)), "days": int(bonus.get("G", 0)),
                            "mean_r": round(_fnum(bonus.get("mean")), 3), "confidence": conf})
        for m, dq in self._live.items():
            if len(dq) >= 10:
                g = sum(dq) / len(dq)
                if g <= -0.10:
                    adj.append({"model": m, "kind": "info", "n": len(dq), "mean_r": round(g, 3),
                                "text": f"Live im Schnitt {_de(-g, 2)} R schlechter als virtuell (Spread/Schlupf)"})
        adj.sort(key=lambda a: (_KIND_ORDER.get(a["kind"], 9), -abs(_fnum(a.get("mean_r")))))
        return adj[:8]

    def _snapshot_core(self) -> Dict[str, Any]:
        per = {}
        for m in ALL_MODELS:
            if m in self._recs or m in self._ms:
                per[m] = self._per_model(m)
        return {"per_model": per, "p_model": self._pm.public(), "adjustments": self._adjustments()}

    def snapshot(self) -> Dict[str, Any]:
        try:
            if self._snap is None:
                self._snap = self._snapshot_core()
            core = self._snap
            return {
                "enabled": self._is_enabled(),
                "experiences": self._total,
                "open": len(self._open),
                "per_model": core["per_model"],
                "p_model": dict(core["p_model"]),
                "adjustments": list(core["adjustments"]),
                "updated": self._updated,
                "sim": bool(self.sim),
                "learning_error": self.learning_error,
            }
        except Exception as exc:
            self._err("snapshot", exc)
            return {"enabled": self._is_enabled(), "experiences": self._total, "open": len(self._open),
                    "per_model": {}, "p_model": self._pm.public(), "adjustments": [], "updated": self._updated,
                    "sim": bool(self.sim), "learning_error": self.learning_error}

    def summary(self, since: Optional[float] = None) -> Dict[str, Any]:
        """Kompakt für KI-Coach und Telegram (keine Konto-Daten)."""
        try:
            return self._summary(since)
        except Exception as exc:
            self._err("summary", exc)
            return {"experiences": 0, "since": since, "per_model": {}, "buckets_worst": [], "buckets_best": [],
                    "n_tests": 0, "p_model": self._pm.public(), "adjustments": []}

    def _summary(self, since: Optional[float]) -> Dict[str, Any]:
        now = self._updated if self._updated is not None else time.time()
        snap = self.snapshot()
        per: Dict[str, Any] = {}
        buckets: List[Dict[str, Any]] = []
        n_learn = 0
        n_exp = 0
        for m in ALL_MODELS:
            recs = self._recs.get(m, [])
            if since is not None:
                recs = [r for r in recs if _fnum(r.get("te"), r["t"]) >= since]
            n_exp += len(recs)
            if m not in snap["per_model"] and not recs:
                continue
            pm = dict(snap["per_model"].get(m) or self._per_model(m))
            E = [r for r in recs if eligible(r)]
            if since is not None:
                pm["n"] = len(E)
                pm["exp_r"] = round(sum(r["r"][BASE_IDX] for r in E) / len(E), 3) if E else None
                pm["winrate"] = round(sum(1 for r in E if r["r"][BASE_IDX] > 0) / len(E), 3) if E else None
            ws = _weights(E, now, self._cur["caution"])
            # Varianten gegen die Basis
            top = []
            idx = list(range(len(E)))
            for vi in _ADOPT_IDX:
                if vi == BASE_IDX:
                    continue
                st = _paired_stats(E, ws, idx, vi, BASE_IDX)
                if st is None:
                    continue
                top.append({"variant": variant_text(*VARIANTS[vi]), "sl": VARIANTS[vi][0], "tp": VARIANTS[vi][1],
                            "mean_d": round(st.mean, 3), "t": round(st.t, 2), "n": st.cnt})
            top.sort(key=lambda v: -v["t"])
            pm["variants_top"] = top[:3]
            # Einstand-Statistik (für spätere be_r-Abstimmung)
            half_hit = [r for r in E if _fnum(r.get("mfe")) >= 0.5]
            lost = sum(1 for r in half_hit if r["r"][BASE_IDX] < 0)
            tms = sorted(_fnum(r.get("tm")) for r in E)
            pm["be_stats"] = {"reached_half_then_lost": round(lost / len(half_hit), 3) if half_hit else None,
                              "median_t_mfe": tms[len(tms) // 2] if tms else None}
            per[m] = pm
            if m in NO_LEARN_MODELS or not E:
                continue
            n_learn += 1
            rs = [r["r"][BASE_IDX] for r in E]
            dys = [r["day"] for r in E]
            bks = [_rec_buckets(r) for r in E]
            s_model = max(_sd_w(rs, ws), SD_FLOOR)
            allidx = list(range(len(E)))
            for b, key in enumerate(BUCKETS):
                A = _sub(allidx, bks, b, True)
                B = _sub(allidx, bks, b, False)
                if len(A) < 5 or len(B) < 5:
                    continue
                a = _subset_stats(A, rs, ws, dys, s_model)
                bb = _subset_stats(B, rs, ws, dys, s_model)
                if a is None or bb is None:
                    continue
                tc = _contrast(a, bb, s_model)
                d, lab = key.split(":", 1)
                buckets.append({"model": m, "dim": d, "bucket": lab, "text": BUCKET_TEXT.get(key, key), "n": a.cnt,
                                "mean_r": round(a.mean, 3), "t": round(a.t, 2), "n_eff": round(a.n, 1),
                                "days": a.G,
                                "significant": bool(abs(a.t) >= 3.0 and a.n >= 20 and abs(tc) >= 2.5)})
        worst = sorted([b for b in buckets if b["t"] < 0], key=lambda b: b["t"])[:8]
        best = sorted([b for b in buckets if b["t"] > 0], key=lambda b: -b["t"])[:8]
        return {"experiences": n_exp if since is not None else self._total, "since": since, "per_model": per,
                "buckets_worst": worst, "buckets_best": best, "n_tests": N_BUCKETS * n_learn,
                "p_model": snap["p_model"], "adjustments": snap["adjustments"]}

    # ------------------------------------------------------------------ Persistenz (§12)
    def reset(self) -> None:
        """Alles vergessen (auch die Datei, neue Epoche)."""
        self._clear()
        self._snap = None
        if self.path is None:
            return
        try:
            bak = self._bak_path()
            if bak.exists():
                bak.unlink()
        except OSError as exc:
            self._err("reset", exc)
        self._dirty = True
        self._write(force=True)

    def save(self) -> None:
        if self.path is None or not self._dirty:
            return
        self._write()

    def _autosave(self) -> None:
        if time.monotonic() - self._last_save >= SAVE_MIN_INTERVAL:
            self._write()

    def _bak_path(self) -> Path:
        assert self.path is not None
        return self.path.with_name(self.path.name + ".bak")

    def _rec_text(self, rec: Dict[str, Any]) -> str:
        key = int(rec.get("id") or 0)
        txt = self._rec_json.get(key)
        if txt is None:
            try:
                txt = json.dumps(rec, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
            except ValueError:
                txt = json.dumps(_jsonable(rec), separators=(",", ":"), ensure_ascii=False, allow_nan=False)
            if key:
                self._rec_json[key] = txt
        return txt

    def _to_text(self) -> str:
        """Kopf (klein, "epoch" in den ersten Bytes) + zwischengespeicherte Datensatz-Texte."""
        head = self._to_json(with_recs=False)
        try:
            htxt = json.dumps(head, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        except ValueError:
            htxt = json.dumps(_jsonable(head), separators=(",", ":"), ensure_ascii=False, allow_nan=False)
        recs = sorted((r for lst in self._recs.values() for r in lst), key=lambda r: (r.get("te", r["t"]), r["id"]))
        return htxt[:-1] + ',"recs":[' + ",".join(self._rec_text(r) for r in recs) + "]}"

    def _to_json(self, with_recs: bool = True) -> Dict[str, Any]:
        recs = sorted((r for lst in self._recs.values() for r in lst), key=lambda r: (r.get("te", r["t"]), r["id"])) \
            if with_recs else []
        models = {}
        for m, st in self._ms.items():
            models[m] = {k: v for k, v in st.items()}
        return {
            "version": FILE_VERSION, "grid": {"sl": list(GRID_SL), "tp": list(GRID_TP)}, "epoch": self._epoch,
            "saved": round(time.time(), 3), "total": self._total, "next_id": self._next_id,
            "cur": dict(self._cur), "updated": self._updated,
            "models": models, "atr": {s: [round(v, 5) for v in dq] for s, dq in self._atr.items()},
            "feat": {"n": self._feat["n"], "mean": list(self._feat["mean"]), "m2": list(self._feat["m2"])},
            "pm": self._pm.to_json(), "live": {m: list(dq) for m, dq in self._live.items()},
            **({"recs": recs} if with_recs else {}),
        }

    @staticmethod
    def _file_epoch(path: Path) -> Optional[str]:
        try:
            with open(path, "rb") as fh:
                head = fh.read(4096)
        except OSError:
            return None
        mt = _EPOCH_RE.search(head)
        return mt.group(1).decode("ascii") if mt else None

    def _write(self, force: bool = False) -> None:
        if self.path is None:
            return
        path = self.path
        tmp = path.with_name(f"{path.name}.{os.getpid()}.tmp")
        try:
            text = self._to_text()
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                fh.write(text)
                fh.flush()
                os.fsync(fh.fileno())
            if not force and path.exists():
                ep = self._file_epoch(path)
                if ep is not None and ep != self._epoch:
                    # Eine andere Instanz hat zurückgesetzt -> neu laden statt überschreiben
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    self._load()
                    return
                if time.monotonic() - self._last_bak >= BAK_INTERVAL or not self._bak_path().exists():
                    try:
                        shutil.copyfile(str(path), str(self._bak_path()))
                        self._last_bak = time.monotonic()
                    except OSError as exc:
                        self._err("Sicherung", exc)
            os.replace(str(tmp), str(path))
            self._dirty = False
            self._last_save = time.monotonic()
        except OSError as exc:
            self._err("Speichern", exc)
            self._last_save = time.monotonic()      # nicht bei jedem Tick neu versuchen
            try:
                if tmp.exists():
                    os.remove(tmp)
            except OSError:
                pass

    def _cleanup_tmp(self) -> None:
        assert self.path is not None
        try:
            for p in self.path.parent.glob(self.path.name + ".*.tmp"):
                try:
                    if time.time() - p.stat().st_mtime > TMP_MAX_AGE:
                        p.unlink()
                except OSError:
                    pass
        except OSError:
            pass

    def _read_file(self, p: Path) -> Optional[Dict[str, Any]]:
        """None = Datei fehlt. Wirft bei unlesbarer/zu großer/kaputter Datei."""
        if not p.exists():
            return None
        if p.stat().st_size > MAX_FILE_BYTES:
            raise ValueError("Datei zu groß")
        with open(p, "r", encoding="utf-8") as fh:
            data = json.load(fh)
        if not isinstance(data, dict) or not isinstance(data.get("recs", []), list):
            raise ValueError("unerwartetes Format")
        return data

    def _load(self) -> None:
        self._clear()
        if self.path is None:
            return
        self._cleanup_tmp()
        data = None
        try:
            data = self._read_file(self.path)
        except Exception as exc:
            log.warning("Lern-Datei unlesbar (%s) – wird als .corrupt beiseitegelegt", type(exc).__name__)
            try:
                os.replace(str(self.path), str(self.path.with_name(self.path.name + ".corrupt")))
            except OSError:
                pass
            data = None
        from_bak = False
        if data is None:
            try:
                data = self._read_file(self._bak_path())
                from_bak = data is not None
            except Exception as exc:
                log.warning("Lern-Sicherung unlesbar (%s)", type(exc).__name__)
                data = None
        if data is None:
            self._epoch = secrets.token_hex(8)
            return
        try:
            self._apply(data)
        except Exception as exc:  # pragma: no cover - _apply prüft selbst, das ist das letzte Netz
            self._err("Laden", exc)
            self._clear()
        if from_bak:
            self._dirty = True

    def _apply(self, data: Dict[str, Any]) -> None:
        ep = data.get("epoch")
        self._epoch = ep if isinstance(ep, str) and re.fullmatch(r"[0-9a-f]{16}", ep) else secrets.token_hex(8)
        grid = data.get("grid") or {}
        try:
            grid_ok = (int(data.get("version", 0)) == FILE_VERSION
                       and [float(v) for v in grid.get("sl", [])] == list(GRID_SL)
                       and [float(v) for v in grid.get("tp", [])] == list(GRID_TP))
        except (TypeError, ValueError):
            grid_ok = False
        base_old = BASE_IDX
        if not grid_ok:
            try:
                sl_old = [float(v) for v in grid.get("sl", [])]
                tp_old = [float(v) for v in grid.get("tp", [])]
                base_old = sl_old.index(1.0) * len(tp_old) + tp_old.index(1.0)
            except (TypeError, ValueError, AttributeError):
                base_old = -1
        cur = data.get("cur") if isinstance(data.get("cur"), dict) else {}
        self._cur = {"caution": cur.get("caution") if isinstance(cur.get("caution"), str) else None,
                     "min_rr": _fnum(cur.get("min_rr"), 0.0) if cur.get("min_rr") is not None else None,
                     "lot_mode": cur.get("lot_mode") if isinstance(cur.get("lot_mode"), str) else None}
        max_id = 0
        for raw in data.get("recs") or []:
            rec = self._valid_rec(raw, grid_ok, base_old)
            if rec is None:
                continue
            self._recs.setdefault(rec["m"], []).append(rec)
            max_id = max(max_id, int(rec.get("id") or 0))
        for m in list(self._recs):
            self._recs[m].sort(key=lambda r: (_fnum(r.get("te"), r["t"]), int(r.get("id") or 0)))
            del self._recs[m][:-KEEP_PER_MODEL]
        self._next_id = max(int(_fnum(data.get("next_id"), 1)), max_id + 1)
        # Methoden-Zustand (Flags, Hysterese, SL/TP)
        models = data.get("models") if isinstance(data.get("models"), dict) else {}
        for m, recs in self._recs.items():
            st = self._valid_state(m, models.get(m), recs, grid_ok)
            self._ms[m] = st
        # Merkmals-Statistik, ATR-Speicher, Treffer-Modell, Live-Abgleich
        feat = data.get("feat") if isinstance(data.get("feat"), dict) else {}
        try:
            n = int(feat.get("n", 0))
            mean = [float(v) for v in feat.get("mean", [])]
            m2 = [float(v) for v in feat.get("m2", [])]
            if n >= 0 and len(mean) == N_FEAT and len(m2) == N_FEAT and all(math.isfinite(v) for v in mean + m2) \
                    and all(v >= 0 for v in m2):
                self._feat = {"n": n, "mean": mean, "m2": m2}
        except (TypeError, ValueError):
            pass
        atr = data.get("atr") if isinstance(data.get("atr"), dict) else {}
        for s in SESSIONS:
            vals = atr.get(s) if isinstance(atr.get(s), list) else []
            for v in vals[-ATR_RESERVOIR:]:
                fv = _fnum(v, 0.0)
                if fv > 0:
                    self._atr[s].append(fv)
        self._pm = PModel.from_json(data.get("pm"))
        live = data.get("live") if isinstance(data.get("live"), dict) else {}
        for m, vals in live.items():
            if m in _ALL and isinstance(vals, list):
                dq: Deque[float] = deque(maxlen=50)
                for v in vals[-50:]:
                    fv = _fnum(v, _INF)
                    if math.isfinite(fv):
                        dq.append(fv)
                self._live[m] = dq
        self._pall = [0, 0]
        for lst in self._recs.values():
            for r in lst:
                if eligible(r):
                    self._pall[0] += 1 if r["r"][BASE_IDX] >= WIN_R else 0
                    self._pall[1] += 1
        self._total = max(int(_fnum(data.get("total"), 0)), sum(len(v) for v in self._recs.values()))
        upd = data.get("updated")
        self._updated = _fnum(upd) if upd is not None else None
        now = self._updated if self._updated is not None else time.time()
        for m in self._recs:
            self._aggregate(m, now)
        self._snap = None

    @staticmethod
    def _valid_rec(raw: Any, grid_ok: bool, base_old: int) -> Optional[Dict[str, Any]]:
        if not isinstance(raw, dict) or raw.get("m") not in _ALL:
            return None
        try:
            t = float(raw.get("t"))
            r = [float(v) for v in raw.get("r")]
            sl = float(raw.get("sl"))
            day = int(raw.get("day"))
        except (TypeError, ValueError):
            return None
        if not math.isfinite(t) or not (sl > 0 and math.isfinite(sl)):
            return None
        if not all(math.isfinite(v) and R_MIN <= v <= R_MAX for v in r):
            return None
        rec = dict(raw)
        if grid_ok:
            if len(r) != N_VAR:
                return None
        else:
            if not (0 <= base_old < len(r)):
                return None
            r = [r[base_old]] * N_VAR
            rec["nv"] = 1
            rec["e"] = "?" * N_VAR
        rec["t"], rec["r"], rec["sl"], rec["day"] = t, r, sl, day
        rec["te"] = _fnum(raw.get("te"), t)
        for key, dflt in (("tp", sl), ("rr", 1.0), ("atr", 0.0), ("sp", 0.0), ("xc", 0.0), ("xs", 0.0),
                          ("p", 0.0), ("mfe", 0.0), ("mae", 0.0), ("tm", 0.0), ("mb", 0.0)):
            rec[key] = _fnum(raw.get(key), dflt)
        for key, dflt in (("ses", "andere"), ("tr", "neutral"), ("vol", "unbekannt"), ("cost", "niedrig"),
                          ("news", "normal"), ("ph", "kern"), ("grp", "Tag"), ("s", "BUY"), ("pe", "")):
            v = raw.get(key)
            rec[key] = v if isinstance(v, str) else dflt
        e = raw.get("e")
        if not isinstance(e, str) or len(e) != N_VAR:
            rec["e"] = "?" * N_VAR
        x = raw.get("x")
        rec["x"] = [_fnum(v) for v in x] if isinstance(x, list) and len(x) == N_FEAT else [0.0] * N_FEAT
        adv = raw.get("adv") if isinstance(raw.get("adv"), dict) else {}
        f_idx = int(_fnum(adv.get("f"), BASE_IDX))
        rec["adv"] = {"v": 1 if adv.get("v") else 0, "h": 1 if adv.get("h") else 0,
                      "f": f_idx if (0 <= f_idx < N_VAR and grid_ok) else BASE_IDX}
        for key in ("pp", "pb"):
            v = raw.get(key)
            rec[key] = _fnum(v) if v is not None and 0 < _fnum(v, -1.0) < 1 else None
        for key in ("cau", "lm"):
            v = raw.get(key)
            rec[key] = v if isinstance(v, str) else None
        rec["mrr"] = _fnum(raw.get("mrr")) if raw.get("mrr") is not None else None
        for key in ("r5", "r10", "r15"):
            v = raw.get(key)
            rec[key] = _fnum(v) if v is not None else None
        k = raw.get("k")
        rec["k"] = int(k) if isinstance(k, (int, float)) and math.isfinite(k) else None
        return rec

    @staticmethod
    def _valid_state(m: str, raw: Any, recs: List[Dict[str, Any]], grid_ok: bool) -> Dict[str, Any]:
        st = new_model_state(m)
        ok = isinstance(raw, dict)
        if ok:
            try:
                st["k"] = int(raw.get("k", 0))
                bc = raw.get("bc") if isinstance(raw.get("bc"), dict) else {}
                st["bc"] = {k: int(v) for k, v in bc.items() if k in _BUCKET_ID}
                flags = raw.get("flags") if isinstance(raw.get("flags"), dict) else {}
                st["flags"] = {k: dict(v) for k, v in flags.items()
                               if k in _BUCKET_ID and isinstance(v, dict) and v.get("tier") in ("veto", "half")}
                cool = raw.get("cool") if isinstance(raw.get("cool"), dict) else {}
                st["cool"] = {k: int(v) for k, v in cool.items() if k in _BUCKET_ID}
                ml = raw.get("ml") if isinstance(raw.get("ml"), dict) else {}
                st["ml"] = {"on": bool(ml.get("on")), "k0": int(_fnum(ml.get("k0"), -1000000)),
                            "since": ml.get("since")}
                for key in ("n", "G", "mean", "n_eff"):
                    if key in ml:
                        st["ml"][key] = _fnum(ml.get(key))
                bonus = raw.get("bonus")
                st["bonus"] = bonus if isinstance(bonus, dict) and bonus.get("key") in _BUCKET_ID else None
                st["bq"] = [k for k in (raw.get("bq") or []) if k in _BUCKET_ID]
                if grid_ok:
                    cur = int(raw.get("cur", BASE_IDX))
                    st["cur"] = cur if cur in _NEIGH else BASE_IDX
                    pr = raw.get("probe")
                    if isinstance(pr, dict) and int(pr.get("cand", -1)) in _NEIGH and int(pr.get("frm", -1)) in _NEIGH:
                        st["probe"] = {"cand": int(pr["cand"]), "frm": int(pr["frm"]), "k0": int(pr.get("k0", 0))}
                    st["last_switch_k"] = int(raw.get("last_switch_k", 0))
                    ad = raw.get("adopted")
                    st["adopted"] = ad if isinstance(ad, dict) and st["cur"] != BASE_IDX else None
                    note = raw.get("sltp_note")
                    st["sltp_note"] = note if isinstance(note, dict) else None
            except (TypeError, ValueError, AttributeError):
                st = new_model_state(m)
                ok = False
        # Zähler müssen zu den Erfahrungen passen (monoton, >= größtes k)
        ks = [r["k"] for r in recs if r.get("k") is not None]
        if not ok or (ks and max(ks) > st["k"]) or any(r.get("k") is None and eligible(r) for r in recs):
            fresh = new_model_state(m)
            if ok:
                for key in ("flags", "cool", "ml", "bonus", "bq", "cur", "probe", "adopted", "sltp_note"):
                    fresh[key] = st[key]
            for r in recs:
                register_record(fresh, r)
            fresh["last_switch_k"] = min(int(st.get("last_switch_k", 0)), fresh["k"])
            st = fresh
        return st
