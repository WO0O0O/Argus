"""Binance PUBLIC klines for the radar (no key, no account, read-only GET requests). Part of the LIVE side (decision D42): research code must not import this module.

Every function returns plain tuples; a malformed row or an unreachable feed raises FeedError with a fixed message (no URL, no exception text).
"""
import json
import re
import time
import urllib.request

BASE = "https://api.binance.com/api/v3/klines?symbol=%s&interval=%s&limit=%d"
EARLIEST_DAILY_TS = 1502928000          # 2017-08-17T00:00:00Z, the first BTCUSDT daily candle on Binance (the default symbol)
DAY = 86400
SAFE = re.compile(r"^[A-Z0-9]{3,20}$")
SECONDS = {"1m": 60, "15m": 900, "1h": 3600, "1d": 86400}


class FeedError(Exception):
    pass


def _default_open(url):
    return urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "sr-radar"}), timeout=15)


def parse_rows(rows, interval, now):
    """Binance rows -> [(ts, o, h, l, c, v, closed)] in time order; closed False only for the forming candle."""
    sec = SECONDS[interval]
    out = []
    for r in rows:
        try:
            ts = int(r[0]) // 1000
            o, h, l, c, v = (float(r[i]) for i in (1, 2, 3, 4, 5))
        except (TypeError, ValueError, IndexError):
            raise FeedError("malformed kline row")
        if not (h >= l > 0 and l <= o <= h and l <= c <= h):
            raise FeedError("inconsistent OHLC in the feed")
        if interval == "1d" and ts % DAY:
            raise FeedError("daily candle not aligned to a UTC day")
        out.append((ts, o, h, l, c, v, ts + sec <= now))
    for a, b in zip(out, out[1:]):
        if b[0] <= a[0]:
            raise FeedError("feed timestamps are not increasing")
    return out


class BinanceLive:
    def __init__(self, opener=None, clock=time.time, symbol="BTCUSDT", earliest=EARLIEST_DAILY_TS):
        if not SAFE.match(symbol):
            raise ValueError("unsafe feed symbol")
        self._open = opener or _default_open
        self.clock = clock
        self.symbol, self.earliest = symbol, int(earliest)

    def _get(self, url):
        try:
            with self._open(url) as r:
                data = json.load(r)
        except Exception:
            raise FeedError("could not fetch from the public feed")
        if not isinstance(data, list):
            raise FeedError("unexpected feed response")
        return data

    def klines(self, interval, limit):
        now = self.clock()
        return parse_rows(self._get(BASE % (self.symbol, interval, limit)), interval, now)

    def daily_from(self, start_ts):
        """Completed UTC days from start_ts on, paged in blocks of 1000. Returns [(day, o, h, l, c)]."""
        now = self.clock()
        out, t = [], max(int(start_ts), self.earliest)
        for _ in range(12):                                   # at most 12 pages (about 33 years): a hard bound
            rows = parse_rows(self._get(BASE % (self.symbol, "1d", 1000) + "&startTime=%d" % (t * 1000)), "1d", now)
            out.extend((r[0], r[1], r[2], r[3], r[4]) for r in rows if r[6])
            if len(rows) < 1000:
                break
            t = rows[-1][0] + DAY
        return out
