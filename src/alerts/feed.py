"""Closed 1-minute BTC bars from a public source (Binance klines, no key). Never reads a bar inside the sealed holdout window.

The earliest usable bar is the END of the holdout window (docs/phase2/holdout.json: start + rows_in_current_data minutes, read only). Bars before it are
refused: live warm-up uses only post-holdout data, so regime rules stay undefined until enough post-holdout days exist and gated alerts wait.
"""
import json
import os
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HOLDOUT_JSON = os.path.join(ROOT, "docs", "phase2", "holdout.json")
URL = "https://api.binance.com/api/v3/klines?symbol=BTCUSDT&interval=1m&startTime=%d&limit=%d"
HARD_FLOOR_TS = 1790812800          # 2026-10-01T00:00:00Z: the first second after the sealed holdout window. NOTHING lowers this: not an argument, not holdout.json.


class FeedError(Exception):
    pass


def holdout_end_ts(path=HOLDOUT_JSON):
    """First second after the sealed window (read-only look at the pin file), never below HARD_FLOOR_TS (a pin file that says an earlier end cannot lower the floor)."""
    try:
        with open(path) as fh:
            d = json.load(fh)
        end = int(d["holdout_start_epoch"]) + int(d.get("rows_in_current_data", 525600)) * 60
    except (OSError, ValueError, KeyError, TypeError):
        raise FeedError("cannot read the holdout pin; refusing to fetch any bars")
    return max(end, HARD_FLOOR_TS)


def parse_klines(rows, now=None, earliest_ts=0):
    """Rows from the Binance klines endpoint -> [(ts_s, o, h, l, c, v)] of CLOSED bars at or after earliest_ts. Malformed rows raise FeedError."""
    now = time.time() if now is None else now
    out = []
    for r in rows:
        try:
            ts = int(r[0]) // 1000
            o, h, l, c, v = (float(r[i]) for i in (1, 2, 3, 4, 5))
        except (TypeError, ValueError, IndexError):
            raise FeedError("malformed kline row")
        if ts + 60 > now:                     # still forming
            continue
        if ts < earliest_ts:
            continue
        if not (h >= l > 0 and l <= o <= h and l <= c <= h):
            raise FeedError("inconsistent OHLC in the feed")
        out.append((ts, o, h, l, c, v))
    for a, b in zip(out, out[1:]):
        if b[0] <= a[0]:
            raise FeedError("feed timestamps are not increasing")
    return out


class BinanceKlines:
    """Public, unauthenticated, read-only. fetch(start_ts) pages forward in blocks of 1000 bars."""

    def __init__(self, earliest_ts=None, opener=None):
        self.earliest_ts = max(HARD_FLOOR_TS, holdout_end_ts() if earliest_ts is None else int(earliest_ts))     # an argument can only RAISE the floor
        self._open = opener or (lambda url: urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "trade-app"}), timeout=15))

    def fetch(self, start_ts, max_bars=120000, now=None):
        start_ts = max(int(start_ts), self.earliest_ts, HARD_FLOOR_TS)
        bars, t = [], start_ts
        while len(bars) < max_bars:
            try:
                with self._open(URL % (t * 1000, 1000)) as r:
                    rows = json.load(r)
            except (OSError, ValueError):
                raise FeedError("could not fetch bars from the public feed")
            if not isinstance(rows, list):
                raise FeedError("unexpected feed response")
            got = parse_klines(rows, now, max(self.earliest_ts, HARD_FLOOR_TS))
            bars.extend(got)
            if len(rows) < 1000 or not rows:
                break
            t = int(rows[-1][0]) // 1000 + 60
        return bars
