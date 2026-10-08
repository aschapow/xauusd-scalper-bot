"""
logger.py - High-Speed Terminal-Logger mit Millisekunden-Zeitstempeln.

* Farbige Ausgabe über `rich` (eine gemeinsame Console, damit das Live-Dashboard
  und die Log-Zeilen sich nicht gegenseitig zerschießen).
* Optionale Log-Datei (ohne Farbcodes) für die spätere Auswertung.
* Hilfsfunktionen für Latenz-Messung (`perf_counter_ns`-basiert).
"""

from __future__ import annotations

import logging
import time
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

from rich.console import Console
from rich.text import Text
from rich.theme import Theme

THEME = Theme(
    {
        "ts": "grey50",
        "lvl.debug": "dim cyan",
        "lvl.info": "bold green",
        "lvl.warning": "bold yellow",
        "lvl.error": "bold red",
        "lvl.critical": "bold white on red",
        "buy": "bold green",
        "sell": "bold red",
        "lat": "bold magenta",
        "money.pos": "bold green",
        "money.neg": "bold red",
    }
)

console = Console(theme=THEME, highlight=False, soft_wrap=False)

_LEVEL_STYLE = {
    logging.DEBUG: ("DBG", "lvl.debug"),
    logging.INFO: ("INF", "lvl.info"),
    logging.WARNING: ("WRN", "lvl.warning"),
    logging.ERROR: ("ERR", "lvl.error"),
    logging.CRITICAL: ("CRT", "lvl.critical"),
}


def _ms_timestamp(created: float) -> str:
    return datetime.fromtimestamp(created).strftime("%H:%M:%S.") + f"{int((created % 1) * 1000):03d}"


class RichMsHandler(logging.Handler):
    """Schreibt eine Zeile pro Record auf die gemeinsame rich-Console.

    Nachrichten dürfen rich-Markup enthalten (z. B. "[buy]BUY[/buy]").
    """

    def emit(self, record: logging.LogRecord) -> None:
        try:
            tag, style = _LEVEL_STYLE.get(record.levelno, ("???", "lvl.info"))
            line = Text()
            line.append(_ms_timestamp(record.created), style="ts")
            line.append(" ")
            line.append(tag, style=style)
            line.append(f" {record.name:<8} ", style="grey62")
            try:
                line.append_text(Text.from_markup(record.getMessage()))
            except Exception:
                line.append(record.getMessage())
            if record.exc_info:
                console.print(line)
                console.print_exception(show_locals=False)
            else:
                console.print(line)
        except Exception:  # pragma: no cover - Logging darf nie crashen
            self.handleError(record)


class PlainMsFormatter(logging.Formatter):
    """Datei-Formatter: Millisekunden-Timestamp, rich-Markup entfernt."""

    def format(self, record: logging.LogRecord) -> str:
        msg = record.getMessage()
        try:
            msg = Text.from_markup(msg).plain
        except Exception:
            pass
        base = f"{datetime.fromtimestamp(record.created).isoformat(timespec='milliseconds')} " \
               f"{record.levelname:<8} {record.name:<8} {msg}"
        if record.exc_info:
            base += "\n" + self.formatException(record.exc_info)
        return base


def setup_logging(level: str = "INFO", log_file: str | None = None) -> logging.Logger:
    root = logging.getLogger()
    root.handlers.clear()
    root.setLevel(level)

    root.addHandler(RichMsHandler(level=level))

    if log_file:
        path = Path(log_file)
        if not path.is_absolute():
            path = Path(__file__).resolve().parent / path
        path.parent.mkdir(parents=True, exist_ok=True)
        fh = RotatingFileHandler(path, maxBytes=10 * 1024 * 1024, backupCount=5, encoding="utf-8")
        fh.setLevel(logging.DEBUG)
        fh.setFormatter(PlainMsFormatter())
        root.addHandler(fh)
        root.setLevel(min(root.level, logging.DEBUG))

    # Fremdbibliotheken leiser stellen
    for noisy in ("asyncio", "rpyc", "plumbum"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    return logging.getLogger("scalper")


def get_logger(name: str) -> logging.Logger:
    return logging.getLogger(name)


# --- Latenz-Helfer --------------------------------------------------------------

def now_ns() -> int:
    """Monotone Uhr mit Nanosekunden-Auflösung (für Latenzmessungen)."""
    return time.perf_counter_ns()


def ms_since(start_ns: int, end_ns: int | None = None) -> float:
    return ((end_ns if end_ns is not None else time.perf_counter_ns()) - start_ns) / 1_000_000


def fmt_ms(value: float) -> str:
    return f"[lat]{value:.2f}ms[/lat]" if value < 100 else f"[lat]{value:.0f}ms[/lat]"


def fmt_money(value: float, currency: str = "") -> str:
    style = "money.pos" if value >= 0 else "money.neg"
    sign = "+" if value > 0 else ""
    cur = f" {currency}" if currency else ""
    return f"[{style}]{sign}{value:,.2f}{cur}[/{style}]"
