"""Hourly (or offset-hourly) BTCUSDT candles for the study, derived from 1-minute rows ONLY through ReplayStore.minutes (which opens no sealed month and drops sealed rows).
This module adds a second guard in front: a range that overlaps the sealed holdout raises RangeError before the store is touched. Month by month so memory stays small."""
import time

from src.replay import windows as W
from src.replay.store import aggregate, month_bounds

HOUR = 3600


def _chunks(start, end):
    t = start
    while t < end:
        tm = time.gmtime(t)
        nxt = min(end, month_bounds(tm.tm_year, tm.tm_mon)[1])
        yield t, nxt
        t = nxt


def new_counter():
    """Measured, not assumed: rows the store handed back, and how many of them were inside the sealed window (the store should drop them; this counts any that slip through)."""
    return {"rows_loaded": 0, "rows_read_from_sealed": 0}


def load_hourly(store, start, end, counter=None):
    """{bar_start: (open, close)} for CLOSED 1h bars inside [start, end), built from 1-minute rows. start and end must share the same minute-of-hour offset (both on the hour, or both
    e.g. at :30); bars are aligned to that offset, so an event at 12:30 is measured from the open of the 12:30 minute. The range must not touch the sealed window.
    counter (from new_counter) accumulates rows loaded and sealed rows seen (those are dropped)."""
    off = start % HOUR
    if end % HOUR != off or end <= start:
        raise W.RangeError("start and end must share the same minute-of-hour offset with end after start")
    if W.overlaps_sealed(start, end):
        raise W.RangeError("range overlaps the sealed holdout 2025-10-01 to 2026-09-30; the study never reads it")
    out = {}
    for a, b in _chunks(start - off, end - off):                     # chunks in offset-shifted time, so bars never straddle a chunk edge
        rows = store.minutes(a + off, b + off)
        if counter is not None:
            counter["rows_loaded"] += len(rows)
            counter["rows_read_from_sealed"] += sum(1 for r in rows if W.in_sealed(r[0]))
        shifted = [[r[0] - off] + list(r[1:]) for r in rows if not W.in_sealed(r[0])]
        for bar in aggregate(shifted, "1h", b):
            t = bar[0] + off
            if t >= start and not W.in_sealed(t):
                out[t] = (bar[1], bar[4])
    return out
