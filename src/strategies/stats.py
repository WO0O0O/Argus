"""Post-run statistics for Phase 3 (stdlib only). Pure functions; none of them touches data files or the engine.

Definitions follow docs/phase3/preregistration.md section D: daily returns from the equity at the last bar of each UTC day,
deflated Sharpe ratio (Bailey and Lopez de Prado 2014), Politis-Romano stationary bootstrap, CSCV probability of backtest
overfitting (Bailey, Borwein, Lopez de Prado, Zhu 2017), the BTC trailing-90-day regime split, yearly folds.
"""
import math
import random
from itertools import combinations
from statistics import NormalDist

EULER_GAMMA = 0.5772156649015329
_N = NormalDist()
DAY = 86400


# ---------------------------------------------------------------- daily series
def daily_last(ts, values):
    """(day_index, last value of that UTC day) for each day that has at least one bar. day_index = epoch // 86400."""
    days, vals = [], []
    for t, v in zip(ts, values):
        d = t // DAY
        if days and days[-1] == d:
            vals[-1] = v
        else:
            days.append(d)
            vals.append(v)
    return days, vals


def daily_returns(days, vals):
    """Simple returns between consecutive observed days. Returns (days, returns); the first day has no return."""
    out_d, out_r = [], []
    for i in range(1, len(vals)):
        if vals[i - 1] > 0:
            out_d.append(days[i])
            out_r.append(vals[i] / vals[i - 1] - 1.0)
    return out_d, out_r


def mean_sd(x):
    n = len(x)
    if n == 0:
        return 0.0, 0.0
    m = sum(x) / n
    if n < 2:
        return m, 0.0
    return m, math.sqrt(sum((v - m) ** 2 for v in x) / (n - 1))


def daily_sharpe(x):
    m, sd = mean_sd(x)
    return m / sd if sd > 0 else 0.0


def skew_kurt(x):
    """Population skewness and NON-excess kurtosis (3 for a normal)."""
    n = len(x)
    m = sum(x) / n
    c2 = sum((v - m) ** 2 for v in x) / n
    if c2 <= 0:
        return 0.0, 3.0
    c3 = sum((v - m) ** 3 for v in x) / n
    c4 = sum((v - m) ** 4 for v in x) / n
    return c3 / c2 ** 1.5, c4 / c2 ** 2


def max_drawdown(vals):
    peak, mdd = -math.inf, 0.0
    for v in vals:
        if v > peak:
            peak = v
        if peak > 0:
            d = (peak - v) / peak
            if d > mdd:
                mdd = d
    return mdd


# ---------------------------------------------------------------- PSR / DSR
def psr(sr, n_obs, skew, kurt, sr_bench=0.0):
    """Probabilistic Sharpe ratio: P(true SR > sr_bench). sr and sr_bench are per-observation (daily) ratios."""
    if n_obs < 2:
        return None
    denom = 1.0 - skew * sr + (kurt - 1.0) / 4.0 * sr * sr
    if denom <= 0:
        return None
    return _N.cdf((sr - sr_bench) * math.sqrt(n_obs - 1) / math.sqrt(denom))


def expected_max_sr(var_sr, n_trials):
    """Expected maximum Sharpe ratio of n_trials independent trials with zero true skill (the DSR benchmark SR0)."""
    if n_trials < 2 or var_sr <= 0:
        return 0.0
    g = EULER_GAMMA
    return math.sqrt(var_sr) * ((1.0 - g) * _N.inv_cdf(1.0 - 1.0 / n_trials)
                                + g * _N.inv_cdf(1.0 - 1.0 / (n_trials * math.e)))


def dsr(returns, var_sr_trials, n_trials):
    """Deflated Sharpe ratio of a daily return series. Returns dict with sr, sr0, dsr, psr0, skew, kurt, n."""
    n = len(returns)
    sr = daily_sharpe(returns)
    sk, ku = skew_kurt(returns) if n > 1 else (0.0, 3.0)
    sr0 = expected_max_sr(var_sr_trials, n_trials)
    return {"n": n, "sr_daily": sr, "sr_ann": sr * math.sqrt(365.0), "skew": sk, "kurt": ku, "sr0_daily": sr0,
            "dsr": psr(sr, n, sk, ku, sr0), "psr0": psr(sr, n, sk, ku, 0.0), "n_trials": n_trials}


