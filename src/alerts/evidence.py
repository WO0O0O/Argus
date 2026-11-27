"""Evidence tier for every alert. A message must never imply a strategy is proven when it is not.

config/alerts_evidence.json maps strategy keys to a tier; anything not listed is UNPROVEN. Only the owner edits that file. The tier text is placed on its own
"Evidence:" line of every message and stored in every forward-log row.
"""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PATH = os.path.join(ROOT, "config", "alerts_evidence.json")
TIERS = ("INFORMATION", "UNPROVEN", "UNPROVEN_FAILED", "DEV_PASSED_HOLDOUT_UNTESTED", "CONFIRMED")


class EvidenceError(Exception):
    pass


def load(path=PATH):
    try:
        with open(path) as fh:
            d = json.load(fh)
        tiers = d["tiers"]
        if set(tiers) != set(TIERS) or d.get("default") != "UNPROVEN":
            raise EvidenceError("the evidence file must define exactly the five tiers and default to UNPROVEN")
        for k, v in (d.get("strategies") or {}).items():
            if v not in TIERS:
                raise EvidenceError("unknown tier for a strategy key")
        return d
    except (OSError, ValueError, KeyError):
        raise EvidenceError("the evidence file is missing or malformed")


FAILED_FAMILIES = ("dan2", "gdan2", "v1c", "v1a")      # families whose tested variants failed the pre-registered gates (Phases 3, 4 and 5): never plain UNPROVEN


def tier_for(key, path=PATH, family=None):
    """Tier code for a strategy key; ANY problem reading the file means UNPROVEN (never optimistic). A strategy of a family that was tested and failed (FAILED_FAMILIES) can
    never resolve to plain UNPROVEN, even if the evidence file is missing or does not list it: the floor is UNPROVEN_FAILED."""
    try:
        t = (load(path).get("strategies") or {}).get(key, "UNPROVEN")
    except EvidenceError:
        t = "UNPROVEN"
    if t == "UNPROVEN" and family in FAILED_FAMILIES:
        return "UNPROVEN_FAILED"
    return t


FALLBACK_TEXT = {            # used when the evidence file is missing or broken: the wording of a floored family must not depend on a file
    "INFORMATION": "INFORMATION: market context, not a trade signal",
    "UNPROVEN": "UNPROVEN: not tested against the pre-registered gates, costs unverified (evidence file unreadable, built-in text)",
    "UNPROVEN_FAILED": "UNPROVEN: this setup was tested and FAILED the pre-registered gates in backtest, costs unverified (evidence file unreadable, built-in text)",
    "DEV_PASSED_HOLDOUT_UNTESTED": "UNPROVEN: evidence file unreadable, so a claimed pass cannot be shown; treat as unproven",
    "CONFIRMED": "UNPROVEN: evidence file unreadable, so a claimed confirmation cannot be shown; treat as unproven",
}


def text(tier, path=PATH):
    try:
        return load(path)["tiers"][tier]
    except (EvidenceError, KeyError):
        return FALLBACK_TEXT.get(tier, FALLBACK_TEXT["UNPROVEN"])


def line(tier, path=PATH):
    return "Evidence: " + text(tier, path)
