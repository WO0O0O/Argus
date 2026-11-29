"""Strategy trade generators and the strategy x regime grid (Q3, D59). Pure standard library, no I/O. DESCRIPTIVE and in-sample ("In-sample, not proven"); not strategy candidates.

Every generator reads ascending 15-minute bars [t, o, h, l, c, v]. NO LOOK-AHEAD: a signal is read at the CLOSE of a bar and filled at the OPEN of the next bar; the level a trade aims at is fixed at the
signal; the ATR and the VWAP of a bar use that bar and earlier ones only (tested by changing every later bar and checking the earlier trades do not move). On the entry bar only the stop can
fill (stop first, gap first); the target from the next bar on, the same as the demo rule and the replay fill logic.
The three session strategies close at 20:00 UTC, so no swap applies; every number is after the cost of `cost_bps` on EACH side.
"""
import math

from . import q3stats as S
from . import regime as RG

DAY = 86400
BAR = 900
MIN_SIGMA_BARS = 8                  # the VWAP deviation needs this many session bars before it can signal (D59)
STRATEGIES = ("demo", "momentum", "vwap", "breakout")
NAMES = {"demo": "Demo fade (D57a)", "momentum": "Momentum timing (first hour to last hour)", "vwap": "VWAP reversion (2 sigma)", "breakout": "Opening-range breakout"}
NOTES = {
    "demo": "Demo rule: fade a 2 sigma move from the 48-bar mean on 15m bars, stop 1.5 ATR, target the mean, time stop 8 h, all hours (it can hold overnight and swap is NOT charged). Not a strategy candidate.",
    "momentum": "Momentum timing rule: if the 08:00-09:00 UTC return is up, go long 19:00-20:00 UTC; if down, short. No stop; 1R is 1.5 ATR(14) of 15m bars, only a scale.",
    "vwap": "VWAP reversion: session VWAP from 08:00 UTC; a close 2 sigma beyond it is faded back to the VWAP, stop 1.5 ATR, 4 hours or 20:00 UTC at most.",
    "breakout": "Opening-range breakout: the first 15m close beyond the 08:00-09:00 UTC range is followed, stop on the other side, 2R target or 20:00 UTC."}


def step_bar(side, stop, target, b):
    """Fill logic of one bar, b = (o, h, l, c). Gap first; if stop and target are both reachable the STOP is assumed first. Returns (price, reason) or None. (Same rules as app/quant.py step_bar, tested equal.)"""
    o, hi, lo = b[0], b[1], b[2]
    long_ = side > 0
    if stop is not None and (o <= stop if long_ else o >= stop):
        return o, "stop-gap"
    if target is not None and (o >= target if long_ else o <= target):
        return o, "target-gap"
    if stop is not None and (lo <= stop if long_ else hi >= stop):
        return stop, "stop"
    if target is not None and (hi >= target if long_ else lo <= target):
        return target, "target"
    return None


def atr_series(bars, n):
    """Wilder ATR(n) after each bar (None until n bars), the same as the demo rule: atr[i] uses bars up to and including i."""
    out = [None] * len(bars)
    a, trs = None, 0.0
    for i in range(1, len(bars)):
        pc = bars[i - 1][4]
        tr = max(bars[i][2] - bars[i][3], abs(bars[i][2] - pc), abs(bars[i][3] - pc))
        if i <= n:
            trs += tr
            if i == n:
                a = trs / n
        else:
            a = (a * (n - 1) + tr) / n
        if i >= n:
            out[i] = a
    return out


def session_runs(bars, s_hour, e_hour):
    """-> [(day start, [bar indices of that UTC day with start time in [s_hour, e_hour))])] in time order."""
    lo, hi = s_hour * 3600, e_hour * 3600
    runs, cur, day = [], None, None
    for i, b in enumerate(bars):
        o = b[0] % DAY
        if o < lo or o >= hi:
            continue
        d = b[0] - o
        if d != day:
            cur, day = [], d
            runs.append((d, cur))
        cur.append(i)
    return runs


def _trade(bars, t_idx, side, entry, dist, exit_p, reason, cost_bps, regime_fn, k):
    cost = entry * 2.0 * cost_bps / 10000.0
    et = bars[t_idx][0]
    return {"t": et, "side": side, "r": (side * (exit_p - entry) - cost) / dist, "reason": reason, "regime": regime_fn(et), "exitT": bars[k][0] + BAR,
            "bps": side * (exit_p / entry - 1.0) * 1e4 - 2.0 * cost_bps}


def _run(bars, seq, q_entry, side, entry, stop, target, q_last):
    """Walk the session positions q_entry .. q_last (indices into seq). -> (position of the exit, exit price, reason or None when the time or session limit was reached)."""
    for q in range(q_entry, q_last + 1):
        b = bars[seq[q]]
        f = step_bar(side, stop, None, (b[1], b[2], b[3], b[4])) if q == q_entry else step_bar(side, stop, target, (b[1], b[2], b[3], b[4]))
        if f:
            return q, f[0], f[1]
    return q_last, bars[seq[q_last]][4], None


