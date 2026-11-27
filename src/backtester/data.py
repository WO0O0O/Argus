"""Data layer: Bars container, CSV loaders, data hash, and the read-only HistoryView given to strategies.

Bar convention: bars are labelled by OPEN time (epoch seconds UTC); a bar covers [ts, ts+60) and is only
knowable at ts+60. HistoryView exposes bars 0..n-1 where n-1 is the last CLOSED bar; nothing beyond.
"""
import csv
import hashlib
import struct
import sys
from array import array

BAR_SECONDS = 60


class LookAheadError(Exception):
    """A strategy tried to read data that is not yet closed (negative lag, future index, partial bar)."""


def _le_bytes(arr):
    if sys.byteorder == "big":  # pragma: no cover
        a = array(arr.typecode, arr)
        a.byteswap()
        return a.tobytes()
    return arr.tobytes()


def ts_to_seconds(v):
    """Detect unit by digit count: 16+ = microseconds, 13 = milliseconds, 10 = seconds."""
    n = len(str(abs(int(v))))
    if n >= 16:
        return int(v) // 1_000_000
    if n >= 13:
        return int(v) // 1000
    return int(v)


class Bars:
    """Columnar 1-minute bars. Columns are array.array; ts strictly increasing (epoch seconds, open time)."""

    __slots__ = ("symbol", "ts", "open", "high", "low", "close", "volume", "_hash")

    def __init__(self, symbol, ts, open_, high, low, close, volume):
        self.symbol = symbol
        self.ts = ts if isinstance(ts, array) and ts.typecode == "q" else array("q", ts)
        self.open, self.high, self.low, self.close, self.volume = (
            c if isinstance(c, array) and c.typecode == "d" else array("d", c)
            for c in (open_, high, low, close, volume))
        n = len(self.ts)
        if not (len(self.open) == len(self.high) == len(self.low) == len(self.close) == len(self.volume) == n):
            raise ValueError("column length mismatch")
        ts_ = self.ts
        for i in range(1, n):
            if ts_[i] <= ts_[i - 1]:
                raise ValueError("timestamps must be strictly increasing (row %d)" % i)
        for i in range(n):
            if not (self.high[i] >= self.low[i] > 0 and self.open[i] > 0 and self.close[i] > 0):
                raise ValueError("bad OHLC at row %d" % i)
            # open and close must lie inside [low, high] (post-freeze check; see docs/phase2/design.addendum.md)
            if not (self.low[i] <= self.open[i] <= self.high[i] and self.low[i] <= self.close[i] <= self.high[i]):
                raise ValueError("open/close outside [low, high] at row %d" % i)
        self._hash = None

    def __len__(self):
        return len(self.ts)

    def slice(self, i0, i1):
        return Bars(self.symbol, self.ts[i0:i1], self.open[i0:i1], self.high[i0:i1], self.low[i0:i1],
                    self.close[i0:i1], self.volume[i0:i1])

    def data_hash(self):
        if self._hash is None:
            h = hashlib.sha256()
            h.update(struct.pack("<q", len(self.ts)))
            for col in (self.ts, self.open, self.high, self.low, self.close, self.volume):
                h.update(_le_bytes(col))
            self._hash = h.hexdigest()
        return self._hash

    def gaps(self):
        """List of (prev_ts, next_ts, missing_minutes) where consecutive bars are not 60 s apart."""
        out = []
        ts = self.ts
        for i in range(1, len(ts)):
            d = ts[i] - ts[i - 1]
            if d != BAR_SECONDS:
                out.append((ts[i - 1], ts[i], d // BAR_SECONDS - 1))
        return out

    def index_at_or_after(self, t):
        lo, hi = 0, len(self.ts)
        while lo < hi:
            mid = (lo + hi) // 2
            if self.ts[mid] < t:
                lo = mid + 1
            else:
                hi = mid
        return lo


def load_csv(path, symbol):
    """Load normalised (ts_utc_epoch,open,high,low,close,volume) or the Coinbase layout, by header names."""
    ts, o, h, l, c, v = array("q"), array("d"), array("d"), array("d"), array("d"), array("d")
    with open(path, newline="") as fh:
        rd = csv.reader(fh)
        head = [x.strip().lower() for x in next(rd)]
        ix = {name: head.index(name) for name in ("open", "high", "low", "close", "volume")}
        tcol = head.index("ts_utc_epoch") if "ts_utc_epoch" in head else head.index("ts")
        for r in rd:
            if not r:
                continue
            ts.append(ts_to_seconds(r[tcol]))
            o.append(float(r[ix["open"]]))
            h.append(float(r[ix["high"]]))
            l.append(float(r[ix["low"]]))
            c.append(float(r[ix["close"]]))
            v.append(float(r[ix["volume"]]))
    return Bars(symbol, ts, o, h, l, c, v)


def concat(symbol, parts):
    ts, o, h, l, c, v = array("q"), array("d"), array("d"), array("d"), array("d"), array("d")
    for b in parts:
        ts.extend(b.ts); o.extend(b.open); h.extend(b.high); l.extend(b.low); c.extend(b.close); v.extend(b.volume)
    return Bars(symbol, ts, o, h, l, c, v)


class HistoryView:
    """Read-only window onto bars 0..n-1 (n-1 = last CLOSED bar). The engine advances n; strategies cannot."""

    __slots__ = ("_ts", "_f", "_n")

    def __init__(self, bars):
        s = object.__setattr__
        s(self, "_ts", bars.ts)
        s(self, "_f", {"open": bars.open, "high": bars.high, "low": bars.low, "close": bars.close,
                       "volume": bars.volume})
        s(self, "_n", 0)

    def __setattr__(self, k, v):
        raise AttributeError("HistoryView is read-only")

    def __delattr__(self, k):
        raise AttributeError("HistoryView is read-only")

    @property
    def n(self):
        return self._n

    @property
    def last_ts(self):
        """Open time of the last closed bar."""
        return self._ts[self._n - 1]

    def _idx(self, k):
        if k < 0:
            raise LookAheadError("negative lag %d would read the future" % k)
        if k >= self._n:
            raise IndexError("lag %d exceeds available history (%d bars)" % (k, self._n))
        return self._n - 1 - k

    def ts(self, k=0):
        return self._ts[self._idx(k)]

    def field(self, name, k=0):
        return self._f[name][self._idx(k)]

    def open(self, k=0):
        return self._f["open"][self._idx(k)]

    def high(self, k=0):
        return self._f["high"][self._idx(k)]

    def low(self, k=0):
        return self._f["low"][self._idx(k)]

    def close(self, k=0):
        return self._f["close"][self._idx(k)]

    def volume(self, k=0):
        return self._f["volume"][self._idx(k)]

    def window(self, name, count):
        """Tuple copy of the last `count` values (oldest first), ending at the last closed bar."""
        if count < 1:
            raise LookAheadError("count must be >= 1")
        if count > self._n:
            raise IndexError("window %d exceeds available history (%d bars)" % (count, self._n))
        return tuple(self._f[name][self._n - count:self._n])

    def resampled(self, tf_minutes, count):
        """Last `count` COMPLETE higher-timeframe bars (UTC-aligned), as (t_open, o, h, l, c, v).
        A bucket is complete only if its end time <= close time of the last closed 1m bar."""
        n = self._n
        if n == 0:
            return []
        sec = tf_minutes * 60
        ts = self._ts
        o, hi, lo, c, v = (self._f[x] for x in ("open", "high", "low", "close", "volume"))
        last_close = ts[n - 1] + BAR_SECONDS
        out = []
        i = n - 1
        while i >= 0 and len(out) < count:
            key = ts[i] // sec
            j = i
            while j > 0 and ts[j - 1] // sec == key:
                j -= 1
            if (key + 1) * sec <= last_close:
                out.append((key * sec, o[j], max(hi[j:i + 1]), min(lo[j:i + 1]), c[i], sum(v[j:i + 1])))
            i = j - 1
        out.reverse()
        return out
