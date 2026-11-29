"""Session volatility clock (Q2, D58). Pure standard library. For every UTC slot of the day (24 hours, or 96 quarter-hours): the median true range %, the median volume, the rate of large moves
and the mean share of the day's range, for all days, weekdays and weekends. DESCRIPTIVE and in-sample ("In-sample, not proven"); it shows VOLATILITY and VOLUME only, never the direction of an hour
(hour-of-day returns do not persist: Baur et al. 2019). Definitions are in config/quant_q2.json (clock section) and were written before any result.

Input: ascending closed bars [t, o, h, l, c, v] of ONE size (slot_minutes). A bar whose predecessor is not exactly one slot earlier has no true range (a gap is never bridged).
"""
import calendar
import math
import time

DAY = 86400


def _median(xs):
    n = len(xs)
    if not n:
        return None
    s = sorted(xs)
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def weekday_utc(t):
    """Monday = 0 ... Sunday = 6 (1970-01-01 was a Thursday)."""
    return (t // DAY + 3) % 7


def _nth_sunday(year, month, n):
    """Day of month of the n-th Sunday (n = 1 for the first)."""
    first = calendar.weekday(year, month, 1)            # Monday = 0
    return 1 + (6 - first) % 7 + 7 * (n - 1)


def us_dst(t):
    """True while the US observes daylight saving time at unix second t: second Sunday of March 07:00 UTC (02:00 EST) to first Sunday of November 06:00 UTC (02:00 EDT)."""
    y = time.gmtime(t).tm_year
    start = calendar.timegm((y, 3, _nth_sunday(y, 3, 2), 7, 0, 0))
    end = calendar.timegm((y, 11, _nth_sunday(y, 11, 1), 6, 0, 0))
    return start <= t < end


def us_open_utc(t):
    """The US cash-market open as 'HH:MM' UTC on the day of t: 13:30 in US summer time, 14:30 in winter."""
    return "13:30" if us_dst(t // DAY * DAY + 12 * 3600) else "14:30"


def _last_sunday(year, month):
    """Day of month of the last Sunday."""
    last = calendar.monthrange(year, month)[1]
    return last - (calendar.weekday(year, month, last) + 1) % 7


def uk_dst(t):
    """True while the UK is on British Summer Time at unix second t: last Sunday of March 01:00 UTC to last Sunday of October 01:00 UTC."""
    y = time.gmtime(t).tm_year
    start = calendar.timegm((y, 3, _last_sunday(y, 3), 1, 0, 0))
    end = calendar.timegm((y, 10, _last_sunday(y, 10), 1, 0, 0))
    return start <= t < end


def london_fix_utc(t):
    """The WM/Reuters 4 pm fix as 'HH:MM' UTC on the day of t: 16:00 London time, so 15:00 UTC in British Summer Time and 16:00 UTC in winter (GMT)."""
    return "15:00" if uk_dst(t // DAY * DAY + 12 * 3600) else "16:00"


def marks(now, cfg_raw):
    """The reference marks for the clock as of `now` (unix seconds): Asia span, US open (DST aware), London fix, funding times."""
    c = cfg_raw["clock"]
    return {"asia": list(c["asia_utc"]), "usOpen": us_open_utc(now), "usOpenOther": "14:30" if us_open_utc(now) == "13:30" else "13:30", "usDst": us_dst(now),
            "londonFix": london_fix_utc(now), "londonFixOther": "16:00" if london_fix_utc(now) == "15:00" else "15:00", "ukDst": uk_dst(now), "londonFixNote": c["london_fix_note"], "funding": list(c["funding_utc"])}


def _tr_pct(bar, prev_close):
    return (max(bar[2], prev_close) - min(bar[3], prev_close)) / prev_close * 100.0


def analyse(bars, slot_minutes, cfg):
    """bars: ascending [t,o,h,l,c,v] of slot_minutes. cfg = q2config.load(). Returns the clock body (slots list plus a summary)."""
    step = slot_minutes * 60
    per_day = DAY // step
    c = cfg["clock"]
    z_mult, weekend, min_days = c["z"], set(c["weekend"]), c["min_days"]
    rows = []                                           # (t, tr%, log return, volume)
    for i in range(1, len(bars)):
        b, p = bars[i], bars[i - 1]
        if b[0] - p[0] != step or p[4] <= 0 or b[4] <= 0:
            continue
        rows.append((b[0], _tr_pct(b, p[4]), math.log(b[4] / p[4]), b[5]))
    n_ret = len(rows)
    sd = math.sqrt(sum(r[2] * r[2] for r in rows) / n_ret) if n_ret else 0.0
    thr = z_mult * sd
    cells = {}                                          # (slot, group) -> {tr: [], vol: [], big: n, share: [] }
    days = {}
    for t, tr, ret, vol in rows:
        slot = (t % DAY) // step
        grp = "weekend" if weekday_utc(t) in weekend else "weekday"
        days.setdefault(t // DAY, {})[slot] = tr
        for g in ("all", grp):
            x = cells.setdefault((slot, g), {"tr": [], "vol": [], "big": 0, "share": []})
            x["tr"].append(tr)
            x["vol"].append(vol)
            if thr > 0 and abs(ret) >= thr:
                x["big"] += 1
    complete = 0
    for d, m in days.items():
        if len(m) != per_day:
            continue
        tot = sum(m.values())
        if tot <= 0:
            continue
        complete += 1
        grp = "weekend" if weekday_utc(d * DAY) in weekend else "weekday"
        for slot, tr in m.items():
            for g in ("all", grp):
                cells[(slot, g)]["share"].append(tr / tot)
    slots = []
    for s in range(per_day):
        entry = {"slot": s, "hour": (s * slot_minutes) // 60, "minute": (s * slot_minutes) % 60}
        for g in ("all", "weekday", "weekend"):
            x = cells.get((s, g))
            if not x or len(x["tr"]) < min_days:
                entry[g] = {"n": len(x["tr"]) if x else 0, "medTrPct": None, "medVol": None, "z2Rate": None, "share": None, "nDays": len(x["share"]) if x else 0}
                continue
            entry[g] = {"n": len(x["tr"]), "medTrPct": _median(x["tr"]), "medVol": _median(x["vol"]), "z2Rate": x["big"] / float(len(x["tr"])),
                        "share": (sum(x["share"]) / len(x["share"])) if x["share"] else None, "nDays": len(x["share"])}
        slots.append(entry)
    ranked = sorted([e for e in slots if e["weekday"]["medTrPct"] is not None], key=lambda e: -e["weekday"]["medTrPct"])
    rk_all = sorted([e for e in slots if e["all"]["medTrPct"] is not None], key=lambda e: -e["all"]["medTrPct"])
    return {"slotMinutes": slot_minutes, "slots": slots, "bars": len(bars), "returnsUsed": n_ret, "sdLogReturn": sd, "z2Threshold": thr, "completeDays": complete,
            "topWeekday": [[e["hour"], e["minute"], e["weekday"]["medTrPct"]] for e in ranked[:3]], "topAll": [[e["hour"], e["minute"], e["all"]["medTrPct"]] for e in rk_all[:3]]}
