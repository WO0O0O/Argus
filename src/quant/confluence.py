"""EXPLORATORY, DESCRIPTIVE comparison (Q2, D58): do SR channels that contain the volume-profile POC or an HVN ("high confluence") bounce more on their FIRST touch of a day than channels that contain
neither? NOT A TRIAL: nothing is written to the trial ledger, there is no strategy, no costs, no equity curve; every number is labelled "In-sample, not proven".

Everything is fixed in config/quant_q2.json before the first run (confluence.study). Method, per UTC day D of the window:
  1. The channels are those a trader could know at 00:00 UTC of D (src/radar/channels.py and score.py, research-safe, as in src/radar/study.py).
  2. The volume profile is built from the 1-minute bars of the 5 days BEFORE D (nothing from D). Both are held fixed through D.
  3. Each channel gets a confluence score (src/quant/volprofile.score_channel): HIGH, MID or NONE.
  4. Touches use the radar's own ChannelWatch state machine on 1-minute bars (2 hour debounce, TOUCH only); only the FIRST touch of a channel in the day is an event.
  5. Outcome = signed move in the bounce direction from the touch bar's close to the close h minutes later (bps); a hit is a move above zero. A window with a data gap is skipped.
  6. Compare HIGH with NONE (MID is shown, not compared): hit-rate difference and mean difference, with an epoch-week (Thursday to Wednesday UTC) block bootstrap 95% interval.
This module takes arrays in, returns numbers out. It opens no file and imports no replay, app or network code; the caller (app/quant.py) reads only allowed months through the ReplayStore.
"""
import random
from bisect import bisect_left

from src.radar import channels as chn
from src.radar import score as sc
from src.radar import touch as tc

from . import volprofile as vp

DAY = 86400


def _hours_ok(ts):
    return 8 <= (ts % DAY) // 3600 < 17                  # the 08:00-17:00 UTC trading window


def run(daily, mins, first_day, last_day, cfg, progress=None):
    """daily: closed daily rows (day_start, o, h, l, c), any superset before the window; mins: {ts, lo, hi, cl, vol} ascending arrays that cover [first_day - lookback, last_day + 1 day).
    Days first_day .. last_day inclusive (day starts). Returns the raw events and counts; summarise() turns them into the comparison table."""
    st, deb = cfg["study"], tc.DEFAULT_DEBOUNCE_S
    ts, lo, hi, cl, vol = mins["ts"], mins["lo"], mins["hi"], mins["cl"], mins["vol"]
    series = chn.analyse_all(daily)
    hz = st["horizons"]
    watches = {}
    events = []                                           # (week, group, hours08_17, direction, {h: bps})
    counts = {"days": 0, "channelDays": {"HIGH": 0, "MID": 0, "NONE": 0}, "noProfileDays": 0, "skippedNoForward": 0}
    d0 = first_day
    di = 0
    while d0 <= last_day:
        i0, i1 = bisect_left(ts, d0), bisect_left(ts, d0 + DAY)
        j0 = bisect_left(ts, d0 - st["lookback"] * DAY)
        real = sc.score_channels(chn.channels_at(series, d0))
        if i1 - i0 < 2 or not real:
            d0 += DAY
            continue
        bars = [(ts[j], 0.0, hi[j], lo[j], cl[j], vol[j]) for j in range(j0, i0)]
        prof = vp.profile(bars, cfg) if len(bars) >= st["lookback"] * 1000 else None          # at least about 70% of the minutes must exist
        if prof is None:
            counts["noProfileDays"] += 1
            d0 += DAY
            continue
        counts["days"] += 1
        dmin, dmax = min(lo[i0:i1]), max(hi[i0:i1])
        keep = {}
        week = d0 // DAY // 7
        for s in real:
            k = tc.key_of(s)
            w = watches.get(k) or tc.ChannelWatch(s.top, s.bottom)
            keep[k] = w
            score, _p, _h = vp.score_channel(s.top, s.bottom, prof, cfg)
            grp = vp.tier_of_score(score, cfg)
            counts["channelDays"][grp] += 1
            if dmin > s.top:
                w.state = tc.ABOVE
                continue
            if dmax < s.bottom:
                w.state = tc.BELOW
                continue
            state, got = w.state, False
            for j in range(i0, i1):
                z = tc.ABOVE if lo[j] > s.top else (tc.BELOW if hi[j] < s.bottom else tc.IN)
                if z == state:
                    continue
                r = w.feed(ts[j], lo[j], hi[j], cl[j], deb)
                state = w.state
                if got or r is None or r[0] != "TOUCH":
                    continue
                got = True                                  # the first touch of the day; the loop keeps running so the watch state stays right
                moves = {}
                for h in hz:
                    jf = j + h
                    if jf >= len(ts) or ts[jf] != ts[j] + 60 * h:
                        counts["skippedNoForward"] += 1
                        continue
                    m = (cl[jf] / cl[j] - 1.0) * 1e4
                    moves[h] = -m if r[1] == "short" else m
                if moves:
                    events.append((week, grp, _hours_ok(ts[j]), r[1], moves))
        watches = keep
        di += 1
        if progress and di % 50 == 0:
            progress(di)
        d0 += DAY
    return {"events": events, "counts": counts}


