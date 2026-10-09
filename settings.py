from __future__ import annotations

# settings.py - Wählbare Einstellungen der Desktop-App (settings.json).
#
# Struktur der Datei (Projektordner, nicht im Git):
#
#     {"env": {"MT5_BACKEND": "socket", "COOLDOWN_SEC": 20, ...},
#      "app": {"keep_awake": true, "theme": "amber", ...}}
#
# * "env"-Felder werden beim Start des Bots als Umgebungsvariablen über
#   os.environ gelegt und mit config.load_config() validiert (gleiche Regeln
#   und ConfigError wie im Terminal-Betrieb). Die .env bleibt die Basis: Ihre
#   Werte sind die Standardwerte, die die Oberfläche anzeigt. In settings.json
#   landen nur Werte, die in der App davon abweichend gewählt wurden.
# * "app"-Felder steuern das Verhalten der App (Wachhalten, Mitteilungen, ...).
# * Zugangsdaten (MT5_LOGIN/MT5_PASSWORD/...) bleiben ausschließlich in der .env
#   und werden nie an die Oberfläche geschickt.

import copy
import json
import logging
import math
import os
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional

from config import BASE_DIR, Config, ConfigError, load_config

log = logging.getLogger("settings")

SETTINGS_FILE = BASE_DIR / "settings.json"

GROUPS = ["Verbindung", "Strategie", "Risiko & Geld", "Positions-Management", "App & Mac"]

SESSIONS = [
    {"value": "ASIA", "label": "Nacht (Asien)"},
    {"value": "LONDON", "label": "London"},
    {"value": "OVERLAP", "label": "London + New York"},
    {"value": "NY", "label": "New York"},
]

_TRUE = {"1", "true", "yes", "y", "on", "ja", "an"}
_FALSE = {"0", "false", "no", "n", "off", "nein", "aus"}


# =============================================================================
#  Standardwerte aus der aktuellen .env / os.environ
#  (config.py hat die .env beim Import bereits geladen)
# =============================================================================
def _env_raw(key: str) -> str:
    value = os.environ.get(key)
    return "" if value is None else value.strip()


def _env_float(key: str, default: float) -> float:
    raw = _env_raw(key)
    if raw == "":
        return default
    try:
        value = float(raw.replace(",", "."))
    except ValueError:
        return default
    return value if math.isfinite(value) else default


def _env_opt_float(key: str) -> Optional[float]:
    raw = _env_raw(key)
    if raw == "":
        return None
    try:
        value = float(raw.replace(",", "."))
    except ValueError:
        return None
    return value if math.isfinite(value) else None


def _env_bool(key: str, default: bool) -> bool:
    raw = _env_raw(key).lower()
    if raw in _TRUE:
        return True
    if raw in _FALSE:
        return False
    return default


def _env_sessions() -> List[str]:
    allowed = [o["value"] for o in SESSIONS]
    picked = {x.strip().upper() for x in _env_raw("TRADE_SESSIONS").split(",") if x.strip()}
    return [s for s in allowed if s in picked]


def _backend_options(current: str) -> List[Dict[str, str]]:
    options = [
        {"value": "socket", "label": "MetaTrader 5 (Brücke)"},
        {"value": "sim", "label": "Simulator (ohne MT5)"},
        {"value": "auto", "label": "Automatisch"},
    ]
    extra = {"native": "MetaTrader5-Paket (Windows)", "mt5linux": "mt5linux-Brücke"}
    if current in extra:
        options.append({"value": current, "label": extra[current]})
    return options


_LOT_RAW = _env_raw("LOT_SIZE").lower()
_BACKEND_DEFAULT = _env_raw("MT5_BACKEND").lower() or "socket"
if _BACKEND_DEFAULT not in {"socket", "sim", "auto", "native", "mt5linux"}:
    _BACKEND_DEFAULT = "socket"
