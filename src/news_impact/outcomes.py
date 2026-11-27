"""Look-back of the news-impact scores (decision D53): the realised BTC move over 1 h / 4 h / 24 h after each story, from Binance 1h candles, NEVER from before 2026-10-01 (the data floor: the
sealed research holdout ends 2026-09-30, and nothing before the floor is ever requested or used). A forward log: outcomes are appended to data/news_impact/outcomes.jsonl once each horizon has fully
elapsed. Google News RSS only holds recent stories, so the look-back starts when the worker first ran; nothing older is backfilled.
Entry price = the OPEN of the first 1h candle that starts at or after the publish time (a reader could not have acted earlier, and the move before the story is not credited to it). Exit price =
the CLOSE of the candle that ends exactly `horizon` hours after that entry. LIVE CONTEXT ONLY, model judgement, UNTESTED. Python 3.9 compatible."""
import calendar
import json
import math
from urllib.parse import urlencode

from src.brief import net

FLOOR_TS = calendar.timegm((2026, 10, 1, 0, 0, 0))
KLINES = "https://api.binance.com/api/v3/klines"
HORIZON_H = {"1h": 1, "4h": 4, "24h": 24}
PAGE = 1000


def default_fetch():
    return net.make_fetch(30, tries=1, timeout=8)


def entry_start(ts):
    """First whole-hour boundary at or after the publish time."""
    t = int(math.ceil(ts))
    return t if t % 3600 == 0 else t + (3600 - t % 3600)


def fetch_hourly(fetch, start_ts, now, pages=3):
    """-> {open_ts: (open, close)} for 1h candles from start_ts (never before FLOOR_TS) up to now. Raises ValueError on a bad answer."""
    start = max(int(start_ts), FLOOR_TS)
    out = {}
    for _ in range(pages):
        d = json.loads(fetch(KLINES + "?" + urlencode({"symbol": "BTCUSDT", "interval": "1h", "startTime": start * 1000, "limit": PAGE})).decode("utf-8"))
        if not isinstance(d, list):
            raise ValueError("unexpected shape")
        last = None
        for k in d:
            t, o, c = int(k[0]) // 1000, float(k[1]), float(k[4])
            if t < FLOOR_TS or not (math.isfinite(o) and math.isfinite(c)) or o <= 0 or c <= 0:
                continue
            out[t] = (o, c)
            last = t
        if len(d) < PAGE or last is None or last + 3600 >= now:
            break
        start = last + 3600
    return out


def compute(rec, candles, now, have=()):
    """Outcome rows for one scored story, one per horizon that has fully elapsed and is not in `have` (a set of horizons already logged). Nothing for a story published before the floor."""
    ts = rec.get("ts")
    if isinstance(ts, bool) or not isinstance(ts, (int, float)) or ts < FLOOR_TS:
        return []
    e = entry_start(ts)
    if e not in candles:
        return []
    px0, rows = candles[e][0], []
    for name, h in sorted(HORIZON_H.items(), key=lambda kv: kv[1]):
        if name in have:
            continue
        last_start = e + (h - 1) * 3600
        if last_start + 3600 > now or last_start not in candles:
            continue
        px1 = candles[last_start][1]
        rows.append({"id": rec["id"], "horizon": name, "ts": ts, "entryTs": e, "entryPx": px0, "exitTs": last_start + 3600, "exitPx": px1, "ret": px1 / px0 - 1.0, "loggedAt": int(now)})
    return rows


def pending_start(recs, done, now):
    """Earliest entry hour among stories that still miss an elapsed horizon (so only the needed candles are fetched), or None."""
    best = None
    for r in recs:
        ts = r.get("ts")
        if isinstance(ts, bool) or not isinstance(ts, (int, float)) or ts < FLOOR_TS:
            continue
        e = entry_start(ts)
        miss = [n for n, h in HORIZON_H.items() if n not in done.get(r["id"], ()) and e + h * 3600 <= now]
        if miss and (best is None or e < best):
            best = e
    return best


def hit_rates(scores, outcome_rows):
    """Per scorer ('claude', 'rules'): for stories with a direction (not 0), compare the sign of the realised move over the story's OWN predicted horizon with the predicted direction.
    -> {scorer: {n, right, hitRate, meanUp, nUp, meanDown, nDown, baseUp}}; baseUp is the share of ALL scored stories of that scorer (any direction) whose BTC move over their horizon was up,
    so a 'bullish' hit rate can be compared with the plain upward drift of the period. Means are in percent."""
    by = {}
    for o in outcome_rows:
        by[(o.get("id"), o.get("horizon"))] = o.get("ret")
    out = {}
    for sc in ("claude", "rules"):
        n = right = nu = nd = 0
        su = sd = 0.0
        allm, allup = 0, 0
        for r in scores.values():
            if r.get("scorer") != sc:
                continue
            ret = by.get((r.get("id"), r.get("horizon")))
            if not isinstance(ret, (int, float)) or isinstance(ret, bool) or not math.isfinite(ret):
                continue
            allm += 1
            allup += 1 if ret > 0 else 0
            d = r.get("direction")
            if d not in (-1, 1):
                continue
            n += 1
            right += 1 if (ret > 0 and d == 1) or (ret < 0 and d == -1) else 0
            if d == 1:
                nu += 1
                su += ret
            else:
                nd += 1
                sd += ret
        out[sc] = {"n": n, "right": right, "hitRate": (right / n) if n else None, "meanUp": (su / nu * 100) if nu else None, "nUp": nu, "meanDown": (sd / nd * 100) if nd else None, "nDown": nd,
                   "baseUp": (allup / allm) if allm else None, "nAll": allm}
    return out
