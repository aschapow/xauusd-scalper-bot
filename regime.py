"""
regime.py - Handelssitzungen und Profile für Tag- und Nachthandel.

Gold verhält sich je nach Tageszeit völlig unterschiedlich:

  ASIEN (Nacht)     dünne Liquidität, hoher Spread, Seitwärtsphasen
                    -> Mean-Reversion bevorzugt, Ausbrüche nur mit Bestätigung
  LONDON (Vormittag) Liquidität kommt, Trends starten -> Breakout/Momentum
  LONDON+NY         höchste Volatilität und Liquidität -> Breakout, schnelle Trades
  NEW YORK (Abend)  Volatilität flacht ab -> Mischung
  ROLLOVER          tägliche Handelspause/Abrechnung (17:00 New York) -> kein Einstieg

Sitzungen werden in Ortszeit von London / New York berechnet, daher stimmen
sie automatisch bei Sommer-/Winterzeit.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, timedelta, timezone

try:
    from zoneinfo import ZoneInfo

    _LON = ZoneInfo("Europe/London")
    _NY = ZoneInfo("America/New_York")
except Exception:  # pragma: no cover - ohne tz-Datenbank: feste Offsets
    _LON = None
    _NY = None


@dataclass(frozen=True)
class Profile:
    key: str
    label: str
    trade: bool              # neue Einstiege erlaubt?
    w_breakout: float        # Gewicht Breakout-/Momentum-Modell
    w_reversion: float       # Gewicht Mean-Reversion-Modell
    min_score: float         # Mindest-Signalstärke 0..1
    sl_atr: float            # Stop-Loss in ATR(M1)
    tp_atr: float            # Take-Profit (Breakout) in ATR(M1)
    max_cost: float          # Spread darf max. diesen Anteil des TP ausmachen
    be_r: float              # SL auf Einstand ab diesem Gewinn (in R = SL-Abstand)
    trail_start_r: float     # Trailing ab diesem Gewinn (in R)
    trail_atr: float         # Trailing-Abstand in ATR
    time_stop_min: float     # Stagnations-Ausstieg nach X Minuten (wenn < 0.25 R im Plus)


PROFILES = {
    "ASIA": Profile("ASIA", "Nacht (Asien)", True, 0.7, 1.0, 0.58, 1.3, 1.5, 0.35, 0.6, 1.0, 0.9, 8.0),
    "LONDON": Profile("LONDON", "Tag (London)", True, 1.0, 0.5, 0.52, 1.0, 1.6, 0.25, 0.5, 0.8, 0.8, 5.0),
    "OVERLAP": Profile("OVERLAP", "Tag (London + New York)", True, 1.0, 0.35, 0.50, 1.0, 1.8, 0.25, 0.5, 0.8, 0.7, 4.0),
    "NY": Profile("NY", "Abend (New York)", True, 0.85, 0.75, 0.55, 1.1, 1.5, 0.30, 0.6, 0.9, 0.8, 6.0),
    "ROLLOVER": Profile("ROLLOVER", "Rollover-Pause", False, 0, 0, 1, 1.2, 1.5, 0.2, 0.6, 1.0, 0.9, 6.0),
    "WEEKEND": Profile("WEEKEND", "Wochenende / Markt zu", False, 0, 0, 1, 1.2, 1.5, 0.2, 0.6, 1.0, 0.9, 6.0),
}


def _local(now: datetime, tz, fallback_hours: int) -> datetime:
    return now.astimezone(tz) if tz is not None else now + timedelta(hours=fallback_hours)


def session_key(now_utc: datetime | None = None) -> str:
    now = now_utc or datetime.now(timezone.utc)
    ny = _local(now, _NY, -5)
    lon = _local(now, _LON, 0)
    ny_h = ny.hour + ny.minute / 60
    lon_h = lon.hour + lon.minute / 60
    wd = ny.weekday()  # 0 = Montag

    # Wochenende: Freitag 17:00 bis Sonntag 18:00 New-York-Zeit
    if (wd == 4 and ny_h >= 16.75) or wd == 5 or (wd == 6 and ny_h < 18.25):
        return "WEEKEND"
    # tägliche Pause 17:00-18:00 NY (+/- 15 min Puffer für Spread-Spitzen)
    if 16.75 <= ny_h < 18.25:
        return "ROLLOVER"
    london_open = 8.0 <= lon_h < 16.5 and lon.weekday() < 5
    if london_open and 8.0 <= ny_h:
        return "OVERLAP"
    if london_open:
        return "LONDON"
    if 8.0 <= ny_h < 16.75:
        return "NY"
    return "ASIA"


def current_profile(now_utc: datetime | None = None, allowed: frozenset[str] | None = None) -> Profile:
    p = PROFILES[session_key(now_utc)]
    if allowed is not None and p.trade and p.key not in allowed:
        return replace(p, label=p.label + " (deaktiviert)", trade=False)
    return p