_STRATEGY_DEFAULT = _env_raw("STRATEGY_MODE").lower() or "adaptive"
if _STRATEGY_DEFAULT not in {"adaptive", "breakout"}:
    _STRATEGY_DEFAULT = "adaptive"


def _field(key: str, group: str, label: str, help_text: str, ftype: str, default: Any,
           scope: str = "env", **extra: Any) -> Dict[str, Any]:
    field = {"key": key, "scope": scope, "group": group, "label": label, "help": help_text,
             "type": ftype, "default": default}
    field.update(extra)
    return field


# =============================================================================
#  SCHEMA - Reihenfolge = Anzeige-Reihenfolge in der Oberfläche
# =============================================================================
SCHEMA: List[Dict[str, Any]] = [
    # --- Verbindung -----------------------------------------------------------
    _field("MT5_BACKEND", "Verbindung", "Verbindung",
           "Woher der Bot Kurse bekommt und wohin er Orders schickt. 'MetaTrader 5 (Brücke)' startet die "
           "Wine-Brücke zur MT5-App automatisch. 'Simulator' handelt nur zum Testen mit erfundenen Kursen.",
           "select", _BACKEND_DEFAULT, options=_backend_options(_BACKEND_DEFAULT)),

    # --- Strategie --------------------------------------------------------------
    _field("STRATEGY_MODE", "Strategie", "Strategie",
           "Adaptiv: zwei Modelle (Ausbruch + Rückkehr zum Mittelwert), SL/TP passen sich der Volatilität "
           "und der Tageszeit an. Klassisch: einfacher Micro-Breakout mit festen Abständen.",
           "select", _STRATEGY_DEFAULT,
           options=[{"value": "adaptive", "label": "Adaptiv (Tag/Nacht, 2 Modelle)"},
                    {"value": "breakout", "label": "Klassischer Breakout"}]),
    _field("TRADE_SESSIONS", "Strategie", "Handelszeiten",
           "Nur in diesen Börsensitzungen neue Trades eröffnen. Keine Auswahl = in allen Sitzungen handeln.",
           "multi", _env_sessions(), options=copy.deepcopy(SESSIONS), empty_label="Alle Sitzungen"),
    _field("MIN_SIGNAL_SCORE", "Strategie", "Mindest-Signalstärke",
           "Wie sicher sich das Modell sein muss (0,30 = mutig, 0,95 = sehr wählerisch). "
           "'Auto' nimmt den passenden Wert der jeweiligen Tageszeit (ca. 0,50-0,58).",
           "number", _env_opt_float("MIN_SIGNAL_SCORE"), min=0.30, max=0.95, step=0.01, unit="",
           nullable=True, null_label="Auto (Profil)"),
    _field("COOLDOWN_SEC", "Strategie", "Pause nach einem Trade",
           "Wartezeit in Sekunden nach einem Trade, bevor ein neues Signal gehandelt wird.",
           "number", _env_float("COOLDOWN_SEC", 10.0), min=0, max=600, step=1, unit="s"),

    # --- Risiko & Geld ------------------------------------------------------------
    _field("lot_mode", "Risiko & Geld", "Positionsgröße",
           "'Max. Margin': Lot-Größe wird vor jedem Trade aus der freien Margin berechnet (Hebel inklusive). "
           "'Feste Lot-Größe': immer dieselbe Größe.",
           "select", "max" if _LOT_RAW == "max" else "fix",
           options=[{"value": "max", "label": "Max. Margin"}, {"value": "fix", "label": "Feste Lot-Größe"}]),
    _field("LOT_FIXED", "Risiko & Geld", "Feste Lot-Größe",
           "Nur bei 'Feste Lot-Größe': Lots pro Trade (0,01 = kleinste Größe).",
           "number", 0.05 if _LOT_RAW == "max" else _env_float("LOT_SIZE", 0.05),
           min=0.01, max=100, step=0.01, unit="Lot", show_if={"key": "lot_mode", "value": "fix"}),
    _field("MARGIN_USAGE", "Risiko & Geld", "Margin-Einsatz",
           "Nur bei 'Max. Margin': Anteil der freien Margin, der für einen Trade verwendet wird.",
           "number", _env_float("MARGIN_USAGE", 0.90), min=0.05, max=0.95, step=0.05, unit="%",
           percent=True, show_if={"key": "lot_mode", "value": "max"}),
    _field("EQUITY_STOP", "Risiko & Geld", "Kapital-Untergrenze",
           "Bei diesem Kontostand ist Schluss: Die Lot-Größe wird so begrenzt, dass ein Stop-Loss das Konto "
           "nie darunter bringt. Wird die Grenze erreicht, schließt der Bot alles und handelt nicht mehr. "
           "Betrag in Kontowährung, 0 = aus.",
           "number", _env_float("EQUITY_STOP", 0.0), min=0, max=None, step=10, unit="€"),
    _field("DAILY_LOSS_LIMIT", "Risiko & Geld", "Tagesverlust-Limit",
           "Erreicht der heutige Verlust diesen Betrag, eröffnet der Bot bis morgen keine neuen Trades. "
           "0 = aus.",
           "number", _env_float("DAILY_LOSS_LIMIT", 75.0), min=0, max=None, step=5, unit="€"),
    _field("DAILY_PROFIT_TARGET", "Risiko & Geld", "Tagesziel",
           "Erreicht der heutige Gewinn diesen Betrag, macht der Bot für heute Feierabend (keine neuen Trades). "
           "0 = aus.",
           "number", _env_float("DAILY_PROFIT_TARGET", 0.0), min=0, max=None, step=5, unit="€"),
    _field("MAX_SPREAD_POINTS", "Risiko & Geld", "Max. Spread (hart)",
           "Absolute Obergrenze für den Spread in Points. Darüber wird nie eingestiegen.",
           "number", _env_float("MAX_SPREAD_POINTS", 150.0), min=10, max=500, step=1, unit="Pkt"),
    _field("MAX_COST_RATIO", "Risiko & Geld", "Max. Spread-Kosten",
           "Wie viel des Kursziels der Spread höchstens 'auffressen' darf (0,35 = 35 %). "
           "'Auto' nimmt den Wert der Tageszeit (Nacht 35 %, Tag 25 %).",
           "number", _env_opt_float("MAX_COST_RATIO"), min=0.05, max=0.8, step=0.05, unit="%",
           percent=True, nullable=True, null_label="Auto (Profil)"),

    # --- Positions-Management --------------------------------------------------------
    _field("BREAKEVEN_ENABLED", "Positions-Management", "Einstand sichern",
           "Stop-Loss auf den Einstiegskurs ziehen, sobald der Trade genug im Plus ist.",
           "bool", _env_bool("BREAKEVEN_ENABLED", True)),
    _field("TRAILING_ENABLED", "Positions-Management", "Trailing-Stop",
           "Stop-Loss dem Kurs nachziehen, um Gewinne mitzunehmen.",
           "bool", _env_bool("TRAILING_ENABLED", True)),
    _field("TIME_STOP_ENABLED", "Positions-Management", "Zeit-Stopp",
           "Trades, die nach einigen Minuten nicht vom Fleck kommen, schließen.",
           "bool", _env_bool("TIME_STOP_ENABLED", True)),
    _field("CLOSE_ON_EXIT", "Positions-Management", "Beim Stoppen schließen",
           "Offene Bot-Positionen schließen, wenn der Bot gestoppt oder die App beendet wird. "
           "Aus: Positionen bleiben mit SL/TP beim Broker geschützt offen.",
           "bool", _env_bool("CLOSE_ON_EXIT", False)),

    # --- App & Mac ----------------------------------------------------------------------
    _field("auto_start_bot", "App & Mac", "Bot beim Öffnen starten",
           "Der Bot startet automatisch, sobald die App geöffnet wird.",
           "bool", False, scope="app"),
    _field("auto_restart", "App & Mac", "Automatischer Neustart",
           "Watchdog: Startet Bot und MT5-Brücke nach einem Absturz oder Verbindungsverlust neu.",
           "bool", True, scope="app"),
    _field("keep_awake", "App & Mac", "Mac wach halten",
           "Verhindert den Ruhezustand, solange der Bot läuft (Bildschirm darf ausgehen).",
           "bool", True, scope="app"),
    _field("lid_mode", "App & Mac", "Weiterlaufen bei zugeklapptem Deckel",
           "Der Mac schläft auch bei geschlossenem Deckel nicht ein. Erfordert das Administrator-Passwort. "
           "WARNUNG: Nur mit Netzteil und auf harter Unterlage verwenden - im geschlossenen MacBook kann es "
           "warm werden. Bleibt aktiv, bis du es hier wieder ausschaltest.",
           "bool", False, scope="app",
           warning="Nur mit Netzteil und guter Belüftung! Admin-Passwort erforderlich."),
    _field("notifications", "App & Mac", "Mitteilungen",
           "macOS-Mitteilung bei eröffneten/geschlossenen Trades und wenn der Bot stoppt.",
           "bool", True, scope="app"),
    _field("sounds", "App & Mac", "Retro-Töne",
           "Pieptöne in der Oberfläche bei Trades, Gewinn, Verlust und Alarm.",
           "bool", True, scope="app"),
    _field("autostart_login", "App & Mac", "Beim Anmelden starten",
           "Die App startet nach dem Anmelden am Mac automatisch im Hintergrund.",
           "bool", False, scope="app"),
    _field("theme", "App & Mac", "Farbschema",
           "Farbe der Bildschirmschrift.",
           "select", "green", scope="app",
           options=[{"value": "green", "label": "Phosphor Grün"}, {"value": "amber", "label": "Bernstein"},
                    {"value": "blue", "label": "Eisblau"}]),
    _field("crt_effects", "App & Mac", "Röhrenmonitor-Effekte",
           "Scanlines, Leuchten und leichtes Flimmern wie bei einem alten Monitor.",
           "bool", True, scope="app"),
]

