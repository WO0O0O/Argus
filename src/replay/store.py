"""Candle store for the replay (work order 9). Historical 1-minute BTCUSDT bars only, never from the sealed holdout.

Sources, in this order:
  1. local monthly files data/raw/binance/BTCUSDT_1m_YYYY-MM.csv (header ts_utc_epoch,open,high,low,close,volume). A month file is OPENED only if the whole month lies outside the sealed window
     (month end <= SEAL_START or month start >= SEAL_END); the sealed months 2025-10 to 2026-09 are never opened. Rows are filtered again after reading (belt and braces).
  2. for days from SEAL_END on that no local file covers: Binance public klines through src/brief/net.py (same-host https guard, size cap, deadline). The request start is asserted >= SEAL_END before any
     URL is built, rows outside the requested day or inside the sealed window are dropped, and every COMPLETE day is cached under data/replay/ (git-ignored). The forming day is not cached.
Aggregation to 1m/5m/15m/1h/4h/1d is done here, server side, from 1m bars. A bar is returned only when it has CLOSED at or before `end` (no partial candle, nothing after `end`).
Python 3.9 compatible, standard library only.
"""
import calendar
import csv
import json
import os
import threading
import time
from urllib.parse import urlencode

from . import windows as W

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RAW_DIR = os.path.join(ROOT, "data", "raw", "binance")
CACHE_DIR = os.path.join(ROOT, "data", "replay")
HOST = "https://api.binance.com/api/v3/klines"
SYMBOL = "BTCUSDT"
MAX_FETCH_DAYS = 72            # uncached day fetches allowed in one request; windows.MAX_MINUTES (70 days of 1m rows) keeps every allowed span within this budget (a 70-day span touches at most 71 calendar days)
DAY = 86400


def month_bounds(y, m):
    first = calendar.timegm((y, m, 1, 0, 0, 0))
    ny, nm = (y + 1, 1) if m == 12 else (y, m + 1)
    return first, calendar.timegm((ny, nm, 1, 0, 0, 0))


def month_allowed(y, m):
    """A month file may be opened only if the whole month lies outside the sealed window."""
    a, b = month_bounds(y, m)
    return b <= W.SEAL_START or a >= W.SEAL_END


def _row(t, o, h, l, c, v):
    return [t, o, h, l, c, v]


def valid_row(r):
    t, o, h, l, c, v = r
    return t > 0 and l <= o <= h and l <= c <= h and v >= 0 and all(x == x and abs(x) < 1e12 for x in (o, h, l, c, v))


def parse_klines(raw):
    d = json.loads(raw.decode("utf-8"))
    if not isinstance(d, list):
        raise ValueError("unexpected shape")
    out = []
    for r in d[:1100]:
        if not isinstance(r, list) or len(r) < 6:
            continue
        try:
            t = int(r[0]) // 1000
            row = [t] + [float(x) for x in r[1:6]]
        except (TypeError, ValueError):
            continue
        if valid_row(row):
            out.append(row)
    out.sort(key=lambda x: x[0])
    return out


def default_fetcher(url):
    from src.brief import net
    return net.make_fetch(20, tries=1)(url)


def aggregate(rows, tf, end=None):
    """rows: 1m rows [t,o,h,l,c,v] sorted by t. Returns bars [t,o,h,l,c,v] of timeframe tf, aligned to UTC multiples of the tf, only bars whose period has CLOSED by `end` (bar start + tf <= end)."""
    step = W.TF_SECONDS[tf]
    out, cur = [], None
    for r in rows:
        k = r[0] // step * step
        if end is not None and k + step > end:
            break
        if cur is None or cur[0] != k:
            cur = [k, r[1], r[2], r[3], r[4], r[5]]
            out.append(cur)
        else:
            if r[2] > cur[2]:
                cur[2] = r[2]
            if r[3] < cur[3]:
                cur[3] = r[3]
            cur[4] = r[4]
            cur[5] += r[5]
    return out


