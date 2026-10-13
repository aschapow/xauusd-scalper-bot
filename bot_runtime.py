from __future__ import annotations

# bot_runtime.py - Lebenszyklus des Bots für die Desktop-App.
#
# BotRuntime hält alles zusammen, was die Oberfläche braucht:
#
# * Supervisor: MT5-Brücke (Wine) bei Bedarf starten -> MT5Bridge verbinden ->
#   ScalpingEngine starten; bei Absturz/Verbindungsverlust automatisch neu
#   (Watchdog, abschaltbar). Offene Positionen sind immer durch SL/TP beim
#   Broker geschützt und werden beim Neustart übernommen.
# * Steuerung: start/stop/pause/panic/manueller Trade/Einstellungen.
# * Daten für die Oberfläche: Snapshot (JSON), Kurs-/Equity-Historie,
#   Log-Ringpuffer, Ereignisse (open/close/halt/...), Trade-Journal (CSV).
# * v2: NewsMonitor (news.py) läuft für die ganze Server-Lebensdauer - auch bei
#   gestopptem Bot (News-Panel); die Engine fragt ihn als news_provider ab.
#   Snapshot-Blöcke "guard" (TradeGovernor), "news" und "notice" (einmaliger
#   Hinweis, z. B. Sicherheits-Update nach der Migration der settings.json).
#
# Alle Zugriffe auf die Engine sind defensiv: snapshot()/history() werfen nie
# und liefern reines JSON (NaN/Inf -> null). Zugangsdaten tauchen nirgends auf.

import asyncio
import csv
import dataclasses
import io
import json
import logging
import math
import os
import re
import signal
import subprocess
import sys
import threading
import time
from collections import deque
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

import macos
import settings as settings_mod
from config import ConfigError
from mt5_bridge import C, BridgeError, MT5Bridge
from news import NewsMonitor
from regime import current_profile, session_key
from strategy import ScalpingEngine
from tg_notify import APP_KEYS as TELEGRAM_KEYS
from tg_notify import TelegramNotifier

try:  # v5: optionale KI-Analyse (Claude) – der Server läuft auch ohne
    from ai_coach import AICoach
except Exception:  # pragma: no cover
    AICoach = None  # type: ignore[assignment,misc]
AI_DAILY_HOUR = 23            # tägliche KI-Analyse ab 23 Uhr Ortszeit (nach Handelsschluss New York)

try:
    from rich.text import Text as _RichText
except Exception:  # pragma: no cover - rich ist Pflicht-Abhängigkeit
    _RichText = None

log = logging.getLogger("app")

STATUS_LABELS = {
    "STOPPED": "Bot gestoppt",
    "STARTING": "Bot startet …",
    "RUNNING": "Bot läuft",
    "PAUSED": "Pausiert",
    "HALTED": "Gestoppt",
    "ERROR": "Fehler",
}

RESTART_DELAY_SEC = 15.0
BRIDGE_WAIT_SEC = 90
WATCHDOG_NO_TICK_SEC = 600
WATCHDOG_MIN_INTERVAL_SEC = 900
PRICE_POINTS = 900          # 15 min, 1 Wert pro Sekunde
EQUITY_POINTS = 8640        # 24 h, alle 10 s
EQUITY_SEND_MAX = 720       # an die Oberfläche (ausgedünnt)
LOG_LINES = 500
DEFAULT_SESSION_RISK = 1.0   # % des Kapitals je Trade nach jedem Stop
MIN_SESSION_RISK = 0.1       # v3: Einsatz je Trade 0,1 ... 100 % (über 10 % fragt die Oberfläche nach)
MAX_SESSION_RISK = 100.0
CLOSED_IN_SNAPSHOT = 50
JOURNAL_MAX = 5000
NEWS_STOP_EVENT_GAP_SEC = 30 * 60     # gleicher News-Stopp-Grund höchstens alle 30 min melden
NOTIFY_GAP_SEC = 10 * 60              # Schutz-/News-Mitteilungen (macOS) je Art höchstens alle 10 min

Listener = Callable[[str, Dict[str, Any]], None]


# =============================================================================
#  JSON-Helfer
# =============================================================================
def sanitize(obj: Any) -> Any:
    """Rekursiv in JSON-taugliche Werte umwandeln (NaN/Inf -> None, datetime -> ISO)."""
    if obj is None or isinstance(obj, (bool, str)):
        return obj
    if isinstance(obj, int):
        return obj
    if isinstance(obj, float):
        return obj if math.isfinite(obj) else None
    if isinstance(obj, dict):
        return {str(k): sanitize(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple, deque, set, frozenset)):
        return [sanitize(v) for v in obj]
    if isinstance(obj, datetime):
        return obj.isoformat(timespec="seconds")
    if isinstance(obj, date):
        return obj.isoformat()
    try:
        number = float(obj)
        return number if math.isfinite(number) else None
    except (TypeError, ValueError):
        return str(obj)


def dumps(obj: Any) -> str:
    return json.dumps(sanitize(obj), ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _num(value: Any, digits: Optional[int] = None) -> Optional[float]:
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return round(number, digits) if digits is not None else number


def _de(value: Any, nd: int = 2, sign: bool = False) -> str:
    """Zahl mit deutschem Dezimalkomma für Meldungen/Mitteilungen (z. B. 2650,02 / +1,40)."""
    number = _num(value)
    if number is None:
        number = 0.0
    return f"{number:{'+' if sign else ''}.{nd}f}".replace(".", ",")


_DECIMAL_DOT = re.compile(r"(?<=\d)\.(?=\d)")


def _de_text(text: str) -> str:
    """Dezimalpunkte in Engine-Meldungen ("0.05 Lot @ 2650.02") für die Oberfläche eindeutschen."""
    return _DECIMAL_DOT.sub(",", str(text))


def _now_iso() -> str:
    return datetime.now().isoformat(timespec="seconds")


def _plain(msg: str) -> str:
    if _RichText is None:
        return msg
    try:
        return _RichText.from_markup(msg).plain
    except Exception:
        return msg


# =============================================================================
#  MT5-Brücke (Port der Logik aus start.sh)
# =============================================================================
def parse_mt5_paths(path: Path) -> Dict[str, str]:
    """Liest .mt5_paths (Zeilen KEY="value", von setup_mac.sh erzeugt)."""
    result: Dict[str, str] = {}
    try:
        text = Path(path).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return result
    for line in text.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[7:].strip()
        key, sep, value = line.partition("=")
        key = key.strip()
        if not sep or not re.match(r"^[A-Za-z_][A-Za-z0-9_]*$", key):
            continue
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] == '"':
            value = re.sub(r'\\([$`"\\])', r"\1", value[1:-1])
        elif len(value) >= 2 and value[0] == value[-1] == "'":
            value = value[1:-1]
        result[key] = value
    return result


def windows_terminal_path(terminal_exe: str, wineprefix: str) -> str:
    """macOS-Pfad zu terminal64.exe im Prefix -> Windows-Pfad (C:\\...) für mt5.initialize(path=...)."""
    if not terminal_exe or not wineprefix or not os.path.isfile(terminal_exe):
        return ""
    base = wineprefix.rstrip("/") + "/drive_c"
    if not terminal_exe.startswith(base):
        return ""
    return "C:" + terminal_exe[len(base):].replace("/", "\\")


async def port_open(host: str, port: int, timeout: float = 1.0) -> bool:
    try:
        _, writer = await asyncio.wait_for(asyncio.open_connection(host, port), timeout)
    except (OSError, asyncio.TimeoutError):
        return False
    except Exception:
        return False
    writer.close()
    try:
        await asyncio.wait_for(writer.wait_closed(), 1.0)
    except Exception:
        pass
    return True


# =============================================================================
#  Trade-Journal (geschlossene Trades, je Backend-Art eine Datei)
# =============================================================================
class TradeJournal:
    def __init__(self, path: Path) -> None:
        self.path = path
        self.trades: List[Dict[str, Any]] = []
        self._load()

    def _load(self) -> None:
        try:
            with open(self.path, encoding="utf-8") as fh:
                for line in fh:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(item, dict):
                        self.trades.append(item)
        except OSError:
            pass
        del self.trades[:-JOURNAL_MAX]

    def add(self, trade: Dict[str, Any]) -> None:
        self.trades.append(trade)
        del self.trades[:-JOURNAL_MAX]
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as fh:
                fh.write(dumps(trade) + "\n")
        except OSError as exc:
            log.warning("Trade-Journal nicht schreibbar (%s): %s", self.path, exc)

    def today_sum(self) -> float:
        today = date.today().isoformat()
        total = 0.0
        for t in self.trades:
            if str(t.get("closed", "")).startswith(today):
                total += _num(t.get("profit")) or 0.0
        return total


# =============================================================================
#  Log-Handler -> Ringpuffer + Oberfläche
# =============================================================================
class _RuntimeLogHandler(logging.Handler):
    def __init__(self, runtime: "BotRuntime", level: int = logging.INFO) -> None:
        super().__init__(level)
        self._runtime = runtime

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = _plain(record.getMessage())
            if record.exc_info and record.exc_info[1] is not None:
                exc = record.exc_info[1]
                msg = f"{msg} ({type(exc).__name__}: {exc})"
            entry = {
                "ts": datetime.fromtimestamp(record.created).isoformat(timespec="milliseconds"),
                "level": record.levelname,
                "name": record.name,
                "msg": msg,
            }
            self._runtime._on_log(entry)
        except Exception:  # pragma: no cover - Logging darf nie crashen
            pass


