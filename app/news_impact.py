"""News-impact view (decision D53): GET /api/news-impact (no parameters). It READS the cache files written by the background worker (scripts/news_impact_watch.py, started by trade.sh) under
data/news_impact/ and computes the decayed news pressure and the look-back hit rate from them. THIS MODULE NEVER CALLS `claude`, never starts a process and never touches the network.
LIVE CONTEXT ONLY, model judgement, UNTESTED, never research. Python 3.9 compatible."""
import threading
import time

from app import news_history
from src.news_impact import cluster, outcomes, pressure, rules, store
from src.quant import q2config

CACHE_S = 10
WORKER_STALE_S = 1800
MAX_STORIES = 300
STORY_WINDOW_S = 7 * 86400
LABEL = ("MODEL JUDGEMENT, UNTESTED: each story is scored by a language model (or, when it is unavailable, by transparent keyword rules) for the direction, size and horizon of its likely effect "
         "on the BTC price. It is not a forecast and not a tested signal. The look-back records what BTC actually did after each story; Google News RSS only holds recent stories, so it starts "
         "when the worker first ran.")
SIGN_NOTE = "News pressure = sum over the last 24 h of direction x magnitude x confidence x 0.5^(age / 6 h), clipped to -10..+10."
CLUSTER_NOTE = "D58: stories about the same event (headlines with high word overlap or the same key figure within 24 h, matched against the first story of the cluster only, different figures never merge; rule in config/quant_q2.json version 2) are shown once with +N more sources, and the pressure counts each such event once (the strongest copy)."


class NewsImpactView:
    def __init__(self, base=None, now=time.time):
        self._base, self._now = base, now
        self._lock = threading.Lock()
        self._cache = None
        self._cfg = None
        self._q2cfg = None

    def _q2(self):
        if self._q2cfg is None:
            self._q2cfg = q2config.load()
        return self._q2cfg

    def _config(self):
        if self._cfg is None:
            self._cfg = rules.load_config()
        return self._cfg

    def get(self):
        now = self._now()
        with self._lock:
            if self._cache and now - self._cache[0] < CACHE_S:
                return 200, self._cache[1]
        body = self._build(now)
        with self._lock:
            self._cache = (now, body)
        return 200, body

    def _build(self, now):
        try:
            cfg = self._config()
        except (OSError, ValueError) as e:
            return {"ok": False, "label": LABEL, "error": "News-impact config unreadable (%s)." % type(e).__name__}
        status = store.read_status(self._base)
        score_rows = store.read_jsonl("scores.jsonl", self._base)
        if not status and not score_rows:
            return {"ok": False, "present": False, "label": LABEL, "message": "News impact not running (no worker output yet). Start the cockpit with trade.sh."}
        best = store.best_scores(score_rows)
        recs = list(best.values())
        out_rows = store.read_jsonl("outcomes.jsonl", self._base)
        # D58: stories about the same event are clustered (pinned rule in config/quant_q2.json); the pressure counts each cluster once. A config problem is shown, never hidden: the old per-story sum is used then.
        recent = [dict(r) for r in sorted([r for r in recs if isinstance(r.get("ts"), (int, float)) and now - r["ts"] <= STORY_WINDOW_S], key=lambda r: -r["ts"])]
        cluster_error = ""
        try:
            q2 = self._q2()
            cl = cluster.annotate(recent, q2)
            agg = pressure.aggregate(recent, now, cfg, cl)
        except (OSError, ValueError) as e:
            cluster_error = "Event clustering is off (config/quant_q2.json: %s); every story counts on its own." % type(e).__name__
            agg = pressure.aggregate(recs, now, cfg)
        stories = recent[:MAX_STORIES]
        keep = ("id", "ts", "title", "source", "url", "direction", "magnitude", "horizon", "category", "confidence", "reason", "scorer", "clusterId", "clusterLead", "clusterMore", "clusterSources")
        wage = (now - status["ts"]) if status and isinstance(status.get("ts"), (int, float)) else None
        sc = {"mode": (status or {}).get("scorer", "rules"), "reason": (status or {}).get("reason", ""), "callsToday": (status or {}).get("callsToday"), "maxCallsPerDay": (status or {}).get("maxCallsPerDay"),
              "lastCallTs": (status or {}).get("lastCallTs"), "nextCallTs": (status or {}).get("nextCallTs"), "workerAgeSeconds": wage, "workerStale": wage is None or wage > WORKER_STALE_S,
              "pollError": (status or {}).get("error", ""), "outcomeError": (status or {}).get("outcomeError", "")}
        moves = {}
        for o in out_rows:
            if isinstance(o.get("id"), str) and o.get("horizon") in ("1h", "4h", "24h") and isinstance(o.get("ret"), (int, float)) and not isinstance(o.get("ret"), bool):
                moves.setdefault(o["id"], {})[o["horizon"]] = o["ret"]
        shown = [dict({k: r.get(k) for k in keep}, moves=moves.get(r.get("id"), {})) for r in stories]
        try:
            news_history.mark_big(shown)                     # D56a: big (bool), bigReason, bigNote on every story; local files only
        except Exception:                                    # the feed must still return: every story not big
            for r in shown:
                r["big"], r["bigReason"], r["bigNote"] = False, "", ""
        try:
            cal = news_history.calendar(now)
        except Exception:
            cal = {"ok": False, "releases": [], "next": None}
        return {"ok": True, "label": LABEL, "signNote": SIGN_NOTE, "clusterError": cluster_error, "clusterNote": CLUSTER_NOTE, "scorer": sc, "pressure": agg, "stories": shown, "bigNext": cal.get("next"),
                "hit": outcomes.hit_rates(best, out_rows), "outcomesLogged": len(out_rows), "since": min([r["ts"] for r in recs if isinstance(r.get("ts"), (int, float))] or [None]),
                "floorUtc": cfg["outcomes"]["data_floor_utc"], "popupMinMagnitude": cfg["popup"]["min_magnitude"], "fetchedTs": now}
