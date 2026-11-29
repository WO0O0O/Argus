"""News-history view (decision D56): GET /api/news-history[?category=<history category>][&limit=<1..500>]. Reads data/news_history/events.json, study.json and config/news_history_mapping.json ONLY
(local files; no network, no candle fetch, never the sealed holdout). DESCRIPTIVE, NOT A TESTED SIGNAL. Python 3.9 compatible.
Module-level get(query) so app/server.py needs only one import and one route line."""
import csv
import json
import os
import threading
import time
from urllib.parse import parse_qs

from src.news_history import live_filter, schema
from src.replay import windows as W

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STUDY_PATH = os.path.join(ROOT, "data", "news_history", "study.json")
EVENTS_PATH = schema.EVENTS_PATH
MAPPING_PATH = live_filter.MAPPING_PATH
CALENDAR_PATH = os.path.join(ROOT, "config", "macro_blackouts.csv")        # forward calendar of CPI and FOMC releases (BLS and Federal Reserve schedules); a blackout row starts 30 minutes before the release
KIND_OF = {"cpi_shock": "CPI", "fomc_decision": "FOMC"}
HACK_NOTE = "historically leaned bearish (anecdotal: hand-picked events, 23 of them, curated after the fact)"
MAX_LIMIT = 500
LABEL = ("DESCRIPTIVE HISTORY, NOT A TESTED SIGNAL: what BTC did after news events compared with its own normal volatility (|z| >= 2 against the previous 30 days). "
         "SCHEDULED events (every CPI release, every FOMC decision) are free of selection bias; CURATED events were hand-picked knowing BTC moved and are anecdotal. "
         "The sealed year (2025-10-01 to 2026-09-30) is excluded. Event times of day are estimates unless the precision is 'minute' or 'hour'. Categories with fewer than 8 events are thin.")


