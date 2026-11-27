"""News-impact score schema (decision D53). LIVE CONTEXT ONLY, model judgement, UNTESTED, never research.
One score per headline: {id, direction -1|0|1, magnitude 0..3, horizon 1h|4h|24h, category (fixed list), confidence 0..1, reason (at most 120 characters)}.
The model output is untrusted (it was produced from untrusted headlines): anything that does not match EXACTLY is dropped, never repaired. Python 3.9 compatible."""
import json
import math
import re

CATEGORIES = ("hack/exploit", "regulation", "macro-rates", "geopolitics", "ETF/institutional flows", "tech/security", "adoption", "other")
HORIZONS = ("1h", "4h", "24h")
KEYS = frozenset(["id", "direction", "magnitude", "horizon", "category", "confidence", "reason"])
MAX_REASON = 120
MAX_TITLE = 200
MAX_OUTPUT_BYTES = 200000
_CTRL = re.compile(r"[\x00-\x1f\x7f-\x9f  ]")
_ID = re.compile(r"^[0-9a-f]{12}$")


def story_id(title):
    """Stable 12-hex id of a story: the same normalised headline always has the same id, so it is scored once."""
    import hashlib
    return hashlib.sha1(re.sub(r"\s+", " ", str(title)).strip().lower().encode("utf-8")).hexdigest()[:12]


def clean_title(t):
    """Headline text for the prompt: control characters and newlines become spaces, length capped."""
    return re.sub(r"\s+", " ", _CTRL.sub(" ", str(t))).strip()[:MAX_TITLE]


def _int(x, lo, hi):
    return isinstance(x, int) and not isinstance(x, bool) and lo <= x <= hi


def valid_score(obj, ids=None):
    """-> a clean dict or None. Exact key set, exact types and ranges, id in `ids` when given, reason printable and at most 120 characters."""
    if not isinstance(obj, dict) or set(obj.keys()) != KEYS:
        return None
    i = obj["id"]
    if not isinstance(i, str) or not _ID.match(i) or (ids is not None and i not in ids):
        return None
    if not _int(obj["direction"], -1, 1) or not _int(obj["magnitude"], 0, 3):
        return None
    if obj["horizon"] not in HORIZONS or obj["category"] not in CATEGORIES:
        return None
    c = obj["confidence"]
    if isinstance(c, bool) or not isinstance(c, (int, float)) or not math.isfinite(c) or not 0 <= c <= 1:
        return None
    r = obj["reason"]
    if not isinstance(r, str) or len(r) > MAX_REASON or _CTRL.search(r):
        return None
    return {"id": i, "direction": obj["direction"], "magnitude": obj["magnitude"], "horizon": obj["horizon"], "category": obj["category"], "confidence": float(c), "reason": r.strip()}


def parse_scores(text, ids):
    """Model text -> (list of valid scores, number dropped). Accepts a JSON array, optionally inside a code fence. A duplicate id keeps the first valid entry. Never raises."""
    if not isinstance(text, str) or len(text) > MAX_OUTPUT_BYTES:
        return [], 0
    t = text.strip()
    m = re.match(r"^```(?:json)?\s*(.*?)\s*```$", t, re.S)
    if m:
        t = m.group(1)
    try:
        arr = json.loads(t)
    except (ValueError, RecursionError):
        return [], 0
    if not isinstance(arr, list):
        return [], 0
    out, seen, dropped = [], set(), 0
    for o in arr[:200]:
        v = valid_score(o, ids)
        if v is None or v["id"] in seen:
            dropped += 1
            continue
        seen.add(v["id"])
        out.append(v)
    return out, dropped
