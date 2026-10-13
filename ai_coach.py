"""
ai_coach.py - optionale KI-Analyse mit Claude (Gold Scalper v5)

Schaut sich auf Knopfdruck (und einmal am Tag) die geschlossenen Trades der letzten Tage und die
Lern-Zusammenfassung des Bots an und schreibt auf Deutsch, was gut/schlecht lief, was der Bot schon
selbst angepasst hat und was du an den Einstellungen ändern könntest. Die KI ändert selbst NICHTS am Bot.

* Nutzt das offizielle ``anthropic``-Paket (0.x-Reihe, läuft unter Python 3.9). Es wird erst in
  ``analyze()`` geladen - der Bot läuft auch ohne das Paket.
* Übertragen werden nur Statistiken aus einer festen Liste von Feldern (keine Kontonummer, keine
  Ticket-Nummern, keine Zugangsdaten). Der API-Schlüssel wird nie geloggt oder gespeichert.
* Berichte landen in ``<data_dir>/ai_reports.jsonl`` (die letzten 30 Versuche).
* Bremse: manuell höchstens eine Analyse alle 10 Minuten, automatisch höchstens 2 Versuche pro Tag
  (mindestens 1 Stunde Abstand, nach einem Erfolg keine weiteren).
"""
from __future__ import annotations

import asyncio
import importlib
import importlib.util
import inspect
import json
import logging
import math
import os
import re
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

try:  # Handelszone eines Trades (ASIA/LONDON/OVERLAP/NY) - optional
    from regime import session_key as _session_key
except Exception:  # pragma: no cover - regime.py ist Teil des Projekts
    _session_key = None  # type: ignore[assignment]

log = logging.getLogger("ai_coach")

# --- API ---------------------------------------------------------------------------------------
AI_MODEL = "claude-opus-5-5"
AI_BETAS = ["server-side-fallback-2026-07-01"]
AI_MAX_TOKENS = 16000
AI_EFFORT = "low"
AI_BASE_URL = "https://api.anthropic.com"     # fest: ANTHROPIC_BASE_URL darf den Schlüssel nicht umleiten
AI_TIMEOUT_SEC = 180.0
AI_MAX_RETRIES = 1
AI_WAIT_SEC = 300.0                             # harte Obergrenze für den ganzen Aufruf
PRICE_PER_MTOK = {AI_MODEL: (4.0, 20.0)}        # USD je 1 Mio. Token (Eingabe, Ausgabe) - nur für den Kostenhinweis
PRICE_FALLBACK = (5.0, 25.0)                    # Ersatzmodell nach einer Ablehnung (grobe Schätzung)

# --- Berichte und Bremse ---------------------------------------------------------------------
REPORTS_FILE = "ai_reports.jsonl"
KEEP_REPORTS = 30
MAX_REPORT_CHARS = 20000
MAX_FILE_BYTES = 5 * 1024 * 1024
MANUAL_MIN_INTERVAL = 600.0
DAILY_MAX_ATTEMPTS = 2
DAILY_MIN_GAP = 3600.0

# --- Daten an die KI -----------------------------------------------------------------------
TRADE_DAYS = 3
MAX_TRADES = 150
MAX_PAYLOAD_BYTES = 40000
SESSIONS = ("ASIA", "LONDON", "OVERLAP", "NY")

# --- Texte (Deutsch) -------------------------------------------------------------------------
MSG_DISABLED = "KI-Analyse ist aus oder es fehlt der API-Schlüssel (Einstellungen → KI-Analyse)"
MSG_NO_PACKAGE = "KI-Paket fehlt – bitte install_app.sh einmal neu ausführen"
MSG_BAD_PACKAGE = "KI-Paket lässt sich nicht laden – bitte install_app.sh einmal neu ausführen"
MSG_BUSY = "Analyse läuft bereits"
MSG_MANUAL_WAIT = "Bitte noch {n} Min. warten – höchstens eine Analyse alle 10 Minuten"
MSG_DAILY_DONE = "Die Tagesanalyse für heute ist schon erledigt"
MSG_DAILY_MAX = "Heute schon {n} Versuche – die nächste Tagesanalyse kommt morgen"
MSG_DAILY_WAIT = "Nächster Versuch der Tagesanalyse frühestens in {n} Min."
MSG_REFUSAL = "Die KI hat diese Analyse abgelehnt – bitte später erneut versuchen"
MSG_EMPTY = "Keine Antwort erhalten"
MSG_TRUNCATED = " (gekürzt)"
MSG_AUTH = "API-Schlüssel ungültig"
MSG_PERMISSION = "Schlüssel hat keine Berechtigung"
MSG_RATE = "Zu viele Anfragen – später erneut"
MSG_SERVER = "Dienst gerade gestört"
MSG_REJECTED = "Anfrage abgelehnt (Code {code})"
MSG_TIMEOUT = "Zeitüberschreitung"
MSG_CONNECTION = "Keine Verbindung"
MSG_UNEXPECTED = "Unerwarteter Fehler"
COST_HINT = "Je Analyse meist wenige Cent – abgerechnet über deinen eigenen Anthropic-Schlüssel"