# ---------------------------------------------------------------- stationary bootstrap
def stationary_bootstrap_means(x, mean_block, n_boot, seed):
    """Politis-Romano stationary bootstrap of the sample mean. Circular series; a new block starts with prob 1/mean_block."""
    n = len(x)
    if n == 0:
        return []
    rng = random.Random(seed)
    p = 1.0 / mean_block
    out = []
    rnd, rint = rng.random, rng.randrange
    for _ in range(n_boot):
        i = rint(n)
        s = 0.0
        for _k in range(n):
            s += x[i]
            i = rint(n) if rnd() < p else (i + 1 if i + 1 < n else 0)
        out.append(s / n)
    return out


def bootstrap_ci(x, mean_block=10, n_boot=2000, seed=20261015, alpha=0.05):
    """Percentile interval for the mean of x. Returns (lo, hi, mean)."""
    means = sorted(stationary_bootstrap_means(x, mean_block, n_boot, seed))
    if not means:
        return None, None, None
    lo = means[int(math.floor(alpha / 2 * (len(means) - 1)))]
    hi = means[int(math.ceil((1 - alpha / 2) * (len(means) - 1)))]
    return lo, hi, sum(x) / len(x)


# ---------------------------------------------------------------- CSCV / PBO
def _block_stats(series, S):
    """Per config, per block: (n, sum, sumsq). The leading T mod S observations are dropped."""
    T = len(series[0])
    size = T // S
    start = T - size * S
    out = []
    for s in series:
        row = []
        for b in range(S):
            seg = s[start + b * size:start + (b + 1) * size]
            row.append((len(seg), sum(seg), sum(v * v for v in seg)))
        out.append(row)
    return out


def _sharpe_from(n, s1, s2):
    if n < 2:
        return 0.0
    m = s1 / n
    var = (s2 - n * m * m) / (n - 1)
    return m / math.sqrt(var) if var > 1e-18 else 0.0


