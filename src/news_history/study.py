"""The news-history study (decision D56). DESCRIPTIVE, NOT A TESTED SIGNAL.

Entry. precision "minute" (scheduled releases such as CPI and FOMC, exact release minute known): the entry is the OPEN OF THAT MINUTE, and 1h/4h/24h windows are built from 1-minute candles on an hourly grid anchored at that minute-of-hour (a 12:30 event uses 12:30-13:30, ...). precision "hour"/"day": the first hourly candle at or after the event time (hour grid). Each event result says which method it used.
Return over horizon H hours = ln(close of the last bar / open of the entry bar), bars [k, k+H-1] on the event's own grid.
z = (return - mean) / sd of the same-horizon returns of every start on the SAME grid (same minute-of-hour) in the 30 days before the entry bar whose horizon had already ended (start j <= k-H, j >= k-720), so no look-ahead; sample sd, at least 360 valid starts.
An event AFFECTED BTC on a horizon if |z| >= 2. The base rates are the share of ALL starts on the same grid from 2020-01-01 to the seal with |z| >= 2 (plain), and the same share restricted to the same UTC hour of day as the event (the rate the ratio rule uses).
Statistics use only events with outcome_in_headline false, and only the FIRST event of any run of same-category events whose 24h windows overlap (cluster-adjusted n; raw n is reported beside it).
INDEPENDENCE CAVEAT: the collapse is within a category only. CPI and FOMC events on the same or adjacent day are NOT collapsed into each other, so the pooled scheduled group (n = 114) and ALL (n = 217) are less independent than their n suggests.
Sealed guard: pre-seal data is loaded only up to SEAL_START (a horizon that would end after it gets no value); events from SEAL_END on use their own window that starts at or after SEAL_END (no baseline, no z, if the 30-day
baseline would start before it). All candles come through src.replay.store via hourly.load_hourly. Python 3.9 compatible, standard library only."""
import calendar
import math
import time

from src.replay import windows as W
from . import hourly
from .schema import CATEGORIES, group_of

HOUR = 3600
HORIZONS = (1, 4, 24)
BASELINE_H = 720            # 30 days of hourly starts
MIN_BASELINE = 360
Z_HIT = 2.0
THIN_N = 8
RATIO_MIN = 1.5
DATA_START = calendar.timegm((2019, 11, 1, 0, 0, 0))
BASE_START = calendar.timegm((2020, 1, 1, 0, 0, 0))


