"""News pressure (decision D53, amended by D58): a decayed sum of the scored EVENTS of the last 24 h, clipped to -10..+10. LIVE CONTEXT ONLY, model judgement, UNTESTED, not a signal.
Each story contributes direction x magnitude x confidence x 0.5^(age / half-life) (half-life 6 h, config/news_impact_rules.json); a story older than the window, or published more than 5 minutes
in the future (a bad clock), contributes nothing. D58: stories about the SAME event (src/news_impact/cluster.py, rule pinned in config/quant_q2.json) count ONCE: only the member of the cluster with the
largest absolute contribution is summed (ties: the earliest story). Before D58 every outlet's copy added its own contribution. Pure functions. Python 3.9 compatible."""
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


def aggregate(recs, now, cfg, clusters=None):
    """-> {score (clipped), raw, n (events that count), nStories (stories that count), rawUnclustered (the sum before D58, for comparison), drivers: top N by |contribution|}.
    clusters: optional list of lists of indices into recs (src/news_impact/cluster.cluster); None means every story is its own event (the pre-D58 rule)."""
    p = cfg["pressure"]
    contrib = [contribution(r, now, p["half_life_hours"], p["window_hours"]) for r in recs]
    groups = clusters if clusters is not None else [[i] for i in range(len(recs))]
    seen = set()
    items = []
    for members in groups:
        seen.update(members)
        best = None
        for i in sorted(members, key=lambda i: (recs[i].get("ts") if isinstance(recs[i].get("ts"), (int, float)) and not isinstance(recs[i].get("ts"), bool) else 0)):
            if contrib[i] != 0.0 and (best is None or abs(contrib[i]) > abs(contrib[best])):
                best = i
        if best is not None:
            items.append((abs(contrib[best]), contrib[best], recs[best], len([i for i in members if contrib[i] != 0.0])))
    for i, r in enumerate(recs):                               # a record the clusters did not list still counts as its own event
        if i not in seen and contrib[i] != 0.0:
            items.append((abs(contrib[i]), contrib[i], r, 1))
    raw = sum(x[1] for x in items)
    raw_all = sum(c for c in contrib if c != 0.0)
    items.sort(key=lambda x: -x[0])
    drivers = [{"id": r.get("id"), "title": r.get("title"), "url": r.get("url"), "source": r.get("source"), "direction": r["direction"], "magnitude": r["magnitude"], "category": r.get("category"),
                "scorer": r.get("scorer"), "contribution": round(c, 2), "ts": r.get("ts")} for _, c, r, k in items[:p["top_drivers"]]]
    clip = float(p["clip"])
    out = {"score": round(max(-clip, min(clip, raw)), 2), "raw": round(raw, 2), "n": len(items), "drivers": drivers}
    if clusters is not None:                                    # the D58 extras appear only when clustering was applied (the pre-D58 shape is unchanged otherwise)
        out["nStories"] = sum(1 for c in contrib if c != 0.0)
        out["rawUnclustered"] = round(raw_all, 2)
        out["scoreUnclustered"] = round(max(-clip, min(clip, raw_all)), 2)
        for d, it in zip(drivers, items):
            d["copies"] = it[3]
    return out
