"""Monte Carlo of a list of trades (Q1, D57). Pure standard library, no I/O, no network, seeded, so a result can be reproduced exactly.

Input: trade results as R-multiples (profit divided by the risk taken on the trade) or as GBP profit and loss.
Two resampling methods:
  iid    every trade of a path is drawn independently, with replacement, from the sample.
  block  circular block bootstrap: a random start and then `block` trades in their ORIGINAL order (wrapping round the end), repeated until the path is full. Keeps winning and losing runs
         together, so it shows a worse streak risk than iid when results cluster.
Money model (R-multiples): "compound" (default) risks risk_pct of the CURRENT balance on every trade, so a trade of R changes the balance by R x risk_pct/100 x balance; "fixed" risks risk_pct of the START balance every time.
A GBP sample is added as it is. An account cannot go below zero: once a path's balance reaches 0 it stays at 0 (flat) and the path counts as ruined (every ruin line is at or above 0).
Everything here is descriptive. Resampling cannot repair a biased sample: it only shows how much the SAME trades could have been reordered or repeated.
"""
import math
import random
from itertools import accumulate
from operator import sub

MAX_PATHS = 10000
DEFAULT_PATHS = 2000
MAX_HORIZON = 1000
MIN_TRADES = 2
WARN_TRADES = 200
MAX_ABS = 1e6
MAX_STEPS = 4000000          # paths x horizon: about 3 seconds in pure Python; above it the number of paths is reduced and the result says so
SIZINGS = ("compound", "fixed")
PCTS = (5, 25, 50, 75, 95)
LABEL = "In-sample, not proven"


def percentile(sorted_vals, p):
    """Linear-interpolation percentile (p in 0..100) of an ascending list."""
    n = len(sorted_vals)
    if n == 0:
        raise ValueError("empty")
    if n == 1:
        return sorted_vals[0]
    k = (n - 1) * p / 100.0
    lo = int(math.floor(k))
    hi = min(lo + 1, n - 1)
    return sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (k - lo)


def histogram(vals, bins=20):
    """Equal-width histogram. Returns {"edges": [bins+1 numbers], "counts": [bins ints]}. A constant sample gets one unit-wide range."""
    lo, hi = min(vals), max(vals)
    width = (hi - lo) / bins if hi > lo else 1.0 / bins
    counts = [0] * bins
    for v in vals:
        i = int((v - lo) / width) if width > 0 else 0
        counts[min(max(i, 0), bins - 1)] += 1
    return {"edges": [lo + i * width for i in range(bins + 1)], "counts": counts}


def draw_path(rng, vals, k, block=1):
    """k trades. block == 1 is the iid bootstrap; block > 1 is the circular block bootstrap (blocks keep the original order)."""
    n = len(vals)
    if block <= 1:
        return rng.choices(vals, k=k)
    out = []
    while len(out) < k:
        s = rng.randrange(n)
        out.extend(vals[(s + j) % n] for j in range(block))
    return out[:k]


def clean_values(values):
    out = []
    for v in values:
        if isinstance(v, bool) or not isinstance(v, (int, float)):
            raise ValueError("every trade result must be a number")
        v = float(v)
        if not math.isfinite(v) or abs(v) > MAX_ABS:
            raise ValueError("a trade result is not a finite number within +-%g" % MAX_ABS)
        out.append(v)
    if len(out) < MIN_TRADES:
        raise ValueError("need at least %d trades" % MIN_TRADES)
    return out


def sample_stats(vals):
    n = len(vals)
    wins = sum(1 for v in vals if v > 0)
    mean = sum(vals) / n
    gw = sum(v for v in vals if v > 0)
    gl = -sum(v for v in vals if v < 0)
    sd = math.sqrt(sum((v - mean) ** 2 for v in vals) / (n - 1)) if n > 1 else 0.0
    return {"n": n, "winRate": wins / n, "mean": mean, "sd": sd, "sum": sum(vals), "profitFactor": (gw / gl) if gl > 0 else None, "best": max(vals), "worst": min(vals)}


def _sample_index(horizon, points):
    pts = max(2, min(points, horizon + 1))
    return sorted(set(int(round(i * horizon / (pts - 1))) for i in range(pts)))


def path_metrics(pnl, start, sizing="fixed", frac=0.0, unit="GBP"):
    """One path. pnl: the drawn trade results (R-multiples when unit == "R", GBP otherwise). Returns (equity list of len(pnl)+1, max drawdown in GBP, lowest equity, longest losing streak).
    The balance is floored at 0: once it reaches 0 the rest of the path is flat at 0 (and the losing streak stops counting)."""
    eq = [start]
    cur = best = 0
    bal = start
    for x in pnl:
        if unit == "R":
            bal += x * (frac * bal if sizing == "compound" else frac * start)
        else:
            bal += x
        if x < 0:
            cur += 1
            if cur > best:
                best = cur
        else:
            cur = 0
        if bal <= 0:
            bal = 0.0
            eq.append(0.0)
            eq.extend([0.0] * (len(pnl) + 1 - len(eq)))
            break
        eq.append(bal)
    peaks = accumulate(eq, max)
    return eq, max(map(sub, peaks, eq)), min(eq), best


