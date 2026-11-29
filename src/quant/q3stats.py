"""Small statistics for Q3 (D59). Pure standard library, seeded, no I/O. Calendar-WEEK block bootstrap (Monday to Sunday UTC): events in one week are not independent, so whole weeks are
resampled, every week of the window being one block (weeks with no events included). Percentile 95% interval."""
import math
import random

DAY = 86400


def week_of(t):
    """Calendar week index, Monday to Sunday UTC (1970-01-01 was a Thursday)."""
    return (int(t) // DAY + 3) // 7


def weeks_between(start, end):
    """Every week index that has at least one second in [start, end)."""
    return list(range(week_of(start), week_of(end - 1) + 1)) if end > start else []


def multiplicities(weeks, resamples, seed):
    """-> a list of `resamples` lists; entry k of one list = how many times week weeks[k] was drawn in that resample (a bootstrap of the weeks, with replacement)."""
    rng = random.Random(seed)
    w = len(weeks)
    out = []
    for _ in range(resamples if w else 0):
        m = [0] * w
        for _k in range(w):
            m[rng.randrange(w)] += 1
        out.append(m)
    return out


def interval(vals, min_keep):
    """Percentile 95% interval of a list of bootstrap values, or None when fewer than min_keep values."""
    if len(vals) < min_keep:
        return None
    s = sorted(vals)
    return [s[int(0.025 * len(s))], s[max(int(0.975 * len(s)) - 1, 0)]]


def per_week(rows, index):
    """rows = [(week, value)] -> a list aligned to `index` (dict week -> position) of [n, sum]."""
    a = [[0, 0.0] for _ in range(len(index))]
    for w, v in rows:
        i = index.get(w)
        if i is not None:
            a[i][0] += 1
            a[i][1] += v
    return a


def mean_ci(rows, index, mults):
    """Week-block bootstrap interval of the mean of rows [(week, value)]."""
    a = per_week(rows, index)
    out = []
    for m in mults:
        n = s = 0.0
        for i, k in enumerate(m):
            if k:
                n += k * a[i][0]
                s += k * a[i][1]
        if n:
            out.append(s / n)
    return interval(out, max(20, len(mults) // 2))


def diff_mean_ci(rows_a, rows_b, index, mults):
    """Week-block bootstrap interval of mean(rows_a) - mean(rows_b); both row lists are resampled with the SAME weeks (rows_a may be a part of rows_b)."""
    a, b = per_week(rows_a, index), per_week(rows_b, index)
    out = []
    for m in mults:
        na = sa = nb = sb = 0.0
        for i, k in enumerate(m):
            if k:
                na += k * a[i][0]
                sa += k * a[i][1]
                nb += k * b[i][0]
                sb += k * b[i][1]
        if na and nb:
            out.append(sa / na - sb / nb)
    return interval(out, max(20, len(mults) // 2))


def ols(n, sx, sy, sxx, sxy, syy):
    """Slope, intercept, R squared and the classical t statistic of the slope from sums. None for each value that is not defined (n < 3, no spread in x)."""
    res = {"n": n, "slope": None, "intercept": None, "r2": None, "t": None, "se": None}
    if n < 3:
        return res
    cxx = sxx - sx * sx / n
    if cxx <= 1e-18:
        return res
    cxy = sxy - sx * sy / n
    cyy = syy - sy * sy / n
    b = cxy / cxx
    a = (sy - b * sx) / n
    sse = max(cyy - b * cxy, 0.0)
    res.update({"slope": b, "intercept": a, "r2": (cxy * cxy / (cxx * cyy)) if cyy > 1e-18 else 0.0})
    se2 = sse / (n - 2) / cxx
    res["se"] = math.sqrt(se2)
    res["t"] = b / res["se"] if se2 > 0 else None
    return res


def ols_pairs(pairs):
    n = len(pairs)
    return ols(n, sum(p[0] for p in pairs), sum(p[1] for p in pairs), sum(p[0] * p[0] for p in pairs), sum(p[0] * p[1] for p in pairs), sum(p[1] * p[1] for p in pairs))


def slope_ci(weeked, index, mults):
    """Week-block bootstrap interval of the OLS slope. weeked = [(week, x, y)]."""
    a = [[0, 0.0, 0.0, 0.0, 0.0, 0.0] for _ in range(len(index))]
    for w, x, y in weeked:
        i = index.get(w)
        if i is not None:
            r = a[i]
            r[0] += 1
            r[1] += x
            r[2] += y
            r[3] += x * x
            r[4] += x * y
            r[5] += y * y
    out = []
    for m in mults:
        t = [0.0] * 6
        for i, k in enumerate(m):
            if k:
                for j in range(6):
                    t[j] += k * a[i][j]
        s = ols(t[0], t[1], t[2], t[3], t[4], t[5])["slope"]
        if s is not None:
            out.append(s)
    return interval(out, max(20, len(mults) // 2))


def share_ci(weeked, index, mults):
    """Week-block bootstrap interval of a share. weeked = [(week, 1 or 0)] -> the mean."""
    return mean_ci(weeked, index, mults)


def trade_stats(rs):
    """n, win rate, mean R, total R, profit factor of a list of R values."""
    n = len(rs)
    if not n:
        return {"n": 0, "winRate": None, "meanR": None, "sumR": None, "profitFactor": None}
    gw, gl = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
    return {"n": n, "winRate": sum(1 for r in rs if r > 0) / float(n), "meanR": sum(rs) / n, "sumR": sum(rs), "profitFactor": (gw / gl) if gl > 0 else None}
