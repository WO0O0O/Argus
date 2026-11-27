"""Read-only view for the Brief tab (morning macro brief, work order 5). Reads FIXED file names inside the newest data/brief/YYYY-MM-DD/ folder and the two forward-log files:
items.json, metrics.json, score.json, summary.md, brief.md (the narrative the Claude session writes), forward_log.jsonl, forward_outcomes.jsonl. No path is ever built from a request: the
endpoint takes no parameter. Every file is size-capped, parsed, and every field is re-validated and bounded before it reaches the page (the page inserts all text with textContent;
links are only https:// and open with noopener and noreferrer). Nothing here writes, runs a program or touches the network. Python 3.9 compatible.

Evidence tier: INFORMATION. The score is a rule-based summary, not a forecast; the hit table is a forward log with a tiny n (docs/MACRO_BRIEF.md).
"""
import json
import math
import os
import re
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRIEF_DIR = os.path.join(ROOT, "data", "brief")                     # must equal src.brief.run.BRIEF_DIR (tested)
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
MAX_JSON, MAX_TEXT, MAX_LINES = 3_000_000, 40_000, 2000
LABELS = ("BULLISH", "NEUTRAL", "BEARISH")
CONFS = ("LOW", "MEDIUM", "HIGH")
ORDER = ("dollar", "real_yield", "vix", "liquidity", "funding", "event_risk", "fear_greed")
MAX_ITEMS, MAX_ROWS = 40, 90


def _num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return float(x)


def _int(x):
    return int(x) if isinstance(x, int) and not isinstance(x, bool) and abs(x) < 1000 else None


def _str(x, n):
    return str(x)[:n] if isinstance(x, (str, int, float)) and not isinstance(x, bool) else ""


def _read_json(path, cap=MAX_JSON):
    try:
        if os.path.islink(path) or os.path.getsize(path) > cap:
            return None
        with open(path, "r", encoding="utf-8") as fh:
            return json.load(fh)
    except (OSError, ValueError):
        return None


def _read_text(path, cap=MAX_TEXT):
    try:
        if os.path.islink(path):
            return None
        with open(path, "r", encoding="utf-8", errors="strict") as fh:
            return fh.read(cap + 1)[:cap]
    except (OSError, ValueError):
        return None


def _jsonl(path):
    out = []
    try:
        if os.path.islink(path):
            return out
        with open(path, "r", encoding="utf-8") as fh:
            for i, ln in enumerate(fh):
                if i >= MAX_LINES:
                    break
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except (OSError, ValueError):
        pass
    return out


LATE_AFTER_UTC_HOUR = 12          # must equal src.brief.forward.LATE_AFTER_UTC_HOUR (tested)


def is_late(generated_utc):
    try:
        s = str(generated_utc)
        if len(s) < 13 or s[10] != "T":
            return None
        h = int(s[11:13])
        return None if not 0 <= h <= 23 else h >= LATE_AFTER_UTC_HOUR
    except (ValueError, TypeError):
        return None


def _hit(label, ret):
    if ret is None or label not in ("BULLISH", "BEARISH"):
        return None
    return (ret > 0) if label == "BULLISH" else (ret < 0)


def forward_table(base):
    """Same join as src.brief.forward.table (a test compares the two). Counts run over ALL logged rows (up to MAX_LINES lines read); only MAX_ROWS rows are displayed."""
    outs = {o.get("date"): o for o in _jsonl(os.path.join(base, "forward_outcomes.jsonl"))}
    rows, counts, basec = [], {}, {}
    log = sorted(_jsonl(os.path.join(base, "forward_log.jsonl")), key=lambda x: str(x.get("date")), reverse=True)
    for e in log:
        d = _str(e.get("date"), 10)
        if not DATE_RE.match(d):
            continue
        label = e.get("label") if e.get("label") in LABELS else None
        o = outs.get(e.get("date"))
        row = {"date": d, "label": label, "total": _int(e.get("total")), "confidence": e.get("confidence") if e.get("confidence") in CONFS else None,
               "btc_price": _num(e.get("btc_price")), "gold_paxg_price": _num(e.get("gold_paxg_price")), "generated_utc": _str(e.get("generated_utc"), 24), "late": is_late(e.get("generated_utc")), "scored": bool(o)}
        for name in ("BTC", "GOLD_PAXG"):
            a = (o or {}).get(name) if isinstance((o or {}).get(name), dict) else {}
            r = _num(a.get("ret_from_brief"))
            row[name] = {"ret_from_brief": r, "ret_cc": _num(a.get("ret_cc")), "max_up": _num(a.get("max_up")), "max_down": _num(a.get("max_down")), "hit": _hit(label, r)}
            if o:
                if r is not None:
                    b = basec.setdefault(name, {"n": 0, "up": 0})
                    b["n"] += 1
                    b["up"] += 1 if r > 0 else 0
                if label:
                    c = counts.setdefault(label, {}).setdefault(name, {"n": 0, "hits": 0})
                    if row[name]["hit"] is not None:
                        c["n"] += 1
                        c["hits"] += 1 if row[name]["hit"] else 0
        rows.append(row)
    return {"rows": rows[:MAX_ROWS], "counts": counts, "base": basec, "logged": len(rows), "scored": sum(1 for r in rows if r["scored"])}


