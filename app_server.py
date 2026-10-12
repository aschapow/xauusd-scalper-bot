from __future__ import annotations

# app_server.py - Lokaler Web-Server der Desktop-App "Gold Scalper".
#
#     python app_server.py                    # Server starten + App-Fenster öffnen
#     python app_server.py --no-browser       # nur Server (z. B. Autostart beim Anmelden)
#     python app_server.py --port 8765 --host 127.0.0.1
#
# * Bindet ausschließlich an 127.0.0.1 (Standard-Port 8765).
# * Liefert die Oberfläche aus web/, eine REST-API und einen WebSocket
#   mit Live-Daten (Snapshot 4x/s, Chart 1x/s, Log-Zeilen, Ereignisse).
# * Schutz: zufälliges Token pro Serverstart (POST-Header X-Token bzw.
#   /ws?token=...), Host-Header-Prüfung gegen DNS-Rebinding, Origin-Prüfung.
# * Läuft weiter, wenn das Fenster geschlossen wird; Ende über die Oberfläche
#   (F12 "App beenden"), SIGTERM oder Strg+C. Läuft bereits eine Instanz, wird
#   nur deren Fenster geöffnet.

import argparse
import asyncio
import json
import logging
import mimetypes
import os
import re
import secrets
import signal
import socket
import sys
import time
import urllib.request
from collections import deque
from datetime import datetime
from pathlib import Path
from typing import Any, Deque, Dict, Optional, Set

from aiohttp import WSCloseCode, WSMsgType, web

import macos
import settings as settings_mod
from bot_runtime import BotRuntime, dumps
from logger import setup_logging

BASE_DIR = Path(__file__).resolve().parent
WEB_DIR = BASE_DIR / "web"
APP_ID = "gold-scalper"
DEFAULT_PORT = 8765
STATE_INTERVAL = 0.25        # 4 Hz
CHART_EVERY = 4              # jede 4. Runde = 1 Hz
WS_QUEUE_MAX = 2000          # Log-/Ereignis-Nachrichten pro Client, darüber gilt er als hängend
WS_SEND_TIMEOUT = 10.0

log = logging.getLogger("server")

for _ext, _type in ((".js", "text/javascript"), (".mjs", "text/javascript"), (".css", "text/css"),
                    (".svg", "image/svg+xml"), (".woff2", "font/woff2"), (".woff", "font/woff"),
                    (".ttf", "font/ttf"), (".json", "application/json"), (".png", "image/png"),
                    (".ico", "image/x-icon"), (".wav", "audio/wav"), (".mp3", "audio/mpeg")):
    mimetypes.add_type(_type, _ext)

FALLBACK_HTML = """<!doctype html>
<html lang="de"><head><meta charset="utf-8"><title>Gold Scalper</title>
<script>window.__TOKEN__ = "__TOKEN__";</script>
<style>body{background:#000;color:#f5f5f5;font-family:-apple-system,Helvetica,sans-serif;padding:40px}
a{color:#16c784}</style></head>
<body><h1>Gold Scalper</h1><p>Die Oberfläche (web/index.html) fehlt.</p>
<p>Der Server läuft: <a href="/api/state">/api/state</a></p></body></html>
"""


def inject_token(html: str, token: str) -> str:
    """Ersetzt den ERSTEN in Anführungszeichen stehenden Platzhalter "__TOKEN__"
    durch das Token (window.__TOKEN__ selbst bleibt unangetastet). Fehlt der
    Platzhalter, wird ein <script> in den <head> eingefügt."""
    best = None
    for quote in ('"', "'", "`"):
        needle = f"{quote}__TOKEN__{quote}"
        idx = html.find(needle)
        if idx >= 0 and (best is None or idx < best[0]):
            best = (idx, needle, f"{quote}{token}{quote}")
    if best is not None:
        idx, needle, value = best
        return html[:idx] + value + html[idx + len(needle):]
    snippet = f'<script>window.__TOKEN__ = "{token}";</script>'
    match = re.search(r"</head\s*>", html, re.IGNORECASE)
    if match:
        return html[:match.start()] + snippet + html[match.start():]
    return snippet + html


