"""BTC gamma exposure (GEX) from Deribit public option data (decision D49). LIVE CONTEXT ONLY: not research, untested as a predictor, nothing here is read by or reaches the backtester
(tests/radar/test_separation.py). Pure functions, standard library only, no network (deribit.py and app/gex.py fetch).

METHOD (own implementation; the sign convention and the per-1%-move scaling follow the method note of simonro/Edge-GEX-Lab, MIT, https://github.com/simonro/Edge-GEX-Lab; no code was copied):
  gamma (Black-Scholes, r = q = 0, a stated approximation) = phi(d1) / (S * sigma * sqrt(T)),   d1 = (ln(S/K) + 0.5 sigma^2 T) / (sigma sqrt(T)),   sigma = Deribit mark_iv / 100
  S in the gamma formula is the expiry's own forward (Deribit underlying_price = spot x fr, fr held fixed when spot is moved); the dollar scaling below uses the index spot.
  GEX per instrument (USD of dealer delta change per 1% move in spot) = sign * gamma * open_interest * S^2 * 0.01
  (Edge-GEX-Lab multiplies by 100 for the equity-option contract size; a Deribit BTC option is 1 BTC per contract and its open_interest is already in BTC, so the factor is 1.)
DEALER-SIGN ASSUMPTION (an assumption, not data): calls count positive and puts negative, i.e. dealers are taken to be long calls and short puts. Real dealer positioning is not public. On a crypto
venue this is contested; the gamma flip and the walls move if the assumption is wrong. Implied volatility is held fixed when spot is moved (sticky strike). Treat every number as context.
Gamma flip = the spot price where the summed signed GEX of the chain changes sign, searched in a band around spot (the zero crossing nearest to spot, linear interpolation); None if there is none.
Call wall = the strike with the largest positive call GEX; put wall = the strike with the largest negative put GEX (both at current spot, summed over the chosen expiries).
"""
import calendar
import math
import re

NAME_RE = re.compile(r"^BTC-(\d{1,2})([A-Z]{3})(\d{2})-(\d{1,7})-([CP])$")
MONTHS = {m: i for i, m in enumerate(["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"], 1)}
SECONDS_PER_YEAR = 365.0 * 86400
MIN_T_YEARS = 3600.0 / SECONDS_PER_YEAR          # under one hour to expiry: gamma explodes and means nothing, skipped
IV_MIN, IV_MAX = 0.05, 5.0                       # mark_iv between 5% and 500%, else the row is dropped
BAND, STEPS = 0.20, 80                           # flip search: spot -20% to +20% in 0.5% steps
EXPIRY_HOUR_UTC = 8                              # Deribit options expire 08:00 UTC
SIGN_ASSUMPTION = "Dealer sign ASSUMED: calls positive, puts negative (dealers long calls, short puts), as in the Edge-GEX-Lab method (MIT). Real positioning is not public. Context only, untested."


def parse_name(name):
    """'BTC-26MAR27-40000-C' -> (expiry unix seconds, strike, 'C'|'P'), or None."""
    m = NAME_RE.match(name) if isinstance(name, str) else None
    if not m or m.group(2) not in MONTHS:
        return None
    day, mon, yy, strike = int(m.group(1)), MONTHS[m.group(2)], 2000 + int(m.group(3)), int(m.group(4))
    try:
        ts = calendar.timegm((yy, mon, day, EXPIRY_HOUR_UTC, 0, 0))
    except (ValueError, OverflowError):
        return None
    if not 1 <= day <= calendar.monthrange(yy, mon)[1]:
        return None
    return ts, float(strike), m.group(5)


def bs_gamma(S, K, sigma, T):
    """Black-Scholes gamma, r = q = 0. Returns 0.0 for non-positive inputs."""
    if S <= 0 or K <= 0 or sigma <= 0 or T <= 0:
        return 0.0
    st = sigma * math.sqrt(T)
    d1 = (math.log(S / K) + 0.5 * sigma * sigma * T) / st
    return math.exp(-0.5 * d1 * d1) / math.sqrt(2.0 * math.pi) / (S * st)


