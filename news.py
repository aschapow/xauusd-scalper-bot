from __future__ import annotations

# news.py - Nachrichten-Monitor für den Gold-Scalper (Demo-Bot).
#
# Drei inoffizielle, kostenlose Quellen werden im Hintergrund abgefragt:
#
# * Wirtschaftskalender (ForexFactory-Export, faireconomy.media) – alle 15 Min.
#   Wichtige US-Termine (Impact "High") sperren neue Einstiege vor/nach dem Termin – je nach
#   Bedeutung (event_window): CPI/NFP/Fed-Zins voll NEWS_BLACKOUT_BEFORE/AFTER_MIN (15/30),
#   PCE/BIP/Einzelhandel/ISM ... 10/15, übrige High-Termine 5/10 Min.
#   Mittlere Termine ("Medium") bedeuten ±10 Min VORSICHT.
# * FinancialJuice-Schlagzeilen (RSS) – jede Minute. v4: Jede wichtige Meldung bekommt einen
#   Schweregrad 0..10 und daraus eine eigene Pausenlänge (headline_severity, z. B. Tanker-Angriff
#   2 Min, Großmächte-Krieg bis 51 Min); eine Häufung von Schlagzeilen pausiert nur 2-3 Min.
# * Trump-Posts (trumpstruth.org, RSS-Spiegel von Truth Social) – alle 2 Min. Mit Markt-Stichwort
#   kurze Pause je nach Inhalt (2-7 Min, max. NEWS_TRUMP_PAUSE_MIN), danach VORSICHT.
#
# Ergebnis ist eine NewsAssessment mit Ampel NORMAL / VORSICHT / STOPP, einem
# deutschen Grund, einer Gold-Tendenz (bias -1..+1) und einem Risiko-Faktor.
#
# WICHTIG – ehrliche Einordnung: Die Einstufung der Schlagzeilen ist eine grobe
# Stichwort-Heuristik (Wortlisten mit Wortgrenzen, Groß-/Kleinschreibung egal).
# Sie versteht keine Sätze: Verneinungen ("no rate cut") werden NICHT erkannt
# und wie die bejahte Aussage gewertet, Ironie/Zusammenhang ebenso wenig. Sie
# soll den Bot nur VORSICHTIGER machen (lieber eine Pause zu viel), sie sagt
# keine Kurse voraus. Die Quellen sind inoffiziell und können verzögert sein
# oder ausfallen; Ausfälle legen den Bot nie lahm (letzte Daten bleiben im
# Cache logs/news_cache.json erhalten).
#
# Zeit: Intern ist alles UTC (Unix-Sekunden). assess(now)/snapshot(now)
# bekommen die Zeit als Parameter (Tests/Backtests), die Anzeige in lokaler
# Zeit macht das Frontend.
#
# v3 – Veröffentlichungen für die News-Methoden (signals.py):
# recent_release(now) liefert die letzte wichtige Veröffentlichung der letzten 30 Min:
#   * "data": wichtiger US-Kalendertermin (Impact High) ODER FinancialJuice-Daten-Schlagzeile
#     ("US CPI Actual 0.4% (Forecast 0.3%)"). Kalendertermine haben kein "actual" – die
#     Überraschung kommt aus den Daten-Schlagzeilen ±3 Min um den Termin (Mittel der Richtungen),
#     sonst aus der Tendenz der Schlagzeilen seit 3 Min vor dem Termin.
#   * "headline": sonst die letzte wichtige Schlagzeile (Impact high) mit ihrer Stichwort-Tendenz.
# Daten-Veröffentlichungen haben Vorrang vor allgemeinen Schlagzeilen. Die NewsAssessment trägt
# das Ergebnis als Feld `release` sowie `kinds`/`stop_kinds` (Art der aktiven Bedingungen, z. B.
# "calendar_pre" = vor einem Termin, "calendar_post" = nach dem Termin).

import asyncio
import email.utils
import hashlib
import html
import json
import logging
import math
import os
import re
import ssl
import time
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, NamedTuple, Optional, Tuple

log = logging.getLogger("news")

# =============================================================================
#  Konstanten
# =============================================================================
USER_AGENT = "GoldScalper/2.0 (+demo bot)"

DEFAULT_URLS: Dict[str, str] = {
    "calendar": "https://nfs.faireconomy.media/ff_calendar_thisweek.json",
    "calendar_next": "https://nfs.faireconomy.media/ff_calendar_nextweek.json",
    "headlines": "https://www.financialjuice.com/feed.ashx?xy=rss",
    "trump": "https://www.trumpstruth.org/feed",
}

SOURCES = ("calendar", "headlines", "trump")
SOURCE_LABELS = {"calendar": "Wirtschaftskalender", "headlines": "FinancialJuice", "trump": "Trump"}

POLL_INTERVAL_SEC = {"calendar": 900.0, "headlines": 60.0, "trump": 120.0}
NEXTWEEK_INTERVAL_SEC = 6 * 3600.0     # Folgewoche (oft 404) nur selten probieren
MIN_GAP_SEC = 60.0                      # nie öfter als 1x pro Minute je Quelle
MAX_BACKOFF_SEC = 600.0                 # exponentielles Backoff bis 10 Min
HTTP_TIMEOUT_SEC = 10.0
MAX_BYTES = 3 * 1024 * 1024             # Schutz gegen riesige Antworten
CACHE_NAME = "news_cache.json"
CACHE_VERSION = 1

LEVELS = ("NORMAL", "VORSICHT", "STOPP")
LEVEL_RANK = {"NORMAL": 0, "VORSICHT": 1, "STOPP": 2}
RISK_MULT = {"NORMAL": 1.0, "VORSICHT": 0.5, "STOPP": 0.0}

# Regeln (Minuten bzw. Sekunden)
MEDIUM_EVENT_WINDOW_MIN = 10.0          # mittlerer Termin: VORSICHT ±10 Min
HEADLINE_CAUTION_MIN = 10.0             # wichtige Schlagzeile < 10 Min: VORSICHT
HEADLINE_BURST_WINDOW_MIN = 5.0         # >= 2 wichtige Schlagzeilen < 5 Min: kurze Pause (2-3 Min)
CLOSE_BEFORE_SEC = 120.0                # Positionen ab 2 Min vor High-Termin schließen
CALENDAR_STALE_SEC = 2 * 3600.0         # Kalender > 2 h nicht aktualisierbar ...
CALENDAR_COVER_MARGIN_SEC = 86400.0     # ... und Cache deckt "jetzt" nicht ab -> VORSICHT
BIAS_HALF_LIFE_MIN = 30.0
BIAS_MAX_AGE_MIN = 240.0
BIAS_STRONG = 0.5                       # |bias| >= 0.5 = deutliche Tendenz
FUTURE_TOLERANCE_SEC = 120.0            # Zeitstempel leicht in der Zukunft (Uhrenabweichung)
UPCOMING_MAX = 8
UPCOMING_HORIZON_SEC = 36 * 3600.0
HEADLINES_MAX = 40
MAX_ITEMS = {"headlines": 300, "trump": 200}
MAX_ITEM_AGE_SEC = 3 * 86400.0
TITLE_MAX = 300
TEXT_MAX = 2000

IMPACT_WEIGHT = {"high": 1.0, "medium": 0.6, "low": 0.3}
RELEVANT_COUNTRIES = ("USD", "ALL")
RELEASE_LOOKBACK_SEC = 30 * 60.0        # recent_release: letzte 30 Min
RELEASE_MATCH_SEC = 3 * 60.0            # Daten-Schlagzeile ±3 Min um den Kalendertermin


# =============================================================================
#  Ergebnis-Objekt
# =============================================================================
def bias_text(bias: float) -> str:
    """Deutsche Beschreibung der Gold-Tendenz (z. B. "leicht positiv für Gold")."""
    try:
        b = float(bias)
    except (TypeError, ValueError):
        b = 0.0
    if not math.isfinite(b) or abs(b) < 0.15:
        return "neutral für Gold"
    strength = "deutlich" if abs(b) >= BIAS_STRONG else "leicht"
    return f"{strength} {'positiv' if b > 0 else 'negativ'} für Gold"


def _side(side: Any) -> str:
    s = str(side or "").strip().upper()
    if s in ("BUY", "LONG", "KAUF", "KAUFEN", "1", "+1"):
        return "BUY"
    if s in ("SELL", "SHORT", "VERKAUF", "VERKAUFEN", "-1"):
        return "SELL"
    return ""


@dataclass
class NewsAssessment:
    """Nachrichtenlage zu einem Zeitpunkt. Bitte als nur-lesend behandeln (wird gecacht)."""

    level: str = "NORMAL"            # "NORMAL" | "VORSICHT" | "STOPP"
    reason: str = ""                 # deutsch, z. B. "US-Verbraucherpreise (CPI) in 12 Min"
    bias: float = 0.0                # -1..+1 (Gold), Halbwertszeit 30 Min
    risk_mult: float = 1.0           # NORMAL 1.0, VORSICHT 0.5, STOPP 0.0
    close_positions: bool = False    # True ab 2 Min vor High-Impact-Termin (NEWS_CLOSE_BEFORE_HIGH)
    upcoming: list = field(default_factory=list)
    headlines: list = field(default_factory=list)
    sources: dict = field(default_factory=dict)
    # --- Zusatzfelder ----------------------------------------------------------
    reasons: list = field(default_factory=list)   # alle aktiven Gründe, wichtigster zuerst
    until: Optional[float] = None    # Unix-Zeit, bis wann die aktuelle Stufe mindestens gilt
    close_key: str = ""              # eindeutiger Schlüssel des Termins ("einmal pro Termin")
    close_reason: str = ""           # z. B. "News: US-Verbraucherpreise (CPI)"
    enabled: bool = True
    computed_at: float = 0.0
    # --- v3 ---------------------------------------------------------------------
    release: Optional[dict] = None   # recent_release(): letzte wichtige Veröffentlichung (30 Min) oder None
    kinds: list = field(default_factory=list)       # Art aller aktiven Bedingungen
    stop_kinds: list = field(default_factory=list)  # Art der STOPP-Bedingungen (z. B. "calendar_pre")

    @property
    def bias_text(self) -> str:
        return bias_text(self.bias)

    @property
    def blocks_entries(self) -> bool:
        """STOPP = keine neuen Einstiege."""
        return self.level == "STOPP"

    def against_bias(self, side: Any) -> bool:
        """VORSICHT und deutliche Gold-Tendenz (|bias| >= 0.5) gegen die Handelsrichtung."""
        if self.level != "VORSICHT" or abs(self.bias) < BIAS_STRONG:
            return False
        s = _side(side)
        return (s == "BUY" and self.bias < 0) or (s == "SELL" and self.bias > 0)

    def entry_block_reason(self, side: Any = None) -> str:
        """"" = Einstieg aus News-Sicht erlaubt, sonst deutscher Grund für die Ablehnung."""
        if self.level == "STOPP":
            return f"News-STOPP: {self.reason}" if self.reason else "News-STOPP"
        if side is not None and self.against_bias(side):
            what = "kein Kauf" if _side(side) == "BUY" else "kein Verkauf"
            return f"News-VORSICHT: Nachrichtenlage {self.bias_text} – {what}"
        return ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "enabled": self.enabled,
            "level": self.level,
            "reason": self.reason,
            "reasons": list(self.reasons),
            "bias": round(float(self.bias), 2),
            "bias_text": self.bias_text,
            "risk_mult": self.risk_mult,
            "close_positions": self.close_positions,
            "until": _iso(self.until),
            "sources": self.sources,
            "upcoming": self.upcoming,
            "headlines": self.headlines,
            "release": dict(self.release) if isinstance(self.release, dict) else None,
        }