_FIELDS: Dict[tuple, Dict[str, Any]] = {(f["scope"], f["key"]): f for f in SCHEMA}
_DEFAULTS: Dict[str, Dict[str, Any]] = {"env": {}, "app": {}}
for _f in SCHEMA:
    _DEFAULTS[_f["scope"]][_f["key"]] = copy.deepcopy(_f["default"])

_ENV_LOCK = threading.Lock()


# =============================================================================
#  Werte prüfen / umwandeln
# =============================================================================
def _fmt_num(value: Optional[float], percent: bool = False) -> str:
    if value is None:
        return "-"
    if percent:
        return f"{value * 100:g} %".replace(".", ",")
    return f"{value:g}".replace(".", ",")


def _coerce(field: Dict[str, Any], value: Any, check_range: bool = True) -> Any:
    """Wandelt einen Wert aus JSON/Oberfläche in den Typ des Feldes um.
    ValueError mit deutscher Meldung bei ungültigen Werten."""
    ftype = field["type"]
    label = field["label"]
    if ftype == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, (int, float)) and value in (0, 1):
            return bool(value)
        if isinstance(value, str):
            raw = value.strip().lower()
            if raw in _TRUE:
                return True
            if raw in _FALSE:
                return False
        raise ValueError(f"„{label}“: bitte Ein oder Aus wählen")

    if ftype == "number":
        if value is None or (isinstance(value, str) and value.strip() == ""):
            if field.get("nullable"):
                return None
            raise ValueError(f"„{label}“: bitte eine Zahl eingeben")
        if isinstance(value, bool):
            raise ValueError(f"„{label}“: bitte eine Zahl eingeben")
        if isinstance(value, str):
            raw = value.strip().replace(",", ".")
            if raw.lower() in {"auto", "null", "none"} and field.get("nullable"):
                return None
            try:
                number = float(raw)
            except ValueError:
                raise ValueError(f"„{label}“: „{value.strip()}“ ist keine gültige Zahl") from None
        elif isinstance(value, (int, float)):
            number = float(value)
        else:
            raise ValueError(f"„{label}“: bitte eine Zahl eingeben")
        if not math.isfinite(number):
            raise ValueError(f"„{label}“: bitte eine endliche Zahl eingeben")
        if check_range:
            lo, hi, pct = field.get("min"), field.get("max"), bool(field.get("percent"))
            if (lo is not None and number < lo - 1e-9) or (hi is not None and number > hi + 1e-9):
                if hi is None:
                    raise ValueError(f"„{label}“: Wert muss mindestens {_fmt_num(lo, pct)} sein")
                raise ValueError(f"„{label}“: Wert muss zwischen {_fmt_num(lo, pct)} und "
                                 f"{_fmt_num(hi, pct)} liegen")
        number = round(number, 6)
        return int(number) if number.is_integer() and abs(number) < 1e15 else number

    if ftype == "select":
        allowed = [o["value"] for o in field.get("options", [])]
        raw = str(value if value is not None else "").strip()
        for option in allowed:
            if raw.lower() == str(option).lower():
                return option
        raise ValueError(f"„{label}“: ungültige Auswahl „{raw}“")

    if ftype == "multi":
        allowed = [o["value"] for o in field.get("options", [])]
        if value is None:
            items: List[str] = []
        elif isinstance(value, str):
            items = [x.strip() for x in value.split(",") if x.strip()]
        elif isinstance(value, (list, tuple)):
            items = [str(x).strip() for x in value if str(x).strip()]
        else:
            raise ValueError(f"„{label}“: Liste erwartet")
        wanted = set()
        for item in items:
            match = next((a for a in allowed if a.lower() == item.lower()), None)
            if match is None:
                raise ValueError(f"„{label}“: unbekannter Eintrag „{item}“")
            wanted.add(match)
        return [a for a in allowed if a in wanted]

    if ftype == "text":
        return str(value if value is not None else "").strip()[:200]

    raise ValueError(f"„{label}“: unbekannter Feldtyp {ftype}")