class BadRequest(Exception):
    pass


# =============================================================================
#  WebSocket-Client mit eigener Sende-Task (blockiert nie den Broadcaster)
# =============================================================================
class WsClient:
    def __init__(self, ws: web.WebSocketResponse, request: web.Request) -> None:
        self.ws = ws
        self.transport = request.transport
        self.peer = request.remote or "?"
        self.queue: Deque[str] = deque()
        self.state_msg: Optional[str] = None
        self.chart_msg: Optional[str] = None
        self.wake = asyncio.Event()
        self.closed = False
        self.task: Optional[asyncio.Task] = None

    def push(self, msg: str) -> None:
        """Geordnete Nachricht (hello/log/event/pong)."""
        if self.closed:
            return
        if len(self.queue) >= WS_QUEUE_MAX:
            self.kill("Warteschlange voll")
            return
        self.queue.append(msg)
        self.wake.set()

    def offer_state(self, msg: str) -> None:
        """Nur der jeweils neueste Snapshot zählt (ältere werden verworfen)."""
        if not self.closed:
            self.state_msg = msg
            self.wake.set()

    def offer_chart(self, msg: str) -> None:
        if not self.closed:
            self.chart_msg = msg
            self.wake.set()

    async def sender(self) -> None:
        try:
            while not self.closed:
                await self.wake.wait()
                self.wake.clear()
                while self.queue and not self.closed:
                    await self._send(self.queue.popleft())
                if self.state_msg is not None and not self.closed:
                    msg, self.state_msg = self.state_msg, None
                    await self._send(msg)
                if self.chart_msg is not None and not self.closed:
                    msg, self.chart_msg = self.chart_msg, None
                    await self._send(msg)
        except asyncio.CancelledError:
            raise
        except asyncio.TimeoutError:
            self.kill("Senden blockiert")
        except Exception:
            self.kill("Verbindung verloren")

    async def _send(self, msg: str) -> None:
        if self.ws.closed:
            raise ConnectionResetError("geschlossen")
        await asyncio.wait_for(self.ws.send_str(msg), WS_SEND_TIMEOUT)

    def kill(self, reason: str) -> None:
        if self.closed:
            return
        self.closed = True
        self.wake.set()
        log.debug("WebSocket %s wird getrennt: %s", self.peer, reason)
        asyncio.ensure_future(self._force_close())

    async def _force_close(self) -> None:
        try:
            await asyncio.wait_for(self.ws.close(code=WSCloseCode.TRY_AGAIN_LATER, message=b"zu langsam"), 2.0)
        except Exception:
            pass
        transport = self.transport
        if transport is not None and not transport.is_closing():
            transport.abort()

    async def close(self, code: int = WSCloseCode.GOING_AWAY, message: bytes = b"Server beendet") -> None:
        self.closed = True
        self.wake.set()
        try:
            await asyncio.wait_for(self.ws.close(code=code, message=message), 2.0)
        except Exception:
            transport = self.transport
            if transport is not None and not transport.is_closing():
                transport.abort()