class NewsHistoryView:
    def __init__(self, study_path=STUDY_PATH, events_path=EVENTS_PATH, mapping_path=MAPPING_PATH):
        self._paths = (study_path, events_path, mapping_path)
        self._lock = threading.Lock()
        self._cache = None                          # (mtimes, body)

    def _mtimes(self):
        return tuple(os.path.getmtime(p) for p in self._paths)

    def _build(self):
        sp, ep, mp = self._paths
        with open(sp) as fh:
            study = json.load(fh)
        events = {e["id"]: e for e in schema.load_events(ep)}
        cfg = live_filter.load_mapping(mp)
        by_cat = study["by_category"]
        rows = []
        for cat, r in by_cat.items():
            row = {"category": cat, "group": r["group"], "n_events_raw": r["n_events_raw"], "n_events": r["n_events"], "thin": r["thin"], "n_minute_precise": r["n_minute_precise"], "n_hour_precise": r["n_hour_precise"],
                   "meets_ratio_rule": r["meets_ratio_rule"], "qualifies": r["qualifies"], "h": r["h"]}
            rows.append(row)
        evs = []
        for res in study["events"]:
            e = events.get(res["id"])
            if e is None:
                continue
            evs.append({"id": e["id"], "ts": e["ts"], "ts_utc": e["ts_utc"], "precision": e["precision"], "headline": e["headline"], "category": e["category"], "source_url": e["source_url"],
                        "verified": e["verified"], "verification": e["verification"], "note": e["note"], "outcome_in_headline": e["outcome_in_headline"],
                        "group": res["group"], "method": res["method"], "in_stats": res["in_stats"], "excluded": res["excluded"], "h": res["h"]})
        evs.sort(key=lambda x: -x["ts"])
        return {"ok": True, "label": LABEL, "method": study["method"], "sealed": study["sealed"], "base_rate": study["base_rate"], "summary": rows,
                "summary_by_group": study["by_group"], "summary_time_precise": study["by_category_time_precise"],
                "big_filter": {"rule": "magnitude == %d OR the news_impact category maps to a SCHEDULED history category (CPI, FOMC) with n >= %d (cluster-adjusted) and share of |z| >= 2 at least %sx the same-UTC-hour base rate on any horizon; curated categories never qualify" % (cfg["big_magnitude"], cfg["min_n"], cfg["min_ratio"]),
                               "mapping_pinned": cfg["pinned"], "mapping": cfg["map"],
                               "history_categories_qualifying": live_filter.qualifying_history_categories(by_cat, cfg),
                               "news_categories_big": live_filter.qualifying_news_categories(by_cat, cfg)},
                "events": evs, "n_events": len(evs), "n_verified": sum(1 for x in evs if x["verified"]), "categories": list(schema.CATEGORIES)}

    def get(self, query=""):
        try:
            q = parse_qs(query, keep_blank_values=True, max_num_fields=4, strict_parsing=bool(query))
        except ValueError:
            return 400, {"error": "bad query"}
        if set(q) - {"category", "limit"} or any(len(v) != 1 for v in q.values()):
            return 400, {"error": "allowed parameters, each at most once: category (%s), limit (1 to %d)" % (", ".join(schema.CATEGORIES), MAX_LIMIT)}
        cat = q.get("category", [None])[0]
        if cat is not None and cat not in schema.CATEGORIES:
            return 400, {"error": "category must be one of %s" % ", ".join(schema.CATEGORIES)}
        limit = MAX_LIMIT
        if "limit" in q:
            lv = q["limit"][0]
            if not (lv.isascii() and lv.isdigit() and 1 <= int(lv) <= MAX_LIMIT):
                return 400, {"error": "limit must be a whole number from 1 to %d" % MAX_LIMIT}
            limit = int(lv)
        try:
            mt = self._mtimes()
            with self._lock:
                if not self._cache or self._cache[0] != mt:
                    self._cache = (mt, self._build())
                body = self._cache[1]
        except (OSError, ValueError, KeyError, schema.EventError):
            return 200, {"ok": False, "label": LABEL, "message": "News history not built. Run: python3 -I scripts/news_history_study.py"}
        if cat is None and limit >= len(body["events"]):
            return 200, body
        out = dict(body)
        out["events"] = [e for e in body["events"] if cat is None or e["category"] == cat][:limit]
        out["n_events"] = len(out["events"])
        out["n_verified"] = sum(1 for x in out["events"] if x["verified"])
        out["filter"] = {"category": cat, "limit": limit}
        return 200, out


_VIEW = NewsHistoryView()


def get(query=""):
    return _VIEW.get(query)


# ---------------------------------------------------------------- the "big news" layer (D56a): which live stories are BIG, with the reason in words; the release calendar for the chart
def _read_calendar(path):
    """Release rows from the forward calendar: [(ts, kind, label)] for CPI and FOMC rows; the sealed year is dropped (calendar facts there are not shown either)."""
    out = []
    try:
        with open(path, newline="") as fh:
            lines = [ln for ln in fh if not ln.startswith("#")]
        for r in csv.DictReader(lines):
            if r.get("kind") != "BLACKOUT":
                continue
            label = (r.get("label") or "").strip()
            kind = "CPI" if label.startswith("CPI") else "FOMC" if label.startswith("FOMC") else None
            if kind is None:
                continue
            ts = schema.parse_ts(r["start_utc"]) + 1800
            if not W.in_sealed(ts):
                out.append((ts, kind, label))
    except (OSError, ValueError, KeyError, schema.EventError):
        return []
    return out


