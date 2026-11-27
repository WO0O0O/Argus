"""Read-only view for the Channels tab (SR Channel Radar). Reads ONE state file per symbol (BTC: data/alerts/radar/state.json; others: data/alerts/radar/<symbol>/state.json),
which scripts/sr_radar.py rewrites every poll (decisions D42 and D43). The symbol comes from a fixed whitelist below; no path is ever built from a request.

Nothing here writes, imports the radar's network or cache modules, or opens market data. The file is size-capped, parsed, and every field is re-validated and bounded before it
reaches the page (a hand-edited or corrupt file cannot inject markup or crash the view; the page inserts all text with textContent anyway). Python 3.9 compatible.
"""
import json
import math
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
STATE_PATH = os.path.join(ROOT, "data", "alerts", "radar", "state.json")      # must equal src.radar.cache.STATE_PATH (tested)
# id -> (label, sub-folder of data/alerts/radar/ or None for the original BTC folder). Must equal src/radar/symbols.py (a test compares them). LIVE INDICATOR ONLY on every symbol (D43).
SYMBOLS = {"BTCUSDT": ("Bitcoin (BTC/USDT)", None), "PAXGUSDT": ("Gold (PAXG/USDT token)", "PAXGUSDT")}
DEFAULT_SYMBOL = "BTCUSDT"
CLOSED_MAX_PRICE_AGE_S = 3 * 86400   # a market that claims to be closed with a price older than this (longer than a weekend plus a holiday) is suspect: the closed window may be wrong or the feed dead
MAX_BYTES = 3_000_000
STALE_AFTER_S = 150                  # the radar polls every 60 s: after 2.5 minutes without an update it is treated as not running
TFS = ("1D", "5D", "1W", "1M", "1Y")
TIERS = ("WEAK", "MODERATE", "STRONG", "MAJOR")
MAX_CHANNELS, MAX_CANDLES, MAX_ALERTS = 120, 600, 40


def _num(x):
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        return None
    return float(x)


def _str(x, n):
    return str(x)[:n] if isinstance(x, (str, int, float)) and not isinstance(x, bool) else ""