# =============================================================================
#  Zeit- und Text-Helfer
# =============================================================================
def _iso(ts: Optional[float]) -> Optional[str]:
    if ts is None:
        return None
    try:
        return datetime.fromtimestamp(float(ts), timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (OverflowError, OSError, ValueError, TypeError):
        return None


def _fmt_dur(sec: float, round_up: bool = True) -> str:
    """Dauer als "12 Min" / "1 Std 5 Min" (Countdown aufgerundet, vergangene Zeit abgerundet)."""
    minutes = sec / 60.0
    m = int(math.ceil(minutes - 1e-9)) if round_up else int(math.floor(minutes + 1e-9))
    m = max(0, m)
    if m < 60:
        return f"{m} Min"
    h, r = divmod(m, 60)
    return f"{h} Std {r} Min" if r else f"{h} Std"


def _de1(x: float) -> str:
    """Zahl mit max. 1 Nachkommastelle, deutsch ("6", "6,5")."""
    v = round(float(x), 1)
    return (f"{v:.0f}" if v == int(v) else f"{v:.1f}").replace(".", ",")


def _ago(sec: float) -> str:
    if sec < 60.0:
        return "gerade eben"
    return f"vor {_fmt_dur(sec, round_up=False)}"


def parse_iso_utc(value: Any) -> Optional[float]:
    """ISO-Zeit mit Offset ("2026-10-09T08:30:00-04:00", "…Z") -> Unix-Sekunden (UTC).
    Ohne Offset wird UTC angenommen."""
    if not isinstance(value, str) or not value.strip():
        return None
    s = value.strip()
    if s.endswith(("Z", "z")):
        s = s[:-1] + "+00:00"
    # "+0000" -> "+00:00" (fromisoformat in 3.9 kennt nur die Doppelpunkt-Form)
    m = re.match(r"^(.*[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?)([+-])(\d{2})(\d{2})$", s)
    if m:
        s = f"{m.group(1)}{m.group(2)}{m.group(3)}:{m.group(4)}"
    try:
        dt = datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


def parse_rfc822_utc(value: Any) -> Optional[float]:
    """RFC-822-Datum ("Fri, 09 Oct 2026 18:10:19 GMT") -> Unix-Sekunden (UTC)."""
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        dt = email.utils.parsedate_to_datetime(value.strip())
    except (TypeError, ValueError, IndexError):
        dt = None
    if dt is None:
        # Manche Feeds liefern ISO statt RFC 822
        return parse_iso_utc(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    try:
        return dt.timestamp()
    except (OverflowError, OSError, ValueError):
        return None


_CTRL_RX = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_WS_RX = re.compile(r"\s+")
_URL_RX = re.compile(r"\bhttps?://\S+|\bwww\.\S+", re.I)
_DOMAIN_PATH_RX = re.compile(r"^[\w.-]+\.[a-z]{2,}(?:/|$)", re.I)


def _clean(text: Any, limit: int = TITLE_MAX) -> str:
    s = "" if text is None else str(text)
    s = _CTRL_RX.sub(" ", s)
    s = _WS_RX.sub(" ", s).strip()
    if len(s) > limit:
        s = s[: limit - 1].rstrip() + "…"
    return s


def _strip_tags(s: str) -> str:
    return re.sub(r"<[^>]*>", "", s)


def html_to_text(fragment: Any) -> str:
    """HTML-Beschreibung (z. B. Trump-Post) -> reiner Text ohne Tags/Links."""
    if not fragment:
        return ""
    s = str(fragment)
    s = re.sub(r"(?is)<(script|style)\b.*?</\1\s*>", " ", s)

    def _anchor(m: "re.Match[str]") -> str:
        inner = html.unescape(_strip_tags(m.group(1))).strip()
        if inner.lower().startswith(("http://", "https://", "www.")) or _DOMAIN_PATH_RX.match(inner):
            return " "                       # sichtbarer Link-Text = URL -> weg
        return f" {inner} "                  # z. B. "@Benutzer"

    s = re.sub(r"(?is)<a\b[^>]*>(.*?)</a\s*>", _anchor, s)
    s = re.sub(r"(?i)<br\s*/?>|</?(?:p|div|li|ul|ol|blockquote|h[1-6]|tr|td)\b[^>]*>", " ", s)
    s = _strip_tags(s)
    s = html.unescape(s)
    s = _URL_RX.sub(" ", s)
    return _clean(s, TEXT_MAX)


def _safe_link(url: Any) -> str:
    """Nur http(s)-Links durchreichen (das Frontend öffnet sie extern)."""
    s = _clean(url, 1000)
    if s.lower().startswith(("http://", "https://")) and not any(c in s for c in ' "<>\\'):
        return s
    return ""


def _norm_text(text: str) -> str:
    return _WS_RX.sub(" ", text.replace("’", "'").replace("‘", "'").replace("`", "'")).strip()


# =============================================================================
#  Klassifikation (grobe Stichwort-Heuristik!)
# =============================================================================
def _rx(pattern: str) -> "re.Pattern[str]":
    return re.compile(pattern, re.I)


# "Fed" absichtlich mit Groß-/Kleinschreibung ("fed up" ist kein Notenbank-Thema).
_FED = r"(?-i:\bFed\b|\bFED\b)|\bfomc\b|\bpowell\b|\bfederal reserve\b"
_WAR = (r"(?<!trade )(?<!price )(?<!currency )(?<!culture )(?<!tariff )(?<!chip )"
        r"\bwars?\b|\bwartime\b|\binvasion\b|\binvad(?:e|es|ed|ing)\b")
_ATTACK = (r"\battack(?:s|ed|ing)?\b|\bmissiles?\b|\b(?:air\s?)?strikes?\b(?!\s+prices?)|\bstruck\b"
           r"|\bbomb(?:s|ed|ing|ings)?\b")
_TARIFF = r"\btariffs?\b|\btrade wars?\b"
_SANCTION = r"\bsanction(?:s|ed|ing)?\b"
_GOLD = r"\bgold\b(?!\s+cards?)|\bbullion\b|\bxau(?:usd)?\b"
_CHINA = r"\bchina\b|\bchinese\b|\bbeijing\b|\bxi jinping\b"
_IRAN = r"\biran(?:ian|ians|'s)?\b|\birgc\b|\btehran\b|\bhormuz\b"
_RUSSIA = r"\brussia(?:n|ns|'s)?\b|\bkremlin\b|\bputin\b"
_DOLLAR = (r"(?<!billion )(?<!million )(?<!trillion )(?<!thousand )(?<!\d )"
           r"\bdollars?\b|\bdxy\b|\bgreenback\b")
_OIL = r"(?<!olive )\boil\b|\bcrude\b|\bbrent\b|\bwti\b"
_RATES = (r"\binterest[- ]rates?\b|\brates?\s+(?:cuts?|hikes?|decisions?)\b"
          r"|\b(?:cut|cuts|cutting|lower|lowering|raise|raises|raising|hike|hikes|hiking)\s+"
          r"(?:the\s+)?(?:interest\s+)?rates?\b")

# Wichtig (impact "high")
_HIGH_TERMS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("Eilmeldung", _rx(r"\bbreaking\b")),
    ("Fed", _rx(_FED)),
    ("Zinsen", _rx(r"\b(?:interest[- ])?rate decisions?\b|\brate (?:cut|hike)s?\b"
                   r"|\b(?:cut|cuts|cutting|hike|hikes|hiking|raise|raises|raising)\s+(?:interest\s+)?rates\b")),
    ("Inflation", _rx(r"\b(?:core\s+)?(?:cpi|pce)\b")),
    ("Arbeitsmarkt", _rx(r"\bnfp\b|\bnon-?\s?farm\b|\bpayrolls?\b|\bjobs report\b")),
    ("BIP", _rx(r"\bgdp\b")),
    ("Zölle", _rx(_TARIFF)),
    ("Sanktionen", _rx(_SANCTION)),
    ("Krieg", _rx(_WAR)),
    ("Angriff", _rx(_ATTACK)),
    ("Atom", _rx(r"\bnuclear\b")),
    ("Notlage", _rx(r"\bemergency\b")),
    ("Zahlungsausfall", _rx(r"(?<!by )\bdefault(?:s|ed)?\b")),
    ("Gold", _rx(_GOLD)),
]
# Mittel (impact "medium")
_MEDIUM_TERMS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("Trump", _rx(r"\btrump(?:'s)?\b")),
    ("China", _rx(_CHINA)),
    ("Iran", _rx(_IRAN)),
    ("Israel", _rx(r"\bisrael(?:i|is|'s)?\b")),
    ("Russland", _rx(_RUSSIA)),
    ("Ukraine", _rx(r"\bukrain(?:e|ian|ians|e's)\b|\bkyiv\b|\bzelensk\w*")),
    ("Anleihen", _rx(r"\byields?\b|\btreasury\b|\btreasuries\b")),
    ("Dollar", _rx(_DOLLAR)),
    ("EZB", _rx(r"\becb\b|\blagarde\b")),
    ("BoJ", _rx(r"\bboj\b|\bbank of japan\b")),
    ("Öl", _rx(_OIL)),
    ("OPEC", _rx(r"\bopec\b")),
    ("Konjunktur", _rx(r"\bism\b|\bpmi\b")),
    ("Arbeitsmarkt", _rx(r"\b(?:jobless|unemployment|initial) claims\b|\bunemployment\b")),
    ("Einzelhandel", _rx(r"\bretail sales\b")),
    ("Inflation", _rx(r"\binflation\b|\bppi\b")),
]
# Trump + eines dieser Themen = Markt-Stichwort (Trump-Post -> STOPP, Schlagzeile -> high)
_TRUMP_MARKET_TERMS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("Zölle", _rx(_TARIFF)),
    ("Fed", _rx(_FED)),
    ("Zinsen", _rx(_RATES)),
    ("China", _rx(_CHINA)),
    ("Gold", _rx(_GOLD)),
    ("Dollar", _rx(_DOLLAR)),
    ("Krieg", _rx(_WAR)),
    ("Iran", _rx(_IRAN)),
    ("Russland", _rx(_RUSSIA)),
    ("Öl", _rx(_OIL)),
    ("Sanktionen", _rx(_SANCTION)),
]
# Laut Spezifikation machen Öl/Sanktionen eine Trump-SCHLAGZEILE nicht automatisch "high"
_TRUMP_HIGH_TAGS = frozenset(("Zölle", "Fed", "Zinsen", "China", "Gold", "Dollar", "Krieg", "Iran", "Russland"))
_SEVERE_TAGS = frozenset(("Eilmeldung", "Krieg", "Angriff"))
_TRUTH_SOCIAL_RX = _rx(r"\btruth\s*social\b")

_UP = (r"(?:rise|rises|rose|rising|surge|surges|surged|surging|jump|jumps|jumped|climb|climbs|climbed"
       r"|soar|soars|soared|spike|spikes|spiked|gain|gains|gained|rall(?:y|ies|ied))")
_DOWN = (r"(?:fall|falls|fell|falling|drop|drops|dropped|slide|slides|slid|sink|sinks|sank|tumble|tumbles"
         r"|tumbled|plunge|plunges|plunged|slump|slumps|slumped|decline|declines|declined|weaken|weakens|weakened)")
_LABOR = r"(?:payrolls?|nfp|jobs|employment|hiring|labou?r market)"

# Gold-Richtung: (Gewicht, Muster). + = gut für Gold (bullish), - = schlecht (bearish).
# Entspannungs-Wörter wiegen doppelt, damit "Ceasefire in Ukraine war" negativ bleibt.
_BIAS_TERMS: List[Tuple[int, "re.Pattern[str]"]] = [
    # bullish
    (1, _rx(r"\brate cuts?\b|\b(?:cut|cuts|cutting|lower|lowering)\s+(?:the\s+)?(?:interest\s+)?rates?\b")),
    (1, _rx(r"\bdovish\b|\b(?:monetary|policy|quantitative) easing\b")),
    (1, _rx(r"(?<!de-)(?<!de)\bescalat\w*")),
    (1, _rx(_ATTACK)),
    (1, _rx(r"(?<!trade )(?<!price )(?<!currency )\bwars?\b|\binvasion\b|\binvad(?:e|es|ed|ing)\b")),
    (1, _rx(r"\bsafe[- ]havens?\b|\brisk[- ]off\b|\bgeopolitical (?:tensions?|risks?)\b")),
    (1, _rx(r"\btariffs?\b|\btrade wars?\b")),
    (1, _rx(_SANCTION)),
    (1, _rx(r"\bweak(?:er|ening)?\s+(?:us\s+|u\.s\.\s+)?dollar\b|\bdollar\s+" + _DOWN + r"\b")),
    (1, _rx(r"\bcentral banks?\b.{0,40}\b(?:buy|buys|buying|bought|add|adds|added|purchas\w*)\b.{0,30}\bgold\b")),
    (1, _rx(r"\brecession\b")),
    (1, _rx(r"\b(?:cool|cooler|cooling|soft|softer|softening|slower)\s+(?:than[- ]expected\s+)?(?:inflation|cpi|pce)\b"
            r"|\b(?:cooler|softer|weaker)[- ]than[- ](?:expected|forecast)\b"
            r"|\b(?:inflation|cpi|pce)\s+(?:cools|cooled|eases|eased|slows|slowed)\b")),
    (1, _rx(r"\b" + _LABOR + r"\b.{0,40}\bmiss(?:es|ed)?\b|\bmiss(?:es|ed)?\b.{0,40}\b" + _LABOR + r"\b"
            r"|\bweak(?:er)?\s+(?:than[- ]expected\s+)?" + _LABOR + r"\b")),
    (1, _rx(r"\b(?:jobless|unemployment|initial) claims\s+" + _UP + r"\b|\bunemployment(?: rate)?\s+" + _UP + r"\b")),
    (1, _rx(r"\byields?\s+" + _DOWN + r"\b|\blower\s+(?:treasury\s+)?yields\b")),
    (1, _rx(r"\bgold\s+" + _UP + r"\b|\bgold\b.{0,30}\b(?:record high|all[- ]time high|new record|fresh record)\b")),
    # bearish
    (-1, _rx(r"\brate hikes?\b|\b(?:hike|hikes|hiking|raise|raises|raising)\s+(?:the\s+)?(?:interest\s+)?rates?\b"
             r"|\bhigher for longer\b")),
    (-1, _rx(r"\bhawkish\b")),
    (-2, _rx(r"\bcease[- ]?fires?\b|\btruce\b|\barmistice\b|\bde-?escalat\w*")),
    (-2, _rx(r"\bpeace (?:deal|agreement|accord|plan)s?\b")),
    (-1, _rx(r"\bpeace talks?\b")),
    (-1, _rx(r"\bstrong(?:er|ing)?\s+(?:us\s+|u\.s\.\s+)?dollar\b|\bdollar\s+" + _UP + r"\b")),
    (-1, _rx(r"\byields?\s+" + _UP + r"\b|\bhigher\s+(?:treasury\s+)?yields\b")),
    (-1, _rx(r"\bhot(?:ter)?\s+(?:than[- ]expected\s+)?(?:inflation|cpi|pce)\b"
             r"|\bhotter[- ]than[- ](?:expected|forecast)\b|\bstick(?:y|ier)\s+inflation\b"
             r"|\b(?:inflation|cpi|pce)\s+(?:accelerates|accelerated|heats up|re-?accelerat\w*)\b")),
    (-1, _rx(r"\b" + _LABOR + r"\b.{0,40}\bbeats?\b|\bbeats?\b.{0,40}\b" + _LABOR + r"\b"
             r"|\bstrong(?:er)?\s+(?:than[- ]expected\s+)?" + _LABOR + r"\b"
             r"|\bstronger[- ]than[- ](?:expected|forecast)\b")),
    (-1, _rx(r"\b(?:jobless|unemployment|initial) claims\s+" + _DOWN + r"\b")),
    (-1, _rx(r"\brisk[- ]on\b|\btrade (?:deal|agreement|truce)s?\b")),
    (-2, _rx(r"\btariffs?\b.{0,25}\b(?:cut|cuts|removed|lifted|paused|suspended|eased|reduced|dropped|scrapped)\b"
             r"|\b(?:lower|lowering|cut|cuts|remove|removes|lift|lifts|pause|pauses|suspend|suspends)"
             r"\s+(?:the\s+)?tariffs?\b")),
    (-1, _rx(r"\bgold\s+" + _DOWN + r"\b")),
]