class BigContext:
    """Everything is_big needs, cached by file modification times: study counts, mapping, and the release calendar (events.json scheduled events plus the forward calendar from 2026-10-01)."""
    def __init__(self, study_path=STUDY_PATH, events_path=EVENTS_PATH, mapping_path=MAPPING_PATH, calendar_path=CALENDAR_PATH):
        self._paths = (study_path, events_path, mapping_path, calendar_path)
        self._lock = threading.Lock()
        self._cache = None

    def get(self):
        try:
            mt = tuple(os.path.getmtime(p) for p in self._paths)
        except OSError:
            return None
        with self._lock:
            if self._cache and self._cache[0] == mt:
                return self._cache[1]
        try:
            sp, ep, mp, cp = self._paths
            with open(sp) as fh:
                study = json.load(fh)
            cfg = live_filter.load_mapping(mp)
            rel = {}
            for e in schema.load_events(ep):
                if e["category"] in KIND_OF:
                    rel[e["ts"]] = (e["ts"], KIND_OF[e["category"]], e["headline"], "history")
            for ts, kind, label in _read_calendar(cp):
                if not any(abs(ts - t) <= DEDUPE_TOLERANCE_S and k[1] == kind for t, k in rel.items()):
                    rel[ts] = (ts, kind, label, "calendar")
            ratios = []
            for cat in KIND_OF:
                v = study["by_category"][cat]["h"]["1h"].get("ratio_same_utc_hour")
                if isinstance(v, (int, float)):
                    ratios.append(v)
            if ratios:
                lo, hi = int(round(min(ratios))), int(round(max(ratios)))
                mult = "%d\u2013%d\u00d7" % (lo, hi) if lo != hi else "%d\u00d7" % lo
            else:
                mult = "several times"
            ctx = {"by_cat": study["by_category"], "cfg": cfg, "releases": sorted(rel.values()), "mult": mult}
        except (OSError, ValueError, KeyError, schema.EventError):
            return None
        with self._lock:
            self._cache = (mt, ctx)
        return ctx


_BIG = BigContext()
DEDUPE_TOLERANCE_S = 7200       # a forward-calendar row within this many seconds of a history row of the same kind is the same release (own constant, not the story-match window)


def explain(kind, mult):
    return ("scheduled %s release: historically %s the normal chance of a 2\u03c3 move in the next hour; direction unclear" % (kind, mult))


def mark_big(stories, ctx=None):
    """Adds big (bool), bigReason (words), bigNote (or "") to each news-impact story dict, in place. Never raises: with no usable history files every story is simply not big by the history rule
    (magnitude 3 still counts). Returns True if the history files were usable."""
    try:
        ctx = ctx if ctx is not None else _BIG.get()
        ok = ctx is not None
        rels = [(t, k) for t, k, _l, _s in ctx["releases"]] if ok else []
    except Exception:
        ok, rels, ctx = False, [], None
    for s in stories:
        s["big"], s["bigReason"], s["bigNote"] = False, "", ""
        try:
            if ok:
                big, why = live_filter.is_big(s, ctx["by_cat"], ctx["cfg"], rels)
            else:
                big, why = (s.get("magnitude") == 3 and not isinstance(s.get("magnitude"), bool)), "magnitude 3"
        except Exception:
            continue
        if not big:
            continue
        s["big"] = True
        if why.startswith("magnitude"):
            s["bigReason"] = "magnitude 3: the news scorer rated this the largest possible effect on BTC (a model judgement, untested)"
        elif why.startswith("scheduled"):
            s["bigReason"] = explain(why.split()[1], ctx["mult"])
        else:
            s["bigReason"] = why
        if s.get("category") == "hack/exploit":
            s["bigNote"] = HACK_NOTE
    return ok


def calendar(now=None, ctx=None):
    """GET /api/news-calendar body: every CPI/FOMC release known (history plus the forward calendar), oldest first, and the next one after `now`."""
    now = time.time() if now is None else now
    ctx = ctx if ctx is not None else _BIG.get()
    if ctx is None:
        return {"ok": False, "message": "News history not built. Run: python3 -I scripts/news_history_study.py", "releases": [], "next": None}
    rows = [{"ts": t, "kind": k, "label": l, "source": src} for t, k, l, src in ctx["releases"]]
    nxt = next((r for r in rows if r["ts"] > now), None)
    return {"ok": True, "releases": rows, "next": nxt, "reason": explain("CPI/FOMC", ctx["mult"]),
            "note": "Release times: CPI 08:30 ET and the FOMC statement 14:00 ET, from the BLS and Federal Reserve calendars. Past releases to 2025-09 come from the history list; 2026-10 onward from config/macro_blackouts.csv. The sealed year 2025-10-01 to 2026-09-30 is never listed."}
