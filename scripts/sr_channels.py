"""Stdlib port of LonesomeTheBlue 'Support Resistance Channels' (pine/sr_channels_lonesomethebue.pine).

LICENCE: this file is a port of the MPL-2.0 licensed TradingView indicator by LonesomeTheBlue and is therefore
distributed under the Mozilla Public License 2.0 (file-level); https://mozilla.org/MPL/2.0/ . The rest of the repository is MIT.

UNVALIDATED against TradingView output: no TradingView export was available to compare. Treat as a
careful reading of the saved pine source, not as a verified clone.

Faithfulness notes
- Pivots (ta.pivothigh/low, prd left+right) are only known `prd` bars AFTER the pivot bar (confirmation
  bar i refers to bar i-prd). No look-ahead: state at bar i uses bars 0..i only.
- Tie rule in the pivot test (left side strict, right side allows equal) is an assumption about the
  Pine built-in; ties are rare in real price data.
- Pine ta.highest(300)/lowest(300) are na before 300 bars, so no channel is valid before the first pivot
  event at or after bar index width_bars-1. States before that are None.
- Pivot expiry: pivots whose age (bar_index - detection bar) > loopback are dropped.
- Strength: 20 per pivot inside the merged channel, plus the count of bars y=0..loopback (current bar
  back) whose high or low touches the channel.
- The saved pine file's final sort loop sets stren[y] but never writes stren[x] (upstream does). The
  selection loop already yields non-increasing strength, so the sort never fires; restore_sort toggles
  the variant and the self-check asserts both agree.
Usage: python3 -I scripts/sr_channels.py --selfcheck
       python3 -I scripts/sr_channels.py --demo 60      (latest channels on N-minute candles)
"""
import csv
import os
import random
import sys
from bisect import bisect_right


def resample(rows, minutes):
    """rows: list of (epoch, low, high, open, close) at 1m, contiguous. UTC-aligned full buckets only.
    Returns list of (t_start, o, h, l, c)."""
    sec = minutes * 60
    out, cur, key, cnt = [], None, None, 0
    for t, lo, hi, op, cl in rows:
        k = t // sec
        if k != key:
            if cur is not None and cnt == minutes:
                out.append(cur)
            key, cnt = k, 0
            cur = [k * sec, op, hi, lo, cl]
        else:
            cur[2] = max(cur[2], hi)
            cur[3] = min(cur[3], lo)
            cur[4] = cl
        cnt += 1
    if cur is not None and cnt == minutes:
        out.append(cur)
    return [tuple(x) for x in out]


def load_1m(path):
    rows = []
    with open(path, newline="") as f:
        rd = csv.reader(f)
        next(rd)
        for r in rd:
            rows.append((int(r[0]), float(r[1]), float(r[2]), float(r[3]), float(r[4])))
    return rows


def _is_pivot_high(h, i, prd):
    c = i - prd
    if c < prd:
        return None
    v = h[c]
    for j in range(c - prd, i + 1):
        if j == c:
            continue
        if j < c and h[j] >= v:
            return None
        if j > c and h[j] > v:
            return None
    return v


def _is_pivot_low(l, i, prd):
    c = i - prd
    if c < prd:
        return None
    v = l[c]
    for j in range(c - prd, i + 1):
        if j == c:
            continue
        if j < c and l[j] <= v:
            return None
        if j > c and l[j] < v:
            return None
    return v


def compute(highs, lows, prd=10, chan_w=5, minstrength=1, maxnumsr=6, loopback=290,
            width_bars=300, restore_sort=False, debug=False):
    """Returns states: list (per bar) of None or tuple of (top, bottom, strength), at most maxnumsr.
    debug=True also returns list of (bar, pivot_list_copy) at each pivot event."""
    n = len(highs)
    pvals, plocs = [], []  # index 0 = newest (array.unshift)
    sr = []  # current channels as (top, bottom, strength)
    valid = False
    states, dbg = [], []
    for i in range(n):
        ph = _is_pivot_high(highs, i, prd)
        pl = _is_pivot_low(lows, i, prd)
        if ph is not None or pl is not None:
            pvals.insert(0, ph if ph is not None else pl)
            plocs.insert(0, i)
            while plocs and i - plocs[-1] > loopback:
                plocs.pop()
                pvals.pop()
            if debug:
                dbg.append((i, list(zip(pvals, plocs))))
            if i >= width_bars - 1:
                cw = (max(highs[i - width_bars + 1:i + 1]) - min(lows[i - width_bars + 1:i + 1])) * chan_w / 100.0
                valid = True
                sr = _channels(pvals, highs, lows, i, cw, minstrength, loopback, restore_sort)
            # before warm-up Pine's cwidth is na: nothing valid, handled by `valid` flag
        states.append(tuple(sr[:maxnumsr]) if valid else None)
    return (states, dbg) if debug else states