class Series:
    """Hourly bars on a regular grid [t0, t1). Missing bars are None."""

    def __init__(self, bars, t0, t1):
        self.t0, self.t1 = t0, t1
        n = (t1 - t0) // HOUR
        self.n = n
        self.o = [None] * n
        self.c = [None] * n
        for ts, (o, c) in bars.items():
            if t0 <= ts < t1:
                self.o[(ts - t0) // HOUR] = o
                self.c[(ts - t0) // HOUR] = c
        self._ret, self._pre = {}, {}

    def ret(self, h):
        """Log return of the window starting at each index (None where a candle is missing or the window runs past the end)."""
        if h not in self._ret:
            r = [None] * self.n
            for k in range(self.n - h + 1):
                o, c = self.o[k], self.c[k + h - 1]
                if o and c and o > 0 and c > 0:
                    r[k] = math.log(c / o)
            self._ret[h] = r
        return self._ret[h]

    def _prefix(self, h):
        if h not in self._pre:
            r = self.ret(h)
            p1, p2, pc = [0.0], [0.0], [0]
            for v in r:
                p1.append(p1[-1] + (v or 0.0))
                p2.append(p2[-1] + (v * v if v is not None else 0.0))
                pc.append(pc[-1] + (1 if v is not None else 0))
            self._pre[h] = (p1, p2, pc)
        return self._pre[h]

    def baseline(self, k, h):
        """(mean, sd, n) of same-horizon returns for starts j in [k-720, k-h] (their windows ended before bar k). None if the window is not fully inside the series or has too few values."""
        lo, hi = k - BASELINE_H, k - h
        if lo < 0 or hi < lo:
            return None
        p1, p2, pc = self._prefix(h)
        n = pc[hi + 1] - pc[lo]
        if n < MIN_BASELINE:
            return None
        s1, s2 = p1[hi + 1] - p1[lo], p2[hi + 1] - p2[lo]
        mean = s1 / n
        var = (s2 - n * mean * mean) / (n - 1)
        if var <= 1e-18:
            return None
        return mean, math.sqrt(var), n

    def z_at(self, k, h):
        """(simple return, z, baseline n) for the window starting at index k, or (None, None, 0)."""
        if k < 0 or k >= self.n:
            return None, None, 0
        r = self.ret(h)[k]
        if r is None:
            return None, None, 0
        b = self.baseline(k, h)
        simple = math.exp(r) - 1.0
        if b is None:
            return simple, None, 0
        return simple, (r - b[0]) / b[1], b[2]


def entry_hour(ts):
    """First hourly candle start at or after the event."""
    return -(-ts // HOUR) * HOUR


def entry_of(ev):
    """(entry timestamp, grid offset in seconds, method label). Minute-precise events enter at their own minute; the rest at the next whole hour."""
    if ev["precision"] == "minute":
        return ev["ts"], ev["ts"] % HOUR, "minute_open"
    return entry_hour(ev["ts"]), 0, "hour_open"


def pre_series(store, off, counter=None):
    """The pre-seal Series on the grid with minute-of-hour offset `off` seconds: bars start at DATA_START + off + n*3600 and END at or before SEAL_START."""
    t0 = DATA_START + off
    last_start = ((W.SEAL_START - HOUR - off) // HOUR) * HOUR + off
    t1 = last_start + HOUR
    return Series(hourly.load_hourly(store, t0, t1, counter), t0, t1)


def event_result(ev, pre_by_off, store, now, counter=None):
    """pre_by_off: {offset seconds: pre-seal Series}. Returns the per-event dict; never reads a sealed candle."""
    k0_ts, off, method = entry_of(ev)
    res = {"id": ev["id"], "ts": ev["ts"], "category": ev["category"], "group": group_of(ev["category"]), "precision": ev["precision"], "method": method, "offset_min": off // 60,
           "outcome_in_headline": bool(ev.get("outcome_in_headline")), "entry_ts": k0_ts, "h": {}}
    series, k = None, None
    pre = pre_by_off.get(off)
    if k0_ts < W.SEAL_START and pre is not None:
        series, k = pre, (k0_ts - pre.t0) // HOUR
    elif k0_ts >= W.SEAL_END:
        t0 = k0_ts - (BASELINE_H + 1) * HOUR
        if t0 >= W.SEAL_END:
            t1 = min(k0_ts + (max(HORIZONS) + 1) * HOUR, ((int(now) - off) // HOUR) * HOUR + off)
            if t1 > k0_ts:
                series, k = Series(hourly.load_hourly(store, t0, t1, counter), t0, t1), BASELINE_H + 1
    for h in HORIZONS:
        key = "%dh" % h
        if series is None:
            res["h"][key] = {"ret_pct": None, "z": None, "hit": None, "dir": None, "n_base": 0}
            continue
        simple, z, nb = series.z_at(k, h)
        hit = None if z is None else abs(z) >= Z_HIT
        d = None if z is None else (1 if z > 0 else -1 if z < 0 else 0)
        res["h"][key] = {"ret_pct": None if simple is None else round(simple * 100, 4), "z": None if z is None else round(z, 4), "hit": hit, "dir": d, "n_base": nb}
    return res


def mark_clusters(results):
    """Sets r['in_stats'] and r['excluded'] ('outcome_in_headline', 'cluster' or None) on every result, in place. Within a category an event whose entry lies inside the 24h window of the
    last KEPT event of that category is collapsed into it (the first one is kept); events whose headline embedded a BTC outcome never count and never head a cluster."""
    heads = {}
    for r in sorted(results, key=lambda r: (r["entry_ts"], r["id"])):
        r["cluster_head"] = None
        if r["outcome_in_headline"]:
            r["in_stats"], r["excluded"] = False, "outcome_in_headline"
            continue
        head = heads.get(r["category"])
        if head is not None and r["entry_ts"] < head[0] + max(HORIZONS) * HOUR:
            r["in_stats"], r["excluded"], r["cluster_head"] = False, "cluster", head[1]
            continue
        heads[r["category"]] = (r["entry_ts"], r["id"])
        r["in_stats"], r["excluded"] = True, None
    return results


def base_rates(pre):
    """Share of all starts on this Series' grid from 2020-01-01 on with |z| >= 2, per horizon (same z definition as the events), plus the share for each UTC hour of day."""
    out = {}
    first = max(BASELINE_H, (BASE_START - pre.t0) // HOUR)
    for h in HORIZONS:
        n = up = dn = 0
        hn, hh = [0] * 24, [0] * 24
        r = pre.ret(h)
        for k in range(first, pre.n - h + 1):
            if r[k] is None:
                continue
            b = pre.baseline(k, h)
            if b is None:
                continue
            z = (r[k] - b[0]) / b[1]
            n += 1
            hr = ((pre.t0 + k * HOUR) // HOUR) % 24
            hn[hr] += 1
            if z >= Z_HIT:
                up += 1
                hh[hr] += 1
            elif z <= -Z_HIT:
                dn += 1
                hh[hr] += 1
        out["%dh" % h] = {"n": n, "share": (up + dn) / n if n else None, "share_up": up / n if n else None, "share_down": dn / n if n else None,
                          "share_by_utc_hour": [round(hh[i] / hn[i], 4) if hn[i] else None for i in range(24)]}
    return out


def binom_tail(n, k, p):
    """P(X >= k) for X ~ Binomial(n, p), exact."""
    if k <= 0:
        return 1.0
    return sum(math.comb(n, i) * (p ** i) * ((1 - p) ** (n - i)) for i in range(k, n + 1))


def _row(evs, group, base_by_off):
    """One statistics row. evs: all results of the set; the statistics use only those with in_stats. n_raw counts every event with a value, n the cluster-adjusted ones."""
    st = [r for r in evs if r.get("in_stats")]
    row = {"group": group, "n_events_raw": len(evs), "n_events": len(st), "n_excluded_outcome": sum(1 for r in evs if r.get("excluded") == "outcome_in_headline"),
           "n_cluster_collapsed": sum(1 for r in evs if r.get("excluded") == "cluster"), "thin": len(st) < THIN_N,
           "n_minute_precise": sum(1 for r in st if r["precision"] == "minute"), "n_hour_precise": sum(1 for r in st if r["precision"] == "hour"), "h": {}}
    for h in HORIZONS:
        key = "%dh" % h
        n_raw = sum(1 for r in evs if r["h"][key]["z"] is not None)
        have = [r for r in st if r["h"][key]["z"] is not None]
        zs = [r["h"][key]["z"] for r in have]
        hits = [z for z in zs if abs(z) >= Z_HIT]
        n = len(zs)
        plain = [base_by_off[r["offset_min"] * 60][key]["share"] for r in have]
        tods = [base_by_off[r["offset_min"] * 60][key]["share_by_utc_hour"][(r["entry_ts"] // HOUR) % 24] for r in have]
        tods = [t for t in tods if t is not None]
        br = sum(plain) / len(plain) if plain else None
        tod = sum(tods) / len(tods) if tods else None
        share = len(hits) / n if n else None
        meets = bool(n >= THIN_N and share is not None and tod and share >= RATIO_MIN * tod - 1e-12)
        row["h"][key] = {"n_raw": n_raw, "n": n, "mean_z": round(sum(zs) / n, 4) if n else None, "n_hit": len(hits), "share_hit": None if share is None else round(share, 4),
                         "n_up": sum(1 for z in hits if z > 0), "n_down": sum(1 for z in hits if z < 0),
                         "base_rate": None if br is None else round(br, 4), "ratio": round(share / br, 3) if (share is not None and br) else None,
                         "base_rate_same_utc_hour": None if tod is None else round(tod, 4), "ratio_same_utc_hour": round(share / tod, 3) if (share is not None and tod) else None,
                         "p_binom": round(binom_tail(n, len(hits), tod), 5) if (n and tod) else None,
                         "meets_ratio_rule": meets, "qualifies": bool(meets and group == "scheduled")}
    row["meets_ratio_rule"] = any(row["h"][k]["meets_ratio_rule"] for k in row["h"])
    row["qualifies"] = any(row["h"][k]["qualifies"] for k in row["h"])
    return row


def aggregate(results, base_by_off, categories, only=None):
    """Per category (plus ALL) and per horizon: raw and cluster-adjusted n, mean z, hits, share, sign split, plain and same-UTC-hour base rates, ratio, exact binomial tail, thin flag.
    qualifies = n >= THIN_N and share_hit >= 1.5 x the SAME-UTC-HOUR base rate on some horizon AND the category is a SCHEDULED one; curated categories never qualify (meets_ratio_rule is shown for them, descriptive only).
    results must have been through mark_clusters. only: optional predicate to restrict the events (e.g. time-precise ones)."""
    pool = [r for r in results if only is None or only(r)]
    rows = {}
    for cat in list(categories) + ["ALL"]:
        evs = [r for r in pool if cat == "ALL" or r["category"] == cat]
        grp = "mixed" if cat == "ALL" else group_of(cat)
        rows[cat] = _row(evs, grp, base_by_off)
        if cat == "ALL":
            rows[cat]["qualifies"] = False
            for v in rows[cat]["h"].values():
                v["qualifies"] = False
    return rows


def by_group(results, base_by_off):
    return {g: _row([r for r in results if r["group"] == g], g, base_by_off) for g in ("scheduled", "curated")}


def _sealed_files_opened(store):
    n = 0
    for p in store.opened:
        base = p.rsplit("BTCUSDT_1m_", 1)[-1][:7]
        try:
            y, m = int(base[:4]), int(base[5:7])
        except ValueError:
            continue
        a, b = hourly.month_bounds(y, m)
        if W.overlaps_sealed(a, b):
            n += 1
    return n


def run(events, store, now=None):
    """Full study. events: validated events (schema.load_events). store: a ReplayStore. Returns the study.json dict."""
    now = time.time() if now is None else now
    counter = hourly.new_counter()
    offs = sorted({entry_of(e)[1] for e in events} | {0})
    pre_by_off = {off: pre_series(store, off, counter) for off in offs}
    results = [event_result(e, pre_by_off, store, now, counter) for e in events]
    mark_clusters(results)
    base_by_off = {off: base_rates(s) for off, s in pre_by_off.items()}
    time_precise = lambda r: r["precision"] in ("minute", "hour")   # noqa: E731
    return {
        "version": 2, "label": "DESCRIPTIVE ONLY: what BTC did around news events versus its own normal volatility. SCHEDULED events (every CPI, every FOMC decision) are free of selection bias; CURATED events were hand-picked knowing BTC moved and are anecdotal. Not a tested signal; no trial was spent.",
        "method": {"entry": "minute-precise events: open of the event minute, windows built from 1-minute candles on a grid anchored at that minute-of-hour; hour/day events: open of the first hourly candle at or after the event time. Each event result names its method.",
                   "horizons_hours": list(HORIZONS), "return": "ln(close of last bar / open of entry bar)",
                   "z": "against the same-horizon returns of every start on the same grid (same minute-of-hour) in the 30 days before the entry bar (windows already ended, sample sd, at least %d values)" % MIN_BASELINE,
                   "hit": "|z| >= %.1f" % Z_HIT, "base_rate": "plain share of all starts on the same grid, 2020-01-01 to 2025-09-30, with |z| >= 2, same horizon, same z definition",
                   "base_rate_same_utc_hour": "mean, over the group's events, of the base rate of starts at the same UTC hour of day on the same grid (event hours cluster in US session hours, which are more volatile than the average hour). THE RATIO RULE USES THIS RATE.",
                   "ratio_rule": "qualifies = SCHEDULED category and n >= %d (cluster-adjusted) and share_hit >= %.1f x the same-UTC-hour base rate on any horizon; curated categories never qualify (meets_ratio_rule is shown for information)" % (THIN_N, RATIO_MIN),
                   "groups": {"scheduled": "every US CPI release and every scheduled FOMC decision from the official calendars, so the event list does not depend on what BTC did", "curated": "hand-picked by a session that knew BTC moved: hindsight risk, anecdotal, descriptive only"},
                   "exclusions": "events with outcome_in_headline true are excluded from every statistic; of same-category events whose 24h windows overlap only the first is kept (n_raw beside n)",
                   "thin": "n_events < %d" % THIN_N,
                   "caveat": "Event times of day are estimates unless precision is minute or hour; many events overlap other news; hourly z-scores are fat-tailed; p_binom assumes independent events (clustered curated events are not, and the cluster collapse is only a partial fix) and ignores that %d categories x 3 horizons were looked at. The cluster collapse works WITHIN a category only: a CPI release and an FOMC decision can fall on the same or on adjacent days (and share US-session hours and the same macro regime), so the pooled scheduled group (n = 114) and the ALL rows have fewer independent observations than n says, and their binomial tails are optimistic." % len(CATEGORIES)},
        "sealed": {"excluded": "2025-10-01 to 2026-09-30", "data_range": [DATA_START, W.SEAL_START], "rows_read_from_sealed": counter["rows_read_from_sealed"], "rows_loaded": counter["rows_loaded"],
                   "sealed_files_opened": _sealed_files_opened(store), "store_opened": len(store.opened), "grids_offset_min": [o // 60 for o in offs]},
        "base_rate": base_by_off[0],
        "base_rate_by_offset_min": {str(o // 60): b for o, b in base_by_off.items()},
        "by_group": by_group(results, base_by_off),
        "by_category": aggregate(results, base_by_off, CATEGORIES),
        "by_category_time_precise": aggregate(results, base_by_off, CATEGORIES, only=time_precise),
        "events": results,
    }