class ChannelsView:
    def __init__(self, path=STATE_PATH, now=time.time, paths=None):
        self.path, self._now = path, now
        base = os.path.dirname(path)
        self.paths = dict(paths) if paths else {sid: (path if sub is None else os.path.join(base, sub, "state.json")) for sid, (_, sub) in SYMBOLS.items()}

    def symbol_list(self):
        return [{"id": sid, "label": lab, "present": os.path.exists(self.paths[sid])} for sid, (lab, _) in SYMBOLS.items()]

    def get(self, symbol=None):
        sid = DEFAULT_SYMBOL if symbol is None else symbol
        if sid not in SYMBOLS:
            return self._absent("Unknown symbol.", DEFAULT_SYMBOL)
        path = self.paths[sid]
        start = "python3 -I scripts/sr_radar.py" + ("" if sid == DEFAULT_SYMBOL else " --symbol gold")
        try:
            if os.path.getsize(path) > MAX_BYTES:
                return self._absent("The radar state file is unexpectedly large; ignoring it.", sid)
            with open(path, "r", encoding="utf-8") as fh:
                d = json.load(fh)
        except OSError:
            return self._absent("No radar state yet for %s. Start it in a terminal: %s (from the repo root). This tab only displays what it writes." % (SYMBOLS[sid][0], start), sid)
        except ValueError:
            return self._absent("The radar state file could not be read (it may be mid-write); this page retries.", sid)
        if not isinstance(d, dict) or d.get("version") != 1:
            return self._absent("The radar state file has an unexpected format.", sid)
        if d.get("symbol") is not None and d.get("symbol") != sid:
            return self._absent("The state file belongs to another symbol; ignoring it.", sid)
        upd = _num(d.get("updatedTs"))
        age = max(0.0, self._now() - upd) if upd is not None else None
        chans = []
        for c in (d.get("channels") or [])[:MAX_CHANNELS]:
            if not isinstance(c, dict) or c.get("tf") not in TFS:
                continue
            top, bot, score = _num(c.get("top")), _num(c.get("bottom")), _num(c.get("score"))
            if top is None or bot is None or score is None or top < bot:
                continue
            chans.append({"id": _str(c.get("id"), 60), "tf": c["tf"], "top": top, "bottom": bot, "score": score, "tier": c.get("tier") if c.get("tier") in TIERS else "WEAK",
                          "base": _num(c.get("base")), "confluence": _num(c.get("confluence")), "pivots": int(_num(c.get("pivots")) or 0), "touches": int(_num(c.get("touches")) or 0),
                          "strength": _num(c.get("strength")), "lastPivotTs": _num(c.get("lastPivotTs")), "calcTs": _num(c.get("calcTs"))})
        candles = []
        for r in (d.get("candles") or [])[-MAX_CANDLES:]:
            if isinstance(r, list) and len(r) == 5:
                v = [_num(x) for x in r]
                if None not in v and v[3] <= v[1] <= v[2] and v[3] <= v[4] <= v[2]:
                    candles.append(v)
        alerts = []
        for a in (d.get("alerts") or [])[-MAX_ALERTS:]:
            if isinstance(a, dict):
                alerts.append({"utc": _str(a.get("utc"), 24), "kind": _str(a.get("kind"), 10), "tf": _str(a.get("tf"), 4), "tier": _str(a.get("tier"), 10), "score": _num(a.get("score")),
                               "top": _num(a.get("top")), "bottom": _num(a.get("bottom")), "direction": _str(a.get("direction"), 6), "price": _num(a.get("price")),
                               "muted": bool(a.get("muted")), "late": bool(a.get("late")), "text": _str(a.get("text"), 2500)})
        asia = d.get("asia") if isinstance(d.get("asia"), dict) else {}
        pts = _num(d.get("priceTs"))
        price_age = None if pts is None else max(0.0, self._now() - pts)
        return {"present": True, "stale": age is None or age > STALE_AFTER_S, "ageSeconds": age, "updatedUtc": _str(d.get("updatedUtc"), 24), "symbol": sid, "symbols": self.symbol_list(), "symbolLabel": SYMBOLS[sid][0], "unit": _str(d.get("unit"), 40),
                "decimals": min(4, max(0, int(_num(d.get("decimals")) or 0))), "marketClosed": bool(d.get("marketClosed")), "closedOverride": bool(d.get("closedOverride")), "priceAgeSeconds": price_age,
                "closedPriceSuspect": bool(d.get("marketClosed")) and price_age is not None and price_age > CLOSED_MAX_PRICE_AGE_S, "marketNote": _str(d.get("marketNote"), 200),
                "price": _num(d.get("price")), "priceTs": _num(d.get("priceTs")), "feedOk": bool(d.get("feedOk")), "feedMessage": _str(d.get("feedMessage"), 160),
                "asia": {"startHour": int(_num(asia.get("startHour")) or 0), "endHour": int(_num(asia.get("endHour")) or 0), "mutedNow": bool(asia.get("mutedNow"))},
                "debounceMinutes": int(_num(d.get("debounceMinutes")) or 0), "contextText": _str(d.get("contextText"), 300), "channels": chans, "candles": candles,
                "candleSeconds": int(_num(d.get("candleSeconds")) or 900), "alerts": alerts, "dailyThrough": _num(d.get("dailyThrough")), "evidence": "INFORMATION",
                "note": "Read-only view of the radar's state file. Alert only: nothing here places an order. The channel code is an UNVALIDATED port of LonesomeTheBlue (docs/SR_RADAR.md)."}

    def _absent(self, msg, sid=DEFAULT_SYMBOL):
        return {"present": False, "message": msg, "symbol": sid, "symbols": self.symbol_list()}