def run(values, unit="R", method="iid", block=1, n_paths=DEFAULT_PATHS, horizon=None, seed=1, start_balance=1000.0, risk_pct=1.0, ruin_pct=50.0, points=100, bins=20, sizing="compound"):
    """Simulate n_paths paths of `horizon` trades each (default: as many trades as the sample has, at most MAX_HORIZON). Raises ValueError on a bad argument."""
    if unit not in ("R", "GBP"):
        raise ValueError("unit must be R or GBP")
    if method not in ("iid", "block"):
        raise ValueError("method must be iid or block")
    if sizing not in SIZINGS:
        raise ValueError("sizing must be compound or fixed")
    vals = clean_values(values)
    n = len(vals)
    if not (isinstance(n_paths, int) and not isinstance(n_paths, bool) and 1 <= n_paths <= MAX_PATHS):
        raise ValueError("paths must be a whole number from 1 to %d" % MAX_PATHS)
    if horizon is None:
        horizon = min(n, MAX_HORIZON)
    if not (isinstance(horizon, int) and not isinstance(horizon, bool) and 1 <= horizon <= MAX_HORIZON):
        raise ValueError("horizon must be a whole number from 1 to %d" % MAX_HORIZON)
    if method == "iid":
        block = 1
    if not (isinstance(block, int) and not isinstance(block, bool) and 1 <= block <= n):
        raise ValueError("block must be a whole number from 1 to the number of trades")
    if not (isinstance(seed, int) and not isinstance(seed, bool) and 0 <= seed <= 2 ** 31):
        raise ValueError("seed must be a whole number")
    for name, x, lo, hi in (("start balance", start_balance, 1, 1e9), ("risk percent", risk_pct, 0, 100), ("ruin percent", ruin_pct, 0, 100)):
        if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x) or not (lo <= x <= hi):
            raise ValueError("%s must be a number from %g to %g" % (name, lo, hi))
    if ruin_pct <= 0:
        raise ValueError("ruin percent must be above 0")
    start = float(start_balance)
    requested = n_paths
    if n_paths * horizon > MAX_STEPS:
        n_paths = max(1, MAX_STEPS // horizon)
    frac = risk_pct / 100.0
    ruin_level = start * (1.0 - ruin_pct / 100.0)
    rng = random.Random(seed)
    idx = _sample_index(horizon, points)
    cols = [[] for _ in idx]
    dds, finals, streaks, ruined = [], [], [], 0
    for _ in range(n_paths):
        p = draw_path(rng, vals, horizon, block)
        eq, dd, mn, best = path_metrics(p, start, sizing, frac, unit)
        dds.append(dd)
        if mn <= ruin_level:
            ruined += 1
        finals.append(eq[-1])
        streaks.append(best)
        for j, i in enumerate(idx):
            cols[j].append(eq[i])
    bands = {"idx": idx}
    for q in PCTS:
        bands["p%d" % q] = []
    for col in cols:
        col.sort()
        for q in PCTS:
            bands["p%d" % q].append(percentile(col, q))
    dds.sort()
    finals.sort()
    streaks.sort()
    rets = [(f - start) / start * 100.0 for f in finals]
    smax = streaks[-1]
    warnings = []
    if n < WARN_TRADES:
        warnings.append("Only %d trades: with fewer than %d the tails (worst cases) are not trustworthy. Treat the 5%% and 95%% numbers as rough." % (n, WARN_TRADES))
    if n_paths < 1000:
        warnings.append("Only %d paths: the percentiles are noisy. Use at least 1000." % n_paths)
    if all(v > 0 for v in vals):
        warnings.append("Every trade in the sample is a winner, so the simulation can never show a loss. The sample is probably incomplete or biased.")
    if method == "block" and block > 1 and n < 3 * block:
        warnings.append("The block size is large against the sample, so paths repeat the same few runs.")
    if n_paths < requested:
        warnings.append("Paths reduced from %d to %d: paths x trades is limited to %d million steps so a run stays under about 3 seconds. Use fewer trades per path to keep more paths." % (requested, n_paths, MAX_STEPS // 1000000))
    p_ruin = ruined / float(n_paths)
    return {
        "ok": True, "label": LABEL, "unit": unit, "method": method, "block": block, "nPaths": n_paths, "horizon": horizon, "seed": seed,
        "requestedPaths": requested, "sizing": sizing if unit == "R" else "gbp", "startBalance": start, "riskPct": risk_pct if unit == "R" else None, "ruinPct": ruin_pct, "ruinLevel": ruin_level,
        "sample": sample_stats(vals), "warnings": warnings,
        "bands": bands,
        "maxDrawdown": {"unit": "GBP", "percentiles": dict(("p%d" % q, percentile(dds, q)) for q in PCTS + (99,)), "mean": sum(dds) / n_paths, "hist": histogram(dds, bins)},
        "ruin": {"probability": p_ruin, "paths": ruined, "stdErr": math.sqrt(p_ruin * (1 - p_ruin) / n_paths), "level": ruin_level, "pctOfStart": ruin_pct},
        "losingStreak": {"percentiles": dict(("p%d" % q, percentile([float(s) for s in streaks], q)) for q in PCTS + (99,)), "mean": sum(streaks) / float(n_paths), "max": smax,
                         "counts": [streaks.count(k) for k in range(smax + 1)]},
        "finalReturn": {"unit": "percent of start balance", "percentiles": dict(("p%d" % q, percentile(rets, q)) for q in PCTS), "mean": sum(rets) / n_paths,
                        "probProfit": sum(1 for r in rets if r > 0) / float(n_paths), "hist": histogram(rets, bins)},
    }
