"""Event schema and loader for data/news_history/events.json (decision D56). Pure; no network.
An event inside the sealed holdout (2025-10-01 to 2026-09-30) is REJECTED at load time, whatever else it says."""
import calendar
import json
import os
import time
from urllib.parse import urlsplit

from src.replay import windows as W

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EVENTS_PATH = os.path.join(ROOT, "data", "news_history", "events.json")
MIN_EVENT_TS = calendar.timegm((2020, 1, 1, 0, 0, 0))
CATEGORIES = ("etf", "exchange_collapse_hack", "fomc_decision", "fed_unscheduled", "cpi_shock", "tariff_shock", "war_geopolitics", "regulation", "halving",
              "sovereign_adoption", "quantum_security", "treasury_buy", "macro_shock", "corporate_adoption")
# SCHEDULED categories hold EVERY release of the kind from the official calendar (every CPI, every scheduled FOMC decision), so their selection does not depend on what BTC did (no hindsight).
# Every other category is CURATED: hand-picked by a session that already knew BTC moved. Curated categories are descriptive only and can never qualify as a pattern.
SCHEDULED_CATEGORIES = ("cpi_shock", "fomc_decision")
GROUPS = ("scheduled", "curated")
PRECISIONS = ("minute", "hour", "day")      # minute: exact release minute known; hour: hour stated; day: time of day estimated
VERIFICATIONS = ("fetched", "search", "none")
KEYS = frozenset(["id", "ts_utc", "ts", "precision", "headline", "category", "source_url", "verified", "verification", "note", "outcome_in_headline"])


class EventError(ValueError):
    pass


def group_of(category):
    return "scheduled" if category in SCHEDULED_CATEGORIES else "curated"


def parse_ts(s):
    try:
        return calendar.timegm(time.strptime(s, "%Y-%m-%dT%H:%M:%SZ"))
    except (TypeError, ValueError):
        raise EventError("ts_utc must look like 2024-01-10T21:00:00Z")


def validate_event(e):
    """Returns the event or raises EventError. Strict: unknown or missing keys are errors."""
    if not isinstance(e, dict) or set(e) != KEYS:
        raise EventError("event keys must be exactly %s" % sorted(KEYS))
    ts = parse_ts(e["ts_utc"])
    if not isinstance(e["ts"], int) or isinstance(e["ts"], bool) or e["ts"] != ts:
        raise EventError("ts must equal ts_utc in unix seconds")
    if ts < MIN_EVENT_TS:
        raise EventError("event is before 2020-01-01")
    if W.in_sealed(ts):
        raise EventError("event %s is inside the sealed holdout 2025-10-01 to 2026-09-30" % e["ts_utc"])
    if e["category"] not in CATEGORIES:
        raise EventError("unknown category %r" % (e["category"],))
    if e["precision"] not in PRECISIONS or e["verification"] not in VERIFICATIONS:
        raise EventError("bad precision or verification")
    if not isinstance(e["outcome_in_headline"], bool):
        raise EventError("outcome_in_headline must be true or false")
    if e["precision"] == "minute" and ts % 60:
        raise EventError("a minute-precise event must sit on a whole minute")
    if e["category"] in SCHEDULED_CATEGORIES and e["precision"] != "minute":
        raise EventError("a scheduled event needs minute precision (its release time is known)")
    if not isinstance(e["verified"], bool) or e["verified"] != (e["verification"] == "fetched"):
        raise EventError("verified must be true exactly when verification is 'fetched'")
    u = urlsplit(e["source_url"]) if isinstance(e["source_url"], str) else None
    if not u or u.scheme != "https" or not u.netloc:
        raise EventError("source_url must be an https URL")
    for k in ("id", "headline", "note"):
        if not isinstance(e[k], str) or (k != "note" and not e[k].strip()):
            raise EventError("%s must be a non-empty string" % k)
    return e


def load_events(path=EVENTS_PATH):
    with open(path) as fh:
        doc = json.load(fh)
    evs = [validate_event(e) for e in doc["events"]]
    ids = [e["id"] for e in evs]
    if len(set(ids)) != len(ids):
        raise EventError("duplicate event id")
    return sorted(evs, key=lambda e: e["ts"])
