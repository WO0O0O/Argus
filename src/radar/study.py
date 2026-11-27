"""EXPLORATORY, DESCRIPTIVE study on DEVELOPMENT DATA ONLY (before 2025-10-01): after price touches the edge of a channel, how often and how far does it reverse,
by score tier, compared with matched RANDOM levels. No strategy, no equity curve, no costs, no ledger trial, no holdout.

Data guard (tested): only data/raw/binance/BTCUSDT_1m_YYYY-MM.csv files with YYYY-MM <= 2025-09 are ever opened (chosen by FILE NAME, later months are never opened), and every
row at or after CUTOFF_TS (2025-10-01 00:00 UTC, the sealed holdout start in docs/phase2/holdout.json) is dropped as well. This module never imports the ledger, the backtester,
the engine, or the live cache (src/radar/cache.py, live.py): see tests/radar/test_separation.py.

Method (fixed before looking at any outcome):
  1. Daily candles are built from the 1-minute bars (a day with any bars is kept: an exchange outage leaves a short or empty day; nothing is filled in).
  2. For every UTC day, the channel set is the one a trader could know at 00:00 UTC (higher-timeframe candles only after they closed), scored by src/radar/score.py.
  3. Touch events are produced by the same ChannelWatch class the live radar uses (1-minute bar ranges, 2 hour debounce), TOUCH only (INSIDE is not an event here).
  4. Outcome = signed forward move from the CLOSE of the touch bar to the close h minutes later, h in {15, 60, 240}, in the bounce direction
     (long for support touched from above, short for resistance touched from below), in basis points. No costs. A window with a data gap is skipped.
  5. Matched random levels: for every real channel and day, K=3 controls with the SAME width and tier, placed at a random multiple (0.5 to 1.5) of the real channel's distance from the
     previous daily close, on a random side. They use the same watch class and outcome code. A control is placed once (seeded, deterministic), when its real channel first appears, and then persists with it, so zone state and debounce have the same lifecycle.
  6. Excess = mean(real) - mean(control), and the difference in the share of events with a positive signed move. 95% intervals: block bootstrap over calendar weeks
     (events within a week are not independent), 1000 resamples, seeded.
Everything is descriptive. A positive excess here is a question for a pre-registered test, never a result.
"""
import csv
import os
import random
import re
from array import array
from bisect import bisect_left

from . import candles as cd
from . import channels as chn
from . import score as sc
from . import touch as tc

CUTOFF_TS = 1759276800                      # 2025-10-01T00:00:00Z, the sealed holdout start (read-only constant; docs/phase2/holdout.json)
LAST_MONTH = (2025, 9)
FIRST_MONTH = (2018, 1)
_FILE_RE = re.compile(r"^BTCUSDT_1m_(\d{4})-(\d{2})\.csv$")
HORIZONS = (15, 60, 240)
K_CONTROLS = 3
SEED = 20261122
BOOT = 1000
DAY = 86400


def dev_file_names(directory):
    """File names for the development months, chosen by name only. Later months are never opened."""
    out = []
    for name in sorted(os.listdir(directory)):
        m = _FILE_RE.match(name)
        if m and FIRST_MONTH <= (int(m.group(1)), int(m.group(2))) <= LAST_MONTH:
            out.append(name)
    return out


def load_dev(directory):
    """Returns (daily rows, minute arrays dict). Rows at or after CUTOFF_TS are dropped even if a file contained them."""
    ts, lo, hi, cl = array("q"), array("d"), array("d"), array("d")
    days = {}
    for name in dev_file_names(directory):
        with open(os.path.join(directory, name), newline="") as fh:
            rd = csv.reader(fh)
            next(rd)
            for r in rd:
                t = int(r[0])
                if t >= CUTOFF_TS:
                    continue
                o, h, l, c = float(r[1]), float(r[2]), float(r[3]), float(r[4])
                ts.append(t)
                lo.append(l)
                hi.append(h)
                cl.append(c)
                d = t // DAY * DAY
                x = days.get(d)
                if x is None:
                    days[d] = [o, h, l, c]
                else:
                    if h > x[1]:
                        x[1] = h
                    if l < x[2]:
                        x[2] = l
                    x[3] = c
    daily = [(d, v[0], v[1], v[2], v[3]) for d, v in sorted(days.items())]
    return daily, {"ts": ts, "lo": lo, "hi": hi, "cl": cl}


# ---------------------------------------------------------------- statistics
class Cell:
    """Per calendar-week sums for one (group, horizon): real and control."""
    __slots__ = ("w",)

    def __init__(self):
        self.w = {}

    def add(self, week, is_real, x):
        a = self.w.setdefault(week, [0.0, 0, 0, 0.0, 0, 0])      # real sum, n, positive; control sum, n, positive
        i = 0 if is_real else 3
        a[i] += x
        a[i + 1] += 1
        if x > 0:
            a[i + 2] += 1


def _stats(rs, rn, rp, cs, cn, cp):
    if rn == 0 or cn == 0:
        return None
    return {"real_mean_bps": rs / rn, "ctrl_mean_bps": cs / cn, "excess_bps": rs / rn - cs / cn,
            "real_pos": rp / rn, "ctrl_pos": cp / cn, "excess_pos": rp / rn - cp / cn}


