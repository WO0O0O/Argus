"""Synthetic-data builders for the Phase 3 strategy tests. No real data is used anywhere in tests/strategies."""
import random
from array import array

from src.backtester import Bars

DAY0 = 19675 * 86400          # a UTC midnight (2023-11-14)


def minute_bars(rows, t0=DAY0, symbol="TEST"):
    """rows: (open, high, low, close) per contiguous minute starting at t0 (UTC-aligned unless t0 says otherwise)."""
    n = len(rows)
    return Bars(symbol, array("q", [t0 + 60 * i for i in range(n)]), [r[0] for r in rows], [r[1] for r in rows],
                [r[2] for r in rows], [r[3] for r in rows], [1.0] * n)


def flat_row(p):
    return (p, p, p, p)


def hourly_steps(prices, t0=DAY0):
    """One price per hour, flat inside each hour (60 identical minute bars)."""
    rows = []
    for p in prices:
        rows.extend([flat_row(p)] * 60)
    return minute_bars(rows, t0)


def daily_steps(prices, highs=None, lows=None, t0=DAY0):
    """One price per UTC day, flat inside each day except optional spike minutes carrying the day's high / low."""
    rows = []
    for i, p in enumerate(prices):
        day = [flat_row(p)] * 1440
        if highs and highs[i] is not None:
            day[100] = (p, highs[i], p, p)
        if lows and lows[i] is not None:
            day[200] = (p, p, lows[i], p)
        rows.extend(day)
    return minute_bars(rows, t0)


def walk_with_drops(n, seed, drops=(), start=20000.0, vol=0.0004, drop_pct=0.016, drop_len=8):
    """Random-walk minute bars with injected sharp drops (list of start minutes)."""
    rnd = random.Random(seed)
    rows, p = [], start
    dset = {}
    for d in drops:
        for k in range(drop_len):
            dset[d + k] = -drop_pct / drop_len
    for i in range(n):
        o = p
        c = o * (1 + rnd.gauss(0, vol) + dset.get(i, 0.0))
        hi = max(o, c) * (1 + abs(rnd.gauss(0, vol / 3)))
        lo = min(o, c) * (1 - abs(rnd.gauss(0, vol / 3)))
        rows.append((o, hi, lo, c))
        p = c
    return minute_bars(rows)


def fills_of(res, reason=None):
    out = res.fills
    return [f for f in out if reason is None or f[8] == reason]