# Datenveröffentlichungen ("US CPI MoM Actual 0.4% (Forecast 0.3%, Previous 0.2%)"):
# Ist > Prognose ergibt je nach Kennzahl eine Richtung (nur US-Daten).
_RELEASE_RX = re.compile(
    r"^(?P<name>.+?)\s+Actual\s+(?P<a>[-+]?\d[\d,]*(?:\.\d+)?)\s*(?P<ua>%|[KMBT]\b)?\s*"
    r"\(\s*Forecast\s+(?P<f>[-+]?\d[\d,]*(?:\.\d+)?)\s*(?P<uf>%|[KMBT]\b)?", re.I)
_US_RELEASE_RX = _rx(r"^(?:US|U\.S\.)\s|michigan|^(?:ism|adp|jolts|nonfarm|non-farm|non farm|initial jobless|"
                     r"continuing jobless|jobless|core pce|pce|philly fed|philadelphia fed|empire state|chicago pmi)\b")
# (Muster, Richtung wenn Ist > Prognose) – erste passende Familie gilt
_RELEASE_FAMILIES: List[Tuple["re.Pattern[str]", int]] = [
    (_rx(r"\bcpi\b|\bpce\b|\bppi\b|inflation|price index|\bprices\b|hourly earnings"), -1),
    (_rx(r"claims"), +1),
    (_rx(r"unemployment rate"), +1),
    (_rx(r"payrolls|non-?\s?farm|employment change|\badp\b|jolts|job openings"), -1),
    (_rx(r"\bgdp\b|retail sales|\bism\b|\bpmi\b|durable goods|industrial production"), -1),
]


def _release_bias(title: str) -> Optional[int]:
    m = _RELEASE_RX.search(title)
    if not m:
        return None
    name = m.group("name").strip()
    if not _US_RELEASE_RX.search(name):
        return None
    if (m.group("ua") or "").upper() != (m.group("uf") or "").upper():
        return None
    try:
        actual = float(m.group("a").replace(",", ""))
        forecast = float(m.group("f").replace(",", ""))
    except ValueError:
        return None
    for rx, direction in _RELEASE_FAMILIES:
        if rx.search(name):
            if math.isclose(actual, forecast, abs_tol=1e-9):
                return 0
            return direction if actual > forecast else -direction
    return None


@dataclass
class Classification:
    impact: str = "low"                 # "high" | "medium" | "low"
    bias: int = 0                       # +1 gut für Gold, -1 schlecht, 0 unklar
    tags: List[str] = field(default_factory=list)
    severe: bool = False                # Eilmeldung / Krieg / Angriff (Schlagzeilen)
    market_tags: List[str] = field(default_factory=list)   # Trump-Markt-Stichwörter
    trump: bool = False                 # erwähnt Trump bzw. ist ein Trump-Post
    trump_post: bool = False            # zählt für die Trump-Post-Regel


def classify(text: str, source: str = "headlines", title: Optional[str] = None) -> Classification:
    """Grobe Stichwort-Einstufung einer Schlagzeile / eines Posts.

    source: "headlines" (FinancialJuice) oder "trump". Wörter werden mit Wortgrenzen und
    ohne Beachtung der Groß-/Kleinschreibung gesucht (Ausnahme: "Fed"). Verneinungen werden
    bewusst ignoriert (heuristisch!)."""
    src = "trump" if source == "trump" else "headlines"
    s = _norm_text(text or "")
    head = _norm_text(title) if title else s
    tags: List[str] = []

    def _add(tag: str) -> None:
        if tag not in tags:
            tags.append(tag)

    high = False
    for tag, rx in _HIGH_TERMS:
        if rx.search(s):
            high = True
            _add(tag)
    medium = False
    for tag, rx in _MEDIUM_TERMS:
        if rx.search(s):
            medium = True
            _add(tag)
    trump = src == "trump" or "Trump" in tags
    market = [tag for tag, rx in _TRUMP_MARKET_TERMS if rx.search(s)] if trump else []

    if src == "trump":
        impact = "high" if market else "medium"
        tags = [t for t in tags if t not in ("Trump", "Eilmeldung")]
        for t in reversed(market):            # Markt-Stichwörter zuerst
            if t in tags:
                tags.remove(t)
            tags.insert(0, t)
    else:
        if trump and any(t in _TRUMP_HIGH_TAGS for t in market):
            high = True
        impact = "high" if high else ("medium" if medium else "low")

    bias: Optional[int] = _release_bias(head) if src == "headlines" else None
    if bias is None:
        score = 0
        for weight, rx in _BIAS_TERMS:
            if rx.search(s):
                score += weight
        bias = (score > 0) - (score < 0)
    if bias != 0 and impact == "low":
        impact = "medium"                     # richtungsrelevante Meldungen sind nie ganz unwichtig

    severe = src == "headlines" and impact == "high" and any(t in _SEVERE_TAGS for t in tags)
    trump_post = src == "trump" or (trump and bool(_TRUTH_SOCIAL_RX.search(s)))
    return Classification(impact=impact, bias=int(bias), tags=tags[:4], severe=severe,
                          market_tags=market, trump=trump, trump_post=trump_post)


# =============================================================================
#  Schweregrad einer Meldung -> genaue Pausen-Minuten (v4)
# =============================================================================
# Statt pauschal 15 Min STOPP bekommt jede wichtige Meldung einen Schweregrad 0..10 und daraus
# eine eigene Pausenlänge:  Minuten = 2 x 1,5^(Schwere - 2)  (gerundet, 2..60 Min)
#   Schwere 2 -> 2 Min · 3 -> 3 · 4 -> 5 · 5 -> 7 · 6 -> 10 · 7 -> 15 · 8 -> 23 · 9 -> 34 · 10 -> 51
# Unter Schwere 2 gibt es keinen STOPP (nur VORSICHT = halbes Risiko).
#
# Grundwert (höchster passender):  Atomwaffen-Einsatz 9 · Kriegserklärung/Bündnisfall (Art. 5)/
# Generalmobilmachung 8 · Invasion/Bodenoffensive 6,5 · Fed-Notfallsitzung/-zinsschritt bzw.
# US-Zahlungsausfall 6 · Krieg 4,5 · Angriff/Rakete/Luftschlag/Bombe 3 · Drohne/Explosion 2,5 ·
# Eilmeldung 2 · sonstige wichtige Meldung 1,5.
# Beteiligte (nur bei militärischen Meldungen; Sprecher wie "US says ..." zählen nicht):
#   zwei Großmächte gegeneinander (USA, Russland, China, NATO, Deutschland, Frankreich, UK, Japan, EU,
#   Indien) +3 · Großmacht gegen Regionalmacht +1,5 · zwei Regionalmächte +1 · nur eine Großmacht +0,5.
#   Laufende Konflikte (Russland–Ukraine, Israel–Gaza/Hamas/Hisbollah, Huthi-Angriffe) -1.
# Verschärfung (massiv, Eskalation, Vergeltung, Mobilmachung, Dutzende Tote ...) je +0,75 (max +1,5).
# Abschwächung: Nebenziel/kleiner Akteur (Tanker, Schiff, Pipeline, Raffinerie, Huthi, Miliz,
#   Piraten ...) bzw. "abgefangen/keine Opfer/kein Schaden/Übung/Test" je -1 (max -2,5);
#   Drohung/Spekulation ("could", "threatens", "considering" ...) -1,5; Entspannung (Waffenruhe,
#   Friedensgespräche) -2.
# Mehrere passende Meldungen hintereinander (laufende Lage, 10 Min) +0,5 je weiterer (max +1,5).
# Militärische Meldungen (Krieg/Angriff) und Eilmeldungen haben mindestens Schwere 2 (= 2 Min).
#
# Beispiele: "Houthis attack oil tanker in Red Sea" -> 2 Min · "Iran launches missiles at Israel" -> 5 Min ·
# "Russia attacks Germany" -> 10 Min · "Russia declares war on Germany" -> 51 Min.
# Wie alles hier: grobe Stichwort-Heuristik, sie versteht keine Sätze.
SEV_MIN_STOP = 2.0                       # ab dieser Schwere STOPP
STOP_MIN_FLOOR, STOP_MIN_CAP = 2, 60     # Minuten
SEV_CLUSTER_WIN_SEC = 10 * 60.0
BURST_STOP_MIN = (2, 3)                  # Schlagzeilen-Häufung: 2 Min, ab 4 Meldungen 3 Min


def stop_minutes(score: float) -> int:
    """Pausenlänge (Minuten) zu einer Schwere 0..10; 0 = kein STOPP."""
    if score < SEV_MIN_STOP:
        return 0
    m = int(round(2.0 * 1.5 ** (min(10.0, score) - 2.0)))
    return max(STOP_MIN_FLOOR, min(STOP_MIN_CAP, m))


def severity_label(score: float) -> str:
    if score >= 8.5:
        return "extrem"
    if score >= 6.0:
        return "hoch"
    if score >= 4.0:
        return "mittel"
    if score >= SEV_MIN_STOP:
        return "gering"
    return "keine Pause"


_SEV_BASE: List[Tuple[float, str, "re.Pattern[str]"]] = [
    (9.0, "Atomwaffen", _rx(r"\bnuclear\s+(?:strike|attack|detonation|explosion|blast|war|weapons?\s+(?:used|launched|"
                            r"fired|detonated))\b|\bnuked?\b|\batomic bomb\b|\bmushroom cloud\b")),
    (8.0, "Kriegserklärung", _rx(r"\bdeclar(?:es|ed|ing)\s+war\b|\bdeclaration of war\b|\barticle\s*5\b"
                                 r"|\bstate of war\b|\bgeneral mobili[sz]ation\b|\bworld war\b|\bww(?:3|iii)\b")),
    (6.5, "Invasion", _rx(r"\binvasion\b|\binvad(?:e|es|ed|ing)\b|\bground (?:offensive|invasion|assault)\b"
                          r"|\btroops (?:cross|crossed|crossing|enter|entered|entering)\b")),
    (6.0, "Fed-Notfall", _rx(r"\bemergency\s+(?:rate|fed|fomc|meeting|cut|hike)\w*|\bintermeeting\b")),
    (6.0, "US-Zahlungsausfall", _rx(r"\b(?:us|u\.s\.|united states|treasury)\b.{0,40}\bdefault(?:s|ed)?\b"
                                    r"|(?<!by )\bdefault(?:s|ed)?\b.{0,40}\b(?:us|u\.s\.|united states|treasury)\b")),
    (4.5, "Krieg", _rx(_WAR)),
    (3.0, "Angriff", _rx(_ATTACK + r"|\brockets?\b|\bshell(?:ing|ed)\b")),
    (2.5, "Drohne/Explosion", _rx(r"\bdrones?\b|\bexplosions?\b|\bblasts?\b")),
    (2.0, "Eilmeldung", _rx(r"\bbreaking\b")),
]
_MILITARY = frozenset(("Atomwaffen", "Kriegserklärung", "Invasion", "Krieg", "Angriff", "Drohne/Explosion"))

# Akteure: (Name, Großmacht?, Muster). "US" nur in Großbuchstaben (sonst "us" = uns).
_ACTORS: List[Tuple[str, bool, "re.Pattern[str]"]] = [
    ("USA", True, _rx(r"(?-i:\bUS\b|\bU\.S\.|\bUSA\b)|\bunited states\b|\bamerica(?:n|ns)?\b|\bpentagon\b"
                      r"|\bwhite house\b|\btrump\b")),
    ("Russland", True, _rx(_RUSSIA + r"|\bmoscow\b")),
    ("China", True, _rx(_CHINA + r"|\bpla\b")),
    ("NATO", True, _rx(r"\bnato\b")),
    ("Deutschland", True, _rx(r"\bgerman(?:y|s)?\b|\bberlin\b|\bbundeswehr\b")),
    ("Frankreich", True, _rx(r"\bfran(?:ce|ce's)\b|\bfrench\b|\bparis\b")),
    ("UK", True, _rx(r"(?-i:\bUK\b)|\bbritain\b|\bbritish\b|\bunited kingdom\b")),
    ("Japan", True, _rx(r"\bjapan(?:ese)?\b|\btokyo\b")),
    ("EU", True, _rx(r"(?-i:\bEU\b)|\beuropean union\b")),
    ("Indien", True, _rx(r"\bindia(?:n|ns)?\b|\bnew delhi\b")),
    ("Iran", False, _rx(_IRAN)),
    ("Israel", False, _rx(r"\bisrael(?:i|is|'s)?\b|\bidf\b")),
    ("Ukraine", False, _rx(r"\bukrain(?:e|ian|ians|e's)\b|\bkyiv\b|\bkiev\b")),
    ("Taiwan", False, _rx(r"\btaiwan(?:ese)?\b|\btaipei\b")),
    ("Nordkorea", False, _rx(r"\bnorth korea(?:n|ns)?\b|\bpyongyang\b|\bdprk\b")),
    ("Südkorea", False, _rx(r"\bsouth korea(?:n|ns)?\b|\bseoul\b")),
    ("Pakistan", False, _rx(r"\bpakistan(?:i|is)?\b|\bislamabad\b")),
    ("Saudi-Arabien", False, _rx(r"\bsaudi\w*\b|\briyadh\b")),
    ("Türkei", False, _rx(r"\bturkey\b|\bturkish\b|\bt[uü]rkiye\b|\bankara\b")),
    ("Polen", False, _rx(r"\bpoland\b|\bpolish\b|\bwarsaw\b")),
    ("Baltikum", False, _rx(r"\bestonia\w*\b|\blatvia\w*\b|\blithuania\w*\b|\bbaltic\b")),
    ("Finnland", False, _rx(r"\bfinland\b|\bfinnish\b")),
    ("Gaza", False, _rx(r"\bgaza\b|\bhamas\b|\bhezbollah\b|\blebanon\b")),
    ("Huthi", False, _rx(r"\bhouthis?\b|\byemen\w*\b|\bred sea\b")),
]
_ONGOING = (frozenset(("Russland", "Ukraine")), frozenset(("Israel", "Gaza")), frozenset(("USA", "Huthi")),
            frozenset(("Israel", "Huthi")))
