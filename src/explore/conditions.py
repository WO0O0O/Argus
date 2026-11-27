"""Mechanical entry CONDITIONS for the Phase 5 plan (docs/phase5/search_plan.md), plus the exposure-matched RANDOM gate and the wrapper that applies either.

A condition answers one question at the time an order would fill (`now` = ctx.now): is the declared state true? Time-based conditions (session, weekday, macro
window) depend only on `now` and the fixed event calendar; state-based conditions (volatility, after a large move) depend only on CLOSED bars already seen by
`update()`. Nothing here looks ahead, fits anything or reads returns. `ConditionGated` refuses BUY orders while the condition is closed (like a margin rejection)
and force-closes anything older than 24 hours; sells and closes always pass.

RandomGate is the exposure-matched control: the same entry, but the gate is open on a pseudo-random subset of hours of the same expected share `p` (p is the measured
open fraction of the real condition). If a conditional rule is only "trading less", the random gate does as well.
"""
import bisect
import csv
import hashlib
import os
from collections import deque

from .gated import _Proxy

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
MACRO_HISTORY = os.path.join(ROOT, "config", "macro_history.csv")
H, MIN = 3600, 60


def load_event_times(path=MACRO_HISTORY):
    """Sorted epoch seconds of every NFP, CPI, PPI and scheduled FOMC release in config/macro_history.csv (UTC)."""
    import calendar
    import time as _t
    out = []
    with open(path, newline="") as fh:
        rows = [ln for ln in fh if not ln.startswith("#")]
    for r in csv.DictReader(rows):
        out.append(calendar.timegm(_t.strptime(r["release_utc"], "%Y-%m-%dT%H:%M:%SZ")))
    return sorted(out)


class Cond:
    id = "cond"

    def update(self, ts, o, h, l, c):
        pass

    def open(self, now):
        raise NotImplementedError


class SessionCond(Cond):
    """Entry hour of day (UTC) in [a, b)."""

    def __init__(self, cid, a, b):
        self.id, self.a, self.b = cid, a, b

    def open(self, now):
        return self.a * H <= now % 86400 < self.b * H


