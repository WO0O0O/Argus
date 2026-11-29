"""The live 'big story' filter (decision D56). Pure functions: no network, no model call. Not wired to the UI yet.
A story is big if its news-impact magnitude equals the configured value (3), OR its news-impact category maps (config/news_history_mapping.json) to a history category that QUALIFIES in the study:
a SCHEDULED category (every CPI, every FOMC decision: no hindsight in the event list) with cluster-adjusted n >= min_n events and share of |z| >= 2 at least min_ratio x the SAME-UTC-HOUR base rate on any horizon.
CURATED categories (hand-picked knowing BTC moved) never qualify, whatever their numbers. The qualification is recomputed here from study.json's counts, not trusted from its flag."""
import json
import os
import re

from .schema import CATEGORIES, SCHEDULED_CATEGORIES

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# copy of src/news_impact/schema.py CATEGORIES (not imported: that package is a live-side fetcher package the separation guard keeps out of here); tests/news_history asserts they are equal
NEWS_CATEGORIES = ("hack/exploit", "regulation", "macro-rates", "geopolitics", "ETF/institutional flows", "tech/security", "adoption", "other")
MAPPING_PATH = os.path.join(ROOT, "config", "news_history_mapping.json")
SCHEDULED_BEFORE_S = 600        # a story counts as the release itself from 10 minutes BEFORE the calendar release time (D56b: a "CPI preview" hours earlier is not the release)
SCHEDULED_AFTER_S = 7200        # ... up to 2 hours AFTER it
_CPI_TITLE = re.compile(r"\b(CPI|consumer price(?:s| index)?|inflation (?:data|report|print|reading|numbers))\b", re.I)
_FOMC_TITLE = re.compile(r"\b(FOMC|(?:Fed|Federal Reserve) (?:rate )?(?:decision|holds|keeps|cuts|raises|hikes|leaves|announces)|rate (?:decision|cut|hike))\b", re.I)


def load_mapping(path=MAPPING_PATH):
    with open(path) as fh:
        cfg = json.load(fh)
    if set(cfg["map"]) != set(NEWS_CATEGORIES):
        raise ValueError("mapping keys must be exactly the news_impact categories")
    for v in cfg["map"].values():
        if any(c not in CATEGORIES for c in v):
            raise ValueError("mapping names an unknown history category")
    return cfg


def qualifying_history_categories(by_category, cfg):
    """History categories whose own counts pass: SCHEDULED category, n >= min_n (cluster-adjusted) and share >= min_ratio x the same-UTC-hour base rate on some horizon."""
    out = {}
    for cat, row in by_category.items():
        if cat == "ALL" or cat not in SCHEDULED_CATEGORIES:
            continue
        hs = []
        for h, v in row["h"].items():
            if v["n"] >= cfg["min_n"] and v.get("base_rate_same_utc_hour") and v["share_hit"] is not None and v["share_hit"] >= cfg["min_ratio"] * v["base_rate_same_utc_hour"] - 1e-12:
                hs.append(h)
        if hs:
            out[cat] = hs
    return out


def qualifying_news_categories(by_category, cfg):
    q = qualifying_history_categories(by_category, cfg)
    return {nc: sorted(set(c for c in hist if c in q)) for nc, hist in cfg["map"].items() if any(c in q for c in hist)}


def scheduled_release_match(story, releases, before=SCHEDULED_BEFORE_S, after=SCHEDULED_AFTER_S):
    """The kind ("CPI" or "FOMC") of the scheduled release this story IS, else None. The headline must be about that kind of release (so a story about the Fed's blackout period or a rate-hike
    forecast two days earlier does not count) AND the story must be published in [release - before, release + after] seconds (default 10 minutes before to 2 hours after) of a calendar release time of the same kind. releases: iterable of (unix ts, kind)."""
    ts, title = story.get("ts"), story.get("title")
    if not isinstance(ts, (int, float)) or isinstance(ts, bool) or not isinstance(title, str):
        return None
    kinds = set()
    if _CPI_TITLE.search(title):
        kinds.add("CPI")
    if _FOMC_TITLE.search(title):
        kinds.add("FOMC")
    best = None
    for rts, kind in releases or ():
        if kind in kinds and -before <= ts - rts <= after and (best is None or abs(ts - rts) < best[0]):
            best = (abs(ts - rts), kind)
    return best[1] if best else None


def is_big(story, by_category, cfg, releases=None):
    """story: dict with 'magnitude' (0..3) and 'category' (a news_impact category), plus 'ts' and 'title' for the scheduled-release test. Returns (bool, reason).
    BIG if magnitude == 3. Otherwise a story of a category that maps ONLY to qualifying SCHEDULED history categories (macro-rates: CPI, FOMC) is BIG only when it is the scheduled release itself:
    CPI or FOMC wording in the headline and a publish time from 10 minutes before to 2 hours after a calendar release time of that kind (releases = [(ts, kind), ...]). Without a calendar nothing qualifies this way."""
    m = story.get("magnitude")
    if isinstance(m, int) and not isinstance(m, bool) and m == cfg["big_magnitude"]:
        return True, "magnitude %d" % m
    cat = story.get("category")
    q = qualifying_news_categories(by_category, cfg)
    if cat in q:
        if all(c in SCHEDULED_CATEGORIES for c in q[cat]):
            kind = scheduled_release_match(story, releases)
            if kind:
                return True, "scheduled %s release" % kind
            return False, "not big: a %s story, but not the scheduled release itself" % cat
        return True, "category %s maps to history category %s" % (cat, ", ".join(q[cat]))
    return False, "not big"