def defaults() -> Dict[str, Dict[str, Any]]:
    """Standardwerte (env-Felder aus der .env / Umgebung beim Programmstart)."""
    return copy.deepcopy(_DEFAULTS)


def normalize(data: Any) -> Dict[str, Dict[str, Any]]:
    """Vollständige Struktur: fehlende Felder mit Standardwerten auffüllen,
    unbekannte und ungültige Einträge verwerfen."""
    result = defaults()
    if not isinstance(data, dict):
        return result
    for scope in ("env", "app"):
        section = data.get(scope)
        if not isinstance(section, dict):
            continue
        for key, value in section.items():
            field = _FIELDS.get((scope, key))
            if field is None:
                log.warning("Unbekannte Einstellung %s.%s in settings.json wird ignoriert", scope, key)
                continue
            try:
                result[scope][key] = _coerce(field, value, check_range=False)
            except ValueError as exc:
                log.warning("Ungültiger Wert in settings.json ignoriert: %s", exc)
    return result


# =============================================================================
#  Öffentliche API
# =============================================================================
def load_settings(path: Any = None) -> Dict[str, Dict[str, Any]]:
    """settings.json laden; fehlende Datei/Felder = Standardwerte. Wirft nie."""
    file = Path(path) if path else SETTINGS_FILE
    if not file.exists():
        return defaults()
    try:
        raw = json.loads(file.read_text(encoding="utf-8") or "{}")
    except (OSError, ValueError) as exc:
        log.warning("settings.json ist nicht lesbar (%s) - verwende Standardwerte", exc)
        return defaults()
    return normalize(raw)


