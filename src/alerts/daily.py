"""DAILY closing prices for live indicator state ONLY (decision D29). This is the one narrow path by which the alert layer reads prices that lie inside the
sealed holdout window (2025-10-01 to 2026-09-30).

Exact boundary:
  - only the DAILY close (one number per completed UTC day, interval fixed to 1d in the URL; there is no interval parameter), never intraday bars;
  - used for exactly two things: seeding the regime trackers RG1-RG5 (so a live regime-gated strategy knows today's regime) and the daily briefing's context lines;
  - stored only in data/alerts/daily_closes.csv, never in data/raw, data/phase*, data/ledger or any research directory;
  - no strategy metric (no performance, no backtest) is ever computed from it. HONEST CORRECTION (D29): indicator values ARE derived from sealed-period prices:
    RG1 to RG4 are computed across the sealed closes (moving averages, EMA, MACD, volatility), RG5 is a 90-day return, and the briefing prints a 7-day change. So the
    published regime flags come from sealed-period prices. Nothing in this module imports the engine, the holdout accessors or the research loaders
    (the research loaders keep refusing the sealed range; tests prove both). The owner approved this on 2026-11-14 (docs/DECISIONS.md D29 and D40).
  - `daily_seed: false` in config/alerts_config.json turns it off AND deletes the cached closes (the loop does this at start).
Intraday bars (src/alerts/feed.py) still start only after the sealed window ends.
"""
import csv
import json
import os
import time
import urllib.request

URL = "https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval=1d&startTime=%d&limit=1000"
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_CACHE = os.path.join(ROOT, "data", "alerts", "daily_closes.csv")
LOOKBACK_DAYS = 260                  # RG4 needs about 230 closes; 30 days of margin. No more sealed-period history than that is fetched (D29)


class DailyError(Exception):
    pass


def parse(rows, now):
    """Binance 1d rows -> [(day_start_ts, close)] for COMPLETED UTC days only."""
    out = []
    for r in rows:
        try:
            t, c = int(r[0]) // 1000, float(r[4])
        except (TypeError, ValueError, IndexError):
            raise DailyError("malformed daily row")
        if not c > 0:
            raise DailyError("bad daily close")
        if t % 86400 != 0:
            raise DailyError("daily bar not aligned to a UTC day")
        if t + 86400 > now:
            continue
        out.append((t, c))
    for a, b in zip(out, out[1:]):
        if b[0] <= a[0]:
            raise DailyError("daily timestamps are not increasing")
        if b[0] - a[0] != 86400:
            raise DailyError("gap in the daily closes (a day is missing); failing closed")
    return out


class DailyCloses:
    def __init__(self, cache_path=DEFAULT_CACHE, opener=None):
        self.cache_path = cache_path
        self._open = opener or (lambda url: urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "trade-app"}), timeout=15))
        self.rows = self._load()

    def _load(self):
        rows = []
        try:
            with open(self.cache_path, newline="") as fh:
                for r in csv.reader(fh):
                    t, c = int(r[0]), float(r[1])
                    if rows and t - rows[-1][0] != 86400:
                        raise ValueError("gap or disorder in the cached daily closes")      # treated as a corrupt cache: rewritten empty and refetched
                    rows.append((t, c))
        except (OSError, ValueError, IndexError):
            if os.path.exists(self.cache_path):
                try:
                    open(self.cache_path, "w").close()               # corrupt cache: rewritten empty, refetched
                except OSError:
                    pass
            rows = []
        if rows and rows[0][0] < rows[-1][0] - LOOKBACK_DAYS * 86400:       # an older, longer cache is trimmed: no more sealed-period history is kept than is needed
            rows = [r for r in rows if r[0] >= rows[-1][0] - LOOKBACK_DAYS * 86400]
            try:
                tmp = self.cache_path + ".tmp"
                with open(tmp, "w", newline="") as fh:
                    csv.writer(fh).writerows(rows)
                os.replace(tmp, self.cache_path)
            except OSError:
                pass
        return rows

    def refresh(self, now=None):
        now = time.time() if now is None else now
        start = (self.rows[-1][0] + 86400) if self.rows else (int(now) // 86400 * 86400 - LOOKBACK_DAYS * 86400)
        if start + 86400 > now:
            return 0
        try:
            with self._open(URL % (start * 1000)) as r:
                data = json.load(r)
        except Exception:
            raise DailyError("could not fetch daily closes from the public feed")
        if not isinstance(data, list):
            raise DailyError("unexpected daily response")
        new = [x for x in parse(data, now) if not self.rows or x[0] > self.rows[-1][0]]
        if new and self.rows and new[0][0] - self.rows[-1][0] != 86400:
            raise DailyError("gap between the cached and the fetched daily closes; failing closed")
        if new:
            os.makedirs(os.path.dirname(self.cache_path), exist_ok=True)
            with open(self.cache_path, "a", newline="") as fh:
                csv.writer(fh).writerows(new)
            self.rows.extend(new)
        return len(new)

    def closes(self):
        return [c for _, c in self.rows]

    def closes_before(self, day_ts):
        """Closes of completed days strictly before the UTC day starting at day_ts (what a tracker must be seeded with before a bar of that day)."""
        return [c for t, c in self.rows if t < day_ts]


def seed_regime_state(strategy, closes):
    """Push historic daily closes into a strategy's RegimeTracker (attribute `_rt`, as in DanStrat2 and Gated) BEFORE it sees its first bar. Returns how many
    closes were pushed (0 if the strategy has no tracker). Duck-typed and read-only for the research code."""
    rt = getattr(strategy, "_rt", None)
    if rt is None or not hasattr(rt, "push"):
        return 0
    for c in closes:
        rt.push(c)
    return len(closes)
