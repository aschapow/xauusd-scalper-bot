from __future__ import annotations

# tg_notify.py - Telegram-Nachrichten aufs Handy (nur senden, keine Fernsteuerung).
#
# Was geschickt wird (einzeln in den Einstellungen "Telegram" schaltbar):
#   * jeder geschlossene Bot-Trade mit Gewinn/Verlust und dem Stand "heute"
#   * optional jeder eröffnete Trade (Methode + Auslöser)
#   * Bericht am Ende jeder Handelszone: Asien, Europa (London), USA (New York) –
#     Zonen wie im Dashboard (regime.session_key; London/NY-Überschneidung zählt zu Europa)
#   * Tagesbericht nach Handelsschluss in New York (ca. 22:45 Uhr deutscher Zeit),
#     verpasste Tagesberichte (Mac aus) werden beim nächsten Start nachgereicht
#   * wichtige Warnungen (Bot gestoppt, Kapitalgrenze, Schluss für heute)
#
# Einrichtung (2 Minuten): In Telegram @BotFather öffnen -> /newbot -> Namen wählen -> den
# Token (z. B. 123456789:AA...) in den Einstellungen eintragen. Danach dem neuen Bot einmal
# "Hallo" schreiben: Die App erkennt den Chat automatisch, speichert die Chat-ID und
# antwortet mit "Verbunden". Der Token bleibt lokal (settings.json, nur für dich lesbar) und
# wird nie angezeigt oder geloggt.
#
# Antworten (nur lesen, keine Steuerung): /status (läuft der Bot? Konto, offene Trades, heute),
# /heute (Tagesbilanz), /hilfe. Nachrichten aus fremden Chats werden ignoriert. Jeder Schritt
# (Bot gefunden, verbunden, Fehler) steht im Protokoll der App ("Telegram: …").
#
# Netz: https://api.telegram.org (Bot-API, sendMessage/getUpdates). Ausfälle stören den Bot nie;
# Nachrichten warten in einer kleinen Warteschlange (max. 50) und werden bei HTTP 429 verzögert.

import asyncio
import html
import json
import logging
import math
import os
import re
import time
from collections import deque
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Deque, Dict, List, Optional, Tuple

from regime import session_key

log = logging.getLogger("telegram")

API_URL = "https://api.telegram.org/bot{token}/{method}"
TOKEN_RX = re.compile(r"^\d{5,12}:[A-Za-z0-9_-]{30,64}$")
CHAT_RX = re.compile(r"^-?\d{1,20}$")   # nur numerische Chat-IDs (ein @Name funktioniert für Personen nicht)
LOOP_SEC = 15.0
HTTP_TIMEOUT_SEC = 12.0
POLL_TIMEOUT_SEC = 25                    # Long-Polling getUpdates (Antworten fast sofort)
QUEUE_MAX = 50
ZONE_OF_SESSION = {"ASIA": "asia", "LONDON": "eu", "OVERLAP": "eu", "NY": "us"}
ZONE_LABEL = {"asia": "Asien", "eu": "Europa (London)", "us": "USA (New York)"}
ZONE_ICON = {"asia": "🌏", "eu": "🌍", "us": "🌎"}
ZONE_ORDER = ("asia", "eu", "us")
ZONE_LOOKBACK_SEC = 12 * 3600.0
CURRENCY_SIGN = {"EUR": "€", "USD": "$", "GBP": "£", "CHF": "CHF"}
WEEKDAYS = ("Mo", "Di", "Mi", "Do", "Fr", "Sa", "So")

APP_KEYS = ("telegram_enabled", "telegram_token", "telegram_chat_id", "telegram_trades", "telegram_opened",
            "telegram_sessions", "telegram_daily", "telegram_alerts")


def zone_of(ts: float) -> Optional[str]:
    """Handelszone ("asia"/"eu"/"us") zu einem Unix-Zeitpunkt, None = Pause/Wochenende."""
    return ZONE_OF_SESSION.get(session_key(datetime.fromtimestamp(ts, timezone.utc)))