_ONGOING_SINGLE = frozenset(("Ukraine", "Gaza", "Huthi"))
_SPEAKER_RX = _rx(r"^\s*(?:'s\s+)?(?:\w+\s+){0,2}?(?:says|said|say|tells|told|officials?|spokes\w*|warns|warned|"
                  r"urges|calls|condemns|denies|sources|statement|reports?|according|ministry|minister)\b")
_MIL_VERB_RX = _rx(r"\battack\w*|\bstrikes?\b|\bstruck\b|\bmissiles?\b|\bbomb\w*|\binvad\w*|\binvasion\b|\bwar\b"
                   r"|\bdeclar\w*|\bfires?\b|\bfired\b|\blaunch\w*|\bshell\w*|\brockets?\b|\bdrones?\b|\bhits?\b")
_SEV_PLUS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("massiv", _rx(r"\bmassive\b|\blarge[- ]scale\b|\bfull[- ]scale\b|\ball[- ]out\b|\bwave of\b|\bbarrage\b")),
    ("Eskalation", _rx(r"(?<!de-)(?<!de)\bescalat\w*")),
    ("Vergeltung", _rx(r"\bretaliat\w*|\brevenge\b|\bcounter[- ]?attack\w*")),
    ("Mobilmachung", _rx(r"\bmobili[sz]\w*|\bmartial law\b|\breservists?\b")),
    ("viele Opfer", _rx(r"\b(?:dozens|scores|hundreds|thousands)\s+(?:of\s+\w+\s+)?(?:killed|dead|casualties)\b"
                        r"|\bmass casualt\w*")),
    ("Hauptstadt", _rx(r"\bcapital\b|\bwashington\b|\bbeijing\b|\bmoscow\b|\bberlin\b|\bparis\b|\blondon\b|\btokyo\b")),
]
_SEV_MINUS: List[Tuple[str, "re.Pattern[str]"]] = [
    ("Nebenziel", _rx(r"\btankers?\b|\bvessels?\b|\bships?\b|\bfreighters?\b|\bcargo\b|\bpipelines?\b|\brefiner\w*"
                      r"|\boil (?:field|facility|facilities|depot)s?\b|\bborder (?:post|guard)s?\b|\bconvoy\b")),
    ("kleiner Akteur", _rx(r"\bhouthis?\b|\bmilitia\w*|\brebels?\b|\binsurgents?\b|\bpirates?\b|\bgunmen\b"
                           r"|\bisis\b|\bislamic state\b|\bterrorists?\b")),
    ("ohne Schaden", _rx(r"\bintercept\w*|\bshot down\b|\bno (?:casualties|injuries|damage|deaths)\b|\bminor\b"
                         r"|\blimited\b|\bfoiled\b|\bthwarted\b|\bfalse alarm\b|\brepelled\b|\bcontained\b")),
    ("Übung/Test", _rx(r"\bdrills?\b|\bexercises?\b|\bmissile tests?\b|\btest[- ]fire\w*|\btest launch\w*")),
]
_SEV_SPECULATIVE = _rx(r"\bcould\b|\bmay\b|\bmight\b|\bwould\b|\bthreat(?:en|ens|ened|s)?\b|\bwarns? of\b|\bif\b"
                       r"|\bconsider\w*|\bplans? to\b|\bready to\b|\bprepared to\b|\bpossible\b|\bpotential\b"
                       r"|\brumou?rs?\b|\bunconfirmed\b|\bden(?:y|ies|ied)\b|\brules? out\b|\bno plans?\b|\brisk of\b")
_SEV_CALM = _rx(r"\bcease[- ]?fires?\b|\btruce\b|\barmistice\b|\bpeace\b|\bde-?escalat\w*|\btalks?\b|\bwithdraw\w*")
_TRUMP_ACTION = _rx(r"\beffective immediately\b|\bstarting (?:today|tomorrow|monday|tuesday|wednesday|thursday|friday)\b"
                    r"|\b\d+\s?%|\bsigned\b|\bexecutive order\b|\bannounc\w*|\bimpos\w*|\bwill (?:raise|increase|cut)\b")


@dataclass
class Severity:
    score: float = 0.0                   # 0..10
    minutes: int = 0                     # Pausenlänge (0 = kein STOPP)
    label: str = "keine Pause"
    base: str = ""                       # wichtigster Grund (z. B. "Angriff")
    notes: List[str] = field(default_factory=list)   # Zu-/Abschläge in Kurzform

    def describe(self) -> str:
        bits = [self.base] if self.base else []
        bits.extend(self.notes[:3])
        return ", ".join(bits)


def _actor_hits(s: str) -> List[Tuple[int, int, str, bool]]:
    """(Start, Ende, Name, Großmacht) aller Akteure; Sprecher ("US says ...") werden weggelassen."""
    hits: List[Tuple[int, int, str, bool]] = []
    for name, major, rx in _ACTORS:
        for m in rx.finditer(s):
            if _SPEAKER_RX.match(s[m.end():m.end() + 40]):
                continue
            hits.append((m.start(), m.end(), name, major))
    hits.sort()
    return hits


def _actor_bonus(s: str) -> Tuple[float, str]:
    """Bonus für die Beteiligten einer militärischen Meldung (siehe oben)."""
    actors = _actor_hits(s)
    if not actors:
        return 0.0, ""
    names = {a[2] for a in actors}
    pairs = set()
    for v in _MIL_VERB_RX.finditer(s):
        before = [a for a in actors if v.start() - 70 <= a[1] <= v.start()]
        after = [a for a in actors if v.end() <= a[0] <= v.end() + 70]
        for a in before:
            for b in after:
                if a[2] != b[2]:
                    pairs.add((a[2], b[2], a[3], b[3]))
    # "Russia-Germany war", "war between US and China": zwei Akteure direkt nebeneinander
    for i, a in enumerate(actors):
        for b in actors[i + 1:]:
            if a[2] != b[2] and 0 <= b[0] - a[1] <= 12 and _MIL_VERB_RX.search(s[max(0, a[0] - 30):b[1] + 30]):
                pairs.add((a[2], b[2], a[3], b[3]))
    best, why = 0.0, ""
    for a, b, ma, mb in pairs:
        if frozenset((a, b)) in _ONGOING:
            val, txt = -1.0, f"laufender Konflikt {a}/{b}"
        elif ma and mb:
            val, txt = 3.0, f"Großmächte {a}/{b}"
        elif ma or mb:
            val, txt = 1.5, f"{a}/{b}"
        else:
            val, txt = 1.0, f"{a}/{b}"
        if not why or val > best:
            best, why = val, txt
    if why:
        return best, why
    if names & _ONGOING_SINGLE:
        return -1.0, "laufender Konflikt " + "/".join(sorted(names & _ONGOING_SINGLE))
    majors = sorted(a[2] for a in actors if a[3])
    if majors:
        return 0.5, majors[0]
    return 0.0, ""


def headline_severity(text: str, source: str = "headlines", impact: str = "high",
                      severe: bool = False, market_tags: Optional[List[str]] = None) -> Severity:
    """Schweregrad (0..10) und Pausenlänge einer Schlagzeile bzw. eines Trump-Posts (ohne Häufungs-Zuschlag)."""
    s = _norm_text(text or "")
    if source == "trump":
        tags = list(market_tags or [])
        if not tags:
            return Severity()
        score = 2.5 + min(1.5, 0.75 * (len(tags) - 1))
        notes = [", ".join(tags[:3])]
        if _TRUMP_ACTION.search(s):
            score += 1.5
            notes.append("konkrete Maßnahme")
        if _SEV_SPECULATIVE.search(s):
            score -= 1.5
            notes.append("nur Drohung/Ankündigung")
        score = max(SEV_MIN_STOP, min(10.0, score))
        return Severity(round(score, 2), stop_minutes(score), severity_label(score), "Trump", notes)
    if impact != "high":
        return Severity()
    base, base_name = 1.5, ""
    for val, name, rx in _SEV_BASE:
        if rx.search(s):
            base, base_name = val, name
            break
    score = base
    notes: List[str] = []
    military = base_name in _MILITARY
    if military:
        bonus, who = _actor_bonus(s)
        if who:
            score += bonus
            notes.append(who)
        plus = [n for n, rx in _SEV_PLUS if rx.search(s)]
        if plus:
            score += min(1.5, 0.75 * len(plus))
            notes.extend(plus[:2])
        minus = [n for n, rx in _SEV_MINUS if rx.search(s)]
        if minus:
            score -= min(2.5, 1.0 * len(minus))
            notes.extend(minus[:2])
    if base_name and _SEV_SPECULATIVE.search(s):
        score -= 1.5
        notes.append("nur Drohung/Spekulation")
    if base_name and _SEV_CALM.search(s):
        score -= 2.0
        notes.append("Entspannung")
    if severe or base_name in ("Eilmeldung",) or military:
        score = max(score, SEV_MIN_STOP)
    score = max(0.0, min(10.0, score))
    return Severity(round(score, 2), stop_minutes(score), severity_label(score), base_name or "wichtige Meldung", notes)


# =============================================================================
#  Kalender: Parser und deutsche Terminnamen
# =============================================================================
_EVENT_NAMES_DE: List[Tuple["re.Pattern[str]", str]] = [
    (_rx(r"^core cpi"), "US-Kerninflation (Core CPI)"),
    (_rx(r"\bcpi\b"), "US-Verbraucherpreise (CPI)"),
    (_rx(r"^core pce"), "US-PCE-Kerninflation"),
    (_rx(r"\bpce\b"), "US-PCE-Inflation"),
    (_rx(r"\bppi\b"), "US-Erzeugerpreise (PPI)"),
    (_rx(r"^adp\b"), "ADP-Arbeitsmarktbericht"),
    (_rx(r"non-?farm employment change|non-?farm payrolls"), "US-Arbeitsmarktbericht (NFP)"),
    (_rx(r"unemployment rate"), "US-Arbeitslosenquote"),
    (_rx(r"unemployment claims|jobless claims"), "US-Erstanträge auf Arbeitslosenhilfe"),
    (_rx(r"average hourly earnings"), "US-Stundenlöhne"),
    (_rx(r"jolts"), "US-Stellenangebote (JOLTS)"),
    (_rx(r"federal funds rate"), "Fed-Zinsentscheid"),
    (_rx(r"fomc statement"), "Fed-Zinsentscheid (Statement)"),
    (_rx(r"fomc press conference"), "Fed-Pressekonferenz"),
    (_rx(r"fomc (?:meeting )?minutes"), "Fed-Sitzungsprotokoll"),
    (_rx(r"fomc economic projections"), "Fed-Projektionen"),
    (_rx(r"\bgdp\b"), "US-Wirtschaftswachstum (BIP)"),
    (_rx(r"retail sales"), "US-Einzelhandelsumsätze"),
    (_rx(r"ism manufacturing"), "ISM-Index Industrie"),
    (_rx(r"ism services|ism non-manufacturing"), "ISM-Index Dienstleistungen"),
    (_rx(r"uom inflation expectations"), "US-Inflationserwartung (Uni Michigan)"),
    (_rx(r"uom consumer sentiment"), "US-Verbraucherstimmung (Uni Michigan)"),
    (_rx(r"cb consumer confidence"), "US-Verbrauchervertrauen (Conference Board)"),
    (_rx(r"durable goods"), "US-Auftragseingänge langlebiger Güter"),
    (_rx(r"empire state"), "Empire-State-Index"),
    (_rx(r"philly fed"), "Philly-Fed-Index"),
    (_rx(r"crude oil inventories"), "US-Rohöllagerbestände"),
    (_rx(r"bond auction"), "US-Anleihenauktion"),
    (_rx(r"president trump speaks"), "Rede von Präsident Trump"),
    (_rx(r"opec"), "OPEC-Treffen"),
]


def event_title_de(title: str, country: str = "USD") -> str:
    """Deutscher Kurzname eines Kalendertermins (Fallback: Originaltitel)."""
    t = _clean(title, 120)
    m = re.match(r"(?i)^fed chair (\w+) speaks", t)
    if m:
        return f"Rede von Fed-Chef {m.group(1)}"
    m = re.match(r"(?i)^fomc member (\w+) speaks", t)
    if m:
        return f"Rede von Fed-Mitglied {m.group(1)}"
    for rx, name in _EVENT_NAMES_DE:
        if rx.search(t):
            return name
    if str(country).upper() == "USD":
        return f"US-Termin: {t}"
    return t


