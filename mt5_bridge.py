"""
mt5_bridge.py - Schnittstelle zu MetaTrader 5 mit macOS-Fallback-Logik.

Backends (Auswahl über MT5_BACKEND in der .env):

  native    Offizielles `MetaTrader5`-Paket. Läuft unter Windows bzw. mit einem
            Windows-Python innerhalb derselben Wine/CrossOver-Flasche wie MT5.
  mt5linux  rpyc-Brücke (Paket `mt5linux`). Server läuft im Wine-Python,
            dieser Bot läuft im nativen macOS-Python.
  socket    Eingebaute, abhängigkeitsfreie JSON/TCP-Brücke. Server starten im
            Wine-Python (nur `pip install MetaTrader5` nötig):
                wine python mt5_bridge.py serve --port 18813
  sim       Lokaler Tick-Simulator zum Trockentest ohne MT5 (kein Konto).
  auto      native -> mt5linux -> socket (erstes funktionierendes Backend).

Alle Backends stellen dieselbe Roh-API wie das MetaTrader5-Paket bereit; die
Klasse `MT5Bridge` legt darauf eine asynchrone, typisierte Schicht mit
Bracket-Orders (SL/TP im selben Request), Trailing-Stop-Modifikation,
Positions-Abfrage und Notfall-Schließung.

WICHTIG: Diese Datei importiert auf Modulebene nur die Standardbibliothek,
damit der Brücken-Server auch in einer minimalen Wine-Python-Installation
läuft.
"""

from __future__ import annotations

import argparse
import asyncio
import itertools
import json
import logging
import math
import random
import socket
import socketserver
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any, Callable

log = logging.getLogger("bridge")


# =============================================================================
#  MT5-Konstanten (identisch mit dem offiziellen MetaTrader5-Paket)
# =============================================================================
class C:
    TRADE_ACTION_DEAL = 1
    TRADE_ACTION_SLTP = 6

    ORDER_TYPE_BUY = 0
    ORDER_TYPE_SELL = 1

    ORDER_FILLING_FOK = 0
    ORDER_FILLING_IOC = 1
    ORDER_FILLING_RETURN = 2

    ORDER_TIME_GTC = 0

    TIMEFRAME_M1 = 1

    POSITION_TYPE_BUY = 0
    POSITION_TYPE_SELL = 1

    SYMBOL_FILLING_FOK = 1
    SYMBOL_FILLING_IOC = 2

    SYMBOL_TRADE_MODE_DISABLED = 0
    SYMBOL_TRADE_MODE_LONGONLY = 1
    SYMBOL_TRADE_MODE_SHORTONLY = 2
    SYMBOL_TRADE_MODE_CLOSEONLY = 3
    SYMBOL_TRADE_MODE_FULL = 4

    ACCOUNT_TRADE_MODE_DEMO = 0
    ACCOUNT_TRADE_MODE_CONTEST = 1
    ACCOUNT_TRADE_MODE_REAL = 2

    DEAL_ENTRY_IN = 0
    DEAL_ENTRY_OUT = 1

    TRADE_RETCODE_REQUOTE = 10004
    TRADE_RETCODE_PLACED = 10008
    TRADE_RETCODE_DONE = 10009
    TRADE_RETCODE_DONE_PARTIAL = 10010
    TRADE_RETCODE_INVALID_STOPS = 10016
    TRADE_RETCODE_MARKET_CLOSED = 10018
    TRADE_RETCODE_PRICE_CHANGED = 10020
    TRADE_RETCODE_PRICE_OFF = 10021
    TRADE_RETCODE_NO_CHANGES = 10025
    TRADE_RETCODE_INVALID_FILL = 10030
    TRADE_RETCODE_CONNECTION = 10031
    TRADE_RETCODE_POSITION_CLOSED = 10036


OK_RETCODES = {C.TRADE_RETCODE_DONE, C.TRADE_RETCODE_PLACED, C.TRADE_RETCODE_DONE_PARTIAL}
RETRY_PRICE_RETCODES = {C.TRADE_RETCODE_REQUOTE, C.TRADE_RETCODE_PRICE_CHANGED, C.TRADE_RETCODE_PRICE_OFF}

RAW_METHODS = (
    "initialize", "login", "shutdown", "last_error", "version",
    "terminal_info", "account_info",
    "symbols_get", "symbol_info", "symbol_info_tick", "symbol_select",
    "positions_get", "order_send", "order_calc_margin", "order_calc_profit", "history_deals_get", "copy_rates_from_pos",
)


class BridgeError(RuntimeError):
    """Verbindungs- oder Initialisierungsfehler der MT5-Brücke."""


def call_compat(mt5: Any, method: str, args: list | tuple, kwargs: dict) -> Any:
    """Ruft eine MT5-Funktion auf und gleicht Versionsunterschiede aus.

    Neuere MetaTrader5-Pakete lehnen den Request-Dict als Positionsargument ab
    (last_error = (-2, 'Unnamed arguments not allowed')), ältere erwarten genau
    das. Der Fehler tritt vor jedem Kontakt zum Terminal auf, daher ist der
    erneute Versuch mit **request sicher (keine doppelte Order)."""
    fn = getattr(mt5, method)
    result = fn(*args, **kwargs)
    if (result is None and method in ("order_send", "order_check", "order_calc_margin")
            and len(args) == 1 and isinstance(args[0], dict) and not kwargs):
        err = mt5.last_error()
        if err and err[0] == -2:
            result = fn(**args[0])
    return result


