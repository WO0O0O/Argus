"""Volatility-targeted position-size helper (Q2, D58). A CALCULATOR ONLY: pure arithmetic on numbers handed in. It reads no account, imports nothing from src/risk, places no order and writes nothing.

  lots = risk in pounds / (stop distance in USD x contract size (BTC per lot) x GBP per USD), rounded DOWN to the lot step.
ATR is Wilder's ATR(n) on closed candles. 'Today's ATR percentile' ranks the latest ATR among all ATR values of the last N days; 'size vs a normal day' = median ATR / current ATR.
All thresholds are in config/quant_q2.json (sizing section); the contract size and minimum lot come from the cost profile (UNVERIFIED).
"""
import math


def atr_series(bars, n):
    """Wilder ATR(n) of ascending [t,o,h,l,c,...] bars. Returns a list the same length: None until n true ranges exist. A bar's true range uses the previous close of the list (no gap handling: the live feed is gapless)."""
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


def percentile_rank(values, x):
    """Share of values at or below x, as a fraction 0..1 (None for an empty list)."""
    if not values:
        return None
    return sum(1 for v in values if v <= x) / float(len(values))


def median(values):
    s = sorted(values)
    n = len(s)
    if not n:
        return None
    return s[n // 2] if n % 2 else (s[n // 2 - 1] + s[n // 2]) / 2.0


def atr_context(bars, n, bar_seconds, pct_days, min_days):
    """-> dict(atr, percentile, normalAtr, sizeVsNormal, daysUsed, enough) for the latest closed bar. bars must be closed bars only."""
    s = atr_series(bars, n)
    vals = [(b[0], a) for b, a in zip(bars, s) if a is not None]
    if not vals:
        return None
    last_t, cur = vals[-1]
    win = [a for t, a in vals if t > last_t - pct_days * 86400]
    days = (vals[-1][0] - vals[0][0]) / 86400.0 if len(vals) > 1 else 0.0
    used = min(float(pct_days), (last_t - vals[0][0]) / 86400.0 + bar_seconds / 86400.0)
    normal = median(win)
    return {"atr": cur, "percentile": percentile_rank(win, cur), "normalAtr": normal, "sizeVsNormal": (normal / cur) if cur > 0 and normal else None, "daysUsed": used, "values": len(win),
            "enough": used >= min_days, "spanDays": days, "lastBarTs": last_t}


def lots_for(balance_gbp, risk_pct, stop_points, contract_size, gbp_per_usd, lot_step, min_lot):
    """Position size in lots for a stop `stop_points` USD away. Returns dict(riskGbp, lotsExact, lots, actualRiskGbp, belowMin, notionalUsd needs a price so it is not here)."""
    if not all(isinstance(x, (int, float)) and math.isfinite(x) for x in (balance_gbp, risk_pct, stop_points, contract_size, gbp_per_usd, lot_step, min_lot)):
        raise ValueError("inputs must be finite numbers")
    if balance_gbp <= 0 or risk_pct <= 0 or stop_points <= 0 or contract_size <= 0 or gbp_per_usd <= 0 or lot_step <= 0:
        raise ValueError("balance, risk, stop, contract size, rate and lot step must be above zero")
    risk_gbp = balance_gbp * risk_pct / 100.0
    loss_per_lot = stop_points * contract_size * gbp_per_usd              # pounds lost per 1 lot if the stop is hit
    exact = risk_gbp / loss_per_lot
    steps = math.floor(exact / lot_step + 1e-9)
    lots = round(steps * lot_step, 8)
    below = lots < min_lot - 1e-12
    return {"riskGbp": risk_gbp, "lossPerLotGbp": loss_per_lot, "lotsExact": exact, "lots": 0.0 if below else lots, "belowMin": below, "actualRiskGbp": 0.0 if below else lots * loss_per_lot,
            "minLotRiskGbp": min_lot * loss_per_lot}