def cscv_pbo(series, S=16):
    """Probability of backtest overfitting by combinatorially symmetric cross-validation, ALL C(S, S/2) splits enumerated.
    series: list of M equal-length daily return lists. Metric = daily Sharpe. PBO = share of splits where the in-sample best
    config ranks at or below the out-of-sample median (logit <= 0). Ties in the in-sample metric go to the lowest index.
    Returns dict(pbo, n_splits, logits_mean, n_configs, n_obs, S)."""
    M = len(series)
    if M < 2:
        raise ValueError("need at least 2 configurations")
    if any(len(s) != len(series[0]) for s in series):
        raise ValueError("series differ in length")
    if S % 2 or len(series[0]) < S * 2:
        raise ValueError("S must be even and the series long enough")
    bs = _block_stats(series, S)
    idx = range(S)
    logits, below = [], 0
    for ins in combinations(idx, S // 2):
        ins_set = set(ins)
        outs = [b for b in idx if b not in ins_set]
        is_sr, os_sr = [], []
        for m in range(M):
            row = bs[m]
            n1 = s1 = s2 = 0.0
            for b in ins:
                n1 += row[b][0]; s1 += row[b][1]; s2 += row[b][2]
            is_sr.append(_sharpe_from(n1, s1, s2))
            n1 = s1 = s2 = 0.0
            for b in outs:
                n1 += row[b][0]; s1 += row[b][1]; s2 += row[b][2]
            os_sr.append(_sharpe_from(n1, s1, s2))
        best = max(range(M), key=lambda m: (is_sr[m], -m))
        # relative OOS rank of the in-sample winner: 1 + number of configs strictly below, ties split (mid-rank)
        less = sum(1 for v in os_sr if v < os_sr[best])
        equal = sum(1 for v in os_sr if v == os_sr[best])
        rank = less + (equal + 1) / 2.0
        w = rank / (M + 1.0)
        logit = math.log(w / (1.0 - w))
        logits.append(logit)
        if logit <= 0:
            below += 1
    n_splits = len(logits)
    return {"pbo": below / n_splits, "n_splits": n_splits, "logit_mean": sum(logits) / n_splits, "n_configs": M,
            "n_obs": len(series[0]), "S": S}


# ---------------------------------------------------------------- regimes, folds, exposure
def regime_by_day(btc_days, btc_closes, lag=90, bull=0.20, bear=-0.20):
    """Regime label per day index using only closes of EARLIER days: close(d-1)/close(d-1-lag) - 1 over observed-day positions.
    Days without enough history are labelled None."""
    out = {}
    for i, d in enumerate(btc_days):
        j = i - 1
        k = j - lag
        if k < 0:
            out[d] = None
            continue
        r = btc_closes[j] / btc_closes[k] - 1.0
        out[d] = "bull" if r > bull else ("bear" if r < bear else "range")
    return out


def regime_summary(days, rets, regimes, min_days=30):
    """Mean daily return and day count per regime. Returns dict regime -> (n, mean) and a pass summary."""
    acc = {"bull": [], "range": [], "bear": []}
    for d, r in zip(days, rets):
        g = regimes.get(d)
        if g in acc:
            acc[g].append(r)
    res = {g: (len(v), (sum(v) / len(v)) if v else None) for g, v in acc.items()}
    pos = [g for g, (n, m) in res.items() if n >= min_days and m is not None and m > 0]
    return {"by_regime": res, "positive_regimes": sorted(pos),
            "all_three": len(pos) == 3, "regime_limited": len(pos) == 2, "single_or_none": len(pos) < 2}


def yearly_returns(days, rets):
    """Compounded return per calendar year (UTC) from daily returns."""
    acc = {}
    for d, r in zip(days, rets):
        y = _year_of_day(d)
        acc[y] = acc.get(y, 1.0) * (1.0 + r)
    return {y: v - 1.0 for y, v in sorted(acc.items())}


def _year_of_day(day_index):
    from datetime import date, timedelta
    return (date(1970, 1, 1) + timedelta(days=day_index)).year


def exposure_per_day(trades, days):
    """Average gross exposure and time share in market. trades: iterable of (entry_ts, exit_ts, notional_at_entry).
    Returns dict day -> (notional_seconds, in_market_seconds) accumulators; caller divides by equity and 86400."""
    dayset = set(days)
    acc = {d: [0.0, 0.0] for d in days}
    spans = {}
    for t0, t1, notional in trades:
        d = t0 // DAY
        while d * DAY < t1:
            lo, hi = max(t0, d * DAY), min(t1, (d + 1) * DAY)
            if d in dayset and hi > lo:
                acc[d][0] += notional * (hi - lo)
                spans.setdefault(d, []).append((lo, hi))
            d += 1
    for d, sp in spans.items():
        sp.sort()
        cur_lo, cur_hi, tot = None, None, 0
        for lo, hi in sp:
            if cur_hi is None or lo > cur_hi:
                if cur_hi is not None:
                    tot += cur_hi - cur_lo
                cur_lo, cur_hi = lo, hi
            else:
                cur_hi = max(cur_hi, hi)
        tot += cur_hi - cur_lo
        acc[d][1] = tot
    return {d: (v[0], v[1]) for d, v in acc.items()}


# ---------------------------------------------------------------- labels
def label_config(fold_returns, mean_daily, ci_lo, dsr_value, regime):
    """Applies docs/phase3/preregistration.md section D. fold_returns: dict year -> return for the 7 test years (2019-2025)."""
    pos_folds = sum(1 for y in range(2019, 2026) if fold_returns.get(y, 0.0) > 0)
    gates = {
        "folds": pos_folds >= 5,
        "dsr": dsr_value is not None and dsr_value >= 0.95,
        "ci": ci_lo is not None and ci_lo > 0,
        "regime": regime["all_three"] or regime["regime_limited"],
    }
    if all(gates.values()):
        label = "CANDIDATE" if regime["all_three"] else "CANDIDATE (regime-limited: %s)" % ", ".join(regime["positive_regimes"])
    elif mean_daily <= 0 or pos_folds <= 3:
        label = "NULL"
    else:
        label = "INCONCLUSIVE"
    return {"label": label, "gates": gates, "positive_folds": pos_folds}
