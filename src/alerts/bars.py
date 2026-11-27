"""Shared store of closed 1-minute bars (post-holdout only), persisted so a restart keeps its history. One store per process, used by every strategy service."""
import csv
import os


class BarStore:
    def __init__(self, feed, cache_path=None, first_fetch_days=40, from_earliest=False, keep_days=None, floor=0):
        self.feed, self.cache_path = feed, cache_path
        self.first_fetch_days, self.from_earliest, self.keep_days, self.floor = first_fetch_days, from_earliest, keep_days, int(floor)
        self.rows = self._load()
        self._prune()

    def _prune(self):
        """Bound the cache: keep only the last `keep_days` days (the file is rewritten atomically). Skipped when keep_days is None."""
        if not (self.keep_days and self.cache_path and self.rows):
            return
        cut = self.rows[-1][0] - int(self.keep_days * 86400)
        if self.rows[0][0] >= cut - 86400:
            return
        self.rows = [r for r in self.rows if r[0] >= cut]
        tmp = self.cache_path + ".tmp"
        with open(tmp, "w", newline="") as fh:
            csv.writer(fh).writerows(self.rows)
        os.replace(tmp, self.cache_path)

    def earliest(self):
        return max(int(getattr(self.feed, "earliest_ts", 0) or 0), self.floor)

    def _load(self):
        rows = []
        if self.cache_path and os.path.exists(self.cache_path):
            try:
                with open(self.cache_path, newline="") as fh:
                    for r in csv.reader(fh):
                        t = int(r[0])
                        if t >= self.earliest() and (not rows or t > rows[-1][0]):
                            rows.append((t, float(r[1]), float(r[2]), float(r[3]), float(r[4]), float(r[5])))
            except (OSError, ValueError, IndexError):
                rows = []                                    # a corrupt cache is dropped, REWRITTEN empty (no duplicates later) and re-fetched
                try:
                    open(self.cache_path, "w").close()
                except OSError:
                    pass
        return rows

    def _save(self, new):
        if not (self.cache_path and new):
            return
        os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
        with open(self.cache_path, "a", newline="") as fh:
            csv.writer(fh).writerows(new)

    def refresh(self, now):
        if self.rows:
            start = self.rows[-1][0] + 60
        else:
            start = self.earliest() if self.from_earliest else int(now) - 86400 * self.first_fetch_days
        new = self.feed.fetch(start, now=now)
        have = self.rows[-1][0] if self.rows else -1
        added = [r for r in new if r[0] > have and r[0] >= self.earliest()]
        self.rows.extend(added)
        self._save(added)
        return len(added)

    def latest_gap(self, days=2.0):
        """(last_ts_before_gap, first_ts_after_gap) of the MOST RECENT missing 1-minute bar inside the last `days` days of stored bars, or None. A gap means the data
        cannot be trusted for a fresh BUY signal (fail closed); exit checks still run on what is stored (a level hit inside the gap cannot be seen)."""
        if len(self.rows) < 2:
            return None
        cut = self.rows[-1][0] - int(days * 86400)
        for i in range(len(self.rows) - 1, 0, -1):
            if self.rows[i][0] < cut:
                break
            if self.rows[i][0] - self.rows[i - 1][0] != 60:
                return self.rows[i - 1][0], self.rows[i][0]
        return None

    def distinct_days(self):
        return float(len({r[0] // 86400 for r in self.rows}))

    def window(self, days, align=False):
        """The last `days` days of rows (for evaluation); all rows if days is falsy. With align=True the window starts at the first UTC midnight at or after that
        cut, so every poll inside one UTC day evaluates the strategy from the SAME start (a sliding start would re-simulate a different history every minute)."""
        if not days or not self.rows:
            return self.rows
        cut = self.rows[-1][0] - int(days * 86400)
        if align:
            cut = -(-cut // 86400) * 86400                    # ceil to a UTC midnight
        import bisect
        i = bisect.bisect_left([r[0] for r in self.rows], cut)
        return self.rows[i:]