def parse_calendar(data: Any) -> List[Dict[str, Any]]:
    """ForexFactory-JSON (Liste oder Text) -> [{"t","title","country","impact","forecast","previous"}].
    Wirft ValueError bei ungültigem Format."""
    if isinstance(data, (bytes, bytearray)):
        data = bytes(data).decode("utf-8", errors="replace")
    if isinstance(data, str):
        data = json.loads(data.lstrip("\ufeff"))
    if isinstance(data, dict):
        for key in ("events", "data", "items"):
            if isinstance(data.get(key), list):
                data = data[key]
                break
    if not isinstance(data, list):
        raise ValueError("Kalender: Liste erwartet")
    events: List[Dict[str, Any]] = []
    for raw in data:
        if not isinstance(raw, dict):
            continue
        t = parse_iso_utc(raw.get("date"))
        title = _clean(raw.get("title"), 160)
        if t is None or not title:
            continue
        impact = _clean(raw.get("impact"), 20).capitalize()
        events.append({
            "t": t,
            "title": title,
            "country": _clean(raw.get("country"), 10),
            "impact": impact,
            "forecast": _clean(raw.get("forecast"), 30),
            "previous": _clean(raw.get("previous"), 30),
        })
    events.sort(key=lambda e: e["t"])
    return events


# =============================================================================
#  RSS-Parser
# =============================================================================
class _FeedError(Exception):
    def __init__(self, message: str, status: int = 0, retry_after: Optional[float] = None) -> None:
        super().__init__(message)
        self.status = status
        self.retry_after = retry_after


def _local(tag: Any) -> str:
    return str(tag).rsplit("}", 1)[-1].lower() if isinstance(tag, str) else ""


_CDATA_RX = re.compile(r"<!\[CDATA\[(.*?)\]\]>", re.S)


def _regex_items(text: str) -> List[Dict[str, str]]:
    """Notfall-Parser für kaputtes XML (z. B. unescapte Zeichen)."""
    items: List[Dict[str, str]] = []
    for block in re.findall(r"(?is)<item\b[^>]*>(.*?)</item\s*>", text):
        fields: Dict[str, str] = {}
        for m in re.finditer(r"(?is)<([\w:.-]+)\b[^>]*>(.*?)</\1\s*>", block):
            name = m.group(1).rsplit(":", 1)[-1].lower()
            raw = m.group(2)
            if "<![CDATA[" in raw:
                value = "".join(_CDATA_RX.findall(raw))
            else:
                value = html.unescape(raw)
            fields.setdefault(name, value)
        items.append(fields)
    return items


def _raw_rss_items(data: Any) -> List[Dict[str, str]]:
    if isinstance(data, str):
        raw = data.encode("utf-8", errors="replace")
    elif isinstance(data, (bytes, bytearray)):
        raw = bytes(data)
    else:
        raise ValueError("RSS: Text erwartet")
    if len(raw) > MAX_BYTES:
        raise ValueError("RSS: zu groß")
    # Keine DTDs/Entities (Schutz vor "Billion Laughs"); RSS braucht sie nicht.
    if re.search(rb"<!ENTITY", raw, re.I):
        raise ValueError("RSS: DTD/ENTITY nicht erlaubt")
    raw = re.sub(rb"(?is)<!DOCTYPE[^>\[]*>", b"", raw)
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        text = raw.decode("utf-8", errors="replace")
        items = _regex_items(text)
        if not items and "<rss" not in text[:2000].lower() and "<feed" not in text[:2000].lower():
            raise ValueError("RSS: kein gültiger Feed")
        return items
    if _local(root.tag) not in ("rss", "rdf", "feed", "channel"):
        raise ValueError("RSS: kein gültiger Feed")
    items = []
    for el in root.iter():
        if _local(el.tag) not in ("item", "entry"):
            continue
        fields: Dict[str, str] = {}
        for child in list(el):
            name = _local(child.tag)
            if name == "link" and not (child.text or "").strip() and child.get("href"):
                value = child.get("href") or ""        # Atom
            else:
                value = "".join(child.itertext())
            fields.setdefault(name, value)
        items.append(fields)
    return items


_FJ_PREFIX_RX = re.compile(r"^\s*financial\s*juice\s*:\s*", re.I)
_NO_TITLE_RX = re.compile(r"^\s*(?:\[no title\].*|rt:?)\s*$", re.I)


def parse_rss(data: Any, source: str, fetched_at: Optional[float] = None) -> List[Dict[str, Any]]:
    """RSS 2.0 -> [{"id","t","title","link","text"}] (neueste zuerst). Wirft ValueError."""
    src = _norm_source(source)
    if src not in ("headlines", "trump"):
        raise ValueError(f"Unbekannte Quelle: {source!r}")
    fallback_t = float(fetched_at) if fetched_at is not None else time.time()
    out: List[Dict[str, Any]] = []
    for f in _raw_rss_items(data):
        title_raw = html.unescape(f.get("title") or "")
        link = _safe_link(f.get("link") or f.get("guid") or "")
        guid = _clean(f.get("guid") or "", 300)
        t = parse_rfc822_utc(f.get("pubdate") or f.get("date") or f.get("published") or f.get("updated") or "")
        if t is None:
            t = fallback_t
        if src == "headlines":
            title = _clean(_FJ_PREFIX_RX.sub("", title_raw))
            text = title
        else:
            desc = html_to_text(f.get("description") or f.get("encoded") or f.get("content") or "")
            title = _clean(title_raw)
            if not title or _NO_TITLE_RX.match(title):
                repost = title.upper().startswith("RT") or desc.upper().startswith("RT")
                if desc and not _NO_TITLE_RX.match(desc):
                    title = _clean(desc)
                else:
                    title = "(Repost ohne Text)" if repost else "(Bild/Video ohne Text)"
            text = desc or title
        if not title:
            continue
        ident = guid or link or hashlib.sha1(f"{title}|{t}".encode("utf-8")).hexdigest()[:20]
        out.append({"id": f"{src}:{ident}", "t": float(t), "title": title, "link": link,
                    "text": _clean(text, TEXT_MAX)})
    out.sort(key=lambda i: i["t"], reverse=True)
    return out


def _norm_source(source: Any) -> str:
    s = str(source or "").strip().lower().replace(" ", "")
    if s in ("headlines", "headline", "fj", "financialjuice", "juice", "rss"):
        return "headlines"
    if s in ("trump", "truth", "truthsocial", "trumpstruth"):
        return "trump"
    if s in ("calendar", "kalender", "ff", "forexfactory"):
        return "calendar"
    return s


# =============================================================================
#  Einstellungen (tolerant aus Config / Getter / dict)
# =============================================================================
class NewsSettings(NamedTuple):
    enabled: bool = True
    calendar: bool = True
    headlines: bool = True
    trump: bool = True
    blackout_before_min: float = 15.0
    blackout_after_min: float = 30.0
    close_before_high: bool = True
    trump_pause_min: float = 20.0


