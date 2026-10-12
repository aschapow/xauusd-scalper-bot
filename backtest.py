from __future__ import annotations

# backtest.py - Offline-Vergleich ALT (v1) gegen NEU (v2) auf echten Gold-1-Minuten-Kerzen.
#
#     python backtest.py --data gc_1m_5d.json --compare   # Datei (Yahoo-Chart-JSON GC=F, 1 Minute)
#     python backtest.py --fetch --compare                # letzte 5 Tage direkt von Yahoo laden
#     python backtest.py --data gc_1m_5d.json             # nur deine aktuellen Einstellungen (.env)
#     Optionen: --eurusd 1.12  --balance 1500  --warmup-hours 16  --trades (Trade-Liste)
#
# So wird gerechnet (ehrlich, bitte lesen):
#   * Daten: 1-Minuten-Kerzen des Gold-Futures GC=F. Das ist nicht exakt der XAUUSD-Kurs
#     deines Brokers (Terminaufschlag, andere Ticks), die Bewegungen sind aber sehr ähnlich.
#   * Ticks: je Kerze 6 künstliche Ticks entlang Open→High→Low→Close bzw. Open→Low→High→Close
#     (je nachdem, was näher am Open liegt). Die echte Sekunden-Dynamik fehlt - Signale, die
#     auf Tick-Fluss beruhen, verhalten sich live anders.
#   * Spread: 0,30 USD tagsüber (London / New York), 0,60 USD nachts (Asien / Rollover).
#   * Ausführung: Einstieg zum Tick-Kurs. Innerhalb einer Kerze gilt der Kursverlauf als lückenlos:
#     SL wird auf dem SL-Kurs minus 0,05 USD Schlupf gefüllt; öffnet eine Kerze jenseits des SL
#     (echte Kurslücke), zum schlechteren Eröffnungskurs. TP nie besser als TP. Liegen SL und TP in
#     derselben Kerze, zählt der SL (pessimistisch).
#   * Positions-Management wie im Bot: Einstand, ATR-Trailing, Zeit-Stopp, Cooldown.
#   * Dieselben Bausteine wie live: FeatureEngine, AdaptiveModel, Sitzungsprofile, TradeGovernor
#     (inkl. Trendfilter, Bestätigung, Schattenhandel - der startet hier OHNE Vorwissen).
#   * News können NICHT getestet werden (keine Nachrichten-Historie) - der News-Filter fehlt im Ergebnis,
#     ebenso die News-Methoden (News-Momentum, News-Fade); sie sind im Backtest immer aus.
#   * v3-Varianten nutzen den Methoden-Kontext (Pullback, Asien-Range-Ausbruch, Ursachen-Logik inkl.
#     "Nacht: nur Reversion/Pullback mit halbem Einsatz") und den Auto-Einsatz (halbes Kelly aus dem
#     Schattenhandel, der hier ohne Vorwissen startet). v2-Varianten = nur Breakout/Reversion wie bisher.
#     Yahoo-Zeitstempel sind UTC - Server-Versatz 0.
#   * 5 Tage sind eine sehr kleine Stichprobe. Die Parameter wurden NICHT auf diese Daten optimiert;
#     ein gutes oder schlechtes Ergebnis hier ist keine Garantie für die Zukunft.

import argparse
import json
import os
import sys
import urllib.request
from collections import Counter, defaultdict
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

from guard import CAUTION_LABELS, TradeGovernor, floor_volume, risk_lot
from indicators import FeatureEngine
from regime import PROFILES, session_key
from signals import (ALL_MODELS, BREAKOUT, METHOD_FIELDS, NEWS_MODELS, PULLBACK, RANGE, REVERSION, AdaptiveModel,
                     methods_from_cfg)

try:
    from zoneinfo import ZoneInfo
    TZ: Any = ZoneInfo("Europe/Berlin")
except Exception:  # pragma: no cover - ohne tz-Datenbank
    TZ = timezone.utc

YAHOO_URL = "https://query1.finance.yahoo.com/v8/finance/chart/GC=F?interval=1m&range=5d"
POINT = 0.01
CONTRACT = 100.0
LEVERAGE = 500
VOL_MIN, VOL_STEP, VOL_MAX = 0.01, 0.01, 100.0
DAY_SPREAD, NIGHT_SPREAD = 0.30, 0.60
SL_SLIPPAGE = 0.05                       # USD Schlupf bei SL-Ausführung (innerhalb einer Kerze)
TICK_OFFSETS = (0, 10, 20, 32, 44, 56)   # Sekunden innerhalb der Minute

