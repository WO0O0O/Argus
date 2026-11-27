"""Transparent keyword rule scorer (decision D53): the fallback when the claude CLI is missing, logged out, failing or rate limited. Rules live in config/news_impact_rules.json
(case-insensitive regex on the headline; the rule with the largest |score| wins, the first on a tie). A headline no rule matches scores direction 0, magnitude 0.
LIVE CONTEXT ONLY, UNTESTED. Python 3.9 compatible."""
import json
import os
import re

from . import schema

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG = os.path.join(ROOT, "config", "news_impact_rules.json")


def load_config(path=CONFIG):
    with open(path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    for i, r in enumerate(cfg.get("rules", [])):
        if not (isinstance(r.get("score"), int) and not isinstance(r.get("score"), bool) and 1 <= abs(r["score"]) <= 3) or r.get("category") not in schema.CATEGORIES:
            raise ValueError("bad rule %d" % i)
        re.compile(r["pattern"], re.I)
    if cfg.get("rule_horizon") not in schema.HORIZONS or not 0 <= cfg.get("rule_confidence", -1) <= 1:
        raise ValueError("bad rule horizon or confidence")
    return cfg


class RuleScorer:
    def __init__(self, cfg=None):
        self.cfg = cfg or load_config()
        self.rules = [(re.compile(r["pattern"], re.I), r["score"], r["category"], r["pattern"]) for r in self.cfg["rules"]]

    def score(self, title, sid=None):
        """-> a schema-valid score dict (the same shape the model scorer gives), reason names the rule."""
        t = schema.clean_title(title)
        best = None
        for rx, sc, cat, pat in self.rules:
            m = rx.search(t)
            if m and (best is None or abs(sc) > abs(best[0])):
                best = (sc, cat, m.group(0).strip())
        sid = sid or schema.story_id(title)
        if best is None:
            return {"id": sid, "direction": 0, "magnitude": 0, "horizon": self.cfg["rule_horizon"], "category": "other", "confidence": 0.0, "reason": "rules: no keyword matched"}
        sc, cat, hit = best
        return {"id": sid, "direction": 1 if sc > 0 else -1, "magnitude": abs(sc), "horizon": self.cfg["rule_horizon"], "category": cat, "confidence": float(self.cfg["rule_confidence"]),
                "reason": ("rules: matched '" + hit[:60] + "'")[:schema.MAX_REASON]}