def _as_bool(value: Any, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    s = str(value).strip().lower()
    if s in ("1", "true", "yes", "y", "on", "ja", "an"):
        return True
    if s in ("0", "false", "no", "n", "off", "nein", "aus"):
        return False
    return default


def _as_float(value: Any, default: float, lo: float = 0.0, hi: float = 240.0) -> float:
    if value is None or value == "":
        return default
    try:
        number = float(str(value).replace(",", ".")) if isinstance(value, str) else float(value)
    except (TypeError, ValueError):
        return default
    if not math.isfinite(number):
        return default
    return min(hi, max(lo, number))


def _cfg_value(cfg: Any, name: str) -> Any:
    if cfg is None:
        return None
    if isinstance(cfg, dict):
        for key in (name, name.upper()):
            if key in cfg:
                return cfg[key]
        env = cfg.get("env")
        if isinstance(env, dict):
            return env.get(name.upper(), env.get(name))
        return None
    return getattr(cfg, name, None)


def settings_from(cfg: Any) -> NewsSettings:
    d = NewsSettings()
    return NewsSettings(
        enabled=_as_bool(_cfg_value(cfg, "news_enabled"), d.enabled),
        calendar=_as_bool(_cfg_value(cfg, "news_calendar"), d.calendar),
        headlines=_as_bool(_cfg_value(cfg, "news_headlines"), d.headlines),
        trump=_as_bool(_cfg_value(cfg, "news_trump"), d.trump),
        blackout_before_min=_as_float(_cfg_value(cfg, "news_blackout_before_min"), d.blackout_before_min),
        blackout_after_min=_as_float(_cfg_value(cfg, "news_blackout_after_min"), d.blackout_after_min),
        close_before_high=_as_bool(_cfg_value(cfg, "news_close_before_high"), d.close_before_high),
        trump_pause_min=_as_float(_cfg_value(cfg, "news_trump_pause_min"), d.trump_pause_min),
    )


# =============================================================================
#  NewsMonitor
# =============================================================================
def _set_severity(item: Dict[str, Any]) -> Dict[str, Any]:
    """Schwere + Pausenlänge an einem Eintrag speichern (Schlagzeile: allgemein, Trump: Markt-Stichwörter)."""
    text = item.get("text") or item.get("title") or ""
    if item.get("source") == "trump" or item.get("trump_post"):
        tv = headline_severity(text, "trump", market_tags=item.get("market_tags"))
        item.update(tsev=tv.score, tstop_min=tv.minutes, tsev_txt=tv.describe())
    if item.get("source") == "trump":
        item.update(sev=0.0, stop_min=0, sev_label="", sev_txt="", sev_base="")
        return item
    sv = headline_severity(text, "headlines", str(item.get("impact") or "low"), bool(item.get("severe")))
    item.update(sev=sv.score, stop_min=sv.minutes, sev_label=sv.label, sev_txt=sv.describe(), sev_base=sv.base)
    return item


# Wirtschaftskalender: Pause je nach Bedeutung des Termins (Anteil von NEWS_BLACKOUT_BEFORE/AFTER_MIN)
#   A (CPI, NFP, Fed-Zinsentscheid/Statement/Pressekonferenz):           voll  (Standard 15 / 30 Min)
#   B (PCE, BIP, Einzelhandel, PPI, ISM, JOLTS, Arbeitslosenquote, Löhne,
#      Fed-Chef-Rede, Fed-Protokoll/-Projektionen):                        2/3 davor, 1/2 danach (10 / 15)
#   C (alle übrigen "High"-Termine, z. B. Erstanträge, ADP, Uni Michigan):  1/3 davor, 1/3 danach (5 / 10),
#      Positionen werden vor C-Terminen nicht automatisch geschlossen.
_TIER_A_RX = _rx(r"\bcpi\b|non-?\s?farm|federal funds rate|fomc statement|fomc press conference")
_TIER_B_RX = _rx(r"\bpce\b|\bgdp\b|retail sales|\bppi\b|\bism\b|jolts|fed chair|unemployment rate|"
                 r"average hourly earnings|fomc (?:meeting )?minutes|economic projections")
_TIER_FACTORS = {"A": (1.0, 1.0), "B": (2.0 / 3.0, 0.5), "C": (1.0 / 3.0, 1.0 / 3.0)}


def event_tier(title: str) -> str:
    t = str(title or "")
    if _TIER_A_RX.search(t):
        return "A"
    if _TIER_B_RX.search(t):
        return "B"
    return "C"


def event_window(title: str, before_sec: float, after_sec: float) -> Tuple[float, float, str]:
    """(Pause davor, Pause danach in Sekunden, Stufe) für einen High-Impact-Termin."""
    tier = event_tier(title)
    fb, fa = _TIER_FACTORS[tier]
    return before_sec * fb, after_sec * fa, tier


class _SourceState:
    def __init__(self, key: str) -> None:
        self.key = key
        self.ok = False
        self.ok_at: Optional[float] = None       # Unix-Zeit des letzten erfolgreichen Abrufs
        self.attempt_at: Optional[float] = None
        self.attempted = False                   # seit Start mindestens ein Abrufversuch
        self.from_cache = False
        self.error = ""
        self.fails = 0
        self.next_due = 0.0                      # time.monotonic()
        self.last_attempt_mono: Optional[float] = None
        self.busy = False                        # Abruf läuft gerade
        self.last_status = 0


@dataclass
class _Cond:
    rank: int            # 1 = VORSICHT, 2 = STOPP
    prio: int            # kleiner = wichtiger (bei gleicher Stufe)
    reason: str
    until: Optional[float]
    kind: str


class NewsMonitor:
    """Holt Kalender, FinancialJuice und Trump-Posts im Hintergrund und bewertet die Lage.

    cfg: Config-Objekt, Getter (``lambda: runtime.cfg``) oder dict; gelesen werden (tolerant,
    fehlende Felder = Standard) news_enabled, news_calendar, news_headlines, news_trump,
    news_blackout_before_min, news_blackout_after_min, news_close_before_high, news_trump_pause_min.
    enabled/calendar/headlines/trump: optionale feste Overrides (None = aus cfg).
    Keine Methode wirft Ausnahmen in den Aufrufer (außer bei Programmierfehlern in Tests)."""

    def __init__(self, cfg: Any = None, data_dir: Any = None, *,
                 enabled: Optional[bool] = None, calendar: Optional[bool] = None,
                 headlines: Optional[bool] = None, trump: Optional[bool] = None,
                 urls: Optional[Dict[str, str]] = None, cache_name: str = CACHE_NAME,
                 load_cache: bool = True) -> None:
        self._cfg_src = cfg
        self.data_dir: Optional[Path] = Path(data_dir) if data_dir is not None else None
        self.cache_path: Optional[Path] = (self.data_dir / cache_name) if self.data_dir is not None else None
        self._overrides = {"enabled": enabled, "calendar": calendar, "headlines": headlines, "trump": trump}
        self.urls: Dict[str, str] = dict(DEFAULT_URLS)
        if urls:
            self.urls.update({k: v for k, v in urls.items() if v})

        self._st: Dict[str, _SourceState] = {k: _SourceState(k) for k in SOURCES}
        self._cal_parts: Dict[str, Dict[str, Any]] = {}
        self._events: List[Dict[str, Any]] = []
        self._items: Dict[str, Dict[str, Dict[str, Any]]] = {"headlines": {}, "trump": {}}
        self._sorted: Dict[str, List[Dict[str, Any]]] = {"headlines": [], "trump": []}
        self._version = 0
        self._memo: Optional[Tuple[Any, NewsAssessment]] = None
        self._last_level: Optional[str] = None
        self._assess_error_logged = False

        self._running = False
        self._tasks: Dict[str, "asyncio.Task[Any]"] = {}
        self._session: Any = None
        self._ssl: Any = None
        self._validators: Dict[str, Dict[str, str]] = {}   # url -> ETag/Last-Modified
        self._next_week_due = 0.0
        self._dirty = False

        if load_cache:
            self.load_cache()

    # ------------------------------------------------------------------ Einstellungen
    def _cfg(self) -> Any:
        src = self._cfg_src
        if callable(src) and not isinstance(src, dict):
            try:
                return src()
            except Exception:
                return None
        return src

    def settings(self) -> NewsSettings:
        s = settings_from(self._cfg())
        o = self._overrides
        return s._replace(
            enabled=s.enabled if o["enabled"] is None else bool(o["enabled"]),
            calendar=s.calendar if o["calendar"] is None else bool(o["calendar"]),
            headlines=s.headlines if o["headlines"] is None else bool(o["headlines"]),
            trump=s.trump if o["trump"] is None else bool(o["trump"]),
        )

    def _source_enabled(self, key: str, s: Optional[NewsSettings] = None) -> bool:
        s = s or self.settings()
        return bool(s.enabled and getattr(s, key))

    @property
    def running(self) -> bool:
        return self._running

    # ------------------------------------------------------------------ Daten einspielen
    def ingest_calendar(self, json_list: Any, fetched_at: Optional[float] = None, part: str = "thisweek") -> int:
        """Kalender-Rohdaten (Liste/JSON-Text) übernehmen. Rückgabe: Anzahl Termine, -1 bei Fehler."""
        fetched = float(fetched_at) if fetched_at is not None else time.time()
        st = self._st["calendar"]
        try:
            events = parse_calendar(json_list)
        except Exception as exc:
            if part == "thisweek":
                st.ok = False
                st.error = "Ungültige Kalenderdaten"
            self._bump()
            log.debug("Kalender (%s) nicht lesbar: %r", part, exc)
            return -1
        old = (self._cal_parts.get(part) or {}).get("events")
        changed = old != events
        self._cal_parts[part] = {"fetched_at": fetched, "events": events}
        if changed:
            self._rebuild_events()
        if part == "thisweek":
            st.ok = True
            st.ok_at = fetched
            st.error = ""
            st.from_cache = False
        self._bump(dirty=changed)
        self.save_cache()
        return len(events)

    def ingest_rss(self, source: str, xml_text: Any, fetched_at: Optional[float] = None) -> int:
        """RSS-Rohdaten übernehmen (source: "headlines"/"financialjuice" oder "trump").
        Rückgabe: Anzahl Einträge im Feed, -1 bei Fehler."""
        src = _norm_source(source)
        if src not in ("headlines", "trump"):
            log.debug("ingest_rss: unbekannte Quelle %r", source)
            return -1
        fetched = float(fetched_at) if fetched_at is not None else time.time()
        st = self._st[src]
        try:
            items = parse_rss(xml_text, src, fetched)
        except Exception as exc:
            st.ok = False
            st.error = "Ungültiger Feed"
            self._bump()
            log.debug("Feed %s nicht lesbar: %r", src, exc)
            return -1
        added = self._merge_items(src, items, fetched)
        st.ok = True
        st.ok_at = fetched
        st.error = ""
        st.from_cache = False
        self._bump(dirty=added > 0)
        self.save_cache()
        return len(items)

    def _merge_items(self, src: str, items: Iterable[Dict[str, Any]], ref_time: float) -> int:
        store = self._items[src]
        added = 0
        for raw in items:
            ident = raw.get("id")
            if not ident or ident in store:
                continue
            item = dict(raw)
            c = classify(item.get("text") or item.get("title") or "", src, title=item.get("title"))
            item.update(source=src, impact=c.impact, bias=c.bias, tags=c.tags, severe=c.severe,
                        market_tags=c.market_tags, trump_post=c.trump_post,
                        release_bias=_release_bias(item.get("title") or "") if src == "headlines" else None)
            _set_severity(item)
            store[ident] = item
            added += 1
        # aufräumen: zu alte / zu viele Einträge
        horizon = ref_time - MAX_ITEM_AGE_SEC
        ordered = sorted((i for i in store.values() if i["t"] >= horizon), key=lambda i: i["t"], reverse=True)
        ordered = ordered[: MAX_ITEMS[src]]
        self._items[src] = {i["id"]: i for i in ordered}
        self._sorted[src] = ordered
        return added

    def _rebuild_events(self) -> None:
        seen = set()
        merged: List[Dict[str, Any]] = []
        for part in ("thisweek", "nextweek"):
            for ev in (self._cal_parts.get(part) or {}).get("events", []):
                key = (int(ev["t"]), ev["title"], ev["country"])
                if key in seen:
                    continue
                seen.add(key)
                merged.append(ev)
        merged.sort(key=lambda e: e["t"])
        self._events = merged

    def _bump(self, dirty: bool = False) -> None:
        self._version += 1
        self._memo = None
        if dirty:
            self._dirty = True

    # ------------------------------------------------------------------ Cache
    def load_cache(self) -> bool:
        if self.cache_path is None:
            return False
        try:
            data = json.loads(self.cache_path.read_text(encoding="utf-8"))
            if not isinstance(data, dict) or data.get("version") != CACHE_VERSION:
                return False
        except FileNotFoundError:
            return False
        except Exception as exc:
            log.debug("News-Cache nicht lesbar: %r", exc)
            return False
        try:
            cal = data.get("calendar") or {}
            parts = cal.get("parts") or {}
            for part, payload in parts.items():
                if part not in ("thisweek", "nextweek") or not isinstance(payload, dict):
                    continue
                events = [e for e in payload.get("events", []) if isinstance(e, dict)
                          and isinstance(e.get("t"), (int, float)) and e.get("title")]
                for e in events:
                    e.setdefault("country", "")
                    e.setdefault("impact", "")
                    e.setdefault("forecast", "")
                    e.setdefault("previous", "")
                self._cal_parts[part] = {"fetched_at": float(payload.get("fetched_at") or 0.0), "events": events}
            self._rebuild_events()
            if isinstance(cal.get("ok_at"), (int, float)):
                self._st["calendar"].ok_at = float(cal["ok_at"])
                self._st["calendar"].from_cache = True
            for src in ("headlines", "trump"):
                block = data.get(src) or {}
                items = []
                for raw in block.get("items", []):
                    if not isinstance(raw, dict) or not raw.get("id") or not isinstance(raw.get("t"), (int, float)):
                        continue
                    items.append({"id": str(raw["id"]), "t": float(raw["t"]), "title": _clean(raw.get("title")),
                                  "link": _safe_link(raw.get("link")), "text": _clean(raw.get("text"), TEXT_MAX)})
                ref = max([i["t"] for i in items] + [float(block.get("ok_at") or 0.0)]) if items else time.time()
                self._merge_items(src, items, ref)
                if isinstance(block.get("ok_at"), (int, float)):
                    self._st[src].ok_at = float(block["ok_at"])
                    self._st[src].from_cache = True
            self._bump()
            return True
        except Exception as exc:
            log.debug("News-Cache unvollständig: %r", exc)
            return False

    def save_cache(self) -> bool:
        if self.cache_path is None or not self._dirty:
            return False
        try:
            data = {
                "version": CACHE_VERSION,
                "saved_at": time.time(),
                "calendar": {"ok_at": self._st["calendar"].ok_at, "parts": self._cal_parts},
            }
            for src in ("headlines", "trump"):
                data[src] = {
                    "ok_at": self._st[src].ok_at,
                    "items": [{k: i.get(k) for k in ("id", "t", "title", "link", "text")} for i in self._sorted[src]],
                }
            self.cache_path.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.cache_path.with_name(self.cache_path.name + ".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            os.replace(str(tmp), str(self.cache_path))
            self._dirty = False
            return True
        except Exception as exc:
            log.debug("News-Cache nicht speicherbar: %r", exc)
            return False

    # ------------------------------------------------------------------ Bewertung
    def assess(self, now: Optional[float] = None) -> NewsAssessment:
        """Nachrichtenlage zum Zeitpunkt now (Unix-Sekunden, UTC). Wirft nie.
        Ergebnis wird pro Sekunde gecacht (billig genug für jeden Tick)."""
        if now is None:
            now = time.time()
        try:
            now = float(now)
            s = self.settings()
            key = (math.floor(now), self._version, s, self._running)
            memo = self._memo
            if memo is not None and memo[0] == key:
                return memo[1]
            result = self._assess(now, s)
            self._memo = (key, result)
            self._log_transition(result, now)
            return result
        except Exception as exc:  # pragma: no cover - Sicherheitsnetz
            if not self._assess_error_logged:
                self._assess_error_logged = True
                log.error("News-Auswertung fehlgeschlagen: %r", exc)
            return NewsAssessment(level="VORSICHT", reason="News-Auswertung gestört – vorsichtshalber VORSICHT",
                                  risk_mult=RISK_MULT["VORSICHT"], computed_at=time.time())

    def _log_transition(self, res: NewsAssessment, now: float) -> None:
        if abs(now - time.time()) > 300:         # Tests/Backtests mit fremder Zeit nicht loggen
            return
        if res.level != self._last_level:
            if self._last_level is not None or res.level != "NORMAL":
                log.info("News-Lage: %s – %s", res.level, res.reason)
            self._last_level = res.level

    def _assess(self, now: float, s: NewsSettings) -> NewsAssessment:
        sources = self._sources_info(now, s)
        if not s.enabled:
            return NewsAssessment(level="NORMAL", reason="News-Filter ausgeschaltet", bias=0.0, risk_mult=1.0,
                                  sources=sources, enabled=False, computed_at=now)
        conds: List[_Cond] = []
        close_ev: Optional[Dict[str, Any]] = None
        before = s.blackout_before_min * 60.0
        after = s.blackout_after_min * 60.0
        med = MEDIUM_EVENT_WINDOW_MIN * 60.0

        # --- Wirtschaftskalender -------------------------------------------------
        if s.calendar:
            window = (now - max(after, med) - 1.0, now + max(before, med, CLOSE_BEFORE_SEC) + 1.0)
            for ev in self._relevant_events(*window):
                dt = ev["t"] - now                      # > 0: Termin liegt in der Zukunft
                name = event_title_de(ev["title"], ev["country"])
                if ev["impact"] == "High":
                    b_sec, a_sec, tier = event_window(ev["title"], before, after)
                    if -a_sec <= dt <= b_sec:
                        conds.append(_Cond(2, 0, self._event_reason(name, dt, a_sec), ev["t"] + a_sec,
                                           "calendar_pre" if dt >= 0 else "calendar_post"))
                    if s.close_before_high and tier != "C" and 0.0 <= dt <= CLOSE_BEFORE_SEC:
                        if close_ev is None or ev["t"] < close_ev["t"]:
                            close_ev = ev
                elif ev["impact"] == "Medium":
                    if -med <= dt <= med:
                        txt = self._event_reason(name, dt, med, "Vorsicht") + " (mittlere Bedeutung)"
                        conds.append(_Cond(1, 1, txt, ev["t"] + med, "calendar_medium"))
            if self._calendar_stale(now):
                conds.append(_Cond(1, 9, "Wirtschaftskalender nicht erreichbar", None, "calendar_stale"))

        # --- Schlagzeilen (FinancialJuice) ---------------------------------------
        if s.headlines:
            conds.extend(self._headline_conds(now))

        # --- Trump-Posts ----------------------------------------------------------
        pause = s.trump_pause_min * 60.0
        if pause > 0:
            posts: List[Dict[str, Any]] = []
            if s.trump:
                posts.extend(self._recent("trump", now, pause))
            if s.headlines:
                posts.extend(i for i in self._recent("headlines", now, pause) if i.get("trump_post"))
            stop_best: Optional[Tuple[float, Dict[str, Any], int]] = None
            for p in posts:
                if not p.get("market_tags"):
                    continue
                if "tstop_min" not in p:
                    _set_severity(p)
                mins = int(min(float(p.get("tstop_min") or 0), s.trump_pause_min))
                until = p["t"] + mins * 60.0
                if mins > 0 and until > now and (stop_best is None or until > stop_best[0]):
                    stop_best = (until, p, mins)
            if stop_best is not None:
                until, p, mins = stop_best
                age = max(0.0, now - p["t"])
                conds.append(_Cond(2, 2, f"Trump-Post {_ago(age)} ({', '.join(p['market_tags'][:3])}) – Pause {mins} Min",
                                   until, "trump_market"))
            if posts:
                p = max(posts, key=lambda i: i["t"])
                age = max(0.0, now - p["t"])
                conds.append(_Cond(1, 3, f"Trump-Post {_ago(age)}", p["t"] + pause, "trump"))

        # --- zusammenführen -------------------------------------------------------
        rank = max([c.rank for c in conds], default=0)
        level = LEVELS[rank]
        top = sorted((c for c in conds if c.rank == rank), key=lambda c: (c.prio, -(c.until or now)))
        ordered = sorted(conds, key=lambda c: (-c.rank, c.prio, -(c.until or now)))
        reasons: List[str] = []
        for c in ordered:
            if c.reason not in reasons:
                reasons.append(c.reason)
        if top:
            reason = top[0].reason
            untils = [c.until for c in top if c.until is not None]
            until: Optional[float] = max(untils) if untils else None
        else:
            reason = self._calm_reason(now, s)
            until = None

        res = NewsAssessment(
            level=level,
            reason=reason,
            bias=self._bias(now, s),
            risk_mult=RISK_MULT[level],
            close_positions=close_ev is not None,
            upcoming=self._upcoming(now, s),
            headlines=self._headline_list(now, s),
            sources=sources,
            reasons=reasons[:6],
            until=until,
            enabled=True,
            computed_at=now,
            release=self._release(now, s),
            kinds=sorted({c.kind for c in conds}),
            stop_kinds=sorted({c.kind for c in conds if c.rank >= 2}),
        )
        if close_ev is not None:
            res.close_key = f"{_iso(close_ev['t'])}|{close_ev['country']}|{close_ev['title']}"
            res.close_reason = f"News: {event_title_de(close_ev['title'], close_ev['country'])}"
        return res

    # ------------------------------------------------------------------ Veröffentlichungen (v3)
    def recent_release(self, now: Optional[float] = None) -> Optional[Dict[str, Any]]:
        """Letzte wichtige Veröffentlichung der letzten 30 Min (oder None). Wirft nie.

        {"title", "time" (Unix), "minutes_since", "surprise_bias" (-1..1, 0 = keine/unklar),
         "source" ("calendar"|"headline"), "impact" ("high"), "kind" ("data"|"headline"),
         "has_actual" (Ist/Prognose-Schlagzeile gefunden), "id"}"""
        try:
            now = time.time() if now is None else float(now)
            return self._release(now, self.settings())
        except Exception as exc:  # pragma: no cover - Sicherheitsnetz
            log.debug("recent_release fehlgeschlagen: %r", exc)
            return None

    @staticmethod
    def _rb(item: Dict[str, Any]) -> Optional[int]:
        if "release_bias" not in item:
            item["release_bias"] = _release_bias(item.get("title") or "")
        return item["release_bias"]

    def _release(self, now: float, s: NewsSettings) -> Optional[Dict[str, Any]]:
        if not s.enabled:
            return None
        heads: List[Dict[str, Any]] = []
        if s.headlines:
            heads = [i for i in self._recent("headlines", now, RELEASE_LOOKBACK_SEC + RELEASE_MATCH_SEC)]
        data_heads = [i for i in heads if self._rb(i) is not None and i.get("impact") == "high"]

        def out(t: float, title: str, bias: float, source: str, kind: str, has_actual: bool) -> Dict[str, Any]:
            b = max(-1.0, min(1.0, float(bias)))
            return {"title": title, "time": round(float(t), 3),
                    "minutes_since": round(max(0.0, now - t) / 60.0, 2), "surprise_bias": round(b, 2),
                    "source": source, "impact": "high", "kind": kind, "has_actual": bool(has_actual),
                    "id": f"{source}|{int(t)}|{title[:40]}"}

        data: List[Dict[str, Any]] = []
        used_ids = set()
        if s.calendar:
            for ev in self._relevant_events(now - RELEASE_LOOKBACK_SEC, now):
                if ev["impact"] != "High":
                    continue
                t = float(ev["t"])
                match = [i for i in data_heads if abs(i["t"] - t) <= RELEASE_MATCH_SEC]
                if match:
                    used_ids.update(i["id"] for i in match)
                    bias = sum(float(self._rb(i) or 0) for i in match) / len(match)
                else:
                    near = [i for i in heads if i["t"] >= t - RELEASE_MATCH_SEC and i.get("bias")
                            and i.get("impact") in ("high", "medium")]
                    bias = (sum(float(i["bias"]) for i in near) / len(near)) if near else 0.0
                data.append(out(t, event_title_de(ev["title"], ev["country"]), bias, "calendar", "data",
                                bool(match)))
        # Daten-Schlagzeilen ohne Kalendertermin: zeitlich gruppieren (±3 Min)
        rest = sorted((i for i in data_heads if i["id"] not in used_ids and now - i["t"] < RELEASE_LOOKBACK_SEC),
                      key=lambda i: i["t"])
        group: List[Dict[str, Any]] = []
        for item in rest + [None]:  # type: ignore[list-item]
            if item is not None and group and item["t"] - group[0]["t"] <= RELEASE_MATCH_SEC:
                group.append(item)
                continue
            if group:
                bias = sum(float(self._rb(i) or 0) for i in group) / len(group)
                data.append(out(group[0]["t"], _clean(group[0]["title"], 90), bias, "headline", "data", True))
            group = [item] if item is not None else []
        if data:
            return max(data, key=lambda r: r["time"])
        generic = [i for i in heads if i.get("impact") == "high" and now - i["t"] < RELEASE_LOOKBACK_SEC]
        if generic:
            i = max(generic, key=lambda x: x["t"])
            return out(i["t"], _clean(i["title"], 90), float(i.get("bias") or 0), "headline", "headline", False)
        return None

    @staticmethod
    def _event_reason(name: str, dt: float, after: float, word: str = "Pause") -> str:
        if dt > 0:
            return f"{name} in {_fmt_dur(dt)}" + (f" – Pause bis {_fmt_dur(after)} danach" if word == "Pause" else "")
        if dt == 0:
            return f"{name} jetzt"
        rest = after + dt
        return f"{name} {_ago(-dt)} – {word} noch {_fmt_dur(rest)}"

    def _calm_reason(self, now: float, s: NewsSettings) -> str:
        if s.calendar:
            for ev in self._relevant_events(now, now + 12 * 3600.0):
                if ev["impact"] == "High":
                    name = event_title_de(ev["title"], ev["country"])
                    return f"Ruhige Nachrichtenlage – nächster wichtiger Termin: {name} in {_fmt_dur(ev['t'] - now)}"
        return "Ruhige Nachrichtenlage"

    def _relevant_events(self, t_from: float, t_to: float) -> List[Dict[str, Any]]:
        return [ev for ev in self._events
                if t_from <= ev["t"] <= t_to and str(ev["country"]).upper() in RELEVANT_COUNTRIES
                and ev["impact"] in ("High", "Medium")]

    def _recent(self, src: str, now: float, max_age: float) -> List[Dict[str, Any]]:
        """Einträge mit Alter < max_age (Zeitstempel bis 2 Min in der Zukunft zählen als 'jetzt')."""
        out = []
        for item in self._sorted[src]:            # neueste zuerst
            t = item["t"]
            if t > now + FUTURE_TOLERANCE_SEC:
                continue
            if now - t >= max_age:
                break
            out.append(item)
        return out

    def _headline_conds(self, now: float) -> List[_Cond]:
        conds: List[_Cond] = []
        burst_win = HEADLINE_BURST_WINDOW_MIN * 60.0
        look = STOP_MIN_CAP * 60.0 + SEV_CLUSTER_WIN_SEC
        recent = [i for i in self._recent("headlines", now, look) if i["impact"] == "high"]
        if not recent:
            return conds
        for i in recent:
            if "sev" not in i:
                _set_severity(i)
        # 1) Schwere je Meldung -> eigene Pausenlänge (+ Zuschlag, wenn sich die Lage zuspitzt)
        best: Optional[Tuple[float, Dict[str, Any], float, int, int]] = None
        for i in recent:
            sev = float(i.get("sev") or 0.0)
            if sev < SEV_MIN_STOP:
                continue
            n = sum(1 for j in recent if j is not i and 0.0 <= i["t"] - j["t"] <= SEV_CLUSTER_WIN_SEC
                    and float(j.get("sev") or 0.0) >= SEV_MIN_STOP)
            score = min(10.0, sev + min(1.5, 0.5 * n))
            mins = stop_minutes(score)
            until = i["t"] + mins * 60.0
            if until > now and (best is None or until > best[0]):
                best = (until, i, score, mins, n)
        if best is not None:
            until, i, score, mins, n = best
            age = max(0.0, now - i["t"])
            base = str(i.get("sev_base") or "")
            label = "Eilmeldung" if base == "Eilmeldung" else ("Krisen-Meldung" if i.get("severe") else "Wichtige Meldung")
            more = f", {n} weitere Meldung{'en' if n != 1 else ''}" if n else ""
            conds.append(_Cond(2, 1, f"{label} {_ago(age)} – Pause {mins} Min (Schwere {_de1(score)}/10, "
                                     f"{severity_label(score)}{more}): {_clean(i['title'], 90)}",
                               until, "headline_severe"))
        # 2) Häufung: >= 2 wichtige Schlagzeilen innerhalb von < 5 Min -> kurze Pause 2 Min (ab 4: 3 Min)
        asc = sorted((i for i in recent if now - i["t"] < burst_win + 60.0 * BURST_STOP_MIN[1]),
                     key=lambda i: i["t"])
        burst: Optional[Tuple[float, int, int]] = None
        for j, item in enumerate(asc):
            tj = item["t"]
            n = sum(1 for k in range(j) if tj - asc[k]["t"] < burst_win) + 1
            if n < 2:
                continue
            mins = BURST_STOP_MIN[1] if n >= 4 else BURST_STOP_MIN[0]
            until = tj + mins * 60.0
            if until > now and (burst is None or until > burst[0]):
                burst = (until, n, mins)
        if burst is not None:
            until, n, mins = burst
            conds.append(_Cond(2, 3, f"{n} wichtige Schlagzeilen in 5 Min – kurze Pause {mins} Min", until,
                               "headline_burst"))
        # 3) wichtige Schlagzeile < 10 Min: VORSICHT
        caution = [i for i in recent if now - i["t"] < HEADLINE_CAUTION_MIN * 60.0]
        if caution:
            i = caution[0]
            age = max(0.0, now - i["t"])
            conds.append(_Cond(1, 2, f"Wichtige Schlagzeile {_ago(age)}: {_clean(i['title'], 90)}",
                               i["t"] + HEADLINE_CAUTION_MIN * 60.0, "headline"))
        return conds

    def _calendar_stale(self, now: float) -> bool:
        st = self._st["calendar"]
        fresh = st.ok_at is not None and (now - st.ok_at) <= CALENDAR_STALE_SEC
        if fresh:
            return False
        if self._events:
            lo = self._events[0]["t"] - CALENDAR_COVER_MARGIN_SEC
            hi = self._events[-1]["t"] + CALENDAR_COVER_MARGIN_SEC
            if lo <= now <= hi:
                return False                     # Cache deckt "jetzt" ab
            return True
        if self._running and not st.attempted:
            return False                         # erster Abruf läuft gerade
        return True

    def _bias(self, now: float, s: NewsSettings) -> float:
        num = 0.0
        den = 0.0
        max_age = BIAS_MAX_AGE_MIN * 60.0
        for src in ("headlines", "trump"):
            if not getattr(s, src):
                continue
            for item in self._recent(src, now, max_age):
                b = item.get("bias") or 0
                if not b:
                    continue
                age_min = max(0.0, now - item["t"]) / 60.0
                w = IMPACT_WEIGHT.get(item.get("impact"), 0.3) * 0.5 ** (age_min / BIAS_HALF_LIFE_MIN)
                num += b * w
                den += w
        if den <= 0:
            return 0.0
        value = num / max(1.0, den)
        return round(max(-1.0, min(1.0, value)), 3)

    def _upcoming(self, now: float, s: NewsSettings) -> List[Dict[str, Any]]:
        if not s.calendar:
            return []
        after = s.blackout_after_min * 60.0
        before = s.blackout_before_min * 60.0
        med = MEDIUM_EVENT_WINDOW_MIN * 60.0
        out = []
        for ev in self._relevant_events(now - max(after, med), now + UPCOMING_HORIZON_SEC):
            dt = ev["t"] - now
            if ev["impact"] == "High":
                b_sec, a_sec, _tier = event_window(ev["title"], before, after)
                if dt < -a_sec:
                    continue
                active = -a_sec <= dt <= b_sec
            else:
                if dt < -med:
                    continue
                active = -med <= dt <= med
            minutes = int(math.ceil(dt / 60.0 - 1e-9)) if dt >= 0 else -int(math.floor(-dt / 60.0 + 1e-9))
            out.append({
                "time": _iso(ev["t"]),
                "title": ev["title"],
                "title_de": event_title_de(ev["title"], ev["country"]),
                "country": ev["country"],
                "impact": ev["impact"],
                "minutes": minutes,
                "active": active,
                "forecast": ev.get("forecast", ""),
                "previous": ev.get("previous", ""),
            })
            if len(out) >= UPCOMING_MAX:
                break
        return out

    def _headline_list(self, now: float, s: NewsSettings) -> List[Dict[str, Any]]:
        items: List[Dict[str, Any]] = []
        limit = now + FUTURE_TOLERANCE_SEC          # nichts "aus der Zukunft" (Tests/Backtests)
        for src in ("headlines", "trump"):
            if getattr(s, src):
                items.extend([i for i in self._sorted[src] if i["t"] <= limit][:HEADLINES_MAX])
        items.sort(key=lambda i: i["t"], reverse=True)
        out = []
        for i in items[:HEADLINES_MAX]:
            out.append({
                "time": _iso(i["t"]),
                "source": "Trump" if i["source"] == "trump" else "FinancialJuice",
                "title": i["title"],
                "impact": i["impact"],
                "bias": int(i.get("bias") or 0),
                "tags": list(i.get("tags") or []),
                "link": i.get("link") or "",
                "minutes_ago": max(0, int((now - i["t"]) // 60)),
                "id": i["id"],
                "severity": round(float(i.get("tsev" if i["source"] == "trump" else "sev") or 0.0), 1),
                "stop_min": int(i.get("tstop_min" if i["source"] == "trump" else "stop_min") or 0),
                "severity_text": str(i.get("tsev_txt" if i["source"] == "trump" else "sev_txt") or ""),
            })
        return out

    def _sources_info(self, now: float, s: NewsSettings) -> Dict[str, Dict[str, Any]]:
        out: Dict[str, Dict[str, Any]] = {}
        for key in SOURCES:
            st = self._st[key]
            enabled = bool(s.enabled and getattr(s, key))
            count = len(self._events) if key == "calendar" else len(self._sorted[key])
            if not enabled:
                state, ok, err = "off", False, "ausgeschaltet"
            elif st.ok:
                state, ok, err = "ok", True, ""
            elif st.attempted and st.error:
                state, ok = "error", False
                err = st.error + (" – zeige gespeicherte Daten" if count else "")
            elif self._running and not st.attempted:
                state, ok, err = "loading", False, "lädt …"
            elif count and st.from_cache:
                state, ok, err = "cached", False, "gespeicherte Daten (noch nicht aktualisiert)"
            elif st.error:
                state, ok, err = "error", False, st.error
            else:
                state, ok, err = "error", False, "keine Daten"
            if key == "calendar" and enabled and self._calendar_stale(now):
                ok = False
                state = "error"
                err = err or "Wirtschaftskalender nicht erreichbar"
            out[key] = {"ok": ok, "updated": _iso(st.ok_at), "error": err, "enabled": enabled,
                        "state": state, "count": count, "label": SOURCE_LABELS[key]}
        return out

    def snapshot(self, now: Optional[float] = None) -> Dict[str, Any]:
        """JSON-taugliches dict für den App-Snapshot ("news"). Wirft nie."""
        if now is None:
            now = time.time()
        try:
            a = self.assess(now)
            d = a.to_dict()
            d["note"] = ("Grobe Stichwort-Auswertung inoffizieller Quellen – keine Garantie, "
                         "Meldungen können verzögert sein.")
            return d
        except Exception as exc:  # pragma: no cover - Sicherheitsnetz
            log.debug("News-Snapshot fehlgeschlagen: %r", exc)
            return {"enabled": True, "level": "VORSICHT", "reason": "News-Daten nicht verfügbar", "reasons": [],
                    "bias": 0.0, "bias_text": bias_text(0.0), "risk_mult": 0.5, "close_positions": False,
                    "until": None, "sources": {}, "upcoming": [], "headlines": [], "note": ""}

    # ------------------------------------------------------------------ Netzwerk
    async def start(self) -> None:
        """Hintergrund-Abruf starten (idempotent). Wirft nie."""
        if self._running:
            return
        try:
            await self._ensure_session()
        except Exception as exc:
            for st in self._st.values():
                st.error = "HTTP-Client nicht verfügbar"
            log.error("News: HTTP-Client nicht verfügbar (%r) – News-Abruf aus", exc)
            self._bump()
            return
        self._running = True
        now, mono = time.time(), time.monotonic()
        for key, st in self._st.items():
            st.attempted = False
            st.fails = 0
            st.next_due = mono
            # Kurz zuvor (auch vor einem Neustart, siehe Cache) erfolgreich geladen? Dann nicht sofort
            # erneut fragen – FinancialJuice antwortet sonst mit HTTP 429.
            since = None if st.ok_at is None else now - st.ok_at
            if since is not None and 0.0 <= since < POLL_INTERVAL_SEC[key]:
                st.next_due = mono + (POLL_INTERVAL_SEC[key] - since)
                st.ok = True
                st.error = ""
        self._bump()
        for key in SOURCES:
            self._tasks[key] = asyncio.ensure_future(self._source_loop(key))
        log.debug("News-Monitor gestartet")

    async def stop(self) -> None:
        """Abruf beenden, Session schließen, Cache sichern. Idempotent, wirft nie."""
        self._running = False
        tasks = list(self._tasks.values())
        self._tasks.clear()
        for task in tasks:
            task.cancel()
        if tasks:
            try:
                await asyncio.gather(*tasks, return_exceptions=True)
            except Exception:
                pass
        session, self._session = self._session, None
        if session is not None:
            try:
                await session.close()
            except Exception:
                pass
        self.save_cache()
        self._bump()

    async def refresh(self, sources: Optional[Iterable[str]] = None, force: bool = False) -> Dict[str, bool]:
        """Eingeschaltete Quellen sofort einmal abrufen (unabhängig vom normalen Intervall).
        Ohne force wird eine Quelle übersprungen, deren letzter Versuch < 60 s her ist (Schutz vor
        HTTP 429 bei wiederholtem Klicken). Rückgabe {quelle: ok}. Wirft nie."""
        result: Dict[str, bool] = {}
        try:
            await self._ensure_session()
        except Exception as exc:
            log.debug("News refresh: kein HTTP-Client: %r", exc)
            return {k: False for k in (sources or SOURCES)}
        keys = [_norm_source(k) for k in (sources or SOURCES)]
        s = self.settings()
        for key in keys:
            if key not in SOURCES or not self._source_enabled(key, s):
                continue
            st = self._st[key]
            recent = st.last_attempt_mono is not None and time.monotonic() - st.last_attempt_mono < MIN_GAP_SEC
            if st.busy or (recent and not force):
                result[key] = st.ok
                continue
            result[key] = await self._poll(key)
        return result

    async def _ensure_session(self) -> None:
        if self._session is not None and not getattr(self._session, "closed", False):
            return
        import aiohttp  # lokal: news.py bleibt ohne aiohttp importierbar (Backtests)

        if self._ssl is None:
            self._ssl = _make_ssl_context()
        timeout = aiohttp.ClientTimeout(total=HTTP_TIMEOUT_SEC, connect=HTTP_TIMEOUT_SEC)
        self._session = aiohttp.ClientSession(timeout=timeout, headers={"User-Agent": USER_AGENT},
                                              trust_env=True)

    async def _source_loop(self, key: str) -> None:
        st = self._st[key]
        while True:
            try:
                if self._source_enabled(key):
                    if time.monotonic() >= st.next_due:
                        await self._poll(key)
                    wait = min(5.0, max(0.5, st.next_due - time.monotonic()))
                else:
                    wait = 5.0
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - Sicherheitsnetz
                log.debug("News-Schleife %s: %r", key, exc)
                st.next_due = time.monotonic() + MIN_GAP_SEC
                wait = 5.0
            await asyncio.sleep(wait)

    async def _poll(self, key: str) -> bool:
        st = self._st[key]
        if st.busy:                                  # nie zwei Abrufe derselben Quelle gleichzeitig
            return st.ok
        st.busy = True
        try:
            return await self._poll_inner(key, st)
        finally:
            st.busy = False

    async def _poll_inner(self, key: str, st: _SourceState) -> bool:
        st.attempted = True
        st.attempt_at = time.time()
        st.last_attempt_mono = time.monotonic()
        status = 0
        try:
            if key == "calendar":
                status, body = await self._get(self.urls["calendar"], "application/json, */*;q=0.5")
                if status == 200:
                    if self.ingest_calendar(body, time.time(), part="thisweek") < 0:
                        raise _FeedError("Ungültige Kalenderdaten")
                await self._poll_next_week()
            else:
                status, body = await self._get(
                    self.urls[key], "application/rss+xml, application/xml;q=0.9, text/xml;q=0.8, */*;q=0.5")
                if status == 200:
                    if self.ingest_rss(key, body, time.time()) < 0:
                        raise _FeedError("Ungültiger Feed")
            if status == 304:                        # unverändert -> Daten sind aktuell
                st.ok_at = time.time()
            was_failing = st.fails > 0
            st.ok = True
            st.error = ""
            st.fails = 0
            st.last_status = status
            st.next_due = time.monotonic() + max(MIN_GAP_SEC, POLL_INTERVAL_SEC[key])
            if was_failing:
                log.info("News-Quelle %s wieder erreichbar", SOURCE_LABELS[key])
            self._bump()
            return True
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            st.fails += 1
            st.ok = False
            st.error = _describe_error(exc)
            code = getattr(exc, "status", 0) or status
            st.last_status = code
            delay = min(MAX_BACKOFF_SEC, MIN_GAP_SEC * (2 ** min(st.fails - 1, 4)))   # 60, 120, 240, 480, 600
            if code in (403, 429):
                delay = min(MAX_BACKOFF_SEC, max(2 * MIN_GAP_SEC, delay * 2))       # 120, 240, 480, 600
                retry_after = getattr(exc, "retry_after", None)
                if retry_after:                                                     # Server-Wunsch respektieren
                    delay = max(delay, min(1800.0, float(retry_after)))
            st.next_due = time.monotonic() + max(MIN_GAP_SEC, delay)
            if st.fails == 1:
                log.warning("News-Quelle %s nicht erreichbar (%s) – neuer Versuch in %d s, letzte Daten bleiben",
                            SOURCE_LABELS[key], st.error, int(delay))
            else:
                log.debug("News-Quelle %s weiter gestört (%s, Versuch %d)", SOURCE_LABELS[key], st.error, st.fails)
            self._bump()
            return False

    async def _poll_next_week(self) -> None:
        """Folgewoche: optional, 404 ist normal. Fehler hier stören nie."""
        if time.monotonic() < self._next_week_due:
            return
        self._next_week_due = time.monotonic() + NEXTWEEK_INTERVAL_SEC
        try:
            status, body = await self._get(self.urls["calendar_next"], "application/json, */*;q=0.5")
            if status == 200:
                self.ingest_calendar(body, time.time(), part="nextweek")   # Fehler hier egal
            elif status == 404:
                if self._cal_parts.pop("nextweek", None) is not None:
                    self._rebuild_events()
                    self._bump(dirty=True)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            log.debug("Kalender Folgewoche nicht abrufbar: %r", exc)

    async def _get(self, url: str, accept: str) -> Tuple[int, bytes]:
        """GET mit Timeout, Größenlimit und ETag/Last-Modified. 200/304/404 -> (status, body), sonst _FeedError."""
        await self._ensure_session()
        headers = {"Accept": accept}
        validators = self._validators.get(url) or {}
        if validators.get("etag"):
            headers["If-None-Match"] = validators["etag"]
        if validators.get("last_modified"):
            headers["If-Modified-Since"] = validators["last_modified"]

        async def _do() -> Tuple[int, bytes]:
            async with self._session.get(url, headers=headers, ssl=self._ssl, allow_redirects=True) as resp:
                status = resp.status
                if status == 304:
                    return status, b""
                if status == 404:
                    return status, b""
                if status != 200:
                    retry_after: Optional[float] = None
                    try:
                        retry_after = float(resp.headers.get("Retry-After", "") or 0) or None
                    except ValueError:
                        retry_after = None                     # HTTP-Datum statt Sekunden -> ignorieren
                    if status == 429:
                        raise _FeedError("Zu viele Anfragen (HTTP 429)", status, retry_after)
                    raise _FeedError(f"HTTP {status}", status, retry_after)
                chunks = []
                size = 0
                async for chunk in resp.content.iter_chunked(65536):
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise _FeedError("Antwort zu groß")
                    chunks.append(chunk)
                etag = resp.headers.get("ETag")
                last_mod = resp.headers.get("Last-Modified")
                if etag or last_mod:
                    self._validators[url] = {"etag": etag or "", "last_modified": last_mod or ""}
                return status, b"".join(chunks)

        status, body = await asyncio.wait_for(_do(), HTTP_TIMEOUT_SEC + 5.0)
        if status == 404 and url != self.urls.get("calendar_next"):
            raise _FeedError("HTTP 404 (Adresse nicht gefunden)", 404)
        return status, body


def _describe_error(exc: BaseException) -> str:
    if isinstance(exc, _FeedError):
        return str(exc)
    if isinstance(exc, asyncio.TimeoutError):
        return f"Zeitüberschreitung ({int(HTTP_TIMEOUT_SEC)} s)"
    try:
        import aiohttp

        if isinstance(exc, aiohttp.ClientConnectorCertificateError):
            return "Zertifikatsfehler (SSL)"
        if isinstance(exc, aiohttp.ClientConnectorError):
            return "Keine Verbindung"
        if isinstance(exc, aiohttp.ClientError):
            return "Übertragungsfehler"
    except Exception:  # pragma: no cover
        pass
    if isinstance(exc, ssl.SSLError):
        return "Zertifikatsfehler (SSL)"
    if isinstance(exc, OSError):
        return "Keine Verbindung"
    return f"Fehler ({type(exc).__name__})"


def _make_ssl_context() -> ssl.SSLContext:
    """Standard-SSL-Kontext (Prüfung bleibt immer an). Falls Python keine CA-Zertifikate findet
    (typisch für python.org-Installationen auf dem Mac), zusätzlich bekannte CA-Bündel laden."""
    ctx = ssl.create_default_context()
    try:
        has_cas = ctx.cert_store_stats().get("x509_ca", 0) > 0
    except Exception:
        has_cas = True
    if has_cas:
        return ctx
    candidates: List[str] = []
    for mod in ("certifi", "pip._vendor.certifi"):
        try:
            module = __import__(mod, fromlist=["where"])
            candidates.append(module.where())
        except Exception:
            continue
    candidates += ["/etc/ssl/cert.pem", "/private/etc/ssl/cert.pem", "/opt/homebrew/etc/openssl@3/cert.pem",
                   "/usr/local/etc/openssl@3/cert.pem", "/usr/local/etc/openssl/cert.pem",
                   "/etc/ssl/certs/ca-certificates.crt"]
    for path in candidates:
        try:
            if path and os.path.isfile(path):
                ctx.load_verify_locations(cafile=path)
                break
        except Exception:
            continue
    return ctx


__all__ = [
    "NewsMonitor", "NewsAssessment", "NewsSettings", "Classification", "classify", "bias_text",
    "parse_calendar", "parse_rss", "parse_iso_utc", "parse_rfc822_utc", "event_title_de", "html_to_text",
    "settings_from", "DEFAULT_URLS", "USER_AGENT", "LEVELS", "RISK_MULT",
]