Bar = Tuple[int, float, float, float, float]


# =============================================================================
#  Daten
# =============================================================================
def parse_yahoo(data: Dict[str, Any]) -> List[Bar]:
    """Yahoo-Chart-JSON -> sortierte Liste (unix, open, high, low, close); Lücken (null) entfallen."""
    try:
        res = data["chart"]["result"][0]
        ts = res["timestamp"]
        q = res["indicators"]["quote"][0]
    except (KeyError, IndexError, TypeError) as exc:
        raise ValueError("Unerwartetes Datenformat (erwartet Yahoo-Chart-JSON)") from exc
    bars: Dict[int, Bar] = {}
    for i, t in enumerate(ts):
        try:
            o, h, lo, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        except (IndexError, KeyError):
            continue
        if o is None or h is None or lo is None or c is None:
            continue
        o, h, lo, c = float(o), float(h), float(lo), float(c)
        if min(o, h, lo, c) <= 0:
            continue
        minute = int(t) // 60 * 60
        bars[minute] = (minute, o, max(h, o, c), min(lo, o, c), c)
    return [bars[k] for k in sorted(bars)]


def load_bars(path: Path) -> List[Bar]:
    with path.open("r", encoding="utf-8") as fh:
        return parse_yahoo(json.load(fh))


def fetch_bars(url: str = YAHOO_URL) -> List[Bar]:
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (GoldScalper/2.0 backtest)"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return parse_yahoo(json.loads(resp.read().decode("utf-8")))


def quote(price: float, spread: float) -> Tuple[float, float]:
    bid = round(price - spread / 2.0, 2)
    return bid, round(bid + spread, 2)


def synth_ticks(bar: Bar) -> List[Tuple[int, float]]:
    """6 Ticks: O, Mitte, Extrem 1, Mitte, Extrem 2, C (Extrem 1 = das näher am Open liegende)."""
    t, o, h, lo, c = bar
    x1, x2 = (h, lo) if abs(h - o) <= abs(o - lo) else (lo, h)
    pts = (o, (o + x1) / 2.0, x1, (x1 + x2) / 2.0, x2, c)
    return [(t * 1000 + off * 1000, p) for off, p in zip(TICK_OFFSETS, pts)]


def spread_for(session: str) -> float:
    return DAY_SPREAD if session in ("LONDON", "OVERLAP", "NY") else NIGHT_SPREAD


@contextmanager
def clean_env() -> Iterator[None]:
    """Standardwerte statt der persönlichen .env (für einen fairen, reproduzierbaren Vergleich)."""
    from config import ENV_KEYS
    saved = {k: os.environ.get(k) for k in ENV_KEYS}
    try:
        for k in ENV_KEYS:
            os.environ.pop(k, None)
        os.environ["MT5_BACKEND"] = "sim"
        yield
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


# =============================================================================
#  Simulation
# =============================================================================
@dataclass
class Position:
    side: str
    model: str
    entry: float
    sl: float
    tp: float
    volume: float
    r_dist: float
    opened: float
    be_at: Optional[float]
    trail_start: Optional[float]
    trail_dist: float
    step: float
    time_stop: Optional[float]
    session: str
    check_bar: int
    risk_pct: float = 0.0


@dataclass
class Trade:
    side: str
    model: str
    opened: float
    closed: float
    entry: float
    exit: float
    volume: float
    profit: float
    r: float
    reason: str
    session: str
    risk_pct: float = 0.0


