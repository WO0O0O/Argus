"""Institutional-pressure data sources (decision D52). LIVE CONTEXT ONLY, untested, never research. Two fixed public hosts, HTTPS GET, no key, through src/brief/net.py guards (https only, same-host
redirect refusal, 4 MB cap, a time budget that caps each socket operation: a per-operation cap, NOT a wall-clock limit on the whole request). No value from a request is put in a URL: only the
constants and whitelisted granularities below.
  Coinbase Exchange public candles  https://api.exchange.coinbase.com/products/BTC-USD/candles?granularity=G        rows [time, low, high, open, close, volume], newest first, at most 300
  Binance USD-M futures (fapi)      https://fapi.binance.com/futures/data/openInterestHist?symbol=BTCUSDT&period=P&limit=N       and   /fapi/v1/premiumIndex?symbol=BTCUSDT
The Coinbase premium is Coinbase BTC-USD against Binance BTCUSDT, so it also contains the USDT-to-USD basis; positive is read as relatively stronger US spot demand, which is an interpretation.
"""
import json
import math
import time
from urllib.parse import urlencode

from src.brief import net

COINBASE = "https://api.exchange.coinbase.com/products/BTC-USD/candles"
FAPI_OI = "https://fapi.binance.com/futures/data/openInterestHist"
FAPI_PREMIUM = "https://fapi.binance.com/fapi/v1/premiumIndex"
CB_GRANULARITY = (60, 300, 900, 3600, 86400)             # the only values Coinbase accepts that we use
OI_PERIODS = {60: "5m", 300: "5m", 900: "15m", 3600: "1h", 14400: "4h", 86400: "1d"}      # Binance has no 1m open-interest history: 1m uses 5m
OI_LIMIT = 500
TOTAL_DEADLINE_S = 20


def default_fetch():
    return net.make_fetch(TOTAL_DEADLINE_S, tries=1, timeout=8)


def _num(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return v if math.isfinite(v) else None


def cb_granularity_for(tf_seconds):
    """Largest Coinbase granularity that is not longer than the bar and divides it (4h uses 1h candles)."""
    ok = [g for g in CB_GRANULARITY if g <= tf_seconds and tf_seconds % g == 0]
    return max(ok) if ok else None


def coinbase_closes(fetch, granularity):
    """-> {open_time_seconds: close}. Raises ValueError on a bad shape."""
    if granularity not in CB_GRANULARITY:
        raise ValueError("granularity not allowed")
    d = json.loads(fetch(COINBASE + "?" + urlencode({"granularity": granularity})).decode("utf-8"))
    if not isinstance(d, list) or not d:
        raise ValueError("unexpected shape")
    out = {}
    for r in d[:300]:
        if isinstance(r, list) and len(r) >= 5:
            t, c = _num(r[0]), _num(r[4])
            if t is not None and c is not None and t > 0 and c > 0:
                out[int(t)] = c
    if not out:
        raise ValueError("no usable rows")
    return out


def open_interest_hist(fetch, tf_seconds):
    """-> [[time_seconds, open interest in BTC], ...] oldest first, for the Binance period matching the timeframe."""
    period = OI_PERIODS.get(tf_seconds)
    if period is None:
        raise ValueError("timeframe not allowed")
    d = json.loads(fetch(FAPI_OI + "?" + urlencode({"symbol": "BTCUSDT", "period": period, "limit": OI_LIMIT})).decode("utf-8"))
    if not isinstance(d, list) or not d:
        raise ValueError("unexpected shape")
    out = []
    for r in d[:OI_LIMIT]:
        if isinstance(r, dict):
            t, v = _num(r.get("timestamp")), _num(r.get("sumOpenInterest"))
            if t is not None and v is not None and t > 0 and v > 0:
                out.append([int(t // 1000), v])
    out.sort(key=lambda x: x[0])
    if not out:
        raise ValueError("no usable rows")
    return out


BINANCE_TICKER = "https://api.binance.com/api/v3/ticker/price"


def binance_price(fetch):
    d = json.loads(fetch(BINANCE_TICKER + "?" + urlencode({"symbol": "BTCUSDT"})).decode("utf-8"))
    p = _num(d.get("price")) if isinstance(d, dict) else None
    if p is None or p <= 0:
        raise ValueError("no usable price")
    return p


def premium_now(fetch):
    """Coinbase BTC-USD newest 1-minute close against the Binance BTCUSDT last price, in percent (the two reads are a few seconds apart)."""
    closes = coinbase_closes(fetch, 60)
    return (closes[max(closes)] / binance_price(fetch) - 1.0) * 100.0


def funding(fetch):
    """-> {"rate": last funding rate (fraction per 8 h), "nextTs": next funding time (seconds), "mark": mark price}."""
    d = json.loads(fetch(FAPI_PREMIUM + "?" + urlencode({"symbol": "BTCUSDT"})).decode("utf-8"))
    if not isinstance(d, dict):
        raise ValueError("unexpected shape")
    rate, nxt, mark = _num(d.get("lastFundingRate")), _num(d.get("nextFundingTime")), _num(d.get("markPrice"))
    if rate is None or abs(rate) > 0.05:
        raise ValueError("no usable funding")
    return {"rate": rate, "nextTs": int(nxt // 1000) if nxt else None, "mark": mark}


def now_s():
    return time.time()