class BriefView:
    def __init__(self, base=BRIEF_DIR, now=time.time):
        self.base, self._now = base, now

    def _latest(self):
        try:
            names = sorted(n for n in os.listdir(self.base) if DATE_RE.match(n) and os.path.isdir(os.path.join(self.base, n)) and not os.path.islink(os.path.join(self.base, n)))
        except OSError:
            return None
        return names[-1] if names else None

    def get(self):
        fwd = forward_table(self.base)
        day = self._latest()
        if day is None:
            return {"present": False, "message": "No brief yet. Start it in a terminal: python3 -I scripts/macro_brief.py (from the repo root). This tab only displays what it writes.", "forward": fwd}
        d = os.path.join(self.base, day)
        sc = _read_json(os.path.join(d, "score.json"))
        if not isinstance(sc, dict) or sc.get("label") not in LABELS or _int(sc.get("total")) is None:
            return {"present": False, "message": "The latest brief folder (%s) has no readable score.json." % day, "forward": fwd}
        comps = []
        raw = sc.get("components") if isinstance(sc.get("components"), dict) else {}
        for k in ORDER:
            c = raw.get(k) if isinstance(raw.get(k), dict) else {}
            comps.append({"name": k, "value": _num(c.get("value")), "mapped": _int(c.get("mapped")) or 0, "available": c.get("available") is True, "as_of": _str(c.get("as_of"), 40),
                          "detail": _str(c.get("detail"), 200), "rule": _str(c.get("rule"), 300)})
        met = _read_json(os.path.join(d, "metrics.json")) or {}
        prices = {}
        for name, p in (met.get("prices") or {}).items() if isinstance(met.get("prices"), dict) else []:
            if name in ("BTC", "GOLD_PAXG") and isinstance(p, dict) and p.get("ok") is True:
                prices[name] = {"price": _num(p.get("price")), "prev_close": _num(p.get("prev_close")), "change": _num(p.get("change_vs_prev_close")), "note": _str(p.get("note"), 200)}
        ev = met.get("events") if isinstance(met.get("events"), dict) else {}
        evs = lambda rows: [{"label": _str(e.get("label"), 80), "release_utc": _str(e.get("release_utc"), 24)} for e in (rows if isinstance(rows, list) else [])[:8] if isinstance(e, dict)]
        radar = {}
        for name, r in (met.get("levels") or {}).items() if isinstance(met.get("levels"), dict) else []:
            if name in ("BTC", "GOLD_PAXG") and isinstance(r, dict):
                def lv(rows):
                    return [{"tf": _str(x.get("tf"), 4), "tier": _str(x.get("tier"), 10), "top": _num(x.get("top")), "bottom": _num(x.get("bottom")), "distance_pct": _num(x.get("distance_pct"))}
                            for x in (rows if isinstance(rows, list) else [])[:3] if isinstance(x, dict)]
                radar[name] = {"ok": r.get("ok") is True, "error": _str(r.get("error"), 200), "price": _num(r.get("price")), "stale": r.get("stale") is True,
                               "above": lv(r.get("above")), "below": lv(r.get("below")), "inside": lv(r.get("inside"))}
        itj = _read_json(os.path.join(d, "items.json")) or {}
        items = []
        for it in (itj.get("items") if isinstance(itj.get("items"), list) else []):
            if not isinstance(it, dict) or not isinstance(it.get("url"), str) or not it["url"].startswith("https://") or len(it["url"]) > 600:
                continue
            tags = [_str(t, 30) for t in it.get("tags", [])[:12]] if isinstance(it.get("tags"), list) else []
            items.append({"title": _str(it.get("title"), 300), "source": _str(it.get("source"), 80), "url": it["url"], "published_utc": _str(it.get("published_utc"), 24), "age_h": _num(it.get("age_h")),
                          "tags": tags, "rank": _num(it.get("rank")) or 0, "trusted": it.get("trusted_source") is True})
        items.sort(key=lambda x: x["published_utc"], reverse=True)
        items = sorted(items, key=lambda x: -x["rank"])[:MAX_ITEMS]          # stable: best rank first, newest first within a rank
        narrative = _read_text(os.path.join(d, "brief.md"))
        summary = _read_text(os.path.join(d, "summary.md"))
        today = time.strftime("%Y-%m-%d", time.gmtime(self._now()))
        return {"present": True, "date": day, "isToday": day == today, "version": _str(sc.get("version"), 8), "label": sc["label"], "total": _int(sc["total"]), "maxAbs": _int(sc.get("max_abs")) or 7,
                "confidence": sc.get("confidence") if sc.get("confidence") in CONFS else "LOW", "available": _int(sc.get("available")), "components": comps,
                "disclaimer": _str(sc.get("disclaimer"), 300), "asof": _str(met.get("asof_utc"), 24), "prices": prices,
                "events": {"covered": ev.get("covered") is True, "today": evs(ev.get("today")), "tomorrow": evs(ev.get("tomorrow"))},
                "funding": _num((met.get("funding") or {}).get("avg9")) if isinstance(met.get("funding"), dict) else None, "levels": radar,
                "items": items, "narrative": narrative, "summary": summary if narrative is None else None, "forward": fwd,
                "note": "Information only. The score is a rule-based summary of macro conditions, not a forecast. No predictive value is claimed; the hit table is forward and has a tiny n."}