# =============================================================================
#  Server
# =============================================================================
class AppServer:
    def __init__(self, runtime: BotRuntime, host: str, port: int) -> None:
        self.runtime = runtime
        self.host = host
        self.port = port
        self.token = secrets.token_urlsafe(24)
        names = ["127.0.0.1", "localhost"] + (["[::1]"] if host == "::1" else [])
        self.allowed_hosts = {f"{n}:{port}" for n in names}
        self.allowed_origins = {f"http://{h}" for h in self.allowed_hosts}
        self.clients: Set[WsClient] = set()
        self.quit_event = asyncio.Event()
        self.stopping = False        # True, sobald das Beenden läuft (für /api/health + Starter)
        self._broadcast_task: Optional[asyncio.Task] = None

    # --- Aufbau -----------------------------------------------------------------
    def build_app(self) -> web.Application:
        app = web.Application(middlewares=[self._guard], client_max_size=256 * 1024)
        app.on_response_prepare.append(self._add_headers)
        r = app.router
        r.add_get("/", self.index)
        r.add_get("/index.html", self.index)
        r.add_get("/favicon.ico", self.favicon)
        r.add_get("/static/{path:.+}", self.static_file)
        r.add_get("/api/health", self.api_health)
        r.add_get("/api/state", self.api_state)
        r.add_get("/api/history", self.api_history)
        r.add_get("/api/logs", self.api_logs)
        r.add_get("/api/settings", self.api_settings_get)
        r.add_get("/api/trades.csv", self.api_trades_csv)
        r.add_post("/api/bot/start", self.api_start)
        r.add_post("/api/bot/risk", self.api_risk)
        r.add_post("/api/bot/stop", self.api_stop)
        r.add_post("/api/bot/pause", self.api_pause)
        r.add_post("/api/bot/panic", self.api_panic)
        r.add_post("/api/trade", self.api_trade)
        r.add_post("/api/settings", self.api_settings_post)
        r.add_post("/api/notice/ack", self.api_notice_ack)
        r.add_post("/api/learning/reset", self.api_learning_reset)
        r.add_post("/api/ai/analyze", self.api_ai_analyze)
        r.add_get("/api/ai/report", self.api_ai_report)
        r.add_post("/api/server/quit", self.api_quit)
        r.add_get("/ws", self.ws_handler)
        return app

    # --- Sicherheit ----------------------------------------------------------------
    def _token_ok(self, value: Optional[str]) -> bool:
        if not value:
            return False
        return secrets.compare_digest(str(value).encode("utf-8"), self.token.encode("utf-8"))

    @staticmethod
    def _deny(message: str) -> web.Response:
        return web.Response(text=dumps({"ok": False, "error": message}), status=403,
                            content_type="application/json")

    @web.middleware
    async def _guard(self, request: web.Request, handler: Any) -> web.StreamResponse:
        host = (request.headers.get("Host") or "").strip().lower()
        if host not in self.allowed_hosts:
            return self._deny("Zugriff verweigert (ungültiger Host).")
        is_ws = request.path == "/ws"
        if request.method not in ("GET", "HEAD", "OPTIONS") or is_ws:
            origin = request.headers.get("Origin")
            if origin is not None and origin.strip().lower() not in self.allowed_origins:
                return self._deny("Zugriff verweigert (fremde Herkunft).")
        if request.method == "POST" and not self._token_ok(request.headers.get("X-Token")):
            return self._deny("Zugriff verweigert (Token fehlt oder ist falsch) – bitte die Seite neu laden.")
        try:
            return await handler(request)
        except web.HTTPException:
            raise
        except BadRequest as exc:
            return web.Response(text=dumps({"ok": False, "error": str(exc)}), status=400,
                                content_type="application/json")
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.exception("Fehler bei %s %s", request.method, request.path)
            return web.Response(text=dumps({"ok": False, "error": f"Interner Fehler: {exc}"}), status=500,
                                content_type="application/json")

    @staticmethod
    async def _add_headers(request: web.Request, response: web.StreamResponse) -> None:
        h = response.headers
        h.setdefault("X-Content-Type-Options", "nosniff")
        h.setdefault("X-Frame-Options", "DENY")
        h.setdefault("Referrer-Policy", "no-referrer")
        if request.path.startswith("/api/"):
            h.setdefault("Cache-Control", "no-store")
        elif request.path.startswith("/static/"):
            h.setdefault("Cache-Control", "no-cache")

    # --- Statische Dateien ------------------------------------------------------------
    async def index(self, request: web.Request) -> web.Response:
        try:
            html = (WEB_DIR / "index.html").read_text(encoding="utf-8")
        except OSError:
            html = FALLBACK_HTML
        return web.Response(text=inject_token(html, self.token), content_type="text/html", charset="utf-8",
                            headers={"Cache-Control": "no-store"})

    async def favicon(self, request: web.Request) -> web.StreamResponse:
        for name in ("favicon.ico", "favicon.svg"):
            path = WEB_DIR / name
            if path.is_file():
                return web.FileResponse(path, headers={"Cache-Control": "no-cache"})
        raise web.HTTPNotFound()

    async def static_file(self, request: web.Request) -> web.StreamResponse:
        rel = request.match_info.get("path", "")
        if not rel or any(part.startswith(".") for part in rel.replace("\\", "/").split("/")):
            raise web.HTTPNotFound()
        root = WEB_DIR.resolve()
        try:
            target = (root / rel).resolve()
            target.relative_to(root)
        except (ValueError, OSError):
            raise web.HTTPNotFound() from None
        if not target.is_file():
            raise web.HTTPNotFound()
        return web.FileResponse(target)

    # --- REST: lesen -----------------------------------------------------------------------
    @staticmethod
    def _json(data: Any, status: int = 200) -> web.Response:
        return web.Response(text=dumps(data), status=status, content_type="application/json")

    def _reply(self, result: Dict[str, Any]) -> web.Response:
        ok = bool(result.get("ok"))
        if not ok and not result.get("error"):
            result["error"] = result.get("message") or "Unbekannter Fehler"
        return self._json(result, 200 if ok else 400)

    async def api_health(self, request: web.Request) -> web.Response:
        return self._json({"ok": True, "app": APP_ID, "stopping": self.stopping})

    async def api_state(self, request: web.Request) -> web.Response:
        return self._json(self.runtime.snapshot())

    async def api_history(self, request: web.Request) -> web.Response:
        return self._json(self.runtime.history())

    async def api_logs(self, request: web.Request) -> web.Response:
        return self._json(self.runtime.logs())

    async def api_settings_get(self, request: web.Request) -> web.Response:
        return self._json({"schema": self.runtime.schema(), "settings": self.runtime.public_settings(),
                           "groups": settings_mod.GROUPS})

    async def api_trades_csv(self, request: web.Request) -> web.Response:
        name = f"gold-scalper-trades-{datetime.now():%Y%m%d-%H%M}.csv"
        return web.Response(body=self.runtime.trades_csv().encode("utf-8"), content_type="text/csv",
                            charset="utf-8",
                            headers={"Content-Disposition": f'attachment; filename="{name}"',
                                     "Cache-Control": "no-store"})

    # --- REST: steuern --------------------------------------------------------------------------
    @staticmethod
    async def _body(request: web.Request) -> Dict[str, Any]:
        raw = await request.read()
        if not raw or not raw.strip():
            return {}
        try:
            data = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise BadRequest("Ungültige Anfrage: JSON erwartet.") from None
        if not isinstance(data, dict):
            raise BadRequest("Ungültige Anfrage: JSON-Objekt erwartet.")
        return data

    async def api_start(self, request: web.Request) -> web.Response:
        """POST /api/bot/start {"risk_pct": 0,1-100 (optional)} - Einsatz je Trade dieser Sitzung."""
        body = await self._body(request)
        return self._reply(await self.runtime.start(body.get("risk_pct") if isinstance(body, dict) else None))

    async def api_risk(self, request: web.Request) -> web.Response:
        """POST /api/bot/risk {"pct": 0,1-100} - Einsatz je Trade live ändern (gilt ab dem nächsten Trade;
        Prüfung und deutsche Fehlermeldung in BotRuntime.set_session_risk, nach Stop wieder 1 %)."""
        body = await self._body(request)
        return self._reply(self.runtime.set_session_risk(body.get("pct") if isinstance(body, dict) else None))

    async def api_stop(self, request: web.Request) -> web.Response:
        await self._body(request)
        return self._reply(await self.runtime.stop())

    async def api_pause(self, request: web.Request) -> web.Response:
        body = await self._body(request)
        if "paused" not in body:
            paused = not self.runtime.snapshot().get("paused", False)
        else:
            value = body.get("paused")
            if isinstance(value, str):
                value = value.strip().lower() in ("1", "true", "ja", "yes", "on")
            paused = bool(value)
        return self._reply(self.runtime.set_paused(paused))

    async def api_panic(self, request: web.Request) -> web.Response:
        await self._body(request)
        return self._reply(await self.runtime.panic())

    async def api_trade(self, request: web.Request) -> web.Response:
        body = await self._body(request)
        return self._reply(await self.runtime.manual_trade(str(body.get("side", ""))))

    async def api_settings_post(self, request: web.Request) -> web.Response:
        body = await self._body(request)
        return self._reply(await self.runtime.apply_settings(body))

    async def api_notice_ack(self, request: web.Request) -> web.Response:
        await self._body(request)
        return self._reply(await self.runtime.ack_notice())

    async def api_learning_reset(self, request: web.Request) -> web.Response:
        await self._body(request)
        return self._reply(await self.runtime.learning_reset())

    async def api_ai_analyze(self, request: web.Request) -> web.Response:
        await self._body(request)
        return self._reply(await self.runtime.ai_analyze("manual"))

    async def api_ai_report(self, request: web.Request) -> web.Response:
        # nur mit Token (Statistiken bleiben auf diesem Mac)
        if not self._token_ok(request.headers.get("X-Token") or request.query.get("token")):
            return self._deny("Zugriff verweigert (Token fehlt oder ist falsch) – bitte die Seite neu laden.")
        info = self.runtime._ai_info() or {}
        return self._reply({"ok": True, "report": info.get("last")})

    async def api_quit(self, request: web.Request) -> web.Response:
        await self._body(request)
        log.info("Beenden über die Oberfläche angefordert")
        asyncio.get_running_loop().call_later(0.3, self.quit_event.set)
        return self._reply({"ok": True, "message": "Gold Scalper wird beendet …"})

    # --- WebSocket ------------------------------------------------------------------------------
    async def ws_handler(self, request: web.Request) -> web.StreamResponse:
        if not self._token_ok(request.query.get("token")):
            return self._deny("Zugriff verweigert (Token fehlt oder ist falsch) – bitte die Seite neu laden.")
        ws = web.WebSocketResponse(heartbeat=20.0, max_msg_size=64 * 1024)
        await ws.prepare(request)
        client = WsClient(ws, request)
        hello = {"snapshot": self.runtime.snapshot(), "history": self.runtime.history(),
                 "logs": self.runtime.logs(200), "schema": self.runtime.schema(),
                 "settings": self.runtime.public_settings(), "groups": settings_mod.GROUPS}
        client.push(dumps({"type": "hello", "data": hello}))
        self.clients.add(client)
        client.task = asyncio.ensure_future(client.sender())
        try:
            async for msg in ws:
                if msg.type == WSMsgType.TEXT:
                    try:
                        data = json.loads(msg.data)
                    except ValueError:
                        continue
                    if isinstance(data, dict) and data.get("type") == "ping":
                        client.push(dumps({"type": "pong", "data": {"t": data.get("t")}}))
                elif msg.type in (WSMsgType.ERROR, WSMsgType.CLOSE, WSMsgType.CLOSING):
                    break
        except asyncio.CancelledError:
            raise
        except Exception:
            pass
        finally:
            self.clients.discard(client)
            client.closed = True
            client.wake.set()
            if client.task is not None:
                client.task.cancel()
                await asyncio.gather(client.task, return_exceptions=True)
        return ws

    def on_runtime_message(self, mtype: str, data: Dict[str, Any]) -> None:
        """Listener der BotRuntime (log/event) -> alle Clients (nicht blockierend)."""
        if not self.clients:
            return
        try:
            msg = dumps({"type": mtype, "data": data})
        except Exception:
            return
        for client in list(self.clients):
            client.push(msg)

    async def _broadcast_loop(self) -> None:
        n = 0
        while True:
            await asyncio.sleep(STATE_INTERVAL)
            n += 1
            if not self.clients:
                continue
            try:
                state = dumps({"type": "state", "data": self.runtime.snapshot()})
                for client in list(self.clients):
                    client.offer_state(state)
                if n % CHART_EVERY == 0:
                    chart = dumps({"type": "chart", "data": self.runtime.history()})
                    for client in list(self.clients):
                        client.offer_chart(chart)
            except Exception as exc:  # pragma: no cover - Broadcaster darf nie sterben
                log.debug("Broadcast-Fehler: %r", exc)

    def start_background(self) -> None:
        self.runtime.add_listener(self.on_runtime_message)
        self._broadcast_task = asyncio.ensure_future(self._broadcast_loop())

    async def stop_background(self) -> None:
        self.runtime.remove_listener(self.on_runtime_message)
        if self._broadcast_task is not None:
            self._broadcast_task.cancel()
            await asyncio.gather(self._broadcast_task, return_exceptions=True)
        await asyncio.gather(*(c.close() for c in list(self.clients)), return_exceptions=True)


