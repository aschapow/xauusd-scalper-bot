"""
test_trade.py - Einzelner Test-Trade zur Prüfung der MT5-Verbindung.

Eröffnet EINE Bracket-Order (SL + TP im selben Request), zeigt jede Sekunde
den Live-P&L und schließt die Position nach Ablauf der Haltezeit automatisch.
Strg+C schließt die Position sofort.

    bash start.sh --test                       # BUY, 3 Minuten (über start.sh inkl. Brücke)
    python test_trade.py --side SELL --minutes 1 --lot 0.01

Spread- und Strategie-Filter werden ignoriert; der Demo-Konto-Check bleibt aktiv.
"""

from __future__ import annotations

import argparse
import asyncio
import dataclasses
import signal
import sys
import time

from config import ConfigError, load_config
from logger import console, fmt_money, fmt_ms, setup_logging
from mt5_bridge import C, BridgeError, MT5Bridge


async def run(args: argparse.Namespace) -> int:
    try:
        cfg = load_config()
    except ConfigError as exc:
        console.print(f"[bold red]Konfigurationsfehler:[/bold red] {exc}")
        return 2
    lot_max = str(args.lot).lower() == "max"
    if not lot_max:
        cfg = dataclasses.replace(cfg, lot_size=float(args.lot))
    log = setup_logging(cfg.log_level, cfg.log_file)
    side = args.side.upper()

    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop.set)
        except (NotImplementedError, RuntimeError):
            pass

    bridge = MT5Bridge(cfg)
    try:
        await bridge.connect()
        spec = await bridge.prepare_symbol()

        mine = await bridge.positions(magic_only=True)
        if mine:
            log.error("Es ist bereits eine Bot-Position offen (#%d) - Test abgebrochen.", mine[0].ticket)
            return 1

        tick = await bridge.tick()
        volume = (await bridge.max_volume(side, tick.ask, cfg.margin_usage) if lot_max
                  else bridge.norm_volume(cfg.lot_size))
        spread_pts = (tick.ask - tick.bid) / spec.point
        log.info("Test-Trade: %s %.2f Lot %s | SL %.2f / TP %.2f USD | Haltezeit %.1f min | Spread %.0f pts",
                 side, volume, bridge.symbol, args.sl, args.tp, args.minutes, spread_pts)

        t0 = time.perf_counter_ns()
        outcome = await bridge.open_bracket(side, tick.bid, tick.ask, args.sl, args.tp, volume=volume)
        total_ms = (time.perf_counter_ns() - t0) / 1e6
        if not outcome.ok:
            log.error("Order abgelehnt: %s %s", outcome.retcode, outcome.comment)
            if outcome.retcode == 10019:
                log.error("-> Nicht genug Margin. Kleinere Lot-Größe oder MARGIN_USAGE senken.")
            elif outcome.retcode == 10027:
                log.error("-> 'Algo-Handel' in MT5 ist AUS. Button in der Toolbar anklicken (grün).")
            elif outcome.retcode == C.TRADE_RETCODE_MARKET_CLOSED:
                log.error("-> Markt ist geschlossen.")
            return 1
        log.info("[%s]✔ %s %.2f @ %.*f[/%s] SL %.*f TP %.*f | #%d | Order platziert in %s",
                 side.lower(), side, outcome.volume, spec.digits, outcome.price, side.lower(),
                 spec.digits, outcome.sl, spec.digits, outcome.tp, outcome.ticket, fmt_ms(total_ms))

        if not await bridge.ensure_protected(outcome.ticket, side, outcome.sl, outcome.tp):
            log.error("Position war ungeschützt und wurde geschlossen.")
            return 1

        acc = await bridge.account()
        currency = getattr(acc, "currency", "")
        deadline = time.monotonic() + args.minutes * 60
        pos = None
        while time.monotonic() < deadline and not stop.is_set():
            found = await bridge.call("positions_get", ticket=outcome.ticket)
            if not found:
                log.info("Position wurde serverseitig geschlossen (SL oder TP getroffen).")
                pos = None
                break
            pos = found[0]
            left = int(deadline - time.monotonic())
            console.print(f"  [grey62]{time.strftime('%H:%M:%S')}[/grey62]  Kurs {pos.price_current:.{spec.digits}f}"
                          f"  |  P&L {fmt_money(pos.profit, currency)}  |  noch {left // 60}:{left % 60:02d} min")
            try:
                await asyncio.wait_for(stop.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                pass

        if pos is not None:
            log.info("Haltezeit vorbei%s - schließe Position #%d ...",
                     " (abgebrochen)" if stop.is_set() else "", outcome.ticket)
            await bridge.close_position(pos)

        result = None
        for _ in range(30):
            result = await bridge.position_result(outcome.ticket)
            if result:
                break
            await asyncio.sleep(0.2)
        acc = await bridge.account()
        if result:
            log.info("Ergebnis: %s @ %.*f → %.*f | P&L %s | Kontostand %.2f %s",
                     side, spec.digits, outcome.price, spec.digits, result["exit_price"],
                     fmt_money(result["profit"], currency), acc.balance, currency)
        else:
            log.info("Kontostand: %.2f %s (Deal-Historie noch nicht verfügbar)", acc.balance, currency)
        log.info("Test erfolgreich - Verbindung, Bracket-Order und Schließen funktionieren.")
        return 0
    except BridgeError as exc:
        log.error("%s", exc)
        return 1
    finally:
        await bridge.close()


def main() -> None:
    p = argparse.ArgumentParser(description="Einzelner Test-Trade mit automatischem Schließen")
    p.add_argument("--side", choices=["BUY", "SELL", "buy", "sell"], default="BUY")
    p.add_argument("--minutes", type=float, default=3.0, help="Haltezeit in Minuten (Standard 3)")
    p.add_argument("--lot", default="0.01", help="Lot-Größe (Standard 0.01) oder 'max' (aus freier Margin)")
    p.add_argument("--sl", type=float, default=5.0, help="Stop-Loss-Abstand in USD (Standard 5.00)")
    p.add_argument("--tp", type=float, default=5.0, help="Take-Profit-Abstand in USD (Standard 5.00)")
    args = p.parse_args()
    try:
        code = asyncio.run(run(args))
    except KeyboardInterrupt:
        code = 1
    sys.exit(code)


if __name__ == "__main__":
    main()
