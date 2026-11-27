"""SR channels and daily context AS OF a replay instant (work order 9, D54). No look-ahead: only daily candles that had CLOSED at `asof` are used, and a channel computed at asof is identical to one
computed on the data truncated at asof (tested). Reuses src/radar (channels, score, indicators), which are research-safe pure modules.

D54: the daily history comes from the allowed months only (2018-01 to 2025-09, local files). For an asof from 2026-10-01 on, the lookback would need daily candles from the sealed year, so channels
and the daily context are DISABLED there (option b); the response says so. The live-display exception of D42 (a daily cache that includes the sealed year) is NOT used by replay.
"""
from src.radar import candles as cd, channels as chn, indicators as ind, score as sc

from . import windows as W

DAY = 86400
MAX_CACHE = 64


def compute(dailies, asof):
    """dailies: (day_start, o, h, l, c) rows, any superset. Returns the scored channels and daily context at asof using ONLY rows with day_start + 86400 <= asof."""
    closed = [r for r in dailies if r[0] + DAY <= asof]
    out = {"asof": asof, "dailyThrough": closed[-1][0] if closed else None, "nDaily": len(closed), "channels": [], "context": None}
    if len(closed) < 30:
        return out
    series = chn.analyse_all(closed)
    flat = chn.channels_at(series, asof)
    for s in sorted(sc.score_channels(flat), key=lambda x: -x.score):
        out["channels"].append({"tf": s.tf, "top": s.top, "bottom": s.bottom, "score": s.score, "tier": s.tier, "pivots": s.pivots, "touches": s.touches, "calcTs": s.calc_ts})
    cl = [r[4] for r in closed]
    out["context"] = {"close": cl[-1], "ema50": ind.ema(cl, 50), "ema200": ind.ema(cl, 200), "rsi14": ind.rsi(cl, 14)}
    return out


class ChannelsAsOf:
    def __init__(self, store):
        self.store = store
        self._cache = {}

    def get(self, asof):
        """-> dict for the endpoint. Raises windows.RangeError for an instant inside the sealed window."""
        a = W.check_asof(asof, asof)            # the future check is done by the caller with the real clock; here only the window
        if a >= W.SEAL_END:
            return {"ok": True, "disabled": True, "asof": a, "channels": [], "context": None,
                    "reason": "Channels need daily candles from before the asof date. After 2026-10-01 that lookback reaches into the sealed holdout year (2025-10-01 to 2026-09-30), which replay never uses (D54, option b). Use a replay date before 2025-10-01 for channels."}
        key = a // DAY
        hit = self._cache.get(key)
        if hit is None:
            daily = self.store.dailies_before(a)
            hit = compute(daily, key * DAY)         # channels only change at a daily close: compute at the day boundary
            if len(self._cache) >= MAX_CACHE:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = hit
        out = dict(hit)
        out.update({"ok": True, "disabled": False, "asof": a, "asofDay": key * DAY, "note": "Channels as known at the start of the UTC day of asof (daily candles closed before it only)."})
        return out