class Backtest:
    def __init__(self, name: str, cfg: Any, use_governor: bool, eurusd: float, balance: float,
                 trade_from: float, v3: bool = False) -> None:
        self.name = name
        self.cfg = replace(cfg, method_news_momentum=False, method_news_fade=False) if v3 else cfg
        cfg = self.cfg
        self.v3 = bool(v3 and use_governor)
        self.eurusd = eurusd
        self.vpu = CONTRACT / eurusd               # EUR je 1.00 USD Bewegung und 1 Lot
        self.trade_from = trade_from
        self.features = FeatureEngine(cfg.breakout_window_sec, POINT)
        self.model = AdaptiveModel(cfg, POINT)
        self.gov = TradeGovernor(cfg, data_path=None, state_path=None, tz=TZ) if use_governor else None
        self.start_balance = self.balance = self.peak = balance
        self.max_dd = 0.0
        self.max_dd_pct = 0.0
        self.pos: Optional[Position] = None
        self.trades: List[Trade] = []
        self.cooldown_until = 0.0
        self.day: Optional[str] = None
        self.day_start = balance
        self.realized_today = 0.0
        self.halted_day: Optional[str] = None
        self.dead = False
        self.blocks: Counter = Counter()
        self.halts: List[str] = []
        self._bar_keys: set = set()

    # --- Tageswechsel / Limits -----------------------------------------------------
    def _roll_day(self, now: float) -> None:
        day = datetime.fromtimestamp(now, TZ).date().isoformat()
        if day != self.day:
            self.day = day
            self.day_start = self.balance
            self.realized_today = 0.0

    def _loss_limit(self) -> float:
        lims = []
        if self.cfg.daily_loss_limit > 0:
            lims.append(self.cfg.daily_loss_limit)
        if getattr(self.cfg, "daily_loss_limit_pct", 0) > 0:
            lims.append(self.day_start * self.cfg.daily_loss_limit_pct / 100.0)
        return min(lims) if lims else 0.0

    def _block(self, key: str) -> None:
        if key not in self._bar_keys:          # je Kerze und Grund nur einmal zählen
            self._bar_keys.add(key)
            self.blocks[key] += 1

    def _entry_blocked(self, now: float) -> Optional[str]:
        if self.dead:
            return "Konto aufgebraucht"
        if self.pos is not None:
            return "Position offen"
        if now < self.cooldown_until:
            return "Cooldown"
        if self.halted_day == self.day:
            return "Tagesverlust-Limit"
        return None

    # --- Hauptschleife ---------------------------------------------------------------
    def run(self, bars: List[Bar]) -> "Backtest":
        for idx, bar in enumerate(bars):
            self._bar_keys = set()
            skey = session_key(datetime.fromtimestamp(bar[0], timezone.utc))
            prof = PROFILES[skey]
            spread = spread_for(skey)
            ticks = synth_ticks(bar)
            for i, (t_ms, price) in enumerate(ticks):
                bid, ask = quote(price, spread)
                now = t_ms / 1000.0
                self._roll_day(now)
                f = self.features.update(t_ms, bid, ask)
                if self.gov is not None:
                    self.gov.on_tick(now, bid, ask, t_ms, continuous=i > 0)
                if self.pos is not None:
                    if self.pos.check_bar != idx:
                        self.pos.check_bar = idx
                        if self._both_hit(ticks[i:], spread):
                            self._close(now, self._sl_fill(bid, ask, gap=i == 0), "SL (SL+TP in einer Kerze)")
                    if self.pos is not None:
                        self._manage(now, bid, ask, gap=i == 0)
                if self.v3 and self.gov is not None:
                    plan = self.model.evaluate(f, prof, self.gov.context(now, None, self.features.tape, self.cfg))
                else:
                    plan = self.model.evaluate(f, prof)
                if not f.ready or not prof.trade or now < self.trade_from:
                    if self.gov is not None:
                        self.gov.clear_candidate()
                    continue
                if plan is not None and plan.blocked:
                    plan = None
                if self.gov is None:
                    if plan is None:
                        continue
                    why = self._entry_blocked(now)
                    if why:
                        self._block(why)
                        continue
                    self._open(plan, now, bid, ask, f, prof, 1.0, idx, ticks[i + 1:], spread)
                    continue
                if plan is None and not self.gov.has_candidate():
                    continue
                d = self.gov.review(plan, f, prof, None, now)
                if not d.allow:
                    if d.key and not d.pending:
                        self._block(d.key)
                    continue
                why = self._entry_blocked(now)
                if why:
                    self._block(why)
                    continue
                pct = float(self.cfg.risk_per_trade_pct)
                if self.v3:
                    pct, _ = self.gov.auto_risk(d.plan.model, pct, d.plan.weighted, d.min_score, self.cfg)
                self._open(d.plan, now, bid, ask, f, prof, d.risk_mult, idx, ticks[i + 1:], spread, pct)
        if self.pos is not None and bars:
            last = bars[-1]
            bid, ask = quote(last[4], spread_for(session_key(datetime.fromtimestamp(last[0], timezone.utc))))
            self._close(last[0] + 59.0, bid if self.pos.side == "BUY" else ask, "Datenende")
        return self

    # --- Einstieg -------------------------------------------------------------------------
    def _open(self, plan: Any, now: float, bid: float, ask: float, f: Any, prof: Any, risk_mult: float,
              idx: int, rest: List[Tuple[int, float]], spread_model: float, risk_pct: Optional[float] = None) -> None:
        cfg = self.cfg
        pct = float(cfg.risk_per_trade_pct if risk_pct is None else risk_pct)
        spread = ask - bid
        sl_dist = max(plan.sl_dist, spread + 2 * POINT)          # wie bracket_prices (Broker-Mindestabstand)
        tp_dist = max(plan.tp_dist, 2 * POINT)
        margin_1lot = CONTRACT * ask / LEVERAGE / self.eurusd     # EUR
        margin_vol = max(VOL_MIN, floor_volume(self.balance * cfg.margin_usage / margin_1lot, VOL_STEP, VOL_MAX))
        if cfg.lot_mode == "risk":
            vol = risk_lot(self.balance, pct, risk_mult, sl_dist, spread, self.vpu,
                           VOL_MIN, VOL_STEP, VOL_MAX)
            if vol <= 0:
                self._block("Risiko-Budget zu klein")
                self.cooldown_until = now + 30.0
                if self.gov is not None:
                    self.gov.clear_candidate()
                return
            vol = min(vol, margin_vol)
        elif cfg.lot_mode == "max":
            vol = margin_vol
        else:
            vol = max(VOL_MIN, floor_volume(cfg.lot_size, VOL_STEP, VOL_MAX))
        # Kapitalschutz (EQUITY_STOP) wie im Bot
        budget = (self.balance - cfg.equity_stop) * 0.95
        max_vol = budget / ((sl_dist + spread) * self.vpu) if budget > 0 else 0.0
        if max_vol < VOL_MIN:
            self.dead = True
            self.halts.append(f"{datetime.fromtimestamp(now, TZ):%d.%m. %H:%M} Konto aufgebraucht")
            return
        if max_vol < vol:
            vol = floor_volume(max_vol, VOL_STEP, VOL_MAX)
        is_buy = plan.side == "BUY"
        entry = ask if is_buy else bid
        sl = round(entry - sl_dist if is_buy else entry + sl_dist, 2)
        tp = round(entry + tp_dist if is_buy else entry - tp_dist, 2)
        r_dist = abs(entry - sl)
        atr = f.atr or r_dist
        det = getattr(plan, "details", None) or {}
        ts_min = float(det.get("time_stop_min") or prof.time_stop_min)
        self.pos = Position(
            side=plan.side, model=plan.model, entry=entry, sl=sl, tp=tp, volume=vol, r_dist=r_dist, opened=now,
            be_at=prof.be_r * r_dist if cfg.breakeven_enabled else None,
            trail_start=prof.trail_start_r * r_dist if cfg.trailing_enabled else None,
            trail_dist=max(prof.trail_atr * atr, float(det.get("trail_min_r") or 0.0) * r_dist),
            step=max(0.05 * atr, 2 * POINT),
            time_stop=ts_min * 60.0 if cfg.time_stop_enabled else None,
            session=prof.key, check_bar=idx, risk_pct=pct if cfg.lot_mode == "risk" else 0.0)
        self.features.reset_window()
        self.cooldown_until = now + cfg.cooldown_sec
        if self.gov is not None:
            self.gov.on_trade_opened(now, plan=plan)
        if rest and self._both_hit(rest, spread_model):
            self._close(rest[0][0] / 1000.0, self._sl_fill(bid, ask, gap=False), "SL (SL+TP in einer Kerze)")

    def _both_hit(self, ticks: List[Tuple[int, float]], spread: float) -> bool:
        p = self.pos
        if p is None or not ticks:
            return False
        quotes = [quote(px, spread) for _, px in ticks]
        if p.side == "BUY":
            bids = [q[0] for q in quotes]
            return min(bids) <= p.sl and max(bids) >= p.tp
        asks = [q[1] for q in quotes]
        return max(asks) >= p.sl and min(asks) <= p.tp

    # --- Positions-Management -----------------------------------------------------------
    def _sl_fill(self, bid: float, ask: float, gap: bool) -> float:
        """SL-Ausführungskurs: lückenloser Verlauf -> SL minus Schlupf; echte Lücke -> Tick-Kurs, falls schlechter."""
        p = self.pos
        assert p is not None
        if p.side == "BUY":
            fill = p.sl - SL_SLIPPAGE
            return min(fill, bid) if gap else fill
        fill = p.sl + SL_SLIPPAGE
        return max(fill, ask) if gap else fill

    def _manage(self, now: float, bid: float, ask: float, gap: bool = False) -> None:
        p = self.pos
        assert p is not None
        is_buy = p.side == "BUY"
        price = bid if is_buy else ask
        if is_buy and bid <= p.sl:
            self._close(now, self._sl_fill(bid, ask, gap), "SL" if p.sl < p.entry else "Trail-SL")
            return
        if not is_buy and ask >= p.sl:
            self._close(now, self._sl_fill(bid, ask, gap), "SL" if p.sl > p.entry else "Trail-SL")
            return
        if (is_buy and bid >= p.tp) or (not is_buy and ask <= p.tp):
            self._close(now, p.tp, "TP")
            return
        profit = (price - p.entry) if is_buy else (p.entry - price)
        if p.time_stop is not None and now - p.opened >= p.time_stop and profit < 0.25 * p.r_dist:
            self._close(now, price, "Zeit-Stopp")
            return
        target = None
        if p.be_at is not None and profit >= p.be_at:
            lock = 0.05 * p.r_dist
            target = p.entry + lock if is_buy else p.entry - lock
        if p.trail_start is not None and profit >= p.trail_start:
            trail = price - p.trail_dist if is_buy else price + p.trail_dist
            if target is None or (is_buy and trail > target) or (not is_buy and trail < target):
                target = trail
        if target is None:
            return
        new_sl = round(target, 2)
        if is_buy:
            if bid - new_sl >= POINT and new_sl >= p.sl + p.step:
                p.sl = new_sl
        else:
            if new_sl - ask >= POINT and new_sl <= p.sl - p.step:
                p.sl = new_sl

    def _close(self, now: float, exit_price: float, reason: str) -> None:
        p = self.pos
        assert p is not None
        diff = (exit_price - p.entry) if p.side == "BUY" else (p.entry - exit_price)
        profit = diff * p.volume * self.vpu
        r = diff / p.r_dist if p.r_dist > 0 else 0.0
        self.balance += profit
        self.trades.append(Trade(p.side, p.model, p.opened, now, p.entry, exit_price, p.volume, profit, r,
                                 reason, p.session, p.risk_pct))
        self.pos = None
        self.peak = max(self.peak, self.balance)
        dd = self.peak - self.balance
        if dd > self.max_dd:
            self.max_dd = dd
            self.max_dd_pct = dd / self.peak if self.peak > 0 else 0.0
        self._roll_day(now)
        self.realized_today += profit
        if self.gov is not None:
            self.gov.on_trade_closed(now, profit, r)
        self.cooldown_until = max(self.cooldown_until, now + self.cfg.cooldown_sec)
        limit = self._loss_limit()
        if limit > 0 and self.realized_today <= -limit and self.halted_day != self.day:
            self.halted_day = self.day
            self.halts.append(f"{datetime.fromtimestamp(now, TZ):%d.%m. %H:%M} Tagesverlust-Limit "
                              f"({self.realized_today:+.0f} EUR)")
        if self.balance <= 0:
            self.dead = True

    # --- Kennzahlen -----------------------------------------------------------------------
    def stats(self) -> Dict[str, Any]:
        tr = self.trades
        wins = [t for t in tr if t.profit > 0]
        gross_win = sum(t.profit for t in tr if t.profit > 0)
        gross_loss = -sum(t.profit for t in tr if t.profit < 0)
        days: Dict[str, float] = defaultdict(float)
        for t in tr:
            days[datetime.fromtimestamp(t.closed, TZ).date().isoformat()] += t.profit
        worst = min(days.items(), key=lambda kv: kv[1]) if days else None
        return {
            "trades": len(tr), "winrate": len(wins) / len(tr) if tr else None,
            "avg_r": sum(t.r for t in tr) / len(tr) if tr else None,
            "pf": (gross_win / gross_loss) if gross_loss > 0 else (None if not gross_win else float("inf")),
            "max_dd": self.max_dd, "max_dd_pct": self.max_dd_pct, "end": self.balance,
            "worst_day": worst, "days": dict(days),
            "avg_lot": sum(t.volume for t in tr) / len(tr) if tr else None,
        }


