from __future__ import annotations

# settings.py - Wählbare Einstellungen der Desktop-App (settings.json).
#
# Struktur der Datei (Projektordner, nicht im Git):
#
#     {"schema_version": 2,
#      "env": {"MT5_BACKEND": "socket", "CAUTION_LEVEL": "vorsichtig", ...},
#      "app": {"keep_awake": true, "theme": "dark", ...},
#      "notice": "…"}                      # optional: einmaliger Hinweis für die Oberfläche
#
# * "env"-Felder werden beim Start des Bots als Umgebungsvariablen über
#   os.environ gelegt und mit config.load_config() validiert (gleiche Regeln
#   und ConfigError wie im Terminal-Betrieb). Die .env bleibt die Basis: Ihre
#   Werte sind die Standardwerte, die die Oberfläche anzeigt. In settings.json
#   landen nur Werte, die in der App davon abweichend gewählt wurden.
# * "app"-Felder steuern das Verhalten der App (Wachhalten, Mitteilungen, ...).
# * "notice": einmaliger Hinweis (z. B. Sicherheits-Update), bis der Nutzer ihn
#   mit "Verstanden" bestätigt (POST /api/notice/ack).
# * Zugangsdaten (MT5_LOGIN/MT5_PASSWORD/...) bleiben ausschließlich in der .env
#   und werden nie an die Oberfläche geschickt oder hier gespeichert.
#
# Migration (schema_version fehlt/1 -> 2, einmalig beim Laden):
# * Farbschema green/amber/blue -> dark, crt_effects entfällt.
# * Sicherheits-Update: Steht die Positionsgröße effektiv auf "max" (aus .env oder
#   settings.json), wird auf "Risiko pro Trade" mit 1 % umgestellt, Tagesverlust-
#   Limit 3 %, Vorsichtsstufe "vorsichtig" - mit einmaligem Hinweis (notice).
# * Unbekannte Einträge alter Dateien werden verworfen und geloggt (kein Absturz).
#
# v3: neue Gruppe "Methoden" (METHOD_* + NEWS_TRADING) und AUTO_RISK / AUTO_RISK_MAX_PCT in
# "Risiko & Geld". Keine Migration nötig - fehlende Felder bekommen ihre Standardwerte.

import copy
import json
import logging
import math
import os
import re
import threading
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from config import BASE_DIR, Config, ConfigError, load_config

log = logging.getLogger("settings")

SETTINGS_FILE = BASE_DIR / "settings.json"
SCHEMA_VERSION = 2

PASSWORD_SET = "__gespeichert__"   # Platzhalter: Passwort vorhanden, wird nie an die Oberfläche geschickt
GROUPS = ["Verbindung", "Strategie", "Methoden", "Risiko & Geld", "Vorsicht & Qualität", "News",
          "Positions-Management", "Lernen", "KI-Analyse", "Telegram", "App & Mac"]

SESSIONS = [
    {"value": "ASIA", "label": "Nacht (Asien)"},
    {"value": "LONDON", "label": "London"},
    {"value": "OVERLAP", "label": "London + New York"},
    {"value": "NY", "label": "New York"},
]

CAUTION_VALUES = ("normal", "vorsichtig", "sehr_vorsichtig")
OLD_THEMES = ("green", "amber", "blue")
AUTO_STUFE = "Auto (Stufe)"

SAFETY_NOTICE = ("Sicherheits-Update: Der Bot setzt jetzt nur noch 1 % deines Kontos pro Trade aufs Spiel "
                 "(vorher bis zu 90 % Margin), handelt seltener und beachtet Nachrichten. Ändern kannst du das "
                 "unter Einstellungen → Risiko & Geld.")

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


def _env_opt_int(key: str) -> Optional[int]:
    value = _env_opt_float(key)
    return None if value is None else int(value)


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


def _env_caution() -> str:
    raw = _env_raw("CAUTION_LEVEL").lower().replace("-", "_").replace(" ", "_")
    raw = {"sehrvorsichtig": "sehr_vorsichtig"}.get(raw, raw)
    return raw if raw in CAUTION_VALUES else "vorsichtig"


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


def _lot_defaults() -> Tuple[str, float]:
    """LOT_SIZE aus der .env -> (lot_mode, feste Lot-Größe). Leer/risk = Risiko pro Trade."""
    raw = _env_raw("LOT_SIZE").lower()
    if raw in ("", "risk", "risiko"):
        return "risk", 0.05
    if raw == "max":
        return "max", 0.05
    try:
        value = float(raw.replace(",", "."))
    except ValueError:
        return "risk", 0.05
    if not math.isfinite(value) or value <= 0:
        return "risk", 0.05
    return "fix", round(value, 2)


_LOT_MODE_DEFAULT, _LOT_FIXED_DEFAULT = _lot_defaults()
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


def _auto(key: str, group: str, label: str, help_text: str, lo: float, hi: float, step: float,
          unit: str = "", as_int: bool = False) -> Dict[str, Any]:
    """Zahl, die leer bleiben darf = Wert der Vorsichtsstufe ("Auto (Stufe)")."""
    default = _env_opt_int(key) if as_int else _env_opt_float(key)
    return _field(key, group, label, help_text, "number", default, min=lo, max=hi, step=step, unit=unit,
                  nullable=True, null_label=AUTO_STUFE)


