"""Volume profile and SR-channel confluence (Q2, D58). Pure standard library. DESCRIPTIVE ("In-sample, not proven"): where the volume of a lookback traded, not a forecast.

profile(bars, cfg) spreads each bar's volume evenly over its low-to-high range across equal-width price bins, then finds the POC (largest bin), the 70% value area (VAH, VAL), high-volume
nodes (HVN) and low-volume nodes (LVN). score_channel(top, bottom, prof, cfg) = w_poc if the channel band contains the POC, plus w_hvn if it contains an HVN. All numbers are pinned in
config/quant_q2.json (profile and confluence sections) before any result.
"""
import math


def build_volumes(bars, bins, lo=None, hi=None):
    """bars: [t,o,h,l,c,v]. Returns (lo, hi, volumes[bins]) with lo/hi the lowest low and highest high unless given. Zero-volume bars add nothing."""
    if not bars:
        return None, None, [0.0] * bins
    lo = min(b[3] for b in bars) if lo is None else lo
    hi = max(b[2] for b in bars) if hi is None else hi
    if hi <= lo:                                           # a flat range: everything in the middle bin
        v = [0.0] * bins
        v[bins // 2] = sum(b[5] for b in bars if isinstance(b[5], (int, float)) and not isinstance(b[5], bool) and math.isfinite(b[5]) and b[5] > 0)
        return lo, hi, v
    w = (hi - lo) / bins
    vol = [0.0] * bins
    for b in bars:
        v = b[5]
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
            continue                                       # zero, negative, NaN, infinite or non-numeric volume adds nothing
        l, h = max(b[3], lo), min(b[2], hi)
        if h < l:
            continue
        i0 = min(bins - 1, int((l - lo) / w))
        if h - l < w * 1e-9:
            vol[i0] += v
            continue
        i1 = min(bins - 1, int((h - lo) / w))
        if i0 == i1:
            vol[i0] += v
            continue
        span = h - l
        for i in range(i0, i1 + 1):
            a, z = max(l, lo + i * w), min(h, lo + (i + 1) * w)
            if z > a:
                vol[i] += v * (z - a) / span
    return lo, hi, vol


def _smooth(vol, k):
    n, half = len(vol), k // 2
    out = []
    for i in range(n):
        a, z = max(0, i - half), min(n, i + half + 1)
        out.append(sum(vol[a:z]) / float(z - a))
    return out


def value_area(vol, poc, frac):
    """Index range (a, z) inclusive of the value area: from the POC bin add the larger neighbour (ties up) until the added volume reaches frac of the total."""
    total = sum(vol)
    a = z = poc
    got = vol[poc]
    n = len(vol)
    while got < frac * total and (a > 0 or z < n - 1):
        up = vol[z + 1] if z < n - 1 else -1.0
        dn = vol[a - 1] if a > 0 else -1.0
        if up >= dn:
            z += 1
            got += vol[z]
        else:
            a -= 1
            got += vol[a]
    return a, z


def profile(bars, cfg):
    """-> dict(low, high, binWidth, volumes, total, poc, vah, val, hvn[prices], lvn[prices], nBars) or None if there is no volume."""
    p = cfg["profile"]
    bins = p["bins"]
    lo, hi, vol = build_volumes(bars, bins)
    total = sum(vol)
    if lo is None or total <= 0:
        return None
    if hi <= lo:
        w = max(abs(lo) * 1e-6, 1e-9)
        lo, hi = lo - w * bins / 2.0, lo + w * bins / 2.0
    w = (hi - lo) / bins
    centre = lambda i: lo + (i + 0.5) * w
    poc = max(range(bins), key=lambda i: (vol[i], -i))               # the largest bin, the lowest on a tie
    a, z = value_area(vol, poc, p["va"])
    sm = _smooth(vol, p["smooth"])
    mean = sum(sm) / bins
    hw = p["halfwidth"]
    hvn, lvn = [], []
    for i in range(bins):
        nb = [sm[j] for j in range(max(0, i - hw), min(bins, i + hw + 1)) if j != i]
        if not nb:
            continue
        if sm[i] > max(nb) and sm[i] >= p["hvn"] * mean and i != poc:
            hvn.append(centre(i))
        elif sm[i] < min(nb) and sm[i] <= p["lvn"] * mean:
            lvn.append(centre(i))
    return {"low": lo, "high": hi, "binWidth": w, "volumes": vol, "total": total, "poc": centre(poc), "pocIndex": poc, "vah": lo + (z + 1) * w, "val": lo + a * w,
            "hvn": hvn, "lvn": lvn, "nBars": len(bars)}


def score_channel(top, bottom, prof, cfg):
    """Confluence score of one channel band against a profile: (score, containsPoc, containsHvn)."""
    f = cfg["confluence"]
    if prof is None or top < bottom:
        return 0, False, False
    has_poc = bottom <= prof["poc"] <= top
    has_hvn = any(bottom <= x <= top for x in prof["hvn"])
    return (f["w_poc"] if has_poc else 0) + (f["w_hvn"] if has_hvn else 0), has_poc, has_hvn


def tier_of_score(score, cfg):
    f = cfg["confluence"]
    return "HIGH" if score >= f["high_min"] else ("NONE" if score <= f["none_max"] else "MID")
