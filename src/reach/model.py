"""Reach probabilities for chart levels (decision D51). LIVE CONTEXT ONLY: a MODEL probability, UNTESTED, no claim of edge, never research, nothing here reaches the backtester (tests/radar/test_separation.py).
Pure functions, standard library only, no network.

NOT a Poisson model, whatever it was called in conversation: it is the driftless Brownian-motion FIRST-PASSAGE approximation. For a level at log-distance d = |ln(L / S)| from price S, with realized
volatility sigma per sqrt(hour) and horizon t hours (reflection principle, zero drift, continuous monitoring):
    P(touch within t) = 2 * (1 - Phi(d / (sigma * sqrt(t)))) = erfc(d / (sigma * sqrt(2 t)))
Known limits: no drift, constant volatility, no jumps or fat tails, returns assumed independent; real prices gap and cluster, so the number is an approximation that can be well off.
EMPIRICAL touch rate: over the recent hourly candles (never any candle before 2026-10-01, the live-data floor), the share of start hours after which the high (level above) or low (level below) reached the
same RELATIVE distance d within H hours of the start close. Windows overlap, so the samples are not independent and n overstates the information; it describes the recent past only.
"""
import math

HORIZONS = (("1h", 1), ("4h", 4), ("24h", 24))
SIGMA_WINDOW = 72          # hourly returns used for realized volatility (3 days)
MIN_RETURNS = 24
FLOOR_TS = 1790812800      # 2026-10-01T00:00:00Z: no candle before it is ever requested or used (same floor as src/alerts/feed.py HARD_FLOOR_TS)
LABEL = ("MODEL PROBABILITY, UNTESTED, NO EDGE CLAIM: a driftless random-walk first-passage approximation from recent realized volatility, next to the plain share of recent hours in which price "
         "reached the same relative distance. Not a forecast and not a signal; real prices have drift, gaps and fat tails.")


def reach_probability(distance_log, sigma_hour, hours):
    """P(touch within `hours`) for a log-distance, driftless Brownian motion. 1.0 at distance 0; 0.0 for impossible inputs."""
    if not (isinstance(distance_log, (int, float)) and math.isfinite(distance_log)) or sigma_hour <= 0 or hours <= 0 or not math.isfinite(sigma_hour):
        return 0.0
    d = abs(distance_log)
    if d == 0:
        return 1.0
    return math.erfc(d / (sigma_hour * math.sqrt(2.0 * hours)))


def realized_sigma_hour(closes, window=SIGMA_WINDOW):
    """Standard deviation of the last `window` hourly log returns (per sqrt(hour)); None if there are fewer than MIN_RETURNS."""
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    rets = rets[-window:]
    if len(rets) < MIN_RETURNS:
        return None
    m = sum(rets) / len(rets)
    var = sum((r - m) ** 2 for r in rets) / (len(rets) - 1)
    return math.sqrt(var)


def empirical_touch(candles, distance_log, direction, hours):
    """candles: [[t, o, h, l, c, v], ...] hourly, oldest first. direction 'up' (level above) or 'down'. Returns {"rate", "n"} (rate None if n = 0).
    A start is every candle i with at least `hours` candles after it; the excursion is measured from close[i]."""
    d = abs(distance_log)
    n = hits = 0
    for i in range(len(candles) - hours):
        base = candles[i][4]
        window = candles[i + 1:i + 1 + hours]
        if base <= 0:
            continue
        if direction == "up":
            exc = math.log(max(c[2] for c in window) / base)
        else:
            exc = math.log(min(c[3] for c in window) / base)
            exc = -exc
        n += 1
        hits += 1 if exc >= d - 1e-12 else 0
    return {"rate": (hits / float(n)) if n else None, "n": n}


def level_row(level, spot, sigma_hour, candles):
    """level: {"label", "price" (the edge price that is reached), ...} -> the level dict plus distance, model and empirical numbers."""
    price = level["price"]
    d = math.log(price / spot)
    side = "above" if d > 0 else "below" if d < 0 else "at"
    model = {k: reach_probability(d, sigma_hour, h) for k, h in HORIZONS}
    emp = {k: empirical_touch(candles, d, "up" if d > 0 else "down", h) for k, h in HORIZONS}
    return dict(level, distancePct=(price / spot - 1.0) * 100.0, side=side, model=model, empirical=emp)
