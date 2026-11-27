"""Pressure view for the Chart's lower pane (decision D52): GET /api/pressure?symbol=BTCUSDT&tf=15m. Composes the Binance candles of app/candles.py (CVD is computed in the page from their taker-buy
field), the Coinbase premium series and the Binance USD-M open-interest history and funding rate (src/pressure/sources.py, constant public hosts, net.py guards). Each source fails on its own with
its real (fixed-text) error shown as a warning; the others still answer. Cached 30 s per timeframe; a stuck refresh is declared dead after 180 s (watchdog) so the view cannot hang forever.
LIVE CONTEXT ONLY, untested, never research. Python 3.9 compatible."""
import threading
import time

from app import candles as cd
from src.pressure import logic, sources

SYMBOLS = ("BTCUSDT",)
CACHE_S = 30
WATCHDOG_S = 180
CHANGE_WINDOW_S = 3600
LABEL = ("CONTEXT, UNTESTED: taker-flow cumulative delta (CVD), Coinbase premium (Coinbase BTC-USD against Binance BTCUSDT, so it includes the USDT basis) and Binance futures open interest are "
         "descriptive public data; reading them as institutional pressure is an interpretation, not a tested signal.")


class PressureView:
    def __init__(self, candles, fetch=None, now=time.time):
        self._candles, self._fetch, self._now = candles, fetch, now
        self._lock = threading.Lock()
        self._cache = {}
        self._inflight = {}            # key -> (job id, start time)
        self._jid = 0

    def valid(self, symbol, tf):
        return symbol in SYMBOLS and tf in cd.TFS

    def _one(self, name, fn, warnings):
        try:
            return fn()
        except Exception as e:
            warnings.append({"source": name, "error": "%s: %s" % (type(e).__name__, str(e)[:100])})
            return None

    def _compute(self, symbol, tf, now):
        fetch = self._fetch or sources.default_fetch()
        warnings = []
        code, c = self._candles.get(symbol, tf, cd.DEFAULT_LIMIT)
        if code != 200 or not c.get("ok"):
            warnings.append({"source": "binance candles", "error": (c.get("error") if isinstance(c, dict) else None) or "no candles"})
            return None, warnings
        candles, tfs = c["candles"], cd.TF_SECONDS[tf]
        gran = sources.cb_granularity_for(tfs)
        prem = None
        if gran:
            closes = self._one("coinbase", lambda: sources.coinbase_closes(fetch, gran), warnings)
            if closes is not None:
                series = logic.premium_series(candles, closes, tfs, gran)
                prem = {"series": series, "now": series[-1][1] if series else None, "granularity": gran}
                if not series:
                    warnings.append({"source": "coinbase", "error": "no Coinbase candle matched the loaded Binance bars (the Coinbase feed returns only the newest 300)"})
        oi_rows = self._one("binance futures open interest", lambda: sources.open_interest_hist(fetch, tfs), warnings)
        oi = None
        if oi_rows:
            # the 60-minute change always comes from the 5-minute history, so the readout means the same on every timeframe (a 4h or 1d history would give a 4h or 1d change)
            change_rows = oi_rows if tfs in (60, 300, 900, 3600) else self._one("binance futures open interest (5m, for the 60 minute change)", lambda: sources.open_interest_hist(fetch, 300), warnings)
            oi = {"series": logic.oi_change_series(oi_rows), "value": oi_rows[-1][1], "changeWindowPct": logic.oi_change_over(change_rows, CHANGE_WINDOW_S) if change_rows else None, "windowMinutes": CHANGE_WINDOW_S // 60,
                  "period": sources.OI_PERIODS[tfs]}
        fund = self._one("binance futures funding", lambda: sources.funding(fetch), warnings)
        return {"ok": True, "symbol": symbol, "tf": tf, "premium": prem, "oi": oi, "funding": fund, "warnings": warnings, "fetchedTs": now, "stale": False, "label": LABEL,
                "cvdNote": "CVD is computed in the page from the candles' taker-buy volume, cumulative from the first loaded bar (the zero point is arbitrary)."}, warnings

    def get(self, symbol, tf):
        """Returns (http_code, dict). The caller has validated symbol and tf."""
        now = self._now()
        key = (symbol, tf)
        with self._lock:
            hit = self._cache.get(key)
            if hit and now - hit["at"] < CACHE_S:
                return 200, hit["body"]
            started = self._inflight.get(key)
            busy = started is not None and now - started[1] < WATCHDOG_S          # a refresh older than the watchdog is treated as dead and replaced
            if not busy:
                self._jid += 1
                jid = self._jid
                self._inflight[key] = (jid, now)
        if busy:
            if hit:
                return 200, dict(hit["body"], stale=True, warning="A refresh is still running; showing the previous data.")
            return 200, {"ok": False, "loading": True, "label": LABEL, "message": "Fetching pressure data."}
        body, warns = None, []
        try:
            body, warns = self._compute(symbol, tf, now)
        except Exception as e:
            err = "%s: %s" % (type(e).__name__, str(e)[:100])
            body = None
        else:
            err = ""
        finally:
            with self._lock:
                owner = self._inflight.get(key, (None,))[0] == jid
                if owner:
                    self._inflight.pop(key, None)
        if body is not None and (body["premium"] or body["oi"] or body["funding"]):
            with self._lock:
                cur = self._cache.get(key)
                if owner or cur is None or now > cur["at"]:                  # a late dead job never overwrites newer data
                    if len(self._cache) > 16:
                        self._cache.clear()
                    self._cache[key] = {"at": now, "body": body}
            return 200, body
        if hit:
            return 200, dict(hit["body"], stale=True, warning="The pressure feeds failed; showing data from %d s ago." % int(now - hit["at"]))
        return 200, {"ok": False, "label": LABEL, "error": "No pressure source answered.", "detail": err or "; ".join("%s: %s" % (w["source"], w["error"]) for w in warns)[:300]}
