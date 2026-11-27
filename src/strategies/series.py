"""Incremental access to COMPLETE higher-timeframe bars, built only from HistoryView.resampled().

ClosedBars.update(view) is called once per closed 1-minute bar. It is a few integer operations unless a new
higher-timeframe bucket has just completed, in which case it asks the view for the newly complete bars only.
A bucket [k*sec, (k+1)*sec) is complete when (k+1)*sec <= last_ts + 60 (the same rule as HistoryView.resampled),
so the bar is available on the very bar that closes it, never earlier.
"""
BAR_SECONDS = 60


class ClosedBars:
    def __init__(self, tf_minutes, keep):
        if tf_minutes < 1 or keep < 1:
            raise ValueError("bad ClosedBars parameters")
        self.tf = tf_minutes
        self.sec = tf_minutes * 60
        self.keep = keep
        self.bars = []          # (t_open, o, h, l, c, v), oldest first, complete bars only
        self._seen_end = None   # number of complete buckets known so far, as an absolute bucket index

    def update(self, view):
        """Returns the number of newly appended complete bars (0 on most calls)."""
        end_b = (view.last_ts + BAR_SECONDS) // self.sec   # buckets with index < end_b are complete
        if self._seen_end is None:
            self._seen_end = end_b
            self.bars = list(view.resampled(self.tf, self.keep))
            return len(self.bars)
        if end_b == self._seen_end:
            return 0
        want = min(end_b - self._seen_end, self.keep)
        self._seen_end = end_b
        last_t = self.bars[-1][0] if self.bars else -1
        new = [b for b in view.resampled(self.tf, want) if b[0] > last_t]
        if new:
            self.bars.extend(new)
            if len(self.bars) > self.keep:
                del self.bars[:len(self.bars) - self.keep]
        return len(new)

    def closes(self):
        return [b[4] for b in self.bars]
