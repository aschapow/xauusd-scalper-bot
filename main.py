"""
main.py - Haupteinstiegspunkt des XAUUSD-Scalpers.

    python main.py                  # Verbindung laut .env (MT5_BACKEND)
    MT5_BACKEND=sim python main.py  # Trockentest mit Tick-Simulator

Ablauf: Konfiguration laden -> MT5 verbinden (mit macOS-Fallback) -> Demo-Konto
prüfen -> Symbol validieren -> News-Abruf (NEWS_ENABLED) -> Engine + Live-Dashboard
starten -> bei Strg+C / SIGTERM sauber herunterfahren.
"""

from __future__ import annotations

import asyncio
import signal
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any

from rich.console import Group
from rich.live import Live
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from config import ConfigError, load_config
from logger import console, setup_logging
from mt5_bridge import C, BridgeError, MT5Bridge
from news import NewsMonitor
from strategy import ScalpingEngine

LOGS_DIR = Path(__file__).resolve().parent / "logs"

BANNER = r"""[bold yellow]
 __  __   _   _   _ _   _ ___ ___    ___          _
 \ \/ /  /_\ | | | | | | / __|   \  / __| __ __ _| |_ __  ___ _ _
  >  <  / _ \| |_| | |_| \__ \ |) | \__ \/ _/ _` | | '_ \/ -_) '_|
 /_/\_\/_/ \_\\___/ \___/|___/___/  |___/\__\__,_|_| .__/\___|_|
                                                   |_|   [/bold yellow][grey50]MT5 Demo · Micro-Breakout[/grey50]
"""