# =============================================================================
#  Ausgabe
# =============================================================================
def de(x: Optional[float], digits: int = 2, sign: bool = False) -> str:
    if x is None:
        return "–"
    if x == float("inf"):
        return "∞"
    s = f"{x:+,.{digits}f}" if sign else f"{x:,.{digits}f}"
    return s.replace(",", "X").replace(".", ",").replace("X", ".")


def print_table(runs: List[Backtest]) -> None:
    head = ("Variante", "Trades", "Treffer", "Ø R", "Profit-F.", "Ø Lot", "Max. Drawdown", "Endstand", "schlechtester Tag")
    rows = []
    for bt in runs:
        st = bt.stats()
        wd = st["worst_day"]
        rows.append((
            bt.name, str(st["trades"]),
            "–" if st["winrate"] is None else f"{st['winrate'] * 100:.0f} %",
            de(st["avg_r"], 2, sign=True), de(st["pf"], 2), de(st["avg_lot"], 2),
            (f"{de(-st['max_dd'], 0)} € ({st['max_dd_pct'] * 100:.0f} %)" if st["max_dd"] >= 0.5 else "0 €"),
            f"{de(st['end'], 0)} €",
            "–" if wd is None else f"{de(wd[1], 0, sign=True)} € ({wd[0][8:10]}.{wd[0][5:7]}.)",
        ))
    widths = [max(len(h), *(len(r[i]) for r in rows)) for i, h in enumerate(head)]
    line = "  ".join(h.ljust(widths[i]) if i == 0 else h.rjust(widths[i]) for i, h in enumerate(head))
    print(line)
    print("-" * len(line))
    for r in rows:
        print("  ".join(v.ljust(widths[i]) if i == 0 else v.rjust(widths[i]) for i, v in enumerate(r)))