def _num(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def _de(x: float, digits: int = 2, sign: bool = False) -> str:
    s = f"{abs(x):,.{digits}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    if sign:
        return ("+" if x > 0 else "−" if x < 0 else "±") + s
    return ("−" if x < 0 else "") + s


def money(x: float, currency: str = "EUR", sign: bool = True) -> str:
    return f"{_de(x, 2, sign)} {CURRENCY_SIGN.get(str(currency).upper(), str(currency) or '€')}"


def _ts(value: Any) -> Optional[float]:
    """Journal-Zeit (ISO, lokal ohne Zone oder mit Zone) -> Unix-Sekunden."""
    if isinstance(value, (int, float)):
        return float(value)
    if isinstance(value, datetime):
        return value.timestamp()
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return None


def _side_de(side: Any) -> str:
    return "KAUF" if str(side).upper() == "BUY" else "VERKAUF" if str(side).upper() == "SELL" else str(side)


def _dur(sec: Any) -> str:
    s = _num(sec)
    if s is None:
        return ""
    m = int(round(s / 60.0))
    return f"{m} Min" if m < 60 else f"{m // 60} Std {m % 60} Min"


def summarize(trades: List[Dict[str, Any]]) -> Dict[str, Any]:
    profits = [_num(t.get("profit")) or 0.0 for t in trades]
    wins = [p for p in profits if p > 0]
    losses = [p for p in profits if p < 0]
    by_model: Dict[str, List[float]] = {}
    for t, p in zip(trades, profits):
        by_model.setdefault(str(t.get("model") or "?"), []).append(p)
    best = max(zip(profits, trades), key=lambda x: x[0], default=None)
    worst = min(zip(profits, trades), key=lambda x: x[0], default=None)
    return {"n": len(trades), "sum": sum(profits), "wins": len(wins), "losses": len(losses),
            "gross_win": sum(wins), "gross_loss": -sum(losses), "by_model": by_model,
            "best": best, "worst": worst}


class TelegramNotifier:
    """Sendet Trade-Ergebnisse und Berichte an einen Telegram-Chat. Wirft nie in den Aufrufer.

    get_app():  aktuelle App-Einstellungen (dict mit telegram_*-Feldern)
    trades():   Liste der geschlossenen Trades (Journal-Einträge, alt -> neu)
    account():  {"balance", "equity", "currency"} oder None
    running():  läuft der Bot gerade?
    is_sim():   Simulator statt echtem MT5-Konto?
    save_chat:  async Callback(chat_id) zum Speichern einer automatisch erkannten Chat-ID"""

    def __init__(self, get_app: Callable[[], Dict[str, Any]], trades: Callable[[], List[Dict[str, Any]]],
                 account: Callable[[], Optional[Dict[str, Any]]], running: Callable[[], bool],
                 is_sim: Callable[[], bool], save_chat: Optional[Callable[[str], Any]] = None,
                 state_path: Optional[Path] = None,
                 learning: Optional[Callable[[], List[str]]] = None,
                 info: Optional[Callable[[], str]] = None) -> None:
        self._get_app = get_app
        self._trades = trades
        self._account = account
        self._running = running
        self._is_sim = is_sim
        self._save_chat = save_chat
        self._learning = learning
        self._info = info
        self._poll_task: Optional["asyncio.Task[Any]"] = None
        self._chat_bad = False                     # gespeicherte Chat-ID funktioniert nicht -> neu erkennen
        self._bot_name = ""
        self._bot_token_seen = ""
        self._log_keys: Dict[str, str] = {}
        self.announce = False                      # nach Übernahme aus der .env einmal "verbunden" senden
        self._flush_lock: Optional[asyncio.Lock] = None
        self.state_path = state_path
        self._queue: Deque[Tuple[str, str]] = deque(maxlen=QUEUE_MAX)   # (Schlüssel, Text)
        self._wake: Optional[asyncio.Event] = None
        self._task: Optional["asyncio.Task[Any]"] = None
        self._session: Any = None
        self._ssl: Any = None
        self._zone: Optional[str] = None
        self._zone_ran = False                     # Bot lief in der aktuellen Zone
        self._sent: Dict[str, float] = {}
        self._update_offset: Optional[int] = None
        self._retry_at = 0.0
        self.last_ok: Optional[float] = None
        self.last_error = ""
        self._load_state()

    # ------------------------------------------------------------------ Einstellungen
    def _app(self) -> Dict[str, Any]:
        try:
            app = self._get_app() or {}
        except Exception:
            app = {}
        return app if isinstance(app, dict) else {}

    def _raw_token(self) -> str:
        """Token ohne Leerzeichen/Zeilenumbrüche (beim Kopieren aus Telegram passiert das leicht)."""
        t = re.sub(r"\s+", "", str(self._app().get("telegram_token") or ""))
        if t.lower().startswith("bot") and ":" in t:
            t = t[3:]
        return t

    def token(self) -> str:
        t = self._raw_token()
        return t if TOKEN_RX.match(t) else ""

    def chat_id(self) -> str:
        c = re.sub(r"\s+", "", str(self._app().get("telegram_chat_id") or ""))
        return c if CHAT_RX.match(c) and not self._chat_bad else ""

    def enabled(self) -> bool:
        return bool(self._app().get("telegram_enabled")) and bool(self.token())

    def ready(self) -> bool:
        return self.enabled() and bool(self.chat_id())

    def _flag(self, key: str, default: bool = True) -> bool:
        v = self._app().get(key)
        return default if v is None else bool(v)

    def status(self) -> Dict[str, Any]:
        """Für den Snapshot: eingeschaltet, verbunden, letzter Fehler (nie der Token)."""
        app = self._app()
        token_set = bool(self._raw_token())
        state = "aus"
        if bool(app.get("telegram_enabled")):
            if not token_set:
                state = "Token fehlt"
            elif not self.token() or "Token" in self.last_error:
                state = "Token ungültig"
            elif not self.chat_id():
                state = (f"wartet auf deine erste Nachricht an @{self._bot_name}" if self._bot_name
                         else "wartet auf deine erste Nachricht an den Bot")
            elif self.last_error:
                state = "Fehler"
            else:
                state = "verbunden"
        return {"enabled": bool(app.get("telegram_enabled")), "state": state, "error": self.last_error,
                "last_ok": self.last_ok, "queued": len(self._queue), "bot": self._bot_name}

    def _log_once(self, key: str, text: str, level: int = logging.INFO) -> None:
        """Zustandswechsel einmal ins Protokoll schreiben (nie den Token)."""
        if self._log_keys.get(key) == text:
            return
        self._log_keys[key] = text
        log.log(level, "Telegram: %s", text)

    # ------------------------------------------------------------------ Zustand (gesendete Berichte)
    def _load_state(self) -> None:
        if self.state_path is None:
            return
        try:
            data = json.loads(self.state_path.read_text(encoding="utf-8"))
            if isinstance(data, dict) and isinstance(data.get("sent"), dict):
                self._sent = {str(k): float(v) for k, v in data["sent"].items() if isinstance(v, (int, float))}
        except (OSError, ValueError):
            pass

    def _save_state(self) -> None:
        if self.state_path is None:
            return
        cutoff = time.time() - 10 * 86400.0
        self._sent = {k: v for k, v in self._sent.items() if v >= cutoff}
        try:
            self.state_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.state_path.with_name(self.state_path.name + ".tmp")
            tmp.write_text(json.dumps({"sent": self._sent}), encoding="utf-8")
            os.replace(str(tmp), str(self.state_path))
        except OSError as exc:
            log.debug("Telegram-Zustand nicht speicherbar: %r", exc)

    def _mark(self, key: str) -> bool:
        """True, wenn der Bericht noch nicht verschickt wurde (und merkt ihn sich)."""
        if key in self._sent:
            return False
        self._sent[key] = time.time()
        self._save_state()
        return True

    # ------------------------------------------------------------------ Lebenszyklus
    async def start(self) -> None:
        if self._task is not None:
            return
        self._wake = asyncio.Event()
        self._zone = zone_of(time.time())
        self._zone_ran = bool(self._safe(self._running, False))
        self._task = asyncio.ensure_future(self._loop())
        self._poll_task = asyncio.ensure_future(self._updates_loop())

    async def stop(self) -> None:
        poll, self._poll_task = self._poll_task, None
        if poll is not None:
            poll.cancel()
            await asyncio.gather(poll, return_exceptions=True)
        task, self._task = self._task, None
        if task is not None:
            if self.ready() and self._queue:
                try:
                    await asyncio.wait_for(self._flush(), 8.0)
                except Exception:
                    pass
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        session, self._session = self._session, None
        if session is not None:
            try:
                await session.close()
            except Exception:
                pass

    @staticmethod
    def _safe(fn: Callable[[], Any], default: Any) -> Any:
        try:
            return fn()
        except Exception:
            return default

    async def _loop(self) -> None:
        while True:
            try:
                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - Sicherheitsnetz
                log.debug("Telegram-Schleife: %r", exc)
            try:
                assert self._wake is not None
                await asyncio.wait_for(self._wake.wait(), LOOP_SEC)
            except asyncio.TimeoutError:
                pass
            if self._wake is not None:
                self._wake.clear()

    async def _tick(self) -> None:
        now = time.time()
        if self._safe(self._running, False):
            self._zone_ran = True
        zone = zone_of(now)
        if zone != self._zone:
            ended, self._zone = self._zone, zone
            ran, self._zone_ran = self._zone_ran, bool(self._safe(self._running, False))
            if ended is not None:
                self._zone_report(ended, now, ran)
                if zone is None and ended == "us":
                    self._daily_report(datetime.fromtimestamp(now).date(), late=False)
        self._catch_up_daily(now)
        if self.ready() and self._queue and now >= self._retry_at:
            await self._flush()

    # ------------------------------------------------------------------ öffentliche Ereignisse
    def _push(self, key: str, text: str) -> None:
        if not self.enabled():
            return
        self._queue.append((key, text))
        if self._wake is not None:
            self._wake.set()

    def trade_closed(self, trade: Dict[str, Any]) -> None:
        """Nach jedem geschlossenen Bot-Trade (Journal-Eintrag)."""
        try:
            if not self.enabled() or not self._flag("telegram_trades"):
                return
            profit = _num(trade.get("profit")) or 0.0
            cur = str(trade.get("currency") or "EUR")
            icon = "🟢" if profit > 0 else "🔴" if profit < 0 else "⚪️"
            entry, exit_ = _num(trade.get("entry")), _num(trade.get("exit"))
            parts = [f"{icon} <b>{html.escape(money(profit, cur))}</b> · {_side_de(trade.get('side'))} "
                     f"{html.escape(str(trade.get('model') or ''))}"]
            line = []
            vol = _num(trade.get("volume"))
            if vol is not None:
                line.append(f"{_de(vol, 2)} Lot")
            if entry is not None and exit_ is not None:
                line.append(f"{_de(entry, 2)} → {_de(exit_, 2)}")
            if trade.get("reason"):
                line.append(html.escape(str(trade.get("reason"))))
            if _dur(trade.get("duration_sec")):
                line.append(_dur(trade.get("duration_sec")))
            if line:
                parts.append(" · ".join(line))
            today = self._day_trades(date.today())
            st = summarize(today)
            day = f"Heute: {money(st['sum'], cur)} ({st['n']} Trade{'s' if st['n'] != 1 else ''})"
            acc = self._safe(self._account, None)
            if isinstance(acc, dict) and _num(acc.get("balance")) is not None:
                day += f" · Konto {money(_num(acc.get('balance')) or 0.0, acc.get('currency') or cur, sign=False)}"
            parts.append(html.escape(day))
            self._push("trade", self._sim_tag() + "\n".join(parts))
        except Exception as exc:  # pragma: no cover
            log.debug("Telegram trade_closed: %r", exc)

    def trade_opened(self, data: Dict[str, Any]) -> None:
        try:
            if not self.enabled() or not self._flag("telegram_opened", False):
                return
            why = str(data.get("why") or "")
            text = (f"▶️ {_side_de(data.get('side'))} {html.escape(str(data.get('model') or ''))} eröffnet"
                    f" · {_de(_num(data.get('volume')) or 0.0, 2)} Lot @ {_de(_num(data.get('price')) or 0.0, 2)}")
            if why:
                text += f"\nAuslöser: {html.escape(why)}"
            self._push("open", self._sim_tag() + text)
        except Exception as exc:  # pragma: no cover
            log.debug("Telegram trade_opened: %r", exc)

    def alert(self, text: str, key: str = "alert", gap: float = 600.0) -> None:
        """Wichtige Warnung (gedrosselt: gleicher key höchstens alle gap Sekunden)."""
        if not self.enabled() or not self._flag("telegram_alerts"):
            return
        k = f"alert|{key}"
        last = self._sent.get(k)
        if last is not None and time.time() - last < gap:
            return
        self._sent[k] = time.time()
        self._push("alert", self._sim_tag() + "⚠️ " + html.escape(text))

    def ai_report(self, text: str) -> None:
        """Tägliche KI-Analyse (Claude) weiterleiten – gehört zum Tagesbericht."""
        if not self.enabled() or not self._flag("telegram_daily") or not text:
            return
        self._push("ai", self._sim_tag() + "🤖 <b>KI-Analyse</b>\n" + html.escape(str(text)[:3500]))

    def _sim_tag(self) -> str:
        return "🧪 <i>Simulation</i>\n" if self._safe(self._is_sim, False) else ""

    # ------------------------------------------------------------------ Berichte
    def _all_trades(self) -> List[Dict[str, Any]]:
        out = []
        for t in self._safe(self._trades, []) or []:
            if isinstance(t, dict) and str(t.get("model") or "") != "Extern":
                ts = _ts(t.get("closed"))
                if ts is not None:
                    out.append(dict(t, _ts=ts))
        return out

    def _day_trades(self, day: date) -> List[Dict[str, Any]]:
        return [t for t in self._all_trades() if datetime.fromtimestamp(t["_ts"]).date() == day]

    def _zone_report(self, zone: str, now: float, ran: bool) -> None:
        if not self.enabled() or not self._flag("telegram_sessions"):
            return
        trades = [t for t in self._all_trades() if now - ZONE_LOOKBACK_SEC <= t["_ts"] <= now
                  and zone_of(t["_ts"]) == zone]
        if not trades and not ran:
            return                                  # Bot lief in dieser Zone gar nicht
        key = f"zone|{zone}|{datetime.fromtimestamp(now).date().isoformat()}"
        if not self._mark(key):
            return
        st = summarize(trades)
        cur = str((trades[0].get("currency") if trades else "") or self._cur())
        head = f"{ZONE_ICON[zone]} <b>Sitzung {ZONE_LABEL[zone]} beendet</b>"
        if not trades:
            self._push("zone", self._sim_tag() + head + "\nKeine Trades in dieser Sitzung.")
            return
        lines = [head, self._result_line(st, cur)]
        lines += self._detail_lines(st, cur)
        today = summarize(self._day_trades(date.today()))
        lines.append(f"Heute bisher: {html.escape(money(today['sum'], cur))} ({today['n']} Trades)")
        self._push("zone", self._sim_tag() + "\n".join(lines))

    def _daily_report(self, day: date, late: bool) -> None:
        if not self.enabled() or not self._flag("telegram_daily"):
            return
        trades = self._day_trades(day)
        if not trades and late:
            return
        key = f"day|{day.isoformat()}"
        if key in self._sent:
            return
        if not trades and not self._zone_ran and not self._safe(self._running, False):
            return
        self._mark(key)
        st = summarize(trades)
        cur = str((trades[0].get("currency") if trades else "") or self._cur())
        title = f"📅 <b>Tagesbericht {WEEKDAYS[day.weekday()]} {day.strftime('%d.%m.')}</b>"
        if late:
            title += " <i>(nachgereicht)</i>"
        if not trades:
            self._push("day", self._sim_tag() + title + "\nHeute keine Trades.")
            return
        acc = self._safe(self._account, None)
        bal = _num(acc.get("balance")) if isinstance(acc, dict) else None
        pct = ""
        if bal is not None and not late and bal - st["sum"] > 0:
            pct = f" ({_de(100.0 * st['sum'] / (bal - st['sum']), 1, sign=True)} %)"
        lines = [title, self._result_line(st, cur, pct)]
        zones = []
        for z in ZONE_ORDER:
            zt = [t for t in trades if zone_of(t["_ts"]) == z]
            if zt:
                zs = summarize(zt)
                zones.append(f"{ZONE_ICON[z]} {ZONE_LABEL[z].split(' ')[0]} {money(zs['sum'], cur)} ({zs['n']})")
        if zones:
            lines.append(html.escape(" · ".join(zones)))
        lines += self._detail_lines(st, cur)
        learned = self._safe(self._learning, []) if self._learning is not None else []
        if learned:
            lines.append("🧠 Gelernt: " + html.escape(" · ".join(str(x) for x in learned[:3])))
        if bal is not None and not late:
            lines.append(f"Konto: {html.escape(money(bal, (acc or {}).get('currency') or cur, sign=False))}")
        self._push("day", self._sim_tag() + "\n".join(lines))

    def _catch_up_daily(self, now: float) -> None:
        """Verpassten Tagesbericht von gestern nachreichen (z. B. Mac war abends aus)."""
        if not self.ready() or not self._flag("telegram_daily"):
            return
        today = datetime.fromtimestamp(now).date()
        y = today - timedelta(days=1)
        if f"day|{y.isoformat()}" in self._sent:
            return
        if self._day_trades(y):
            self._daily_report(y, late=True)
        else:
            self._sent[f"day|{y.isoformat()}"] = now      # nichts nachzureichen

    def _cur(self) -> str:
        acc = self._safe(self._account, None)
        return str((acc or {}).get("currency") or "EUR") if isinstance(acc, dict) else "EUR"

    @staticmethod
    def _result_line(st: Dict[str, Any], cur: str, pct: str = "") -> str:
        n = st["n"]
        rate = f" ({round(100 * st['wins'] / n)} % Treffer)" if n else ""
        icon = "🟢" if st["sum"] > 0 else "🔴" if st["sum"] < 0 else "⚪️"
        return (f"{icon} <b>{html.escape(money(st['sum'], cur))}</b>{pct} · {n} Trade{'s' if n != 1 else ''} · "
                f"{st['wins']} Gewinner / {st['losses']} Verlierer{rate}")

    @staticmethod
    def _detail_lines(st: Dict[str, Any], cur: str) -> List[str]:
        out = []
        if st["best"] is not None and st["n"] > 1:
            (bp, bt), (wp, wt) = st["best"], st["worst"]
            out.append(html.escape(f"Bester: {money(bp, cur)} ({bt.get('model') or '?'}) · "
                                   f"Schlechtester: {money(wp, cur)} ({wt.get('model') or '?'})"))
        models = sorted(st["by_model"].items(), key=lambda kv: -abs(sum(kv[1])))[:4]
        if models:
            out.append(html.escape("Methoden: " + " · ".join(f"{m} {money(sum(v), cur)} ({len(v)})"
                                                             for m, v in models)))
        return out

    # ------------------------------------------------------------------ Netzwerk
    async def _ensure_session(self) -> Any:
        if self._session is not None and not getattr(self._session, "closed", False):
            return self._session
        import aiohttp

        if self._ssl is None:
            try:
                from news import _make_ssl_context
                self._ssl = _make_ssl_context()
            except Exception:
                self._ssl = None
        timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SEC, connect=HTTP_TIMEOUT_SEC)
        self._session = aiohttp.ClientSession(timeout=timeout, trust_env=True,
                                              headers={"User-Agent": "GoldScalper/4.0 (+demo bot)"})
        return self._session

    async def _call(self, method: str, payload: Dict[str, Any], token: Optional[str] = None,
                    timeout: Optional[float] = None) -> Dict[str, Any]:
        """Bot-API-Aufruf. Rückgabe = JSON-Antwort; Fehlertext ohne Token."""
        token = token or self.token()
        if not token:
            return {"ok": False, "description": "Kein gültiger Bot-Token"}
        try:
            session = await self._ensure_session()
            kw: Dict[str, Any] = {"json": payload}
            if self._ssl is not None:
                kw["ssl"] = self._ssl
            if timeout is not None:
                import aiohttp
                kw["timeout"] = aiohttp.ClientTimeout(total=timeout, connect=HTTP_TIMEOUT_SEC)
            async with session.post(API_URL.format(token=token, method=method), **kw) as resp:
                try:
                    data = await resp.json(content_type=None)
                except Exception:
                    data = {"ok": False, "description": f"HTTP {resp.status}"}
                if not isinstance(data, dict):
                    data = {"ok": False, "description": f"HTTP {resp.status}"}
                data.setdefault("http_status", resp.status)
                return data
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            name = type(exc).__name__
            hint = " – Zertifikat/Internet prüfen" if "SSL" in name or "Certificate" in name else ""
            return {"ok": False, "description": f"Telegram nicht erreichbar ({name}){hint}"}

    async def send_text(self, text: str, chat_id: Optional[str] = None) -> Tuple[bool, str]:
        chat = chat_id or self.chat_id()
        if not chat:
            return False, "Keine Chat-ID – schreib deinem Bot in Telegram einmal „Hallo“"
        data = await self._call("sendMessage", {"chat_id": chat, "text": text[:4000], "parse_mode": "HTML",
                                                "disable_web_page_preview": True})
        if data.get("ok"):
            self.last_ok, self.last_error = time.time(), ""
            self._log_keys.pop("send", None)
            return True, ""
        desc = str(data.get("description") or "unbekannter Fehler")[:160]
        if data.get("http_status") == 429:
            retry = _num((data.get("parameters") or {}).get("retry_after")) or 5.0
            self._retry_at = time.time() + min(120.0, retry)
        elif data.get("http_status") in (401, 404):
            desc = "Bot-Token ungültig (bitte neu aus @BotFather kopieren)"
        elif data.get("http_status") == 400 and "chat not found" in desc.lower():
            desc = "Chat nicht gefunden – schreib deinem Bot in Telegram einmal „Hallo“"
            if not chat_id:
                self._chat_bad = True              # gespeicherte Chat-ID taugt nicht -> neu erkennen
        elif data.get("http_status") == 403:
            desc = "Der Bot wurde in Telegram blockiert oder gestoppt – im Chat mit dem Bot auf „Starten“ tippen"
            if not chat_id:
                self._chat_bad = True
        self.last_error = desc
        self._log_once("send", desc, logging.WARNING)
        return False, desc

    async def _flush(self) -> None:
        if self._flush_lock is None:
            self._flush_lock = asyncio.Lock()
        async with self._flush_lock:               # nie zwei Sender gleichzeitig (Schleife + stop())
            while self._queue and time.time() >= self._retry_at:
                item = self._queue[0]
                ok, err = await self.send_text(item[1])
                if ok:
                    if self._queue and self._queue[0] is item:
                        self._queue.popleft()
                    await asyncio.sleep(0.35)      # Telegram: max. ~1 Nachricht/s je Chat
                    continue
                if self._retry_at > time.time():
                    return                          # 429: später erneut
                self._log_once("send", f"Nachricht nicht gesendet – {err}", logging.WARNING)
                if self._queue and self._queue[0] is item:
                    self._queue.popleft()           # dauerhafter Fehler: nicht endlos wiederholen
                return

    async def _updates_loop(self) -> None:
        """Long-Polling (getUpdates): Chat automatisch erkennen und auf /status, /heute, /hilfe antworten."""
        backoff = 2.0
        while True:
            try:
                if not bool(self._app().get("telegram_enabled")):
                    self._log_keys.clear()
                    await asyncio.sleep(5.0)
                    continue
                token = self.token()
                if not token:
                    raw = self._raw_token()
                    self._log_once("token", "Bot-Token ungültig – bitte den kompletten Token aus @BotFather kopieren "
                                            "(Form 123456789:AA…)" if raw else "Bot-Token fehlt (Einstellungen → "
                                            "Telegram)", logging.WARNING)
                    await asyncio.sleep(5.0)
                    continue
                if token != self._bot_token_seen:
                    if not await self._check_bot(token):
                        await asyncio.sleep(30.0)
                        continue
                ok = await self._poll_once(token)
                backoff = 2.0 if ok else min(60.0, backoff * 2.0)
                if not ok:
                    await asyncio.sleep(backoff)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - Sicherheitsnetz
                log.debug("Telegram-Abfrage: %r", exc)
                await asyncio.sleep(backoff)

    async def _check_bot(self, token: str) -> bool:
        data = await self._call("getMe", {}, token=token)
        if not data.get("ok"):
            if data.get("http_status") in (401, 404):
                self.last_error = "Bot-Token ungültig (bitte neu aus @BotFather kopieren)"
            else:
                self.last_error = str(data.get("description") or "Telegram nicht erreichbar")[:160]
            self._log_once("token", self.last_error, logging.WARNING)
            return False
        self._bot_token_seen = token
        self._bot_name = str((data.get("result") or {}).get("username") or "")
        self._update_offset = None
        self.last_error = ""
        self._log_keys.pop("token", None)
        if self.chat_id():
            self._log_once("state", f"verbunden mit Bot @{self._bot_name}")
            if self.announce:
                self.announce = False
                await self.send_text("✅ <b>Gold Scalper ist verbunden.</b>\nDu bekommst hier Gewinn/Verlust je Trade, "
                                     "einen Bericht je Handelszone (Asien, Europa, USA) und den Tagesbericht.\n\n"
                                     + self._help_text())
        else:
            self._log_once("state", f"Bot @{self._bot_name} gefunden – schreib ihm in Telegram einmal „Hallo“ "
                                    "(bzw. tippe auf „Starten“)")
        return True

    async def _poll_once(self, token: str) -> bool:
        payload: Dict[str, Any] = {"timeout": POLL_TIMEOUT_SEC, "allowed_updates": ["message"]}
        if self._update_offset is not None:
            payload["offset"] = self._update_offset
        data = await self._call("getUpdates", payload, token=token, timeout=POLL_TIMEOUT_SEC + 15.0)
        if not data.get("ok"):
            status = data.get("http_status")
            desc = str(data.get("description") or "")
            if status in (401, 404):
                self._bot_token_seen = ""
                self.last_error = "Bot-Token ungültig (bitte neu aus @BotFather kopieren)"
                self._log_once("poll", self.last_error, logging.WARNING)
            elif status == 409:
                if "webhook" in desc.lower():
                    await self._call("deleteWebhook", {}, token=token)
                    self._log_once("poll", "Webhook des Bots entfernt (die App liest die Nachrichten selbst)")
                else:
                    self._log_once("poll", "ein anderes Programm liest die Nachrichten dieses Bots (läuft die App "
                                           "zweimal?) – bitte nur eine Gold-Scalper-App laufen lassen", logging.WARNING)
            else:
                self._log_once("poll", desc[:160] or "Telegram nicht erreichbar", logging.WARNING)
            return False
        self._log_keys.pop("poll", None)
        for upd in data.get("result") or []:
            if not isinstance(upd, dict):
                continue
            uid = upd.get("update_id")
            if isinstance(uid, int):
                self._update_offset = uid + 1
            msg = upd.get("message") or {}
            chat = msg.get("chat") or {}
            if not isinstance(chat.get("id"), int):
                continue
            await self._on_message(str(chat["id"]), str(chat.get("type") or ""), str(msg.get("text") or ""))
        return True

    async def _on_message(self, chat: str, ctype: str, text: str) -> None:
        current = self.chat_id()
        if not current:
            if ctype not in ("private", "group", "supergroup"):
                return
            self._chat_bad = False
            if self._save_chat is not None:
                try:
                    res = self._save_chat(chat)
                    if asyncio.iscoroutine(res):
                        await res
                except Exception as exc:
                    self._log_once("save", f"Chat-ID konnte nicht gespeichert werden ({type(exc).__name__})",
                                   logging.WARNING)
                    return
            self._log_once("state", f"verbunden – dein Chat wurde erkannt (Bot @{self._bot_name})")
            await self.send_text("✅ <b>Gold Scalper ist verbunden.</b>\nDu bekommst hier Gewinn/Verlust je Trade, "
                                 "einen Bericht je Handelszone (Asien, Europa, USA) und den Tagesbericht.\n\n"
                                 + self._help_text(), chat_id=chat)
            return
        if chat != current:
            self._log_once("foreign", "Nachricht aus einem fremden Chat ignoriert")
            return
        await self.send_text(self._answer(text), chat_id=chat)

    @staticmethod
    def _help_text() -> str:
        return ("Das kannst du mir schreiben:\n/status – läuft der Bot? Konto, offene Trades, heute\n"
                "/heute – Tagesbilanz\n/hilfe – diese Übersicht\n"
                "<i>Steuern (Start/Stopp/Trades) geht aus Sicherheitsgründen nur in der App.</i>")

    def _answer(self, text: str) -> str:
        cmd = (text or "").strip().lower().split("@")[0]
        if cmd in ("/status", "status", "/s"):
            info = self._safe(self._info, "") if self._info is not None else ""
            return self._sim_tag() + ("📊 <b>Status</b>\n" + html.escape(str(info)) if info else "Status gerade nicht verfügbar.")
        if cmd in ("/heute", "heute", "/today", "/h"):
            trades = self._day_trades(date.today())
            st = summarize(trades)
            cur = str((trades[0].get("currency") if trades else "") or self._cur())
            if not trades:
                return self._sim_tag() + "📅 Heute noch keine abgeschlossenen Trades."
            return self._sim_tag() + "\n".join(["📅 <b>Heute bisher</b>", self._result_line(st, cur)]
                                                + self._detail_lines(st, cur))
        if cmd in ("/start", "start", "hallo", "hi", "hey", "moin", "servus"):
            return "👋 Hallo! Ich bin mit deinem Gold Scalper verbunden.\n\n" + self._help_text()
        return self._help_text()

    async def send_test(self) -> Tuple[bool, str]:
        if not self.token():
            return False, "Telegram: Bot-Token fehlt oder ist ungültig"
        if not self.chat_id():
            data = await self._call("getMe", {})
            if not data.get("ok"):
                if data.get("http_status") in (401, 404):
                    return False, "Telegram: Bot-Token ungültig – bitte den kompletten Token aus @BotFather kopieren"
                return False, f"Telegram: {str(data.get('description') or 'nicht erreichbar')[:160]}"
            name = str((data.get("result") or {}).get("username") or "")
            return True, (f"Telegram: Bot @{name} gefunden – öffne ihn in Telegram, tippe auf „Starten“ bzw. schreib "
                          "„Hallo“; die App antwortet dann mit „Verbunden“")
        ok, err = await self.send_text("🔔 Testnachricht vom Gold Scalper – Telegram ist eingerichtet.")
        return ok, ("Telegram: Testnachricht gesendet" if ok else f"Telegram: {err}")