def vwap_trades(bars, atr, regime_fn, cfg, session=(8, 20), t_min=None):
    """VWAP reversion on the session bars (D59). cfg = q3config grid section. t_min drops trades entered before that time (the earlier bars are warm-up for the ATR only)."""
    p = cfg["vwap"]
    last_entry = (session[1] - 1) * 3600
    out = []
    for day, seq in session_runs(bars, session[0], session[1]):
        n = len(seq)
        cpv = cv = dsq = 0.0
        cnt = 0
        vw, dv, sg = [None] * n, [None] * n, [None] * n
        for q, i in enumerate(seq):
            b = bars[i]
            cpv += (b[2] + b[3] + b[4]) / 3.0 * b[5]
            cv += b[5]
            if cv <= 0:
                continue
            v = cpv / cv
            d = b[4] - v
            dsq += d * d
            cnt += 1
            vw[q], dv[q] = v, d
            sg[q] = math.sqrt(dsq / cnt) if cnt >= MIN_SIGMA_BARS else None
        q = 0
        while q < n - 1:
            i = seq[q]
            if sg[q] and abs(dv[q]) >= p["entry_sigma"] * sg[q] and atr[i] and seq[q + 1] == i + 1 and bars[seq[q + 1]][0] % DAY <= last_entry:
                side = -1 if dv[q] > 0 else 1
                qe = q + 1
                entry = bars[seq[qe]][1]
                target = vw[q]
                dist = p["stop_atr"] * atr[i]
                if (target - entry) * side > 0 and dist > 0 and (t_min is None or bars[seq[qe]][0] >= t_min):
                    stop = entry - side * dist
                    t_lim = bars[seq[qe]][0] + (p["bars"] - 1) * BAR          # the time stop is a TIMESTAMP: missing bars cannot stretch the hold
                    q_last = qe
                    while q_last + 1 < n and bars[seq[q_last + 1]][0] <= t_lim:
                        q_last += 1
                    qx, px, why = _run(bars, seq, qe, side, entry, stop, target, q_last)
                    if why is None:
                        why = "session end" if t_lim >= bars[seq[n - 1]][0] else "time stop"
                    out.append(_trade(bars, seq[qe], side, entry, dist, px, why, cfg["cost_bps"], regime_fn, seq[qx]))
                    q = qx
                    continue
            q += 1
    return out


def breakout_trades(bars, atr, regime_fn, cfg, session=(8, 20), t_min=None):
    """Opening-range breakout (D59): range = the four 15m bars 08:00-09:00; the first close beyond it from the 09:00 bar on; one trade per day at most."""
    p = cfg["breakout"]
    last_entry = (session[1] - 1) * 3600
    out = []
    for day, seq in session_runs(bars, session[0], session[1]):
        n = len(seq)
        if n < 6 or [bars[seq[k]][0] - day for k in range(4)] != [session[0] * 3600 + k * BAR for k in range(4)]:
            continue
        hi = max(bars[seq[k]][2] for k in range(4))
        lo = min(bars[seq[k]][3] for k in range(4))
        for q in range(4, n - 1):
            i = seq[q]
            c = bars[i][4]
            side = 1 if c > hi else (-1 if c < lo else 0)
            if not side:
                continue
            qe = q + 1
            if seq[qe] == i + 1 and bars[seq[qe]][0] % DAY <= last_entry and atr[i]:
                entry = bars[seq[qe]][1]
                stop = lo if side > 0 else hi
                dist = side * (entry - stop)
                if dist > 0 and dist >= p["min_stop_atr"] * atr[i] and (t_min is None or bars[seq[qe]][0] >= t_min):
                    target = entry + side * p["target_r"] * dist
                    qx, px, why = _run(bars, seq, qe, side, entry, stop, target, n - 1)
                    out.append(_trade(bars, seq[qe], side, entry, dist, px, why or "session end", cfg["cost_bps"], regime_fn, seq[qx]))
            break                                            # only the FIRST break of the day counts, traded or not
    return out


def summarise(trades_by, order, weeks, resamples_mults, min_n):
    """The grid: per strategy and per column (ALL and the 4 regimes at entry) n, win rate, mean R, total R, profit factor and the week-block interval of the mean R; plus the pinned PRIMARY comparison
    (VWAP reversion in RANGE minus VWAP reversion in all regimes, mean R). weeks = the week indexes of the window."""
    index = dict((w, i) for i, w in enumerate(weeks))
    cols = ("ALL",) + RG.STATES
    rows = []
    for s in order:
        tr = trades_by.get(s, [])
        cells = {}
        for g in cols:
            sel = [(S.week_of(t["t"]), t["r"]) for t in tr if g == "ALL" or t["regime"] == g]
            st = S.trade_stats([r for _w, r in sel])
            st["ci95"] = S.mean_ci(sel, index, resamples_mults) if st["n"] >= 2 else None
            st["interpretable"] = bool(st["n"] >= min_n)
            cells[g] = st
        rows.append({"strategy": s, "name": NAMES[s], "note": NOTES[s], "cells": cells})
    v = trades_by.get("vwap", [])
    a = [(S.week_of(t["t"]), t["r"]) for t in v]
    r = [(S.week_of(t["t"]), t["r"]) for t in v if t["regime"] == "RANGE"]
    prim = {"label": "VWAP reversion: average R in RANGE minus average R in all regimes", "nRange": len(r), "nAll": len(a), "meanRange": (sum(x for _w, x in r) / len(r)) if r else None,
            "meanAll": (sum(x for _w, x in a) / len(a)) if a else None, "diff": None, "ci95": None, "interpretable": bool(len(r) >= min_n)}
    if r and a:
        prim["diff"] = prim["meanRange"] - prim["meanAll"]
        prim["ci95"] = S.diff_mean_ci(r, a, index, resamples_mults)
    return {"rows": rows, "columns": list(cols), "primary": prim}