# =============================================================================
#  Programmstart
# =============================================================================
def _port_in_use(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.5):
            return True
    except OSError:
        return False


def _health(port: int) -> Optional[Dict[str, Any]]:
    try:
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        req = urllib.request.Request(f"http://127.0.0.1:{port}/api/health",
                                     headers={"Host": f"127.0.0.1:{port}"})
        with opener.open(req, timeout=2) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception:
        return None


def _probe_existing(port: int) -> Optional[bool]:
    """None = Port frei, True = Gold Scalper läuft dort, False = anderes Programm."""
    if not _port_in_use(port):
        return None
    data = _health(port)
    return bool(data is not None and data.get("app") == APP_ID)


def _wait_for_old_instance(port: int, timeout: float = 75.0) -> Optional[bool]:
    """Läuft dort ein Gold Scalper, der sich gerade beendet, warten bis der Port frei ist.
    Rückgabe wie _probe_existing."""
    existing = _probe_existing(port)
    if existing is not True or not (_health(port) or {}).get("stopping"):
        return existing
    print("Gold Scalper wird gerade beendet – warte, dann Neustart …")
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline and _port_in_use(port):
        time.sleep(0.5)
    return _probe_existing(port)


def _logging_params(runtime: BotRuntime) -> tuple:
    try:
        cfg = settings_mod.build_config(runtime.settings)
        return cfg.log_level, cfg.log_file, ""
    except Exception as exc:
        level = (os.environ.get("LOG_LEVEL") or "INFO").strip().upper()
        if level not in ("DEBUG", "INFO", "WARNING", "ERROR"):
            level = "INFO"
        return level, (os.environ.get("LOG_FILE") or "logs/scalper.log").strip(), str(exc)


