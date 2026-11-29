"""Regime forecast with the hourly Markov matrix (Q3, D59). Pure standard library. DESCRIPTIVE and in-sample ("In-sample, not proven").

forecast_paths   probability of each regime h hours ahead (the matrix to the power h, row of the starting regime), h = 0 .. N
stationary       long-run distribution (None when the chain has no single one)
convergence      first hour at which the starting regime no longer matters (total variation distance to the stationary distribution)
predictions      the walk-forward 4-hour forecasts: an EXPANDING fit, refit each UTC midnight from transitions completed at or before that bar, never any later data
calibrate        Brier score against the stationary baseline, reliability diagram, week-block bootstrap interval
"""
from . import q3stats as S

HOUR = 3600
DAY = 86400
N = 4


def probs_from_counts(counts):
    """4x4 counts -> row probabilities, or None if any row has no observed next hour (the matrix would be incomplete)."""
    rows = []
    for r in counts:
        t = sum(r)
        if t <= 0:
            return None
        rows.append([c / float(t) for c in r])
    return rows


def vecmat(v, P):
    return [sum(v[i] * P[i][j] for i in range(N)) for j in range(N)]


def matmul(A, B):
    return [[sum(A[i][k] * B[k][j] for k in range(N)) for j in range(N)] for i in range(N)]


def matpow(P, h):
    R = [[1.0 if i == j else 0.0 for j in range(N)] for i in range(N)]
    base = [row[:] for row in P]
    while h > 0:
        if h & 1:
            R = matmul(R, base)
        base = matmul(base, base)
        h >>= 1
    return R


def stationary(P):
    """The long-run distribution: every row of P to a very high power, which must agree across rows (else the chain has no single long-run distribution: None)."""
    M = [row[:] for row in P]
    for _ in range(40):
        M = matmul(M, M)
    avg = [sum(M[i][j] for i in range(N)) / N for j in range(N)]
    if max(abs(M[i][j] - avg[j]) for i in range(N) for j in range(N)) > 1e-7:
        return None
    s = sum(avg)
    return [x / s for x in avg]


def tv(a, b):
    return 0.5 * sum(abs(x - y) for x, y in zip(a, b))


def forecast_paths(P, start, hours):
    """-> [dist at h = 0, 1, ..., hours] for a chain that is in regime index `start` at h = 0."""
    v = [1.0 if i == start else 0.0 for i in range(N)]
    out = [v]
    for _ in range(hours):
        v = vecmat(v, P)
        out.append(v)
    return out


def convergence(P, pi, tv_max, max_hours, curve_hours=72):
    """-> {"hours": first n at which EVERY starting regime is within tv_max of pi (None if never within max_hours), "perStart": the same for each start, "curve": worst-start distance for h = 0 .. curve_hours}."""
    vs = [[1.0 if i == s else 0.0 for i in range(N)] for s in range(N)]
    first = [None] * N
    curve, hours = [], None
    for h in range(0, max_hours + 1):
        d = [tv(v, pi) for v in vs]
        if h <= curve_hours:
            curve.append(max(d))
        for s in range(N):
            if first[s] is None and d[s] <= tv_max:
                first[s] = h
        if hours is None and max(d) <= tv_max:
            hours = h
        if hours is not None and h >= curve_hours:
            break
        vs = [vecmat(v, P) for v in vs]
    return {"hours": hours, "perStart": first, "curve": curve}