SYSTEM = """Du bist Coach für einen automatischen Gold-Scalping-Bot (XAUUSD), der auf einem DEMO-Konto \
bzw. im Simulator handelt. Du bekommst die Daten als JSON: Einstellungen ("einstellungen"), geschlossene \
Trades der letzten Tage ("trades": Methode, Richtung, Gewinn in Kontowährung, R falls vorhanden, \
Handelszone, Grund, Dauer, Stunde), Summen je Handelszone ("zonen") und je Methode ("methoden") sowie die \
Lern-Zusammenfassung des Bots ("lernen": Erfahrungen aus virtuell mitverfolgten Signalen und was der Bot \
daraus schon automatisch angepasst hat, "adjustments"). Handelszonen: ASIA = Asien (nachts), LONDON = \
London, OVERLAP = London und New York gleichzeitig, NY = abends (New York).

Schreib für einen Laien auf Deutsch, duze ihn, freundlich, klar und ehrlich. Drei kurze Teile:
1) Was gut und was schlecht lief – mit konkreten Zahlen (Anzahl Trades, Gewinn/Verlust, Ø R je Methode \
oder Zone).
2) Was der Bot schon selbst angepasst hat (Sperren, halber Einsatz, Stop/Ziel) – in einfachen Worten.
3) Vorschläge für die Einstellungen (Methoden an/aus, Vorsichtsstufe, Risiko pro Trade) – jeden Punkt \
klar mit „Vorschlag:“ markieren. Du änderst selbst nichts; der Nutzer entscheidet.

Regeln:
- Sei ehrlich bei kleinen Stichproben: Bei wenigen Trades oder Erfahrungen (etwa unter 30 je Methode) ist \
alles nur ein vorläufiger Hinweis. Vergangene Ergebnisse garantieren nichts für die Zukunft.
- Nenne nur Einträge mit significant=true als Befund; alles andere ist ‚möglicher Zufall'.
- Erkläre R als Anteil des Einsatzes (−0,4 R = 40 % des Einsatzes verloren).
- Halber Einsatz und Sperren sind automatische Vorsicht, keine Empfehlung zu mehr Risiko.
- Rate nie dazu, das Risiko kräftig zu erhöhen. Bei Verlusten eher vorsichtiger werden oder das Risiko \
senken; eine Erhöhung höchstens in sehr kleinen Schritten und erst nach vielen guten Trades.
- Nutze nur Zahlen aus dem JSON und erfinde nichts. Fehlen Daten (z. B. keine Trades), sag das kurz.
- Nenne keine statistischen Kennzahlen wie t-Werte oder "edge"; Anzahl, Tage und Ø R sind in Ordnung.
- Höchstens etwa 250 Wörter. Reiner Text mit kurzen Spiegelstrichen („- “), keine Tabellen, kein \
Markdown (keine #-Überschriften, kein Fettdruck). Zahlen im deutschen Format (Komma als Dezimalzeichen)."""

# Handelsmethoden: Einstellungs-Schlüssel -> Modellname (wie in signals.py / Lern-Zusammenfassung)
METHOD_NAMES = (
    ("METHOD_BREAKOUT", "Breakout"), ("METHOD_REVERSION", "Reversion"), ("METHOD_PULLBACK", "Pullback"),
    ("METHOD_RANGE", "Range-Ausbruch"), ("METHOD_SWEEP", "Liquiditäts-Sweep"),
    ("METHOD_SQUEEZE", "Squeeze-Ausbruch"), ("METHOD_TREND_DIP", "Trend-Dip"),
    ("METHOD_SESSION_MEAN", "Sitzungs-Mittel"), ("METHOD_NY_OPEN", "NY-Eröffnung"),
    ("METHOD_LEVEL", "Marken-Abpraller"), ("METHOD_INSIDE_BAR", "Inside-Bar"),
    ("METHOD_DIVERGENCE", "RSI-Divergenz"), ("METHOD_NEWS_MOMENTUM", "News-Momentum"),
    ("METHOD_NEWS_FADE", "News-Fade"),
)
NEWS_METHOD_KEYS = ("METHOD_NEWS_MOMENTUM", "METHOD_NEWS_FADE")

# Lern-Zusammenfassung: nur dokumentierte Felder (SPEC A + ADDENDUM §13). None = Zahl/Text/Liste davon.
_BUCKET = ("dict", {k: None for k in ("model", "dim", "bucket", "n", "mean_r", "t", "n_eff", "days",
                                      "significant")})
