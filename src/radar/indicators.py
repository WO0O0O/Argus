"""Context indicators for the ONE context line of an alert: RSI(14) on 1h and 1d, and the daily close against EMA50 / EMA200. Pure functions, research-safe.

They are CONTEXT, never triggers: nothing here decides whether an alert fires. RSI is Wilder's (the TradingView default, RMA smoothing); EMA is seeded with the simple average
of the first n closes. Both need enough history to settle (the radar passes the full daily history and 100 hourly bars); with less than n+1 closes they return None.
"""


def rsi(closes, n=14):
    if len(closes) <= n:
        return None
    gains = losses = 0.0
    for i in range(1, n + 1):
        d = closes[i] - closes[i - 1]
        gains += d if d > 0 else 0.0
        losses += -d if d < 0 else 0.0
    avg_g, avg_l = gains / n, losses / n
    for i in range(n + 1, len(closes)):
        d = closes[i] - closes[i - 1]
        avg_g = (avg_g * (n - 1) + (d if d > 0 else 0.0)) / n
        avg_l = (avg_l * (n - 1) + (-d if d < 0 else 0.0)) / n
    if avg_l == 0:
        return 100.0 if avg_g > 0 else 50.0
    return 100.0 - 100.0 / (1.0 + avg_g / avg_l)


def ema(closes, n):
    if len(closes) < n:
        return None
    k = 2.0 / (n + 1)
    e = sum(closes[:n]) / n
    for c in closes[n:]:
        e = c * k + e * (1 - k)
    return e


def context(h1_closes, d_closes):
    """h1_closes: hourly closes including the forming hour as the last value. d_closes: daily closes including the forming day (price) as the last value.
    Returns a dict (values None when there is not enough history)."""
    price = d_closes[-1] if d_closes else (h1_closes[-1] if h1_closes else None)
    e50, e200 = ema(d_closes, 50), ema(d_closes, 200)
    return {"rsi_1h": rsi(h1_closes), "rsi_1d": rsi(d_closes), "ema50_1d": e50, "ema200_1d": e200, "price": price}


def _pos(price, e):
    if price is None or e is None:
        return "n/a"
    return "above" if price >= e else "below"


def context_line(ctx):
    """One short line, e.g. 'RSI(14) 1h 31 | 1d 44. Daily close: below EMA50 (-4.1%), above EMA200 (+8.3%).'"""
    def f(x):
        return "n/a" if x is None else "%.0f" % x

    def d(price, e):
        return "" if price is None or e is None or e == 0 else " (%+.1f%%)" % ((price / e - 1) * 100)

    p = ctx.get("price")
    return "RSI(14) 1h %s | 1d %s. Daily: %s EMA50%s, %s EMA200%s." % (
        f(ctx.get("rsi_1h")), f(ctx.get("rsi_1d")), _pos(p, ctx.get("ema50_1d")), d(p, ctx.get("ema50_1d")), _pos(p, ctx.get("ema200_1d")), d(p, ctx.get("ema200_1d")))