def print_days(runs: List[Backtest]) -> None:
    all_days = sorted({d for bt in runs for d in bt.stats()["days"]})
    if not all_days:
        return
    print("\nGewinn/Verlust je Tag (EUR, Ortszeit Berlin):")
    labels = [f"{d[8:10]}.{d[5:7]}." for d in all_days]
    namew = max(len(bt.name) for bt in runs)
    print(" " * namew + "  " + "  ".join(lbl.rjust(9) for lbl in labels))
    for bt in runs:
        days = bt.stats()["days"]
        print(bt.name.ljust(namew) + "  " + "  ".join(
            (de(days[d], 0, sign=True) if d in days else "0").rjust(9) for d in all_days))


def print_details(bt: Backtest) -> None:
    extra = []
    if bt.blocks:
        top = ", ".join(f"{k} {v}" for k, v in bt.blocks.most_common(7))
        extra.append(f"    abgelehnt (Kerzen je Grund): {top}")
    if bt.trades and len({t.model for t in bt.trades}) > 1 or bt.v3:
        per: Dict[str, List[Trade]] = defaultdict(list)
        for t in bt.trades:
            per[t.model].append(t)
        parts = []
        for model, ts in sorted(per.items(), key=lambda kv: -len(kv[1])):
            wins = sum(1 for t in ts if t.profit > 0)
            avg_r = de(sum(t.r for t in ts) / len(ts), 2, sign=True)
            parts.append(f"{model} {len(ts)} ({round(wins * 100 / len(ts))} % Treffer, Ø {avg_r} R, "
                         f"{de(sum(t.profit for t in ts), 0, sign=True)} €)")
        extra.append("    Trades je Methode: " + (" | ".join(parts) if parts else "keine"))
        raised = [t for t in bt.trades if t.risk_pct > bt.cfg.risk_per_trade_pct + 1e-9]
        if bt.v3 and bt.cfg.lot_mode == "risk":
            top = f" (max. {de(max(t.risk_pct for t in raised), 1)} %)" if raised else ""
            extra.append(f"    Auto-Einsatz: {len(raised)} von {len(bt.trades)} Trades über "
                         f"{de(bt.cfg.risk_per_trade_pct, 1)} %{top}")
    if bt.gov is not None:
        parts = []
        enabled = methods_from_cfg(bt.cfg)
        models = [m for m in ALL_MODELS
                  if m in enabled and m not in NEWS_MODELS and (bt.v3 or m in (BREAKOUT, REVERSION))]
        for x in bt.gov.quality():
            if x["model"] not in models or x["model"] in NEWS_MODELS:
                continue
            wr = "–" if x["winrate"] is None else f"{x['winrate'] * 100:.0f} %"
            parts.append(f"{x['model']}: {x['n']} Ergebnisse, Treffer {wr}, "
                         f"Ø {de(x['expectancy_r'], 2, sign=True)} R → {x['status']}")
        extra.append("    Schattenhandel: " + " | ".join(parts))
    learner = getattr(bt.gov, "learner", None) if bt.gov is not None else None
    if learner is not None and bt.v3:
        try:
            snap = learner.snapshot()
            adj = [f"{a.get('model')}: {a.get('text')}" for a in (snap.get("adjustments") or [])[:6]]
            extra.append(f"    Lernen ({'an' if getattr(bt.cfg, 'learning_enabled', True) else 'nur beobachtend'}): "
                         f"{snap.get('experiences', 0)} Erfahrungen – " + (" | ".join(adj) if adj else "noch keine Anpassung"))
        except Exception as exc:  # pragma: no cover
            extra.append(f"    Lernen: Fehler {exc!r}")
    if bt.halts:
        extra.append("    Stopps: " + "; ".join(bt.halts[:6]) + (" …" if len(bt.halts) > 6 else ""))
    if extra:
        print(f"  {bt.name}:")
        for e in extra:
            print(e)