class ReplayStore:
    def __init__(self, raw_dir=RAW_DIR, cache_dir=CACHE_DIR, fetcher=None, now=time.time):
        self.raw_dir, self.cache_dir, self._fetcher, self._now = raw_dir, cache_dir, fetcher or default_fetcher, now
        self._months = {}          # (y, m) -> rows, small LRU
        self._order = []
        self._lock = threading.Lock()
        self.opened = []           # paths this store opened for reading (tests assert none is a sealed month)
        self.fetch_urls = []       # every URL requested (tests assert none starts inside the sealed window)
        self._today = {}           # day_start -> (at, rows) for the forming day, 30 s

    # ---- local monthly files
    def month_path(self, y, m):
        return os.path.join(self.raw_dir, "BTCUSDT_1m_%04d-%02d.csv" % (y, m))

    def have_month(self, y, m):
        return month_allowed(y, m) and os.path.isfile(self.month_path(y, m))

    def _load_month(self, y, m):
        if not month_allowed(y, m):
            return []
        key = (y, m)
        with self._lock:
            if key in self._months:
                return self._months[key]
        path = self.month_path(y, m)
        rows = []
        if os.path.isfile(path):
            self.opened.append(path)
            with open(path, newline="") as fh:
                rd = csv.reader(fh)
                next(rd, None)
                for p in rd:
                    try:
                        row = [int(p[0]), float(p[1]), float(p[2]), float(p[3]), float(p[4]), float(p[5])]
                    except (ValueError, IndexError):
                        continue
                    if W.in_sealed(row[0]) or not valid_row(row):
                        continue
                    rows.append(row)
        with self._lock:
            self._months[key] = rows
            self._order.append(key)
            while len(self._order) > 4:
                self._months.pop(self._order.pop(0), None)
        return rows

    def _local(self, start, end):
        out = []
        t = start
        seen = set()
        while t < end:
            tm = time.gmtime(t)
            ym = (tm.tm_year, tm.tm_mon)
            if ym not in seen:
                seen.add(ym)
                if self.have_month(*ym):
                    out.extend(r for r in self._load_month(*ym) if start <= r[0] < end)
            t = month_bounds(*ym)[1]
        return out

    # ---- fetched days (from SEAL_END on)
    def day_path(self, day_start):
        return os.path.join(self.cache_dir, "BTCUSDT_1m_%s.csv" % time.strftime("%Y-%m-%d", time.gmtime(day_start)))

    def _fetch_day(self, day_start):
        """1m rows of one UTC day from SEAL_END on. Complete days are cached on disk; the forming day only in memory for 30 s. Raises on a feed failure."""
        if day_start < W.SEAL_END or W.in_sealed(day_start):
            raise W.RangeError("refusing to fetch a day inside or before the sealed window")
        now = self._now()
        complete = day_start + DAY <= now - 120
        path = self.day_path(day_start)
        if complete and os.path.isfile(path):
            rows = []
            self.opened.append(path)
            with open(path, newline="") as fh:
                rd = csv.reader(fh)
                next(rd, None)
                for p in rd:
                    try:
                        row = [int(p[0])] + [float(x) for x in p[1:6]]
                    except (ValueError, IndexError):
                        continue
                    if day_start <= row[0] < day_start + DAY and not W.in_sealed(row[0]) and valid_row(row):
                        rows.append(row)
            return rows
        if not complete:
            hit = self._today.get(day_start)
            if hit and now - hit[0] < 30:
                return hit[1]
        rows, t = [], day_start
        limit_t = min(day_start + DAY, int(now))
        while t < limit_t:
            if t < W.SEAL_END:                                     # the guard: no request may start before the live-data floor
                raise W.RangeError("refusing a request that starts before 2026-10-01")
            q = {"symbol": SYMBOL, "interval": "1m", "limit": 1000, "startTime": t * 1000, "endTime": (day_start + DAY) * 1000 - 1}
            url = HOST + "?" + urlencode(q)
            self.fetch_urls.append(url)
            page = parse_klines(self._fetcher(url))
            page = [r for r in page if day_start <= r[0] < day_start + DAY and r[0] >= W.SEAL_END and r[0] + 60 <= now]
            if not page:
                break
            rows.extend(page)
            nt = page[-1][0] + 60
            if nt <= t:
                break
            t = nt
        seen, uniq = set(), []
        for r in rows:
            if r[0] not in seen:
                seen.add(r[0])
                uniq.append(r)
        if complete and len(uniq) == 1440:                       # cache a day only when all 1440 minutes arrived; a short page is never written permanently
            os.makedirs(self.cache_dir, exist_ok=True)
            tmp = path + ".tmp"
            with open(tmp, "w", newline="") as fh:
                fh.write("ts_utc_epoch,open,high,low,close,volume\n")
                for r in uniq:
                    fh.write("%d,%r,%r,%r,%r,%r\n" % tuple(r))
            os.replace(tmp, path)
        elif not complete:
            self._today[day_start] = (now, uniq)
        return uniq

    def minutes(self, start, end):
        """1m rows with start <= t < end, sorted, never from the sealed window. The caller has validated the range with windows.check_range."""
        if W.overlaps_sealed(start, end):
            raise W.RangeError("range overlaps the sealed holdout")
        rows = self._local(start, min(end, W.SEAL_START)) if start < W.SEAL_START else []
        if end > W.SEAL_END:
            s = max(start, W.SEAL_END)
            have_local = [r for r in self._local(s, end)]
            rows.extend(have_local)
            covered = {r[0] // DAY for r in have_local}
            d = s // DAY * DAY
            fetched = 0
            while d < end:
                if d // DAY not in covered:
                    fetched += 1
                    if fetched > MAX_FETCH_DAYS:
                        raise W.RangeError("too many uncached days in one request")
                    rows.extend(r for r in self._fetch_day(d) if s <= r[0] < end)
                d += DAY
        rows = [r for r in rows if start <= r[0] < end and not W.in_sealed(r[0])]
        rows.sort(key=lambda r: r[0])
        return rows

    def bars(self, start, end, tf):
        """Closed bars of tf with start <= bar start and bar end <= end."""
        step = W.TF_SECONDS[tf]
        first = -(-start // step) * step                 # first bar boundary at or after start
        mins = self.minutes(first, end) if first < end else []
        return aggregate(mins, tf, end)

    # ---- daily history for the channels (internal; allowed months only)
    def daily_path(self, y, m):
        return os.path.join(self.cache_dir, "daily", "BTCUSDT_1d_%04d-%02d.csv" % (y, m))

    def month_daily(self, y, m):
        """Daily rows (day_start, o, h, l, c) of one allowed month, derived from the local 1m file and cached under data/replay/daily/. Empty if the month is not allowed or has no file."""
        if not self.have_month(y, m):
            return []
        p = self.daily_path(y, m)
        if os.path.isfile(p):
            out = []
            self.opened.append(p)
            with open(p, newline="") as fh:
                rd = csv.reader(fh)
                next(rd, None)
                for r in rd:
                    try:
                        out.append((int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])))
                    except (ValueError, IndexError):
                        continue
            return out
        bars = aggregate(self._load_month(y, m), "1d")
        out = [(b[0], b[1], b[2], b[3], b[4]) for b in bars]
        if out:
            os.makedirs(os.path.dirname(p), exist_ok=True)
            tmp = p + ".tmp"
            with open(tmp, "w", newline="") as fh:
                fh.write("day_start,open,high,low,close\n")
                for r in out:
                    fh.write("%d,%r,%r,%r,%r\n" % r)
            os.replace(tmp, p)
        return out

    def dailies_before(self, asof, first_year=2018):
        """Closed daily rows (day_start + 86400 <= asof) from the allowed months at or before the sealed window. Never reads a sealed month; asof beyond SEAL_START is clamped to it."""
        limit = min(asof, W.SEAL_START)
        out = []
        y, m = first_year, 1
        while month_bounds(y, m)[0] < limit:
            out.extend(r for r in self.month_daily(y, m) if r[0] + DAY <= limit)
            y, m = (y + 1, 1) if m == 12 else (y, m + 1)
        return out
