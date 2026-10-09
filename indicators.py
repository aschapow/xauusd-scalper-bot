"""
indicators.py - Inkrementelle Tick-Indikatoren (O(1) pro Tick).

Alle Klassen arbeiten mit der Tick-Zeit des Servers (time_msc) und rechnen
zeitbasiert, damit unregelmäßige Tick-Abstände (Nacht vs. Tag) die Werte nicht
verzerren.

  TimeEWMA        zeitbasierter exponentieller Mittelwert (Halbwertszeit in s)
  TimeEWVar       zeitbasierter Mittelwert + Varianz (für Z-Scores)
  RollingExtrema  rollierendes Hoch/Tief über ein Zeitfenster (monotone Deques)
  MinuteBars      M1-Kerzen aus Ticks: ATR (Wilder), Bollinger-Z, Efficiency Ratio
  SecondSampler   1-Sekunden-Stichproben: Volatilität und Momentum-Z-Score
  FeatureEngine   bündelt alles zu einem Merkmals-Snapshot pro Tick
  TrendTracker    übergeordneter Trend (M5/M15-Kerzen aus M1/Ticks): EMA20 vs. EMA50 + Steigung
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass
from typing import Any, Iterable


def clip(x: float, lo: float = -1.0, hi: float = 1.0) -> float:
    return lo if x < lo else hi if x > hi else x


class TimeEWMA:
    """Exponentieller Mittelwert mit Zeitkonstante tau (Sekunden)."""

    __slots__ = ("tau", "value", "_t")

    def __init__(self, tau: float) -> None:
        self.tau = tau
        self.value: float | None = None
        self._t: float | None = None

    def update(self, x: float, t: float) -> float:
        if self.value is None or self._t is None:
            self.value, self._t = x, t
            return x
        dt = max(t - self._t, 0.0)
        a = 1.0 - math.exp(-dt / self.tau) if dt > 0 else 0.0
        self.value += a * (x - self.value)
        self._t = t
        return self.value


class TimeEWVar:
    """Zeitbasierter Mittelwert + Varianz (West-Update)."""

    __slots__ = ("tau", "mean", "var", "_t", "n")

    def __init__(self, tau: float) -> None:
        self.tau = tau
        self.mean: float | None = None
        self.var = 0.0
        self._t: float | None = None
        self.n = 0

    def seed(self, mean: float, std: float) -> None:
        self.mean, self.var, self.n = mean, std * std, max(self.n, 30)

    def update(self, x: float, t: float, weight_dt: float | None = None) -> None:
        self.n += 1
        if self.mean is None or self._t is None:
            self.mean, self._t = x, t
            return
        dt = weight_dt if weight_dt is not None else max(t - self._t, 0.0)
        a = 1.0 - math.exp(-dt / self.tau) if dt > 0 else 1.0 / (self.n + 1)
        d = x - self.mean
        self.mean += a * d
        self.var = (1 - a) * (self.var + a * d * d)
        self._t = t

    @property
    def std(self) -> float:
        return math.sqrt(max(self.var, 0.0))


class RollingExtrema:
    """Rollierendes Max(ask) / Min(bid) über window_ms - amortisiert O(1)."""

    def __init__(self, window_ms: int) -> None:
        self.window_ms = window_ms
        self._max: deque[tuple[int, float]] = deque()
        self._min: deque[tuple[int, float]] = deque()
        self._first: int | None = None

    def snapshot(self, t_ms: int) -> tuple[float | None, float | None, bool]:
        """Hoch/Tief des Fensters VOR dem aktuellen Tick + ob das Fenster voll ist."""
        cutoff = t_ms - self.window_ms
        while self._max and self._max[0][0] < cutoff:
            self._max.popleft()
        while self._min and self._min[0][0] < cutoff:
            self._min.popleft()
        warm = self._first is not None and t_ms - self._first >= self.window_ms
        return (self._max[0][1] if self._max else None, self._min[0][1] if self._min else None, warm)

    def add(self, t_ms: int, bid: float, ask: float) -> None:
        if self._first is None:
            self._first = t_ms
        while self._max and self._max[-1][1] <= ask:
            self._max.pop()
        self._max.append((t_ms, ask))
        while self._min and self._min[-1][1] >= bid:
            self._min.pop()
        self._min.append((t_ms, bid))

    def reset(self) -> None:
        self._max.clear()
        self._min.clear()
        self._first = None


class MinuteBars:
    """M1-Kerzen aus Ticks (Server-Zeit). Liefert ATR(14, Wilder),
    Bollinger(20)-Z-Score und Kaufman Efficiency Ratio(10) - sofort nutzbar,
    wenn mit historischen M1-Kerzen aus MT5 vorbefüllt."""

    def __init__(self, atr_period: int = 14, bb_period: int = 20, er_period: int = 10) -> None:
        self.atr_period, self.bb_period, self.er_period = atr_period, bb_period, er_period
        self.closes: deque[float] = deque(maxlen=max(bb_period, er_period) + 1)
        self.atr: float | None = None
        self._bucket: int | None = None
        self._o = self._h = self._l = self._c = 0.0
        self._prev_close: float | None = None
        self._bb_mean = 0.0
        self._bb_std = 0.0
        self._er_path = 0.0
        self.bars_seen = 0

    def seed(self, rates: Iterable[Any]) -> int:
        """rates: Zeilen (time, open, high, low, close, ...) alt -> neu.
        Die letzte Zeile ist die aktuell laufende Minute."""
        rows = [r for r in rates if r is not None]
        if not rows:
            return 0
        for r in rows[:-1]:
            self._close_bar(float(r[1]), float(r[2]), float(r[3]), float(r[4]))
        last = rows[-1]
        self._bucket = int(last[0]) // 60
        self._o, self._h, self._l, self._c = (float(last[1]), float(last[2]), float(last[3]), float(last[4]))
        return len(rows) - 1

    def _close_bar(self, o: float, h: float, lo: float, c: float) -> None:
        pc = self._prev_close
        tr = h - lo if pc is None else max(h - lo, abs(h - pc), abs(lo - pc))
        if self.atr is None:
            self.atr = tr if tr > 0 else None
        else:
            self.atr += (tr - self.atr) / self.atr_period
        self._prev_close = c
        self.closes.append(c)
        self.bars_seen += 1
        cl = list(self.closes)
        bb = cl[-self.bb_period:]
        self._bb_mean = sum(bb) / len(bb)
        self._bb_std = math.sqrt(sum((x - self._bb_mean) ** 2 for x in bb) / len(bb)) if len(bb) > 1 else 0.0
        seg = cl[-self.er_period:]
        self._er_path = sum(abs(seg[i] - seg[i - 1]) for i in range(1, len(seg)))

    def update(self, t_ms: int, mid: float) -> None:
        bucket = t_ms // 60_000
        if self._bucket is None:
            self._bucket, self._o = bucket, mid
            self._h = self._l = self._c = mid
            return
        if bucket != self._bucket:
            self._close_bar(self._o, self._h, self._l, self._c)
            self._bucket, self._o = bucket, mid
            self._h = self._l = mid
        self._c = mid
        if mid > self._h:
            self._h = mid
        if mid < self._l:
            self._l = mid

    @property
    def ready(self) -> bool:
        return self.atr is not None and len(self.closes) >= min(self.bb_period, 10)

    def bb_z(self, mid: float) -> float:
        return (mid - self._bb_mean) / self._bb_std if self._bb_std > 0 else 0.0

    @property
    def bb_mean(self) -> float:
        return self._bb_mean

    def efficiency(self, mid: float) -> float:
        """|Netto-Bewegung| / Weglänge der letzten N Minuten inkl. laufender Kerze.
        ~1 = sauberer Trend, ~0 = Seitwärts/Rauschen."""
        cl = self.closes
        if len(cl) < self.er_period:
            return 0.5
        net = abs(mid - cl[-self.er_period])
        path = self._er_path + abs(mid - cl[-1])
        return clip(net / path, 0.0, 1.0) if path > 0 else 0.0


class SecondSampler:
    """1-Sekunden-Stichproben des Mid-Preises: EWMA-Volatilität pro Sekunde und
    Momentum-Z-Score (Rendite über N Sekunden / erwartete Schwankung)."""

    def __init__(self, vol_tau: float = 300.0, horizon: int = 30) -> None:
        self.horizon = horizon
        self.vol = TimeEWVar(vol_tau)
        self.samples: deque[tuple[int, float]] = deque(maxlen=max(horizon * 4, 120))
        self._last_sec: int | None = None
        self.mom_z = 0.0
        self.count = 0

    def update(self, t_ms: int, mid: float) -> None:
        sec = t_ms // 1000
        if self._last_sec is None:
            self._last_sec = sec
            self.samples.append((sec, mid))
            return
        if sec == self._last_sec:
            return
        dt = sec - self._last_sec
        prev = self.samples[-1][1]
        # Rendite pro sqrt(Sekunde) normieren -> Lücken (Nacht) verzerren nicht
        self.vol.update((mid - prev) / math.sqrt(dt), float(sec), weight_dt=float(min(dt, 30)))
        self.samples.append((sec, mid))
        self._last_sec = sec
        self.count += 1
        target = sec - self.horizon
        ref = None
        for s, m in self.samples:
            if s >= target:
                ref = (s, m)
                break
        if ref is not None and sec > ref[0]:
            sigma = math.sqrt(self.vol.var + (self.vol.mean or 0.0) ** 2)
            span = sec - ref[0]
            self.mom_z = (mid - ref[1]) / (sigma * math.sqrt(span)) if sigma > 0 else 0.0

    @property
    def ready(self) -> bool:
        return self.count >= 45


@dataclass
class Features:
    t_ms: int
    bid: float
    ask: float
    mid: float
    spread: float
    hi: float | None
    lo: float | None
    window_warm: bool
    atr: float
    bb_z: float
    bb_mean: float
    er: float
    mom_z: float
    imb: float           # Tick-Richtung, EWMA ~10 s, -1..+1
    imb_fast: float      # Tick-Richtung, EWMA ~3 s
    ema_fast: float
    ema_slow: float
    spread_mean: float
    spread_z: float
    ready: bool
    data_ready: bool = False   # Indikatoren aufgewärmt (nur das Breakout-Fenster evtl. noch nicht)


class FeatureEngine:
    """Bündelt alle Indikatoren; update() pro Tick, liefert Features."""

    def __init__(self, window_sec: float, point: float) -> None:
        self.point = point
        self.extrema = RollingExtrema(int(window_sec * 1000))
        self.bars = MinuteBars()
        self.sampler = SecondSampler()
        self.imb = TimeEWMA(10.0)
        self.imb_fast = TimeEWMA(3.0)
        self.ema_fast = TimeEWMA(15.0)
        self.ema_slow = TimeEWMA(90.0)
        self.spread = TimeEWVar(600.0)
        self._last_mid: float | None = None
        self.last: Features | None = None

    def seed(self, rates: list) -> int:
        n = self.bars.seed(rates)
        spreads = [float(r[6]) * self.point for r in rates if len(r) > 6 and r[6] is not None and r[6] > 0]
        if len(spreads) >= 5:
            recent = spreads[-60:]
            mean = sum(recent) / len(recent)
            std = math.sqrt(sum((s - mean) ** 2 for s in recent) / len(recent))
            self.spread.seed(mean, max(std, 0.1 * mean))
        return n

    def update(self, t_ms: int, bid: float, ask: float) -> Features:
        mid = (bid + ask) / 2
        spread = ask - bid
        t = t_ms / 1000.0
        hi, lo, warm = self.extrema.snapshot(t_ms)
        self.extrema.add(t_ms, bid, ask)
        self.bars.update(t_ms, mid)
        self.sampler.update(t_ms, mid)
        if self._last_mid is not None and mid != self._last_mid:
            d = 1.0 if mid > self._last_mid else -1.0
            self.imb.update(d, t)
            self.imb_fast.update(d, t)
        self._last_mid = mid
        ef = self.ema_fast.update(mid, t)
        es = self.ema_slow.update(mid, t)
        s_mean = self.spread.mean if self.spread.mean is not None else spread
        s_std = max(self.spread.std, 0.1 * s_mean, self.point)
        spread_z = (spread - s_mean) / s_std
        self.spread.update(spread, t)
        atr = self.bars.atr or 0.0
        f = Features(
            t_ms=t_ms, bid=bid, ask=ask, mid=mid, spread=spread, hi=hi, lo=lo, window_warm=warm,
            atr=atr, bb_z=self.bars.bb_z(mid), bb_mean=self.bars.bb_mean, er=self.bars.efficiency(mid),
            mom_z=self.sampler.mom_z, imb=self.imb.value or 0.0, imb_fast=self.imb_fast.value or 0.0,
            ema_fast=ef, ema_slow=es, spread_mean=s_mean, spread_z=spread_z,
            ready=warm and self.bars.ready and self.sampler.ready and atr > 0,
            data_ready=self.bars.ready and self.sampler.ready and atr > 0,
        )
        self.last = f
        return f

    def reset_window(self) -> None:
        self.extrema.reset()


# =============================================================================
#  Übergeordneter Trend (M5 / M15) für den TradeGovernor (guard.py)
# =============================================================================
class FrameTrend:
    """Kerzen eines höheren Zeitrahmens (z. B. 15 Minuten) aus M1-Kerzen oder Ticks.

    Pro abgeschlossener Kerze: EMA(fast) und EMA(slow) der Schlusskurse sowie
    ATR(14, Wilder) als Maßstab. Klassifikation (bewusst einfache, feste Regeln -
    nicht auf historische Daten optimiert):
        UP    EMA20 > EMA50 + 0,25 x ATR, EMA20 steigt (über 3 Kerzen), Schluss > EMA50
        DOWN  spiegelbildlich
        FLAT  sonst
    None, solange zu wenige Kerzen vorliegen (min_bars)."""

    THRESH_ATR = 0.25
    SLOPE_BARS = 3

    def __init__(self, minutes: int, fast: int = 20, slow: int = 50, atr_period: int = 14,
                 min_bars: int | None = None) -> None:
        self.minutes = minutes
        self.sec = minutes * 60
        self.fast, self.slow, self.atr_period = fast, slow, atr_period
        self.min_bars = min_bars if min_bars is not None else slow + 10
        self._bucket: int | None = None
        self._o = self._h = self._l = self._c = 0.0
        self.ema_fast: float | None = None
        self.ema_slow: float | None = None
        self.atr: float | None = None
        self.last_close: float | None = None
        self._hist: deque[float] = deque(maxlen=self.SLOPE_BARS + 1)
        self.n = 0

    def add(self, t_sec: float, o: float, h: float, lo: float, c: float) -> None:
        """Teil-Kerze (M1-Kerze oder Tick mit o=h=l=c) zum laufenden Zeitrahmen hinzufügen."""
        bucket = int(t_sec) // self.sec
        if self._bucket is None:
            self._bucket, self._o, self._h, self._l, self._c = bucket, o, h, lo, c
            return
        if bucket != self._bucket:
            if bucket < self._bucket:
                return  # Daten aus der Vergangenheit ignorieren
            self._close_bar()
            self._bucket, self._o, self._h, self._l, self._c = bucket, o, h, lo, c
            return
        if h > self._h:
            self._h = h
        if lo < self._l:
            self._l = lo
        self._c = c

    def _close_bar(self) -> None:
        h, lo, c = self._h, self._l, self._c
        pc = self.last_close
        tr = h - lo if pc is None else max(h - lo, abs(h - pc), abs(lo - pc))
        if self.atr is None:
            self.atr = tr if tr > 0 else None
        else:
            self.atr += (tr - self.atr) / self.atr_period
        af, as_ = 2.0 / (self.fast + 1), 2.0 / (self.slow + 1)
        self.ema_fast = c if self.ema_fast is None else self.ema_fast + af * (c - self.ema_fast)
        self.ema_slow = c if self.ema_slow is None else self.ema_slow + as_ * (c - self.ema_slow)
        self._hist.append(self.ema_fast)
        self.last_close = c
        self.n += 1

    @property
    def ready(self) -> bool:
        return self.n >= self.min_bars and self.ema_slow is not None and bool(self.atr)

    def state(self) -> str | None:
        if not self.ready:
            return None
        assert self.ema_fast is not None and self.ema_slow is not None and self.atr
        diff = self.ema_fast - self.ema_slow
        slope = self.ema_fast - self._hist[0] if len(self._hist) > self.SLOPE_BARS else 0.0
        thr = self.THRESH_ATR * self.atr
        c = self.last_close if self.last_close is not None else self.ema_fast
        if diff > thr and slope > 0 and c > self.ema_slow:
            return "UP"
        if diff < -thr and slope < 0 and c < self.ema_slow:
            return "DOWN"
        return "FLAT"


class TrendTracker:
    """M5- und M15-Trend, gefüttert mit M1-Kerzen (seed) und danach mit Ticks (update).
    Zeitbasis: Server-Zeit der Ticks/Kerzen (Stundenversatz des Brokers stört die
    5/15-Minuten-Raster nicht)."""

    def __init__(self, frames: tuple = (5, 15), fast: int = 20, slow: int = 50,
                 min_bars: int | None = None) -> None:
        self.frames = {int(m): FrameTrend(int(m), fast, slow, min_bars=min_bars) for m in frames}

    def seed(self, rates: Iterable[Any]) -> int:
        """rates: M1-Zeilen (time, open, high, low, close, ...) alt -> neu."""
        n = 0
        for r in rates:
            if r is None:
                continue
            try:
                t, o, h, lo, c = float(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])
            except (TypeError, ValueError, IndexError):
                continue
            for fr in self.frames.values():
                fr.add(t, o, h, lo, c)
            n += 1
        return n

    def update(self, t_ms: int, price: float) -> None:
        t = t_ms / 1000.0
        for fr in self.frames.values():
            fr.add(t, price, price, price, price)

    def state(self, minutes: int) -> str | None:
        fr = self.frames.get(int(minutes))
        return fr.state() if fr is not None else None

    def states(self) -> dict:
        return {f"m{m}": fr.state() for m, fr in sorted(self.frames.items())}