async def run_server(args: argparse.Namespace) -> int:
    runtime = BotRuntime(BASE_DIR, settings_path=args.settings or None, data_dir=args.data_dir or None)
    level, log_file, cfg_error = _logging_params(runtime)
    setup_logging(level, log_file or None)
    for noisy in ("aiohttp", "aiohttp.access", "aiohttp.server", "aiohttp.web", "aiohttp.websocket"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    await runtime.startup(level)
    if cfg_error:
        log.error("Einstellungen ungültig: %s – bitte unter Einstellungen (F2) korrigieren", cfg_error)

    server = AppServer(runtime, args.host, args.port)
    app = server.build_app()
    runner = web.AppRunner(app, access_log=None, handle_signals=False)
    await runner.setup()
    bind_host = "127.0.0.1" if args.host in ("127.0.0.1", "localhost") else args.host
    site = web.TCPSite(runner, bind_host, args.port)
    url = f"http://127.0.0.1:{args.port}/"
    try:
        await site.start()
    except OSError as exc:
        log.error("Port %d ist belegt (%s)", args.port, exc)
        await runner.cleanup()
        await runtime.shutdown()
        if _probe_existing(args.port) is True:
            if not args.no_browser:
                macos.open_app_window(url)
            return 0
        return 1

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, server.quit_event.set)
        except (NotImplementedError, RuntimeError):
            pass
    server.start_background()
    log.info("Gold Scalper bereit: %s (Python %s)", url, sys.version.split()[0])
    if not args.no_browser:
        macos.open_app_window(url)
    if runtime.settings["app"].get("auto_start_bot"):
        log.info("Automatischer Bot-Start (Einstellung 'Bot beim Öffnen starten')")
        result = await runtime.start()
        if not result.get("ok"):
            log.error("%s", result.get("error"))

    await server.quit_event.wait()
    server.stopping = True
    log.info("Beende Gold Scalper …")
    await server.stop_background()
    await runtime.shutdown()
    await runner.cleanup()
    log.info("Beendet.")
    return 0


