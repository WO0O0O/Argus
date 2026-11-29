"""Rule-based market regime on HOURLY bars (Q1, D57). Pure standard library. Thresholds live in config/quant_regime.json and were fixed before any result was computed.

Four states, decided in this order (see the config for the numbers):
  HIGH_VOL    ATR(14) is in the top 20 percent of its own last 720 hourly values.
  RANGE       else, price is not getting anywhere: the Kaufman efficiency ratio over 24 bars is below 0.25.
  TREND_UP    else, close is above the 50 EMA and the EMA rose by at least half an ATR over the last 12 bars.
  TREND_DOWN  the mirror of TREND_UP.
  anything left is RANGE.
NO LOOK-AHEAD: the state of bar t uses bars up to and including t only (tested by changing the future and checking the past does not move).
A state is None until enough history exists (ATR needs 14 bars, then 240 ATR values for the percentile).
The statistics (transition matrix, durations, forward returns) are descriptive and in-sample. Forward returns look AHEAD of the state on purpose, as the thing being measured, never as an input to the state.
"""
import json
import math
import os
from bisect import bisect_right, insort
from collections import deque

STATES = ("TREND_UP", "TREND_DOWN", "RANGE", "HIGH_VOL")
HORIZONS = (1, 4, 24)
HOUR = 3600
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_PATH = os.path.join(ROOT, "config", "quant_regime.json")
LABEL = "In-sample, not proven"
_KEYS = {"ema_len": int, "slope_lookback_bars": int, "slope_min_atr": float, "atr_len": int, "atr_pct_window": int, "atr_pct_min_history": int, "atr_pct_high": float, "er_len": int, "er_min": float}


def load_config(path=CONFIG_PATH):
    with open(path) as fh:
        raw = json.load(fh)
    cfg = {}
    for k, typ in _KEYS.items():
        v = raw[k]
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("config %s must be a number" % k)
        cfg[k] = typ(v)
    cfg["version"] = raw.get("version")
    if cfg["atr_pct_min_history"] > cfg["atr_pct_window"]:
        raise ValueError("atr_pct_min_history cannot exceed atr_pct_window")
    return cfg


def warmup_bars(cfg):
    """Bars before the first usable state: ATR needs atr_len bars, then the percentile needs atr_pct_min_history ATR values."""
    return max(cfg["atr_len"] + cfg["atr_pct_min_history"], cfg["ema_len"] + cfg["slope_lookback_bars"], cfg["er_len"] + 1)


def classify(bars, cfg):
    """bars: ascending hourly [t, o, h, l, c, ...]. Returns a list of the same length with a state name or None.
    A missing hour is never bridged: the bars after a gap are classified as a fresh series, so they stay None until the indicators have their history again."""
    out, seg = [], 0
    for i in range(1, len(bars) + 1):
        if i == len(bars) or bars[i][0] - bars[i - 1][0] != HOUR:
            out.extend(_classify_run(bars[seg:i], cfg))
            seg = i
    return out