# =============================================================================
#  SCHEMA - Reihenfolge = Anzeige-Reihenfolge in der Oberfläche
# =============================================================================
SCHEMA: List[Dict[str, Any]] = [
    # --- Verbindung -----------------------------------------------------------
    _field("MT5_BACKEND", "Verbindung", "Verbindung",
           "Woher der Bot Kurse bekommt und wohin er Orders schickt. 'MetaTrader 5 (Brücke)' startet die "
           "Wine-Brücke zur MT5-App automatisch. 'Simulator' handelt nur zum Testen mit erfundenen Kursen.",
           "select", _BACKEND_DEFAULT, options=_backend_options(_BACKEND_DEFAULT)),
    _field("account_mode", "Verbindung", "Handelskonto",
           "'Aus MetaTrader übernehmen': Der Bot handelt mit dem Konto, das gerade in der MT5-App eingeloggt "
           "ist – zum Wechseln einfach in MT5 umloggen. 'Fest eingetragen': Der Bot meldet MT5 selbst bei "
           "diesem Konto an. Hebel und Kontowährung liest der Bot immer automatisch aus dem verbundenen Konto. "
           "Es wird nur mit DEMO-Konten gehandelt.",
           "select", "fixed" if _env_raw("MT5_LOGIN") else "mt5",
           options=[{"value": "mt5", "label": "Aus MetaTrader übernehmen"},
                    {"value": "fixed", "label": "Fest eingetragenes Konto"}]),
    _field("MT5_LOGIN", "Verbindung", "Login (Kontonummer)",
           "Die Kontonummer deines MT5-Demo-Kontos, z. B. 5057183058.", "text", _env_raw("MT5_LOGIN"),
           placeholder="z. B. 5057183058", show_if={"key": "account_mode", "value": "fixed"}),
    _field("MT5_PASSWORD", "Verbindung", "Passwort",
           "Das Haupt-Passwort (nicht das Investor-Passwort). Wird nur auf diesem Mac gespeichert und nie "
           "wieder angezeigt. Leer lassen = bisheriges Passwort behalten.", "password", "",
           show_if={"key": "account_mode", "value": "fixed"}),
    _field("MT5_SERVER", "Verbindung", "Server",
           "Name des Handelsservers, wie er in MT5 beim Login steht.", "text",
           _env_raw("MT5_SERVER") or "MetaQuotes-Demo", placeholder="MetaQuotes-Demo",
           show_if={"key": "account_mode", "value": "fixed"}),

    # --- Strategie --------------------------------------------------------------
    _field("STRATEGY_MODE", "Strategie", "Strategie",
           "Adaptiv: mehrere Methoden (siehe 'Methoden'), die je nach Tageszeit und Nachrichtenlage "
           "ausgewählt werden; SL/TP passen sich der Volatilität an, Trendfilter und Qualitätskontrolle "
           "wirken voll. Klassisch: einfacher Micro-Breakout mit festen Abständen – dort greifen nur "
           "Trade-Limits, Verlust-Bremse und News.",
           "select", _STRATEGY_DEFAULT,
           options=[{"value": "adaptive", "label": "Adaptiv (mehrere Methoden)"},
                    {"value": "breakout", "label": "Klassischer Breakout"}]),
    _field("TRADE_SESSIONS", "Strategie", "Handelszeiten",
           "Nur in diesen Börsensitzungen neue Trades eröffnen. Keine Auswahl = in allen Sitzungen handeln.",
           "multi", _env_sessions(), options=copy.deepcopy(SESSIONS), empty_label="Alle Sitzungen"),
    _field("MIN_SIGNAL_SCORE", "Strategie", "Mindest-Signalstärke",
           "Wie sicher sich das Modell sein muss (0,30 = mutig, 0,95 = sehr wählerisch). "
           "'Auto' nimmt den passenden Wert der jeweiligen Tageszeit (ca. 0,50–0,58). Die Vorsichtsstufe "
           "schlägt zusätzlich noch etwas drauf.",
           "number", _env_opt_float("MIN_SIGNAL_SCORE"), min=0.30, max=0.95, step=0.01, unit="",
           nullable=True, null_label="Auto (Profil)"),
    _field("COOLDOWN_SEC", "Strategie", "Pause nach einem Trade",
           "Wartezeit in Sekunden nach jedem Trade, bevor ein neues Signal gehandelt wird. Nach einem "
           "Verlust gilt zusätzlich die längere 'Pause nach Verlust' (Vorsicht & Qualität).",
           "number", _env_float("COOLDOWN_SEC", 10.0), min=0, max=600, step=1, unit="s"),

    # --- Methoden (v3) -------------------------------------------------------------
    _field("METHOD_BREAKOUT", "Methoden", "Ausbruch (Breakout)",
           "Kauft, wenn der Kurs mit Schwung über das Hoch der letzten Sekunden steigt (Verkauf spiegelbildlich) "
           "– nur in Richtung des übergeordneten Trends. Tagsüber stark, nachts ruht diese Methode.",
           "bool", _env_bool("METHOD_BREAKOUT", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_REVERSION", "Methoden", "Rückkehr zum Mittelwert",
           "Handelt Übertreibungen in ruhigen Phasen zurück zum Durchschnitt, sobald die Gegenbewegung "
           "sichtbar wird. Bevorzugt nachts (dann mit halbem Einsatz).",
           "bool", _env_bool("METHOD_REVERSION", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_PULLBACK", "Methoden", "Pullback im Trend",
           "Wenn 5- und 15-Minuten-Trend in dieselbe Richtung zeigen: Einstieg nach einem Rücksetzer zur "
           "Durchschnittslinie (EMA20 M5), sobald der Kurs wieder in Trendrichtung dreht.",
           "bool", _env_bool("METHOD_PULLBACK", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_RANGE", "Methoden", "Asien-Range-Ausbruch",
           "Spanne der Nacht (00–07 Uhr London) – zwischen 07 und 10 Uhr London wird ein bestätigter Ausbruch "
           "daraus gehandelt. Höchstens 1 Trade je Tag und Richtung.",
           "bool", _env_bool("METHOD_RANGE", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_SWEEP", "Methoden", "Stop-Jagd-Umkehr (Liquiditäts-Sweep)",
           "Der Kurs sticht kurz unter das Tief (über das Hoch) von Vortag, Asien-Spanne oder letzter Stunde – dort liegen viele Stopps –, schließt aber gleich wieder zurück. Der Bot handelt die Umkehr, Stop knapp hinter der Spitze.",
           "bool", _env_bool("METHOD_SWEEP", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_SQUEEZE", "Methoden", "Ausbruch nach Ruhephase (Squeeze)",
           "Nach mindestens 10 sehr ruhigen Minuten (Bollinger-Bänder enger als Keltner-Kanal) wird der erste kräftige Ausbruch aus der Ruhe-Spanne gehandelt. Nachts ruht diese Methode.",
           "bool", _env_bool("METHOD_SQUEEZE", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_TREND_DIP", "Methoden", "Kurzer Dip im Trend (RSI-2)",
           "Wenn 5- und 15-Minuten-Trend gleich laufen: kurzer, übertriebener Rücksetzer (RSI-2 unter 10 bzw. über 90) und Drehung zurück in Trendrichtung.",
           "bool", _env_bool("METHOD_TREND_DIP", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_SESSION_MEAN", "Methoden", "Rückkehr zum Sitzungs-Mittel",
           "Entfernt sich der Kurs mehr als 2 Standardabweichungen vom Durchschnittskurs der laufenden Sitzung (Asien/London/New York) und dreht, wird die Rückkehr Richtung Mittel gehandelt – nicht an starken Trendtagen.",
           "bool", _env_bool("METHOD_SESSION_MEAN", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_NY_OPEN", "Methoden", "Ausbruch der NY-Eröffnung",
           "Spanne der ersten 15 Minuten nach der New-Yorker Börseneröffnung (09:30–09:45 NY). Bis 11:30 NY wird ein per Schlusskurs bestätigter Ausbruch gehandelt, höchstens 1 Trade je Tag und Richtung.",
           "bool", _env_bool("METHOD_NY_OPEN", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_LEVEL", "Methoden", "Abpraller an runder Marke / Pivot",
           "Runde Marken (alle 5 USD) und Pivot-Punkte des Vortags wirken oft wie Wände. Eine Kerze mit langem Docht, die an so einer Marke abprallt, löst einen Trade in Gegenrichtung aus.",
           "bool", _env_bool("METHOD_LEVEL", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_INSIDE_BAR", "Methoden", "Inside-Bar-Ausbruch (M5)",
           "Eine 5-Minuten-Kerze bleibt komplett innerhalb der vorherigen (Pause im Trend). Bricht der Kurs danach in Trendrichtung aus, steigt der Bot ein. Nur mit gleichem M5/M15-Trend.",
           "bool", _env_bool("METHOD_INSIDE_BAR", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("METHOD_DIVERGENCE", "Methoden", "RSI-Divergenz (Umkehr)",
           "Neues Tief, aber der RSI ist höher als beim letzten Tief (bzw. neues Hoch mit schwächerem RSI): die Bewegung verliert Kraft. Gehandelt wird erst, wenn der Kurs sichtbar dreht.",
           "bool", _env_bool("METHOD_DIVERGENCE", True),
           enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("NEWS_TRADING", "Methoden", "Bei News handeln",
           "An: Nach wichtigen Veröffentlichungen (z. B. US-Inflation) dürfen die beiden News-Methoden im "
           "Sperrfenster handeln – alle anderen pausieren. Vor dem Termin handelt nie jemand. "
           "Aus: wie bisher nur Pause bei News.",
           "bool", _env_bool("NEWS_TRADING", True),
           enabled_if={"STRATEGY_MODE": "adaptive", "NEWS_ENABLED": True}),
    _field("METHOD_NEWS_MOMENTUM", "Methoden", "News-Momentum",
           "2–20 Minuten nach wichtigen US-Daten: Einstieg, wenn der Kurs die Spanne der ersten 2 Minuten in "
           "Richtung der Überraschung mit Schwung verlässt. Weiter Stop-Loss, halber Einsatz.",
           "bool", _env_bool("METHOD_NEWS_MOMENTUM", True),
           enabled_if={"STRATEGY_MODE": "adaptive", "NEWS_TRADING": True}),
    _field("METHOD_NEWS_FADE", "Methoden", "News-Fade (Überreaktion)",
           "Schießt der Kurs kurz nach einer wichtigen Meldung übertrieben weit und verliert dann den Schwung, "
           "handelt der Bot einen Teil zurück. Nie gegen eine deutliche News-Tendenz, halber Einsatz.",
           "bool", _env_bool("METHOD_NEWS_FADE", True),
           enabled_if={"STRATEGY_MODE": "adaptive", "NEWS_TRADING": True}),

    # --- Risiko & Geld ------------------------------------------------------------
    _field("lot_mode", "Risiko & Geld", "Positionsgröße",
           "Wie groß jeder Trade wird. Empfohlen: 'Risiko pro Trade' – die Lot-Größe wird so gewählt, dass "
           "ein Stop-Loss höchstens den eingestellten Anteil deines Kontos kostet.",
           "select", _LOT_MODE_DEFAULT,
           options=[{"value": "risk", "label": "Risiko pro Trade (empfohlen)",
                     "help": "Ein Stop-Loss kostet höchstens x % des Kontos (bei 1.500 € und 1 % ≈ 15 €)."},
                    {"value": "fix", "label": "Feste Lot-Größe",
                     "help": "Immer dieselbe Lot-Größe – das Risiko schwankt mit dem Stop-Loss-Abstand."},
                    {"value": "max", "label": "Maximale Margin (sehr riskant!)",
                     "help": "Nutzt fast die ganze freie Margin – ein einziger Stop-Loss kann mehrere hundert "
                             "Euro kosten."}]),
    _field("RISK_PER_TRADE_PCT", "Risiko & Geld", "Risiko pro Trade",
           "So viel Prozent deines Eigenkapitals kostet ein Stop-Loss höchstens (inkl. Spread). Passt "
           "selbst die kleinste Lot-Größe nicht in dieses Budget, lässt der Bot den Trade aus – er rundet nie "
           "auf. Bei News-Vorsicht wird das Risiko halbiert.",
           "number", _env_float("RISK_PER_TRADE_PCT", 1.0), min=0.1, max=100, step=0.1, unit="%",
           show_if={"key": "lot_mode", "value": "risk"}, hidden=True),   # wird je Sitzung im Dashboard gewählt
    _field("AUTO_RISK", "Risiko & Geld", "Auto-Einsatz",
           "Bot darf Einsatz bei nachgewiesener Stärke erhöhen: Hat eine Methode im Schattenhandel mindestens "
           "10 Ergebnisse und ist dort klar positiv, rechnet der Bot mit dem halben Kelly-Anteil einen höheren "
           "Einsatz aus – nie unter deinem gewählten Einsatz und nie über die Obergrenze darunter. "
           "Die Schatten-Ergebnisse sind Vergangenheit, keine Garantie.",
           "bool", _env_bool("AUTO_RISK", True), show_if={"key": "lot_mode", "value": "risk"}),
    _field("AUTO_RISK_MAX_PCT", "Risiko & Geld", "Auto-Einsatz bis höchstens",
           "Bis zu so viel Prozent des Kontos darf der Bot je Trade selbst gehen (0,1–100 %). Die Margin und die "
           "Kapital-Untergrenze können den Einsatz zusätzlich begrenzen.",
           "number", _env_float("AUTO_RISK_MAX_PCT", 5.0), min=0.1, max=100, step=0.5, unit="%",
           show_if={"key": "lot_mode", "value": "risk"}, enabled_if={"key": "AUTO_RISK", "value": True},
           warn_above=10,
           warning="Über 10 % kann schon ein einziger Stop-Loss einen großen Teil deines Kontos kosten – "
                   "drei Verluste in Folge können das Konto halbieren. Riskant!"),
    _field("LOT_FIXED", "Risiko & Geld", "Feste Lot-Größe",
           "Lots pro Trade (0,01 = kleinste Größe). Bei Gold bewegt 1 Lot ≈ 100 USD je 1 USD Kursbewegung.",
           "number", _LOT_FIXED_DEFAULT, min=0.01, max=100, step=0.01, unit="Lot",
           show_if={"key": "lot_mode", "value": "fix"}),
    _field("MARGIN_USAGE", "Risiko & Geld", "Margin-Einsatz",
           "Anteil der freien Margin, der für einen Trade verwendet wird (Hebel inklusive). Bei 'Risiko pro "
           "Trade' wirkt dieser Wert nur noch als Obergrenze.",
           "number", _env_float("MARGIN_USAGE", 0.90), min=0.05, max=0.95, step=0.05, unit="%",
           percent=True, show_if={"key": "lot_mode", "value": "max"},
           warning="Sehr riskant: Bei 90 % Margin kostet ein einziger Stop-Loss schnell mehrere hundert Euro – "
                   "so sind die großen Tagesverluste entstanden."),
    _field("EQUITY_STOP", "Risiko & Geld", "Kapital-Untergrenze",
           "Bei diesem Kontostand ist Schluss: Die Lot-Größe wird so begrenzt, dass ein Stop-Loss das Konto "
           "nie darunter bringt. Wird die Grenze erreicht, schließt der Bot alles und handelt nicht mehr. "
           "Betrag in Kontowährung, 0 = aus.",
           "number", _env_float("EQUITY_STOP", 0.0), min=0, max=None, step=10, unit="€"),
    _field("DAILY_LOSS_LIMIT_PCT", "Risiko & Geld", "Tagesverlust-Limit (%)",
           "Erreicht der heutige realisierte Verlust diesen Anteil der Balance zu Tagesbeginn, eröffnet der "
           "Bot bis morgen keine neuen Trades (3 % von 1.500 € = 45 €). 0 = aus.",
           "number", _env_float("DAILY_LOSS_LIMIT_PCT", 3.0), min=0, max=20, step=0.5, unit="%"),
    _field("DAILY_LOSS_LIMIT", "Risiko & Geld", "Tagesverlust-Limit (Betrag)",
           "Zusätzliche Grenze als fester Betrag in Kontowährung – es gilt der kleinere der beiden Werte. "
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

    # --- Vorsicht & Qualität ---------------------------------------------------------
    _field("CAUTION_LEVEL", "Vorsicht & Qualität", "Vorsichtsstufe",
           "Legt fest, wie wählerisch der Bot ist: Mindest-Signalstärke, Bestätigungszeit, Chance/Risiko, "
           "Trades pro Stunde/Tag und Pausen nach Verlusten. Die Felder darunter auf 'Auto (Stufe)' übernehmen "
           "den Wert der Stufe. Mehr Vorsicht heißt deutlich weniger Trades – Gewinne garantiert keine Stufe.",
           "select", _env_caution(),
           options=[{"value": "normal", "label": "Normal",
                     "help": "Bis 4 Trades/Std. und 15/Tag, Pause nach 3 Verlusten in Folge."},
                    {"value": "vorsichtig", "label": "Vorsichtig (empfohlen)",
                     "help": "Bis 2 Trades/Std. und 8/Tag, strengere Signale, Modelle müssen sich erst im "
                             "Schattenhandel bewähren."},
                    {"value": "sehr_vorsichtig", "label": "Sehr vorsichtig",
                     "help": "1 Trade/Std., 4/Tag, Chance/Risiko mindestens 2 – Ausbrüche schaffen das fast "
                             "nie, oft ist tagelang kein Trade dabei."}]),
    _auto("MIN_SCORE_BONUS", "Vorsicht & Qualität", "Aufschlag Mindest-Signalstärke",
          "So viel sicherer als normal muss ein Signal sein (wird auf die Mindest-Signalstärke addiert).",
          0.0, 0.5, 0.01),
    _auto("MAX_TRADES_PER_HOUR", "Vorsicht & Qualität", "Max. Trades pro Stunde",
          "Mehr automatische Trades gibt es in 60 Minuten nicht (manuelle Trades zählen nicht mit).",
          1, 20, 1, as_int=True),
    _auto("MAX_TRADES_PER_DAY", "Vorsicht & Qualität", "Max. Trades pro Tag",
          "Mehr automatische Trades gibt es an einem Tag nicht.",
          1, 100, 1, as_int=True),
    _auto("CONFIRM_SEC", "Vorsicht & Qualität", "Bestätigungszeit",
          "So lange muss ein Signal ununterbrochen gültig bleiben, bevor gehandelt wird.",
          0, 60, 1, unit="s"),
    _auto("MIN_RR", "Vorsicht & Qualität", "Mindest-Chance/Risiko",
          "Das Kursziel muss mindestens so viel mal größer sein als der Stop-Loss (1,5 = Ziel 1,5 × SL). "
          "Das Ziel wird dafür nie künstlich vergrößert – Signale darunter werden ausgelassen.",
          0.5, 5, 0.1),
    _auto("COOLDOWN_AFTER_LOSS_MIN", "Vorsicht & Qualität", "Pause nach Verlust",
          "Wartezeit in Minuten nach einem Verlust-Trade.",
          0, 480, 1, unit="Min"),
    _auto("LOSS_STREAK_PAUSE", "Vorsicht & Qualität", "Verluste in Folge bis zur Pause",
          "Nach so vielen Verlusten in Folge macht der Bot eine längere Pause (0 = aus). Nach 3 Verlusten in "
          "Folge (bei 'Sehr vorsichtig' nach 2) ist für den Tag Schluss.",
          0, 10, 1, as_int=True),
    _auto("LOSS_PAUSE_MIN", "Vorsicht & Qualität", "Länge der Verlust-Pause",
          "So viele Minuten pausiert der Bot nach einer Verlustserie.",
          0, 720, 5, unit="Min"),
    _field("TREND_FILTER", "Vorsicht & Qualität", "Trendfilter (M5/M15)",
           "Ausbrüche nur in Richtung des übergeordneten Trends (15-Minuten-Kerzen), Rücksetzer nie gegen "
           "einen klaren Trend handeln.",
           "bool", _env_bool("TREND_FILTER", True)),
    _field("SHADOW_QUALITY", "Vorsicht & Qualität", "Qualitätskontrolle (Schattenhandel)",
           "Jedes Signal wird zuerst ohne Geld 'im Schatten' mitverfolgt. Ein Modell handelt erst echt, wenn "
           "es dort genug Ergebnisse mit positivem Schnitt hat (Anzeige 'lernt noch 3/8').",
           "bool", _env_bool("SHADOW_QUALITY", True)),

    # --- News -------------------------------------------------------------------------
    _field("NEWS_ENABLED", "News", "News beachten",
           "Wirtschaftskalender, FinancialJuice-Schlagzeilen und Trump-Posts berücksichtigen. Die Einstufung "
           "ist eine grobe Stichwort-Auswertung inoffizieller Quellen – sie macht den Bot vorsichtiger, sagt "
           "aber keine Kurse voraus.",
           "bool", _env_bool("NEWS_ENABLED", True)),
    _field("NEWS_CALENDAR", "News", "Wirtschaftskalender",
           "Wichtige US-Termine (z. B. Inflation, Arbeitsmarkt, Fed) aus dem ForexFactory-Kalender.",
           "bool", _env_bool("NEWS_CALENDAR", True), enabled_if={"key": "NEWS_ENABLED", "value": True}),
    _field("NEWS_HEADLINES", "News", "FinancialJuice-Schlagzeilen",
           "Eilmeldungen aus den Finanzmärkten (jede Minute abgefragt).",
           "bool", _env_bool("NEWS_HEADLINES", True), enabled_if={"key": "NEWS_ENABLED", "value": True}),
    _field("NEWS_TRUMP", "News", "Trump-Posts",
           "Posts von Donald Trump (Archiv-Spiegel von Truth Social, kann verzögert sein).",
           "bool", _env_bool("NEWS_TRUMP", True), enabled_if={"key": "NEWS_ENABLED", "value": True}),
    _field("NEWS_BLACKOUT_BEFORE_MIN", "News", "Sperre vor wichtigem Termin",
           "So viele Minuten vor den wichtigsten US-Terminen (Inflation, Arbeitsmarkt, Fed-Zins) keine neuen "
           "Trades. Weniger wichtige Termine bekommen automatisch kürzere Pausen (2/3 bzw. 1/3).",
           "number", _env_float("NEWS_BLACKOUT_BEFORE_MIN", 15.0), min=0, max=240, step=1, unit="Min",
           enabled_if={"key": "NEWS_ENABLED", "value": True}),
    _field("NEWS_BLACKOUT_AFTER_MIN", "News", "Sperre nach wichtigem Termin",
           "So viele Minuten nach den wichtigsten Terminen keine neuen Trades (der Kurs springt oft heftig). "
           "Weniger wichtige Termine: automatisch die Hälfte bzw. ein Drittel.",
           "number", _env_float("NEWS_BLACKOUT_AFTER_MIN", 30.0), min=0, max=240, step=1, unit="Min",
           enabled_if={"key": "NEWS_ENABLED", "value": True}),
    _field("NEWS_CLOSE_BEFORE_HIGH", "News", "Vor wichtigen Terminen schließen",
           "Offene Bot-Positionen 2 Minuten vor einem wichtigen US-Termin schließen.",
           "bool", _env_bool("NEWS_CLOSE_BEFORE_HIGH", True), enabled_if={"key": "NEWS_ENABLED", "value": True}),
    _field("NEWS_TRUMP_PAUSE_MIN", "News", "Vorsicht nach Trump-Post",
           "So viele Minuten nach einem Trump-Post vorsichtiger handeln (halbes Risiko). Bei Zöllen, Fed, China, "
           "Krieg … vorher eine kurze Pause, deren Länge der Bot je nach Inhalt berechnet (meist 2–7 Min).",
           "number", _env_float("NEWS_TRUMP_PAUSE_MIN", 20.0), min=0, max=240, step=1, unit="Min",
           enabled_if={"key": "NEWS_ENABLED", "value": True}),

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

    # --- Lernen (v5, learner.py) -------------------------------------------------------------
    _field("LEARNING_ENABLED", "Lernen", "Aus Erfahrung lernen",
           "Der Bot verfolgt jedes Signal ohne Geld mit und merkt sich, in welcher Lage welche Methode gewinnt "
           "oder verliert. Gelerntes macht ihn nur vorsichtiger: In Lagen, in denen eine Methode über viele "
           "Signale (mind. 20, an mind. 5 Tagen) eindeutig verliert, lässt er sie aus oder handelt sie mit halbem "
           "Einsatz – und gibt die Lage wieder frei, wenn es besser wird. Er erhöht dadurch nie den Einsatz. "
           "Aus: Er sammelt weiter Erfahrung, wendet aber nichts an.",
           "bool", _env_bool("LEARNING_ENABLED", True), enabled_if={"key": "STRATEGY_MODE", "value": "adaptive"}),
    _field("LEARNING_SLTP", "Lernen", "Stop-Loss/Ziel aus Erfahrung anpassen",
           "Für jedes Signal rechnet der Bot nebenbei 20 Varianten mit engerem/weiterem Stop und Ziel durch. "
           "Zeigt sich über viele Signale (mind. 60, an mind. 8 Tagen) eindeutig eine bessere Variante, probiert er "
           "sie über 20 weitere Signale aus und nutzt sie erst dann (nur weiterer Stop bis 1,5×, Ziel mind. genauso "
           "viel weiter). Wirkt nur bei Positionsgröße „Risiko pro Trade“ – nur dann bleibt der Geld-Einsatz je "
           "Trade gleich (Stop weiter → Lot kleiner).",
           "bool", _env_bool("LEARNING_SLTP", True),
           enabled_if={"STRATEGY_MODE": "adaptive", "LEARNING_ENABLED": True}),

    # --- KI-Analyse (v5, ai_coach.py) ----------------------------------------------------------
    _field("ai_enabled", "KI-Analyse", "KI-Analyse mit Claude",
           "Optional: Einmal am Tag (und auf Knopfdruck) schaut sich die KI Claude deine Trades und das Gelernte "
           "an und schreibt dir auf Deutsch, was gut und schlecht lief und was du an den Einstellungen ändern "
           "könntest. Sie ändert selbst nichts am Bot. Braucht einen eigenen API-Schlüssel von "
           "console.anthropic.com (kostenpflichtig, je Analyse wenige Cent). Übertragen werden nur Statistiken, "
           "keine Kontonummer und keine Zugangsdaten.",
           "bool", False, scope="app"),
    _field("ai_api_key", "KI-Analyse", "API-Schlüssel (Anthropic)",
           "Beginnt mit sk-ant-… Wird nur lokal gespeichert und nie wieder angezeigt. Leer lassen = bisherigen "
           "Schlüssel behalten.",
           "password", "", scope="app", enabled_if={"key": "ai_enabled", "value": True}),
    _field("ai_daily", "KI-Analyse", "Täglich automatisch",
           "Nach Handelsschluss in New York (ca. 23 Uhr) eine Analyse erstellen – sie erscheint in der App und, "
           "falls eingerichtet, in Telegram.",
           "bool", True, scope="app", enabled_if={"key": "ai_enabled", "value": True}),

    # --- Telegram (v4, tg_notify.py) -------------------------------------------------------
    _field("telegram_enabled", "Telegram", "Telegram-Nachrichten",
           "Schickt dir Gewinn/Verlust jedes Trades, einen Bericht je Handelszone (Asien, Europa, USA) und den "
           "Tagesbericht aufs Handy. Einrichtung: In Telegram @BotFather öffnen → /newbot → Namen wählen → den "
           "Token unten einfügen und speichern. Danach deinem neuen Bot einmal „Hallo“ schreiben – die App erkennt "
           "deinen Chat automatisch und antwortet mit „Verbunden“.",
           "bool", False, scope="app"),
    _field("telegram_token", "Telegram", "Bot-Token",
           "Von @BotFather (z. B. 123456789:AA…). Wird nur lokal gespeichert und nie wieder angezeigt. "
           "Leer lassen = bisherigen Token behalten.",
           "password", "", scope="app", enabled_if={"key": "telegram_enabled", "value": True}),
    _field("telegram_chat_id", "Telegram", "Chat-ID",
           "Leer lassen – wird automatisch eingetragen, sobald du deinem Bot in Telegram „Hallo“ schreibst (bzw. "
           "„Starten“ tippst). Kein @Name und keine Telefonnummer eintragen.",
           "text", "", scope="app", enabled_if={"key": "telegram_enabled", "value": True}),
    _field("telegram_trades", "Telegram", "Jeder geschlossene Trade",
           "Nachricht mit +/− je Trade, Methode und Stand „heute“.",
           "bool", True, scope="app", enabled_if={"key": "telegram_enabled", "value": True}),
    _field("telegram_opened", "Telegram", "Auch eröffnete Trades",
           "Zusätzlich eine Nachricht beim Einstieg (Methode und Auslöser).",
           "bool", False, scope="app", enabled_if={"key": "telegram_enabled", "value": True}),
    _field("telegram_sessions", "Telegram", "Bericht je Handelszone",
           "Am Ende von Asien, Europa (London) und USA (New York): Ergebnis, Trefferquote, beste/schlechteste "
           "Trades und Methoden.",
           "bool", True, scope="app", enabled_if={"key": "telegram_enabled", "value": True}),
    _field("telegram_daily", "Telegram", "Tagesbericht",
           "Nach Handelsschluss in New York (ca. 22:45 Uhr): Tagesergebnis mit Aufteilung nach Zonen. "
           "Verpasste Berichte werden beim nächsten Start nachgereicht.",
           "bool", True, scope="app", enabled_if={"key": "telegram_enabled", "value": True}),
    _field("telegram_alerts", "Telegram", "Wichtige Warnungen",
           "Bot gestoppt, Kapitalgrenze erreicht, Schluss für heute nach Verlustserie.",
           "bool", True, scope="app", enabled_if={"key": "telegram_enabled", "value": True}),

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
           "macOS-Mitteilung bei eröffneten/geschlossenen Trades, Schutz-Pausen, News-Stopps und wenn der Bot "
           "stoppt.",
           "bool", True, scope="app"),
    _field("sounds", "App & Mac", "Töne",
           "Kurze, leise Töne in der Oberfläche bei Trades, Gewinn, Verlust und Warnungen.",
           "bool", True, scope="app"),
    _field("autostart_login", "App & Mac", "Beim Anmelden starten",
           "Die App startet nach dem Anmelden am Mac automatisch im Hintergrund.",
           "bool", False, scope="app"),
    _field("theme", "App & Mac", "Farbschema",
           "Dunkle oder helle Oberfläche.",
           "select", "dark", scope="app",
           options=[{"value": "dark", "label": "Schwarz"}, {"value": "light", "label": "Weiß"}]),

    _field("TICK_POLL_INTERVAL_MS", "App & Mac", "Kursabfrage-Intervall",
           "Wie oft der Bot neue Kurse abfragt (Millisekunden). 2 ms = schnellste Reaktion (der Mac wird "
           "anfangs etwas wärmer), 50 ms = sparsamer und kühler.",
           "number", _env_float("TICK_POLL_INTERVAL_MS", 2.0), min=0, max=1000, step=1, unit="ms"),
]

_FIELDS: Dict[tuple, Dict[str, Any]] = {(f["scope"], f["key"]): f for f in SCHEMA}
_DEFAULTS: Dict[str, Dict[str, Any]] = {"env": {}, "app": {}}
for _f in SCHEMA:
    _DEFAULTS[_f["scope"]][_f["key"]] = copy.deepcopy(_f["default"])

_ENV_LOCK = threading.Lock()


# =============================================================================
#  Werte prüfen / umwandeln
# =============================================================================
def _fmt_num(value: Optional[float], percent: bool = False, unit: str = "") -> str:
    if value is None:
        return "-"
    if percent:
        return f"{value * 100:g} %".replace(".", ",")
    text = f"{value:g}".replace(".", ",")
    return f"{text} {unit}" if unit else text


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
            lo, hi = field.get("min"), field.get("max")
            pct, unit = bool(field.get("percent")), str(field.get("unit") or "")
            if (lo is not None and number < lo - 1e-9) or (hi is not None and number > hi + 1e-9):
                if hi is None:
                    raise ValueError(f"„{label}“: Wert muss mindestens {_fmt_num(lo, pct, unit)} sein")
                raise ValueError(f"„{label}“: Wert muss zwischen {_fmt_num(lo, pct, unit)} und "
                                 f"{_fmt_num(hi, pct, unit)} liegen")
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

    if ftype == "password":
        raw = "" if value is None else str(value)
        if field["key"] in ("telegram_token", "ai_api_key"):
            raw = re.sub(r"\s+", "", raw)          # Umbrüche/Leerzeichen beim Kopieren entfernen
        if "\n" in raw or "\r" in raw or len(raw) > 128:
            raise ValueError(f"„{label}“: ungültiges Passwort")
        return raw

    if ftype == "text":
        text = str(value if value is not None else "").strip()[:200]
        if field["key"] == "MT5_LOGIN" and text and (not text.isdigit() or not 3 <= len(text) <= 15):
            raise ValueError(f"„{label}“: bitte nur die Kontonummer (Ziffern) eingeben")
        if field["key"] == "telegram_chat_id" and text and not re.match(r"^-?\d{1,20}$", text):
            raise ValueError(f"„{label}“: bitte leer lassen (wird automatisch erkannt) oder nur die Zahl eingeben – "
                             "kein @Name, keine Telefonnummer")
        if field["key"] == "MT5_SERVER" and any(c in text for c in "\"'\\\n"):
            raise ValueError(f"„{label}“: ungültiger Servername")
        return text

    raise ValueError(f"„{label}“: unbekannter Feldtyp {ftype}")


def defaults() -> Dict[str, Any]:
    """Standardwerte (env-Felder aus der .env / Umgebung beim Programmstart)."""
    data: Dict[str, Any] = copy.deepcopy(_DEFAULTS)
    data["notice"] = ""
    return data


def _notice_of(data: Any) -> str:
    if not isinstance(data, dict):
        return ""
    notice = data.get("notice")
    if isinstance(notice, dict):
        notice = notice.get("text")
    return str(notice).strip()[:1000] if isinstance(notice, str) else ""


def normalize(data: Any, quiet: bool = False) -> Dict[str, Any]:
    """Vollständige Struktur: fehlende Felder mit Standardwerten auffüllen,
    unbekannte und ungültige Einträge verwerfen (und loggen)."""
    result = defaults()
    if not isinstance(data, dict):
        return result
    result["notice"] = _notice_of(data)
    for scope in ("env", "app"):
        section = data.get(scope)
        if not isinstance(section, dict):
            continue
        for key, value in section.items():
            field = _FIELDS.get((scope, key))
            if field is None:
                if not quiet:
                    log.warning("Unbekannte Einstellung %s.%s in settings.json wird ignoriert", scope, key)
                continue
            try:
                result[scope][key] = _coerce(field, value, check_range=False)
            except ValueError as exc:
                if not quiet:
                    log.warning("Ungültiger Wert in settings.json ignoriert: %s", exc)
    return result


# =============================================================================
#  Migration alter settings.json (schema_version fehlt/1 -> 2)
# =============================================================================
def _version_of(raw: Any) -> int:
    if not isinstance(raw, dict):
        return 1
    try:
        return int(raw.get("schema_version") or 1)
    except (TypeError, ValueError):
        return 1


def migrate(raw: Any) -> Tuple[Dict[str, Any], List[str]]:
    """Rohinhalt einer settings.json (None = keine Datei) -> (vollständige v2-Daten, Änderungen als Text).
    Wirft nie. Die Liste ist leer, wenn nichts migriert werden musste."""
    notes: List[str] = []
    version = _version_of(raw)
    src: Dict[str, Any] = copy.deepcopy(raw) if isinstance(raw, dict) else {}
    if version >= SCHEMA_VERSION:
        app = src.get("app")
        if isinstance(app, dict):
            app.pop("crt_effects", None)
            if str(app.get("theme", "")).lower() in OLD_THEMES:
                app["theme"] = "dark"
        return normalize(src), notes

    for key in list(src.keys()):
        if key not in ("env", "app", "notice", "schema_version"):
            log.warning("Unbekannter Eintrag „%s“ in settings.json wird verworfen", key)
            notes.append(f"Unbekannter Eintrag „{key}“ verworfen")
            src.pop(key, None)
    app = src.get("app") if isinstance(src.get("app"), dict) else {}
    src["app"] = app
    env = src.get("env") if isinstance(src.get("env"), dict) else {}
    src["env"] = env
    if "crt_effects" in app:
        app.pop("crt_effects", None)
        notes.append("Röhrenmonitor-Effekte entfernt (neues Design)")
    theme = str(app.get("theme", "") or "").strip().lower()
    if theme and theme not in ("dark", "light"):
        app["theme"] = "dark"
        notes.append(f"Farbschema „{theme}“ → Schwarz")

    data = normalize(src)
    env_n = data["env"]
    if env_n.get("lot_mode") == "max":
        env_n["lot_mode"] = "risk"
        env_n["RISK_PER_TRADE_PCT"] = 1.0
        env_n["DAILY_LOSS_LIMIT_PCT"] = 3.0
        env_n["CAUTION_LEVEL"] = "vorsichtig"
        data["notice"] = SAFETY_NOTICE
        notes.append("Sicherheits-Update: Positionsgröße „Maximale Margin“ → „Risiko pro Trade“ 1 %, "
                     "Tagesverlust-Limit 3 %, Vorsichtsstufe „vorsichtig“")
    notes.append(f"Einstellungen auf Version {SCHEMA_VERSION} umgestellt")
    return data, notes


# =============================================================================
#  Öffentliche API
# =============================================================================
def load_settings_ex(path: Any = None, write: bool = True) -> Tuple[Dict[str, Any], List[str]]:
    """settings.json laden und bei Bedarf einmalig migrieren (und gleich speichern).
    Rückgabe (Daten, Migrationshinweise). Wirft nie."""
    file = Path(path) if path else SETTINGS_FILE
    raw: Any = None
    if file.exists():
        try:
            raw = json.loads(file.read_text(encoding="utf-8") or "{}")
        except (OSError, ValueError) as exc:
            log.warning("settings.json ist nicht lesbar (%s) - verwende Standardwerte", exc)
            backup = file.with_name(file.name + ".bak")
            try:
                os.replace(file, backup)
                log.warning("Defekte settings.json gesichert als %s", backup.name)
            except OSError:
                write = False   # defekte Datei nicht überschreiben, wenn sie nicht gesichert werden konnte
            raw = None
        if raw is not None and not isinstance(raw, dict):
            log.warning("settings.json hat ein unerwartetes Format - verwende Standardwerte")
            raw = None
    data, notes = migrate(raw)
    if notes and write:
        try:
            save_settings(file, data)
        except OSError as exc:
            log.warning("Umgestellte Einstellungen konnten nicht gespeichert werden: %s", exc)
    return data, notes


def load_settings(path: Any = None) -> Dict[str, Any]:
    """settings.json laden (inkl. einmaliger Migration); fehlende Datei/Felder = Standardwerte. Wirft nie."""
    return load_settings_ex(path)[0]


def save_settings(path: Any, data: Dict[str, Any]) -> None:
    """Atomar speichern. env: nur Werte, die von der .env abweichen; app: alle Werte."""
    file = Path(path) if path else SETTINGS_FILE
    full = normalize(data)
    out: Dict[str, Any] = {
        "schema_version": SCHEMA_VERSION,
        "env": {k: v for k, v in full["env"].items() if v != _DEFAULTS["env"].get(k)},
        "app": full["app"],
    }
    if full.get("notice"):
        out["notice"] = full["notice"]
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_name(file.name + ".tmp")
    tmp.write_text(json.dumps(out, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)   # enthält evtl. das MT5-Passwort -> nur für den eigenen Benutzer lesbar
    except OSError:
        pass
    os.replace(tmp, file)


def merge_settings(current: Dict[str, Any], patch: Any) -> Dict[str, Any]:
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
                if scope == "app" and key == "crt_effects":
                    continue   # ältere Oberfläche: Röhrenmonitor-Effekte gibt es nicht mehr
                raise ValueError(f"Unbekannte Einstellung: {key}")
            old = result[scope].get(key)
            if field["type"] == "password" and value in (None, "", PASSWORD_SET):
                continue   # leer = bisheriges Passwort behalten
            loose = _coerce(field, value, check_range=False)
            if loose == old:
                continue
            result[scope][key] = _coerce(field, value, check_range=True)
    return result


def env_overlay(data: Dict[str, Any]) -> Dict[str, str]:
    """env-Felder als Strings für os.environ (lot_mode/LOT_FIXED -> LOT_SIZE)."""
    env = normalize(data, quiet=True)["env"]
    out: Dict[str, str] = {}
    for field in SCHEMA:
        if field["scope"] != "env":
            continue
        key = field["key"]
        if key in ("lot_mode", "LOT_FIXED", "account_mode", "MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER"):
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
    # Konto: "mt5" = eingeloggtes MT5-Konto verwenden (kein eigener Login des Bots)
    if env.get("account_mode") == "mt5":
        out["MT5_LOGIN"] = ""
    else:
        if env.get("MT5_LOGIN"):
            out["MT5_LOGIN"] = str(env.get("MT5_LOGIN"))
        if env.get("MT5_SERVER"):
            out["MT5_SERVER"] = str(env.get("MT5_SERVER"))
        if env.get("MT5_PASSWORD"):
            out["MT5_PASSWORD"] = str(env.get("MT5_PASSWORD"))
    mode = env.get("lot_mode")
    if mode == "max":
        out["LOT_SIZE"] = "max"
    elif mode == "fix":
        out["LOT_SIZE"] = str(env.get("LOT_FIXED") or 0.05)
    else:
        out["LOT_SIZE"] = "risk"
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
    """Werte für die Oberfläche - nur sichtbare Felder aus SCHEMA (keine Zugangsdaten, kein Hinweis)."""
    full = normalize(data, quiet=True)
    out: Dict[str, Dict[str, Any]] = {"env": {}, "app": {}}
    for field in SCHEMA:
        if field.get("hidden"):
            continue
        value = full[field["scope"]].get(field["key"])
        if field["type"] == "password":
            value = PASSWORD_SET if (value or _env_raw(field["key"])) else ""
        out[field["scope"]][field["key"]] = value
    return out


def schema() -> List[Dict[str, Any]]:
    """SCHEMA für die Oberfläche (ohne versteckte Felder)."""
    return [copy.deepcopy(f) for f in SCHEMA if not f.get("hidden")]


__all__ = ["SCHEMA", "GROUPS", "SETTINGS_FILE", "SCHEMA_VERSION", "SAFETY_NOTICE", "ConfigError",
           "load_settings", "load_settings_ex", "save_settings", "merge_settings", "migrate", "build_config",
           "public_settings", "env_overlay", "defaults", "normalize", "schema"]