_ADJUSTMENT = ("dict", {k: None for k in ("model", "kind", "text", "n", "days", "mean_r", "confidence", "since",
                                          "impact_r", "n_blocked")})
_VARIANT = ("dict", {k: None for k in ("sl", "tp", "sl_f", "tp_f", "sl_factor", "tp_factor", "text", "mean_d",
                                       "t", "n", "n_eff", "days")})
_PER_MODEL = ("dict", {
    **{k: None for k in ("n", "exp_r", "winrate", "sl_factor", "tp_factor", "vetoes", "bonus", "half",
                         "model_note", "n_eff", "days", "exp_r_plain", "n_stopp", "live_gap_r", "n_live")},
    "probe": ("dict", {k: None for k in ("text", "k", "need")}),
    "variants_top": ("list", _VARIANT, 8),
    "be_stats": ("dict", {k: None for k in ("reached_half_then_lost", "median_t_mfe")}),
})
SUMMARY_SPEC = ("dict", {
    "experiences": None, "since": None, "n_tests": None,
    "per_model": ("map", _PER_MODEL, 20),
    "buckets_worst": ("list", _BUCKET, 8),
    "buckets_best": ("list", _BUCKET, 8),
    "p_model": ("dict", {k: None for k in ("active", "n", "need", "edge", "text")}),
    "adjustments": ("list", _ADJUSTMENT, 8),
})

_KEY_RE = re.compile(r"sk-ant-[A-Za-z0-9_\-]{8,}")
_ID_RE = re.compile(r"(?i)\b(?:login|ticket|kontonummer|konto-nr\.?|account)\b\s*[#:=]?\s*\d*")
_LONG_NUM_RE = re.compile(r"\d{5,}")


# =============================================================================================
#  Hilfsfunktionen
# =============================================================================================
class _Never(Exception):
    """Platzhalter für eine Fehlerklasse, die das installierte Paket nicht kennt (wird nie geworfen)."""


def _exc_class(mod: Any, name: str) -> type:
    cls = getattr(mod, name, None)
    if isinstance(cls, type) and issubclass(cls, BaseException):
        return cls
    return _Never


def scrub(text: Any, key: str = "") -> str:
    """API-Schlüssel (auch fremde sk-ant-…) aus einem Text entfernen."""
    s = str(text or "")
    if key and len(key) >= 8:
        s = s.replace(key, "sk-ant-…")
    return _KEY_RE.sub("sk-ant-…", s)


def _truthy(value: Any) -> bool:
    if isinstance(value, str):
        return value.strip().lower() in ("1", "true", "yes", "ja", "on")
    return bool(value) and value is not None


def _finite(value: Any) -> Optional[float]:
    if isinstance(value, bool) or value is None:
        return None
    try:
        num = float(value)
    except (TypeError, ValueError):
        return None
    return num if math.isfinite(num) else None


def _ts(value: Any) -> Optional[float]:
    """Zeitpunkt (ISO-Text, datetime oder Unix-Zeit) -> Unix-Sekunden; naive Zeiten = Ortszeit."""
    if isinstance(value, datetime):
        try:
            return value.timestamp()
        except (OverflowError, OSError, ValueError):
            return None
    num = _finite(value)
    if num is not None:
        return num / 1000.0 if num > 1e12 else num
    if isinstance(value, str) and value.strip():
        try:
            return datetime.fromisoformat(value.strip().replace("Z", "+00:00")).timestamp()
        except (ValueError, OverflowError, OSError):
            return None
    return None


def _free_text(value: Any, limit: int, key: str = "") -> str:
    """Freitext für die KI: ohne Kontonummer/Ticket/Schlüssel, gekürzt."""
    s = scrub(value, key)
    s = _ID_RE.sub("", s)
    s = _LONG_NUM_RE.sub("…", s)
    s = " ".join(s.split())
    return s[:limit]


def _clean(value: Any, spec: Any, key: str = "") -> Any:
    """Wert nach einer festen Feldliste filtern (alles Unbekannte fällt weg)."""
    if spec is None:
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)):
            num = _finite(value)
            if num is None:
                return None
            return int(num) if isinstance(value, int) else round(num, 4)
        if isinstance(value, str):
            return _free_text(value, 200, key)
        if isinstance(value, (list, tuple)):
            out = [_clean(v, None, key) for v in list(value)[:20] if not isinstance(v, (dict, list, tuple))]
            return [v for v in out if v is not None]
        return None
    kind = spec[0]
    if kind == "dict":
        if not isinstance(value, dict):
            return None
        out_d: Dict[str, Any] = {}
        for name, sub in spec[1].items():
            if name in value:
                cleaned = _clean(value[name], sub, key)
                if cleaned is not None:
                    out_d[name] = cleaned
        return out_d
    if kind == "list":
        if not isinstance(value, (list, tuple)):
            return None
        items = [_clean(v, spec[1], key) for v in list(value)[:spec[2]]]
        return [v for v in items if v is not None]
    if kind == "map":
        if not isinstance(value, dict):
            return None
        out_m: Dict[str, Any] = {}
        for name, sub_value in list(value.items())[:spec[2]]:
            cleaned = _clean(sub_value, spec[1], key)
            if cleaned is not None:
                out_m[_free_text(name, 60, key)] = cleaned
        return out_m
    return None