def _classify_run(bars, cfg):
    n = len(bars)
    out = [None] * n
    if n < 2:
        return out
    ema_n, look, sl_min, atr_n = cfg["ema_len"], cfg["slope_lookback_bars"], cfg["slope_min_atr"], cfg["atr_len"]
    win, minh, hi_rank, er_n, er_min = cfg["atr_pct_window"], cfg["atr_pct_min_history"], cfg["atr_pct_high"], cfg["er_len"], cfg["er_min"]
    close = [b[4] for b in bars]
    atr = [None] * n
    ema = [None] * n
    tr_sum = 0.0
    a = None
    k = 2.0 / (ema_n + 1)
    e = None
    ewin, esorted = deque(), []
    for i in range(n):
        if i >= 1:
            h, lo, pc = bars[i][2], bars[i][3], close[i - 1]
            tr = max(h - lo, abs(h - pc), abs(lo - pc))
            if i <= atr_n:
                tr_sum += tr
                if i == atr_n:
                    a = tr_sum / atr_n
            else:
                a = (a * (atr_n - 1) + tr) / atr_n
            if i >= atr_n:
                atr[i] = a
        if i == ema_n - 1:
            e = sum(close[:ema_n]) / ema_n
        elif i >= ema_n:
            e = close[i] * k + e * (1 - k)
        if i >= ema_n - 1:
            ema[i] = e
        if atr[i] is None:
            continue
        ewin.append(atr[i])
        insort(esorted, atr[i])
        if len(ewin) > win:
            old = ewin.popleft()
            del esorted[bisect_right(esorted, old) - 1]
        if len(ewin) < minh or i < ema_n + look or i < er_n:
            continue
        rank = bisect_right(esorted, atr[i]) / float(len(esorted))
        if rank >= hi_rank:
            out[i] = "HIGH_VOL"
            continue
        path = sum(abs(close[j] - close[j - 1]) for j in range(i - er_n + 1, i + 1))
        er = abs(close[i] - close[i - er_n]) / path if path > 0 else 0.0
        if er < er_min:
            out[i] = "RANGE"
            continue
        slope = (ema[i] - ema[i - look]) / atr[i] if atr[i] > 0 else 0.0
        if close[i] > ema[i] and slope >= sl_min:
            out[i] = "TREND_UP"
        elif close[i] < ema[i] and slope <= -sl_min:
            out[i] = "TREND_DOWN"
        else:
            out[i] = "RANGE"
    return out


def transitions(states, times=None):
    """First-order Markov counts and row probabilities over consecutive hourly bars with a state. A pair is skipped if `times` shows a gap (not exactly one hour apart)."""
    ix = dict((s, i) for i, s in enumerate(STATES))
    counts = [[0] * 4 for _ in range(4)]
    for i in range(1, len(states)):
        a, b = states[i - 1], states[i]
        if a is None or b is None:
            continue
        if times is not None and times[i] - times[i - 1] != HOUR:
            continue
        counts[ix[a]][ix[b]] += 1
    probs = []
    for row in counts:
        tot = sum(row)
        probs.append([c / float(tot) for c in row] if tot else [0.0] * 4)
    return {"states": list(STATES), "counts": counts, "probs": probs, "rowTotals": [sum(r) for r in counts]}


def expected_durations(tr):
    """Expected stay in hours = 1 / (1 - p_ii). None (shown as n/a) for a state with no outgoing transitions observed (never seen, or seen only as the very last hour: its row is empty, so the stay is unknown, not endless) and for p_ii == 1."""
    out = []
    for i in range(4):
        p = tr["probs"][i][i]
        out.append(None if tr["rowTotals"][i] == 0 or p >= 1.0 else 1.0 / (1.0 - p))
    return out


def run_lengths(states, times=None):
    """Observed runs: [[start_t, end_t_exclusive, state], ...] over consecutive hourly bars (a gap or a missing state ends a run)."""
    runs, cur = [], None
    for i, s in enumerate(states):
        t = times[i] if times is not None else i * HOUR
        if s is None:
            cur = None
            continue
        if cur is not None and cur[2] == s and cur[1] == t:
            cur[1] = t + HOUR
        else:
            cur = [t, t + HOUR, s]
            runs.append(cur)
    return runs


