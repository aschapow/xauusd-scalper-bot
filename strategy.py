"""
strategy.py - Asynchrone Tick-Verarbeitung, Signal-Ausführung und Positions-Management.

STRATEGY_MODE=adaptive (Standard)
  * Sitzungsprofile Tag/Nacht (regime.py) steuern Modellgewichte und Risiko.
  * Ensemble aus Breakout/Momentum und Mean-Reversion (signals.py) auf Basis
    von ATR, Bollinger-Z, Efficiency Ratio, Momentum-Z, Tick-Ungleichgewicht,
    EMAs und Spread-Statistik (indicators.py).
  * SL/TP aus Volatilität (ATR), Spread-Filter relativ zum Kursziel.
  * Positions-Management: Einstand (Break-even), ATR-Trailing und Ausstieg bei
    Stagnation (Minuten-Trades, aber nur wenn die Situation es hergibt).

STRATEGY_MODE=breakout
  * Ursprünglicher Micro-Breakout mit festen SL/TP-Abständen aus der .env.

v2 (vorsichtiger handeln):
  * TradeGovernor (guard.py) zwischen Signal und Order: Mindest-Score je
    Vorsichtsstufe, Chance/Risiko, M5/M15-Trendfilter, Bestätigungszeit,
    Schattenhandel als Qualitätskontrolle, Trades pro Stunde/Tag,
    Verlustserien-Bremse. Klassischer Modus: nur Frequenz/Serie/News.
  * Positionsgröße nach Risiko (LOT_SIZE=risk): ein Stop-Loss kostet höchstens
    RISK_PER_TRADE_PCT % des Eigenkapitals; zu kleines Budget -> kein Trade.
  * Tagesverlust-Limit zusätzlich in % der Balance zu Tagesbeginn.
  * News (engine.news_provider): STOPP = keine Einstiege, VORSICHT = halbes
    Risiko + strengere Signale + nicht gegen die News-Tendenz, vor wichtigen
    Terminen Bot-Positionen schließen (einmal je Termin).

v3 (mehr Methoden, Einsatz bis 100 %):
  * Sechs Methoden (signals.py): Breakout, Reversion, Pullback, Range-Ausbruch,
    News-Momentum, News-Fade - ausgewählt nach Ursache (Sitzung, News-Lage,
    Veröffentlichung). Jede läuft durch den TradeGovernor und ihr eigenes Schatten-Gate.
  * Kontext je Tick: governor.context(...) (Trend, M5-EMA, Kurs-Gedächtnis BarTape,
    News inkl. release). Der Versatz Server-Zeit -> UTC wird aus jedem neuen Tick
    geschätzt (Tick-Zeit minus Rechner-Uhr, auf 15 Min gerundet), damit Asien-Range
    und News-Zeitfenster in echter UTC/London-Zeit rechnen - wie regime.py.
  * Einsatz je Trade: Sitzungs-Einsatz (0,1-100 %) bzw. Auto-Einsatz (halbes Kelly aus
    dem Schattenhandel, guard.auto_risk_pct) x News-Faktor x Methoden-Faktor; danach wie
    bisher Margin-Deckel, Kapital-Untergrenze und Mindest-Lot (nie aufrunden).

Jede Order ist eine Bracket-Order (SL + TP im selben Request).
"""

from __future__ import annotations

import asyncio
import dataclasses
import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable, Optional

from guard import Decision, TradeGovernor, de_pct, floor_volume, risk_lot
from indicators import FeatureEngine
from logger import fmt_ms, fmt_money, get_logger
from mt5_bridge import C, BridgeError, MT5Bridge
from regime import PROFILES, Profile, current_profile
from signals import MODEL_LABELS, AdaptiveModel, Plan, methods_from_cfg

LOGS_DIR = Path(__file__).resolve().parent / "logs"
HISTORY_BARS = 1500          # M1-Kerzen beim Start (Trendfilter M15 braucht ~15 h Historie)
NEWS_POLL_SEC = 1.0          # News-Bewertung höchstens 1x pro Sekunde abfragen
NEWS_CLOSE_MEMORY_SEC = 3 * 3600
# Governor-Gründe, die (gedrosselt) als INFO statt DEBUG geloggt werden
_IMPORTANT_KEYS = {"Tagesstopp", "Verlust-Pause", "Abkühlphase", "Max. Trades/Stunde", "Max. Trades/Tag",
                   "News-Stopp", "News-Tendenz", "Modell lernt noch", "Modell-Qualität zu schwach",
                   "Risiko-Budget zu klein"}

log = get_logger("strategy")
tlog = get_logger("trade")


# =============================================================================
#  Breakout-Detektor
# =============================================================================
class BreakoutDetector:
    """Rollierendes Hoch/Tief über ein Zeitfenster mit monotonen Deques."""

    def __init__(self, window_sec: float, buffer: float, min_range: float, min_ticks: int) -> None:
        self.window_ms = int(window_sec * 1000)
        self.buffer = buffer
        self.min_range = min_range
        self.min_ticks = min_ticks
        self._ticks: deque[int] = deque()                 # Zeitstempel aller Ticks im Fenster
        self._max_ask: deque[tuple[int, float]] = deque()  # absteigend
        self._min_bid: deque[tuple[int, float]] = deque()  # aufsteigend
        self._first_ms: int | None = None

    @property
    def high(self) -> float | None:
        return self._max_ask[0][1] if self._max_ask else None

    @property
    def low(self) -> float | None:
        return self._min_bid[0][1] if self._min_bid else None

    @property
    def count(self) -> int:
        return len(self._ticks)

    def warm(self, now_ms: int) -> bool:
        return (self._first_ms is not None and now_ms - self._first_ms >= self.window_ms
                and len(self._ticks) >= self.min_ticks)

    def _evict(self, now_ms: int) -> None:
        cutoff = now_ms - self.window_ms
        while self._ticks and self._ticks[0] < cutoff:
            self._ticks.popleft()
        while self._max_ask and self._max_ask[0][0] < cutoff:
            self._max_ask.popleft()
        while self._min_bid and self._min_bid[0][0] < cutoff:
            self._min_bid.popleft()

    def update(self, t_ms: int, bid: float, ask: float) -> str | None:
        """Prüft den neuen Tick gegen das Fenster DAVOR und nimmt ihn danach auf.
        Rückgabe: "BUY", "SELL" oder None."""
        if self._first_ms is None:
            self._first_ms = t_ms
        self._evict(t_ms)

        signal = None
        hi, lo = self.high, self.low
        if hi is not None and lo is not None and self.warm(t_ms) and (hi - lo) >= self.min_range:
            if ask > hi + self.buffer:
                signal = "BUY"
            elif bid < lo - self.buffer:
                signal = "SELL"

        self._ticks.append(t_ms)
        while self._max_ask and self._max_ask[-1][1] <= ask:
            self._max_ask.pop()
        self._max_ask.append((t_ms, ask))
        while self._min_bid and self._min_bid[-1][1] >= bid:
            self._min_bid.pop()
        self._min_bid.append((t_ms, bid))
        return signal

    def reset(self) -> None:
        """Nach einem Einstieg neu aufbauen, damit derselbe Ausbruch nicht erneut triggert."""
        self._ticks.clear()
        self._max_ask.clear()
        self._min_bid.clear()
        self._first_ms = None


# =============================================================================
#  Statistik
# =============================================================================
@dataclass
class ClosedTrade:
    ticket: int
    side: str
    volume: float
    entry: float
    exit: float
    profit: float
    opened: datetime
    closed: datetime
    reason: str
    model: str = ""


@dataclass
class LatencyStats:
    last: float = 0.0
    total: float = 0.0
    count: int = 0
    best: float = float("inf")
    worst: float = 0.0

    def add(self, ms: float) -> None:
        self.last = ms
        self.total += ms
        self.count += 1
        self.best = min(self.best, ms)
        self.worst = max(self.worst, ms)

    @property
    def avg(self) -> float:
        return self.total / self.count if self.count else 0.0


@dataclass
class EngineState:
    started: datetime = field(default_factory=datetime.now)
    ticks: int = 0
    signals: int = 0
    skipped: dict[str, int] = field(default_factory=dict)
    last_tick: Any = None
    last_tick_local: float = 0.0
    account: Any = None
    positions: list = field(default_factory=list)
    closed: list[ClosedTrade] = field(default_factory=list)
    realized_today: float = 0.0
    today: date = field(default_factory=date.today)
    order_latency: LatencyStats = field(default_factory=LatencyStats)
    tick_to_order: LatencyStats = field(default_factory=LatencyStats)
    poll_latency: LatencyStats = field(default_factory=LatencyStats)
    tick_rate: float = 0.0
    volume: float = 0.0
    value_per_unit: float = 100.0   # Kontowährung pro 1.0 Lot und 1.00 Preisbewegung
    status: str = "starte ..."
    halted_reason: str = ""
    profile: Profile = field(default_factory=lambda: PROFILES["ASIA"])
    features: Any = None
    scores: Any = None
    # --- v2 ---
    last_decision: str = ""          # letzte Governor-/Risiko-Entscheidung (deutsch)
    last_decision_ts: float = 0.0    # Unix-Sekunden
    last_entry: Optional[dict] = None   # v4: Auslöser des letzten Bot-Trades (Methode, Grund, Konsens)
    news: Any = None                 # letzte NewsAssessment (oder None)
    risk_mult: float = 1.0           # aktueller Risiko-Faktor aus News
    day_start_balance: float | None = None   # Balance zu Tagesbeginn (für DAILY_LOSS_LIMIT_PCT)
    margin_cap: float = 0.0          # Lot-Obergrenze aus MARGIN_USAGE (Modus risk)

    def skip(self, reason: str) -> None:
        self.skipped[reason] = self.skipped.get(reason, 0) + 1


