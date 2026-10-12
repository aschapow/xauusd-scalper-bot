"""
config.py - Lädt und validiert alle Parameter aus der .env-Datei.

Alle Werte sind über Umgebungsvariablen überschreibbar. Preis-Distanzen
(SL/TP/Trailing) werden in Preis-Einheiten angegeben, d. h. bei XAUUSD in USD
pro Unze (1.00 = 100 Points bei einem Broker mit 2 Nachkommastellen).
Alternativ können sie direkt in Points gesetzt werden (*_POINTS).

v2: LOT_SIZE=risk (Standard) | max | Zahl, RISK_PER_TRADE_PCT, DAILY_LOSS_LIMIT_PCT,
Vorsichtsstufe CAUTION_LEVEL + einzelne Governor-Werte (leer = "Auto (Stufe)", siehe
guard.py) sowie die NEWS_*-Schalter für news.py.

v3: RISK_PER_TRADE_PCT 0,1-100 (Einsatz je Trade, in der App je Sitzung wählbar), AUTO_RISK +
AUTO_RISK_MAX_PCT (Bot darf den Einsatz bei im Schattenhandel nachgewiesener Stärke bis zu dieser
Grenze erhöhen), METHOD_* (Handelsmethoden einzeln an/aus) und NEWS_TRADING (News-Methoden dürfen
im Sperrfenster NACH einer Veröffentlichung handeln; false = altes Verhalten, nur Pause).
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


def _opt_int(key: str) -> int | None:
    raw = _str(key, "")
    if raw == "":
        return None
    return _int(key, 0)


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
    lot_size: float             # nur bei lot_mode "fixed" relevant (sonst 0.01 als Platzhalter)
    lot_max: bool               # LOT_SIZE=max -> Lot aus freier Margin berechnen (= lot_mode == "max")
    margin_usage: float         # Anteil der freien Margin bei LOT_SIZE=max; bei "risk" Obergrenze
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

    # --- v2: Positionsgröße nach Risiko ------------------------------------
    # LOT_SIZE=risk (Standard) | max | Zahl  ->  lot_mode "risk" | "max" | "fixed"
    lot_mode: str = "risk"
    risk_per_trade_pct: float = 1.0      # % des Eigenkapitals, das ein Stop-Loss kosten darf
    daily_loss_limit_pct: float = 3.0    # % der Balance zu Tagesbeginn; 0 = aus

    # --- v2: TradeGovernor (guard.py) - None = "Auto (Stufe)" ------------------
    caution_level: str = "vorsichtig"    # normal | vorsichtig | sehr_vorsichtig
    min_score_bonus: float | None = None
    max_trades_per_hour: int | None = None
    max_trades_per_day: int | None = None
    confirm_sec: float | None = None
    min_rr: float | None = None
    cooldown_after_loss_min: float | None = None
    loss_streak_pause: int | None = None
    loss_pause_min: float | None = None
    shadow_min_samples: int | None = None
    trend_filter: bool = True
    shadow_quality: bool = True

    # --- v2: News (news.py liest diese Felder) ---------------------------------
    news_enabled: bool = True
    news_calendar: bool = True
    news_headlines: bool = True
    news_trump: bool = True
    news_blackout_before_min: float = 15.0
    news_blackout_after_min: float = 30.0
    news_close_before_high: bool = True
    news_trump_pause_min: float = 20.0

    # --- v3: Methoden & Auto-Einsatz -------------------------------------------
    auto_risk: bool = True               # Bot darf Einsatz bei nachgewiesener Stärke erhöhen
    auto_risk_max_pct: float = 5.0       # ... höchstens bis zu diesem Wert (% je Trade)
    method_breakout: bool = True
    method_reversion: bool = True
    method_pullback: bool = True
    method_range: bool = True
    method_news_momentum: bool = True
    method_news_fade: bool = True
    method_sweep: bool = True
    method_squeeze: bool = True
    method_trend_dip: bool = True
    method_session_mean: bool = True
    method_ny_open: bool = True
    method_level: bool = True
    method_inside_bar: bool = True
    method_divergence: bool = True
    learning_enabled: bool = True
    learning_sltp: bool = True
    news_trading: bool = True            # News-Methoden im Fenster nach einer Veröffentlichung

    def resolve_distances(self, point: float) -> tuple[float, float]:
        """Liefert (SL, TP) als Preis-Distanz. *_POINTS hat Vorrang vor *_DISTANCE."""
        sl = self.sl_points * point if self.sl_points is not None else self.sl_distance
        tp = self.tp_points * point if self.tp_points is not None else self.tp_distance
        if sl <= 0 or tp <= 0:
            raise ConfigError("SL und TP müssen > 0 sein - ungeschützte Positionen sind verboten")
        return sl, tp


CAUTION_LEVELS = ("normal", "vorsichtig", "sehr_vorsichtig")

# Alle Umgebungsvariablen, die load_config() liest (z. B. für Whitelists / saubere Test-Umgebungen).
ENV_KEYS = (
    "MT5_BACKEND", "MT5_LOGIN", "MT5_PASSWORD", "MT5_SERVER", "MT5_TERMINAL_PATH", "MT5_TIMEOUT_MS",
    "BRIDGE_HOST", "BRIDGE_PORT", "MT5LINUX_HOST", "MT5LINUX_PORT", "REQUIRE_DEMO_ACCOUNT",
    "SYMBOL", "LOT_SIZE", "MARGIN_USAGE", "MAGIC_NUMBER", "DEVIATION_POINTS", "ORDER_COMMENT",
    "SL_DISTANCE", "TP_DISTANCE", "SL_POINTS", "TP_POINTS", "MAX_OPEN_POSITIONS", "MAX_SPREAD_POINTS",
    "DAILY_LOSS_LIMIT", "DAILY_PROFIT_TARGET", "EQUITY_STOP", "CLOSE_ON_EXIT",
    "TRAILING_ENABLED", "TRAILING_START", "TRAILING_DISTANCE", "TRAILING_STEP",
    "STRATEGY_MODE", "MIN_SIGNAL_SCORE", "MAX_COST_RATIO", "SPREAD_SPIKE_Z", "TIME_STOP_ENABLED",
    "BREAKEVEN_ENABLED", "TRADE_SESSIONS", "BREAKOUT_WINDOW_SEC", "BREAKOUT_BUFFER", "MIN_RANGE",
    "COOLDOWN_SEC", "TICK_POLL_INTERVAL_MS", "MIN_TICKS_IN_WINDOW",
    "LOG_LEVEL", "LOG_FILE", "DASHBOARD_ENABLED", "DASHBOARD_REFRESH_HZ", "ACCOUNT_REFRESH_SEC",
    "RISK_PER_TRADE_PCT", "DAILY_LOSS_LIMIT_PCT",
    "CAUTION_LEVEL", "MIN_SCORE_BONUS", "MAX_TRADES_PER_HOUR", "MAX_TRADES_PER_DAY", "CONFIRM_SEC", "MIN_RR",
    "COOLDOWN_AFTER_LOSS_MIN", "LOSS_STREAK_PAUSE", "LOSS_PAUSE_MIN", "SHADOW_MIN_SAMPLES",
    "TREND_FILTER", "SHADOW_QUALITY",
    "NEWS_ENABLED", "NEWS_CALENDAR", "NEWS_HEADLINES", "NEWS_TRUMP", "NEWS_BLACKOUT_BEFORE_MIN",
    "NEWS_BLACKOUT_AFTER_MIN", "NEWS_CLOSE_BEFORE_HIGH", "NEWS_TRUMP_PAUSE_MIN",
    "AUTO_RISK", "AUTO_RISK_MAX_PCT", "METHOD_BREAKOUT", "METHOD_REVERSION", "METHOD_PULLBACK", "METHOD_RANGE",
    "METHOD_NEWS_MOMENTUM", "METHOD_NEWS_FADE", "NEWS_TRADING", "METHOD_SWEEP", "METHOD_SQUEEZE",
    "METHOD_TREND_DIP", "METHOD_SESSION_MEAN", "METHOD_NY_OPEN", "METHOD_LEVEL", "METHOD_INSIDE_BAR",
    "METHOD_DIVERGENCE", "LEARNING_ENABLED", "LEARNING_SLTP",
)


def _lot_setting() -> tuple[str, float]:
    """LOT_SIZE: "risk" (Standard, leer = risk), "max" oder eine Zahl -> (lot_mode, lot_size)."""
    raw = _str("LOT_SIZE", "").lower()
    if raw in ("", "risk", "risiko"):
        return "risk", 0.01
    if raw == "max":
        return "max", 0.01
    try:
        return "fixed", float(raw.replace(",", "."))
    except ValueError as exc:
        raise ConfigError(f"LOT_SIZE={raw!r} ungültig - erlaubt: 'risk' (Risiko pro Trade), 'max' "
                          f"oder eine Lot-Zahl wie 0.05") from exc


def _caution_level() -> str:
    raw = _str("CAUTION_LEVEL", "vorsichtig").lower().replace("-", "_").replace(" ", "_")
    return {"sehrvorsichtig": "sehr_vorsichtig"}.get(raw, raw) or "vorsichtig"


def load_config() -> Config:
    login_raw = _str("MT5_LOGIN", "")
    lot_mode, lot_size = _lot_setting()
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
        lot_size=lot_size,
        lot_max=lot_mode == "max",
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

        lot_mode=lot_mode,
        risk_per_trade_pct=_float("RISK_PER_TRADE_PCT", 1.0),
        daily_loss_limit_pct=_float("DAILY_LOSS_LIMIT_PCT", 3.0),

        caution_level=_caution_level(),
        min_score_bonus=_opt_float("MIN_SCORE_BONUS"),
        max_trades_per_hour=_opt_int("MAX_TRADES_PER_HOUR"),
        max_trades_per_day=_opt_int("MAX_TRADES_PER_DAY"),
        confirm_sec=_opt_float("CONFIRM_SEC"),
        min_rr=_opt_float("MIN_RR"),
        cooldown_after_loss_min=_opt_float("COOLDOWN_AFTER_LOSS_MIN"),
        loss_streak_pause=_opt_int("LOSS_STREAK_PAUSE"),
        loss_pause_min=_opt_float("LOSS_PAUSE_MIN"),
        shadow_min_samples=_opt_int("SHADOW_MIN_SAMPLES"),
        trend_filter=_bool("TREND_FILTER", True),
        shadow_quality=_bool("SHADOW_QUALITY", True),

        news_enabled=_bool("NEWS_ENABLED", True),
        news_calendar=_bool("NEWS_CALENDAR", True),
        news_headlines=_bool("NEWS_HEADLINES", True),
        news_trump=_bool("NEWS_TRUMP", True),
        news_blackout_before_min=_float("NEWS_BLACKOUT_BEFORE_MIN", 15.0),
        news_blackout_after_min=_float("NEWS_BLACKOUT_AFTER_MIN", 30.0),
        news_close_before_high=_bool("NEWS_CLOSE_BEFORE_HIGH", True),
        news_trump_pause_min=_float("NEWS_TRUMP_PAUSE_MIN", 20.0),

        auto_risk=_bool("AUTO_RISK", True),
        auto_risk_max_pct=_float("AUTO_RISK_MAX_PCT", 5.0),
        method_breakout=_bool("METHOD_BREAKOUT", True),
        method_reversion=_bool("METHOD_REVERSION", True),
        method_pullback=_bool("METHOD_PULLBACK", True),
        method_range=_bool("METHOD_RANGE", True),
        method_news_momentum=_bool("METHOD_NEWS_MOMENTUM", True),
        method_news_fade=_bool("METHOD_NEWS_FADE", True),
        method_sweep=_bool("METHOD_SWEEP", True),
        method_squeeze=_bool("METHOD_SQUEEZE", True),
        method_trend_dip=_bool("METHOD_TREND_DIP", True),
        method_session_mean=_bool("METHOD_SESSION_MEAN", True),
        method_ny_open=_bool("METHOD_NY_OPEN", True),
        method_level=_bool("METHOD_LEVEL", True),
        method_inside_bar=_bool("METHOD_INSIDE_BAR", True),
        method_divergence=_bool("METHOD_DIVERGENCE", True),
        learning_enabled=_bool("LEARNING_ENABLED", True),
        learning_sltp=_bool("LEARNING_SLTP", True),
        news_trading=_bool("NEWS_TRADING", True),
    )
    _validate(cfg)
    return cfg


def _check_range(key: str, value: float | None, lo: float, hi: float) -> None:
    """Optionale Zahl (None = Auto) muss in [lo, hi] liegen - deutsche Fehlermeldung."""
    if value is None:
        return
    if not lo <= value <= hi:
        lo_txt = f"{lo:g}".replace(".", ",")
        hi_txt = f"{hi:g}".replace(".", ",")
        raise ConfigError(f"{key}={value:g} ungültig - erlaubt {lo_txt} bis {hi_txt} (leer = Auto nach Vorsichtsstufe)")


def _validate(cfg: Config) -> None:
    if cfg.mt5_backend not in {"auto", "native", "mt5linux", "socket", "sim"}:
        raise ConfigError(f"MT5_BACKEND={cfg.mt5_backend!r} - erlaubt: auto, native, mt5linux, socket, sim")
    if cfg.lot_mode not in {"risk", "fixed", "max"}:
        raise ConfigError(f"LOT_SIZE: Modus {cfg.lot_mode!r} unbekannt - erlaubt: risk, max oder eine Zahl")
    if not 0 < cfg.lot_size <= 100.0:
        raise ConfigError(f"LOT_SIZE={cfg.lot_size} ungültig (0 < LOT_SIZE <= 100, 'risk' oder 'max')")
    if not 0.1 <= cfg.risk_per_trade_pct <= 100.0:
        raise ConfigError("RISK_PER_TRADE_PCT muss zwischen 0,1 und 100 (Prozent) liegen")
    if not 0.1 <= cfg.auto_risk_max_pct <= 100.0:
        raise ConfigError("AUTO_RISK_MAX_PCT muss zwischen 0,1 und 100 (Prozent) liegen")
    if not 0.0 <= cfg.daily_loss_limit_pct <= 20.0:
        raise ConfigError("DAILY_LOSS_LIMIT_PCT muss zwischen 0 und 20 (Prozent) liegen (0 = aus)")
    if cfg.caution_level not in CAUTION_LEVELS:
        raise ConfigError(f"CAUTION_LEVEL={cfg.caution_level!r} - erlaubt: normal, vorsichtig, sehr_vorsichtig")
    _check_range("MIN_SCORE_BONUS", cfg.min_score_bonus, 0.0, 0.5)
    _check_range("MAX_TRADES_PER_HOUR", cfg.max_trades_per_hour, 1, 60)
    _check_range("MAX_TRADES_PER_DAY", cfg.max_trades_per_day, 1, 500)
    _check_range("CONFIRM_SEC", cfg.confirm_sec, 0.0, 120.0)
    _check_range("MIN_RR", cfg.min_rr, 0.5, 5.0)
    _check_range("COOLDOWN_AFTER_LOSS_MIN", cfg.cooldown_after_loss_min, 0.0, 1440.0)
    _check_range("LOSS_STREAK_PAUSE", cfg.loss_streak_pause, 0, 20)
    _check_range("LOSS_PAUSE_MIN", cfg.loss_pause_min, 0.0, 1440.0)
    _check_range("SHADOW_MIN_SAMPLES", cfg.shadow_min_samples, 0, 200)
    _check_range("NEWS_BLACKOUT_BEFORE_MIN", cfg.news_blackout_before_min, 0.0, 240.0)
    _check_range("NEWS_BLACKOUT_AFTER_MIN", cfg.news_blackout_after_min, 0.0, 240.0)
    _check_range("NEWS_TRUMP_PAUSE_MIN", cfg.news_trump_pause_min, 0.0, 240.0)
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
