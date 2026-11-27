"""News view for the News tab and the Chart's headline strip (decision D50): GET /api/news (no parameter). The Google News feeds are fetched in a BACKGROUND thread at most every 5 minutes
(single flight, 10 s negative cache after a failure); a request never waits for the network: it gets the cached stories (stale=true if the refresh is failing) or {loading: true}.
Ages are computed at request time. LIVE DISPLAY ONLY, never research. Python 3.9 compatible."""
import threading
import time

from src.news import feed

CACHE_S = 300
FAIL_CACHE_S = 10
WATCHDOG_S = 180                # a refresh thread that never returns (net.py caps each socket operation, not the whole request) is declared dead after this long
STALE_AFTER_S = 600
MAX_AGE_S = 7200
LABEL = ("Headlines from Google News RSS (personal local use; Google's terms UNVERIFIED), outlets and phrase queries named in docs/DECISIONS.md D50. The macro / BTC / institutional tags are keyword "
         "rules, not an assessment of importance or tone. No claim of predictive value. Not research output.")


class NewsView:
    def __init__(self, fetch=None, now=time.time, background=True, pause=0.15):
        self._fetch, self._now, self._bg, self._pause = fetch, now, background, pause
        self._lock = threading.Lock()
        self._data = None            # {"at": ts, "stories": [...], "report": {...}}
        self._failed_at = None
        self._inflight = None          # (job id, start time) of the running refresh (a watchdog: one older than WATCHDOG_S is treated as dead and replaced)
        self._jid = 0                  # monotonic job id: only the job that still owns the marker may clear it or overwrite newer data
        self._last_error = ""

    def _work(self, now, jid=None):
        new = None
        try:
            stories, rep = feed.collect(self._fetch or feed.default_fetch(), now, pause=self._pause)
            if rep["ok"] > 0:
                new = {"at": now, "stories": stories, "report": {"queries": rep["queries"], "ok": rep["ok"], "failedCount": len(rep["failed"]), "failed": [str(x)[:40] for x in rep["failed"][:20]],
                                                                  "errors": rep.get("errors", [])}}
                err = ""
            else:
                err = "no feed answered (%d tried): %s" % (rep["queries"], "; ".join(rep.get("errors", [])[:3]) or "no error text")
        except Exception as e:
            new, err = None, "%s: %s" % (type(e).__name__, str(e)[:150])
        with self._lock:
            owner = self._inflight is not None and self._inflight[0] == jid
            if owner:                                    # only the job that owns the marker clears it (a replaced, late job must not clear its successor)
                self._inflight = None
            if owner:
                self._last_error = err                   # a late non-owner job never rewrites the error text
            if new is not None:
                if owner or self._data is None or new["at"] > self._data["at"]:      # a late job never overwrites newer data
                    self._data, self._failed_at = new, None
            elif owner:
                self._failed_at = now

    def _kick(self, now):
        with self._lock:
            d = self._data
            if d and now - d["at"] < CACHE_S:
                return
            if (self._inflight is not None and now - self._inflight[1] < WATCHDOG_S) or (self._failed_at is not None and now - self._failed_at < FAIL_CACHE_S):
                return
            self._jid += 1
            jid = self._jid
            self._inflight = (jid, now)
        if self._bg:
            threading.Thread(target=self._work, args=(now, jid), name="news-refresh", daemon=True).start()
        else:
            self._work(now, jid)

    def get(self):
        now = self._now()
        self._kick(now)
        with self._lock:
            d, loading = self._data, (self._inflight is not None and now - self._inflight[1] < WATCHDOG_S)
        if d is None:
            if loading:
                return 200, {"ok": False, "loading": True, "label": LABEL, "message": "Fetching the headlines for the first time (about 15 s). This page retries."}
            return 200, {"ok": False, "label": LABEL, "error": "The news feed (Google News RSS) is unreachable or returned nothing.", "detail": self._last_error}
        age = max(0.0, now - d["at"])
        if age > MAX_AGE_S:
            return 200, {"ok": False, "expired": True, "stale": True, "ageSeconds": age, "label": LABEL, "error": "News EXPIRED: the last good fetch is %d minutes old. Headlines are hidden until the feed answers again." % int(age // 60)}
        stories = [dict(s, ageMinutes=max(0, int((now - s["ts"]) // 60))) for s in d["stories"]]
        stale = age > STALE_AFTER_S
        out = {"ok": True, "items": stories, "n": len(stories), "fetchedTs": d["at"], "ageSeconds": age, "stale": stale, "refreshing": loading, "report": d["report"], "label": LABEL}
        if stale:
            out["warning"] = "The news feed failed or is slow; showing headlines fetched %d minutes ago." % int(age // 60)
        return 200, out
