"""Deterministic synthetic daily data for the radar tests (no market data, no network)."""
import random

DAY = 86400
MONDAY_2020_01_06 = 1578268800          # a Monday 00:00 UTC (epoch day 18266)


def daily_walk(n, start=MONDAY_2020_01_06, seed=11, p0=10000.0, vol=0.03):
    """n contiguous daily rows (t, o, h, l, c) from a seeded random walk with sane OHLC."""
    rng = random.Random(seed)
    rows, p = [], p0
    for i in range(n):
        o = p
        c = o * (1.0 + rng.gauss(0, vol))
        h = max(o, c) * (1.0 + abs(rng.gauss(0, vol / 2)))
        l = min(o, c) * (1.0 - abs(rng.gauss(0, vol / 2)))
        rows.append((start + i * DAY, o, h, l, c))
        p = c
    return rows