def save_settings(path: Any, data: Dict[str, Any]) -> None:
    """Atomar speichern. env: nur Werte, die von der .env abweichen; app: alle Werte."""
    file = Path(path) if path else SETTINGS_FILE
    full = normalize(data)
    out = {
        "env": {k: v for k, v in full["env"].items() if v != _DEFAULTS["env"].get(k)},
        "app": full["app"],
    }
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    os.replace(tmp, file)


def merge_settings(current: Dict[str, Any], patch: Any) -> Dict[str, Dict[str, Any]]:
    """Änderungen (Patch {"env": {...}, "app": {...}}) übernehmen und prüfen.
    Unbekannte Bereiche/Felder und ungültige Werte -> ValueError (deutsch).
    Unveränderte Werte werden nicht erneut gegen die Grenzen geprüft."""
    result = normalize(current)
    if patch is None:
        return result
    if not isinstance(patch, dict):
        raise ValueError("Ungültige Einstellungen: Objekt mit 'env' und/oder 'app' erwartet")
    for scope, values in patch.items():
        if scope not in ("env", "app"):
            raise ValueError(f"Unbekannter Einstellungsbereich: {scope}")
        if values is None:
            continue
        if not isinstance(values, dict):
            raise ValueError(f"Ungültige Einstellungen im Bereich '{scope}': Objekt erwartet")
        for key, value in values.items():
            field = _FIELDS.get((scope, key))
            if field is None:
                raise ValueError(f"Unbekannte Einstellung: {key}")
            old = result[scope].get(key)
            loose = _coerce(field, value, check_range=False)
            if loose == old:
                continue
            result[scope][key] = _coerce(field, value, check_range=True)
    return result