def _dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _de_num(value: float, digits: int = 2) -> str:
    return f"{value:.{digits}f}".replace(".", ",")


async def _aclose(client: Any) -> None:
    close = getattr(client, "close", None)
    if close is None:
        return
    try:
        res = close()
        if inspect.isawaitable(res):
            await res
    except Exception:  # pragma: no cover - Aufräumen darf nie stören
        pass


# =============================================================================================
#  AICoach
# =============================================================================================
class AICoach:
    """Optionale KI-Analyse mit Claude. Ändert nichts am Bot, schreibt nur Berichte."""

    def __init__(self, get_app: Callable[[], Dict[str, Any]], data_dir: Path,
                 summary: Callable[[], Dict[str, Any]], trades: Callable[[], List[Dict[str, Any]]],
                 is_sim: Callable[[], bool], settings: Optional[Callable[[], Dict[str, Any]]] = None) -> None:
        """``settings`` (optional): liefert die Einstellungen ({"env": {...}, "app": {...}} oder nur die
        env-Werte); daraus werden nur Vorsichtsstufe, Methoden, Risiko und Lern-Schalter übernommen."""
        self._get_app = get_app
        self.data_dir = Path(data_dir)
        self._summary = summary
        self._trades = trades
        self._is_sim = is_sim
        self._settings = settings
        self.path = self.data_dir / REPORTS_FILE
        self._now: Callable[[], float] = time.time
        self._lock: Optional[asyncio.Lock] = None
        self._lock_loop: Any = None
        self._sdk: Any = None
        self._pkg_ok: Optional[bool] = None
        self._running_since: Optional[float] = None
        self._manual_at = 0.0
        self._lines: List[Dict[str, Any]] = []
        self._load()
        for line in self._lines:
            if line.get("reason") == "manual" and not line.get("free"):
                self._manual_at = max(self._manual_at, float(line["at"]))

    # ------------------------------------------------------------------ öffentlich
    def enabled(self) -> bool:
        """Eingeschaltet UND ein API-Schlüssel ist hinterlegt."""
        app = self._app()
        return _truthy(app.get("ai_enabled")) and bool(self._key(app))

    def status(self) -> Dict[str, Any]:
        enabled = self.enabled()
        last = self._lines[-1] if self._lines else None
        error = "" if last is None or last.get("ok") else str(last.get("error") or MSG_UNEXPECTED)
        if not enabled:
            state = "aus"
        elif self._running_since is not None:
            state = "läuft …"
        elif error:
            state = f"Fehler: {error}"
        elif not self._package_present():
            error = MSG_NO_PACKAGE
            state = f"Fehler: {error}"
        else:
            state = "bereit"
        wait = max(0.0, MANUAL_MIN_INTERVAL - (self._now() - self._manual_at))
        return {"enabled": enabled, "state": state, "last_at": last.get("at") if last else None,
                "error": error, "cost_hint": self._cost_hint(), "running": self._running_since is not None,
                "next_manual_in": int(math.ceil(wait))}

    def last_report(self) -> Optional[Dict[str, Any]]:
        """Letzte erfolgreiche Analyse: {"at", "text", "reason", "model"} oder None."""
        for line in reversed(self._lines):
            if line.get("ok") and line.get("text"):
                return {"at": line["at"], "text": line["text"], "reason": line.get("reason", "manual"),
                        "model": line.get("model") or AI_MODEL}
        return None

    async def analyze(self, reason: str = "manual") -> Tuple[bool, str]:
        """Eine Analyse erstellen. Rückgabe (ok, deutscher Bericht oder Fehlermeldung). Wirft nie."""
        reason = "daily" if reason == "daily" else "manual"
        if not self.enabled():
            return False, MSG_DISABLED
        lock = self._get_lock()
        if lock.locked():
            return False, MSG_BUSY
        async with lock:
            now = self._now()
            blocked = self._gate(reason, now)
            if blocked:
                return False, blocked
            key = self._key(self._app())
            prev_manual = self._manual_at
            if reason == "manual":
                self._manual_at = now          # Bremse gilt ab dem Start (auch bei Fehlern)
            self._running_since = now
            log.info("KI-Analyse gestartet (%s)", "täglich" if reason == "daily" else "manuell")
            try:
                ok, text, meta = await self._run(key)
            except Exception as exc:  # pragma: no cover - letzte Sicherung
                log.warning("KI-Analyse: unerwarteter Fehler (%s)", type(exc).__name__)
                ok, text, meta = False, MSG_UNEXPECTED, {}
            finally:
                self._running_since = None
            text = scrub(text, key)
            if not ok and meta.get("free") and reason == "manual":
                self._manual_at = prev_manual  # nichts abgerechnet (z. B. falscher Schlüssel): gleich nochmal erlaubt
            line: Dict[str, Any] = {"at": round(now, 3), "reason": reason, "ok": bool(ok),
                                    "model": str(meta.get("model") or AI_MODEL)}
            if ok:
                line["text"] = text[:MAX_REPORT_CHARS]
                if meta.get("usage"):
                    line["usage"] = meta["usage"]
            else:
                line["error"] = text[:500]
                if meta.get("free"):
                    line["free"] = True
            self._append(line)
            if ok:
                log.info("KI-Analyse fertig (%s, %d Zeichen)", line["model"], len(line["text"]))
            return bool(ok), (line["text"] if ok else line["error"])

    def build_payload(self, now: Optional[float] = None) -> Dict[str, Any]:
        """Daten für die KI (feste Feldliste, ohne Konto-/Ticketnummern, ≤ 40 KB)."""
        key = self._key(self._app())
        now = self._now() if now is None else now
        trades, total_in_window, currency = self._trade_rows(now, key)
        payload: Dict[str, Any] = {
            "konto": "Simulation" if self._sim() else "Demo",
            "stand": datetime.fromtimestamp(now).strftime("%Y-%m-%d %H:%M"),
            "zeitraum_tage": TRADE_DAYS,
            "waehrung": currency,
            "einstellungen": self._settings_payload(),
            "gesamt": self._aggregate(trades),
            "zonen": self._group(trades, "session"),
            "methoden": self._group(trades, "model"),
            "trades_im_zeitraum": total_in_window,
            "trades": trades[-MAX_TRADES:],
            "gekürzt": total_in_window > MAX_TRADES,
            "lernen": self._summary_payload(key),
        }
        self._fit(payload)
        return payload

    # ------------------------------------------------------------------ Ablauf
    async def _run(self, key: str) -> Tuple[bool, str, Dict[str, Any]]:
        loop = asyncio.get_running_loop()
        try:
            self._sdk = await loop.run_in_executor(None, importlib.import_module, "anthropic")
            self._pkg_ok = True
        except ImportError:
            self._pkg_ok = False
            log.warning("KI-Analyse: Paket 'anthropic' fehlt")
            return False, MSG_NO_PACKAGE, {"free": True}
        except Exception as exc:
            log.warning("KI-Analyse: Paket 'anthropic' lässt sich nicht laden (%s)", type(exc).__name__)
            return False, MSG_BAD_PACKAGE, {"free": True}
        self._quiet_sdk_logs()
        try:
            payload_json = scrub(_dumps(self.build_payload()), key)
        except Exception as exc:
            log.warning("KI-Analyse: Daten nicht lesbar (%s)", type(exc).__name__)
            return False, MSG_UNEXPECTED, {"free": True}
        return await self._call(key, payload_json)

    async def _call(self, key: str, payload_json: str) -> Tuple[bool, str, Dict[str, Any]]:
        mod = self._sdk
        auth_err = _exc_class(mod, "AuthenticationError")
        perm_err = _exc_class(mod, "PermissionDeniedError")
        rate_err = _exc_class(mod, "RateLimitError")
        status_err = _exc_class(mod, "APIStatusError")
        timeout_err = _exc_class(mod, "APITimeoutError")
        conn_err = _exc_class(mod, "APIConnectionError")
        client: Any = None
        try:
            client = self._client(key)
            resp = await asyncio.wait_for(client.beta.messages.create(
                model=AI_MODEL, max_tokens=AI_MAX_TOKENS, betas=list(AI_BETAS),
                system=SYSTEM, messages=[{"role": "user", "content": payload_json}],
                extra_body={"fallbacks": "default", "output_config": {"effort": AI_EFFORT}}), AI_WAIT_SEC)
        except auth_err as exc:
            return self._failed(MSG_AUTH, exc, free=True)
        except perm_err as exc:
            return self._failed(MSG_PERMISSION, exc, free=True)
        except rate_err as exc:
            return self._failed(MSG_RATE, exc)
        except status_err as exc:
            code = getattr(exc, "status_code", None)
            code = code if isinstance(code, int) else 0
            return self._failed(MSG_SERVER if code >= 500 else MSG_REJECTED.format(code=code), exc)
        except timeout_err as exc:
            return self._failed(MSG_TIMEOUT, exc)
        except asyncio.TimeoutError as exc:
            return self._failed(MSG_TIMEOUT, exc)
        except conn_err as exc:
            return self._failed(MSG_CONNECTION, exc, free=True)
        except Exception as exc:
            return self._failed(MSG_UNEXPECTED, exc)
        finally:
            if client is not None:
                await _aclose(client)
        return self._read_response(resp)

    def _client(self, key: str) -> Any:
        """Client-Fabrik (Test-Naht: in Tests durch einen Fake ersetzt)."""
        return self._sdk.AsyncAnthropic(api_key=key.strip(), base_url=AI_BASE_URL,
                                        max_retries=AI_MAX_RETRIES, timeout=AI_TIMEOUT_SEC)

    def _read_response(self, resp: Any) -> Tuple[bool, str, Dict[str, Any]]:
        served = getattr(resp, "model", None)
        meta: Dict[str, Any] = {"model": served if isinstance(served, str) and served else AI_MODEL}
        stop = getattr(resp, "stop_reason", None)
        if stop == "refusal":
            log.warning("KI-Analyse: von der KI abgelehnt")
            return False, MSG_REFUSAL, meta
        parts: List[str] = []
        gap = False
        for block in getattr(resp, "content", None) or []:
            if getattr(block, "type", None) != "text":
                gap = bool(parts)              # Denk-/Fallback-Blöcke überspringen
                continue
            piece = getattr(block, "text", None)
            if isinstance(piece, str) and piece:
                parts.append(("\n\n" if gap else "") + piece)
                gap = False
        text = "".join(parts).strip()
        if not text:
            log.warning("KI-Analyse: leere Antwort (stop_reason=%s)", stop)
            return False, MSG_EMPTY, meta
        if stop == "max_tokens":
            text += MSG_TRUNCATED
        usage = getattr(resp, "usage", None)
        tin, tout = _finite(getattr(usage, "input_tokens", None)), _finite(getattr(usage, "output_tokens", None))
        if tin is not None and tout is not None:
            meta["usage"] = {"in": int(tin), "out": int(tout)}
        return True, text, meta

    @staticmethod
    def _failed(message: str, exc: BaseException, free: bool = False) -> Tuple[bool, str, Dict[str, Any]]:
        code = getattr(exc, "status_code", None)
        log.warning("KI-Analyse fehlgeschlagen: %s%s", type(exc).__name__,
                    f" (Code {code})" if isinstance(code, int) else "")
        return False, message, ({"free": True} if free else {})

    def _gate(self, reason: str, now: float) -> str:
        """'' = darf starten, sonst deutscher Grund."""
        if reason == "manual":
            wait = MANUAL_MIN_INTERVAL - (now - self._manual_at)
            if wait > 0:
                return MSG_MANUAL_WAIT.format(n=max(1, int(math.ceil(wait / 60.0))))
            return ""
        today = datetime.fromtimestamp(now).date()
        attempts = [ln for ln in self._lines
                    if ln.get("reason") == "daily" and datetime.fromtimestamp(ln["at"]).date() == today]
        if any(ln.get("ok") for ln in attempts):
            return MSG_DAILY_DONE
        if len(attempts) >= DAILY_MAX_ATTEMPTS:
            return MSG_DAILY_MAX.format(n=len(attempts))
        if attempts:
            wait = DAILY_MIN_GAP - (now - max(ln["at"] for ln in attempts))
            if wait > 0:
                return MSG_DAILY_WAIT.format(n=max(1, int(math.ceil(wait / 60.0))))
        return ""

    def _get_lock(self) -> asyncio.Lock:
        # Erst in der laufenden Schleife anlegen (Python 3.9 bindet Locks beim Anlegen an eine Schleife)
        loop = asyncio.get_running_loop()
        if self._lock is None or (self._lock_loop is not loop and not self._lock.locked()):
            self._lock = asyncio.Lock()
            self._lock_loop = loop
        return self._lock

    # ------------------------------------------------------------------ Daten
    def _app(self) -> Dict[str, Any]:
        try:
            app = self._get_app()
        except Exception:
            return {}
        return app if isinstance(app, dict) else {}

    @staticmethod
    def _key(app: Dict[str, Any]) -> str:
        key = app.get("ai_api_key")
        return key.strip() if isinstance(key, str) else ""

    def _sim(self) -> bool:
        try:
            return bool(self._is_sim())
        except Exception:
            return False

    def _trade_rows(self, now: float, key: str) -> Tuple[List[Dict[str, Any]], int, str]:
        try:
            raw = list(self._trades() or [])
        except Exception:
            raw = []
        since = now - TRADE_DAYS * 86400.0
        rows: List[Tuple[float, Dict[str, Any]]] = []
        currencies: Dict[str, int] = {}
        for t in raw:
            if not isinstance(t, dict) or t.get("bot") is False:
                continue
            opened, closed = _ts(t.get("opened")), _ts(t.get("closed"))
            when = closed if closed is not None else opened
            if when is None or when < since or when > now + 300:
                continue
            row = self._trade_row(t, opened, closed, key)
            if row is None:
                continue
            rows.append((when, row))
            cur = t.get("currency")
            if isinstance(cur, str) and 0 < len(cur) <= 5:
                currencies[cur] = currencies.get(cur, 0) + 1
        rows.sort(key=lambda item: item[0])
        currency = max(currencies, key=lambda c: currencies[c]) if currencies else ""
        return [r for _, r in rows], len(rows), currency

    @staticmethod
    def _trade_row(t: Dict[str, Any], opened: Optional[float], closed: Optional[float],
                   key: str) -> Optional[Dict[str, Any]]:
        profit = _finite(t.get("profit"))
        if profit is None:
            return None
        side = str(t.get("side") or "").upper()
        row: Dict[str, Any] = {"side": side if side in ("BUY", "SELL") else "?",
                               "model": _free_text(t.get("model") or "manuell", 40, key) or "manuell",
                               "profit": round(profit, 2)}
        r = _finite(t.get("r"))
        if r is None:
            r = _finite(t.get("r_budget"))
        if r is None:
            risk = _finite(t.get("risk_amount"))
            if risk is not None and risk > 0:
                r = profit / risk
        if r is not None:
            row["r"] = round(max(-20.0, min(20.0, r)), 2)
        row["reason"] = _free_text(t.get("reason"), 40, key)
        duration = _finite(t.get("duration_sec"))
        if duration is None and opened is not None and closed is not None:
            duration = closed - opened
        if duration is not None and duration >= 0:
            row["duration_sec"] = int(duration)
        if opened is not None:
            try:
                if _session_key is not None:
                    row["session"] = str(_session_key(datetime.fromtimestamp(opened, timezone.utc)))
                row["hour"] = datetime.fromtimestamp(opened).hour
            except (OverflowError, OSError, ValueError):
                pass
        return row

    @staticmethod
    def _aggregate(rows: List[Dict[str, Any]]) -> Dict[str, Any]:
        profits = [r["profit"] for r in rows]
        rs = [r["r"] for r in rows if "r" in r]
        out: Dict[str, Any] = {"n": len(rows), "profit": round(sum(profits), 2),
                               "wins": sum(1 for p in profits if p > 0), "losses": sum(1 for p in profits if p < 0)}
        if rs:
            out["mean_r"] = round(sum(rs) / len(rs), 2)
        return out

    def _group(self, rows: List[Dict[str, Any]], field: str) -> Dict[str, Any]:
        groups: Dict[str, List[Dict[str, Any]]] = {}
        for r in rows:
            name = r.get(field)
            if isinstance(name, str) and name:
                groups.setdefault(name, []).append(r)
        return {name: self._aggregate(items) for name, items in sorted(groups.items())}

    def _settings_payload(self) -> Dict[str, Any]:
        env: Dict[str, Any] = {}
        if self._settings is not None:
            try:
                data = self._settings()
            except Exception:
                data = None
            if isinstance(data, dict):
                inner = data.get("env")
                env = inner if isinstance(inner, dict) else data
        out: Dict[str, Any] = {}
        caution = env.get("CAUTION_LEVEL")
        if caution in ("normal", "vorsichtig", "sehr_vorsichtig"):
            out["caution_level"] = caution
        news_ok = _truthy(env.get("NEWS_TRADING", True))
        on, off = [], []
        for key, name in METHOD_NAMES:
            if key in env:
                active = _truthy(env.get(key)) and (news_ok or key not in NEWS_METHOD_KEYS)
                (on if active else off).append(name)
        if on or off:
            out["methods_on"], out["methods_off"] = on, off
        risk = _finite(env.get("RISK_PER_TRADE_PCT"))
        if risk is not None:
            out["risk_per_trade_pct"] = round(risk, 2)
        for src, dst in (("AUTO_RISK", "auto_risk"), ("LEARNING_ENABLED", "learning_enabled"),
                         ("LEARNING_SLTP", "learning_sltp")):
            if src in env:
                out[dst] = _truthy(env.get(src))
        if env.get("lot_mode") in ("risk", "fix", "max"):
            out["lot_mode"] = env["lot_mode"]
        return out

    def _summary_payload(self, key: str) -> Dict[str, Any]:
        try:
            raw = self._summary()
        except Exception:
            raw = None
        cleaned = _clean(raw, SUMMARY_SPEC, key) if isinstance(raw, dict) else None
        return cleaned or {}

    @staticmethod
    def _fit(payload: Dict[str, Any]) -> None:
        """Auf ≤ 40 KB kürzen: erst die ältesten Trades, dann Details der Lern-Zusammenfassung.
        Eine ungewöhnlich große Lern-Zusammenfassung wird vorher auf ihr eigenes Budget gestutzt, damit sie
        nicht alle Trades verdrängt."""
        def size(obj: Any) -> int:
            return len(_dumps(obj).encode("utf-8"))

        def per_model() -> List[Dict[str, Any]]:
            pm = payload["lernen"].get("per_model")
            return list(pm.values()) if isinstance(pm, dict) else []

        def shorten_lists() -> None:
            for pm in per_model():
                for k in ("vetoes", "bonus", "half"):
                    if isinstance(pm.get(k), list):
                        pm[k] = [str(v)[:80] for v in pm[k][:3]]

        learn_steps: List[Callable[[], Any]] = [
            lambda: [pm.pop(k, None) for pm in per_model() for k in ("variants_top", "be_stats", "probe")],
            shorten_lists,
            lambda: [payload["lernen"].pop(k, None) for k in ("buckets_best", "buckets_worst")],
            lambda: payload["lernen"].pop("per_model", None),
            lambda: payload.update(lernen={}),
        ]
        if not isinstance(payload.get("lernen"), dict):
            payload["lernen"] = {}
        done = 0
        while done < len(learn_steps) and size(payload["lernen"]) > MAX_PAYLOAD_BYTES * 0.6:
            learn_steps[done]()                             # 1) Lern-Teil höchstens ~60 % des Budgets
            done += 1
            payload["gekürzt"] = True
        trades: List[Dict[str, Any]] = payload["trades"]
        while trades and size(payload) > MAX_PAYLOAD_BYTES:   # 2) älteste Trades zuerst
            del trades[:max(1, len(trades) // 10)]
            payload["gekürzt"] = True
        for step in learn_steps[done:] + [lambda: payload.update(methoden={}, zonen={})]:   # 3) Rest
            if size(payload) <= MAX_PAYLOAD_BYTES:
                return
            step()
            payload["gekürzt"] = True

    # ------------------------------------------------------------------ Berichte
    def _load(self) -> None:
        lines: List[Dict[str, Any]] = []
        try:
            if self.path.stat().st_size > MAX_FILE_BYTES:
                log.warning("KI-Berichte: Datei zu groß – fange neu an")
                self._lines = []
                return
            with open(self.path, encoding="utf-8") as fh:
                for raw in fh:
                    try:
                        item = json.loads(raw)
                    except ValueError:
                        continue
                    if self._valid_line(item):
                        lines.append(item)
        except FileNotFoundError:
            pass
        except (OSError, ValueError) as exc:
            log.warning("KI-Berichte nicht lesbar (%s) – fange neu an", type(exc).__name__)
        self._lines = lines[-KEEP_REPORTS:]

    @staticmethod
    def _valid_line(item: Any) -> bool:
        if not isinstance(item, dict) or _finite(item.get("at")) is None:
            return False
        if item.get("reason") not in ("daily", "manual") or not isinstance(item.get("ok"), bool):
            return False
        field = "text" if item["ok"] else "error"
        return isinstance(item.get(field), str)

    def _append(self, line: Dict[str, Any]) -> None:
        self._lines.append(line)
        del self._lines[:-KEEP_REPORTS]
        tmp = self.path.with_name(f"{self.path.name}.{os.getpid()}.tmp")
        try:
            self.data_dir.mkdir(parents=True, exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as fh:
                for item in self._lines:
                    fh.write(_dumps(item) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.path)
        except (OSError, ValueError) as exc:
            log.warning("KI-Bericht nicht speicherbar (%s)", type(exc).__name__)
            try:
                tmp.unlink()
            except OSError:
                pass

    # ------------------------------------------------------------------ Sonstiges
    def _package_present(self) -> bool:
        if self._pkg_ok is None:
            try:
                self._pkg_ok = importlib.util.find_spec("anthropic") is not None
            except (ImportError, ValueError):
                self._pkg_ok = False
        return bool(self._pkg_ok)

    def _cost_hint(self) -> str:
        for line in reversed(self._lines):
            usage = line.get("usage") if line.get("ok") else None
            if isinstance(usage, dict):
                tin, tout = _finite(usage.get("in")), _finite(usage.get("out"))
                if tin is None or tout is None:
                    break
                p_in, p_out = PRICE_PER_MTOK.get(str(line.get("model")), PRICE_FALLBACK)
                usd = (tin * p_in + tout * p_out) / 1e6
                return (f"Letzte Analyse ≈ {_de_num(max(usd, 0.01))} US-$ – abgerechnet über deinen eigenen "
                        f"Anthropic-Schlüssel")
        return COST_HINT

    @staticmethod
    def _quiet_sdk_logs() -> None:
        """SDK/HTTP-Debug-Logs (enthalten den Datenblock) nie in die Log-Datei schreiben."""
        for name in ("anthropic", "httpx", "httpcore"):
            logger = logging.getLogger(name)
            if logger.level < logging.WARNING:     # auch NOTSET (erbt sonst DEBUG von der Log-Datei)
                logger.setLevel(logging.WARNING)