def stationary(tr, iters=5000):
    """Long-run share of time in each state implied by the matrix (power iteration on a lazy chain, which has the same answer and cannot oscillate).
    A state with no outgoing transitions observed is NOT treated as absorbing: its share is None (n/a), and the others are computed on the remaining states with the rare moves into it dropped and each row renormalised."""
    ok = [i for i in range(4) if tr["rowTotals"][i] > 0]
    while ok:                                           # drop a state whose only observed moves go to states that were themselves dropped (A to B once, B was the last hour): it would become a fake 100% self-loop
        keep = [i for i in ok if sum(tr["counts"][i][j] for j in ok) > 0]
        if len(keep) == len(ok):
            break
        ok = keep
    if not ok:
        return [None] * 4
    p = {}
    for i in ok:
        tot = sum(tr["counts"][i][j] for j in ok)
        row = dict((j, tr["counts"][i][j] / float(tot)) for j in ok)
        p[i] = row
    v = dict((i, 1.0 / len(ok)) for i in ok)
    for _ in range(iters):
        nv = dict((j, 0.5 * v[j] + 0.5 * sum(v[i] * p[i][j] for i in ok)) for j in ok)
        if max(abs(nv[j] - v[j]) for j in ok) < 1e-13:
            v = nv
            break
        v = nv
    tot = sum(v.values())
    return [(v[i] / tot if i in v else None) for i in range(4)]


def _stats(rs, sd):
    n = len(rs)
    if n == 0:
        return {"n": 0, "mean": None, "hitUp": None, "z2Rate": None}
    return {"n": n, "mean": sum(rs) / n * 100.0, "hitUp": sum(1 for r in rs if r > 0) / float(n),
            "z2Rate": (sum(1 for r in rs if abs(r) / sd >= 2.0) / float(n)) if sd > 0 else None}


def forward_stats(bars, states, horizons=HORIZONS):
    """Per state and for all classified hours: the log return from the close of bar t to the close of bar t+h (only when t+h is exactly h hours later). Mean is in percent,
    hitUp is the share of positive returns, z2Rate the share with |return| at least 2 standard deviations of ALL classified hours at that horizon. Overlapping windows (4h, 24h) make the
    samples dependent, so n overstates the evidence. Returns {"h1": {"ALL": {...}, "TREND_UP": {...}}, ...}."""
    n = len(bars)
    out = {}
    for h in horizons:
        by = dict((s, []) for s in STATES)
        allr = []
        for i in range(n - h):
            s = states[i]
            if s is None or bars[i + h][0] - bars[i][0] != h * HOUR:
                continue
            r = math.log(bars[i + h][4] / bars[i][4])
            by[s].append(r)
            allr.append(r)
        m = sum(allr) / len(allr) if allr else 0.0
        sd = math.sqrt(sum((r - m) ** 2 for r in allr) / (len(allr) - 1)) if len(allr) > 1 else 0.0
        d = {"ALL": _stats(allr, sd)}
        for s in STATES:
            d[s] = _stats(by[s], sd)
        d["sd"] = sd * 100.0
        out["h%d" % h] = d
    return out


def analyse(bars, cfg, keep_from=None):
    """Full analysis of hourly bars. Bars before `keep_from` (unix seconds) are warm-up only: they feed the indicators but are not reported or counted."""
    states_all = classify(bars, cfg)
    i0 = 0
    if keep_from is not None:
        while i0 < len(bars) and bars[i0][0] < keep_from:
            i0 += 1
    bars, states = bars[i0:], states_all[i0:]
    times = [b[0] for b in bars]
    tr = transitions(states, times)
    dur = expected_durations(tr)
    counts = dict((s, sum(1 for x in states if x == s)) for s in STATES)
    classified = sum(counts.values())
    runs = run_lengths(states, times)
    obs = {}
    for s in STATES:
        ls = [(r[1] - r[0]) / HOUR for r in runs if r[2] == s]
        obs[s] = sum(ls) / len(ls) if ls else None
    return {"ok": True, "label": LABEL, "states": list(STATES), "configVersion": cfg.get("version"), "bars": len(bars), "classified": classified,
            "share": dict((s, counts[s] / float(classified) if classified else None) for s in STATES), "series": states, "times": times, "closes": [b[4] for b in bars], "runs": runs,
            "transition": tr, "expectedHours": dict(zip(STATES, dur)), "observedMeanRunHours": obs, "stationary": dict(zip(STATES, stationary(tr))),
            "forward": forward_stats(bars, states), "current": (states[-1] if states else None)}