# =============================================================================
#  Live-Dashboard
# =============================================================================
class Dashboard:
    """rich-Renderable, das bei jedem Refresh den aktuellen Engine-Zustand zeigt."""

    def __init__(self, engine: ScalpingEngine, bridge: MT5Bridge) -> None:
        self.engine = engine
        self.bridge = bridge

    @staticmethod
    def _money(value: float, currency: str = "") -> Text:
        style = "bold green" if value > 0 else "bold red" if value < 0 else "white"
        return Text(f"{value:+,.2f} {currency}".strip(), style=style)

    def _lot_hint(self) -> str:
        mode = getattr(self.engine.cfg, "lot_mode", "max" if self.engine.cfg.lot_max else "fixed")
        if mode == "risk":
            return f" (Risiko {self.engine.cfg.risk_per_trade_pct:g} %)"
        return " (max)" if mode == "max" else ""

    def _guard_row(self) -> Any:
        """Schutz-Zeile: Vorsichtsstufe, Trade-Limits, Verlustserie, Tagesverlust, News."""
        try:
            g = self.engine.guard_snapshot()
        except Exception:
            return None
        cur = g.get("currency") or ""
        row = Table.grid(expand=True, padding=(0, 2))
        for _ in range(5):
            row.add_column(justify="left")
        block = g.get("block_reason") or ""
        news = self.engine.state.news
        level = str(getattr(news, "level", "") or "") if news is not None else ""
        risk = g.get("risk_eur")
        limit = g.get("daily_loss_limit") or 0
        row.add_row(
            Text.assemble(("Vorsicht ", "grey62"), (str(g.get("caution_label", "")), "bold white")),
            Text.assemble(("Trades ", "grey62"),
                          (f"{g.get('trades_hour', 0)}/{g.get('max_trades_hour', '-')} Std · "
                           f"{g.get('trades_today', 0)}/{g.get('max_trades_day', '-')} Tag", "white")),
            Text.assemble(("Risiko ", "grey62"), (f"{risk:.2f} {cur}".strip() if risk is not None else "-", "white")),
            Text.assemble(("Tagesverlust ", "grey62"),
                          (f"{g.get('daily_loss', 0):.2f}/{limit:.2f}" if limit else "aus", "white")),
            Text.assemble(("News ", "grey62"),
                          (level or "aus", "bold red" if level == "STOPP" else "yellow" if level == "VORSICHT"
                           else "green" if level else "grey50")),
        )
        if block or (level and level != "NORMAL"):
            why = block or str(getattr(news, "reason", "") or "")
            row.add_row(Text.assemble(("Hinweis ", "grey62"), (why, "yellow")), "", "", "", "")
        return row

    def __rich__(self) -> Panel:
        st = self.engine.state
        acc = st.account
        cur = getattr(acc, "currency", "")
        digits = self.bridge.spec.digits if self.bridge.spec else 2

        # --- Kopfzeile: Konto -------------------------------------------------
        head = Table.grid(expand=True, padding=(0, 2))
        for _ in range(6):
            head.add_column(justify="left")
        if acc is not None:
            head.add_row(
                Text.assemble(("Balance ", "grey62"), (f"{acc.balance:,.2f} {cur}", "bold white")),
                Text.assemble(("Equity ", "grey62"), (f"{acc.equity:,.2f} {cur}", "bold white")),
                Text.assemble(("Floating ", "grey62"), self._money(acc.profit, cur)),
                Text.assemble(("Heute ", "grey62"), self._money(st.realized_today, cur)),
                Text.assemble(("Margin frei ", "grey62"), (f"{acc.margin_free:,.2f}", "white")),
                Text.assemble(("Hebel ", "grey62"), (f"1:{acc.leverage}", "white")),
            )

        # --- Markt & Strategie ------------------------------------------------
        tick = st.last_tick
        det = self.engine.detector
        mkt = Table.grid(expand=True, padding=(0, 2))
        for _ in range(6):
            mkt.add_column(justify="left")
        if tick is not None and self.bridge.spec is not None:
            spread_pts = (tick.ask - tick.bid) / self.bridge.spec.point
            age = time.monotonic() - st.last_tick_local
            mkt.add_row(
                Text.assemble((f"{self.bridge.symbol} ", "bold yellow"),
                              (f"{tick.bid:.{digits}f}", "bold red"), (" / ", "grey50"),
                              (f"{tick.ask:.{digits}f}", "bold green")),
                Text.assemble(("Spread ", "grey62"), (f"{spread_pts:.0f} pts",
                                                      "red" if spread_pts > self.engine.cfg.max_spread_points
                                                      else "white")),
                Text.assemble(("H/L ", "grey62"),
                              (f"{det.high:.{digits}f} / {det.low:.{digits}f}" if det.high else "-", "cyan")),
                Text.assemble(("Ticks ", "grey62"), (f"{st.ticks:,} ({st.tick_rate:.1f}/s)", "white")),
                Text.assemble(("Tick-Alter ", "grey62"), (f"{age * 1000:.0f}ms", "white")),
                Text.assemble(("Status ", "grey62"),
                              (st.halted_reason or st.status, "bold red" if st.halted_reason else "bold cyan")),
            )

        # --- Marktanalyse (adaptiver Modus) ------------------------------------
        ana = None
        f, sc = st.features, st.scores
        if self.engine.adaptive:
            ana = Table.grid(expand=True, padding=(0, 2))
            for _ in range(5):
                ana.add_column(justify="left")
            prof = st.profile
            ana.add_row(
                Text.assemble(("Sitzung ", "grey62"), (prof.label, "bold green" if prof.trade else "bold red")),
                Text.assemble(("Markt ", "grey62"),
                              (f"{sc.regime} · ER {f.er:.2f}" if f and sc else "-", "cyan")),
                Text.assemble(("ATR(M1) ", "grey62"), (f"{f.atr:.2f}" if f and f.atr else "-", "white")),
                Text.assemble(("Spread Ø ", "grey62"),
                              (f"{f.spread_mean / self.bridge.spec.point:.0f} pts · z {f.spread_z:+.1f}"
                               if f and self.bridge.spec else "-", "white")),
                Text.assemble(("Momentum-Z ", "grey62"), (f"{f.mom_z:+.1f}" if f else "-", "white")),
            )
            ana.add_row(
                Text.assemble(("Breakout ", "grey62"),
                              (f"▲{sc.bo_long:.2f} ▼{sc.bo_short:.2f}" if sc else "-", "magenta")),
                Text.assemble(("Reversion ", "grey62"),
                              (f"▲{sc.mr_long:.2f} ▼{sc.mr_short:.2f}" if sc else "-", "magenta")),
                Text.assemble(("Min-Score ", "grey62"), (f"{self.engine.governor.base_min_score(prof):.2f}",
                                                         "white")),
                Text.assemble(("Bollinger-Z ", "grey62"), (f"{f.bb_z:+.1f}" if f else "-", "white")),
                Text.assemble(("Flow ", "grey62"), (f"{f.imb:+.2f}" if f else "-", "white")),
            )

        # --- Latenz -----------------------------------------------------------
        lat = Table.grid(expand=True, padding=(0, 2))
        for _ in range(5):
            lat.add_column(justify="left")
        tto, osl, pol = st.tick_to_order, st.order_latency, st.poll_latency
        lat.add_row(
            Text.assemble(("Tick→Order ", "grey62"),
                          (f"letzte {tto.last:.1f}ms · Ø {tto.avg:.1f}ms · min {tto.best:.1f}ms"
                           if tto.count else "-", "magenta")),
            Text.assemble(("order_send Ø ", "grey62"), (f"{osl.avg:.1f}ms" if osl.count else "-", "magenta")),
            Text.assemble(("Tick-Poll Ø ", "grey62"), (f"{pol.avg:.2f}ms" if pol.count else "-", "magenta")),
            Text.assemble(("Lot ", "grey62"), (f"{st.volume:.2f}" + self._lot_hint(), "bold white")),
            Text.assemble(("Backend ", "grey62"), (self.bridge.backend, "cyan")),
        )

        # --- Offene Positionen --------------------------------------------------
        pos_tbl = Table(title="Offene Positionen", title_style="bold", expand=True, box=None,
                        header_style="grey62")
        for col in ("Ticket", "Typ", "Lot", "Einstieg", "Aktuell", "SL", "TP", "P&L", "Quelle"):
            pos_tbl.add_column(col, justify="right" if col not in ("Typ", "Quelle") else "left")
        for p in st.positions:
            is_buy = p.type == C.POSITION_TYPE_BUY
            pos_tbl.add_row(str(p.ticket), Text("BUY" if is_buy else "SELL", style="bold green" if is_buy else "bold red"),
                            f"{p.volume:.2f}", f"{p.price_open:.{digits}f}", f"{p.price_current:.{digits}f}",
                            f"{p.sl:.{digits}f}", f"{p.tp:.{digits}f}", self._money(p.profit),
                            "Bot" if p.magic == self.engine.cfg.magic_number else "manuell")
        if not st.positions:
            pos_tbl.add_row("-", "", "", "", "", "", "", "", "")

        # --- Geschlossene Trades --------------------------------------------------
        closed = st.closed
        wins = sum(1 for t in closed if t.profit > 0)
        net = sum(t.profit for t in closed)
        gross_win = sum(t.profit for t in closed if t.profit > 0)
        gross_loss = -sum(t.profit for t in closed if t.profit < 0)
        pf = f"{gross_win / gross_loss:.2f}" if gross_loss > 0 else ("∞" if gross_win > 0 else "-")
        title = (f"Geschlossene Trades: {len(closed)} · Win-Rate "
                 f"{(wins / len(closed) * 100 if closed else 0):.0f}% · PF {pf} · Netto {net:+.2f} {cur}")
        tr_tbl = Table(title=title, title_style="bold", expand=True, box=None, header_style="grey62")
        for col in ("Zeit", "Ticket", "Typ", "Modell", "Lot", "Einstieg", "Ausstieg", "Grund", "Dauer", "P&L"):
            tr_tbl.add_column(col, justify="right" if col not in ("Typ", "Modell", "Grund", "Zeit") else "left")
        for t in closed[-8:][::-1]:
            dur = (t.closed - t.opened).total_seconds()
            tr_tbl.add_row(t.closed.strftime("%H:%M:%S"), str(t.ticket),
                           Text(t.side, style="bold green" if t.side == "BUY" else "bold red"), t.model,
                           f"{t.volume:.2f}", f"{t.entry:.{digits}f}", f"{t.exit:.{digits}f}", t.reason,
                           f"{dur:.0f}s", self._money(t.profit))
        if not closed:
            tr_tbl.add_row("-", "", "", "", "", "", "", "", "", "")

        skipped = " · ".join(f"{k}: {v}" for k, v in sorted(st.skipped.items())) or "-"
        footer = Text.assemble(("Signale ", "grey62"), (str(st.signals), "white"),
                               ("   Verworfen ", "grey62"), (skipped, "grey70"),
                               ("   Laufzeit ", "grey62"),
                               (str(datetime.now() - st.started).split(".")[0], "white"),
                               ("   Strg+C zum Beenden", "grey50"))

        acc_title = f"{getattr(acc, 'login', '?')} @ {getattr(acc, 'server', '?')}" if acc else "Konto"
        mode = {0: "DEMO", 1: "CONTEST", 2: "REAL"}.get(getattr(acc, "trade_mode", -1), "?")
        guard = self._guard_row()
        rows = [head, mkt] + ([ana] if ana is not None else []) + [lat] + ([guard] if guard is not None else [])
        return Panel(Group(*rows, Text(""), pos_tbl, Text(""), tr_tbl, Text(""), footer),
                     title=f"[bold yellow]XAUUSD Scalper[/bold yellow] · {acc_title} · [bold]{mode}[/bold]",
                     border_style="yellow")


