"""
config.py - Lädt und validiert alle Parameter aus der .env-Datei.

Alle Werte sind über Umgebungsvariablen überschreibbar. Preis-Distanzen
(SL/TP/Trailing) werden in Preis-Einheiten angegeben, d. h. bei XAUUSD in USD
pro Unze (1.00 = 100 Points bei einem Broker mit 2 Nachkommastellen).
Alternativ können sie direkt in Points gesetzt werden (*_POINTS).
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

try:
    from dotenv import load_dotenv
except ImportError:  # pragma: no cover - python-dotenv ist in requirements.txt
    load_dotenv = None

BASE_DIR = Path(__file__).resolve().parent

if load_dotenv is not None:
    load_dotenv(BASE_DIR / ".env", override=False)


class ConfigError(ValueError):
    """Ungültige oder inkonsistente Konfiguration."""


def _str(key: str, default: str = "") -> str:
    value = os.getenv(key)
    if value is None:
        return default
    return value.strip()


def _float(key: str, default: float) -> float:
    raw = _str(key, "")
    if raw == "":
        return default
    try:
        return float(raw.replace(",", "."))
    except ValueError as exc:
        raise ConfigError(f"{key}={raw!r} ist keine gültige Zahl") from exc


def _opt_float(key: str) -> float | None:
    raw = _str(key, "")
    if raw == "":
        return None
    return _float(key, 0.0)


def _int(key: str, default: int) -> int:
    raw = _str(key, "")
    if raw == "":
        return default
    try:
        return int(float(raw))
    except ValueError as exc:
        raise ConfigError(f"{key}={raw!r} ist keine gültige Ganzzahl") from exc


def _bool(key: str, default: bool) -> bool:
    raw = _str(key, "").lower()
    if raw == "":
        return default
    if raw in {"1", "true", "yes", "y", "on", "ja"}:
        return True
    if raw in {"0", "false", "no", "n", "off", "nein"}:
        return False
    raise ConfigError(f"{key}={raw!r} ist kein gültiger Bool-Wert (true/false)")


@dataclass(frozen=True)
class Config:
    # --- MT5 Verbindung ---------------------------------------------------
    mt5_backend: str            # auto | native | mt5linux | socket | sim
    mt5_login: int | None
    mt5_password: str
    mt5_server: str
    mt5_terminal_path: str
    mt5_timeout_ms: int
    bridge_host: str
    bridge_port: int
    mt5linux_host: str
    mt5linux_port: int
    require_demo: bool

    # --- Symbol & Order ---------------------------------------------------
    symbol: str
    lot_size: float
    lot_max: bool               # LOT_SIZE=max -> Lot aus freier Margin berechnen
    margin_usage: float         # Anteil der freien Margin bei LOT_SIZE=max
    magic_number: int
    deviation_points: int
    order_comment: str

    # --- Risiko (Preis-Distanzen in USD, optional Points) -----------------
    sl_distance: float
    tp_distance: float
    sl_points: float | None
    tp_points: float | None
    max_open_positions: int
    max_spread_points: float
    daily_loss_limit: float
    daily_profit_target: float  # Tagesziel (Kontowährung): erreicht -> keine neuen Einstiege bis morgen. 0 = aus
    equity_stop: float          # Eigenkapital-Untergrenze (Kontowährung): darunter ist Schluss
    close_on_exit: bool

    # --- Trailing Stop ------------------------------------------------------
    trailing_enabled: bool
    trailing_start: float
    trailing_distance: float
    trailing_step: float

    # --- Strategie ----------------------------------------------------------
    strategy_mode: str          # adaptive | breakout
    min_signal_score: float | None
    max_cost_ratio: float | None
    spread_spike_z: float
    time_stop_enabled: bool
    breakeven_enabled: bool
    trade_sessions: frozenset | None
    breakout_window_sec: float
    breakout_buffer: float
    min_range: float
    cooldown_sec: float
    tick_poll_interval_ms: float
    min_ticks_in_window: int

    # --- Logging / Dashboard -----------------------------------------------
    log_level: str
    log_file: str
    dashboard_enabled: bool
    dashboard_refresh_hz: float
    account_refresh_sec: float

    def resolve_distances(self, point: float) -> tuple[float, float]:
        """Liefert (SL, TP) als Preis-Distanz. *_POINTS hat Vorrang vor *_DISTANCE."""
        sl = self.sl_points * point if self.sl_points is not None else self.sl_distance
        tp = self.tp_points * point if self.tp_points is not None else self.tp_distance
        if sl <= 0 or tp <= 0:
            raise ConfigError("SL und TP müssen > 0 sein - ungeschützte Positionen sind verboten")
        return sl, tp


def load_config() -> Config:
    login_raw = _str("MT5_LOGIN", "")
    cfg = Config(
        mt5_backend=_str("MT5_BACKEND", "auto").lower(),
        mt5_login=int(login_raw) if login_raw else None,
        mt5_password=_str("MT5_PASSWORD", ""),
        mt5_server=_str("MT5_SERVER", ""),
        mt5_terminal_path=_str("MT5_TERMINAL_PATH", ""),
        mt5_timeout_ms=_int("MT5_TIMEOUT_MS", 10_000),
        bridge_host=_str("BRIDGE_HOST", "127.0.0.1"),
        bridge_port=_int("BRIDGE_PORT", 18813),
        mt5linux_host=_str("MT5LINUX_HOST", "127.0.0.1"),
        mt5linux_port=_int("MT5LINUX_PORT", 18812),
        require_demo=_bool("REQUIRE_DEMO_ACCOUNT", True),

        symbol=_str("SYMBOL", "XAUUSD"),
        lot_size=0.01 if _str("LOT_SIZE").lower() == "max" else _float("LOT_SIZE", 0.05),
        lot_max=_str("LOT_SIZE").lower() == "max",
        margin_usage=_float("MARGIN_USAGE", 0.90),
        magic_number=_int("MAGIC_NUMBER", 20250501),
        deviation_points=_int("DEVIATION_POINTS", 20),
        order_comment=_str("ORDER_COMMENT", "xau-scalper")[:31],

        sl_distance=_float("SL_DISTANCE", 1.00),
        tp_distance=_float("TP_DISTANCE", 1.50),
        sl_points=_opt_float("SL_POINTS"),
        tp_points=_opt_float("TP_POINTS"),
        max_open_positions=_int("MAX_OPEN_POSITIONS", 1),
        max_spread_points=_float("MAX_SPREAD_POINTS", 150),
        daily_loss_limit=_float("DAILY_LOSS_LIMIT", 75.0),
        daily_profit_target=_float("DAILY_PROFIT_TARGET", 0.0),
        equity_stop=_float("EQUITY_STOP", 0.0),
        close_on_exit=_bool("CLOSE_ON_EXIT", False),

        trailing_enabled=_bool("TRAILING_ENABLED", True),
        trailing_start=_float("TRAILING_START", 0.60),
        trailing_distance=_float("TRAILING_DISTANCE", 0.40),
        trailing_step=_float("TRAILING_STEP", 0.05),

        strategy_mode=_str("STRATEGY_MODE", "adaptive").lower(),
        min_signal_score=_opt_float("MIN_SIGNAL_SCORE"),
        max_cost_ratio=_opt_float("MAX_COST_RATIO"),
        spread_spike_z=_float("SPREAD_SPIKE_Z", 3.0),
        time_stop_enabled=_bool("TIME_STOP_ENABLED", True),
        breakeven_enabled=_bool("BREAKEVEN_ENABLED", True),
        trade_sessions=(frozenset(x.strip().upper() for x in _str("TRADE_SESSIONS").split(",") if x.strip())
                        or None),
        breakout_window_sec=_float("BREAKOUT_WINDOW_SEC", 30.0),
        breakout_buffer=_float("BREAKOUT_BUFFER", 0.05),
        min_range=_float("MIN_RANGE", 0.30),
        cooldown_sec=_float("COOLDOWN_SEC", 10.0),
        tick_poll_interval_ms=_float("TICK_POLL_INTERVAL_MS", 2.0),
        min_ticks_in_window=_int("MIN_TICKS_IN_WINDOW", 20),

        log_level=_str("LOG_LEVEL", "INFO").upper(),
        log_file=_str("LOG_FILE", "logs/scalper.log"),
        dashboard_enabled=_bool("DASHBOARD_ENABLED", True),
        dashboard_refresh_hz=_float("DASHBOARD_REFRESH_HZ", 4.0),
        account_refresh_sec=_float("ACCOUNT_REFRESH_SEC", 1.0),
    )
    _validate(cfg)
    return cfg


def _validate(cfg: Config) -> None:
    if cfg.mt5_backend not in {"auto", "native", "mt5linux", "socket", "sim"}:
        raise ConfigError(f"MT5_BACKEND={cfg.mt5_backend!r} - erlaubt: auto, native, mt5linux, socket, sim")
    if not 0 < cfg.lot_size <= 100.0:
        raise ConfigError(f"LOT_SIZE={cfg.lot_size} ungültig (0 < LOT_SIZE <= 100 oder 'max')")
    if not 0.05 <= cfg.margin_usage <= 0.95:
        raise ConfigError("MARGIN_USAGE muss zwischen 0.05 und 0.95 liegen (1.0 würde sofort abgelehnt)")
    if cfg.strategy_mode not in {"adaptive", "breakout"}:
        raise ConfigError("STRATEGY_MODE muss 'adaptive' oder 'breakout' sein")
    unknown = (cfg.trade_sessions or frozenset()) - {"ASIA", "LONDON", "OVERLAP", "NY"}
    if unknown:
        raise ConfigError(f"TRADE_SESSIONS: unbekannt {sorted(unknown)} - erlaubt: ASIA, LONDON, OVERLAP, NY")
    if cfg.equity_stop < 0:
        raise ConfigError("EQUITY_STOP muss >= 0 sein")
    if cfg.daily_loss_limit < 0:
        raise ConfigError("DAILY_LOSS_LIMIT muss >= 0 sein (0 = aus)")
    if cfg.daily_profit_target < 0:
        raise ConfigError("DAILY_PROFIT_TARGET muss >= 0 sein (0 = aus)")
    if cfg.max_open_positions < 1:
        raise ConfigError("MAX_OPEN_POSITIONS muss >= 1 sein")
    if cfg.breakout_window_sec <= 0:
        raise ConfigError("BREAKOUT_WINDOW_SEC muss > 0 sein")
    if cfg.tick_poll_interval_ms < 0:
        raise ConfigError("TICK_POLL_INTERVAL_MS muss >= 0 sein")
    if cfg.trailing_enabled and (cfg.trailing_distance <= 0 or cfg.trailing_start <= 0):
        raise ConfigError("TRAILING_START und TRAILING_DISTANCE müssen > 0 sein")
    if cfg.mt5_login is not None and not cfg.mt5_server:
        raise ConfigError("MT5_SERVER muss gesetzt sein, wenn MT5_LOGIN angegeben ist")
    if cfg.log_level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        raise ConfigError("LOG_LEVEL muss DEBUG, INFO, WARNING oder ERROR sein")
    # Prüft, dass SL/TP auflösbar sind (point=0.01 nur für die Validierung).
    cfg.resolve_distances(0.01)