def _channels(pvals, highs, lows, i, cw, minstrength, loopback, restore_sort):
    m = len(pvals)
    supres = []  # [strength, hi, lo] per pivot
    for x in range(m):
        lo = hi = pvals[x]
        numpp = 0
        for y in range(m):
            cpp = pvals[y]
            wdth = hi - cpp if cpp <= hi else cpp - lo
            if wdth <= cw:
                if cpp <= hi:
                    lo = min(lo, cpp)
                else:
                    hi = max(hi, cpp)
                numpp += 20
        supres.append([numpp, hi, lo])
    first = max(0, i - loopback)
    for x in range(m):
        h, l = supres[x][1], supres[x][2]
        s = 0
        for k in range(first, i + 1):
            hk, lk = highs[k], lows[k]
            if (hk <= h and hk >= l) or (lk <= h and lk >= l):
                s += 1
        supres[x][0] += s
    out, stren = [], [0.0] * 10
    src = 0
    for _ in range(m):
        stv, stl = -1.0, -1
        for y in range(m):
            if supres[y][0] > stv and supres[y][0] >= minstrength * 20:
                stv, stl = supres[y][0], y
        if stl >= 0:
            hh, ll = supres[stl][1], supres[stl][2]
            out.append([hh, ll])
            stren[src] = supres[stl][0]
            for y in range(m):
                if (supres[y][1] <= hh and supres[y][1] >= ll) or (supres[y][2] <= hh and supres[y][2] >= ll):
                    supres[y][0] = -1
            src += 1
            if src >= 10:
                break
    for x in range(9):
        for y in range(x + 1, 10):
            if stren[y] > stren[x] and y < len(out) and x < len(out):
                tmp = stren[y]
                stren[y] = stren[x]
                if restore_sort:
                    stren[x] = tmp
                out[x], out[y] = out[y], out[x]
    return [(c[0], c[1], stren[k]) for k, c in enumerate(out)]


def state_at(bar_starts, states, tf_sec, t):
    """State after the last tf bar that closed at or before epoch t (bar start + tf_sec <= t)."""
    k = bisect_right(bar_starts, t - tf_sec) - 1
    return states[k] if k >= 0 else None


def selfcheck():
    ok = 0

    def check(cond, msg):
        nonlocal ok
        assert cond, "SELFCHECK FAIL: " + msg
        ok += 1

    # 1. pivot detection + confirmation delay (prd=2): spike high 50 at idx 3, spike low at idx 9
    h = [10, 10, 10, 50, 10, 10, 10, 10, 10, 10, 10, 10, 10, 10]
    l = [8, 8, 8, 48, 8, 8, 8, 8, 8, -30, 8, 8, 8, 8]
    h[9] = 10
    check(_is_pivot_high(h, 5, 2) == 50, "pivot high confirmed at idx+prd")
    check(_is_pivot_high(h, 4, 2) is None, "pivot high NOT known at idx+prd-1 (no look-ahead)")
    check(_is_pivot_low(l, 11, 2) == -30, "pivot low confirmed at idx+prd")
    check(_is_pivot_low(l, 10, 2) is None, "pivot low NOT known one bar early")
    # 2. hand-computed channel: two highs 50 and 52, range 44, width 5% = 2.2 -> one merged channel
    H = [10] * 20
    H[3], H[10] = 50, 52
    L = [x - 2 for x in H]
    st, dbg = compute(H, L, prd=2, chan_w=5, minstrength=1, maxnumsr=6, loopback=8, width_bars=10, debug=True)
    check(all(s is None for s in st[:12]), "no channel before first post-warm-up pivot event (bar 12)")
    check(st[12] == ((52, 50, 41),), f"hand-computed channel (52,50,strength 41), got {st[12]}")
    check(st[19] == st[12], "state persists between pivot events")
    # 3. loopback expiry: a later pivot at idx 18 (detected bar 20) expires the idx-3 pivot (detected bar 5, age 15 > 8)
    H2 = H + [10] * 4
    H2[18] = 51
    L2 = [x - 2 for x in H2]
    st2, dbg2 = compute(H2, L2, prd=2, chan_w=5, minstrength=1, maxnumsr=6, loopback=8, width_bars=10, debug=True)
    last = [d for d in dbg2 if d[0] == 20][0][1]
    check([loc for _, loc in last] == [20, 12], f"expired pivot dropped, kept detection bars [20,12], got {[loc for _, loc in last]}")
    # 4. prefix invariance on a random walk with default settings (no look-ahead anywhere)
    rng = random.Random(7)
    p, hh, ll = 100.0, [], []
    for _ in range(700):
        p += rng.gauss(0, 1)
        hh.append(p + abs(rng.gauss(0, .5)))
        ll.append(p - abs(rng.gauss(0, .5)))
    full = compute(hh, ll)
    for cut in (350, 520, 640):
        part = compute(hh[:cut], ll[:cut])
        check(part == full[:cut], f"prefix invariance at {cut}")
    check(any(s for s in full[400:]), "random walk produces channels after warm-up")
    # 5. sort variants agree (sort never fires)
    check(compute(hh, ll, restore_sort=True) == full, "restore_sort variant identical")
    # 6. non-increasing strength and max 6 channels
    for s in full:
        if s:
            check(len(s) <= 6, "max 6 channels")
            check(all(s[k][2] >= s[k + 1][2] for k in range(len(s) - 1)), "strength sorted descending")
            break
    # 7. resample alignment
    rows = [(1749513600 + 60 * k, 1, 2, 1, 2) for k in range(30)]
    check(len(resample(rows, 15)) == 2 and resample(rows, 15)[1][0] == 1749513600 + 900, "15m resample")
    print(f"selfcheck OK ({ok} assertions). Unvalidated against TradingView output.")


if __name__ == "__main__":
    if "--selfcheck" in sys.argv:
        selfcheck()
    elif "--demo" in sys.argv:
        mins = int(sys.argv[sys.argv.index("--demo") + 1])
        here = os.path.dirname(os.path.abspath(__file__))
        rows = load_1m(os.path.join(here, "..", "data", "raw", "coinbase_btcusd_1m.csv"))
        bars = resample(rows, mins)
        s = compute([b[2] for b in bars], [b[3] for b in bars])
        print(f"{mins}m bars={len(bars)} last state (top,bottom,strength):")
        for c in (s[-1] or ()):
            print("  %.2f %.2f %d" % c)
    else:
        print(__doc__)