# =============================================================================
#  BotRuntime
# =============================================================================
class BotRuntime:
    def __init__(self, project_dir: Any, settings_path: Any = None, data_dir: Any = None) -> None:
        self.project_dir = Path(project_dir).resolve()
        self.settings_path = Path(settings_path) if settings_path else self.project_dir / "settings.json"
        self.data_dir = Path(data_dir) if data_dir else self.project_dir / "logs"
        # Lädt settings.json und migriert alte Dateien einmalig (Hinweise werden in startup() geloggt)
        self.settings, self._migration_notes = settings_mod.load_settings_ex(self.settings_path)
        self._settings_cfg: Any = None        # Config aus den aktuellen Einstellungen (für News, auch ohne Bot)
        self._refresh_settings_cfg()
        # Ein NewsMonitor für die ganze Server-Lebensdauer (liest die Einstellungen live)
        self.news = NewsMonitor(self._news_cfg, self.data_dir)
        # Telegram-Berichte aufs Handy (nur senden; liest die Einstellungen live)
        self.telegram = TelegramNotifier(get_app=lambda: self.settings.get("app") or {},
                                         trades=lambda: self._journal().trades, account=self._tg_account,
                                         running=lambda: bool(self._want_running),
                                         is_sim=lambda: self._journal_key() == "sim", save_chat=self._tg_save_chat,
                                         state_path=self.data_dir / "telegram_state.json",
                                         learning=self._learning_lines, info=self._tg_status_text)
        self._learn_last: Optional[Dict[str, Any]] = None     # letzter Lern-Stand (auch bei gestopptem Bot)
        self.ai: Any = None
        if AICoach is not None:
            try:
                self.ai = AICoach(get_app=lambda: self.settings.get("app") or {}, data_dir=self.data_dir,
                                  summary=self._learning_summary, trades=lambda: self._journal().trades,
                                  is_sim=lambda: self._journal_key() == "sim")
            except Exception as exc:  # pragma: no cover
                log.warning("KI-Analyse nicht verfügbar: %r", exc)
        self._ai_task: Optional["asyncio.Task[Any]"] = None
        self._ai_daily_done: Optional[str] = None
        self._news_level_seen: Optional[str] = None
        self._news_stop_announced = False
        self._rate: Dict[str, float] = {}
        self.keep_awake = macos.KeepAwake()
        self.listeners: List[Listener] = []

        self.status = "STOPPED"
        self.status_text = STATUS_LABELS["STOPPED"]
        self.error = ""
        self.cfg: Any = None
        self.engine: Optional[ScalpingEngine] = None
        self.bridge: Optional[MT5Bridge] = None

        self._logs: Deque[Dict[str, Any]] = deque(maxlen=LOG_LINES)
        self._prices: Deque[List[float]] = deque(maxlen=PRICE_POINTS)
        self._equity: Deque[List[float]] = deque(maxlen=EQUITY_POINTS)
        self._markers: Deque[Dict[str, Any]] = deque(maxlen=300)
        self._journals: Dict[str, TradeJournal] = {}

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._lock: Optional[asyncio.Lock] = None
        self._settings_lock: Optional[asyncio.Lock] = None
        self._wake: Optional[asyncio.Event] = None
        self._supervisor: Optional[asyncio.Task] = None
        self._monitor_task: Optional[asyncio.Task] = None
        self._bg: set = set()
        self._log_handler: Optional[_RuntimeLogHandler] = None
        self._tl = threading.local()

        self._want_running = False
        self._engine_live = False
        self._engine_started = False
        self._close_on_teardown = False
        self._paused = False
        self.session_risk_pct = DEFAULT_SESSION_RISK   # Einsatz je Trade dieser Bot-Sitzung (Stop -> 1 %)
        self._fail_count = 0
        self._restarts = 0
        self._started_mono: Optional[float] = None
        self._live_since: Optional[float] = None
        self._server_started = time.monotonic()
        self._last_status_key: Optional[str] = None
        self._last_price_sec = 0
        self._last_equity_t = 0.0
        self._last_watchdog = 0.0
        self._profile_cache: Tuple[float, Any] = (0.0, None)

        self._bridge_proc: Optional[subprocess.Popen] = None
        self._lid_active: Optional[bool] = None
        self._autostart_active: Optional[bool] = None
        self._backoff = False                 # Supervisor wartet auf den nächsten Verbindungsversuch
        self._hist_key: Optional[str] = None  # "sim"/"live": wessen Kurse in der Chart-Historie stehen
        # Offene Bot-Positionen der letzten Engine (je Journal-Art), um beim nächsten Start
        # nachzutragen, was in der Zwischenzeit per SL/TP geschlossen wurde.
        self._handover: Dict[str, Dict[int, Dict[str, Any]]] = {}

    # =========================================================================
    #  Server-Lebenszyklus
    # =========================================================================
    async def startup(self, log_level: str = "INFO") -> None:
        """Im laufenden Event-Loop aufrufen (vor allen anderen async-Methoden)."""
        self._loop = asyncio.get_running_loop()
        self._lock = asyncio.Lock()
        self._settings_lock = asyncio.Lock()
        self._wake = asyncio.Event()
        self.install_log_handler(log_level)
        for note in self._migration_notes:
            log.info("Einstellungen umgestellt: %s", note)
        if self.settings.get("notice"):
            log.warning("%s", self.settings["notice"])
        if macos.is_macos():
            await self._refresh_mac_status()
        try:
            await self.news.start()
        except Exception as exc:  # pragma: no cover - News dürfen den Server nie verhindern
            log.warning("News-Abruf konnte nicht gestartet werden: %r", exc)
        await self._import_env_telegram()
        try:
            await self.telegram.start()
        except Exception as exc:  # pragma: no cover - Telegram darf den Server nie verhindern
            log.warning("Telegram konnte nicht gestartet werden: %r", exc)
        self._monitor_task = asyncio.ensure_future(self._monitor())
        self._ai_task = asyncio.ensure_future(self._ai_daily_loop())

    async def shutdown(self) -> None:
        """Server-Ende: Bot stoppen (inkl. Brücke, Wachhalten). Deckel-Modus bleibt wie eingestellt."""
        try:
            await asyncio.wait_for(self.stop(), 60)
        except Exception as exc:
            log.error("Fehler beim Stoppen des Bots: %r", exc)
        await self._stop_bridge_proc()
        self.keep_awake.stop()
        try:
            await self.telegram.stop()
        except Exception:  # pragma: no cover
            pass
        if self._ai_task is not None:
            self._ai_task.cancel()
            await asyncio.gather(self._ai_task, return_exceptions=True)
            self._ai_task = None
        if self._monitor_task is not None:
            self._monitor_task.cancel()
            await asyncio.gather(self._monitor_task, return_exceptions=True)
            self._monitor_task = None
        try:
            await asyncio.wait_for(self.news.stop(), 10)
        except Exception as exc:  # pragma: no cover - defensiv
            log.debug("News-Stopp: %r", exc)

    def install_log_handler(self, level: str = "INFO") -> None:
        root = logging.getLogger()
        if self._log_handler is None:
            self._log_handler = _RuntimeLogHandler(self)
        try:
            self._log_handler.setLevel(str(level or "INFO").upper())
        except (ValueError, TypeError):
            self._log_handler.setLevel(logging.INFO)
        if self._log_handler not in root.handlers:
            root.addHandler(self._log_handler)

    # =========================================================================
    #  Listener / Ereignisse
    # =========================================================================
    def add_listener(self, fn: Listener) -> None:
        if fn not in self.listeners:
            self.listeners.append(fn)

    def remove_listener(self, fn: Listener) -> None:
        try:
            self.listeners.remove(fn)
        except ValueError:
            pass

    def _publish(self, mtype: str, data: Dict[str, Any]) -> None:
        """An Listener verteilen - immer im Event-Loop-Thread, nie rekursiv."""
        if getattr(self._tl, "busy", False) or not self.listeners:
            return
        loop = self._loop
        if loop is None or loop.is_closed():
            return
        try:
            running = asyncio.get_running_loop()
        except RuntimeError:
            running = None
        if running is loop:
            self._dispatch(mtype, data)
        else:
            try:
                loop.call_soon_threadsafe(self._dispatch, mtype, data)
            except RuntimeError:
                pass

    def _dispatch(self, mtype: str, data: Dict[str, Any]) -> None:
        self._tl.busy = True
        try:
            for fn in list(self.listeners):
                try:
                    fn(mtype, data)
                except Exception:
                    pass
        finally:
            self._tl.busy = False

    def _on_log(self, entry: Dict[str, Any]) -> None:
        self._logs.append(entry)
        self._publish("log", entry)

    def _emit_event(self, kind: str, text: str, **data: Any) -> None:
        event = {k: v for k, v in data.items() if k not in ("kind", "text")}
        event.update(kind=kind, text=text, ts=_now_iso())
        event = sanitize(event)
        self._publish("event", event)
        if kind in ("open", "close", "halt"):
            titles = {"open": "Trade eröffnet", "close": "Trade geschlossen", "halt": "Bot gestoppt"}
            self._notify(titles[kind], text)

    def _notify(self, title: str, text: str, key: str = "", gap: float = 0.0) -> None:
        """macOS-Mitteilung (falls eingeschaltet); mit key/gap gedrosselt (höchstens 1x je gap Sekunden)."""
        if not self.settings["app"].get("notifications", True):
            return
        if key and not self._rate_ok("notify:" + key, gap):
            return
        try:
            macos.notify(f"Gold Scalper – {title}", text)
        except Exception:
            pass

    def _rate_ok(self, key: str, gap: float) -> bool:
        """True höchstens einmal je gap Sekunden pro key (Drosselung von Ereignissen/Mitteilungen)."""
        mono = time.monotonic()
        last = self._rate.get(key)
        if last is not None and mono - last < gap:
            return False
        self._rate[key] = mono
        if len(self._rate) > 200:
            for k in sorted(self._rate, key=self._rate.get)[:100]:
                self._rate.pop(k, None)
        return True

    # =========================================================================
    #  Einstellungen -> Config (auch ohne laufenden Bot) / News
    # =========================================================================
    def _refresh_settings_cfg(self) -> None:
        try:
            self._settings_cfg = settings_mod.build_config(self.settings)
        except Exception:
            self._settings_cfg = None

    def _news_cfg(self) -> Any:
        """Für den NewsMonitor: aktuelle Einstellungen (live, auch bei gestopptem Bot)."""
        cfg = self._settings_cfg
        if cfg is not None:
            return cfg
        return {"env": dict(self.settings.get("env") or {})}

    def _news_enabled(self) -> bool:
        return bool(self.settings["env"].get("NEWS_ENABLED", True))

    def _watch_news(self) -> None:
        """1x pro Sekunde: Beginn eines News-STOPPs melden (Ereignis + Mitteilung, gedrosselt) -
        nur solange der Bot laufen soll; bei gestopptem Bot zeigt nur das News-Panel die Lage."""
        if not self._news_enabled():
            self._news_level_seen, self._news_stop_announced = None, False
            return
        a = self.news.assess(time.time())
        level = str(getattr(a, "level", "NORMAL") or "NORMAL")
        prev, self._news_level_seen = self._news_level_seen, level
        if level != "STOPP":
            if prev == "STOPP" and self._news_stop_announced and self._want_running:
                self._emit_event("news", "News-Stopp vorbei – der Bot darf wieder neue Trades eröffnen.",
                                 level=level)
            self._news_stop_announced = False
            return
        if self._news_stop_announced or not self._want_running:
            return
        self._news_stop_announced = True
        reason = str(getattr(a, "reason", "") or "wichtige Nachrichten")
        until = getattr(a, "until", None)
        until_txt = ""
        try:
            if until:
                until_txt = f" bis ca. {datetime.fromtimestamp(float(until)):%H:%M}"
        except (TypeError, ValueError, OSError, OverflowError):
            until_txt = ""
        text = f"News-Stopp: {reason} – keine neuen Einstiege{until_txt}."
        if not self._rate_ok("newsstop:" + re.sub(r"\d+", "#", reason), NEWS_STOP_EVENT_GAP_SEC):
            return
        log.info("%s", text)
        self._emit_event("news", text, level=level, reason=reason)
        self._notify("News-Stopp", text, key="newsstop", gap=NOTIFY_GAP_SEC)

    async def ack_notice(self) -> Dict[str, Any]:
        """Einmaligen Hinweis (notice) als gelesen markieren - dauerhaft (settings.json)."""
        assert self._settings_lock is not None, "startup() zuerst aufrufen"
        async with self._settings_lock:
            if not self.settings.get("notice"):
                return {"ok": True, "message": "Kein offener Hinweis."}
            new = dict(self.settings)
            new["notice"] = ""
            try:
                settings_mod.save_settings(self.settings_path, new)
            except OSError as exc:
                return {"ok": False, "error": f"Hinweis konnte nicht gespeichert werden: {exc}"}
            self.settings = new
        log.info("Hinweis bestätigt")
        return {"ok": True, "message": "Hinweis bestätigt."}

    def _spawn(self, coro: Any) -> None:
        task = asyncio.ensure_future(coro)
        self._bg.add(task)
        task.add_done_callback(self._bg.discard)

    def _on_engine_event(self, event: Dict[str, Any]) -> None:
        """Listener an der Engine (läuft im Event-Loop)."""
        try:
            kind = str(event.get("kind", "info"))
            data = {k: v for k, v in event.items() if k not in ("kind", "text")}
            digits = self._digits()
            currency = self._currency()
            now = int(time.time())
            if kind == "open":
                side, price = str(data.get("side", "")), _num(data.get("price"))
                text = (f"{side} {_de(data.get('volume'), 2)} Lot @ {_de(price, digits)} eröffnet "
                        f"({data.get('model', '')}) – SL {_de(data.get('sl'), digits)} / "
                        f"TP {_de(data.get('tp'), digits)}")
                self._markers.append({"t": now, "side": side, "kind": "open", "price": price, "profit": None,
                                      "ticket": data.get("ticket")})
                self.telegram.trade_opened(data)
            elif kind == "close":
                side, profit = str(data.get("side", "")), _num(data.get("profit"), 2) or 0.0
                currency = str(data.get("currency") or currency)
                self.telegram.trade_closed(self._record_trade(data, currency))
                text = (f"{side} #{data.get('ticket')} geschlossen ({data.get('reason', '')}): "
                        f"{_de(profit, 2, sign=True)} {currency}".rstrip())
                self._markers.append({"t": now, "side": side, "kind": "close", "price": _num(data.get("exit")),
                                      "profit": profit, "ticket": data.get("ticket")})
            elif kind == "halt":
                text = f"Bot gestoppt: {_de_text(data.get('reason', ''))}"
                self.telegram.alert(text, key="halt")
            elif kind == "timestop":
                text = f"Zeit-Stopp #{data.get('ticket')} nach {(_num(data.get('minutes')) or 0):.0f} min – Trade stagniert"
            else:
                text = _de_text(str(event.get("text") or kind))
                if kind == "info" and text.startswith("News-Schutz"):
                    kind = "news"
                    self._notify("News-Schutz", text, key="newsclose", gap=NOTIFY_GAP_SEC)
                elif kind == "info" and text.startswith("Schutz"):
                    kind = "guard"
                    if "Pause nach" in text or "Schluss für heute" in text:
                        self._notify("Schutz-Pause", text, key="guard:" + re.sub(r"\d+", "#", text),
                                     gap=NOTIFY_GAP_SEC)
                        if "Schluss für heute" in text:
                            self.telegram.alert(text, key="daystop", gap=3600.0)
            self._emit_event(kind, text, **data)
        except Exception as exc:  # pragma: no cover - defensiv
            log.debug("Ereignis-Verarbeitung fehlgeschlagen: %r", exc)

    # =========================================================================
    #  Trade-Journal
    # =========================================================================
    def _journal_key(self) -> str:
        if self.bridge is not None and self.bridge.backend:
            backend = str(self.bridge.backend)
        elif self._want_running and self.cfg is not None:
            backend = str(getattr(self.cfg, "mt5_backend", ""))
        else:
            backend = str(self.settings["env"].get("MT5_BACKEND", ""))
        return "sim" if backend == "sim" else "live"

    def _journal(self) -> TradeJournal:
        key = self._journal_key()
        journal = self._journals.get(key)
        if journal is None:
            name = "trades_sim.jsonl" if key == "sim" else "trades.jsonl"
            journal = self._journals[key] = TradeJournal(self.data_dir / name)
        return journal

    def _record_trade(self, data: Dict[str, Any], currency: str) -> Dict[str, Any]:
        opened, closed = data.get("opened"), data.get("closed")
        duration = None
        if isinstance(opened, datetime) and isinstance(closed, datetime):
            duration = int((closed - opened).total_seconds())
        acc = self.engine.state.account if self.engine is not None else None
        trade = sanitize({
            "ticket": data.get("ticket"), "side": data.get("side"), "model": data.get("model", ""),
            "volume": _num(data.get("volume"), 2), "entry": _num(data.get("entry")),
            "exit": _num(data.get("exit")), "profit": _num(data.get("profit"), 2),
            "reason": data.get("reason", ""), "opened": opened, "closed": closed or datetime.now(),
            "duration_sec": duration, "currency": currency,
            "backend": self.bridge.backend if self.bridge is not None else "",
            "login": getattr(acc, "login", None),
        })
        self._journal().add(trade)
        return trade

    # =========================================================================
    #  Telegram
    # =========================================================================
    def _tg_account(self) -> Optional[Dict[str, Any]]:
        engine = self.engine
        acc = engine.state.account if engine is not None else None
        if acc is None:
            return None
        return {"balance": _num(getattr(acc, "balance", None), 2), "equity": _num(getattr(acc, "equity", None), 2),
                "currency": str(getattr(acc, "currency", "") or "")}

    # =========================================================================
    #  Lernen (v5) und KI-Analyse
    # =========================================================================
    def _learn_path(self, sim: bool) -> Path:
        return self.data_dir / ("learner_sim.json" if sim else "learner.json")

    def _live_learner(self, any_engine: bool = False) -> Any:
        engine = self.engine
        if engine is None or (not self._engine_live and not any_engine):
            return None
        return getattr(getattr(engine, "governor", None), "learner", None)

    def _offline_learner(self) -> Any:
        """Lern-Stand aus der Datei (Bot gestoppt) – nur lesen."""
        try:
            from learner import Learner
            env = self.settings.get("env") or {}
            return Learner(self._learn_path(self._journal_key() == "sim"),
                           enabled=lambda: bool(env.get("LEARNING_ENABLED", True)),
                           adjust_sltp=lambda: bool(env.get("LEARNING_SLTP", True)))
        except Exception:
            return None

    def _learning_info(self) -> Optional[Dict[str, Any]]:
        def engine_gov(engine: Any) -> Any:
            return getattr(engine, "governor", None)

        learner = self._live_learner()
        if learner is not None:
            try:
                snap = learner.snapshot()
                if isinstance(snap, dict):
                    snap = dict(snap)
                    snap["running"] = True
                    snap["sim"] = self._journal_key() == "sim"
                    snap["learning_error"] = str(getattr(engine_gov(self.engine), "learning_error", "") or "")
                    self._learn_last = snap
                    self._learn_last_key = self._journal_key()
                    return snap
            except Exception as exc:  # pragma: no cover
                log.debug("Lern-Snapshot fehlgeschlagen: %r", exc)
        if self._learn_last is not None and getattr(self, "_learn_last_key", None) != self._journal_key():
            self._learn_last = None
        if self._learn_last is None:
            off = self._offline_learner()
            if off is not None:
                try:
                    self._learn_last = dict(off.snapshot())
                    self._learn_last["sim"] = self._journal_key() == "sim"
                    self._learn_last_key = self._journal_key()
                except Exception:
                    self._learn_last = None
        if self._learn_last is None:
            return None
        out = dict(self._learn_last)
        out["running"] = False
        return out

    def _learning_summary(self) -> Dict[str, Any]:
        learner = self._live_learner() or self._offline_learner()
        if learner is None:
            return {}
        try:
            return learner.summary()
        except Exception:
            return {}

    def _learning_lines(self) -> List[str]:
        info = self._learning_info() or {}
        out = []
        for a in (info.get("adjustments") or [])[:3]:
            if isinstance(a, dict) and a.get("text"):
                out.append(f"{a.get('model') or ''}: {a['text']}".strip(": "))
        return out

    async def learning_reset(self) -> Dict[str, Any]:
        """Gelerntes vergessen (aktuelles Konto bzw. Simulator)."""
        learner = self._live_learner(any_engine=True) or self._offline_learner()
        if learner is None:
            return {"ok": False, "error": "Lernmodul nicht verfügbar"}
        try:
            learner.reset()
        except Exception as exc:
            return {"ok": False, "error": f"Zurücksetzen fehlgeschlagen: {exc}"}
        self._learn_last = None
        log.info("Gelerntes zurückgesetzt – der Bot sammelt neu Erfahrung")
        return {"ok": True, "message": "Gelerntes gelöscht – der Bot sammelt ab jetzt neu Erfahrung."}

    def _ai_info(self) -> Optional[Dict[str, Any]]:
        if self.ai is None:
            return {"enabled": False, "available": False, "state": "nicht installiert"}
        try:
            info = dict(self.ai.status())
            last = self.ai.last_report()
            if isinstance(last, dict):
                last = dict(last)
                last["text"] = str(last.get("text") or "")[:4000]
            info["last"] = last
            info["available"] = True
            return info
        except Exception as exc:  # pragma: no cover
            return {"enabled": False, "available": False, "state": f"Fehler: {exc}"}

    async def ai_analyze(self, reason: str = "manual") -> Dict[str, Any]:
        """KI-Analyse starten. Manuell: läuft im Hintergrund (die Oberfläche wartet über den Snapshot),
        täglich: wird abgewartet und danach per Telegram verschickt."""
        if self.ai is None:
            return {"ok": False, "error": "KI-Analyse ist nicht installiert (bitte install_app.sh neu ausführen)."}
        if not self.ai.enabled():
            return {"ok": False, "error": "KI-Analyse ist aus oder es fehlt der API-Schlüssel (Einstellungen → "
                                          "KI-Analyse)."}
        st = self.ai.status()
        if st.get("running"):
            return {"ok": False, "error": "Analyse läuft bereits"}
        if reason != "daily":
            wait = int(st.get("next_manual_in") or 0)
            if wait > 0:
                return {"ok": False, "error": f"Bitte noch {max(1, -(-wait // 60))} Min. warten – höchstens eine "
                                              "Analyse alle 10 Minuten"}
            self._spawn(self._ai_run("manual"))
            return {"ok": True, "message": "KI-Analyse läuft – das dauert meist 20–60 Sekunden.", "running": True}
        return await self._ai_run("daily")

    async def _ai_run(self, reason: str) -> Dict[str, Any]:
        try:
            ok, text = await self.ai.analyze(reason)
        except Exception as exc:  # pragma: no cover - analyze() wirft laut Vertrag nie
            return {"ok": False, "error": f"KI-Analyse fehlgeschlagen: {type(exc).__name__}"}
        if not ok:
            log.warning("KI-Analyse: %s", text)
            return {"ok": False, "error": text}
        log.info("KI-Analyse fertig (%s)", "täglich" if reason == "daily" else "auf Knopfdruck")
        if reason == "daily":
            self.telegram.ai_report(text)
        info = self._ai_info() or {}
        return {"ok": True, "message": "KI-Analyse fertig.", "report": info.get("last")}

    async def _ai_daily_loop(self) -> None:
        """Einmal am Tag nach Handelsschluss New York (ab 23 Uhr Ortszeit) automatisch analysieren."""
        while True:
            try:
                await asyncio.sleep(60.0)
                app = self.settings.get("app") or {}
                if self.ai is None or not app.get("ai_enabled") or not app.get("ai_daily", True):
                    continue
                now = datetime.now()
                day = now.date().isoformat()
                if now.hour < AI_DAILY_HOUR or self._ai_daily_done == day or not self.ai.enabled():
                    continue
                self._ai_daily_done = day
                res = await self.ai_analyze("daily")
                if not res.get("ok"):
                    log.warning("Tägliche KI-Analyse: %s", res.get("error"))
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - darf nie sterben
                log.debug("KI-Tagesanalyse: %r", exc)

    def _tg_status_text(self) -> str:
        """Kurzstatus für die Telegram-Antwort auf /status (ohne Kontonummer)."""
        snap = self.snapshot()
        lines = [f"Bot: {snap.get('status_text') or snap.get('status') or '—'}"
                 + (" (Simulation)" if snap.get("backend") == "sim" else "")]
        acc = snap.get("account") or {}
        cur = str(acc.get("currency") or "")
        if acc.get("equity") is not None:
            lines.append(f"Konto: {_de(acc.get('equity'), 2)} {cur} (Balance {_de(acc.get('balance'), 2)} {cur})")
        tick = snap.get("tick") or {}
        if tick.get("bid") is not None:
            lines.append(f"Gold: {_de(tick.get('bid'), self._digits())}")
        pos = [p for p in (snap.get("positions") or []) if p.get("bot")]
        if pos:
            for p in pos[:3]:
                lines.append(f"Offen: {'KAUF' if p.get('side') == 'BUY' else 'VERKAUF'} {p.get('model') or ''} "
                             f"{_de(p.get('volume'), 2)} Lot, {_de(p.get('profit'), 2, sign=True)} {cur}")
        else:
            lines.append("Offen: keine Position")
        today = self._journal().today_sum()
        lines.append(f"Heute: {_de(today, 2, sign=True)} {cur}".rstrip())
        news = snap.get("news") or {}
        if news.get("level"):
            lines.append(f"News: {news.get('level')}" + (f" – {news.get('reason')}" if news.get("reason") else ""))
        return "\n".join(lines)

    async def _import_env_telegram(self) -> None:
        """TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID aus der .env einmalig in die Einstellungen übernehmen
        (nur wenn dort noch kein Token steht – danach gilt allein der Schalter in den Einstellungen)."""
        token = re.sub(r"\s+", "", os.environ.get("TELEGRAM_BOT_TOKEN", ""))
        app = self.settings.get("app") or {}
        stored = re.sub(r"\s+", "", str(app.get("telegram_token") or ""))
        stored_ok = bool(re.match(r"^\d{5,12}:[A-Za-z0-9_-]{30,64}$", stored))
        if not token or stored_ok:
            return                          # gültiger Token in den Einstellungen hat Vorrang
        patch: Dict[str, Any] = {"telegram_enabled": True, "telegram_token": token}
        chat = re.sub(r"\s+", "", os.environ.get("TELEGRAM_CHAT_ID", ""))
        if re.match(r"^-?\d{1,20}$", chat):
            patch["telegram_chat_id"] = chat
            self.telegram.announce = True   # nach dem Start einmal "verbunden" schicken
        try:
            base = {"env": dict(self.settings.get("env") or {}), "app": dict(app),
                    "notice": self.settings.get("notice") or ""}
            new = settings_mod.merge_settings(base, {"app": patch})
            settings_mod.save_settings(self.settings_path, new)
            self.settings = new
            log.info("Telegram: Bot-Token aus der .env übernommen und eingeschaltet")
        except Exception as exc:
            log.warning("Telegram: Token aus der .env nicht übernommen (%s)", exc)

    async def _tg_save_chat(self, chat_id: str) -> None:
        """Automatisch erkannte Telegram-Chat-ID dauerhaft speichern."""
        assert self._settings_lock is not None
        async with self._settings_lock:
            base = {"env": dict(self.settings.get("env") or {}), "app": dict(self.settings.get("app") or {}),
                    "notice": self.settings.get("notice") or ""}
            new = settings_mod.merge_settings(base, {"app": {"telegram_chat_id": str(chat_id)}})
            settings_mod.save_settings(self.settings_path, new)
            self.settings = new
        self._publish("settings", {"settings": self.public_settings()})

    # =========================================================================
    #  Steuerung
    # =========================================================================
    @staticmethod
    def _check_risk(pct: Any) -> float:
        try:
            value = float(str(pct).replace(",", "."))
        except (TypeError, ValueError):
            raise ValueError("Einsatz je Trade: bitte eine Zahl zwischen 0,1 und 100 % wählen")
        if not math.isfinite(value) or not MIN_SESSION_RISK <= value <= MAX_SESSION_RISK:
            raise ValueError("Einsatz je Trade: erlaubt sind 0,1 bis 100 % des Kapitals")
        return round(value, 2)

    def set_session_risk(self, pct: Any) -> Dict[str, Any]:
        """Einsatz je Trade für die laufende/nächste Sitzung (gilt ab dem nächsten Trade)."""
        try:
            value = self._check_risk(pct)
        except ValueError as exc:
            return {"ok": False, "error": str(exc)}
        self.session_risk_pct = value
        engine = self.engine
        if engine is not None and dataclasses.is_dataclass(getattr(engine, "cfg", None)):
            try:
                engine.cfg = dataclasses.replace(engine.cfg, risk_per_trade_pct=value)
            except Exception as exc:  # pragma: no cover
                log.debug("Einsatz konnte nicht live gesetzt werden: %r", exc)
        log.info("Einsatz je Trade: %s %% des Kapitals", _de(value, 2 if value < 1 else 1))
        msg = f"Einsatz je Trade: {_de(value, 2 if value < 1 else 1)} % des Kapitals."
        if value > 10:
            msg += " Achtung: Ein einziger Stop-Loss kann einen großen Teil des Kontos kosten."
        return {"ok": True, "message": msg, "session_risk_pct": value}

    async def start(self, risk_pct: Any = None) -> Dict[str, Any]:
        assert self._lock is not None, "startup() zuerst aufrufen"
        if risk_pct is not None:
            res = self.set_session_risk(risk_pct)
            if not res.get("ok"):
                return res
        async with self._lock:
            if self._supervisor is not None and not self._supervisor.done():
                if self._backoff and self._want_running and self._wake is not None:
                    # FEHLER-Zustand mit geplantem Neustart: nicht warten, sofort neu versuchen
                    self._wake.set()
                    self._set_status("STARTING", "Neuer Verbindungsversuch …")
                    log.info("Neuer Verbindungsversuch auf Wunsch (START)")
                    return {"ok": True, "message": "Neuer Verbindungsversuch …"}
                return {"ok": True, "message": "Bot läuft bereits."}
            try:
                settings_mod.build_config(self.settings)
            except (ConfigError, ValueError) as exc:
                msg = f"Einstellungen ungültig: {exc}"
                self.error = msg
                self._set_status("ERROR", msg)
                return {"ok": False, "error": msg}
            self._paused = False
            self._launch_supervisor()
            return {"ok": True, "message": "Bot wird gestartet …"}

    async def stop(self) -> Dict[str, Any]:
        assert self._lock is not None, "startup() zuerst aufrufen"
        async with self._lock:
            was_active = self._want_running or (self._supervisor is not None and not self._supervisor.done())
            await self._halt_supervisor(close_positions=True)
            await self._stop_bridge_proc()
            self.session_risk_pct = DEFAULT_SESSION_RISK   # nach Stop automatisch wieder 1 %
            self._update_keep_awake()
            self._started_mono = None
            self._set_status("STOPPED", STATUS_LABELS["STOPPED"])
            if was_active:
                log.info("Bot gestoppt")
                self._emit_event("info", "Bot gestoppt")
            return {"ok": True, "message": "Bot gestoppt." if was_active else "Bot war nicht aktiv."}

    async def restart(self, reason: str = "", restart_bridge: bool = False) -> None:
        assert self._lock is not None, "startup() zuerst aufrufen"
        async with self._lock:
            await self._restart_locked(reason, restart_bridge)

    async def _restart_locked(self, reason: str, restart_bridge: bool = False) -> None:
        if not self._want_running:
            return
        log.info("Starte Bot neu%s", f" ({reason})" if reason else "")
        await self._halt_supervisor(close_positions=False)
        if restart_bridge or self.settings["env"].get("MT5_BACKEND") == "sim":
            await self._stop_bridge_proc()
        self._restarts += 1
        self._launch_supervisor()

    def set_paused(self, paused: bool) -> Dict[str, Any]:
        paused = bool(paused)
        changed = paused != self._paused
        self._paused = paused
        if self.engine is not None:
            self.engine.paused = paused
        if paused:
            msg = "Bot pausiert – keine neuen Einstiege, offene Positionen werden weiter verwaltet."
        else:
            msg = "Pause beendet – Bot handelt wieder."
        if changed:
            log.info(msg)
            self._emit_event("info", msg, paused=paused)
            self._check_status_change()
        return {"ok": True, "paused": paused, "message": msg}

    async def panic(self) -> Dict[str, Any]:
        """Pausieren + alle Bot-Positionen sofort schließen."""
        self.set_paused(True)
        engine = self.engine
        if engine is None or not self._engine_live:
            msg = ("PANIK: Bot ist pausiert, aber es besteht keine Verbindung zu MT5 – offene Positionen "
                   "konnten NICHT geschlossen werden. Bitte sofort direkt in MetaTrader 5 prüfen!")
            log.warning(msg)
            return {"ok": False, "error": msg, "closed": 0}
        log.warning("PANIK ausgelöst – schließe alle Bot-Positionen")
        task = asyncio.ensure_future(engine.close_all_checked("Panik"))
        try:
            res = await asyncio.wait_for(asyncio.shield(task), 30)
        except asyncio.TimeoutError:
            msg = "PANIK: Schließen dauert zu lange – bitte Positionen SOFORT in MetaTrader 5 prüfen!"
            log.error(msg)
            self._emit_event("error", msg)
            return {"ok": False, "error": msg}
        except Exception as exc:
            msg = f"PANIK: Schließen fehlgeschlagen ({exc}) – bitte Positionen SOFORT in MetaTrader 5 prüfen!"
            log.error(msg)
            self._emit_event("error", msg)
            return {"ok": False, "error": msg}
        closed = int(res.get("closed") or 0)
        remaining = list(res.get("remaining") or [])
        if remaining or res.get("error"):
            if remaining:
                tickets = ", ".join(f"#{t}" for t in remaining[:5])
                msg = (f"PANIK: {len(remaining)} Position(en) konnten NICHT geschlossen werden ({tickets}) – "
                       "bitte SOFORT in MetaTrader 5 prüfen und dort schließen!")
            else:
                msg = ("PANIK: Die offenen Positionen konnten nicht abgefragt werden – es ist NICHT sicher, "
                       "dass alles geschlossen ist. Bitte SOFORT in MetaTrader 5 prüfen!")
            if closed:
                msg += f" ({closed} Position(en) wurden geschlossen.)"
            log.error(msg)
            self._emit_event("error", msg, closed=closed, remaining=remaining)
            return {"ok": False, "error": msg, "closed": closed, "remaining": remaining}
        if closed:
            msg = f"PANIK: Bot pausiert, {closed} Position(en) geschlossen – keine Bot-Position mehr offen."
        else:
            msg = "PANIK: Bot pausiert – keine offenen Bot-Positionen."
        self._emit_event("info", msg, closed=closed)
        return {"ok": True, "message": msg, "closed": closed}

    async def manual_trade(self, side: str) -> Dict[str, Any]:
        side = str(side or "").upper()
        if side not in ("BUY", "SELL"):
            return {"ok": False, "error": "Ungültige Richtung – erlaubt sind BUY oder SELL."}
        engine = self.engine
        if engine is None or not self._engine_live:
            return {"ok": False, "error": "Bot läuft nicht – bitte zuerst starten (F5)."}
        task = asyncio.ensure_future(engine.manual_trade(side))
        try:
            ok, msg = await asyncio.wait_for(asyncio.shield(task), 30)
        except asyncio.TimeoutError:
            return {"ok": False, "error": "Zeitüberschreitung bei der Order – bitte Positionen prüfen."}
        except Exception as exc:
            log.exception("Manueller Trade fehlgeschlagen")
            return {"ok": False, "error": f"Order fehlgeschlagen: {exc}"}
        if ok:
            return {"ok": True, "message": _de_text(msg)}
        log.warning("Manueller %s-Trade nicht ausgeführt: %s", side, msg)
        return {"ok": False, "error": _de_text(msg)}

    async def apply_settings(self, patch: Any) -> Dict[str, Any]:
        assert self._settings_lock is not None, "startup() zuerst aufrufen"
        async with self._settings_lock:
            # Deckel-Modus/Autostart: gespeicherte Werte zuerst an den echten Mac-Zustand
            # (pmset / LaunchAgent) angleichen. Ein alter gespeicherter Wert darf NIE durch das
            # Speichern einer anderen Einstellung (z. B. Töne, Farbe) erneut angewendet werden.
            base = {"env": dict(self.settings.get("env") or {}), "app": dict(self.settings.get("app") or {}),
                    "notice": self.settings.get("notice") or ""}
            for key, live in (("lid_mode", self._lid_active), ("autostart_login", self._autostart_active)):
                if live is not None:
                    base["app"][key] = bool(live)
            req_app = patch.get("app") if isinstance(patch, dict) else None
            req_app = req_app if isinstance(req_app, dict) else {}
            try:
                new = settings_mod.merge_settings(base, patch or {})
                settings_mod.build_config(new)
            except ConfigError as exc:
                return {"ok": False, "error": f"Ungültige Einstellung: {exc}"}
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
            old = self.settings
            notes: List[str] = []
            warnings: List[str] = []
            loop = asyncio.get_running_loop()

            want = bool(new["app"].get("autostart_login"))
            have = bool(self._effective_app("autostart_login"))
            if "autostart_login" not in req_app:
                new["app"]["autostart_login"] = have
            elif want != have:
                server_path = str(self.project_dir / "app_server.py")
                ok, msg = await loop.run_in_executor(None, macos.set_autostart, want, sys.executable, server_path)
                (notes if ok else warnings).append(msg)
                if ok:
                    self._autostart_active = want if macos.is_macos() else None
                else:
                    new["app"]["autostart_login"] = have

            want = bool(new["app"].get("lid_mode"))
            have = bool(self._effective_app("lid_mode"))
            if "lid_mode" not in req_app:
                new["app"]["lid_mode"] = have
            elif want != have:
                log.info("Deckel-Modus %s angefordert – warte auf Passwort-Eingabe …", "AN" if want else "AUS")
                ok, msg = await loop.run_in_executor(None, macos.set_lid_mode, want)
                (notes if ok else warnings).append(msg)
                if ok:
                    self._lid_active = macos.lid_mode_status() if macos.is_macos() else None
                    log.info("%s", msg)
                else:
                    new["app"]["lid_mode"] = have
                    log.warning("Deckel-Modus: %s", msg)

            try:
                settings_mod.save_settings(self.settings_path, new)
            except OSError as exc:
                return {"ok": False, "error": f"Einstellungen konnten nicht gespeichert werden: {exc}"}
            self.settings = new
            self._refresh_settings_cfg()
            # alle offenen Fenster aktualisieren (z. B. Tagesziel/Verlust-Limit-Anzeige im KONTO-Feld)
            self._publish("settings", {"settings": self.public_settings()})
            news_keys = ("NEWS_ENABLED", "NEWS_CALENDAR", "NEWS_HEADLINES", "NEWS_TRUMP")
            if self._news_enabled() and any(old["env"].get(k) != new["env"].get(k) for k in news_keys):
                self._spawn(self.news.refresh())   # neu eingeschaltete Quellen gleich abrufen (gedrosselt)
            self._update_keep_awake()
            if any(old["app"].get(k) != new["app"].get(k) for k in TELEGRAM_KEYS if k != "telegram_chat_id") \
                    and new["app"].get("telegram_enabled"):
                try:
                    ok, msg = await asyncio.wait_for(self.telegram.send_test(), 20.0)
                except Exception:
                    ok, msg = False, "Telegram: keine Antwort (Internet?)"
                (notes if ok else warnings).append(msg)
            if not self._want_running and self.status == "ERROR":
                self.error = ""
                self._set_status("STOPPED", STATUS_LABELS["STOPPED"])

            env_changed = settings_mod.env_overlay(old) != settings_mod.env_overlay(new)
            kind_old = "sim" if old["env"].get("MT5_BACKEND") == "sim" else "live"
            kind_new = "sim" if new["env"].get("MT5_BACKEND") == "sim" else "live"
            open_bot = self._open_bot_positions()
            if env_changed and self._want_running:
                if kind_old != kind_new and open_bot:
                    if kind_old == "live":
                        warnings.append(f"ACHTUNG: Verbindung gewechselt – die {open_bot} offene(n) Position(en) im "
                                        "MetaTrader-5-Konto werden vom Bot NICHT mehr verwaltet (kein Einstand, "
                                        "Trailing oder Zeit-Stopp) und sind hier nicht mehr zu sehen. Sie bleiben nur "
                                        "durch SL/TP beim Broker geschützt – bitte direkt in MetaTrader 5 im Blick "
                                        "behalten.")
                    else:
                        notes.append(f"Die {open_bot} offene(n) Simulator-Position(en) entfallen (nur Simulation).")
                    notes.append("Bot startet mit der neuen Verbindung neu.")
                else:
                    notes.append("Bot startet mit den neuen Einstellungen neu – offene Positionen bleiben durch "
                                 "SL/TP geschützt und werden übernommen.")
                assert self._lock is not None
                async with self._lock:
                    await self._restart_locked("Einstellungen geändert")
            elif env_changed:
                notes.append("Die neuen Werte gelten beim nächsten Bot-Start.")
            acc_keys = ("account_mode", "MT5_LOGIN", "MT5_SERVER", "MT5_PASSWORD")
            if any(old["env"].get(k) != new["env"].get(k) for k in acc_keys):
                if new["env"].get("account_mode") == "mt5":
                    notes.append("Konto: Der Bot nutzt ab jetzt das in MetaTrader 5 eingeloggte Konto.")
                else:
                    notes.append(f"Konto: Der Bot meldet MetaTrader 5 bei Konto {new['env'].get('MT5_LOGIN') or '?'} an "
                                 "– danach in MT5 prüfen, dass 'Algo-Handel' eingeschaltet ist.")
            log.info("Einstellungen gespeichert%s", " (Bot-Neustart)" if env_changed and self._want_running else "")
            for text in warnings:
                log.warning("%s", text)
            message = " ".join(["Einstellungen gespeichert."] + notes + warnings)
            self._emit_event("info", message)
            result: Dict[str, Any] = {"ok": True, "settings": self.public_settings(), "message": message,
                                      "restarted": bool(env_changed and self._want_running)}
            if warnings:
                result["warning"] = " ".join(warnings)
            return result

    def _open_bot_positions(self) -> int:
        engine = self.engine
        if engine is None or not self._engine_live:
            return 0
        try:
            magic = engine.cfg.magic_number
            return sum(1 for p in list(engine.state.positions) if getattr(p, "magic", None) == magic)
        except Exception:
            return 0

    # =========================================================================
    #  Supervisor
    # =========================================================================
    def _launch_supervisor(self) -> None:
        assert self._wake is not None
        self._want_running = True
        self._close_on_teardown = False
        self._started_mono = time.monotonic()
        self.error = ""
        self._wake.clear()
        self._set_status("STARTING", "Starte Bot …")
        self._supervisor = asyncio.ensure_future(self._supervise())
        self._update_keep_awake()

    async def _halt_supervisor(self, close_positions: bool) -> None:
        self._want_running = False
        self._close_on_teardown = close_positions
        if self._wake is not None:
            self._wake.set()
        sup = self._supervisor
        if sup is not None and not sup.done():
            if self._engine_live and self.engine is not None:
                self.engine.stop()
                done, _ = await asyncio.wait({sup}, timeout=40)
                if not done:
                    sup.cancel()
            else:
                sup.cancel()
            await asyncio.gather(sup, return_exceptions=True)
        self._supervisor = None
        await self._teardown_engine()

    async def _supervise(self) -> None:
        assert self._wake is not None
        while self._want_running:
            error: Optional[BaseException] = None
            try:
                await self._run_once()
            except asyncio.CancelledError:
                await self._teardown_engine()
                raise
            except Exception as exc:
                error = exc
            await self._teardown_engine()
            if not self._want_running:
                break
            if error is None:
                error = RuntimeError("Engine wurde unerwartet beendet")
            self._fail_count += 1
            msg = self._describe_error(error)
            self.error = msg
            log.error("Bot-Fehler: %s", msg)
            self._emit_event("error", f"Fehler: {msg}")
            proc = self._bridge_proc
            if proc is not None and (proc.poll() is not None or self._fail_count >= 3):
                await self._stop_bridge_proc()
            if not self.settings["app"].get("auto_restart", True):
                self._want_running = False
                self._started_mono = None
                self._update_keep_awake()
                self._set_status("ERROR", f"{msg} (automatischer Neustart ist aus)")
                break
            self._set_status("ERROR", f"{msg} – neuer Versuch in {RESTART_DELAY_SEC:.0f} s (oder START drücken) …")
            self._wake.clear()
            self._backoff = True
            try:
                await asyncio.wait_for(self._wake.wait(), RESTART_DELAY_SEC)
            except asyncio.TimeoutError:
                pass
            finally:
                self._backoff = False
            if self._want_running:
                self._restarts += 1
                log.info("Automatischer Neustart (Versuch %d)", self._fail_count + 1)

    async def _run_once(self) -> None:
        self._set_status("STARTING", "Lade Einstellungen …")
        cfg = settings_mod.build_config(self.settings)
        if dataclasses.is_dataclass(cfg):
            cfg = dataclasses.replace(cfg, risk_per_trade_pct=self.session_risk_pct)
        self.cfg = cfg
        if self._log_handler is not None:
            self._log_handler.setLevel(cfg.log_level)
        if cfg.mt5_backend in ("socket", "auto"):
            await self._ensure_bridge(cfg)
        label = "Simulator" if cfg.mt5_backend == "sim" else "MetaTrader 5"
        self._set_status("STARTING", f"Verbinde mit {label} …")
        bridge = MT5Bridge(cfg)
        self.bridge = bridge
        await bridge.connect()
        self._reset_history_for(bridge.backend)
        self._set_status("STARTING", "Prüfe Symbol und Kurse …")
        await bridge.prepare_symbol()
        # Schattenhandel und Governor-Zustand (Verlustserie, Trades heute, Pausen) überstehen Neustarts;
        # Simulator und echtes Konto getrennt.
        sim = bridge.backend == "sim"
        engine = ScalpingEngine(cfg, bridge,
                                shadow_path=self.data_dir / ("shadow_sim.jsonl" if sim else "shadow.jsonl"),
                                guard_state_path=self.data_dir / ("guard_state_sim.json" if sim
                                                                  else "guard_state.json"),
                                learn_path=self._learn_path(sim))
        engine.news_provider = self.news.assess if getattr(cfg, "news_enabled", True) else None
        engine.paused = self._paused
        self.engine = engine
        self._engine_started = False
        # Erst den Tageswert aus dem Journal übernehmen, DANN zuhören: ein bereits heute erreichtes
        # Limit/Ziel ist kein neues Ereignis (sonst Mitteilung + Alarm bei jedem Neustart).
        self._seed_today(engine)
        engine.listeners.append(self._on_engine_event)
        self._set_status("STARTING", "Lade Kurshistorie und übernehme offene Positionen …")
        await engine.start()
        self._engine_started = True
        # vor "live": kein manueller Trade, automatische Einstiege erst nach dem Warm-up
        await self._reconcile_handover(engine, bridge)
        self._engine_live = True
        self._live_since = time.monotonic()
        self._fail_count = 0
        self.error = ""
        self._set_status("RUNNING", STATUS_LABELS["RUNNING"])
        log.info("Bot läuft | Backend %s | Strategie %s | %s", bridge.backend, cfg.strategy_mode, bridge.symbol)
        self._emit_event("info", f"Bot gestartet ({'Simulator' if bridge.backend == 'sim' else bridge.backend})")
        await engine.run_until_stopped()

    def _seed_today(self, engine: ScalpingEngine) -> None:
        """Heutigen realisierten Gewinn/Verlust aus dem Journal übernehmen, damit
        Tagesverlust-Limit und Tagesziel auch nach einem Neustart greifen."""
        try:
            today = self._journal().today_sum()
            if today:
                engine.state.realized_today = today
                engine._check_daily_limit()
                engine._check_daily_target()
        except Exception as exc:
            log.debug("Tageswert nicht übernommen: %r", exc)

    def _reset_history_for(self, backend: str) -> None:
        """Chart-/Equity-Historie verwerfen, wenn zwischen Simulator und MT5 gewechselt wurde
        (sonst stünden Simulator-Kurse neben echten)."""
        key = "sim" if backend == "sim" else "live"
        if self._hist_key is not None and self._hist_key != key:
            self._prices.clear()
            self._equity.clear()
            self._markers.clear()
            self._last_price_sec = 0
            self._last_equity_t = 0.0
        self._hist_key = key

    def _remember_open_positions(self, engine: ScalpingEngine, bridge: Optional[MT5Bridge]) -> None:
        """Beim Abbau der Engine: noch offene Bot-Positionen merken (für _reconcile_handover)."""
        try:
            if bridge is None or not bridge.backend:
                return
            key = "sim" if bridge.backend == "sim" else "live"
            login = getattr(engine.state.account, "login", None)
            pend = self._handover.setdefault(key, {})
            for ticket, p in list(engine._known_positions.items()):
                if ticket in engine._recorded:
                    continue
                meta = dict(engine._open_meta.get(ticket) or {})
                meta.pop("exit_reason", None)
                pend[int(ticket)] = {"pos": p, "meta": meta, "login": login}
            while len(pend) > 50:
                pend.pop(next(iter(pend)))
        except Exception as exc:  # pragma: no cover - defensiv
            log.debug("Offene Positionen nicht gemerkt: %r", exc)

    async def _reconcile_handover(self, engine: ScalpingEngine, bridge: MT5Bridge) -> None:
        """Positionen, die die letzte Engine offen zurückließ und die inzwischen geschlossen sind
        (SL/TP während Neustart, Fehler-Pause oder gestopptem Bot), nachträglich auswerten:
        Journal, Statistik und vor allem Tagesverlust-Limit/Tagesziel."""
        key = "sim" if bridge.backend == "sim" else "live"
        pend = self._handover.get(key)
        if not pend:
            return
        try:
            if engine.state.account is None:
                engine.state.account = await bridge.account()
            login = getattr(engine.state.account, "login", None)
            journaled = {t.get("ticket") for t in self._journal().trades[-1000:]}
            for ticket, item in list(pend.items()):
                old_login = item.get("login")
                if old_login is not None and login is not None and int(old_login) != int(login):
                    continue  # anderes Konto - bleibt für später gemerkt
                if ticket in engine._known_positions or ticket in engine._recorded or ticket in journaled:
                    pend.pop(ticket, None)  # noch offen (von der Engine übernommen) bzw. schon erfasst
                    continue
                result = await bridge.position_result(ticket)
                if result is None and bridge.backend == "sim":
                    pend.pop(ticket, None)  # neuer Simulator - die alte Sim-Position gibt es nicht mehr
                    continue
                if item.get("meta"):
                    engine._open_meta[ticket] = dict(item["meta"])
                log.warning("Position #%d wurde geschlossen, während der Bot nicht verbunden war – wird "
                            "nachgetragen", ticket)
                await engine._record_closed(item["pos"])
                pend.pop(ticket, None)
        except BridgeError as exc:
            log.warning("Abgleich geschlossener Positionen nicht möglich: %s", exc)
        except Exception as exc:  # pragma: no cover - darf den Start nie verhindern
            log.warning("Abgleich geschlossener Positionen fehlgeschlagen: %r", exc)

    async def _teardown_engine(self) -> None:
        engine, bridge = self.engine, self.bridge
        started = self._engine_started
        self._engine_live = False
        self._engine_started = False
        if engine is not None:
            try:
                if not self._close_on_teardown and getattr(engine.cfg, "close_on_exit", False) \
                        and dataclasses.is_dataclass(engine.cfg):
                    engine.cfg = dataclasses.replace(engine.cfg, close_on_exit=False)
            except Exception:
                pass
            engine.stop()
            if started:
                try:
                    await asyncio.wait_for(engine.shutdown(), 20)
                except asyncio.CancelledError:
                    self._remember_open_positions(engine, bridge)
                    raise
                except Exception as exc:
                    log.warning("Engine-Shutdown: %r", exc)
            # erst NACH dem Shutdown (inkl. Auswertung gerade geschlossener Trades) abhängen
            self._remember_open_positions(engine, bridge)
            try:
                engine.listeners.clear()
            except Exception:
                pass
        if bridge is not None:
            try:
                await asyncio.wait_for(bridge.close(), 5)
            except asyncio.CancelledError:
                raise
            except Exception:
                pass
        if self.engine is engine:
            self.engine = None
        if self.bridge is bridge:
            self.bridge = None

    @staticmethod
    def _describe_error(exc: BaseException) -> str:
        text = _plain(str(exc)).strip()
        unreachable = re.search(r"Socket-Brücke unter (\S+) nicht erreichbar", text)
        if unreachable and "Keine MT5-Verbindung" not in text:
            return (f"Verbindung zur MT5-Brücke verloren ({unreachable.group(1)} nicht erreichbar). "
                    "Läuft MetaTrader 5 noch?")
        if isinstance(exc, BridgeError):
            first = text.split("\n")
            lines = [ln.strip(" •") for ln in first if ln.strip() and not ln.strip().startswith(("So bekommst",
                                                                                                   "1.", "2.", "3.",
                                                                                                   "4.", "Alternativ",
                                                                                                   "Ohne MT5",
                                                                                                   "wine ", "In MT5",
                                                                                                   "und in der",
                                                                                                   "Algo Trading"))]
            text = " | ".join(lines[:4]) or text
        if not text:
            text = type(exc).__name__
        return text[:400]

    # =========================================================================
    #  MT5-Brücke (Wine-Subprozess)
    # =========================================================================
    async def _ensure_bridge(self, cfg: Any) -> None:
        host = cfg.bridge_host or "127.0.0.1"
        port = int(cfg.bridge_port)
        if await port_open(host, port):
            return
        paths_file = self.project_dir / ".mt5_paths"
        if not paths_file.exists():
            if cfg.mt5_backend == "socket":
                log.warning("MT5-Brücke läuft nicht und .mt5_paths fehlt – bitte einmal 'bash setup_mac.sh' "
                            "ausführen")
            return
        if host not in ("127.0.0.1", "localhost"):
            return
        proc = self._bridge_proc
        if proc is None or proc.poll() is not None:
            proc = self._start_bridge_proc(paths_file, port)
        t0 = time.monotonic()
        while True:
            if await port_open(host, port):
                log.info("MT5-Brücke bereit (Port %d)%s", port, self._bridge_log_hint())
                return
            if proc.poll() is not None:
                tail = self._bridge_log_tail()
                self._bridge_proc = None
                raise BridgeError("Die MT5-Brücke wurde beendet. Ist MetaTrader 5 geöffnet und im Demo-Konto "
                                  "eingeloggt? 'Algo-Handel' eingeschaltet?" + (f" Ausgabe: {tail}" if tail else ""))
            waited = time.monotonic() - t0
            if waited > BRIDGE_WAIT_SEC:
                tail = self._bridge_log_tail()
                await self._stop_bridge_proc()
                raise BridgeError(f"MT5-Brücke nach {BRIDGE_WAIT_SEC} s nicht erreichbar."
                                  + (f" Ausgabe: {tail}" if tail else ""))
            self._set_status("STARTING", f"Starte MT5-Brücke (Wine) … {waited:.0f} s")
            await asyncio.sleep(1.0)

    def _start_bridge_proc(self, paths_file: Path, port: int) -> subprocess.Popen:
        paths = parse_mt5_paths(paths_file)
        wine = paths.get("WINE", "")
        prefix = paths.get("WINEPREFIX", "")
        wine_py = paths.get("WINE_PY", "")
        if not wine or not os.path.exists(wine):
            raise BridgeError("Wine aus .mt5_paths nicht gefunden – bitte 'bash setup_mac.sh' erneut ausführen")
        if not wine_py or not os.path.exists(wine_py):
            raise BridgeError("Windows-Python aus .mt5_paths nicht gefunden – bitte 'bash setup_mac.sh' erneut "
                              "ausführen")
        cmd = [wine, wine_py, "mt5_bridge.py", "serve", "--port", str(port)]
        win_terminal = windows_terminal_path(paths.get("TERMINAL_EXE", ""), prefix)
        if win_terminal:
            cmd += ["--path", win_terminal]
        env = os.environ.copy()
        if prefix:
            env["WINEPREFIX"] = prefix
        env.update(WINEDEBUG="-all", PYTHONIOENCODING="utf-8", PYTHONUNBUFFERED="1")
        self.data_dir.mkdir(parents=True, exist_ok=True)
        log_path = self.data_dir / "bridge.log"
        with open(log_path, "wb") as fh:
            try:
                proc = subprocess.Popen(cmd, cwd=str(self.project_dir), env=env, stdin=subprocess.DEVNULL,
                                        stdout=fh, stderr=subprocess.STDOUT, start_new_session=True,
                                        close_fds=True)
            except OSError as exc:
                raise BridgeError(f"MT5-Brücke konnte nicht gestartet werden: {exc}") from exc
        self._bridge_proc = proc
        log.info("Starte MT5-Brücke (Wine, PID %d) – Log: %s", proc.pid, log_path)
        return proc

    def _bridge_log_tail(self, lines: int = 6) -> str:
        try:
            text = (self.data_dir / "bridge.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        tail = [ln.strip() for ln in text.splitlines() if ln.strip()][-lines:]
        return " | ".join(tail)[:600]

    def _bridge_log_hint(self) -> str:
        try:
            text = (self.data_dir / "bridge.log").read_text(encoding="utf-8", errors="replace")
        except OSError:
            return ""
        hits = [ln.replace("[bridge]", "").strip() for ln in text.splitlines() if "MT5 verbunden" in ln]
        return f" – {hits[-1]}" if hits else ""

    async def _stop_bridge_proc(self) -> None:
        proc, self._bridge_proc = self._bridge_proc, None
        if proc is None or proc.poll() is not None:
            return
        log.info("Beende MT5-Brücke …")
        for sig, wait in ((signal.SIGTERM, 5.0), (signal.SIGKILL, 2.0)):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                break
            except OSError:
                try:
                    proc.send_signal(sig)
                except OSError:
                    break
            deadline = time.monotonic() + wait
            while proc.poll() is None and time.monotonic() < deadline:
                await asyncio.sleep(0.1)
            if proc.poll() is not None:
                break

    # =========================================================================
    #  Hintergrund: Historie, Status-Ereignisse, Watchdog
    # =========================================================================
    async def _monitor(self) -> None:
        n = 0
        while True:
            try:
                await asyncio.sleep(1.0)
                n += 1
                self._sample()
                self._check_status_change()
                self._watchdog()
                try:
                    self._watch_news()
                except Exception as exc:  # pragma: no cover - News dürfen den Monitor nie stören
                    log.debug("News-Überwachung: %r", exc)
                if n % 30 == 0 and macos.is_macos():
                    await self._refresh_mac_status()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - Monitor darf nie sterben
                log.debug("Monitor-Fehler: %r", exc)

    def _sample(self) -> None:
        engine = self.engine
        if engine is None or not self._engine_live:
            return
        st = engine.state
        now = time.time()
        sec = int(now)
        tick = st.last_tick
        if tick is not None and st.last_tick_local and time.monotonic() - st.last_tick_local < 300 \
                and sec != self._last_price_sec:
            mid = _num((float(tick.bid) + float(tick.ask)) / 2, self._digits() + 1)
            if mid is not None and mid > 0:
                self._prices.append([sec, mid])
                self._last_price_sec = sec
        acc = st.account
        if acc is not None and (now - self._last_equity_t >= 10 or not self._equity):
            equity = _num(getattr(acc, "equity", None), 2)
            if equity is not None:
                self._equity.append([sec, equity])
                self._last_equity_t = now

    def _watchdog(self) -> None:
        engine = self.engine
        if engine is None or not self._engine_live or not self.settings["app"].get("auto_restart", True):
            return
        mono = time.monotonic()
        last = engine.state.last_tick_local or self._live_since or mono
        if mono - last < WATCHDOG_NO_TICK_SEC or mono - self._last_watchdog < WATCHDOG_MIN_INTERVAL_SEC:
            return
        if session_key() in ("WEEKEND", "ROLLOVER"):
            return
        self._last_watchdog = mono
        msg = f"Watchdog: seit {WATCHDOG_NO_TICK_SEC // 60} min keine neuen Kurse – Verbindung wird neu aufgebaut"
        log.warning(msg)
        self._emit_event("error", msg)
        self._spawn(self.restart("Watchdog", restart_bridge=True))

    async def _refresh_mac_status(self) -> None:
        loop = asyncio.get_running_loop()
        try:
            self._lid_active = await loop.run_in_executor(None, macos.lid_mode_status)
            self._autostart_active = await loop.run_in_executor(None, macos.autostart_status)
        except Exception:
            pass

    def _set_status(self, status: str, text: str) -> None:
        self.status = status
        self.status_text = text
        self._check_status_change()

    def _check_status_change(self) -> None:
        status, text = self._compute_status()
        if status != self._last_status_key:
            previous, self._last_status_key = self._last_status_key, status
            if previous is not None:
                self._emit_event("status", text, status=status, previous=previous)

    def _update_keep_awake(self) -> None:
        if self._want_running and self.settings["app"].get("keep_awake", True):
            self.keep_awake.start()
        else:
            self.keep_awake.stop()

    # =========================================================================
    #  Status / Snapshot
    # =========================================================================
    def _compute_status(self) -> Tuple[str, str]:
        engine = self.engine
        if self._engine_live and engine is not None:
            st = engine.state
            if st.halted_reason:
                return "HALTED", f"Gestoppt: {_de_text(st.halted_reason)}"
            if self._paused:
                return "PAUSED", "Pausiert – keine neuen Einstiege, offene Positionen werden weiter verwaltet"
            return "RUNNING", self._guarded_text(engine) or self._running_text(engine)
        return self.status, self.status_text

    @staticmethod
    def _guarded_text(engine: ScalpingEngine) -> str:
        """Statuszeile, wenn News-Stopp oder eine Schutz-Pause gerade neue Einstiege verhindert."""
        st = engine.state
        if str(st.status or "") == "Position offen":
            return ""
        news = st.news
        if news is not None and str(getattr(news, "level", "")).upper() == "STOPP":
            return f"Bot läuft – News-Stopp: {getattr(news, 'reason', '') or 'wichtige Nachrichten'}"
        try:
            block = engine.governor.entry_block(time.time(), None)
        except Exception:
            block = ""
        return f"Bot läuft – Schutz: {block}" if block else ""

    @staticmethod
    def _running_text(engine: ScalpingEngine) -> str:
        st = engine.state
        raw = str(st.status or "")
        if raw.startswith("Warm-up"):
            return f"Bot läuft – {raw}, sammle Marktdaten"
        if raw == "keine Ticks":
            return "Bot läuft – keine neuen Kurse (Markt geschlossen?)"
        if raw.startswith("Terminal getrennt"):
            return "Bot läuft – MT5-Terminal hat keine Verbindung zum Broker!"
        if raw == "Position offen":
            return "Bot läuft – Position offen"
        prof = st.profile
        if prof is not None and not prof.trade:
            return f"Bot läuft – {prof.label}: keine neuen Einstiege"
        if raw.startswith("aktiv - ") or raw == "GESTOPPT" or not raw:
            return "Bot läuft – " + ("analysiere Markt" if engine.adaptive else "warte auf Ausbruch")
        return "Bot läuft – " + raw.replace(" - ", " – ")

    def _digits(self) -> int:
        bridge = self.bridge
        try:
            if bridge is not None and bridge.spec is not None:
                return int(bridge.spec.digits)
        except Exception:
            pass
        return 2

    def _point(self) -> float:
        bridge = self.bridge
        try:
            if bridge is not None and bridge.spec is not None and bridge.spec.point > 0:
                return float(bridge.spec.point)
        except Exception:
            pass
        return 10 ** -self._digits()

    def _currency(self) -> str:
        engine = self.engine
        acc = engine.state.account if engine is not None else None
        return str(getattr(acc, "currency", "") or "")

    def _effective_app(self, key: str) -> Any:
        value = self.settings["app"].get(key)
        if key == "lid_mode" and self._lid_active is not None:
            return self._lid_active
        if key == "autostart_login" and self._autostart_active is not None:
            return self._autostart_active
        return value

    @staticmethod
    def _safe(fn: Callable[..., Any], *args: Any, default: Any = None) -> Any:
        try:
            return fn(*args)
        except Exception as exc:
            log.debug("Snapshot-Teil %s fehlgeschlagen: %r", getattr(fn, "__name__", fn), exc)
            return default

    def snapshot(self) -> Dict[str, Any]:
        try:
            snap = self._build_snapshot()
            snap["session_risk_pct"] = self.session_risk_pct
        except Exception as exc:  # pragma: no cover - darf nie werfen
            log.debug("Snapshot fehlgeschlagen: %r", exc)
            snap = {"status": self.status, "status_text": self.status_text, "halted_reason": "",
                    "paused": self._paused, "backend": None, "strategy": None, "symbol": "XAUUSD", "digits": 2,
                    "session": None, "account": None, "tick": None, "market": None, "scores": None,
                    "volume": None, "lot_mode": None, "positions": [], "closed": [], "stats": None,
                    "app": None, "guard": None, "news": None, "notice": str(self.settings.get("notice") or ""),
                    "uptime_sec": 0, "server_time": _now_iso(), "error": self.error or str(exc)}
        try:
            return sanitize(snap)
        except Exception:  # pragma: no cover
            return {"status": self.status, "status_text": self.status_text, "error": "Snapshot-Fehler"}

    def _build_snapshot(self) -> Dict[str, Any]:
        status, text = self._compute_status()
        engine = self.engine if self._engine_live else None
        bridge = self.bridge
        cfg = self.cfg
        env = self.settings["env"]
        backend = (bridge.backend if bridge is not None and bridge.backend else None) or env.get("MT5_BACKEND")
        symbol = (bridge.symbol if bridge is not None else None) or (cfg.symbol if cfg is not None else None) \
            or os.environ.get("SYMBOL", "").strip() or "XAUUSD"
        mono = time.monotonic()
        return {
            "status": status,
            "status_text": text,
            "halted_reason": _de_text(engine.state.halted_reason) if engine is not None else "",
            "paused": self._paused,
            "backend": backend,
            "strategy": ("adaptive" if engine.adaptive else "breakout") if engine is not None
            else env.get("STRATEGY_MODE"),
            "symbol": symbol,
            "digits": self._digits(),
            "session": self._safe(self._session_info, engine),
            "account": self._safe(self._account_info, engine),
            "tick": self._safe(self._tick_info, engine),
            "market": self._safe(self._market_info, engine),
            "scores": self._safe(self._scores_info, engine),
            "volume": _num(engine.state.volume, 2) if engine is not None else None,
            "lot_mode": env.get("lot_mode"),
            "positions": self._safe(self._positions_info, engine, default=[]) or [],
            "closed": self._safe(self._closed_info, default=[]) or [],
            "stats": self._safe(self._stats_info, engine),
            "app": self._safe(self._app_info),
            "guard": self._safe(self._guard_info, engine),
            "news": self._safe(self._news_info),
            "learning": self._safe(self._learning_info),
            "ai": self._safe(self._ai_info),
            "notice": str(self.settings.get("notice") or ""),
            "uptime_sec": int(mono - self._started_mono) if self._started_mono is not None else 0,
            "server_time": datetime.now().astimezone().isoformat(timespec="seconds"),
            "error": self.error,
            "restarts": self._restarts,
            "server_uptime_sec": int(mono - self._server_started),
            "bridge_managed": self._bridge_proc is not None and self._bridge_proc.poll() is None,
        }

    @staticmethod
    def _guard_info(engine: Optional[ScalpingEngine]) -> Optional[Dict[str, Any]]:
        """Schutz-Block (TradeGovernor) - nur mit laufender Engine, sonst null."""
        if engine is None:
            return None
        return engine.guard_snapshot(time.time())

    def _news_info(self) -> Optional[Dict[str, Any]]:
        """News-Block - auch bei gestopptem Bot; null, wenn News ausgeschaltet sind."""
        if not self._news_enabled():
            return None
        return self.news.snapshot(time.time())

    def _session_info(self, engine: Optional[ScalpingEngine]) -> Dict[str, Any]:
        if engine is not None and engine.adaptive and engine.state.profile is not None:
            prof = engine.state.profile
        else:
            ts, cached = self._profile_cache
            if cached is None or time.monotonic() - ts > 1.0:
                sessions = self.settings["env"].get("TRADE_SESSIONS") or []
                allowed = frozenset(sessions) if sessions else None
                cached = current_profile(allowed=allowed)
                self._profile_cache = (time.monotonic(), cached)
            prof = cached
        return {"key": prof.key, "label": prof.label, "trade": bool(prof.trade)}

    def _account_info(self, engine: Optional[ScalpingEngine]) -> Optional[Dict[str, Any]]:
        if engine is None or engine.state.account is None:
            return None
        acc = engine.state.account
        mode = {C.ACCOUNT_TRADE_MODE_DEMO: "DEMO", 1: "CONTEST", 2: "REAL"}.get(getattr(acc, "trade_mode", -1), "?")
        login = getattr(acc, "login", None)
        return {
            "login": int(login) if login else None,
            "server": str(getattr(acc, "server", "") or ""),
            "currency": str(getattr(acc, "currency", "") or ""),
            "balance": _num(getattr(acc, "balance", None), 2),
            "equity": _num(getattr(acc, "equity", None), 2),
            "profit": _num(getattr(acc, "profit", None), 2),
            "margin_free": _num(getattr(acc, "margin_free", None), 2),
            "leverage": int(getattr(acc, "leverage", 0) or 0) or None,
            "mode": mode,
        }

    def _tick_info(self, engine: Optional[ScalpingEngine]) -> Optional[Dict[str, Any]]:
        if engine is None or engine.state.last_tick is None:
            return None
        st = engine.state
        tick = st.last_tick
        bid, ask = _num(tick.bid), _num(tick.ask)
        if bid is None or ask is None:
            return None
        return {
            "bid": bid, "ask": ask,
            "spread_pts": int(round((ask - bid) / self._point())),
            "time_msc": int(getattr(tick, "time_msc", 0) or 0),
            "age_ms": int((time.monotonic() - st.last_tick_local) * 1000) if st.last_tick_local else None,
        }

    def _market_info(self, engine: Optional[ScalpingEngine]) -> Optional[Dict[str, Any]]:
        if engine is None:
            return None
        st = engine.state
        point = self._point()
        if engine.adaptive:
            f = st.features
            if f is None:
                return None
            sc = st.scores
            return {
                "atr": _num(f.atr, 3) or None, "er": _num(f.er, 3),
                "regime": getattr(sc, "regime", None) if sc is not None else None,
                "mom_z": _num(f.mom_z, 2), "bb_z": _num(f.bb_z, 2), "flow": _num(f.imb, 3),
                "spread_mean_pts": _num(f.spread_mean / point, 1), "spread_z": _num(f.spread_z, 2),
                "hi": _num(f.hi), "lo": _num(f.lo), "ready": bool(f.ready),
            }
        det = engine.detector
        tick = st.last_tick
        return {
            "atr": None, "er": None, "regime": None, "mom_z": None, "bb_z": None, "flow": None,
            "spread_mean_pts": None, "spread_z": None, "hi": _num(det.high), "lo": _num(det.low),
            "ready": bool(tick is not None and det.warm(int(tick.time_msc))),
        }

    def _scores_info(self, engine: Optional[ScalpingEngine]) -> Optional[Dict[str, Any]]:
        if engine is None or not engine.adaptive or engine.state.scores is None:
            return None
        sc = engine.state.scores
        prof = engine.state.profile
        cfg = engine.cfg
        min_score = cfg.min_signal_score if cfg.min_signal_score is not None else prof.min_score
        return {
            "bo_long": _num(sc.bo_long, 3), "bo_short": _num(sc.bo_short, 3),
            "mr_long": _num(sc.mr_long, 3), "mr_short": _num(sc.mr_short, 3),
            "min_score": _num(min_score, 3), "blocked": str(sc.blocked or ""),
            "cost": _num(sc.cost, 3), "w_breakout": _num(prof.w_breakout, 2),
            "w_reversion": _num(prof.w_reversion, 2),
            "models": {str(m): {"long": _num(v[0], 3), "short": _num(v[1], 3)}
                       for m, v in (getattr(sc, "models", None) or {}).items()},
        }

    def _positions_info(self, engine: Optional[ScalpingEngine]) -> List[Dict[str, Any]]:
        if engine is None:
            return []
        magic = engine.cfg.magic_number
        now = datetime.now()
        out = []
        for p in list(engine.state.positions):
            meta = engine.position_meta(p.ticket)
            bot = getattr(p, "magic", None) == magic
            opened = meta.get("opened")
            age = (now - opened).total_seconds() if isinstance(opened, datetime) else None
            out.append({
                "ticket": int(p.ticket),
                "side": "BUY" if p.type == C.POSITION_TYPE_BUY else "SELL",
                "volume": _num(p.volume, 2), "price_open": _num(p.price_open),
                "price_current": _num(p.price_current), "sl": _num(p.sl), "tp": _num(p.tp),
                "profit": _num(p.profit, 2), "bot": bool(bot),
                "model": meta.get("model") or ("Bot" if bot else "Extern"),
                "age_sec": int(age) if age is not None else None,
            })
        return out

    def _closed_info(self) -> List[Dict[str, Any]]:
        trades = self._journal().trades[-CLOSED_IN_SNAPSHOT:]
        keys = ("ticket", "side", "model", "volume", "entry", "exit", "profit", "reason", "opened", "closed",
                "duration_sec", "currency")
        return [{k: t.get(k) for k in keys} for t in reversed(trades)]

    def _stats_info(self, engine: Optional[ScalpingEngine]) -> Dict[str, Any]:
        journal = self._journal()
        profits = [_num(t.get("profit")) or 0.0 for t in journal.trades]
        wins = sum(1 for p in profits if p > 0)
        losses = sum(1 for p in profits if p < 0)
        gross_win = sum(p for p in profits if p > 0)
        gross_loss = -sum(p for p in profits if p < 0)
        st = engine.state if engine is not None else None
        tto = st.tick_to_order if st is not None else None
        return {
            "trades": len(profits), "wins": wins, "losses": losses,
            "winrate": round(wins / len(profits) * 100, 1) if profits else 0.0,
            "net": round(sum(profits), 2), "today": round(journal.today_sum(), 2),
            "profit_factor": round(gross_win / gross_loss, 2) if gross_loss > 0 else None,
            "best": round(max(profits), 2) if profits else 0.0,
            "worst": round(min(profits), 2) if profits else 0.0,
            "ticks": st.ticks if st is not None else 0,
            "tick_rate": _num(st.tick_rate, 1) if st is not None else 0.0,
            "signals": st.signals if st is not None else 0,
            "skipped": dict(st.skipped) if st is not None else {},
            "latency_last_ms": _num(tto.last, 1) if tto is not None and tto.count else 0.0,
            "latency_avg_ms": _num(tto.avg, 1) if tto is not None and tto.count else 0.0,
            "latency_min_ms": _num(tto.best, 1) if tto is not None and tto.count else 0.0,
            "order_ms_avg": _num(st.order_latency.avg, 1) if st is not None and st.order_latency.count else 0.0,
        }

    def _app_info(self) -> Dict[str, Any]:
        app = self.settings["app"]
        return {
            "keep_awake": bool(app.get("keep_awake")),
            "keep_awake_active": self.keep_awake.active,
            "lid_mode": bool(self._effective_app("lid_mode")),
            "lid_mode_setting": bool(app.get("lid_mode")),
            "notifications": bool(app.get("notifications")),
            "sounds": bool(app.get("sounds")),
            "autostart_login": bool(self._effective_app("autostart_login")),
            "theme": app.get("theme") if app.get("theme") in ("dark", "light") else "dark",
            "auto_start_bot": bool(app.get("auto_start_bot")),
            "auto_restart": bool(app.get("auto_restart")),
            "telegram": self.telegram.status(),
            "is_macos": macos.is_macos(),
        }

    # =========================================================================
    #  Historie / Logs / Einstellungen / CSV
    # =========================================================================
    def history(self) -> Dict[str, Any]:
        try:
            prices = [list(p) for p in self._prices]
            equity = [list(p) for p in self._equity]
            if len(equity) > EQUITY_SEND_MAX:
                step = math.ceil(len(equity) / EQUITY_SEND_MAX)
                last = equity[-1]
                equity = equity[::step]
                if equity[-1] != last:
                    equity.append(last)
            t0 = prices[0][0] if prices else time.time() - PRICE_POINTS
            markers = [dict(m) for m in self._markers if m.get("t", 0) >= t0 - 1]
            return sanitize({"prices": prices, "equity": equity, "markers": markers})
        except Exception:  # pragma: no cover - darf nie werfen
            return {"prices": [], "equity": [], "markers": []}

    def logs(self, limit: int = LOG_LINES) -> List[Dict[str, Any]]:
        items = list(self._logs)
        return items[-limit:] if limit else items

    def public_settings(self) -> Dict[str, Any]:
        data = settings_mod.public_settings(self.settings)
        data["app"]["lid_mode"] = bool(self._effective_app("lid_mode"))
        data["app"]["autostart_login"] = bool(self._effective_app("autostart_login"))
        return sanitize(data)

    def schema(self) -> List[Dict[str, Any]]:
        return sanitize(settings_mod.schema())

    def trades_csv(self) -> str:
        """Alle geschlossenen Trades (Journal) als CSV: Semikolon, Dezimalkomma, UTF-8 mit BOM."""
        def dec(value: Any, nd: int) -> str:
            number = _num(value)
            return "" if number is None else f"{number:.{nd}f}".replace(".", ",")

        digits = self._digits()
        buf = io.StringIO()
        writer = csv.writer(buf, delimiter=";", lineterminator="\r\n")
        writer.writerow(["Ticket", "Richtung", "Modell", "Lot", "Einstieg", "Ausstieg", "Gewinn", "Währung",
                         "Grund", "Eröffnet", "Geschlossen", "Dauer (s)"])
        for t in self._journal().trades:
            writer.writerow([t.get("ticket", ""), t.get("side", ""), t.get("model", ""), dec(t.get("volume"), 2),
                             dec(t.get("entry"), digits), dec(t.get("exit"), digits), dec(t.get("profit"), 2),
                             t.get("currency", ""), t.get("reason", ""), t.get("opened") or "",
                             t.get("closed") or "", t.get("duration_sec") if t.get("duration_sec") is not None else ""])
        return "\ufeff" + buf.getvalue()