def _finite(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def rows_from_summary(result, now_ts):
    """Deribit get_book_summary_by_currency 'result' list -> (spot, asof_ts, rows). Every row is validated; bad rows are dropped, never guessed."""
    rows, spots, asof = [], [], []
    for r in result if isinstance(result, list) else []:
        if not isinstance(r, dict):
            continue
        p = parse_name(r.get("instrument_name"))
        oi, iv, sp = r.get("open_interest"), r.get("mark_iv"), r.get("estimated_delivery_price")
        if p is None or not (_finite(oi) and _finite(iv) and _finite(sp)) or oi <= 0 or sp <= 0:
            continue
        T = (p[0] - now_ts) / SECONDS_PER_YEAR
        sigma = iv / 100.0
        if T < MIN_T_YEARS or not IV_MIN <= sigma <= IV_MAX:
            continue
        und = r.get("underlying_price")
        fr = und / sp if _finite(und) and und > 0 and 0.5 < und / sp < 2.0 else 1.0          # forward over index of this expiry; falls back to 1 (no adjustment) on a missing or absurd value
        rows.append({"strike": p[1], "type": p[2], "oi": float(oi), "iv": sigma, "T": T, "days": T * 365.0, "fr": fr, "fb": not (_finite(und) and und > 0 and 0.5 < und / sp < 2.0)})
        spots.append(float(sp))
        if _finite(r.get("creation_timestamp")):
            asof.append(r["creation_timestamp"] / 1000.0)
    spots.sort()
    spot = spots[len(spots) // 2] if spots else None          # the index price is the same on every row; the median is robust to one bad row
    return spot, (max(asof) if asof else None), rows


def row_gex(row, S):
    sign = 1.0 if row["type"] == "C" else -1.0
    F = S * row.get("fr", 1.0)         # gamma is evaluated at the expiry's own forward (Deribit underlying_price), which moves with spot; the dollar scaling uses spot S
    return sign * bs_gamma(F, row["strike"], row["iv"], row["T"]) * row["oi"] * S * S * 0.01


def net_gex(rows, S):
    return sum(row_gex(r, S) for r in rows)


def per_strike(rows, S):
    out = {}
    for r in rows:
        d = out.setdefault(r["strike"], {"strike": r["strike"], "call": 0.0, "put": 0.0, "net": 0.0})
        g = row_gex(r, S)
        d["call" if r["type"] == "C" else "put"] += g
        d["net"] += g
    return out


def gamma_flip(rows, spot, band=BAND, steps=STEPS):
    """Zero crossing of net GEX nearest to spot, or None."""
    pts = [(spot * (1 + band * (2.0 * i / steps - 1)), 0.0) for i in range(steps + 1)]
    pts = [(s, net_gex(rows, s)) for s, _ in pts]
    best = None
    for (s0, g0), (s1, g1) in zip(pts, pts[1:]):
        if g0 == 0.0 or (g0 < 0) != (g1 < 0):
            x = s0 if g1 == g0 else s0 + (0.0 - g0) * (s1 - s0) / (g1 - g0)
            if best is None or abs(x - spot) < abs(best - spot):
                best = x
    return best


def compute(rows, spot, max_days=None, top_n=5):
    """GEX summary for the chosen expiries (max_days None = all)."""
    sel = [r for r in rows if max_days is None or r["days"] <= max_days]
    if not sel or not _finite(spot) or spot <= 0:
        return {"ok": False, "error": "No usable option rows for this filter.", "n": len(sel)}
    ps = per_strike(sel, spot)
    calls = max(ps.values(), key=lambda d: d["call"])
    puts = min(ps.values(), key=lambda d: d["put"])
    top = sorted(ps.values(), key=lambda d: -abs(d["net"]))[:top_n]
    flip = gamma_flip(sel, spot)
    return {"ok": True, "spot": spot, "n": len(sel), "forwardFallbacks": sum(1 for r in sel if r.get("fb")), "maxDays": max_days, "netTotal": net_gex(sel, spot), "gammaFlip": flip,
            "callWall": {"strike": calls["strike"], "gex": calls["call"]} if calls["call"] > 0 else None,
            "putWall": {"strike": puts["strike"], "gex": puts["put"]} if puts["put"] < 0 else None,
            "top": [{"strike": d["strike"], "net": d["net"], "call": d["call"], "put": d["put"]} for d in top],
            "unit": "USD of dealer delta change per 1% move in spot (signed under the stated assumption)", "assumption": SIGN_ASSUMPTION}


def pine(res, asof_text=""):
    """Pine v5 text of the levels (hline with constant prices), to paste into TradingView. Labelled context, untested."""
    if not res.get("ok"):
        return ""
    lines = ["//@version=5", 'indicator("BTC GEX levels (context, untested)", overlay=true)', "// %s %s" % (asof_text, SIGN_ASSUMPTION)]

    def hl(price, title, color):
        lines.append('hline(%d, "%s", color=%s)' % (round(price), title, color))
    if res.get("gammaFlip") is not None:
        hl(res["gammaFlip"], "Gamma flip", "color.orange")
    if res.get("callWall"):
        hl(res["callWall"]["strike"], "Call wall", "color.green")
    if res.get("putWall"):
        hl(res["putWall"]["strike"], "Put wall", "color.red")
    for i, t in enumerate(res["top"], 1):
        hl(t["strike"], "GEX strike %d" % i, "color.gray")
    return "\n".join(lines) + "\n"
