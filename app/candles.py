"""Candle feed for the Chart tab (decision D46). The ONE outbound network call the app makes: Binance public klines, GET, HTTPS, fixed host, through src/brief/net.py
(same-host https redirect guard, 4 MB size cap, total deadline). LIVE DISPLAY ONLY: nothing here feeds research, a backtest or the ledger. Symbol and timeframe come from fixed whitelists
(no value from a request is ever put in a URL unchecked), the limit is bounded, results are cached 30 s in memory. Tests inject a fake fetcher; no network in tests. Python 3.9 compatible.
"""
import json
import math
import threading
import time
from urllib.parse import urlencode

from src.brief import net

HOST = "https://api.binance.com/api/v3/klines"
SYMBOLS = ("BTCUSDT", "PAXGUSDT")            # must equal app.channels.SYMBOLS keys (tested)
TFS = {"1m": "1m", "5m": "5m", "15m": "15m", "1h": "1h", "4h": "4h", "1d": "1d"}
TF_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
DEFAULT_LIMIT, MAX_LIMIT = 500, 1000
CACHE_S = 30
FAIL_CACHE_S = 10          # after a feed failure the same request is not retried for 10 s (a dead feed is not hit on every page poll)
MAX_KEYS = 64
FLOOR_TS = 1790812800          # 2026-10-01T00:00:00Z, equals src.reach.model.FLOOR_TS (tested)
TOTAL_DEADLINE_S = 15
NOTE = "Live display from Binance spot (not Vantage prices). Not a strategy metric and not research output."


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def parse_klines(raw, tf, now):
    """Raw Binance JSON bytes -> [[t_sec, o, h, l, c, volume], ...], validated; the candle still forming is kept and flagged by the caller."""
    d = json.loads(raw.decode("utf-8"))
    if not isinstance(d, list):
        raise ValueError("unexpected shape")
    out = []
    for r in d[:MAX_LIMIT + 5]:
        if not isinstance(r, list) or len(r) < 6:
            continue
        t, o, h, lo, c, v = (_num(x) for x in r[:6])
        if None in (t, o, h, lo, c, v) or not (lo <= o <= h and lo <= c <= h) or v < 0 or t <= 0:
            continue
        tb = _num(r[9]) if len(r) > 9 else None                      # field 9: taker buy base asset volume (used for the CVD in the pressure pane); only kept when it is plausible
        out.append([int(t // 1000), o, h, lo, c, v] + ([tb] if tb is not None and 0 <= tb <= v * 1.000001 else []))
    out.sort(key=lambda x: x[0])
    return out


def default_fetcher(url):
    return net.make_fetch(TOTAL_DEADLINE_S, tries=1)(url)


class CandlesView:
    def __init__(self, fetch=None, now=time.time):
        self._fetch = fetch or default_fetcher
        self._now = now
        self._cache = {}
        self._failed = {}
        self._lock = threading.Lock()

    def valid(self, symbol, tf, limit):
        return symbol in SYMBOLS and tf in TFS and isinstance(limit, int) and 1 <= limit <= MAX_LIMIT

    def _failure(self, hit, symbol, tf, now):
        if hit:                                      # serve the last good answer, clearly flagged, rather than a blank chart
            return 200, dict(hit["body"], cached=True, stale=True, warning="The candle feed failed; showing the last good data from %d s ago." % int(now - hit["at"]))
        return 502, {"ok": False, "symbol": symbol, "tf": tf, "error": "The candle feed (Binance public klines) is unreachable or returned bad data.", "note": NOTE}

    def get(self, symbol, tf, limit=DEFAULT_LIMIT, since=None):
        """Returns (http_code, dict). The caller has already validated the three values with valid()."""
        if since is not None:                              # an explicit start (used by the reach model): never earlier than the 2026-10-01 live-data floor, rounded down to the hour
            since = max(int(since), FLOOR_TS) // 3600 * 3600
        key = (symbol, tf, limit, since)
        now = self._now()
        with self._lock:
            hit = self._cache.get(key)
        if hit and now - hit["at"] < CACHE_S:
            return 200, dict(hit["body"], cached=True)
        failed_at = self._failed.get(key)
        if failed_at is not None and now - failed_at < FAIL_CACHE_S:
            return self._failure(hit, symbol, tf, now)
        q = {"symbol": symbol, "interval": TFS[tf], "limit": limit}
        if since is not None:
            q["startTime"] = since * 1000
        url = HOST + "?" + urlencode(q)
        try:
            rows = parse_klines(self._fetch(url), tf, now)
            if since is not None:
                rows = [r for r in rows if r[0] >= FLOOR_TS]       # belt and braces: nothing before the floor is ever returned to the reach model
            if not rows:
                raise ValueError("no rows")
        except Exception:
            with self._lock:
                self._failed[key] = now
                if len(self._failed) > MAX_KEYS:
                    self._failed.pop(min(self._failed, key=self._failed.get))
            return self._failure(hit, symbol, tf, now)
        body = {"ok": True, "symbol": symbol, "tf": tf, "tfSeconds": TF_SECONDS[tf], "candles": rows, "fetchedTs": now, "cached": False, "stale": False, "note": NOTE}
        with self._lock:
            self._cache[key] = {"at": now, "body": body}
            self._failed.pop(key, None)
            while len(self._cache) > MAX_KEYS:                # evict the oldest entry, so the stale fallback of the others survives
                self._cache.pop(min(self._cache, key=lambda k: self._cache[k]["at"]))
        return 200, body
