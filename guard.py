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
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional, Tuple

from indicators import TrendTracker
from signals import signal_holds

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
SHADOW_KEEP = 200            # so viele Ergebnisse werden gespeichert
SHADOW_DEFAULT_TIMEOUT_MIN = 20.0
CAND_MAX_GAP_SEC = 10.0      # länger kein Tick -> Kandidat verfällt
CAND_MAX_EXTRA_SEC = 15.0    # bestätigter Kandidat verfällt nach CONFIRM_SEC + 15 s
MODELS = ("Breakout", "Reversion")
TREND_DE = {"UP": "aufwärts", "DOWN": "abwärts", "FLAT": "seitwärts"}


def _de_num(x: float, digits: int = 2) -> str:
    return f"{x:.{digits}f}".replace(".", ",")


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
        self.records: Deque[Dict[str, Any]] = deque(maxlen=keep)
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

    def _append(self, rec: Dict[str, Any]) -> None:
        if self.path is None:
            return
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            if self._lines >= 2 * self.keep:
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
                 tz: Any = None) -> None:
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
        return done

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
        if model == "Reversion":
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

    def _operational(self, now: float, news: Any, side: str, score: Optional[float],
                     base_min: float) -> Optional[Decision]:
        """Betriebsregeln (auch im klassischen Modus). None = alles frei."""
        p = self.params
        self._roll(now)
        lvl = str(getattr(news, "level", "NORMAL") or "NORMAL").upper() if news is not None else "NORMAL"
        nreason = str(getattr(news, "reason", "") or "") if news is not None else ""
        if lvl == "STOPP":
            return Decision(False, f"News-Stopp: {nreason or 'wichtige Nachrichten'}", key="News-Stopp",
                            min_score=base_min)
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
            if (side == "BUY" and bias <= -NEWS_BIAS_BLOCK) or (side == "SELL" and bias >= NEWS_BIAS_BLOCK):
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
                    timeout = (float(getattr(prof, "time_stop_min", 0) or 0) * 60.0
                               if getattr(self.cfg, "time_stop_enabled", True) else 0.0)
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
        if p.shadow_quality and not self.shadow.has_open(c.model) and f is not None:
            entry = f.ask if c.side == "BUY" else f.bid
            self.shadow.open_trade(c.model, c.side, entry, plan.sl_dist, plan.tp_dist, now, c.timeout_sec,
                                   c.session)

        weighted = float(getattr(plan, "details", {}).get("weighted", plan.score))
        op = self._operational(now, news, c.side, weighted, base_min)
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

        mult = self._risk_mult(news)
        need = base_min + (NEWS_SCORE_BONUS if mult < 1.0 else 0.0)
        d = Decision(True, f"Signal {c.side} {c.model} freigegeben (Score {_de_num(weighted)}, "
                           f"CRV {_de_num(plan.tp_dist / plan.sl_dist if plan.sl_dist else 0, 1)}"
                           f"{', halbes Risiko wegen News' if mult < 1.0 else ''})",
                     risk_mult=mult, min_score=min(0.95, need), key="Freigabe", plan=plan)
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
    def on_trade_opened(self, now: float, manual: bool = False) -> None:
        self._roll(now)
        self._cand = None
        if manual:
            return
        self._opened.append((now, self.day_key(now)))
        self._save_state()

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
            "quality": self.quality(), "pending": pending,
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
        except (OSError, ValueError, TypeError):
            pass