def env_overlay(data: Dict[str, Any]) -> Dict[str, str]:
    """env-Felder als Strings für os.environ (lot_mode/LOT_FIXED -> LOT_SIZE)."""
    env = normalize(data)["env"]
    out: Dict[str, str] = {}
    for field in SCHEMA:
        if field["scope"] != "env":
            continue
        key = field["key"]
        if key in ("lot_mode", "LOT_FIXED"):
            continue
        value = env.get(key)
        if field["type"] == "bool":
            out[key] = "true" if value else "false"
        elif field["type"] == "multi":
            out[key] = ",".join(value or [])
        elif value is None:
            out[key] = ""
        else:
            out[key] = str(value)
    if env.get("lot_mode") == "max":
        out["LOT_SIZE"] = "max"
    else:
        out["LOT_SIZE"] = str(env.get("LOT_FIXED") or 0.05)
    return out


@contextmanager
def _environ(values: Dict[str, str]) -> Iterator[None]:
    with _ENV_LOCK:
        saved = {k: os.environ.get(k) for k in values}
        try:
            os.environ.update(values)
            yield
        finally:
            for key, old in saved.items():
                if old is None:
                    os.environ.pop(key, None)
                else:
                    os.environ[key] = old


def build_config(data: Dict[str, Any]) -> Config:
    """Config aus .env/Umgebung + Einstellungen bauen. Wirft ConfigError."""
    with _environ(env_overlay(data)):
        return load_config()


def public_settings(data: Dict[str, Any]) -> Dict[str, Dict[str, Any]]:
    """Werte für die Oberfläche - enthält keine Zugangsdaten (nur Felder aus SCHEMA)."""
    return normalize(data)


def schema() -> List[Dict[str, Any]]:
    return copy.deepcopy(SCHEMA)


__all__ = ["SCHEMA", "GROUPS", "SETTINGS_FILE", "ConfigError", "load_settings", "save_settings",
           "merge_settings", "build_config", "public_settings", "env_overlay", "defaults", "schema"]