# =============================================================================
#  Programmablauf
# =============================================================================
async def run() -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        console.print(f"[bold red]Konfigurationsfehler:[/bold red] {exc}")
        return 2

    log = setup_logging(cfg.log_level, cfg.log_file)
    console.print(BANNER)
    log.info("Starte XAUUSD-Scalper | Backend-Wunsch: %s | Python %s on %s",
             cfg.mt5_backend, sys.version.split()[0], sys.platform)

    bridge = MT5Bridge(cfg)
    engine: ScalpingEngine | None = None
    news: NewsMonitor | None = None
    loop = asyncio.get_running_loop()
    stop_requested = asyncio.Event()

    def request_stop() -> None:
        if not stop_requested.is_set():
            log.warning("Beenden angefordert - fahre sauber herunter ...")
            stop_requested.set()
            if engine is not None:
                engine.stop()

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, request_stop)
        except (NotImplementedError, RuntimeError):  # Windows / Wine-Python
            pass

    exit_code = 0
    try:
        await bridge.connect()
        await bridge.prepare_symbol()
        engine = ScalpingEngine(cfg, bridge)
        if cfg.news_enabled:
            # Kalender/Schlagzeilen/Trump-Posts im Hintergrund; Ausfälle legen den Bot nie lahm
            news = NewsMonitor(cfg, LOGS_DIR)
            await news.start()
            engine.news_provider = news.assess
        else:
            log.info("News-Filter ist ausgeschaltet (NEWS_ENABLED=false)")
        if stop_requested.is_set():
            return 0
        await engine.start()

        if cfg.dashboard_enabled:
            with Live(Dashboard(engine, bridge), console=console, refresh_per_second=cfg.dashboard_refresh_hz,
                      transient=False, redirect_stdout=True, redirect_stderr=True):
                await engine.run_until_stopped()
        else:
            await engine.run_until_stopped()
    except BridgeError as exc:
        log.error("%s", exc)
        exit_code = 1
    except asyncio.CancelledError:
        pass
    except Exception:
        log.exception("Unerwarteter Fehler - Notabschaltung")
        exit_code = 1
    finally:
        if engine is not None:
            try:
                await asyncio.wait_for(engine.shutdown(), timeout=15)
            except Exception as exc:
                log.error("Fehler beim Herunterfahren der Engine: %r", exc)
            _print_summary(engine)
        if news is not None:
            try:
                await asyncio.wait_for(news.stop(), timeout=10)
            except Exception as exc:
                log.debug("News-Stopp: %r", exc)
        await bridge.close()
        log.info("Beendet.")
    return exit_code