def summarise(cells, boot=BOOT, seed=SEED):
    """cells: {(group, h): Cell}. Returns {key: result dict} with counts, means, shares and bootstrap 95% intervals (weeks as blocks)."""
    rng = random.Random(seed)
    weeks = sorted({w for c in cells.values() for w in c.w})
    W = len(weeks)
    index = {w: i for i, w in enumerate(weeks)}
    arrays = {}
    for k, c in cells.items():
        a = [[0.0] * W for _ in range(6)]
        for w, v in c.w.items():
            for j in range(6):
                a[j][index[w]] = v[j]
        arrays[k] = a
    mults = []
    for _ in range(boot):
        m = [0] * W
        for _ in range(W):
            m[rng.randrange(W)] += 1
        mults.append(m)
    out = {}
    for k, a in arrays.items():
        tot = [sum(x) for x in a]
        res = {"n_real": int(tot[1]), "n_ctrl": int(tot[4]), "weeks_with_real": sum(1 for x in a[1] if x)}
        base = _stats(*tot)
        res["stats"] = base
        if base is not None:
            ex, ep = [], []
            for m in mults:
                s = [sum(mi * xi for mi, xi in zip(m, arr) if mi) for arr in a]
                st = _stats(*s)
                if st is not None:
                    ex.append(st["excess_bps"])
                    ep.append(st["excess_pos"])
            ex.sort()
            ep.sort()
            if len(ex) >= max(20, boot // 2):
                lo_i, hi_i = int(0.025 * len(ex)), int(0.975 * len(ex)) - 1
                res["excess_bps_ci95"] = [ex[lo_i], ex[hi_i]]
                res["excess_pos_ci95"] = [ep[lo_i], ep[hi_i]]
        out[k] = res
    return out


# ---------------------------------------------------------------- the study
def _groups(tier, tf, direction, non_asia):
    g = [("all", "all", "all"), ("tier", tier, "all"), ("tf", tf, "all"), ("side", "support" if direction == "long" else "resistance", "all")]
    if non_asia:
        g += [("all", "all", "non_asia"), ("tier", tier, "non_asia")]
    return g


def run_study(daily, mins, horizons=HORIZONS, k_controls=K_CONTROLS, seed=SEED, boot=BOOT, asia=tc.DEFAULT_ASIA, debounce_s=tc.DEFAULT_DEBOUNCE_S, max_days=None, progress=None):
    ts, lo, hi, cl = mins["ts"], mins["lo"], mins["hi"], mins["cl"]
    series = chn.analyse_all(daily)
    cells = {}
    real_watch = {}
    ctrl_watch = {}
    prev_close = {daily[i][0]: daily[i - 1][4] for i in range(1, len(daily))}
    n_events = {"real": 0, "ctrl": 0, "skipped_no_forward": 0}
    days_used = 0
    for di, (d0, *_rest) in enumerate(daily):
        if max_days is not None and di >= max_days:
            break
        p0 = prev_close.get(d0)
        i0, i1 = bisect_left(ts, d0), bisect_left(ts, d0 + DAY)
        if p0 is None or i1 - i0 < 2:
            continue
        real = sc.score_channels(chn.channels_at(series, d0))
        if not real:
            continue
        days_used += 1
        dmin, dmax = min(lo[i0:i1]), max(hi[i0:i1])
        rng = random.Random("%d:%d" % (seed, d0))
        # watches (zone state and debounce) persist across days for real channels AND for their controls
        keep = {}
        items = []                                          # (is_real, scored channel, watch)
        for s in real:
            k = tc.key_of(s)
            w = real_watch.get(k) or tc.ChannelWatch(s.top, s.bottom)
            keep[k] = w
            items.append((True, s, w))
        real_watch = keep
        ctrl_keep = {}
        for s in real:
            k = tc.key_of(s)
            mid, width = (s.top + s.bottom) / 2.0, s.top - s.bottom
            dist = abs(mid / p0 - 1.0)
            for j in range(k_controls):
                e = ctrl_watch.get((k, j))
                if e is None:                               # placed once, when its real channel first appears; then it persists exactly like the real one
                    sign = 1.0 if rng.random() < 0.5 else -1.0
                    cm = p0 * (1.0 + sign * dist * rng.uniform(0.5, 1.5))
                    if cm - width / 2.0 <= 0:
                        continue
                    e = (cm + width / 2.0, cm - width / 2.0, tc.ChannelWatch(cm + width / 2.0, cm - width / 2.0))
                ctrl_keep[(k, j)] = e
                items.append((False, s._replace(top=e[0], bottom=e[1]), e[2]))
        ctrl_watch = ctrl_keep
        week = d0 // DAY // 7
        for is_real, s, w in items:
            top, bottom = s.top, s.bottom
            if dmin > top:                                   # the whole day is above: constant zone, no event possible
                w.state = tc.ABOVE
                continue
            if dmax < bottom:
                w.state = tc.BELOW
                continue
            state = w.state
            for j in range(i0, i1):
                z = tc.ABOVE if lo[j] > top else (tc.BELOW if hi[j] < bottom else tc.IN)
                if z == state:
                    continue
                r = w.feed(ts[j], lo[j], hi[j], cl[j], debounce_s)         # same state machine as the live radar
                state = w.state
                if r is None or r[0] != "TOUCH":
                    continue
                direction = r[1]
                non_asia = not tc.in_asia(ts[j], asia)
                for h in horizons:
                    jf = j + h
                    if jf >= len(ts) or ts[jf] != ts[j] + 60 * h:
                        n_events["skipped_no_forward"] += 1
                        continue
                    move = (cl[jf] / cl[j] - 1.0) * 1e4
                    if direction == "short":
                        move = -move
                    for g in _groups(s.tier, s.tf, direction, non_asia):
                        cells.setdefault((g, h), Cell()).add(week, is_real, move)
                n_events["real" if is_real else "ctrl"] += 1
        if progress and di % 500 == 0:
            progress(di, len(daily))
    result = summarise(cells, boot=boot, seed=seed)
    return {"events": n_events, "days_used": days_used, "cells": result}