class WeekdayCond(Cond):
    """UTC weekday of the fill time in a set (Monday = 0 ... Sunday = 6)."""

    def __init__(self, cid, days):
        self.id, self.days = cid, frozenset(days)

    def open(self, now):
        return (now // 86400 + 3) % 7 in self.days


class MacroWindowCond(Cond):
    """True when some release time e satisfies e + lo <= now < e + hi (seconds). Windows never include e +- 30 minutes of the NFP/CPI/PPI/FOMC release
    unless lo and hi say so: pre = [-3h, -30min), post = [+30min, +3h), later = [+3h, +12h)."""

    def __init__(self, cid, events, lo, hi):
        self.id, self.ev, self.lo, self.hi = cid, events, lo, hi

    def open(self, now):
        i = bisect.bisect_right(self.ev, now - self.lo) - 1
        while i >= 0 and self.ev[i] > now - self.hi:
            if self.ev[i] + self.lo <= now < self.ev[i] + self.hi:
                return True
            i -= 1
        return False


class VolCond(Cond):
    """Volatility state: the high-low range of the last 24 COMPLETE hours divided by the last close, compared with the 33rd (low) or 67th (high) percentile of the same
    statistic over the previous 90 days (sampled each completed hour, strictly past values, needs 500 samples). Recomputed once per completed hour."""

    HIST_H, NEED = 90 * 24, 500

    def __init__(self, cid, mode):
        if mode not in ("low", "high"):
            raise ValueError("mode must be low or high")
        self.id, self.mode = cid, mode
        self._bucket, self._hi, self._lo, self._close = None, None, None, None
        self._hours = deque(maxlen=24)          # (hi, lo) of the last 24 complete hours
        self._hist = deque()                    # chronological values
        self._sorted = []
        self._state = False

    def update(self, ts, o, h, l, c):
        b = ts // H
        if self._bucket is None:
            self._bucket, self._hi, self._lo = b, h, l
        elif b != self._bucket:                 # the hour [bucket*H, (bucket+1)*H) is complete
            self._hours.append((self._hi, self._lo))
            self._bucket, self._hi, self._lo = b, h, l
            if len(self._hours) == 24:
                r = (max(x[0] for x in self._hours) - min(x[1] for x in self._hours)) / c
                n = len(self._sorted)
                if n >= self.NEED:
                    lo_t = self._sorted[int(0.33 * (n - 1))]
                    hi_t = self._sorted[int(round(0.67 * (n - 1)))]
                    self._state = (r <= lo_t) if self.mode == "low" else (r >= hi_t)
                else:
                    self._state = False
                self._hist.append(r)
                bisect.insort(self._sorted, r)
                if len(self._hist) > self.HIST_H:
                    old = self._hist.popleft()
                    del self._sorted[bisect.bisect_left(self._sorted, old)]
        else:
            self._hi, self._lo = max(self._hi, h), min(self._lo, l)

    def open(self, now):
        return self._state


class MoveCond(Cond):
    """After a large move: the return of the last closed bar over `lookback` seconds is <= thr (a fall) or >= thr (a rise)."""

    def __init__(self, cid, lookback, thr, direction):
        if direction not in ("fall", "rise"):
            raise ValueError("direction must be fall or rise")
        self.id, self.lb, self.thr, self.dir = cid, lookback, thr, direction
        self._q = deque()
        self._state = False

    def update(self, ts, o, h, l, c):
        q = self._q
        q.append((ts, c))
        while len(q) > 1 and q[1][0] <= ts - self.lb:
            q.popleft()
        if q[0][0] <= ts - self.lb + MIN:        # the reference close is (about) `lookback` old; otherwise still warming up
            r = c / q[0][1] - 1.0
            self._state = (r <= self.thr) if self.dir == "fall" else (r >= self.thr)
        else:
            self._state = False

    def open(self, now):
        return self._state


class RandomGate(Cond):
    """Exposure-matched control: open in a pseudo-random subset of UTC hours with probability p (deterministic in (salt, hour))."""

    def __init__(self, cid, p, salt):
        if not (0.0 <= p <= 1.0):
            raise ValueError("p must be in [0, 1]")
        self.id, self.p, self.salt = cid, p, salt
        self._h, self._open = None, False

    def open(self, now):
        h = now // H
        if h != self._h:
            self._h = h
            self._open = int(hashlib.sha256(("%s|%d" % (self.salt, h)).encode()).hexdigest()[:8], 16) / 4294967296.0 < self.p
        return self._open


def make_conditions(events):
    """The 16 declared conditions, in a fixed order: id -> Cond (fresh objects each call; state-based ones are stateful)."""
    c = [SessionCond("S_asia", 0, 8), SessionCond("S_london", 8, 12), SessionCond("S_overlap", 12, 17), SessionCond("S_evening", 17, 22),
         MacroWindowCond("M_pre", events, -3 * H, -30 * MIN), MacroWindowCond("M_post", events, 30 * MIN, 3 * H), MacroWindowCond("M_later", events, 3 * H, 12 * H),
         WeekdayCond("D_mon", (0,)), WeekdayCond("D_midweek", (1, 2, 3)), WeekdayCond("D_fri", (4,)), WeekdayCond("D_weekend", (5, 6)),
         VolCond("V_low", "low"), VolCond("V_high", "high"),
         MoveCond("L_fall4h", 4 * H, -0.03, "fall"), MoveCond("L_rise4h", 4 * H, 0.03, "rise"), MoveCond("L_fall24h", 24 * H, -0.05, "fall")]
    return {x.id: x for x in c}


CONDITION_IDS = ("S_asia", "S_london", "S_overlap", "S_evening", "M_pre", "M_post", "M_later", "D_mon", "D_midweek", "D_fri", "D_weekend",
                 "V_low", "V_high", "L_fall4h", "L_rise4h", "L_fall24h")


def measure_both(ts, o, h, l, c, events, start_ts, mask=None):
    """One causal pass over the bars. Returns (fractions_all, total_all, fractions_masked, total_masked): the share of minutes (from start_ts) in which each declared
    condition is open, over ALL minutes and over only the minutes where `mask(now)` is true (the times a base strategy's own built-in rules allow it to enter).
    Uses no returns of any strategy. With no mask the masked pair equals the all-minutes pair."""
    conds = make_conditions(events)
    counts = {k: 0 for k in conds}
    mcounts = {k: 0 for k in conds}
    total = mtotal = 0
    for i in range(len(ts)):
        t = ts[i]
        for x in conds.values():
            x.update(t, o[i], h[i], l[i], c[i])
        if t >= start_ts:
            now = t + MIN                                  # an order decided after this bar fills at the next open
            total += 1
            m = mask is None or mask(now)
            if m:
                mtotal += 1
            for k, x in conds.items():
                if x.open(now):
                    counts[k] += 1
                    if m:
                        mcounts[k] += 1
    return ({k: (counts[k] / total if total else 0.0) for k in conds}, total,
            {k: (mcounts[k] / mtotal if mtotal else 0.0) for k in conds}, mtotal)


def measure_open_fractions(ts, o, h, l, c, events, start_ts):
    """Share of minutes (from start_ts) in which each declared condition is open, computed causally over the bars. Uses no returns of any strategy."""
    fa, ta, _fm, _tm = measure_both(ts, o, h, l, c, events, start_ts)
    return fa, ta


class ConditionGated:
    """Wrap any strategy: BUY orders are refused while `cond` is closed; positions older than `max_hold_h` are force-closed. Same proxy and semantics as Gated."""

    def __init__(self, inner, cond, max_hold_h=24):
        self.inner, self.cond, self.max_hold_s = inner, cond, int(max_hold_h * 3600)
        self._open_since = None
        self.gate_stats = {"bars_open": 0, "bars_closed": 0, "hold_cap_closes": 0}

    @property
    def stats(self):
        s = dict(getattr(self.inner, "stats", None) or {})
        s.update(self.gate_stats)
        return s

    @property
    def campaigns(self):
        return getattr(self.inner, "campaigns", None)

    def on_bar(self, view, ctx):
        self.cond.update(view.last_ts, view.open(0), view.high(0), view.low(0), view.close(0))
        ok = self.cond.open(ctx.now)
        self.gate_stats["bars_open" if ok else "bars_closed"] += 1
        pos = ctx.positions()
        if pos:
            if self._open_since is None:
                self._open_since = ctx.now
            elif ctx.now - self._open_since >= self.max_hold_s:
                ctx.close()
                self.gate_stats["hold_cap_closes"] += 1
        else:
            self._open_since = None
        self.inner.on_bar(view, _Proxy(ctx, ok))
