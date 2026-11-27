"""News pressure (decision D53): a decayed sum of the scored stories of the last 24 h, clipped to -10..+10. LIVE CONTEXT ONLY, model judgement, UNTESTED, not a signal.
Each story contributes direction x magnitude x confidence x 0.5^(age / half-life) (half-life 6 h, config/news_impact_rules.json); a story older than the window, or published more than 5 minutes
in the future (a bad clock), contributes nothing. Pure functions. Python 3.9 compatible."""
import math

FUTURE_SLACK_S = 300


def contribution(rec, now, half_life_h=6.0, window_h=24.0):
    ts = rec.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or not math.isfinite(ts):
        return 0.0
    age = now - ts
    if age < -FUTURE_SLACK_S or age > window_h * 3600:
        return 0.0
    age = max(0.0, age)
    d, m, c = rec.get("direction"), rec.get("magnitude"), rec.get("confidence")
    if d not in (-1, 0, 1) or not isinstance(m, int) or not isinstance(c, (int, float)) or isinstance(d, bool):
        return 0.0
    return d * m * c * 0.5 ** (age / (half_life_h * 3600.0))


def aggregate(recs, now, cfg):
    """-> {score (clipped), raw, n (stories that count), drivers: top N by |contribution|}"""
    p = cfg["pressure"]
    items = []
    for r in recs:
        c = contribution(r, now, p["half_life_hours"], p["window_hours"])
        if c != 0.0:
            items.append((abs(c), c, r))
    raw = sum(x[1] for x in items)
    items.sort(key=lambda x: -x[0])
    drivers = [{"id": r.get("id"), "title": r.get("title"), "url": r.get("url"), "source": r.get("source"), "direction": r["direction"], "magnitude": r["magnitude"], "category": r.get("category"),
                "scorer": r.get("scorer"), "contribution": round(c, 2), "ts": r.get("ts")} for _, c, r in items[:p["top_drivers"]]]
    clip = float(p["clip"])
    return {"score": round(max(-clip, min(clip, raw)), 2), "raw": round(raw, 2), "n": len(items), "drivers": drivers}
