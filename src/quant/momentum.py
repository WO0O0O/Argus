"""Intraday momentum test (Q3, D59), after Shen, Urquhart and Wang 2022 (Bitcoin intraday time-series momentum). Pure standard library. DESCRIPTIVE and in-sample ("In-sample, not proven").

Question: does the return of the FIRST hour of the trader's session predict the return of its LAST hour? MAIN variant: 08:00-09:00 UTC against 19:00-20:00 UTC, every day. SECONDARY US variant: the hour from the
US cash open (13:30 UTC in US summer time, 14:30 in winter, DST aware) against the same 19:00-20:00 UTC hour, Monday to Friday. 15-minute bars, log returns. The windows were fixed in D59 before any result.
The timing rule trades the last hour in the direction of the first (decided at the end of the first window, long before the entry), costs on each side, no stop.
"""
import math

from . import clock as CK
from . import q3stats as S

DAY = 86400
BAR = 900
NBARS = 4                                            # 60 minutes of 15-minute bars
FIRST_MAIN = 8 * 3600
LAST_START = 19 * 3600


def first_start(day, variant):
    """Offset (seconds after 00:00 UTC) of the first window of the UTC day starting at `day`, or None when the day is not used (the US variant skips Saturday and Sunday)."""
    if variant == "main":
        return FIRST_MAIN
    if CK.weekday_utc(day) >= 5:
        return None
    hh, mm = CK.us_open_utc(day).split(":")
    return int(hh) * 3600 + int(mm) * 60


def _window(by_t, t0):
    """The NBARS 15-minute bars from t0, or None if any is missing."""
    ws = [by_t.get(t0 + k * BAR) for k in range(NBARS)]
    return None if any(w is None for w in ws) else ws


def days(bars, start, end, variant):
    """-> [{"day", "x", "y", "week", "entry_t", "dir"}] for each UTC day in [start, end) with both windows complete. x = first-window log return, y = last-window log return.
    The windows are inside the day, so a day is used only if its last window ends by `end`."""
    by_t = dict((b[0], b) for b in bars)
    out = []
    d = start // DAY * DAY
    while d < end:
        off = first_start(d, variant)
        if off is not None and d >= start and d + LAST_START + NBARS * BAR <= end:
            fw, lw = _window(by_t, d + off), _window(by_t, d + LAST_START)
            if fw and lw and fw[0][1] > 0 and lw[0][1] > 0:
                out.append({"day": d, "off": off, "x": math.log(fw[-1][4] / fw[0][1]), "y": math.log(lw[-1][4] / lw[0][1]), "week": S.week_of(d + LAST_START), "entry_t": d + LAST_START})
        d += DAY
    return out


def timing_trades(bars, atr, dys, regime_fn, cost_bps, r_atr=1.5):
    """The timing rule on the days of `days()`: x above zero long, below zero short, zero no trade; entry at the open of the 19:00 bar, exit at the close of the 19:45 bar, no stop;
    1R = r_atr x ATR(14) known before the entry (the bar before the entry bar). Costs on each side."""
    pos = dict((b[0], i) for i, b in enumerate(bars))
    out = []
    for r in dys:
        if r["x"] == 0:
            continue
        i0, i3 = pos.get(r["entry_t"]), pos.get(r["entry_t"] + 3 * BAR)
        a = atr[i0 - 1] if i0 else None
        if i0 is None or i3 is None or not a:
            continue
        side = 1 if r["x"] > 0 else -1
        entry, exit_p = bars[i0][1], bars[i3][4]
        dist = r_atr * a
        cost = entry * 2.0 * cost_bps / 10000.0
        out.append({"t": r["entry_t"], "side": side, "r": (side * (exit_p - entry) - cost) / dist, "reason": "session end", "regime": regime_fn(r["entry_t"]), "exitT": bars[i3][0] + BAR,
                    "bps": side * (exit_p / entry - 1.0) * 1e4 - 2.0 * cost_bps})
    return out


def study(dys, weeks, mults, min_n):
    """OLS of y on x, the sign hit rate against 50% and the week-block bootstrap intervals for one variant."""
    index = dict((w, i) for i, w in enumerate(weeks))
    pairs = [(r["x"], r["y"]) for r in dys]
    fit = S.ols_pairs(pairs)
    keep = [r for r in dys if r["x"] != 0 and r["y"] != 0]
    agree = [(r["week"], 1.0 if (r["x"] > 0) == (r["y"] > 0) else 0.0) for r in keep]
    res = {"n": len(dys), "fit": fit, "slopeCi95": S.slope_ci([(r["week"], r["x"], r["y"]) for r in dys], index, mults) if len(dys) >= 3 else None,
           "hit": {"n": len(keep), "rate": (sum(a for _w, a in agree) / len(agree)) if agree else None, "ci95": S.mean_ci(agree, index, mults) if agree else None},
           "interpretable": bool(len(dys) >= min_n), "meanX": (sum(p[0] for p in pairs) / len(pairs)) if pairs else None, "meanY": (sum(p[1] for p in pairs) / len(pairs)) if pairs else None}
    return res
