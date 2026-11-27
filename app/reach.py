"""Reach-probability view for the Chart tab (decision D51): GET /api/reach?symbol=BTCUSDT. LIVE CONTEXT ONLY. It composes three existing read-only sources and adds no network call of its own:
hourly candles from app/candles.py (the D46 fetch, started no earlier than 2026-10-01), the radar channels from the app/channels.py accessor (state file, D42) and the GEX levels from app/gex.py (D49).
The result is a MODEL probability, untested, no claim of edge. Python 3.9 compatible."""
import threading
import time

from src.reach import model

SYMBOLS = ("BTCUSDT",)
CACHE_S = 60
LOOKBACK_S = 30 * 86400
MAX_CHANNELS = 25


class ReachView:
    def __init__(self, candles, channels, gex, now=time.time):
        self._candles, self._channels, self._gex, self._now = candles, channels, gex, now
        self._lock = threading.Lock()
        self._cache = {}

    def valid(self, symbol):
        return symbol in SYMBOLS

    def _levels(self, symbol, spot, with_gex):
        out, notes = [], []
        ch = self._channels.get(symbol)
        if ch.get("present"):
            for c in sorted(ch["channels"], key=lambda x: -x["score"])[:MAX_CHANNELS]:
                if c["top"] < spot:
                    price, side = c["top"], "below"            # a support zone under price: the edge price reaches first is its top
                elif c["bottom"] > spot:
                    price, side = c["bottom"], "above"         # a resistance zone above price: its bottom edge
                else:
                    continue                                   # price is inside the zone: nothing to reach
                out.append({"src": "sr", "label": "%s %s %s" % (c["tf"], c["tier"], "support (high edge)" if side == "below" else "resistance (low edge)"), "tf": c["tf"], "tier": c["tier"], "score": c["score"], "price": price})
        code, g = self._gex.get("BTC", "all") if with_gex else (0, {})
        if with_gex and not (code == 200 and g.get("ok")):
            notes.append("GEX levels left out: " + str(g.get("error") or "the options feed failed") + " (they are hidden, not guessed).")
        if code == 200 and g.get("ok"):
            if isinstance(g.get("gammaFlip"), (int, float)):
                out.append({"src": "gex", "label": "GEX flip", "price": g["gammaFlip"]})
            if g.get("callWall"):
                out.append({"src": "gex", "label": "GEX call wall", "price": g["callWall"]["strike"]})
            if g.get("putWall"):
                out.append({"src": "gex", "label": "GEX put wall", "price": g["putWall"]["strike"]})
        return [lv for lv in out if lv["price"] > 0], notes

    def get(self, symbol="BTCUSDT", with_gex=False):
        """Returns (http_code, dict)."""
        now = self._now()
        with self._lock:
            hit = self._cache.get(with_gex)
            if hit and now - hit["at"] < CACHE_S:
                return 200, hit["body"]
        code, c = self._candles.get(symbol, "1h", 1000, since=now - LOOKBACK_S)
        if code != 200 or not c.get("ok") or len(c["candles"]) < model.MIN_RETURNS + 1:
            return 200, {"ok": False, "symbol": symbol, "label": model.LABEL, "error": "Not enough recent hourly candles for a volatility estimate (needs %d; the feed may be down)." % (model.MIN_RETURNS + 1)}
        allc = c["candles"]
        forming = allc[-1][0] + 3600 > now                      # the newest hourly candle is still forming: not used for volatility or the empirical rate, only for the current price
        candles = allc[:-1] if forming else allc
        if len(candles) < model.MIN_RETURNS + 1:
            return 200, {"ok": False, "symbol": symbol, "label": model.LABEL, "error": "Not enough closed hourly candles for a volatility estimate."}
        sigma = model.realized_sigma_hour([r[4] for r in candles])
        if sigma is None or sigma <= 0:
            return 200, {"ok": False, "symbol": symbol, "label": model.LABEL, "error": "Volatility could not be estimated."}
        spot = allc[-1][4]
        levels, notes = self._levels(symbol, spot, with_gex)
        rows = [model.level_row(lv, spot, sigma, candles) for lv in levels]
        body = {"ok": True, "symbol": symbol, "spot": spot, "sigmaHour": sigma, "sigmaDay": sigma * (24 ** 0.5), "volWindowHours": min(model.SIGMA_WINDOW, len(candles) - 1),
                "candles": len(candles), "formingDropped": forming, "notes": notes, "since": candles[0][0], "withGex": bool(with_gex), "stale": bool(c.get("stale")), "levels": rows, "label": model.LABEL,
                "method": "Driftless Brownian-motion first-passage, P = erfc(d / (sigma sqrt(2 t))); empirical = share of recent hourly starts whose high or low reached the same relative distance within the horizon (candles from 2026-10-01 only, overlapping windows)."}
        with self._lock:
            self._cache[with_gex] = {"at": now, "body": body}
        return 200, body
