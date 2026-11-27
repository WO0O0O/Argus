"""Multi-timeframe SR tiers for v1c (docs/phase3/preregistration_v2.md C1, C2). Tier 1 = 1h, 2 = 1d, 3 = 1w (Monday-aligned).

Only COMPLETE bars from HistoryView.resampled() (via ClosedBars) are used. A tier whose indicator is not valid yet has channels
None: it is NEVER forward-filled from another tier or from an earlier state. (A channel list is simply recomputed when a new bar of
its timeframe completes and otherwise stays the state of the last complete bar, which is the correct, current state.)
"""
from .series import ClosedBars
from . import sr as srmod

TIER_SECONDS = {1: 3600, 2: 86400, 3: 604800}
DAILY_KEEP = 3200          # about 8.7 years of daily bars: enough for 420 weeks


def default_chan_fn(tier, bars):
    return srmod.channels_from_bars(bars)


class TierState:
    def __init__(self, chan_fn=None):
        self._chan = chan_fn or default_chan_fn
        self._h = ClosedBars(60, srmod.SR_WINDOW)
        self._d = ClosedBars(1440, DAILY_KEEP)
        self.weeks = []                   # complete Monday-aligned weekly bars (t_open, o, h, l, c, v)
        self._wk = None                   # [week_index, o, h, l, c, v, days]
        self.weeks_dropped = 0
        self.channels = {1: None, 2: None, 3: None}
        self.first_avail = {1: None, 2: None, 3: None}

    # last COMPLETE bar of a tier's timeframe: (t_open, close) or None
    def last_bar(self, tier):
        src = {1: self._h.bars, 2: self._d.bars, 3: self.weeks}[tier]
        return (src[-1][0], src[-1][4]) if src else None

    def last_bar_for_check(self, ref_tier):
        """Abandon check bar (v2.1): anchor tier 2 and 3 -> the last complete 1h bar (tier 1 uses the 1m close)."""
        return self.last_bar(1) if ref_tier > 1 else None

    def update(self, view):
        nh, nd = self._h.update(view), self._d.update(view)
        nw = self.feed_daily(self._d.bars[-nd:]) if nd else 0
        if nh:
            self.channels[1] = self._chan(1, self._h.bars)
        if nd:
            self.channels[2] = self._chan(2, self._d.bars)
        if nw:
            self.channels[3] = self._chan(3, self.weeks)
        now = view.last_ts + 60
        for t in (1, 2, 3):
            if self.channels[t] is not None and self.first_avail[t] is None:
                self.first_avail[t] = now
        return nh, nd, nw

    def feed_daily(self, bars):
        """Append complete daily bars (oldest first); returns the number of weekly bars completed."""
        done = 0
        for b in bars:
            day = b[0] // 86400
            wk = (day + 3) // 7                       # Monday-aligned week index (day 0 is a Thursday)
            if self._wk is None or self._wk[0] != wk:
                if self._wk is not None:
                    self.weeks_dropped += 1           # a week that never reached its Sunday bar with all 7 days
                self._wk = [wk, b[1], b[2], b[3], b[4], b[5], 1, day]
            else:
                w = self._wk
                if day != w[7] + 1:                   # a missing day: the week can no longer be complete
                    w[6] = -99
                w[2], w[3], w[4], w[5], w[7] = max(w[2], b[2]), min(w[3], b[3]), b[4], w[5] + b[5], day
                w[6] += 1
            if (day + 3) % 7 == 6:                    # Sunday: the week is over
                w = self._wk
                if w is not None and w[6] == 7 and w[0] == wk:
                    self.weeks.append((wk * 7 * 86400 - 3 * 86400, w[1], w[2], w[3], w[4], w[5]))
                    del self.weeks[:-srmod.SR_WINDOW]
                    done += 1
                else:
                    self.weeks_dropped += 1
                self._wk = None
        return done


def best_support(price, chans, prox):
    """chans: {tier: channels or None}. Returns (tier, top, bottom, strength) of the support channel (C2) or None."""
    for tier in (3, 2, 1):
        cs = chans.get(tier)
        if not cs:
            continue
        best = None
        for top, bot, st in cs:
            if bot <= price <= top * (1.0 + prox) and (best is None or (st, bot) > (best[3], best[2])):
                best = (tier, top, bot, st)
        if best is not None:
            return best
    return None


def reachable(price, chans, reach):
    """True if some available channel has bottom <= price and top >= price * (1 - reach) (C6.4)."""
    floor = price * (1.0 - reach)
    for cs in chans.values():
        if cs:
            for top, bot, _ in cs:
                if bot <= price and top >= floor:
                    return True
    return False
