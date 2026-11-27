"""Replay endpoints (work order 9, D54, D55). GET only, strict whitelists, historical candles only.

  GET /api/replay/info                                      allowed windows, costs profile, notes
  GET /api/replay/candles?start=<unix>&end=<unix>&tf=<tf>   closed bars of tf with start <= bar start, bar end <= end (aggregated server side from 1m)
  GET /api/replay/channels?asof=<unix>                      SR channels and daily context as known at asof (no look-ahead; D54)

Any range that overlaps the sealed holdout 2025-10-01 to 2026-09-30 is a 400. Nothing here reads the live radar cache or the live feeds (tests/radar/test_separation.py).
"""
import json
import os
import time
from urllib.parse import parse_qs

from src.replay import windows as W
from src.replay.channels import ChannelsAsOf
from src.replay.store import ReplayStore

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COST_PATH = os.path.join(ROOT, "config", "cost_profiles_vantage_v2.json")
PROFILE = "vantage_btcusd_v2"
NOTE = "Genuine historical Binance spot candles (not Vantage prices). Practice only: nothing here is a test, a result or research output."


def _int(s):
    return int(s) if s.isascii() and (s.isdigit() or (s[:1] == "-" and s[1:].isdigit())) and len(s) <= 12 else None


class ReplayView:
    def __init__(self, store=None, now=time.time, cost_path=COST_PATH):
        self.store = store if store is not None else ReplayStore(now=now)
        self.chan = ChannelsAsOf(self.store)
        self._now = now
        self.cost_path = cost_path

    def _query(self, query, names):
        try:
            q = parse_qs(query, keep_blank_values=True, max_num_fields=6, strict_parsing=bool(query))
        except ValueError:
            return None, "bad query"
        if set(q) != set(names) or any(len(v) != 1 for v in q.values()):
            return None, "give %s once each" % ", ".join(names)
        return {k: v[0] for k, v in q.items()}, None

    def candles(self, query):
        q, err = self._query(query, ("start", "end", "tf"))
        if err:
            return 400, {"error": err}
        s, e = _int(q["start"]), _int(q["end"])
        if s is None or e is None:
            return 400, {"error": "start and end must be whole unix seconds"}
        try:
            start, end, clamped = W.check_range(s, e, q["tf"], int(self._now()))
        except W.RangeError as ex:
            return 400, {"error": str(ex)}
        try:
            bars = self.store.bars(start, end, q["tf"])
        except W.RangeError as ex:
            return 400, {"error": str(ex)}
        except Exception as ex:
            return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
        bars = [b for b in bars if not W.in_sealed(b[0]) and not W.in_sealed(b[0] + W.TF_SECONDS[q["tf"]] - 1)]
        return 200, {"ok": True, "tf": q["tf"], "tfSeconds": W.TF_SECONDS[q["tf"]], "start": start, "end": end, "clipped": clamped, "candles": bars, "note": NOTE}

    def channels(self, query):
        q, err = self._query(query, ("asof",))
        if err:
            return 400, {"error": err}
        a = _int(q["asof"])
        if a is None:
            return 400, {"error": "asof must be whole unix seconds"}
        try:
            W.check_asof(a, int(self._now()))
            body = self.chan.get(a)
        except W.RangeError as ex:
            return 400, {"error": str(ex)}
        except Exception as ex:
            return 502, {"ok": False, "error": "Channels could not be computed (%s)." % type(ex).__name__}
        return 200, body

    def info(self):
        try:
            with open(self.cost_path) as fh:
                p = json.load(fh)["profiles"][PROFILE]
        except (OSError, ValueError, KeyError):
            p = None
        cost = None
        need = ("swap_long_annual_pct", "swap_short_annual_pct", "round_trip_bps")
        if p and all(isinstance(p.get(k), (int, float)) and not isinstance(p.get(k), bool) and p.get(k) == p.get(k) and abs(p.get(k)) < 1e9 for k in need):          # an incomplete profile gives cost None, never a partial object
            cost = {"profile": PROFILE, "status": p.get("status"), "swapLongAnnualPct": p.get("swap_long_annual_pct"), "swapShortAnnualPct": p.get("swap_short_annual_pct"),
                    "tripleSwapDay": p.get("triple_swap_day"), "roundTripBps": p.get("round_trip_bps"), "minLot": p.get("min_lot"), "contractSizeBtc": p.get("contract_size_btc_per_lot")}
        return {"ok": True, "sealedStart": W.SEAL_START, "sealedEnd": W.SEAL_END, "minTs": W.MIN_TS, "now": int(self._now()), "tfs": list(W.TF_SECONDS),
                "maxBars": {tf: W.max_span_bars(tf) for tf in W.TF_SECONDS}, "cost": cost, "swapHourUtc": (p or {}).get("swap_hour_utc", 22), "gbpPerUsd": (p or {}).get("gbp_per_usd", 0.76), "assumptionsUnverified": "swap time 22:00 UTC and GBP 0.76 are assumptions unless the cost profile carries swap_hour_utc and gbp_per_usd", "note": NOTE,
                "channelsRule": "Channels use daily candles before the replay date. After 2026-10-01 they are off (D54): the lookback would reach into the sealed year."}