def _cell(events, grp, h, hours):
    xs = [(e[0], e[4][h]) for e in events if e[1] == grp and h in e[4] and (hours == "all" or e[2])]
    return xs


def _stats(xs):
    n = len(xs)
    if not n:
        return {"n": 0, "hit": None, "meanBps": None}
    return {"n": n, "hit": sum(1 for _w, x in xs if x > 0) / float(n), "meanBps": sum(x for _w, x in xs) / n}


def summarise(res, cfg):
    """-> the table: per (hours, horizon) the HIGH, MID and NONE cells and the HIGH-minus-NONE differences with week-block bootstrap 95% intervals."""
    st = cfg["study"]
    ev = res["events"]
    weeks = sorted(set(e[0] for e in ev))
    rng = random.Random(st["seed"])
    idx = dict((w, i) for i, w in enumerate(weeks))
    W = len(weeks)
    mults = []
    for _ in range(st["boot"] if W else 0):
        m = [0] * W
        for _k in range(W):
            m[rng.randrange(W)] += 1
        mults.append(m)
    rows = []
    for hours in ("all", "08-17"):
        for h in st["horizons"]:
            cell = {}
            per = {}
            for g in ("HIGH", "MID", "NONE"):
                xs = _cell(ev, g, h, "all" if hours == "all" else "h")
                cell[g] = _stats(xs)
                a = [[0, 0, 0.0] for _ in range(W)]
                for w, x in xs:
                    r = a[idx[w]]
                    r[0] += 1
                    r[1] += 1 if x > 0 else 0
                    r[2] += x
                per[g] = a
            row = {"hours": hours, "horizonMin": h, "high": cell["HIGH"], "mid": cell["MID"], "none": cell["NONE"], "primary": bool(h == st["primary_h"] and hours == "all"),
                   "interpretable": bool(cell["HIGH"]["n"] >= st["min_events"] and cell["NONE"]["n"] >= st["min_events"]), "diffHit": None, "diffMeanBps": None, "diffHitCi95": None, "diffMeanBpsCi95": None}
            if cell["HIGH"]["n"] and cell["NONE"]["n"]:
                row["diffHit"] = cell["HIGH"]["hit"] - cell["NONE"]["hit"]
                row["diffMeanBps"] = cell["HIGH"]["meanBps"] - cell["NONE"]["meanBps"]
                dh, dm = [], []
                for m in mults:
                    s = {}
                    for g in ("HIGH", "NONE"):
                        n = p = t = 0
                        for i, mi in enumerate(m):
                            if mi:
                                r = per[g][i]
                                n += mi * r[0]
                                p += mi * r[1]
                                t += mi * r[2]
                        s[g] = (n, p, t)
                    if s["HIGH"][0] and s["NONE"][0]:
                        dh.append(s["HIGH"][1] / float(s["HIGH"][0]) - s["NONE"][1] / float(s["NONE"][0]))
                        dm.append(s["HIGH"][2] / s["HIGH"][0] - s["NONE"][2] / s["NONE"][0])
                if len(dh) >= max(20, len(mults) // 2):
                    dh.sort()
                    dm.sort()
                    a, b = int(0.025 * len(dh)), int(0.975 * len(dh)) - 1
                    row["diffHitCi95"] = [dh[a], dh[b]]
                    row["diffMeanBpsCi95"] = [dm[a], dm[b]]
            rows.append(row)
    return {"rows": rows, "weeks": W, "eventsTotal": len(ev), "counts": res["counts"]}