# =============================================================================
#  Serialisierung (namedtuple / rpyc-netref / dict  ->  SimpleNamespace)
# =============================================================================
def to_plain(obj: Any) -> Any:
    """Wandelt MT5-Rückgabewerte in JSON-taugliche Python-Objekte um."""
    if obj is None or isinstance(obj, (bool, int, float, str)):
        return obj
    if isinstance(obj, SimpleNamespace):
        return {k: to_plain(v) for k, v in vars(obj).items()}
    if hasattr(obj, "_asdict"):
        return {str(k): to_plain(v) for k, v in dict(obj._asdict()).items()}
    if isinstance(obj, dict):
        return {str(k): to_plain(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_plain(v) for v in obj]
    if hasattr(obj, "tolist"):  # numpy-Arrays (z. B. copy_rates) und -Skalare
        return to_plain(obj.tolist())
    if hasattr(obj, "item"):
        return obj.item()
    try:
        return float(obj)
    except (TypeError, ValueError):
        return str(obj)


def to_ns(obj: Any) -> Any:
    """Rekursiv dict -> SimpleNamespace, Listen bleiben Listen."""
    obj = to_plain(obj)

    def conv(o: Any) -> Any:
        if isinstance(o, dict):
            return SimpleNamespace(**{k: conv(v) for k, v in o.items()})
        if isinstance(o, list):
            return [conv(v) for v in o]
        return o

    return conv(obj)


# =============================================================================
#  Backend 1: native MetaTrader5
# =============================================================================
def _load_native() -> Any:
    try:
        import MetaTrader5 as mt5  # type: ignore
    except Exception as exc:  # ImportError, DLL-Fehler unter macOS, ...
        raise BridgeError(
            f"MetaTrader5-Paket nicht nutzbar ({type(exc).__name__}: {exc}). "
            "Unter macOS ist das normal - das Paket existiert nur für Windows."
        ) from exc
    return mt5


# =============================================================================
#  Backend 2: mt5linux (rpyc)
# =============================================================================
def _load_mt5linux(host: str, port: int) -> Any:
    try:
        from mt5linux import MetaTrader5  # type: ignore
    except Exception as exc:
        raise BridgeError(f"mt5linux nicht installiert ({exc}). Installieren mit: pip install mt5linux") from exc
    try:
        return MetaTrader5(host=host, port=port)
    except Exception as exc:
        raise BridgeError(
            f"mt5linux-Server unter {host}:{port} nicht erreichbar ({exc}). "
            f"Im Wine-Python starten: python -m mt5linux --host {host} -p {port} <pfad-zu-python.exe>"
        ) from exc


# =============================================================================
#  Backend 3: eingebaute JSON/TCP-Socket-Brücke (Client)
# =============================================================================
class SocketClientAPI:
    """Spiegelt die MetaTrader5-API über eine newline-delimited JSON-Verbindung."""

    def __init__(self, host: str, port: int, timeout: float = 10.0) -> None:
        self._host, self._port, self._timeout = host, port, timeout
        self._lock = threading.Lock()
        self._ids = itertools.count(1)
        self._sock: socket.socket | None = None
        self._rfile = None
        self._connect()

    def _connect(self) -> None:
        try:
            sock = socket.create_connection((self._host, self._port), timeout=self._timeout)
        except OSError as exc:
            raise BridgeError(
                f"Socket-Brücke unter {self._host}:{self._port} nicht erreichbar ({exc}). "
                f"Im Wine-Python starten: python mt5_bridge.py serve --port {self._port}"
            ) from exc
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self._sock = sock
        self._rfile = sock.makefile("rb")

    def close(self) -> None:
        try:
            if self._sock:
                self._sock.close()
        finally:
            self._sock = None

    def _call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        payload = json.dumps({"id": next(self._ids), "m": method, "a": list(args), "k": kwargs},
                             separators=(",", ":")).encode() + b"\n"
        with self._lock:
            for attempt in (1, 2):
                try:
                    if self._sock is None:
                        self._connect()
                    assert self._sock is not None and self._rfile is not None
                    self._sock.sendall(payload)
                    line = self._rfile.readline()
                    if not line:
                        raise ConnectionError("Brücke hat die Verbindung geschlossen")
                    break
                except (OSError, ConnectionError) as exc:
                    self.close()
                    # order_send nie automatisch wiederholen (Gefahr doppelter Orders)
                    if attempt == 2 or method == "order_send":
                        raise BridgeError(f"Socket-Brücke: {method} fehlgeschlagen ({exc})") from exc
        resp = json.loads(line)
        if resp.get("e"):
            raise BridgeError(f"Brücken-Server: {resp['e']}")
        return to_ns(resp.get("r"))

    def __getattr__(self, name: str) -> Callable[..., Any]:
        if name in RAW_METHODS:
            return lambda *a, **k: self._call(name, *a, **k)
        raise AttributeError(name)


class _BridgeRequestHandler(socketserver.StreamRequestHandler):
    """Server-Seite: läuft im Wine-Python und ruft das echte MetaTrader5-Paket auf."""

    mt5: Any = None
    lock = threading.Lock()

    def handle(self) -> None:
        self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        peer = "%s:%s" % self.client_address
        print(f"[bridge] Client verbunden: {peer}", flush=True)
        for line in self.rfile:
            req_id = None
            try:
                req = json.loads(line)
                req_id = req.get("id")
                method = req["m"]
                if method not in RAW_METHODS:
                    raise ValueError(f"Methode nicht erlaubt: {method}")
                if method == "shutdown":
                    # Client-Shutdown beendet nicht das Terminal anderer Clients
                    result: Any = True
                else:
                    with self.lock:
                        result = call_compat(self.mt5, method, req.get("a", []), req.get("k", {}))
                resp = {"id": req_id, "r": to_plain(result), "e": None}
            except Exception as exc:
                resp = {"id": req_id, "r": None, "e": f"{type(exc).__name__}: {exc}"}
            self.wfile.write(json.dumps(resp, separators=(",", ":")).encode() + b"\n")
            self.wfile.flush()
        print(f"[bridge] Client getrennt: {peer}", flush=True)


class _ThreadingTCPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    daemon_threads = True
    allow_reuse_address = True


def serve(host: str, port: int, terminal_path: str = "", login: int | None = None,
          password: str = "", server: str = "") -> None:
    """Startet die Socket-Brücke. MUSS im Windows-Python (Wine/CrossOver) laufen."""
    mt5 = _load_native()
    kwargs: dict[str, Any] = {}
    if terminal_path:
        kwargs["path"] = terminal_path
    if login:
        kwargs.update(login=login, password=password, server=server)
    if not mt5.initialize(**kwargs):
        print(f"[bridge] FEHLER: mt5.initialize() fehlgeschlagen: {mt5.last_error()}\n"
              "         -> Läuft das MetaTrader-5-Terminal in derselben Wine-Flasche?\n"
              "         -> Ist 'Algo Trading' im Terminal aktiviert?", flush=True)
        sys.exit(1)
    info = mt5.terminal_info()
    print(f"[bridge] MT5 verbunden: {getattr(info, 'name', '?')} | version={mt5.version()}", flush=True)
    _BridgeRequestHandler.mt5 = mt5
    with _ThreadingTCPServer((host, port), _BridgeRequestHandler) as srv:
        print(f"[bridge] Lausche auf {host}:{port}  (Strg+C zum Beenden)", flush=True)
        try:
            srv.serve_forever(poll_interval=0.2)
        except KeyboardInterrupt:
            pass
        finally:
            mt5.shutdown()
            print("[bridge] beendet", flush=True)


# =============================================================================
#  Backend 4: Tick-Simulator (Trockentest ohne MT5)
# =============================================================================
class SimAPI:
    """Minimaler MT5-Simulator: Random-Walk-Ticks mit Momentum-Phasen,
    Market-Orders mit SL/TP, serverseitige SL/TP-Auslösung, Deal-Historie."""

    DIGITS = 2
    POINT = 0.01
    CONTRACT = 100.0

    def __init__(self, symbol: str = "XAUUSD", start_price: float = 2650.0, seed: int | None = None) -> None:
        self._rng = random.Random(seed)
        self._symbol = symbol
        self._mid = start_price
        self._spread = 0.18
        self._drift = 0.0
        self._regime_until = 0.0
        self._last_t = time.time()
        self._next_t = self._last_t
        self._tick = None
        self._tickets = itertools.count(100_001)
        self._positions: dict[int, dict] = {}
        self._deals: list[dict] = []
        self._balance = 1500.0
        self._lock = threading.Lock()
        self._advance()

    # --- Markt -------------------------------------------------------------
    def _advance(self) -> None:
        now = time.time()
        if self._tick is not None and now < self._next_t:
            return
        steps = 0
        t = max(self._next_t, now - 2.0) if self._tick is not None else now
        while t <= now and steps < 500:
            if t >= self._regime_until:
                self._drift = self._rng.choice([0.0, 0.0, 0.0, 0.003, -0.003, 0.006, -0.006])
                self._regime_until = t + self._rng.uniform(8, 40)
            self._mid += self._drift + self._rng.gauss(0, 0.045)
            self._spread = min(0.35, max(0.12, self._spread + self._rng.gauss(0, 0.01)))
            bid = round(self._mid - self._spread / 2, self.DIGITS)
            ask = round(bid + round(self._spread, self.DIGITS), self.DIGITS)
            tms = int(t * 1000)
            self._tick = {"time": int(t), "time_msc": tms, "bid": bid, "ask": ask, "last": 0.0,
                          "volume": 0, "flags": 6, "volume_real": 0.0}
            self._check_stops(bid, ask, tms)
            t += self._rng.expovariate(1 / 0.12)
            steps += 1
        self._next_t = t

    def _check_stops(self, bid: float, ask: float, tms: int) -> None:
        for ticket, p in list(self._positions.items()):
            is_buy = p["type"] == C.POSITION_TYPE_BUY
            price = bid if is_buy else ask
            p["price_current"] = price
            p["profit"] = self._pnl(p, price)
            hit = None
            if p["sl"] and ((is_buy and bid <= p["sl"]) or (not is_buy and ask >= p["sl"])):
                hit = ("sl", p["sl"])
            elif p["tp"] and ((is_buy and bid >= p["tp"]) or (not is_buy and ask <= p["tp"])):
                hit = ("tp", p["tp"])
            if hit:
                self._close(ticket, hit[1], tms, f"[{hit[0]} {hit[1]:.2f}]")

    def _pnl(self, p: dict, price: float) -> float:
        diff = (price - p["price_open"]) if p["type"] == C.POSITION_TYPE_BUY else (p["price_open"] - price)
        return round(diff * p["volume"] * self.CONTRACT, 2)

    def _close(self, ticket: int, price: float, tms: int, comment: str) -> dict:
        p = self._positions.pop(ticket)
        profit = self._pnl(p, price)
        self._balance += profit
        deal = {"ticket": next(self._tickets), "order": 0, "time": tms // 1000, "time_msc": tms,
                "type": 1 - p["type"], "entry": C.DEAL_ENTRY_OUT, "magic": p["magic"],
                "position_id": ticket, "volume": p["volume"], "price": price, "commission": 0.0,
                "swap": 0.0, "profit": profit, "fee": 0.0, "symbol": p["symbol"], "comment": comment}
        self._deals.append(deal)
        return deal

    # --- MT5-API -----------------------------------------------------------
    def initialize(self, *a: Any, **k: Any) -> bool:
        return True

    def login(self, *a: Any, **k: Any) -> bool:
        return True

    def shutdown(self) -> None:
        return None

    def last_error(self) -> tuple:
        return (1, "Success")

    def version(self) -> tuple:
        return (500, 9999, "sim")

    def terminal_info(self) -> SimpleNamespace:
        return SimpleNamespace(connected=True, trade_allowed=True, name="MT5 Simulator",
                               company="Simulator", path="sim://", ping_last=800)

    def account_info(self) -> SimpleNamespace:
        with self._lock:
            self._advance()
            floating = sum(p["profit"] for p in self._positions.values())
            margin = sum(p["volume"] * self.CONTRACT * p["price_open"] / 500 for p in self._positions.values())
            equity = self._balance + floating
            return SimpleNamespace(login=99999999, name="Sim Demo", server="Simulator-Demo",
                                   company="Simulator", currency="USD", leverage=500,
                                   trade_mode=C.ACCOUNT_TRADE_MODE_DEMO, balance=round(self._balance, 2),
                                   equity=round(equity, 2), profit=round(floating, 2), margin=round(margin, 2),
                                   margin_free=round(equity - margin, 2), trade_allowed=True, trade_expert=True)

    def _symbol_ns(self) -> SimpleNamespace:
        return SimpleNamespace(name=self._symbol, visible=True, select=True, digits=self.DIGITS, point=self.POINT,
                               trade_stops_level=0, trade_freeze_level=0,
                               filling_mode=C.SYMBOL_FILLING_FOK | C.SYMBOL_FILLING_IOC,
                               volume_min=0.01, volume_max=100.0, volume_step=0.01,
                               trade_contract_size=self.CONTRACT, trade_mode=C.SYMBOL_TRADE_MODE_FULL,
                               spread=int(round(self._spread / self.POINT)), currency_profit="USD",
                               description="Gold vs US Dollar (sim)")

    def copy_rates_from_pos(self, symbol: str, timeframe: int, start: int, count: int) -> list:
        """Synthetische M1-Kerzen (time, open, high, low, close, tick_volume, spread, real_volume)."""
        with self._lock:
            self._advance()
            now_min = int(time.time()) // 60 * 60
            rng = random.Random(now_min)
            bars, close = [], self._mid
            for i in range(count):
                t = now_min - i * 60
                c = close
                o = c - rng.gauss(0, 0.6)
                h, lo = max(o, c) + abs(rng.gauss(0, 0.3)), min(o, c) - abs(rng.gauss(0, 0.3))
                bars.append((t, round(o, 2), round(h, 2), round(lo, 2), round(c, 2), 100, 18, 0))
                close = o
            return list(reversed(bars))

    def order_calc_profit(self, action: int, symbol: str, volume: float, price_open: float,
                          price_close: float) -> float:
        diff = (price_close - price_open) if action == C.ORDER_TYPE_BUY else (price_open - price_close)
        return round(diff * volume * self.CONTRACT, 2)

    def order_calc_margin(self, action: int, symbol: str, volume: float, price: float) -> float:
        return round(volume * self.CONTRACT * price / 500, 2)

    def symbols_get(self, group: str = "*") -> list:
        return [self._symbol_ns()]

    def symbol_info(self, symbol: str) -> SimpleNamespace | None:
        return self._symbol_ns() if symbol == self._symbol else None

    def symbol_select(self, symbol: str, enable: bool = True) -> bool:
        return symbol == self._symbol

    def symbol_info_tick(self, symbol: str) -> SimpleNamespace | None:
        if symbol != self._symbol:
            return None
        with self._lock:
            self._advance()
            return SimpleNamespace(**self._tick)

    def positions_get(self, symbol: str | None = None, ticket: int | None = None, group: str | None = None) -> list:
        with self._lock:
            self._advance()
            out = []
            for p in self._positions.values():
                if symbol and p["symbol"] != symbol:
                    continue
                if ticket and p["ticket"] != ticket:
                    continue
                out.append(SimpleNamespace(**p))
            return out

    def history_deals_get(self, *a: Any, position: int | None = None, **k: Any) -> list:
        with self._lock:
            return [SimpleNamespace(**d) for d in self._deals if position is None or d["position_id"] == position]

    def order_send(self, request: dict) -> SimpleNamespace:
        time.sleep(self._rng.uniform(0.004, 0.012))  # simulierte Ausführungslatenz
        with self._lock:
            self._advance()
            tick = self._tick
            res = dict(retcode=C.TRADE_RETCODE_DONE, deal=0, order=0, volume=0.0, price=0.0,
                       bid=tick["bid"], ask=tick["ask"], comment="Request executed", request_id=0,
                       retcode_external=0)
            action = request.get("action")
            if action == C.TRADE_ACTION_DEAL and request.get("position"):
                ticket = int(request["position"])
                if ticket not in self._positions:
                    return SimpleNamespace(**{**res, "retcode": C.TRADE_RETCODE_POSITION_CLOSED, "comment": "Position not found"})
                p = self._positions[ticket]
                price = tick["bid"] if p["type"] == C.POSITION_TYPE_BUY else tick["ask"]
                deal = self._close(ticket, price, tick["time_msc"], "close")
                return SimpleNamespace(**{**res, "deal": deal["ticket"], "order": next(self._tickets),
                                          "volume": p["volume"], "price": price})
            if action == C.TRADE_ACTION_DEAL:
                is_buy = request["type"] == C.ORDER_TYPE_BUY
                price = tick["ask"] if is_buy else tick["bid"]
                req_price = float(request.get("price", price))
                if abs(price - req_price) > request.get("deviation", 0) * self.POINT:
                    return SimpleNamespace(**{**res, "retcode": C.TRADE_RETCODE_REQUOTE, "comment": "Requote"})
                sl, tp = float(request.get("sl", 0)), float(request.get("tp", 0))
                ref = tick["bid"] if is_buy else tick["ask"]
                if (sl and ((is_buy and sl >= ref) or (not is_buy and sl <= ref))) or \
                   (tp and ((is_buy and tp <= ref) or (not is_buy and tp >= ref))):
                    return SimpleNamespace(**{**res, "retcode": C.TRADE_RETCODE_INVALID_STOPS,
                                              "comment": "Invalid stops"})
                ticket = next(self._tickets)
                self._positions[ticket] = dict(
                    ticket=ticket, identifier=ticket, symbol=request["symbol"],
                    type=C.POSITION_TYPE_BUY if is_buy else C.POSITION_TYPE_SELL,
                    volume=float(request["volume"]), price_open=price, sl=sl, tp=tp,
                    price_current=ref, profit=0.0, swap=0.0, magic=int(request.get("magic", 0)),
                    comment=request.get("comment", ""), time=tick["time"], time_msc=tick["time_msc"])
                self._positions[ticket]["profit"] = self._pnl(self._positions[ticket], ref)
                self._deals.append({"ticket": next(self._tickets), "order": ticket, "time": tick["time"],
                                    "time_msc": tick["time_msc"], "type": request["type"],
                                    "entry": C.DEAL_ENTRY_IN, "magic": int(request.get("magic", 0)),
                                    "position_id": ticket, "volume": float(request["volume"]), "price": price,
                                    "commission": 0.0, "swap": 0.0, "profit": 0.0, "fee": 0.0,
                                    "symbol": request["symbol"], "comment": request.get("comment", "")})
                return SimpleNamespace(**{**res, "deal": ticket + 1, "order": ticket,
                                          "volume": float(request["volume"]), "price": price})
            if action == C.TRADE_ACTION_SLTP:
                ticket = int(request["position"])
                p = self._positions.get(ticket)
                if p is None:
                    return SimpleNamespace(**{**res, "retcode": C.TRADE_RETCODE_POSITION_CLOSED, "comment": "Position not found"})
                p["sl"], p["tp"] = float(request.get("sl", 0)), float(request.get("tp", 0))
                return SimpleNamespace(**res)
            return SimpleNamespace(**{**res, "retcode": 10013, "comment": "Invalid request"})


# =============================================================================
#  Typisierte Ergebnisse
# =============================================================================
@dataclass
class OrderOutcome:
    ok: bool
    retcode: int
    comment: str
    side: str
    ticket: int = 0
    price: float = 0.0
    volume: float = 0.0
    sl: float = 0.0
    tp: float = 0.0
    send_ms: float = 0.0       # reine order_send-Roundtrip-Zeit
    attempts: int = 1


@dataclass
class SymbolSpec:
    name: str
    digits: int
    point: float
    stops_level: int
    freeze_level: int
    filling_mode: int
    volume_min: float
    volume_max: float
    volume_step: float
    contract_size: float
    trade_mode: int


# =============================================================================
#  Asynchrone Brücke
# =============================================================================
class MT5Bridge:
    """Asynchrone, latenzoptimierte Schicht über einem der Roh-Backends.

    Sämtliche MT5-Aufrufe laufen über EINEN dedizierten Worker-Thread: Die
    MT5-API ist nicht thread-sicher, und ein einzelner Thread vermeidet
    Lock-Contention, während die asyncio-Loop nie blockiert.
    """

    def __init__(self, cfg: Any) -> None:
        self.cfg = cfg
        self.api: Any = None
        self.backend: str = ""
        self.spec: SymbolSpec | None = None
        self.symbol: str = cfg.symbol
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="mt5")
        self._filling: int | None = None
        self._loop: asyncio.AbstractEventLoop | None = None

    # --- Low-Level ---------------------------------------------------------
    async def call(self, method: str, *args: Any, **kwargs: Any) -> Any:
        loop = self._loop or asyncio.get_running_loop()
        api = self.api
        if self.backend == "native":
            return await loop.run_in_executor(self._executor,
                                              lambda: to_ns(call_compat(api, method, args, kwargs)))
        fn = getattr(api, method)
        return await loop.run_in_executor(self._executor, lambda: to_ns(fn(*args, **kwargs)))

    async def _last_error(self) -> str:
        try:
            err = await self.call("last_error")
            return f"{err[0]} {err[1]}" if isinstance(err, list) and len(err) >= 2 else str(err)
        except Exception as exc:
            return f"unbekannt ({exc})"

    # --- Verbindung --------------------------------------------------------
    def _create_backend(self, name: str) -> Any:
        cfg = self.cfg
        if name == "native":
            return _load_native()
        if name == "mt5linux":
            return _load_mt5linux(cfg.mt5linux_host, cfg.mt5linux_port)
        if name == "socket":
            return SocketClientAPI(cfg.bridge_host, cfg.bridge_port, timeout=max(cfg.mt5_timeout_ms / 1000, 2.0))
        if name == "sim":
            return SimAPI(cfg.symbol)
        raise BridgeError(f"Unbekanntes Backend {name}")

    async def connect(self) -> None:
        self._loop = asyncio.get_running_loop()
        order = ["native", "mt5linux", "socket"] if self.cfg.mt5_backend == "auto" else [self.cfg.mt5_backend]
        errors: list[str] = []
        for name in order:
            try:
                api = await self._loop.run_in_executor(self._executor, self._create_backend, name)
            except BridgeError as exc:
                log.debug("Backend %s nicht verfügbar: %s", name, exc)
                errors.append(f"  • [bold]{name}[/bold]: {exc}")
                continue
            self.api, self.backend = api, name
            try:
                await self._initialize()
            except BridgeError as exc:
                errors.append(f"  • [bold]{name}[/bold]: {exc}")
                await self._safe_shutdown()
                self.api = None
                continue
            log.info("Backend aktiv: [bold cyan]%s[/bold cyan]", name)
            return
        raise BridgeError("Keine MT5-Verbindung möglich:\n" + "\n".join(errors) + "\n" + MT5_HELP)

    async def _initialize(self) -> None:
        cfg = self.cfg
        if self.backend != "socket":
            kwargs: dict[str, Any] = {"timeout": cfg.mt5_timeout_ms}
            if cfg.mt5_terminal_path:
                kwargs["path"] = cfg.mt5_terminal_path
            ok = await self.call("initialize", **kwargs)
            if not ok:
                raise BridgeError(f"initialize() fehlgeschlagen: {await self._last_error()}")

        # Nur einloggen, wenn ein ANDERES Konto aktiv ist: Jeder Login gilt in MT5
        # als Kontowechsel und schaltet "Algo-Handel" standardmäßig wieder AUS.
        if cfg.mt5_login:
            current = await self.call("account_info")
            if current is not None and int(getattr(current, "login", 0)) == int(cfg.mt5_login):
                log.debug("Konto %s bereits eingeloggt - kein erneuter Login", cfg.mt5_login)
            else:
                log.info("Logge Konto %s @ %s ein ...", cfg.mt5_login, cfg.mt5_server)
                ok = await self.call("login", cfg.mt5_login, password=cfg.mt5_password,
                                     server=cfg.mt5_server, timeout=cfg.mt5_timeout_ms)
                if not ok:
                    raise BridgeError(f"login() fehlgeschlagen: {await self._last_error()}")
                log.warning("Konto gewechselt - MT5 schaltet dabei ggf. 'Algo-Handel' aus. "
                            "Button prüfen und Bot neu starten, falls Orders abgelehnt werden.")

        term = await self.call("terminal_info")
        if term is None:
            raise BridgeError(f"terminal_info() leer: {await self._last_error()}")
        if not getattr(term, "connected", False):
            raise BridgeError("Terminal ist nicht mit dem Broker-Server verbunden (Internet / Login prüfen)")
        if not getattr(term, "trade_allowed", True):
            log.warning("[lvl.warning]'Algo Trading' ist im Terminal DEAKTIVIERT - "
                        "Button 'Algo Trading' in der MT5-Toolbar aktivieren![/lvl.warning]")

        acc = await self.call("account_info")
        if acc is None:
            raise BridgeError(f"account_info() leer - kein Konto eingeloggt? ({await self._last_error()})")
        mode = {0: "DEMO", 1: "CONTEST", 2: "REAL"}.get(acc.trade_mode, str(acc.trade_mode))
        log.info("Konto %s @ %s | %s | Hebel 1:%s | Balance %.2f %s",
                 acc.login, acc.server, mode, acc.leverage, acc.balance, acc.currency)
        if cfg.require_demo and acc.trade_mode != C.ACCOUNT_TRADE_MODE_DEMO:
            raise BridgeError(f"Konto ist {mode}, nicht DEMO - Start verweigert (REQUIRE_DEMO_ACCOUNT=true)")

    async def _safe_shutdown(self) -> None:
        if self.api is None:
            return
        try:
            await self.call("shutdown")
        except Exception:
            pass
        if isinstance(self.api, SocketClientAPI):
            self.api.close()

    async def close(self) -> None:
        await self._safe_shutdown()
        self._executor.shutdown(wait=False, cancel_futures=True)

    # --- Symbol ------------------------------------------------------------
    async def prepare_symbol(self) -> SymbolSpec:
        """Aktiviert das Symbol im Market Watch, löst Broker-Suffixe auf und
        prüft, dass Ticks geliefert werden."""
        wanted = self.cfg.symbol
        info = await self.call("symbol_info", wanted)
        if info is None:
            candidates = await self.call("symbols_get", f"*{wanted}*") or []
            if not candidates and wanted.upper() == "XAUUSD":
                candidates = await self.call("symbols_get", "*GOLD*") or []
            if not candidates:
                raise BridgeError(f"Symbol {wanted} existiert bei diesem Broker nicht")
            info = sorted(candidates, key=lambda s: len(s.name))[0]
            log.warning("Symbol %s nicht gefunden - verwende Broker-Symbol [bold]%s[/bold]", wanted, info.name)
        self.symbol = info.name

        if not info.visible:
            log.info("Aktiviere %s im Market Watch ...", self.symbol)
            if not await self.call("symbol_select", self.symbol, True):
                raise BridgeError(f"symbol_select({self.symbol}) fehlgeschlagen: {await self._last_error()}")
            info = await self.call("symbol_info", self.symbol)

        if info.trade_mode == C.SYMBOL_TRADE_MODE_DISABLED:
            raise BridgeError(f"Handel für {self.symbol} ist beim Broker deaktiviert")
        if info.trade_mode == C.SYMBOL_TRADE_MODE_CLOSEONLY:
            raise BridgeError(f"{self.symbol} ist nur im Close-Only-Modus handelbar")

        # Tick-Validierung: bis zu 5 s auf einen gültigen Tick warten
        deadline = time.monotonic() + 5.0
        tick = None
        while time.monotonic() < deadline:
            tick = await self.call("symbol_info_tick", self.symbol)
            if tick is not None and tick.bid > 0 and tick.ask > 0:
                break
            await asyncio.sleep(0.1)
        else:
            raise BridgeError(f"{self.symbol} liefert keine Ticks (Markt geschlossen oder Symbol nicht abonniert)")
        age = time.time() - tick.time
        if age > 120:
            log.warning("Letzter Tick ist %.0fs alt (Server-Zeitzone oder Markt geschlossen?)", age)

        self.spec = SymbolSpec(
            name=info.name, digits=int(info.digits), point=float(info.point),
            stops_level=int(info.trade_stops_level), freeze_level=int(getattr(info, "trade_freeze_level", 0)),
            filling_mode=int(info.filling_mode), volume_min=float(info.volume_min),
            volume_max=float(info.volume_max), volume_step=float(info.volume_step),
            contract_size=float(info.trade_contract_size), trade_mode=int(info.trade_mode))
        self._filling = self._pick_filling(self.spec.filling_mode)
        log.info("Symbol %s OK | digits=%d point=%s stops_level=%d | Bid %.*f / Ask %.*f",
                 self.symbol, self.spec.digits, self.spec.point, self.spec.stops_level,
                 self.spec.digits, tick.bid, self.spec.digits, tick.ask)
        return self.spec

    @staticmethod
    def _pick_filling(mode: int) -> int:
        if mode & C.SYMBOL_FILLING_FOK:
            return C.ORDER_FILLING_FOK
        if mode & C.SYMBOL_FILLING_IOC:
            return C.ORDER_FILLING_IOC
        return C.ORDER_FILLING_RETURN

    # --- Daten -------------------------------------------------------------
    async def tick(self) -> Any:
        return await self.call("symbol_info_tick", self.symbol)

    async def rates_m1(self, count: int = 120) -> list:
        """Letzte M1-Kerzen als Listen [time, open, high, low, close, tick_volume, spread, real_volume],
        alt -> neu (letzte = laufende Minute). Leere Liste, wenn nicht verfügbar."""
        try:
            rows = await self.call("copy_rates_from_pos", self.symbol, C.TIMEFRAME_M1, 0, count)
        except Exception as exc:
            log.warning("M1-Historie nicht verfügbar (%s) - Indikatoren wärmen sich live auf", exc)
            return []
        out = []
        for r in rows or []:
            if isinstance(r, dict):
                r = [r.get(k) for k in ("time", "open", "high", "low", "close", "tick_volume", "spread",
                                        "real_volume")]
            elif not isinstance(r, list):
                r = list(vars(r).values()) if hasattr(r, "__dict__") else list(r)
            out.append(r)
        return out

    async def account(self) -> Any:
        return await self.call("account_info")

    async def terminal(self) -> Any:
        return await self.call("terminal_info")

    async def positions(self, magic_only: bool = False) -> list:
        res = await self.call("positions_get", symbol=self.symbol)
        if res is None:
            return []
        if magic_only:
            return [p for p in res if p.magic == self.cfg.magic_number]
        return list(res)

    async def position_result(self, ticket: int) -> dict | None:
        """Summiert alle Deals einer geschlossenen Position (Gewinn inkl. Kosten)."""
        deals = await self.call("history_deals_get", position=ticket)
        if not deals:
            return None
        outs = [d for d in deals if d.entry != C.DEAL_ENTRY_IN]
        if not outs:
            return None
        total = sum(d.profit + d.commission + d.swap + getattr(d, "fee", 0.0) for d in deals)
        last = max(outs, key=lambda d: d.time_msc)
        return {"profit": total, "exit_price": last.price, "exit_time_msc": last.time_msc,
                "comment": last.comment}

    # --- Order-Helfer --------------------------------------------------------
    def norm_price(self, price: float) -> float:
        assert self.spec is not None
        return round(price, self.spec.digits)

    def norm_volume(self, volume: float) -> float:
        assert self.spec is not None
        s = self.spec
        steps = math.floor(volume / s.volume_step + 1e-9)
        vol = max(s.volume_min, min(s.volume_max, steps * s.volume_step))
        decimals = max(0, -int(math.floor(math.log10(s.volume_step)))) if s.volume_step < 1 else 0
        return round(vol, decimals)

    async def max_volume(self, side: str, price: float, usage: float, acc: Any = None) -> float:
        """Größtmögliche Lot-Größe für `usage` (z. B. 0.9) der freien Margin.
        Nutzt order_calc_margin() des Brokers (berücksichtigt Hebel und
        Kontowährung); Fallback: Kontraktgröße * Preis / Hebel."""
        assert self.spec is not None
        acc = acc or await self.account()
        if acc is None:
            return self.spec.volume_min
        order_type = C.ORDER_TYPE_BUY if side == "BUY" else C.ORDER_TYPE_SELL
        margin_1lot = None
        try:
            margin_1lot = await self.call("order_calc_margin", order_type, self.symbol, 1.0, price)
        except Exception as exc:
            log.debug("order_calc_margin nicht verfügbar: %s", exc)
        if not margin_1lot:
            margin_1lot = self.spec.contract_size * price / max(int(getattr(acc, "leverage", 100) or 100), 1)
        return self.norm_volume(float(acc.margin_free) * usage / float(margin_1lot))

    async def value_per_price_unit(self, price: float) -> float:
        """Gewinn/Verlust in Kontowährung für 1.0 Lot bei 1.00 Preisbewegung
        (berücksichtigt Umrechnung USD -> EUR). Fallback: Kontraktgröße."""
        assert self.spec is not None
        try:
            v = await self.call("order_calc_profit", C.ORDER_TYPE_BUY, self.symbol, 1.0, price, price + 1.0)
            if v:
                return abs(float(v))
        except Exception as exc:
            log.debug("order_calc_profit nicht verfügbar: %s", exc)
        return self.spec.contract_size

    def min_stop_distance(self, spread: float) -> float:
        """Mindestabstand Einstieg->SL, damit der Broker die Stops akzeptiert.
        SL wird gegen die Gegenseite (Bid für BUY, Ask für SELL) geprüft,
        daher muss der Spread mit einkalkuliert werden."""
        assert self.spec is not None
        return spread + (self.spec.stops_level + 2) * self.spec.point

    def bracket_prices(self, side: str, bid: float, ask: float, sl_dist: float, tp_dist: float
                       ) -> tuple[float, float, float]:
        min_d = self.min_stop_distance(ask - bid)
        sl_dist = max(sl_dist, min_d)
        tp_dist = max(tp_dist, (self.spec.stops_level + 2) * self.spec.point)  # type: ignore[union-attr]
        if side == "BUY":
            return self.norm_price(ask), self.norm_price(ask - sl_dist), self.norm_price(ask + tp_dist)
        return self.norm_price(bid), self.norm_price(bid + sl_dist), self.norm_price(bid - tp_dist)

    async def open_bracket(self, side: str, bid: float, ask: float, sl_dist: float, tp_dist: float,
                           max_attempts: int = 2, volume: float | None = None) -> OrderOutcome:
        """Market-Order MIT SL & TP im selben Request (synchrone Bracket-Order).

        Bei Requote / Preisänderung wird genau einmal mit frischem Tick
        wiederholt. Ohne gültige SL/TP wird NIE gesendet."""
        assert self.spec is not None
        cfg = self.cfg
        volume = self.norm_volume(volume if volume else cfg.lot_size)
        filling = self._filling if self._filling is not None else C.ORDER_FILLING_FOK
        tried_fillings = {filling}
        outcome = OrderOutcome(False, 0, "nicht gesendet", side)
        attempt = 0
        while attempt < max_attempts:
            attempt += 1
            price, sl, tp = self.bracket_prices(side, bid, ask, sl_dist, tp_dist)
            if sl <= 0 or tp <= 0:
                return OrderOutcome(False, -1, "SL/TP ungültig - Order blockiert", side)
            request = {
                "action": C.TRADE_ACTION_DEAL,
                "symbol": self.symbol,
                "volume": volume,
                "type": C.ORDER_TYPE_BUY if side == "BUY" else C.ORDER_TYPE_SELL,
                "price": price,
                "sl": sl,
                "tp": tp,
                "deviation": int(cfg.deviation_points),
                "magic": int(cfg.magic_number),
                "comment": cfg.order_comment,
                "type_time": C.ORDER_TIME_GTC,
                "type_filling": filling,
            }
            t0 = time.perf_counter_ns()
            res = await self.call("order_send", request)
            send_ms = (time.perf_counter_ns() - t0) / 1e6
            if res is None:
                outcome = OrderOutcome(False, -1, f"order_send() = None: {await self._last_error()}", side,
                                       send_ms=send_ms, attempts=attempt)
                break
            outcome = OrderOutcome(res.retcode in OK_RETCODES, int(res.retcode), str(res.comment), side,
                                   ticket=int(res.order), price=float(res.price or price),
                                   volume=float(res.volume or volume), sl=sl, tp=tp,
                                   send_ms=send_ms, attempts=attempt)
            if outcome.ok:
                break
            if res.retcode == C.TRADE_RETCODE_INVALID_FILL:
                alt = next((f for f in (C.ORDER_FILLING_IOC, C.ORDER_FILLING_FOK, C.ORDER_FILLING_RETURN)
                            if f not in tried_fillings), None)
                if alt is None:
                    break
                log.warning("Filling-Mode %d abgelehnt - versuche %d", filling, alt)
                filling = self._filling = alt
                tried_fillings.add(alt)
                attempt -= 1  # Filling-Wechsel zählt nicht als Preis-Retry
                continue
            if res.retcode in RETRY_PRICE_RETCODES and attempt < max_attempts:
                fresh = await self.tick()
                if fresh is None:
                    break
                bid, ask = fresh.bid, fresh.ask
                continue
            break
        return outcome

    async def fallback_stops(self, pos: Any, sl_dist: float, tp_dist: float) -> tuple[float, float]:
        """Ersatz-SL/TP für eine Position ohne Schutz: Abstand ab Einstieg, aber immer
        mit Broker-Mindestabstand zum aktuellen Kurs (sonst lehnt MT5 die Stops ab).
        (0, 0), wenn kein Kurs verfügbar ist."""
        assert self.spec is not None
        try:
            tick = await self.tick()
        except BridgeError:
            tick = None
        if tick is None or not tick.bid > 0 or not tick.ask > 0 or sl_dist <= 0 or tp_dist <= 0:
            return 0.0, 0.0
        gap = self.min_stop_distance(tick.ask - tick.bid)
        if pos.type == C.POSITION_TYPE_BUY:
            sl = min(pos.price_open - sl_dist, tick.bid - gap)
            tp = max(pos.price_open + tp_dist, tick.bid + gap)
        else:
            sl = max(pos.price_open + sl_dist, tick.ask + gap)
            tp = min(pos.price_open - tp_dist, tick.ask - gap)
        sl, tp = self.norm_price(sl), self.norm_price(tp)
        return (sl if sl > 0 else 0.0), (tp if tp > 0 else 0.0)

    async def ensure_protected(self, ticket: int, side: str, sl: float, tp: float,
                               sl_dist: float = 0.0, tp_dist: float = 0.0) -> bool:
        """Sicherheitsnetz: prüft, dass die Position SL UND TP trägt.
        Fehlen sie, werden sie nachgesetzt (sl/tp, sonst Ersatz aus sl_dist/tp_dist);
        gibt es keinen gültigen Wert oder scheitert das Setzen, wird sofort geschlossen."""
        pos = None
        for _ in range(10):
            found = await self.call("positions_get", ticket=ticket)
            if found:
                pos = found[0]
                break
            # Netting-Konten / abweichende Ticket-IDs: über Magic suchen
            mine = await self.positions(magic_only=True)
            if mine:
                pos = max(mine, key=lambda p: p.time_msc)
                break
            await asyncio.sleep(0.02)
        if pos is None:
            # Position bereits durch SL/TP geschlossen oder nie eröffnet - nichts ungeschützt offen
            return True
        if pos.sl > 0 and pos.tp > 0:
            return True
        log.error("Position #%d OHNE SL/TP entdeckt - setze Schutz nach ...", pos.ticket)
        new_sl = sl if sl and sl > 0 else pos.sl
        new_tp = tp if tp and tp > 0 else pos.tp
        if (not new_sl > 0 or not new_tp > 0) and sl_dist > 0 and tp_dist > 0:
            fb_sl, fb_tp = await self.fallback_stops(pos, sl_dist, tp_dist)
            new_sl = new_sl if new_sl > 0 else fb_sl
            new_tp = new_tp if new_tp > 0 else fb_tp
        # "SL/TP auf 0 setzen" ist KEIN Schutz - nur echte Werte zählen als Erfolg
        if new_sl > 0 and new_tp > 0 and \
                await self.modify_sltp(pos.ticket, new_sl, new_tp) == C.TRADE_RETCODE_DONE:
            digits = self.spec.digits if self.spec else 2
            log.warning("Schutz für #%d gesetzt: SL %.*f / TP %.*f", pos.ticket, digits, new_sl, digits, new_tp)
            return True
        log.critical("SL/TP konnten nicht gesetzt werden - schließe Position #%d SOFORT", pos.ticket)
        await self.close_position(pos)
        return False

    async def modify_sltp(self, ticket: int, sl: float, tp: float) -> int:
        """Setzt SL/TP einer Position. Rückgabe: Retcode (TRADE_RETCODE_DONE bei Erfolg)."""
        request = {"action": C.TRADE_ACTION_SLTP, "symbol": self.symbol, "position": int(ticket),
                   "sl": self.norm_price(sl), "tp": self.norm_price(tp), "magic": int(self.cfg.magic_number)}
        res = await self.call("order_send", request)
        if res is None:
            log.error("SL/TP-Änderung #%d fehlgeschlagen: %s", ticket, await self._last_error())
            return -1
        if res.retcode in OK_RETCODES or res.retcode == C.TRADE_RETCODE_NO_CHANGES:
            return C.TRADE_RETCODE_DONE
        if res.retcode == C.TRADE_RETCODE_POSITION_CLOSED:
            log.debug("SL/TP-Änderung #%d: Position bereits geschlossen", ticket)
        else:
            log.warning("SL/TP-Änderung #%d abgelehnt: %s %s", ticket, res.retcode, res.comment)
        return int(res.retcode)

    async def close_position(self, pos: Any) -> bool:
        tick = await self.tick()
        if tick is None:
            log.error("Kein Tick - Position #%d kann nicht geschlossen werden", pos.ticket)
            return False
        is_buy = pos.type == C.POSITION_TYPE_BUY
        filling = self._filling if self._filling is not None else C.ORDER_FILLING_FOK
        for fill in dict.fromkeys([filling, C.ORDER_FILLING_IOC, C.ORDER_FILLING_FOK, C.ORDER_FILLING_RETURN]):
            request = {
                "action": C.TRADE_ACTION_DEAL, "symbol": self.symbol, "volume": float(pos.volume),
                "type": C.ORDER_TYPE_SELL if is_buy else C.ORDER_TYPE_BUY, "position": int(pos.ticket),
                "price": self.norm_price(tick.bid if is_buy else tick.ask),
                "deviation": int(self.cfg.deviation_points) * 3, "magic": int(self.cfg.magic_number),
                "comment": "close", "type_time": C.ORDER_TIME_GTC, "type_filling": fill,
            }
            res = await self.call("order_send", request)
            if res is not None and res.retcode in OK_RETCODES:
                log.info("Position #%d geschlossen @ %.*f", pos.ticket, self.spec.digits if self.spec else 2, res.price)
                return True
            if res is None or res.retcode != C.TRADE_RETCODE_INVALID_FILL:
                log.error("Schließen #%d fehlgeschlagen: %s", pos.ticket,
                          f"{res.retcode} {res.comment}" if res is not None else await self._last_error())
                return False
        return False


