"""Benchmark suite (docs/phase3/preregistration.md section B). Long-only or flat, one series, closed resampled bars only.

All entries and exits are market orders (fill at the next open). Decision points are the bars on which a daily or hourly
UTC bucket completes (ClosedBars.update returns > 0). Notional at entry is 1.0 x equity (not rebalanced) except VolTarget.
"""
import math

from .series import ClosedBars

DAY, HOUR = 1440, 60


def _qty(ctx, price):
    eq = ctx.equity
    return eq / price if eq > 0 else 0.0


def _idle(ctx):
    return (ctx.positions(), ctx.pending_orders())


class BuyAndHold:
    def __init__(self):
        self._done = False

    def on_bar(self, view, ctx):
        if not self._done:
            self._done = True
            q = _qty(ctx, view.close(0))
            if q > 0:
                ctx.market("buy", q)


class TrendSma:
    """Long while the latest complete daily close is above the SMA of the last n daily closes (itself included)."""

    def __init__(self, n):
        self.n = n
        self._d = ClosedBars(DAY, n + 1)

    def on_bar(self, view, ctx):
        if not self._d.update(view):
            return
        cl = self._d.closes()
        if len(cl) < self.n:
            return
        want = cl[-1] > sum(cl[-self.n:]) / self.n
        pos, pend = _idle(ctx)
        if pend:
            return
        if want and not pos:
            q = _qty(ctx, cl[-1])
            if q > 0:
                ctx.market("buy", q)
        elif not want and pos:
            ctx.close()


class DonchianBreakout:
    """Enter when the daily close exceeds the highest high of the previous n complete daily bars; exit when the daily
    close is below the lowest low of the previous m complete daily bars."""

    def __init__(self, n, m):
        self.n, self.m = n, m
        self._d = ClosedBars(DAY, max(n, m) + 1)

    def on_bar(self, view, ctx):
        if not self._d.update(view):
            return
        b = self._d.bars
        if len(b) < max(self.n, self.m) + 1:
            return
        c = b[-1][4]
        pos, pend = _idle(ctx)
        if pend:
            return
        if not pos:
            if c > max(x[2] for x in b[-1 - self.n:-1]):
                q = _qty(ctx, c)
                if q > 0:
                    ctx.market("buy", q)
        elif c < min(x[3] for x in b[-1 - self.m:-1]):
            ctx.close()


class VolTarget:
    """Long with weight min(1, target / realised vol); 30-day realised vol of daily simple returns x sqrt(365).
    Needs a NETTING account (partial reductions are market sells of at most the net long quantity)."""

    def __init__(self, target, lookback=30, band=0.10):
        self.target, self.lookback, self.band = target, lookback, band
        self._d = ClosedBars(DAY, lookback + 2)

    def on_bar(self, view, ctx):
        if not self._d.update(view):
            return
        cl = self._d.closes()
        if len(cl) < self.lookback + 1:
            return
        cl = cl[-(self.lookback + 1):]
        rets = [cl[i] / cl[i - 1] - 1.0 for i in range(1, len(cl))]
        m = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
        vol = sd * math.sqrt(365.0)
        w = 1.0 if vol <= 0 else min(1.0, self.target / vol)
        pos, pend = _idle(ctx)
        if pend:
            return
        price, eq = cl[-1], ctx.equity
        if eq <= 0:
            return
        cur = sum(p.qty for p in pos)           # long only: every position is a buy
        delta = w * eq / price - cur
        if abs(delta) * price > self.band * eq:
            if delta > 0:
                ctx.market("buy", delta)
            else:
                ctx.market("sell", min(-delta, cur))


def rsi(closes, period=2):
    """Wilder RSI at the last close. Seed = simple mean of the first `period` changes, then
    avg = (avg*(period-1) + x) / period. Returns 50.0 if there is no movement at all."""
    if len(closes) < period + 1:
        return None
    ch = [closes[i] - closes[i - 1] for i in range(1, len(closes))]
    g = sum(max(c, 0.0) for c in ch[:period]) / period
    l = sum(max(-c, 0.0) for c in ch[:period]) / period
    for c in ch[period:]:
        g = (g * (period - 1) + max(c, 0.0)) / period
        l = (l * (period - 1) + max(-c, 0.0)) / period
    if l == 0.0:
        return 100.0 if g > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + g / l)


class _HourlyLong:
    """Shared plumbing: hourly decision points, one long position, time stop measured from the entry fill time."""

    keep = 70

    def __init__(self, time_stop_hours):
        self.ts_h = time_stop_hours
        self._h = ClosedBars(HOUR, self.keep)
        self._t_entry = 0

    def _enter(self, ctx, price):
        q = _qty(ctx, price)
        if q > 0 and ctx.market("buy", q) is not None:
            self._t_entry = ctx.now

    def _timed_out(self, ctx):
        return ctx.now >= self._t_entry + self.ts_h * 3600


class Rsi2Reversion(_HourlyLong):
    def __init__(self, entry, time_stop_hours, exit_level=60.0):
        super().__init__(time_stop_hours)
        self.entry, self.exit_level = entry, exit_level

    def on_bar(self, view, ctx):
        if not self._h.update(view):
            return
        cl = self._h.closes()[-60:]
        r = rsi(cl, 2)
        if r is None:
            return
        pos, pend = _idle(ctx)
        if pend:
            return
        if pos:
            if r > self.exit_level or self._timed_out(ctx):
                ctx.close()
        elif r < self.entry:
            self._enter(ctx, cl[-1])


class BollingerReversion(_HourlyLong):
    def __init__(self, time_stop_hours, n=20, k=2.0):
        super().__init__(time_stop_hours)
        self.n, self.k = n, k

    def on_bar(self, view, ctx):
        if not self._h.update(view):
            return
        cl = self._h.closes()
        if len(cl) < self.n:
            return
        w = cl[-self.n:]
        mean = sum(w) / self.n
        sd = math.sqrt(sum((x - mean) ** 2 for x in w) / self.n)   # population stdev
        pos, pend = _idle(ctx)
        if pend:
            return
        if pos:
            if cl[-1] >= mean or self._timed_out(ctx):
                ctx.close()
        elif cl[-1] < mean - self.k * sd:
            self._enter(ctx, cl[-1])


class ShortReversal(_HourlyLong):
    """Buy after an L-hour return <= -1% (hourly closes), hold exactly H hours (De Nicola 2021 style, simplified)."""

    def __init__(self, lookback_hours, hold_hours, threshold=-0.01):
        super().__init__(hold_hours)
        self.L, self.thr = lookback_hours, threshold
        self._h = ClosedBars(HOUR, lookback_hours + 2)

    def on_bar(self, view, ctx):
        if not self._h.update(view):
            return
        cl = self._h.closes()
        pos, pend = _idle(ctx)
        if pend:
            return
        if pos:
            if self._timed_out(ctx):
                ctx.close()
        elif len(cl) >= self.L + 1 and cl[-1] / cl[-1 - self.L] - 1.0 <= self.thr:
            self._enter(ctx, cl[-1])