# =============================================================================
#  Scalping-Engine
# =============================================================================
class ScalpingEngine:
    def __init__(self, cfg: Any, bridge: MT5Bridge, shadow_path: Optional[Path] = None,
                 guard_state_path: Optional[Path] = None, learn_path: Optional[Path] = None) -> None:
        """shadow_path / guard_state_path: Dateien für Schatten-Ergebnisse und Governor-Zustand
        (Standard logs/shadow.jsonl + logs/guard_state.json, im Simulator *_sim.*)."""
        self.cfg = cfg
        self.bridge = bridge
        self.state = EngineState()
        sim = str(getattr(bridge, "backend", "") or getattr(cfg, "mt5_backend", "")) == "sim"
        if shadow_path is None:
            shadow_path = LOGS_DIR / ("shadow_sim.jsonl" if sim else "shadow.jsonl")
        if guard_state_path is None:
            guard_state_path = LOGS_DIR / ("guard_state_sim.json" if sim else "guard_state.json")
        if learn_path is None:   # neben den Schatten-Ergebnissen ablegen (gleicher Ordner)
            learn_path = Path(shadow_path).parent / ("learner_sim.json" if sim else "learner.json")
        self.governor = TradeGovernor(cfg, data_path=shadow_path, state_path=guard_state_path, learn_path=learn_path)
        # News: Callable(now_unix) -> NewsAssessment | None (None = keine News-Bewertung)
        self.news_provider: Optional[Callable[[float], Any]] = None
        self._news_t = 0.0
        self._news_err_t = 0.0
        self._news_closed: dict[str, float] = {}
        self._last_exec_error = ""
        self.detector = BreakoutDetector(cfg.breakout_window_sec, cfg.breakout_buffer,
                                         cfg.min_range, cfg.min_ticks_in_window)
        self.adaptive = cfg.strategy_mode == "adaptive"
        self.features: FeatureEngine | None = None
        self.model: AdaptiveModel | None = None
        self._profile_checked = 0.0
        self._block_logged: dict[str, float] = {}
        self._closing: set[int] = set()
        self.sl_dist = 0.0
        self.tp_dist = 0.0
        self._stop = asyncio.Event()
        self._order_in_flight = False
        self._modify_in_flight: set[int] = set()
        self._cooldown_until = 0.0
        self._known_positions: dict[int, Any] = {}
        self._open_meta: dict[int, dict] = {}
        self._tasks: list[asyncio.Task] = []
        self._bg: set[asyncio.Task] = set()
        self._last_trail_sent: dict[int, float] = {}
        self._recorded: set[int] = set()
        # --- Hooks für die Desktop-App (bot_runtime.py) ---
        self.paused = False          # True: keine neuen Einstiege, Positions-Management läuft weiter
        self.listeners: list = []    # Callables(event: dict) - Ereignisse open/close/halt/timestop

    # --- Ereignisse (Desktop-App) --------------------------------------------
    def _emit(self, kind: str, **data: Any) -> None:
        """Ereignis an alle Listener melden - Listener-Fehler stören die Engine nie."""
        if not self.listeners:
            return
        event = {"kind": kind, **data}
        for listener in list(self.listeners):
            try:
                listener(event)
            except Exception as exc:  # pragma: no cover - defensiv
                log.debug("Ereignis-Listener fehlgeschlagen: %r", exc)

    def position_meta(self, ticket: int) -> dict:
        """Modell und Eröffnungszeit einer vom Bot verwalteten Position (leer, falls unbekannt)."""
        meta = self._open_meta.get(ticket)
        if not meta:
            return {}
        return {"model": meta.get("model", ""), "opened": meta.get("opened"), "side": meta.get("side", "")}

    async def manual_trade(self, side: str) -> tuple[bool, str]:
        """Manueller Trade aus der App: gleicher Plan wie im Modus (SL/TP), Kapitalschutz
        über _execute. Ignoriert Cooldown, Pause und Sitzung - NICHT aber Stopp,
        Max. Positionen, laufende Order und das harte Spread-Limit."""
        side = str(side or "").upper()
        if side not in ("BUY", "SELL"):
            return False, "Ungültige Richtung - erlaubt sind BUY oder SELL"
        spec = self.bridge.spec
        if spec is None or not self._tasks or self._stop.is_set():
            return False, "Bot läuft nicht"
        if self.state.halted_reason:
            return False, f"Bot ist gestoppt: {self.state.halted_reason}"
        if self._order_in_flight:
            return False, "Es wird gerade bereits eine Order ausgeführt"
        if len(self.state.positions) >= self.cfg.max_open_positions:
            return False, f"Maximal {self.cfg.max_open_positions} offene Position(en) erlaubt"
        self._order_in_flight = True
        try:
            tick = await self.bridge.tick()
        except BridgeError as exc:
            self._order_in_flight = False
            return False, f"Kein aktueller Kurs: {exc}"
        if tick is None or not tick.bid > 0 or not tick.ask > 0:
            tick = self.state.last_tick
        if tick is None:
            self._order_in_flight = False
            return False, "Kein Kurs verfügbar"
        t_recv = time.perf_counter_ns()
        spread = tick.ask - tick.bid
        spread_pts = spread / spec.point
        if spread_pts > self.cfg.max_spread_points:
            self._order_in_flight = False
            return False, f"Spread zu hoch ({spread_pts:.0f} Pkt > Limit {self.cfg.max_spread_points:.0f})"
        sl, tp = self.sl_dist, self.tp_dist
        if self.adaptive:
            prof = self.state.profile
            atr = self.features.bars.atr if self.features is not None and self.features.bars.atr else 0.0
            if atr > 0:
                sl = max(prof.sl_atr * atr, 1.5 * spread + 5 * spec.point)
                tp = max(prof.tp_atr * atr, 0.8 * sl)
        now = time.time()
        warn = self.manual_trade_warning(now)
        mult = self._manual_risk_mult(self._news_now(now))
        tlog.info("[%s]✋ Manueller %s-Trade[/%s] Bid %.2f / Ask %.2f | SL %.2f TP %.2f%s",
                  side.lower(), side, side.lower(), tick.bid, tick.ask, sl, tp,
                  f" | Hinweis: {warn}" if warn else "")
        self._last_exec_error = ""
        outcome = await self._execute(Plan(side, "Manuell", 1.0, sl, tp, {"why": "Von dir per Klick ausgelöst"}), tick,
                                      t_recv, risk_mult=mult)
        if outcome is None:
            return False, (self._last_exec_error or self.state.halted_reason
                           or "Order konnte nicht ausgeführt werden (siehe Log)")
        if not outcome.ok:
            return False, f"Order abgelehnt: {outcome.retcode} {outcome.comment}"
        msg = f"{side} {outcome.volume:.2f} Lot @ {outcome.price:.{spec.digits}f} eröffnet (#{outcome.ticket})"
        return True, (f"{msg} – Hinweis: {warn}" if warn else msg)

    def manual_trade_warning(self, now: Optional[float] = None) -> str:
        """Text für die Rückfrage vor einem manuellen Trade ("" = nichts Besonderes).
        Manuell darf trotz News-Stopp gehandelt werden - aber nur nach Hinweis."""
        now = time.time() if now is None else now
        news = self._news_now(now)
        parts = []
        lvl = _news_level(news)
        reason = str(getattr(news, "reason", "") or "") if news is not None else ""
        if lvl == "STOPP":
            parts.append(f"News-Stopp aktiv ({reason or 'wichtige Nachrichten'}) – der Bot selbst handelt "
                         f"gerade nicht; ein manueller Trade läuft mit halbem Risiko.")
        elif lvl == "VORSICHT":
            parts.append(f"News-Vorsicht ({reason or 'Nachrichtenlage'}) – Trade läuft mit halbem Risiko.")
        try:
            block = self.governor.entry_block(now, None)
        except Exception:  # pragma: no cover - defensiv
            block = ""
        if block:
            parts.append(f"Schutz aktiv: {block}.")
        return " ".join(parts)

    def _manual_risk_mult(self, news: Any) -> float:
        if _news_level(news) == "STOPP":
            return 0.5
        return TradeGovernor._risk_mult(news)

    async def close_all(self, reason: str = "Alle schließen") -> int:
        """Schließt alle Bot-Positionen (Magic-Number). Rückgabe: Anzahl erfolgreich geschlossen."""
        return int((await self.close_all_checked(reason))["closed"])

    async def close_all_checked(self, reason: str = "Alle schließen", attempts: int = 3,
                                settle_sec: float = 3.0) -> dict:
        """Wie close_all, aber mit Wiederholung und Kontrolle beim Broker.

        Rückgabe {"closed": n, "remaining": [Tickets], "error": "..."}. "remaining"
        und "error" sind NUR dann leer, wenn eine erneute Abfrage wirklich keine
        offene Bot-Position mehr zeigt (auch parallel laufende Schließungen durch
        Kapitalschutz/Zeit-Stopp werden bis `settle_sec` abgewartet)."""
        closed = 0
        error = ""
        deadline = time.monotonic() + settle_sec
        attempts = max(1, int(attempts))
        for attempt in range(attempts):
            try:
                positions = await self.bridge.positions(magic_only=True)
                error = ""
            except BridgeError as exc:
                positions, error = None, str(exc)
                tlog.error("%s: Positionen nicht abrufbar: %s", reason, exc)
            if positions is not None:
                if not positions:
                    return {"closed": closed, "remaining": [], "error": ""}
                for p in positions:
                    if p.ticket in self._closing:
                        continue  # wird gerade von einem anderen Task geschlossen
                    self._closing.add(p.ticket)
                    tlog.warning("%s: schließe #%d%s", reason, p.ticket,
                                 f" (Versuch {attempt + 1})" if attempt else "")
                    if await self._close_for(p.ticket, p, reason):
                        closed += 1
            if attempt < attempts - 1:
                await asyncio.sleep(0.3)
        # Abschlusskontrolle: ist beim Broker wirklich keine Bot-Position mehr offen?
        while True:
            try:
                positions = await self.bridge.positions(magic_only=True)
                error = ""
            except BridgeError as exc:
                positions, error = None, str(exc)
            if positions is not None and not positions:
                return {"closed": closed, "remaining": [], "error": ""}
            if time.monotonic() >= deadline:
                break
            await asyncio.sleep(0.25)
        remaining = [int(p.ticket) for p in positions] if positions else []
        if remaining:
            tlog.error("%s: %d Position(en) weiterhin offen: %s", reason, len(remaining),
                       ", ".join(f"#{t}" for t in remaining))
        return {"closed": closed, "remaining": remaining, "error": error}

    # --- Lebenszyklus --------------------------------------------------------
    async def start(self) -> None:
        spec = self.bridge.spec
        assert spec is not None, "prepare_symbol() muss vorher laufen"
        self.sl_dist, self.tp_dist = self.cfg.resolve_distances(spec.point)
        lot_mode = getattr(self.cfg, "lot_mode", "max" if self.cfg.lot_max else "fixed")
        if lot_mode == "risk":
            lot_txt = (f"Risiko {self.cfg.risk_per_trade_pct:.1f} % pro Trade "
                       f"(max. {self.cfg.margin_usage:.0%} der freien Margin)")
        elif lot_mode == "max":
            lot_txt = f"max ({self.cfg.margin_usage:.0%} der freien Margin) – sehr riskant"
        else:
            lot_txt = f"{self.bridge.norm_volume(self.cfg.lot_size):.2f}"
        rates = await self.bridge.rates_m1(HISTORY_BARS)
        n_trend = self.governor.on_bar_data(rates)
        if self.adaptive:
            self.features = FeatureEngine(self.cfg.breakout_window_sec, spec.point)
            self.model = AdaptiveModel(self.cfg, spec.point)
            n = self.features.seed(rates)
            self._refresh_profile(force=True)
            prof = self.state.profile
            methods = [m for m in MODEL_LABELS if m in methods_from_cfg(self.cfg)]
            log.info("Strategie: [bold]ADAPTIV[/bold] (%d Methoden: %s) | Lot %s", len(methods),
                     ", ".join(methods) or "keine", lot_txt)
            log.info("M1-Historie: %d Kerzen geladen | ATR(14) %s | Sitzung: [bold]%s[/bold]",
                     n, f"{self.features.bars.atr:.2f}" if self.features.bars.atr else "-", prof.label)
            log.info("Risiko adaptiv: SL %.1f×ATR, TP %.1f×ATR, Einstand ab %.1fR, Trailing ab %.1fR, "
                     "Zeit-Stopp %s | Max-Spread hart %.0f pts",
                     prof.sl_atr, prof.tp_atr, prof.be_r, prof.trail_start_r,
                     f"{prof.time_stop_min:.0f} min" if self.cfg.time_stop_enabled else "aus",
                     self.cfg.max_spread_points)
        else:
            min_d = (spec.stops_level + 2) * spec.point
            if self.sl_dist < min_d or self.tp_dist < min_d:
                log.warning("SL/TP kleiner als Broker-Mindestabstand (%.2f) - wird automatisch angehoben", min_d)
            log.info("Bracket: SL %.2f (%d pts) | TP %.2f (%d pts) | Lot %s | Trailing %s",
                     self.sl_dist, round(self.sl_dist / spec.point), self.tp_dist,
                     round(self.tp_dist / spec.point), lot_txt,
                     f"an (Start {self.cfg.trailing_start:.2f}, Abstand {self.cfg.trailing_distance:.2f})"
                     if self.cfg.trailing_enabled else "aus")
            log.info("Strategie: Breakout %.0fs-Fenster | Puffer %.2f | Min-Spanne %.2f | Cooldown %.0fs | "
                     "Max-Spread %.0f pts", self.cfg.breakout_window_sec, self.cfg.breakout_buffer,
                     self.cfg.min_range, self.cfg.cooldown_sec, self.cfg.max_spread_points)

        # Bereits offene Bot-Positionen übernehmen (z. B. nach Neustart)
        existing = await self.bridge.positions(magic_only=True)
        for p in existing:
            self._known_positions[p.ticket] = p
            self._open_meta[p.ticket] = self._adopt_meta(p)
            log.warning("Übernehme offene Position #%d (%s %.2f @ %.2f, SL %.2f, TP %.2f)",
                        p.ticket, "BUY" if p.type == C.POSITION_TYPE_BUY else "SELL",
                        p.volume, p.price_open, p.sl, p.tp)
            # Fehlt SL oder TP (z. B. in MT5 entfernt), Ersatz wie bei einem neuen Trade setzen
            sl_d, tp_d = self.sl_dist, self.tp_dist
            if self.adaptive and self.features is not None and self.features.bars.atr:
                prof, atr = self.state.profile, self.features.bars.atr
                sl_d = max(prof.sl_atr * atr, 5 * spec.point)
                tp_d = max(prof.tp_atr * atr, 0.8 * sl_d)
            if not await self.bridge.ensure_protected(p.ticket, "", p.sl, p.tp, sl_dist=sl_d, tp_dist=tp_d):
                tlog.critical("Übernommene Position #%d hatte keinen gültigen Schutz und wurde geschlossen",
                              p.ticket)

        self.state.account = await self.bridge.account()
        if self.state.account is not None:
            # Balance enthält bereits die heute realisierten Trades (realized_today ggf. aus dem Journal)
            self.state.day_start_balance = float(self.state.account.balance) - self.state.realized_today
            self._check_daily_limit(emit=False)
        await self._update_volume()
        if self.cfg.lot_max:
            log.info("Lot-Größe aus Margin: [bold]%.2f Lot[/bold] (freie Margin %.2f, Hebel 1:%s)",
                     self.state.volume, self.state.account.margin_free, self.state.account.leverage)
        self._log_guard_setup(n_trend)
        self.state.status = "Warm-up (ca. 60 s)" if self.adaptive else \
            f"Warm-up ({self.cfg.breakout_window_sec:.0f}s Fenster)"
        self._tasks = [
            asyncio.create_task(self._tick_loop(), name="tick-loop"),
            asyncio.create_task(self._position_loop(), name="position-loop"),
            asyncio.create_task(self._account_loop(), name="account-loop"),
        ]

    async def run_until_stopped(self) -> None:
        stop_waiter = asyncio.create_task(self._stop.wait())
        done, _ = await asyncio.wait([stop_waiter, *self._tasks], return_when=asyncio.FIRST_COMPLETED)
        for t in done:
            if t is not stop_waiter and t.exception():
                raise t.exception()  # type: ignore[misc]

    def stop(self) -> None:
        self._stop.set()

    async def shutdown(self) -> None:
        self._stop.set()
        learner = getattr(self.governor, "learner", None)
        if learner is not None:
            try:
                learner.save()
            except Exception as exc:  # pragma: no cover
                log.debug("Lern-Daten nicht gespeichert: %r", exc)
        for t in self._tasks:
            t.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        if self._bg:
            await asyncio.wait(self._bg, timeout=5)
        if self.cfg.close_on_exit:
            for p in await self.bridge.positions(magic_only=True):
                log.warning("CLOSE_ON_EXIT: schließe #%d", p.ticket)
                self._closing.add(p.ticket)
                await self._close_for(p.ticket, p, "Bot-Stopp")
        else:
            open_pos = await self.bridge.positions(magic_only=True)
            if open_pos:
                log.info("%d Position(en) bleiben offen - durch SL/TP serverseitig geschützt", len(open_pos))
        await self._sync_positions()
        # Gerade geschlossene Positionen (CLOSE_ON_EXIT / SL/TP seit der letzten Abfrage)
        # noch fertig auswerten, damit Statistik, Journal und Tagesverlust-Limit sie kennen.
        if self._bg:
            await asyncio.wait(set(self._bg), timeout=5)

    def _spawn(self, coro: Any) -> None:
        task = asyncio.create_task(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)
        task.add_done_callback(self._report_task_error)

    @staticmethod
    def _report_task_error(task: asyncio.Task) -> None:
        if not task.cancelled() and task.exception():
            log.error("Hintergrund-Task fehlgeschlagen: %r", task.exception())

    # --- Tick-Loop -----------------------------------------------------------
    async def _tick_loop(self) -> None:
        interval = self.cfg.tick_poll_interval_ms / 1000
        spec = self.bridge.spec
        assert spec is not None
        last_key = None
        rate_window: deque[float] = deque()
        stale_warned = False
        errors = 0
        while not self._stop.is_set():
            t_poll = time.perf_counter_ns()
            try:
                tick = await self.bridge.tick()
                errors = 0
            except BridgeError as exc:
                errors += 1
                log.error("Tick-Abfrage fehlgeschlagen (%d): %s", errors, exc)
                if errors >= 20:
                    raise
                await asyncio.sleep(min(2.0, 0.1 * errors))
                continue
            t_recv = time.perf_counter_ns()
            self.state.poll_latency.add((t_recv - t_poll) / 1e6)

            if tick is not None and tick.bid > 0 and tick.ask > 0:
                key = (tick.time_msc, tick.bid, tick.ask)
                if key != last_key:
                    last_key = key
                    now = time.monotonic()
                    stale_warned = False
                    self.state.ticks += 1
                    self.state.last_tick = tick
                    self.state.last_tick_local = now
                    rate_window.append(now)
                    while rate_window and rate_window[0] < now - 5:
                        rate_window.popleft()
                    self.state.tick_rate = len(rate_window) / 5
                    self._on_tick(tick, t_recv)
                elif not stale_warned and self.state.last_tick_local and \
                        time.monotonic() - self.state.last_tick_local > 60:
                    stale_warned = True
                    log.warning("Seit 60s kein neuer Tick - Markt geschlossen oder Verbindung verloren?")
                    self.state.status = "keine Ticks"

            if interval > 0:
                await asyncio.sleep(interval)
            else:
                await asyncio.sleep(0)

    def _on_tick(self, tick: Any, t_recv_ns: int) -> None:
        """Hot Path - synchron, ohne await. Orders werden als Task abgesetzt."""
        now = time.time()
        self._governor_tick(now, tick)
        if self.adaptive:
            self._on_tick_adaptive(tick, t_recv_ns, now)
            return
        signal = self.detector.update(tick.time_msc, tick.bid, tick.ask)
        if self._known_positions:
            self._manage_positions(tick)
        if not self.detector.warm(tick.time_msc):
            return
        if self.state.status.startswith("Warm-up") or self.state.status == "keine Ticks":
            self.state.status = "aktiv - warte auf Ausbruch"
        if signal is None:
            return
        self.state.signals += 1
        reason = self._entry_blocker(tick)
        if reason:
            self.state.skip(reason)
            log.debug("Signal %s verworfen: %s", signal, reason)
            return
        decision = self.governor.review_classic(signal, self._news_now(now), now)
        if not decision.allow:
            self._note_decision(decision, Plan(signal, "Breakout", 1.0, self.sl_dist, self.tp_dist))
            return
        self._set_decision(decision.reason, now)
        risk_mult = decision.risk_mult
        self._order_in_flight = True
        t_signal = time.perf_counter_ns()
        log.info("[%s]⚡ %s-Ausbruch[/%s] Bid %.2f / Ask %.2f | Fenster H %.2f L %.2f | Signal nach %s",
                 signal.lower(), signal, signal.lower(), tick.bid, tick.ask, self.detector.high,
                 self.detector.low, fmt_ms((t_signal - t_recv_ns) / 1e6))
        plan = Plan(signal, "Breakout", 1.0, self.sl_dist, self.tp_dist)
        self._spawn(self._execute(plan, tick, t_recv_ns, risk_mult=risk_mult))

    def _refresh_profile(self, force: bool = False) -> None:
        now = time.monotonic()
        if not force and now - self._profile_checked < 1.0:
            return
        self._profile_checked = now
        prof = current_profile(allowed=self.cfg.trade_sessions)
        if prof.key != self.state.profile.key or force:
            if not force:
                log.info("Sitzungswechsel → [bold]%s[/bold]%s", prof.label,
                         "" if prof.trade else " - keine neuen Einstiege")
            self.state.profile = prof

    def _on_tick_adaptive(self, tick: Any, t_recv_ns: int, now: Optional[float] = None) -> None:
        assert self.features is not None and self.model is not None
        now = time.time() if now is None else now
        # Server-Zeit -> UTC (frischer Tick): für Asien-Range und News-Zeitfenster
        self.features.tape.set_offset_from(tick.time_msc / 1000.0, now)
        f = self.features.update(tick.time_msc, tick.bid, tick.ask)
        self.state.features = f
        self._refresh_profile()
        if self._known_positions:
            self._manage_positions(tick)

        prof = self.state.profile
        news = self._news_now(now)
        ctx = self.governor.context(now, news, self.features.tape, self.cfg)
        plan = self.model.evaluate(f, prof, ctx)
        self.governor.method_status = self.model.status
        self.state.scores = self.model.last
        if not f.ready:
            self.governor.clear_candidate()
            return
        if self.state.status.startswith("Warm-up") or self.state.status == "keine Ticks":
            self.state.status = "aktiv - analysiere Markt"
        if plan is not None and plan.blocked:
            self._note_block(plan.blocked, plan)
            plan = None
        if not prof.trade:
            if plan is not None:
                self._note_block(prof.label, plan)
            self.governor.clear_candidate()
            return
        if plan is None and not self.governor.has_candidate():
            return
        # TradeGovernor: Qualität, Trend, Bestätigung, Schattenhandel, Limits, News
        decision = self.governor.review(plan, f, prof, self._news_now(now), now)
        if not decision.allow:
            if decision.key:
                self._note_decision(decision, plan)
            return
        plan = decision.plan
        reason = self._entry_blocker(tick)
        if reason:
            self._note_block(reason, plan)
            return
        risk_mult = decision.risk_mult
        pct, note = self.governor.auto_risk(plan.model, float(self.cfg.risk_per_trade_pct), plan.weighted,
                                            decision.min_score, self.cfg, plan=plan)
        plan.details["risk_pct"] = pct
        plan.details["risk_note"] = note
        self._set_decision(f"{decision.reason} – {note}", now)

        self.state.signals += 1
        self._order_in_flight = True
        t_signal = time.perf_counter_ns()
        d = plan.details
        log.info("[%s]⚡ %s %s[/%s] Score %.2f | %s | ATR %.2f ER %.2f MomZ %+.1f Flow %+.2f BBz %+.1f | "
                 "SL %.2f TP %.2f | Spread %.0f%% vom Ziel | %s%s | Signal nach %s",
                 plan.side.lower(), plan.side, plan.model, plan.side.lower(), plan.score, prof.label,
                 d.get("atr", 0), d.get("er", 0), d.get("mom_z", 0), d.get("imb", 0), d.get("bb_z", 0),
                 plan.sl_dist, plan.tp_dist, 100 * d.get("cost", 0), note,
                 f" × Faktor {de_pct(risk_mult)}" if risk_mult < 1 else "", fmt_ms((t_signal - t_recv_ns) / 1e6))
        self._spawn(self._execute(plan, tick, t_recv_ns, risk_mult=risk_mult))

    def _note_block(self, reason: str, plan: Plan) -> None:
        """Verworfene Signale zählen/loggen - gedrosselt auf 1x pro 5 s je Grund."""
        now = time.monotonic()
        if now - self._block_logged.get(reason, 0.0) < 5.0:
            return
        self._block_logged[reason] = now
        self.state.skip(reason)
        log.debug("Signal %s %s (Score %.2f) verworfen: %s", plan.side, plan.model, plan.score, reason)

    def _set_decision(self, text: str, now: Optional[float] = None) -> None:
        if text:
            self.state.last_decision = text
            self.state.last_decision_ts = time.time() if now is None else now

    def _note_decision(self, decision: Decision, plan: Optional[Plan]) -> None:
        """Governor-Entscheidung merken; zählen/loggen gedrosselt (wichtige Gründe als INFO, 1x/min)."""
        self._set_decision(decision.reason)
        key = decision.key or "Governor"
        important = key in _IMPORTANT_KEYS
        mono = time.monotonic()
        if mono - self._block_logged.get("gov:" + key, 0.0) < (60.0 if important else 5.0):
            return
        self._block_logged["gov:" + key] = mono
        if decision.pending:
            log.debug("%s", decision.reason)
            return
        self.state.skip(key)
        (log.info if important else log.debug)("🛡 %s", decision.reason)

    # --- News -------------------------------------------------------------------
    def _news_now(self, now: float) -> Any:
        """Aktuelle News-Bewertung (gecacht, max. 1 Abfrage/s). Fehler -> None, nie Absturz."""
        prov = self.news_provider
        if prov is None:
            self.state.news = None
            self.state.risk_mult = 1.0
            return None
        if self._news_t and 0 <= now - self._news_t < NEWS_POLL_SEC:
            return self.state.news
        self._news_t = now
        try:
            assessment = prov(now)
        except Exception as exc:
            if now - self._news_err_t > 60:
                self._news_err_t = now
                log.warning("News-Bewertung fehlgeschlagen (%r) - handle ohne News-Filter weiter", exc)
            assessment = None
        self.state.news = assessment
        self.state.risk_mult = TradeGovernor._risk_mult(assessment)
        if assessment is not None and getattr(assessment, "close_positions", False):
            self._maybe_news_close(assessment, now)
        return assessment

    def _news_event(self, a: Any) -> tuple[str, str]:
        """(stabiler Schlüssel, Titel) des Termins, wegen dem geschlossen werden soll.
        Bevorzugt close_key/close_reason aus news.py, sonst erster High-Impact-Termin bzw. Grundtext."""
        key = str(getattr(a, "close_key", "") or "")
        if key:
            reason = str(getattr(a, "close_reason", "") or getattr(a, "reason", "") or "wichtiger Termin")
            return key, (reason[len("News: "):] if reason.startswith("News: ") else reason)
        for ev in list(getattr(a, "upcoming", None) or []):
            get = ev.get if isinstance(ev, dict) else (lambda k, d=None, _e=ev: getattr(_e, k, d))
            if str(get("impact", "")).lower() == "high":
                title = str(get("title", "") or "Termin")
                country = str(get("country", "") or "")
                return f"{get('time', '')}|{title}", (f"{country} {title}".strip() if country else title)
        reason = str(getattr(a, "reason", "") or "wichtiger Termin")
        return re.sub(r"\d+", "#", reason), reason

    def _maybe_news_close(self, a: Any, now: float) -> None:
        if not self._known_positions:
            return
        key, title = self._news_event(a)
        for k in [k for k, t in self._news_closed.items() if now - t > NEWS_CLOSE_MEMORY_SEC]:
            self._news_closed.pop(k, None)
        if key in self._news_closed:
            return
        self._news_closed[key] = now
        reason = f"News: {title}"
        tlog.warning("📰 %s – schließe Bot-Positionen vor dem Termin", reason)
        self._emit("info", text=f"News-Schutz: Bot-Positionen werden geschlossen ({title})")
        self._spawn(self.close_all_checked(reason))

    # --- Governor ---------------------------------------------------------------
    def _governor_tick(self, now: float, tick: Any) -> None:
        try:
            done = self.governor.on_tick(now, tick.bid, tick.ask, tick.time_msc)
        except Exception as exc:  # pragma: no cover - darf den Hot Path nie stören
            log.debug("Governor-Tick fehlgeschlagen: %r", exc)
            return
        for rec in done:
            log.info("👻 Schattentrade %s %s beendet: %s %+.2f R%s", rec.get("side"), rec.get("model"),
                     rec.get("exit"), float(rec.get("r", 0.0)),
                     "" if self.governor.params.shadow_min_samples <= 0 else
                     f" | {self._quality_text(str(rec.get('model')))}")

    def _quality_text(self, model: str) -> str:
        for q in self.governor.quality():
            if q["model"] == model:
                return f"{model}: {q['status']}"
        return ""

    def _log_guard_setup(self, n_trend: int) -> None:
        p = self.governor.params
        brakes = (f"nach Verlust {p.cooldown_after_loss_min:.0f} min Pause, nach {p.loss_streak_pause} Verlusten "
                  f"{p.loss_pause_min:.0f} min, nach {p.day_stop_streak} Schluss für heute")
        if self.adaptive:
            log.info("🛡 Vorsicht: [bold]%s[/bold] | max %d Trade(s)/Std, %d/Tag | Bestätigung %.0f s | "
                     "CRV ≥ %.1f | Score +%.2f | Trendfilter %s | %s",
                     p.label, p.max_trades_per_hour, p.max_trades_per_day, p.confirm_sec, p.min_rr,
                     p.min_score_bonus, "+".join(f"M{m}" for m in p.trend_frames) if p.trend_filter else "aus",
                     brakes)
        else:
            log.info("🛡 Vorsicht: [bold]%s[/bold] (klassischer Modus: nur Trade-Limits, Verlustserie, News) | "
                     "max %d Trade(s)/Std, %d/Tag | %s", p.label, p.max_trades_per_hour, p.max_trades_per_day, brakes)
        if self.adaptive and p.shadow_quality:
            enabled = methods_from_cfg(self.cfg)
            log.info("🛡 Qualitätskontrolle (Schattenhandel): %s",
                     " | ".join(f"{q['model']} {q['status']}" for q in self.governor.quality()
                                if q["model"] in enabled))
        if self.adaptive:
            log.info("🛡 News-Methoden: %s | Auto-Einsatz: %s",
                     "handeln im Fenster nach wichtigen Daten" if getattr(self.cfg, "news_trading", True)
                     else "aus (bei News nur Pause)",
                     f"an, bis {de_pct(float(getattr(self.cfg, 'auto_risk_max_pct', 5.0)))} % bei nachgewiesener "
                     f"Stärke" if getattr(self.cfg, "auto_risk", True) and getattr(self.cfg, "lot_mode", "") == "risk"
                     else "aus")
        trend = self.governor.trend.states()
        log.info("🛡 Trend aus %d M1-Kerzen: M5 %s | M15 %s", n_trend, trend.get("m5") or "unbekannt",
                 trend.get("m15") or "unbekannt")
        limit = self.daily_loss_limit_amount()
        risk = self.risk_amount()
        cur = getattr(self.state.account, "currency", "")
        log.info("🛡 Risiko pro Trade: %s | Tagesverlust-Limit: %s",
                 f"{risk:.2f} {cur}".strip() if risk is not None else "-",
                 f"{limit:.2f} {cur}".strip() if limit > 0 else "aus")

    def _entry_blocker(self, tick: Any) -> str | None:
        spec = self.bridge.spec
        assert spec is not None
        if self.state.halted_reason:
            return "gestoppt"
        if self.paused:
            return "Pausiert"
        if self._order_in_flight:
            return "Order läuft"
        if len(self.state.positions) >= self.cfg.max_open_positions:
            return "Max Positionen"
        if time.monotonic() < self._cooldown_until:
            return "Cooldown"
        spread_pts = (tick.ask - tick.bid) / spec.point
        if spread_pts > self.cfg.max_spread_points:
            return "Spread über hartem Limit"
        return None

    async def _execute(self, plan: Plan, tick: Any, t_recv_ns: int, risk_mult: float = 1.0) -> Any:
        """Rückgabe: OrderOutcome (ok oder abgelehnt) bzw. None, wenn nichts gesendet wurde."""
        side = plan.side
        outcome = None
        try:
            volume, why = self._size_for(plan, tick, risk_mult)
            det = plan.details or {}
            if volume <= 0 and why != "capital" and det.get("base_sl") and plan.sl_dist > float(det["base_sl"]) + 1e-12:
                # gelernter, weiterer Stop passt nicht mehr ins Mindest-Lot -> mit dem Original-SL/TP handeln
                base = dict(det)
                base["learned"] = [n for n in (det.get("learned") or []) if "Stop" not in n and "Ziel" not in n] + \
                    ["SL/TP-Anpassung übersprungen (Lot zu klein)"]
                for k in ("sl_factor", "tp_factor"):
                    base.pop(k, None)
                plan = dataclasses.replace(plan, sl_dist=float(det["base_sl"]),
                                           tp_dist=float(det.get("base_tp") or plan.tp_dist), details=base)
                volume, why = self._size_for(plan, tick, risk_mult)
            if volume <= 0:
                if why == "capital":
                    self._halt_capital("Restkapital reicht nicht mehr für die kleinste Lot-Größe")
                    self._last_exec_error = self.state.halted_reason
                else:
                    self._skip_entry(plan, why)
                return None
            outcome = await self.bridge.open_bracket(side, tick.bid, tick.ask, plan.sl_dist, plan.tp_dist,
                                                     volume=volume)
            t_done = time.perf_counter_ns()
            total_ms = (t_done - t_recv_ns) / 1e6
            if not outcome.ok:
                tlog.error("[%s]%s[/%s] abgelehnt: %s (%s) | Tick → Antwort %s",
                           side.lower(), side, side.lower(), outcome.retcode, outcome.comment, fmt_ms(total_ms))
                if outcome.retcode == 10027:
                    tlog.error("→ 'Algo-Handel' in MT5 ist AUS - Button in der Toolbar anklicken (grün)")
                self.state.skip(f"Reject {outcome.retcode}")
                self._cooldown_until = time.monotonic() + max(2.0, self.cfg.cooldown_sec / 2)
                return outcome

            self.state.order_latency.add(outcome.send_ms)
            self.state.tick_to_order.add(total_ms)
            digits = self.bridge.spec.digits if self.bridge.spec else 2
            tlog.info("[%s]✔ %s %.2f %s @ %.*f[/%s] SL %.*f TP %.*f | #%d | "
                      "Tick empfangen → Order platziert in %s (order_send %s%s)",
                      side.lower(), side, outcome.volume, self.bridge.symbol, digits, outcome.price, side.lower(),
                      digits, outcome.sl, digits, outcome.tp, outcome.ticket, fmt_ms(total_ms),
                      fmt_ms(outcome.send_ms), f", {outcome.attempts} Versuche" if outcome.attempts > 1 else "")

            self._open_meta[outcome.ticket] = self._entry_meta(plan, outcome)
            self._cooldown_until = time.monotonic() + self.cfg.cooldown_sec
            try:
                self.governor.on_trade_opened(time.time(), manual=plan.model == "Manuell", plan=plan)
            except Exception as exc:  # pragma: no cover - defensiv
                log.debug("Governor on_trade_opened: %r", exc)
            if self.adaptive and self.features is not None:
                self.features.reset_window()
            else:
                self.detector.reset()
            self.state.status = "Position offen"
            d = plan.details or {}
            self.state.last_entry = {
                "time": time.time(), "ticket": outcome.ticket, "side": side, "model": plan.model,
                "why": str(d.get("why") or ""), "score": round(float(d.get("weighted", plan.score) or 0.0), 3),
                "confluence": [str(m) for m in (d.get("confluence") or [])][:4],
                "opposed": [str(m) for m in (d.get("opposed") or [])][:3],
                "risk_pct": d.get("risk_pct"), "rr": round(plan.tp_dist / plan.sl_dist, 2) if plan.sl_dist else None,
                "learned": [str(n) for n in (d.get("learned") or [])][:4],
            }
            self._emit("open", ticket=outcome.ticket, side=side, model=plan.model, volume=outcome.volume,
                       price=outcome.price, sl=outcome.sl, tp=outcome.tp, score=plan.score, latency_ms=total_ms,
                       why=str(d.get("why") or ""))

            if not await self.bridge.ensure_protected(outcome.ticket, side, outcome.sl, outcome.tp):
                tlog.critical("Position #%d wurde aus Sicherheitsgründen geschlossen", outcome.ticket)
            await self._sync_positions()
            return outcome
        except BridgeError as exc:
            tlog.error("Order-Ausführung fehlgeschlagen: %s", exc)
            self._cooldown_until = time.monotonic() + self.cfg.cooldown_sec
            return outcome if outcome is not None and outcome.ok else None
        finally:
            self._order_in_flight = False

    # --- Positionsgröße ------------------------------------------------------------------
    def _size_for(self, plan: Plan, tick: Any, risk_mult: float = 1.0) -> tuple[float, str]:
        """Lot-Größe für diesen Plan: (volume, Grund wenn 0). Grund "capital" = Kapitalgrenze.

        risk:  Eigenkapital x RISK_PER_TRADE_PCT % x risk_mult / ((SL + Spread) x Wert je 1.00),
               abgerundet; zu klein für das Mindest-Lot -> kein Trade (nie aufrunden);
               gedeckelt durch MARGIN_USAGE der freien Margin.
        fixed/max: wie v1; bei risk_mult < 1 (News) entsprechend verkleinert (abgerundet).
        Danach immer der Kapitalschutz (EQUITY_STOP)."""
        spec = self.bridge.spec
        assert spec is not None
        spread = max(tick.ask - tick.bid, 0.0)
        mode = getattr(self.cfg, "lot_mode", "max" if self.cfg.lot_max else "fixed")
        if mode == "risk":
            acc = self.state.account
            if acc is None:
                return 0.0, "Kontodaten fehlen noch"
            try:
                pct = float((plan.details or {}).get("risk_pct") or self.cfg.risk_per_trade_pct)
            except (TypeError, ValueError):
                pct = float(self.cfg.risk_per_trade_pct)
            vol = risk_lot(float(acc.equity), pct, risk_mult, plan.sl_dist, spread,
                           self.state.value_per_unit, spec.volume_min, spec.volume_step, spec.volume_max)
            if vol <= 0:
                budget = float(acc.equity) * pct / 100 * risk_mult
                return 0.0, (f"Risiko-Budget zu klein für Mindest-Lot ({budget:.2f} {getattr(acc, 'currency', '')} "
                             f"reichen nicht für {spec.volume_min:g} Lot bei SL {plan.sl_dist:.2f})")
            cap = self.state.margin_cap
            if cap > 0 and vol > cap:
                tlog.warning("Margin-Grenze: Lot %.2f → %.2f (max. %.0f%% der freien Margin)", vol, cap,
                             100 * self.cfg.margin_usage)
                vol = cap
        else:
            vol = self.state.volume
            if risk_mult < 1.0:
                vol = floor_volume(vol * max(risk_mult, 0.0), spec.volume_step, spec.volume_max)
                if vol < spec.volume_min - 1e-12:
                    return 0.0, "Risiko-Budget zu klein für Mindest-Lot (halbes Risiko wegen News)"
        capped = self._capital_capped_volume(plan.sl_dist + spread, vol)
        if capped <= 0:
            return 0.0, "capital"
        return capped, ""

    def _skip_entry(self, plan: Plan, why: str) -> None:
        """Einstieg ohne Order verwerfen (kein Stopp des Bots) - mit kurzer Sperre gegen Wiederholung."""
        self._last_exec_error = why
        self._set_decision(f"Signal {plan.side} {plan.model} übersprungen: {why}")
        self.governor.clear_candidate()
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + 30.0)
        self._note_decision(Decision(False, f"Signal {plan.side} {plan.model} übersprungen: {why}",
                                     key="Risiko-Budget zu klein"), plan)

    def risk_amount(self, risk_mult: Optional[float] = None) -> Optional[float]:
        """Aktuelles Risiko pro Trade in Kontowährung (Verlust bei Stop-Loss).
        risk: Eigenkapital x % x News-Faktor; fixed/max: geschätzt aus Lot x (SL + Spread)."""
        acc = self.state.account
        if acc is None:
            return None
        mult = self.state.risk_mult if risk_mult is None else risk_mult
        mode = getattr(self.cfg, "lot_mode", "max" if self.cfg.lot_max else "fixed")
        if mode == "risk":
            return float(acc.equity) * self.cfg.risk_per_trade_pct / 100.0 * mult
        tick = self.state.last_tick
        spread = (tick.ask - tick.bid) if tick is not None else 0.0
        return self.state.volume * mult * (self._sl_estimate() + max(spread, 0.0)) * self.state.value_per_unit

    def _sl_estimate(self) -> float:
        """Typischer SL-Abstand jetzt (adaptiv: Profil x ATR, sonst SL_DISTANCE)."""
        if self.adaptive and self.features is not None and self.features.bars.atr:
            spec = self.bridge.spec
            tick = self.state.last_tick
            spread = (tick.ask - tick.bid) if tick is not None else 0.0
            return max(self.state.profile.sl_atr * self.features.bars.atr,
                       1.5 * spread + 5 * (spec.point if spec else 0.01))
        return self.sl_dist

    def daily_loss_limit_amount(self) -> float:
        """Wirksames Tagesverlust-Limit in Kontowährung (kleinerer Wert aus DAILY_LOSS_LIMIT und
        DAILY_LOSS_LIMIT_PCT x Balance zu Tagesbeginn). 0 = aus."""
        limits = []
        if self.cfg.daily_loss_limit > 0:
            limits.append(float(self.cfg.daily_loss_limit))
        pct = float(getattr(self.cfg, "daily_loss_limit_pct", 0.0) or 0.0)
        base = self.state.day_start_balance
        if pct > 0 and base is not None and base > 0:
            limits.append(base * pct / 100.0)
        return min(limits) if limits else 0.0

    def guard_snapshot(self, now: Optional[float] = None) -> dict:
        """Kompletter "guard"-Block für den Snapshot (Spezifikation v2, Abschnitt 4)."""
        now = time.time() if now is None else now
        snap = self.governor.snapshot(now)
        risk = self.risk_amount()
        acc = self.state.account
        snap.update({
            "lot_mode": getattr(self.cfg, "lot_mode", "max" if self.cfg.lot_max else "fixed"),
            "risk_pct": float(getattr(self.cfg, "risk_per_trade_pct", 0.0) or 0.0),
            "risk_eur": round(risk, 2) if risk is not None else None,
            "risk_mult": round(self.state.risk_mult, 2),
            "currency": str(getattr(acc, "currency", "") or ""),
            "daily_loss": round(max(0.0, -self.state.realized_today), 2),
            "daily_loss_limit": round(self.daily_loss_limit_amount(), 2),
            "day_start_balance": (round(self.state.day_start_balance, 2)
                                  if self.state.day_start_balance is not None else None),
            "strategy": "adaptive" if self.adaptive else "breakout",
            "last_decision": self.state.last_decision or snap.get("last_decision", ""),
            "last_entry": dict(self.state.last_entry) if self.state.last_entry else None,
        })
        cap_pct, cap_note = self.risk_cap()
        auto_on = bool(getattr(self.cfg, "auto_risk", True)) and snap["lot_mode"] == "risk"
        base = snap["risk_pct"]
        gov = self.governor
        # letzter Bot-Einsatz nur, solange der Sitzungs-Einsatz seither nicht geändert wurde
        fresh = (gov.last_risk_pct is not None and gov.last_risk_base is not None
                 and abs(float(gov.last_risk_base) - base) < 1e-9)
        if fresh:
            last_pct, last_reason = round(float(gov.last_risk_pct), 2), gov.last_risk_reason
        elif gov.last_risk_pct is not None:
            last_pct, last_reason = base, (f"Einsatz geändert – Grund-Einsatz {de_pct(base)} % ab dem nächsten Trade"
                                           + ("; Auto-Einsatz kann ihn bei nachgewiesener Stärke erhöhen"
                                              if auto_on else ""))
        else:
            last_pct, last_reason = base, (
                f"Noch kein Bot-Trade in dieser Sitzung – Grund-Einsatz {de_pct(base)} %"
                + ("; Auto-Einsatz erhöht erst nach nachgewiesener Stärke im Schattenhandel" if auto_on else ""))
        snap["auto_risk"] = {
            "enabled": auto_on,
            "max_pct": float(getattr(self.cfg, "auto_risk_max_pct", 5.0) or 5.0),
            "last_pct": last_pct,
            "last_reason": last_reason,
        }
        snap["risk_cap_pct"] = cap_pct
        snap["risk_cap_note"] = cap_note
        if not self.adaptive:
            snap["quality"] = []
            snap["methods"] = []
        return snap

    def risk_cap(self) -> tuple[Optional[float], str]:
        """Grob geschätzter maximal möglicher Einsatz je Trade in % (freie Margin x MARGIN_USAGE bei einem
        typischen SL von 1,2 ATR, bzw. Kapital-Untergrenze) + deutscher Hinweis, falls er unter dem
        gewünschten Einsatz (Sitzung bzw. Auto-Obergrenze) liegt."""
        acc = self.state.account
        spec = self.bridge.spec
        mode = getattr(self.cfg, "lot_mode", "max" if self.cfg.lot_max else "fixed")
        if acc is None or spec is None or mode != "risk":
            return None, ""
        equity = float(acc.equity)
        if equity <= 0:
            return None, ""
        atr = self.features.bars.atr if self.adaptive and self.features is not None else None
        sl = 1.2 * atr if atr else self.sl_dist
        tick = self.state.last_tick
        spread = max(tick.ask - tick.bid, 0.0) if tick is not None else 0.0
        per_lot = (sl + spread) * self.state.value_per_unit
        cap_lot = float(self.state.margin_cap or 0.0)
        if per_lot <= 0 or cap_lot <= 0:
            return None, ""
        margin_pct = cap_lot * per_lot / equity * 100.0
        floor_pct = max(0.0, (equity - float(self.cfg.equity_stop)) * 0.95 / equity * 100.0)
        cap = min(margin_pct, floor_pct, 100.0)
        wanted = float(self.cfg.risk_per_trade_pct)
        if getattr(self.cfg, "auto_risk", True):
            wanted = max(wanted, float(getattr(self.cfg, "auto_risk_max_pct", 0.0) or 0.0))
        note = ""
        if cap < wanted - 1e-9:
            if margin_pct <= floor_pct:
                lev = getattr(acc, "leverage", None)
                note = (f"{'Bei Hebel 1:' + str(lev) + ' b' if lev else 'B'}egrenzt die Margin den Einsatz auf "
                        f"ca. {de_pct(cap)} % (bei typischem Stop-Loss)")
            else:
                note = f"Die Kapital-Untergrenze begrenzt den Einsatz auf ca. {de_pct(cap)} %"
        return round(cap, 2), note

    # --- Kapitalschutz ("bei 0 ist Schluss") -----------------------------------------
    def _capital_capped_volume(self, loss_dist: float, volume: Optional[float] = None) -> float:
        """Begrenzt die Lot-Größe so, dass ein Stop-Loss-Treffer (inkl. Spread)
        das Eigenkapital höchstens bis auf EQUITY_STOP senken kann - nie darunter."""
        spec = self.bridge.spec
        acc = self.state.account
        assert spec is not None
        volume = self.state.volume if volume is None else volume
        if acc is None or loss_dist <= 0:
            return volume
        budget = (float(acc.equity) - self.cfg.equity_stop) * 0.95
        if budget <= 0:
            return 0.0
        max_vol = budget / (loss_dist * max(self.state.value_per_unit, 1e-9))
        if max_vol < spec.volume_min:
            return 0.0
        if max_vol < volume:
            capped = self.bridge.norm_volume(max_vol)
            tlog.warning("Kapitalschutz: Lot %.2f → %.2f (max. Verlust darf Konto nicht unter %.2f bringen)",
                         volume, capped, self.cfg.equity_stop)
            return capped
        return volume

    def _halt_capital(self, why: str) -> None:
        if self.state.halted_reason.startswith("Kapital"):
            return
        self.state.halted_reason = f"Kapitalgrenze: {why}"
        self.state.status = "GESTOPPT"
        log.critical("[lvl.critical] SCHLUSS - %s. Keine neuen Trades mehr. [/lvl.critical]", why)
        self._emit("halt", reason=self.state.halted_reason)

    async def _check_equity(self) -> None:
        acc = self.state.account
        if acc is None:
            return
        if float(acc.equity) <= self.cfg.equity_stop or float(acc.balance) <= self.cfg.equity_stop:
            self._halt_capital(f"Eigenkapital {float(acc.equity):.2f} {acc.currency} "
                               f"<= Grenze {self.cfg.equity_stop:.2f}")
            for p in await self.bridge.positions(magic_only=True):
                if p.ticket not in self._closing:
                    self._closing.add(p.ticket)
                    tlog.warning("Kapitalschutz: schließe #%d sofort", p.ticket)
                    await self._close_for(p.ticket, p, "Kapitalschutz")

    # --- Positions-Management ---------------------------------------------------
    def _entry_meta(self, plan: Plan, outcome: Any) -> dict:
        r = abs(outcome.price - outcome.sl) or plan.sl_dist
        meta = {"opened": datetime.now(), "opened_mono": time.monotonic(), "side": plan.side,
                "model": plan.model, "R": r, "time_stop": None, "be_at": None,
                "trail_start": None, "trail_dist": 0.0, "step": 0.0}
        if self.adaptive:
            prof = self.state.profile
            atr = self.state.features.atr if self.state.features else r
            det = plan.details or {}
            ts_min = float(det.get("time_stop_min") or prof.time_stop_min)
            meta.update(
                be_at=prof.be_r * r if self.cfg.breakeven_enabled else None,
                trail_start=prof.trail_start_r * r if self.cfg.trailing_enabled else None,
                trail_dist=max(prof.trail_atr * atr, float(det.get("trail_min_r") or 0.0) * r),
                step=max(0.05 * atr, 2 * (self.bridge.spec.point if self.bridge.spec else 0.01)),
                time_stop=ts_min * 60 if self.cfg.time_stop_enabled else None,
            )
        elif self.cfg.trailing_enabled:
            meta.update(trail_start=self.cfg.trailing_start, trail_dist=self.cfg.trailing_distance,
                        step=self.cfg.trailing_step)
        return meta

    def _adopt_meta(self, p: Any) -> dict:
        """Metadaten für beim Start bereits offene Positionen (ohne Zeit-Stopp)."""
        r = abs(p.price_open - p.sl) if p.sl else (self.sl_dist or 1.0)
        plan = Plan("BUY" if p.type == C.POSITION_TYPE_BUY else "SELL", "übernommen", 0.0, r, 0.0)
        meta = self._entry_meta(plan, SimpleNamespace(price=p.price_open, sl=p.sl))
        meta.update(opened=datetime.now(), time_stop=None)
        return meta

    def _manage_positions(self, tick: Any) -> None:
        """Pro Tick: Einstand, Trailing und Zeit-Stopp - nur lokal rechnen, an MT5
        wird nur bei echter Verbesserung gesendet."""
        spec = self.bridge.spec
        assert spec is not None
        min_gap = (spec.stops_level + 1) * spec.point
        now = time.monotonic()
        for ticket, p in self._known_positions.items():
            if ticket in self._modify_in_flight or ticket in self._closing:
                continue
            meta = self._open_meta.get(ticket)
            if meta is None:
                meta = self._open_meta[ticket] = self._adopt_meta(p)
            is_buy = p.type == C.POSITION_TYPE_BUY
            price = tick.bid if is_buy else tick.ask
            profit = (price - p.price_open) if is_buy else (p.price_open - price)
            r = meta["R"] or 1.0

            # Zeit-Stopp: Trade kommt nicht vom Fleck -> Kapital für bessere Chance freigeben
            ts = meta.get("time_stop")
            if ts and now - meta.get("opened_mono", now) >= ts and profit < 0.25 * r:
                self._closing.add(ticket)
                tlog.info("⏱ Zeit-Stopp #%d nach %.0f min (Gewinn %+.2f = %+.2fR) - Trade stagniert",
                          ticket, ts / 60, profit, profit / r)
                self._emit("timestop", ticket=ticket, minutes=ts / 60, profit_dist=profit,
                           side="BUY" if is_buy else "SELL")
                self._spawn(self._close_for(ticket, p, "Zeit-Stopp"))
                continue

            target = None
            reason = ""
            if meta.get("be_at") is not None and profit >= meta["be_at"]:
                lock = 0.05 * r
                target = p.price_open + lock if is_buy else p.price_open - lock
                reason = "Einstand"
            if meta.get("trail_start") is not None and profit >= meta["trail_start"]:
                trail = price - meta["trail_dist"] if is_buy else price + meta["trail_dist"]
                if target is None or (is_buy and trail > target) or (not is_buy and trail < target):
                    target, reason = trail, "Trailing"
            if target is None:
                continue
            new_sl = round(target, spec.digits)
            current_sl = max(p.sl, self._last_trail_sent.get(ticket, 0.0)) if is_buy \
                else min(p.sl or float("inf"), self._last_trail_sent.get(ticket, float("inf")))
            step = meta.get("step") or spec.point
            if is_buy:
                if tick.bid - new_sl < min_gap or new_sl < current_sl + step:
                    continue
            else:
                if new_sl - tick.ask < min_gap or new_sl > current_sl - step:
                    continue
            self._modify_in_flight.add(ticket)
            self._last_trail_sent[ticket] = new_sl
            self._spawn(self._send_trail(ticket, p, new_sl, reason))

    async def _close_for(self, ticket: int, p: Any, reason: str) -> bool:
        try:
            meta = self._open_meta.get(ticket)
            if meta is not None:
                meta["exit_reason"] = reason
            if not await self.bridge.close_position(p):
                self._closing.discard(ticket)
                return False
            return True
        except BridgeError as exc:
            tlog.error("Schließen #%d fehlgeschlagen: %s", ticket, exc)
            self._closing.discard(ticket)
            return False

    async def _send_trail(self, ticket: int, p: Any, new_sl: float, reason: str = "Trailing") -> None:
        try:
            t0 = time.perf_counter_ns()
            retcode = await self.bridge.modify_sltp(ticket, new_sl, p.tp)
            if retcode == C.TRADE_RETCODE_DONE:
                p.sl = new_sl
                locked = (new_sl - p.price_open) if p.type == C.POSITION_TYPE_BUY else (p.price_open - new_sl)
                tlog.info("↻ %s #%d: SL → %.2f (gesichert %+.2f USD/oz) in %s",
                          reason, ticket, new_sl, locked, fmt_ms((time.perf_counter_ns() - t0) / 1e6))
            elif retcode == C.TRADE_RETCODE_POSITION_CLOSED:
                # Position wurde serverseitig (SL/TP) geschlossen - nicht weiter trailen
                self._known_positions.pop(ticket, None)
                self._spawn(self._record_closed(p))
            else:
                self._last_trail_sent.pop(ticket, None)
        finally:
            self._modify_in_flight.discard(ticket)

    # --- Positionen & Konto --------------------------------------------------
    async def _position_loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self._sync_positions()
            except BridgeError as exc:
                log.error("Positions-Abfrage fehlgeschlagen: %s", exc)
            # News auch ohne Ticks auswerten (Schließen vor wichtigen Terminen)
            try:
                self._news_now(time.time())
            except Exception as exc:  # pragma: no cover - News dürfen nie stören
                log.debug("News-Prüfung fehlgeschlagen: %r", exc)
            await asyncio.sleep(0.25)

    async def _sync_positions(self) -> None:
        all_pos = await self.bridge.positions()
        mine = {p.ticket: p for p in all_pos if p.magic == self.cfg.magic_number}
        self.state.positions = all_pos

        for ticket, p in mine.items():
            if ticket in self._recorded:
                continue
            old = self._known_positions.get(ticket)
            if old is not None and ticket in self._last_trail_sent:
                # Lokale Trailing-Info nicht durch veraltete Server-Daten überschreiben
                if (p.type == C.POSITION_TYPE_BUY and p.sl < old.sl) or \
                   (p.type == C.POSITION_TYPE_SELL and old.sl and p.sl > old.sl):
                    p.sl = old.sl
            self._known_positions[ticket] = p

        for ticket in [t for t in self._known_positions if t not in mine]:
            gone = self._known_positions.pop(ticket)
            self._spawn(self._record_closed(gone))

        if not mine and self.state.status == "Position offen":
            self.state.status = "aktiv - analysiere Markt" if self.adaptive else "aktiv - warte auf Ausbruch"

    async def _record_closed(self, p: Any) -> None:
        if p.ticket in self._recorded:
            return
        self._recorded.add(p.ticket)
        result = None
        for _ in range(20):  # Deal kann einige ms nach dem Schließen erscheinen
            result = await self.bridge.position_result(p.ticket)
            if result:
                break
            await asyncio.sleep(0.1)
        side = "BUY" if p.type == C.POSITION_TYPE_BUY else "SELL"
        if result is None:
            result = {"profit": p.profit, "exit_price": p.price_current, "comment": "?",
                      "exit_time_msc": int(time.time() * 1000)}
        meta = self._open_meta.pop(p.ticket, {})
        self._closing.discard(p.ticket)
        comment = str(result.get("comment") or "").lower()
        reason = meta.get("exit_reason") or ("TP" if "tp" in comment else "SL" if "sl" in comment else "Close")
        if reason == "SL" and self._last_trail_sent.get(p.ticket) is not None:
            reason = "Trail-SL"
        trade = ClosedTrade(p.ticket, side, p.volume, p.price_open, result["exit_price"], result["profit"],
                            meta.get("opened", datetime.now()), datetime.now(), reason, meta.get("model", ""))
        self.state.closed.append(trade)
        self._roll_day()
        self.state.realized_today += trade.profit
        currency = getattr(self.state.account, "currency", "")
        tlog.info("■ Geschlossen #%d %s %s %.2f @ %.2f → %.2f [%s] | P&L %s | Heute %s",
                  p.ticket, side, trade.model, p.volume, p.price_open, trade.exit, reason,
                  fmt_money(trade.profit, currency), fmt_money(self.state.realized_today, currency))
        self._last_trail_sent.pop(p.ticket, None)
        self._cooldown_until = max(self._cooldown_until, time.monotonic() + self.cfg.cooldown_sec)
        self._emit("close", ticket=p.ticket, side=side, model=trade.model, volume=trade.volume,
                   entry=trade.entry, exit=trade.exit, profit=trade.profit, reason=reason,
                   opened=trade.opened, closed=trade.closed, currency=currency,
                   today=self.state.realized_today)
        r_dist = float(meta.get("R") or 0.0)
        move = (trade.exit - trade.entry) if side == "BUY" else (trade.entry - trade.exit)
        r_mult = move / r_dist if r_dist > 0 else None
        try:
            note = self.governor.on_trade_closed(time.time(), float(trade.profit), r_mult,
                                                 manual=trade.model == "Manuell")
        except Exception as exc:  # pragma: no cover - defensiv
            note = ""
            log.debug("Governor on_trade_closed: %r", exc)
        if note:
            log.warning("[lvl.warning]🛡 %s[/lvl.warning]", note)
            self._set_decision(note)
            self._emit("info", text=f"Schutz: {note}")
        self._check_daily_limit()
        self._check_daily_target()

    def _roll_day(self) -> None:
        today = date.today()
        if today != self.state.today:
            self.state.today = today
            self.state.realized_today = 0.0
            acc = self.state.account
            if acc is not None:
                self.state.day_start_balance = float(acc.balance)
            if self.state.halted_reason.startswith(("Tagesverlust", "Tagesziel")):
                self.state.halted_reason = ""
                if self.state.status == "GESTOPPT":
                    self.state.status = "aktiv - analysiere Markt" if self.adaptive else "aktiv - warte auf Ausbruch"
                log.info("Neuer Handelstag - Tageslimit/Tagesziel zurückgesetzt")

    def _check_daily_limit(self, emit: bool = True) -> None:
        limit = self.daily_loss_limit_amount()
        if limit > 0 and self.state.realized_today <= -limit + 1e-9 and not self.state.halted_reason:
            pct = float(getattr(self.cfg, "daily_loss_limit_pct", 0.0) or 0.0)
            base = self.state.day_start_balance
            by_pct = pct > 0 and base and abs(limit - base * pct / 100.0) < 1e-6
            self.state.halted_reason = (f"Tagesverlust-Limit {limit:.2f} erreicht"
                                        + (f" ({pct:g} % der Balance zu Tagesbeginn)" if by_pct else ""))
            self.state.status = "GESTOPPT"
            log.warning("[lvl.warning]%s - keine neuen Einstiege bis morgen[/lvl.warning]",
                        self.state.halted_reason)
            if emit:
                self._emit("halt", reason=self.state.halted_reason)

    def _check_daily_target(self) -> None:
        target = float(getattr(self.cfg, "daily_profit_target", 0.0) or 0.0)
        if target > 0 and self.state.realized_today >= target and not self.state.halted_reason:
            currency = getattr(self.state.account, "currency", "")
            self.state.halted_reason = (f"Tagesziel erreicht: {self.state.realized_today:+.2f} {currency} "
                                        f"(Ziel {target:.2f})").replace("  ", " ")
            self.state.status = "GESTOPPT"
            log.warning("[lvl.warning]%s - keine neuen Einstiege bis morgen[/lvl.warning]",
                        self.state.halted_reason)
            self._emit("halt", reason=self.state.halted_reason)

    async def _update_volume(self) -> None:
        """Lot-Größe vorab (außerhalb des Hot Path) berechnen. Bei LOT_SIZE=max
        nur neu rechnen, solange keine Position offen ist (sonst ist die freie
        Margin durch die offene Position verfälscht). Bei LOT_SIZE=risk: Margin-
        Obergrenze + Anzeige-Schätzung (die echte Größe rechnet _size_for je Trade)."""
        mode = getattr(self.cfg, "lot_mode", "max" if self.cfg.lot_max else "fixed")
        if mode != "risk" and self.state.positions and self.state.volume:
            return
        tick = self.state.last_tick or await self.bridge.tick()
        if tick is None:
            return
        self.state.value_per_unit = await self.bridge.value_per_price_unit(tick.ask)
        if mode == "risk":
            spec = self.bridge.spec
            if not self.state.positions or not self.state.margin_cap:
                self.state.margin_cap = await self.bridge.max_volume("BUY", tick.ask, self.cfg.margin_usage,
                                                                     acc=self.state.account)
            acc = self.state.account
            if acc is not None and spec is not None:
                est = risk_lot(float(acc.equity), self.cfg.risk_per_trade_pct, self.state.risk_mult,
                               self._sl_estimate(), max(tick.ask - tick.bid, 0.0), self.state.value_per_unit,
                               spec.volume_min, spec.volume_step, spec.volume_max)
                self.state.volume = min(est, self.state.margin_cap) if self.state.margin_cap else est
            return
        if not self.cfg.lot_max:
            self.state.volume = self.bridge.norm_volume(self.cfg.lot_size)
            return
        self.state.volume = await self.bridge.max_volume("BUY", tick.ask, self.cfg.margin_usage,
                                                         acc=self.state.account)

    async def _account_loop(self) -> None:
        while not self._stop.is_set():
            try:
                self.state.account = await self.bridge.account()
                await self._check_equity()
                await self._update_volume()
                term = await self.bridge.terminal()
                if term is not None and not getattr(term, "connected", True):
                    self.state.status = "Terminal getrennt!"
                self._roll_day()
            except BridgeError as exc:
                log.error("Konto-Abfrage fehlgeschlagen: %s", exc)
            await asyncio.sleep(self.cfg.account_refresh_sec)


def _news_level(news: Any) -> str:
    if news is None:
        return "NORMAL"
    return str(getattr(news, "level", "NORMAL") or "NORMAL").upper()