MT5_HELP = """
[bold yellow]So bekommst du die Verbindung zum Laufen (macOS):[/bold yellow]
  1. MetaTrader 5 starten (Wine/CrossOver bzw. offizielle Mac-App) und im DEMO-Konto einloggen.
  2. In MT5: Extras → Optionen → Expert Advisors → 'Algorithmischen Handel erlauben' aktivieren
     und in der Toolbar den Button [bold]Algo Trading[/bold] einschalten (grün).
  3. Windows-Python in DIESELBE Wine-Flasche installieren und darin:
        wine python -m pip install MetaTrader5
        wine python mt5_bridge.py serve --port 18813
  4. In der .env:  MT5_BACKEND=socket  (oder auto) und erneut  python main.py  starten.
  Alternativ: pip install mt5linux  (Server im Wine-Python, MT5_BACKEND=mt5linux).
  Ohne MT5 testen:  MT5_BACKEND=sim python main.py
"""


# =============================================================================
#  CLI: Brücken-Server
# =============================================================================
def _cli() -> None:
    parser = argparse.ArgumentParser(description="MT5 JSON/TCP-Brücke (im Wine/Windows-Python starten)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("serve", help="Brücken-Server starten")
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--port", type=int, default=18813)
    s.add_argument("--path", default="", help="Pfad zu terminal64.exe (optional)")
    s.add_argument("--login", type=int, default=None)
    s.add_argument("--password", default="")
    s.add_argument("--server", default="")
    args = parser.parse_args()
    if args.cmd == "serve":
        try:
            serve(args.host, args.port, args.path, args.login, args.password, args.server)
        except BridgeError as exc:
            print(f"[bridge] FEHLER: {exc}", flush=True)
            sys.exit(1)


if __name__ == "__main__":
    _cli()