def _print_summary(engine: ScalpingEngine) -> None:
    st = engine.state
    closed = st.closed
    net = sum(t.profit for t in closed)
    wins = sum(1 for t in closed if t.profit > 0)
    cur = getattr(st.account, "currency", "")
    tbl = Table(title="Sitzungs-Zusammenfassung", title_style="bold yellow")
    tbl.add_column("Kennzahl")
    tbl.add_column("Wert", justify="right")
    tbl.add_row("Ticks verarbeitet", f"{st.ticks:,}")
    tbl.add_row("Signale", str(st.signals))
    tbl.add_row("Trades", str(len(closed)))
    tbl.add_row("Win-Rate", f"{wins / len(closed) * 100:.1f}%" if closed else "-")
    tbl.add_row("Netto P&L", Text(f"{net:+.2f} {cur}", style="bold green" if net >= 0 else "bold red"))
    if st.tick_to_order.count:
        tbl.add_row("Tick→Order Ø / min / max",
                    f"{st.tick_to_order.avg:.1f} / {st.tick_to_order.best:.1f} / {st.tick_to_order.worst:.1f} ms")
    if st.account is not None:
        tbl.add_row("Balance", f"{st.account.balance:,.2f} {cur}")
    console.print(tbl)


def main() -> None:
    if sys.version_info < (3, 9):
        print("Python >= 3.9 erforderlich")
        sys.exit(2)
    try:
        code = asyncio.run(run())
    except KeyboardInterrupt:  # Fallback, falls Signal-Handler nicht verfügbar
        code = 0
    sys.exit(code)


if __name__ == "__main__":
    main()