def parse_args(argv: Optional[list] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Gold Scalper – Desktop-App (lokaler Server)")
    parser.add_argument("--port", type=int, default=int(os.environ.get("GOLD_SCALPER_PORT") or DEFAULT_PORT),
                        help=f"Port (Standard {DEFAULT_PORT})")
    parser.add_argument("--host", default="127.0.0.1", help="nur 127.0.0.1 / localhost erlaubt")
    parser.add_argument("--no-browser", action="store_true", help="kein App-Fenster öffnen")
    parser.add_argument("--settings", default=os.environ.get("GOLD_SCALPER_SETTINGS", ""),
                        help="Pfad zu settings.json (Standard: Projektordner)")
    parser.add_argument("--data-dir", default=os.environ.get("GOLD_SCALPER_DATA_DIR", ""),
                        help="Ordner für Trade-Journal und bridge.log (Standard: logs/)")
    return parser.parse_args(argv)


def main(argv: Optional[list] = None) -> int:
    if sys.version_info < (3, 9):
        print("Python >= 3.9 erforderlich")
        return 2
    args = parse_args(argv)
    if args.host not in ("127.0.0.1", "localhost", "::1"):
        print("Aus Sicherheitsgründen ist nur 127.0.0.1 / localhost erlaubt.")
        return 2
    if not 1 <= args.port <= 65535:
        print("Ungültiger Port")
        return 2
    # Relative Pfade (LOG_FILE=logs/scalper.log, logs/) beziehen sich wie bei start.sh auf den
    # Projektordner – auch wenn die App aus einem anderen Ordner gestartet wird.
    args.settings = os.path.abspath(args.settings) if args.settings else ""
    args.data_dir = os.path.abspath(args.data_dir) if args.data_dir else ""
    try:
        os.chdir(BASE_DIR)
    except OSError:
        pass
    url = f"http://127.0.0.1:{args.port}/"
    existing = _wait_for_old_instance(args.port)
    if existing is True:
        print(f"Gold Scalper läuft bereits ({url}) – öffne das Fenster.")
        if not args.no_browser:
            macos.open_app_window(url)
        return 0
    if existing is False:
        print(f"Port {args.port} wird von einem anderen Programm verwendet – bitte --port wählen.")
        return 1
    if hasattr(signal, "SIGHUP"):
        # Weiterlaufen, auch wenn das startende Terminal geschlossen wird
        signal.signal(signal.SIGHUP, signal.SIG_IGN)
    try:
        return asyncio.run(run_server(args))
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