def print_trades(bt: Backtest) -> None:
    print(f"\nTrades {bt.name}:")
    for t in bt.trades:
        print(f"  {datetime.fromtimestamp(t.opened, TZ):%d.%m. %H:%M}  {t.side:<4} {t.model:<9} {t.session:<7} "
              f"{t.volume:5.2f} Lot  {t.entry:9.2f} → {t.exit:9.2f}  {t.reason:<24} "
              f"{de(t.r, 2, sign=True):>6} R  {de(t.profit, 2, sign=True):>10} €")


# =============================================================================
#  Varianten & CLI
# =============================================================================
def compare_variants(eurusd: float) -> List[Tuple[str, Any, bool, bool]]:
    """(Name, Config, Governor?, v3-Methoden?)"""
    from config import load_config
    with clean_env():
        base = load_config()
    old = replace(base, lot_mode="max", lot_max=True, margin_usage=0.90, daily_loss_limit=0.0,
                  daily_loss_limit_pct=0.0)
    only = {fld: False for m, fld in METHOD_FIELDS.items() if m not in NEWS_MODELS}
    v3_four = dict(only, **{METHOD_FIELDS[m]: True for m in (BREAKOUT, REVERSION, PULLBACK, RANGE)})
    singles = [(f"v4 normal: nur {m}", replace(base, caution_level="normal", **dict(only, **{METHOD_FIELDS[m]: True})),
                True, True) for m in ALL_MODELS if m not in NEWS_MODELS and m not in (BREAKOUT, REVERSION, RANGE)]
    return [
        ("ALT (v1: Lot max 90 %, ohne Limit)", old, False, False),
        ("ALT + 75-€-Tageslimit (v1-Standard)", replace(old, daily_loss_limit=75.0), False, False),
        ("v2 normal (Breakout+Reversion, 1 %)", replace(base, caution_level="normal"), True, False),
        ("v2 vorsichtig (Breakout+Reversion, 1 %)", replace(base, caution_level="vorsichtig"), True, False),
        ("v3 normal (4 Methoden wie bisher)", replace(base, caution_level="normal", **v3_four), True, True),
        ("v4 normal (alle 12 Methoden, ohne Lernen)", replace(base, caution_level="normal", learning_enabled=False),
         True, True),
        ("v5 normal + Lernen", replace(base, caution_level="normal"), True, True),
        ("v5 vorsichtig + Lernen", replace(base, caution_level="vorsichtig"), True, True),
        ("v4 vorsichtig (ohne Lernen)", replace(base, caution_level="vorsichtig", learning_enabled=False), True, True),
        ("v4 sehr vorsichtig (alle Methoden)", replace(base, caution_level="sehr_vorsichtig"), True, True),
    ] + singles


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Backtest ALT vs. NEU auf echten Gold-1-Minuten-Kerzen")
    src = ap.add_mutually_exclusive_group()
    src.add_argument("--data", type=Path, help="Yahoo-Chart-JSON (GC=F, interval=1m)")
    src.add_argument("--fetch", action="store_true", help="letzte 5 Tage GC=F von Yahoo laden")
    ap.add_argument("--compare", action="store_true",
                    help="ALT vs. v2 vs. v3 (Vorsichtsstufen, alle Methoden, einzelne neue Methoden)")
    ap.add_argument("--eurusd", type=float, default=1.12, help="EUR/USD-Kurs für die Umrechnung (Standard 1,12)")
    ap.add_argument("--balance", type=float, default=1500.0, help="Startkapital in EUR (Standard 1500)")
    ap.add_argument("--warmup-hours", type=float, default=16.0,
                    help="Aufwärmphase ohne Handel (Indikatoren + M15-Trend, Standard 16 h)")
    ap.add_argument("--trades", action="store_true", help="alle Trades auflisten")
    args = ap.parse_args(argv)

    try:
        if args.fetch:
            print("Lade Gold-Kurse (GC=F, 1 Minute, 5 Tage) von Yahoo …")
            bars = fetch_bars()
        elif args.data:
            bars = load_bars(args.data)
        else:
            ap.error("Bitte --data DATEI oder --fetch angeben")
            return 2
    except (OSError, ValueError) as exc:
        print(f"Daten konnten nicht geladen werden: {exc}")
        return 1
    if len(bars) < 600:
        print(f"Zu wenige Kerzen ({len(bars)}) - mindestens 600 nötig.")
        return 1

    if args.compare:
        variants = compare_variants(args.eurusd)
    else:
        from config import ConfigError, load_config
        try:
            cfg = load_config()
        except ConfigError as exc:
            print(f"Konfigurationsfehler: {exc}")
            return 2
        label = (f"AKTUELL ({CAUTION_LABELS.get(cfg.caution_level, cfg.caution_level)}, "
                 f"Lot {cfg.lot_mode}{' ' + str(cfg.risk_per_trade_pct) + ' %' if cfg.lot_mode == 'risk' else ''})")
        variants = [(label, cfg, True, cfg.strategy_mode == "adaptive")]

    trade_from = bars[0][0] + args.warmup_hours * 3600.0
    t0 = datetime.fromtimestamp(bars[0][0], TZ)
    t1 = datetime.fromtimestamp(bars[-1][0], TZ)
    tf = datetime.fromtimestamp(trade_from, TZ)
    print(f"Backtest Gold GC=F, 1-Minuten-Kerzen {t0:%d.%m.%Y %H:%M} – {t1:%d.%m.%Y %H:%M} (Berlin), "
          f"{de(len(bars), 0)} Kerzen")
    print(f"Handel ab {tf:%d.%m. %H:%M} ({args.warmup_hours:g} h Aufwärmphase) | Start {de(args.balance, 0)} € | "
          f"EUR/USD {de(args.eurusd, 3)} | Hebel 1:{LEVERAGE} | Spread {de(DAY_SPREAD)} Tag / {de(NIGHT_SPREAD)} Nacht")
    print()
    runs = [Backtest(name, cfg, gov, args.eurusd, args.balance, trade_from, v3=v3).run(bars)
            for name, cfg, gov, v3 in variants]
    print_table(runs)
    print_days(runs)
    print("\nDetails:")
    for bt in runs:
        print_details(bt)
    if args.trades:
        for bt in runs:
            print_trades(bt)
    print("\nHinweise:")
    print("  * News (Kalender, FinancialJuice, Trump) lassen sich nicht zurücktesten (keine Historie) –")
    print("    der News-Schutz ist in diesen Zahlen NICHT enthalten, die Methoden News-Momentum und")
    print("    News-Fade sind NICHT rücktestbar und im Backtest ausgeschaltet.")
    print("  * Asien-Range-Ausbruch: höchstens 1 Trade je Tag und Richtung – in wenigen Tagen kaum Aussagekraft.")
    print("  * Künstliche Ticks (6 je Minute), Futures- statt Broker-Kurs, fester Spread: Live-Ergebnisse weichen ab.")
    print("  * Sehr kleine Stichprobe (wenige Tage). Parameter wurden nicht auf diese Daten angepasst.")
    print("  * Der Schattenhandel startet hier ohne Vorwissen; live lernt er über Tage weiter.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