def predictions(times, states, ix, horizon, min_fit_days):
    """Walk-forward forecasts. times ascending hourly unix seconds, states the regime name or None for each. ix maps a regime name to 0..3.
    Yields (position t, forecast of the regime `horizon` hours later [4 floats], stationary of the SAME fit [4 floats], regime index at t, regime index at t+horizon or None).
    Fit rule: counts of transitions (k-1 to k) with both hours classified and exactly one hour apart, for k up to and including the position being forecast; the matrix and the stationary
    distribution are refit at each bar whose time is 00:00 UTC, and the forecasts of the following hours use the latest refit. The first forecast comes min_fit_days after the first transition.
    Nothing after position t is read to make the forecast at t; the outcome (t + horizon) is only attached for scoring."""
    counts = [[0] * N for _ in range(N)]
    at = dict((t, i) for i, t in enumerate(times))
    P = pi = Ph = None
    t_first = None
    for k in range(len(times)):
        if k > 0 and states[k - 1] is not None and states[k] is not None and times[k] - times[k - 1] == HOUR:
            counts[ix[states[k - 1]]][ix[states[k]]] += 1
            if t_first is None:
                t_first = times[k - 1]
        if times[k] % DAY == 0 and t_first is not None:
            P = probs_from_counts(counts)
            pi = stationary(P) if P else None
            Ph = matpow(P, horizon) if pi else None
            if not pi:
                P = Ph = None
        if states[k] is None or Ph is None or t_first is None or times[k] - t_first < min_fit_days * DAY:
            continue
        j = at.get(times[k] + horizon * HOUR)
        out = ix[states[j]] if j is not None and states[j] is not None else None
        yield k, Ph[ix[states[k]]], pi, ix[states[k]], out


def calibrate(times, states, ix, horizon, min_fit_days, bins, weeks_index, mults):
    """Score the walk-forward forecasts. -> a dict (n hours scored, Brier of the Markov forecast / the stationary baseline / persistence, the primary difference and its week-block interval,
    accuracy of the most likely regime, the reliability diagram). Only hours whose outcome exists are scored."""
    sc = []
    rel = [[0, 0.0, 0.0] for _ in range(bins)]          # per bin: n, sum predicted, sum observed
    bm = bb = bp = 0.0
    hit_m = hit_b = 0
    diffs, pdiffs = [], []
    for k, p, pi, s0, out in predictions(times, states, ix, horizon, min_fit_days):
        if out is None:
            continue
        o = [1.0 if j == out else 0.0 for j in range(N)]
        a = sum((p[j] - o[j]) ** 2 for j in range(N))
        b = sum((pi[j] - o[j]) ** 2 for j in range(N))
        c = 2.0 if s0 != out else 0.0                    # persistence: 100% that the regime stays; wrong costs (1)^2 + (1)^2
        bm += a
        bb += b
        bp += c
        hit_m += 1 if max(range(N), key=lambda j: p[j]) == out else 0
        hit_b += 1 if max(range(N), key=lambda j: pi[j]) == out else 0
        diffs.append((S.week_of(times[k]), a - b))
        pdiffs.append((S.week_of(times[k]), a - c))
        for j in range(N):
            i = min(int(p[j] * bins), bins - 1)
            rel[i][0] += 1
            rel[i][1] += p[j]
            rel[i][2] += o[j]
        sc.append(k)
    n = len(sc)
    res = {"n": n, "brierMarkov": None, "brierBaseline": None, "brierPersistence": None, "diffPersistence": None, "diffPersistenceCi95": None, "diff": None, "diffCi95": None, "skill": None, "accuracyMarkov": None, "accuracyBaseline": None,
           "reliability": [{"lo": i / float(bins), "hi": (i + 1) / float(bins), "n": r[0], "meanPred": (r[1] / r[0]) if r[0] else None, "observed": (r[2] / r[0]) if r[0] else None} for i, r in enumerate(rel)]}
    if n:
        res.update({"brierMarkov": bm / n, "brierBaseline": bb / n, "brierPersistence": bp / n, "diffPersistence": (bm - bp) / n, "diff": (bm - bb) / n, "skill": (1.0 - bm / bb) if bb > 0 else None,
                    "accuracyMarkov": hit_m / float(n), "accuracyBaseline": hit_b / float(n)})
        res["diffCi95"] = S.mean_ci(diffs, weeks_index, mults) if mults else None
        res["diffPersistenceCi95"] = S.mean_ci(pdiffs, weeks_index, mults) if mults else None      # secondary: persistence is a hard 0/1 forecast (100% that the regime stays), so it is a blunt yardstick
        res["firstForecast"] = times[sc[0]]
        res["lastForecast"] = times[sc[-1]]
    return res
