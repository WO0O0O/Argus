"""GEX view for the Chart tab (decision D49): GET /api/gex?symbol=BTC[&days=all|30]. The raw Deribit summary is fetched at most once per 5 minutes (a 10 s negative cache after a failure);
both expiry filters are computed from the same cached rows. The lock is NOT held during the network call (one request fetches, the others are served the cached data: single flight).
A failed refresh serves the last good result with stale=true; data older than 60 minutes is EXPIRED: no levels are returned. LIVE CONTEXT ONLY, untested, never research. Python 3.9 compatible."""
import threading
import time

from src.gex import deribit, model

SYMBOLS = ("BTC",)
DAYS = {"all": None, "30": 30}
CACHE_S = 300
FAIL_CACHE_S = 10
WATCHDOG_S = 180                # a refresh thread that never returns (net.py caps each socket operation, not the whole request) is declared dead after this long
MAX_AGE_S = 3600
LABEL = "CONTEXT, UNTESTED: gamma exposure estimated from Deribit public options data under an assumed dealer sign. Not a signal, not research output."


class GexView:
    def __init__(self, fetch=None, now=time.time):
        self._fetch, self._now = fetch, now
        self._lock = threading.Lock()
        self._raw = None            # {"at": ts, "spot": .., "asof": .., "rows": [...]}
        self._failed_at = None
        self._inflight = None          # (job id, start time) of the running refresh (a watchdog: one older than WATCHDOG_S is treated as dead and replaced)
        self._jid = 0                  # monotonic job id

    def valid(self, symbol, days):
        return symbol in SYMBOLS and days in DAYS

    def _refresh(self, now):
        """Returns (raw, fresh). Only one thread fetches; the lock is released during the network call."""
        with self._lock:
            raw = self._raw
            if raw and now - raw["at"] < CACHE_S:
                return raw, True
            if (self._inflight is not None and now - self._inflight[1] < WATCHDOG_S) or (self._failed_at is not None and now - self._failed_at < FAIL_CACHE_S):
                return raw, False
            self._jid += 1
            jid = self._jid
            self._inflight = (jid, now)
        new = None
        try:
            spot, asof, rows = model.rows_from_summary(deribit.fetch_summary(self._fetch), now)
            if spot is not None and rows:
                new = {"at": now, "spot": spot, "asof": asof, "rows": rows}
        except Exception:
            new = None
        finally:
            with self._lock:
                owner = self._inflight is not None and self._inflight[0] == jid
                if owner:
                    self._inflight = None
                if new is not None:
                    if owner or self._raw is None or new["at"] > self._raw["at"]:          # a late dead job never overwrites newer data
                        self._raw, self._failed_at = new, None
                elif owner:
                    self._failed_at = now
                raw = self._raw
        return raw, new is not None

    def get(self, symbol="BTC", days="all"):
        """Returns (http_code, dict). The caller has validated symbol and days."""
        now = self._now()
        raw, fresh = self._refresh(now)
        if raw is None:
            return 502, {"ok": False, "symbol": symbol, "error": "The options feed (Deribit public) is unreachable or returned bad data.", "label": LABEL}
        age = max(0.0, now - raw["at"])
        if age > MAX_AGE_S:
            return 200, {"ok": False, "expired": True, "stale": True, "symbol": symbol, "days": days, "ageSeconds": age, "label": LABEL,
                         "error": "GEX data EXPIRED: the last good options data is %d minutes old (limit %d). Levels are hidden until the feed answers again." % (int(age // 60), MAX_AGE_S // 60)}
        res = model.compute(raw["rows"], raw["spot"], DAYS[days])
        if res.get("ok"):
            res["pine"] = model.pine(res, "asof %s UTC, expiries: %s" % (time.strftime("%Y-%m-%d %H:%M", time.gmtime(raw["asof"] or raw["at"])), "all" if DAYS[days] is None else "within %s days" % DAYS[days]))
        stale = age >= CACHE_S and not fresh
        res.update({"symbol": symbol, "days": days, "fetchedTs": raw["at"], "asofTs": raw["asof"], "ageSeconds": age, "stale": stale,
                    "label": LABEL, "source": "Deribit public get_book_summary_by_currency (BTC options); method after simonro/Edge-GEX-Lab (MIT)"})
        if stale:
            res["warning"] = "The options feed failed or is refreshing; showing the last good data from %d s ago." % int(age)
        return 200, res
