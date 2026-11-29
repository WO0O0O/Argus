"""Quant endpoints (Q1, D57). GET only, strict whitelists, descriptive and in-sample ("In-sample, not proven"); nothing is written to the trial ledger.

  GET /api/quant/regime?asof=<unix>&days=<7..365>     regimes of the hourly bars in [asof - days, asof), from the allowed replay windows only
  GET /api/quant/regime?live=1                        regime of the most recent hourly bars from the chart's candle feed (injected view; this file never opens a connection)
  GET /api/quant/montecarlo?source=demo|paste&...     Monte Carlo of a demo rule's trades (optionally one regime) or of pasted numbers (values=1.5,-1,...)
Q2 (D58), all pinned in config/quant_q2.json:
  GET /api/quant/clock?asof=&days=&slot=60|15         session volatility clock from the allowed historical window (volatility and volume only, never hour-of-day direction)
  GET /api/quant/size?balance=&risk=&tf=&stop=&mult=|points=   volatility-targeted lot calculator on the live candles (display only; no src/risk, no order)
  GET /api/quant/profile?days=1|5|20[&asof=][&zones=top-bottom,...]   volume profile (live candles, or allowed 1-minute history with asof) plus the confluence score of the given zones
  GET /api/quant/confluence                            the stored result of the exploratory confluence comparison (docs/q2/confluence_study.json)

Q3 (D59), all pinned in config/quant_q3.json:
  GET /api/quant/forecast?from=live|<regime>[&asof=&days=]   regime forecast from the hourly Markov matrix (powers, convergence, walk-forward calibration of the 4-hour forecast)
  GET /api/quant/momentum[?asof=&days=]                      first-hour against last-hour momentum test (main 08:00-09:00 vs 19:00-20:00 UTC, secondary US-open variant) and its timing rule
  GET /api/quant/grid[?asof=&days=]                          strategy x regime grid (demo fade, momentum timing, VWAP reversion, opening-range breakout)
  GET /api/quant/montecarlo?source=momentum|grid&strategy=&group=   Monte Carlo of those trade lists

Any request that touches the sealed holdout 2025-10-01 to 2026-09-30 is a 400 (src/replay/windows.py); candles come only through ReplayStore. The demo trade source is a simple z-score fade on 15m
bars (a port of the replay fill logic: gap first, stop before target inside a bar); it exists to give the panels trades to show, it is not a strategy candidate.
"""
import json
import math
import os
import re
import threading
import time
from collections import OrderedDict
from urllib.parse import parse_qs

from src.quant import clock as CK
from src.quant import confluence as CF
from src.quant import markov as MK
from src.quant import momentum as MO
from src.quant import montecarlo as MC
from src.quant import q2config as Q2
from src.quant import q3config as Q3
from src.quant import q3stats as QS
from src.quant import q3strat as ST
from src.quant import regime as RG
from src.quant import sizing as SZ
from src.quant import volprofile as VP
from src.replay import windows as W
from src.replay.store import ReplayStore, aggregate

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COST_PATH = os.path.join(ROOT, "config", "cost_profiles_vantage_v2.json")
PROFILES_PATH = os.path.join(ROOT, "config", "cost_profiles.json")        # contract size and minimum lot of vantage_btc_v1 (UNVERIFIED) for the size helper (Q2, D58)
STUDY_PATH = os.path.join(ROOT, "docs", "q2", "confluence_study.json")   # the stored result of the exploratory confluence comparison (run offline; never computed by a request)
MAX_STUDY_BYTES = 2000000
ZONES_RE = re.compile(r"[0-9]{1,9}(\.[0-9]{1,4})?-[0-9]{1,9}(\.[0-9]{1,4})?")
MAX_ZONES = 40
PROFILE = "vantage_btcusd_v2"
DAY = 86400
MAX_VALUES = 1000
DEFAULT_ASOF = W.SEAL_START          # the whole allowed year before the sealed holdout
DEFAULT_DAYS = 365
MIN_DAYS, MAX_DAYS = 7, 365
NUM_RE = re.compile(r"-?[0-9]{1,6}(\.[0-9]{1,4})?")
POS_RE = re.compile(r"[0-9]{1,9}(\.[0-9]{1,4})?")
GROUPS = ("ALL",) + RG.STATES
Q2_NOTE = "In-sample, not proven. Descriptive context or a calculator from genuine Binance spot data (not Vantage prices); not a test, not a signal, not written to the trial ledger."
LIVE_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600}
NOTE = "In-sample, not proven. Descriptive context from genuine historical Binance spot candles (not Vantage prices); not a test, not a signal, not written to the trial ledger."
# the demo rule: fixed here, not tuned (z-score fade on 15m bars)
DEMO = {"lookback": 48, "z": 2.0, "atr_len": 14, "stop_atr": 1.5, "max_bars": 32}


def _int(s, lo, hi):
    return int(s) if s.isascii() and s.isdigit() and len(s) <= 12 and lo <= int(s) <= hi else None


def _uint_or_neg(s):
    return int(s) if s.isascii() and (s.isdigit() or (s[:1] == "-" and s[1:].isdigit())) and len(s) <= 12 else None


def _flt(s, lo, hi):
    return float(s) if POS_RE.fullmatch(s) and lo <= float(s) <= hi else None


def _query(query, allowed, required=()):
    try:
        q = parse_qs(query, keep_blank_values=True, max_num_fields=20, strict_parsing=bool(query))
    except ValueError:
        return None, "bad query"
    if set(q) - set(allowed) or any(len(v) != 1 for v in q.values()):
        return None, "unexpected or repeated parameter"
    miss = [k for k in required if k not in q]
    if miss:
        return None, "give %s" % ", ".join(miss)
    return {k: v[0] for k, v in q.items()}, None


# ------------------------------------------------------------------ the demo rule (pure functions, tested)
def step_bar(side, stop, target, b):
    """Port of Core.stepBar in app/static/replay.js. b = (o, h, l, c). Gap first; if stop and target are both reachable the STOP is assumed first. Returns (price, reason) or None."""
    o, hi, lo = b[0], b[1], b[2]
    long_ = side > 0
    if stop is not None and (o <= stop if long_ else o >= stop):
        return o, "stop-gap"
    if target is not None and (o >= target if long_ else o <= target):
        return o, "target-gap"
    if stop is not None and (lo <= stop if long_ else hi >= stop):
        return stop, "stop"
    if target is not None and (hi >= target if long_ else lo <= target):
        return target, "target"
    return None


def demo_trades(m15, regime_at, cost_bps, p=DEMO):
    """Run the demo rule on ascending 15m bars [t,o,h,l,c,v]. A signal is read at the CLOSE of bar i and filled at the OPEN of bar i+1 (no look-ahead). One position at a time.
    Long when z <= -p.z (close below the 48-bar mean by that many standard deviations), short when z >= +p.z. Stop p.stop_atr x ATR(14) away, target the 48-bar mean at the signal,
    time stop after p.max_bars bars. R = profit after the round-trip spread, divided by the stop distance. Returns [{t, side, r, reason, regime}]."""
    n = len(m15)
    L, na = p["lookback"], p["atr_len"]
    close = [b[4] for b in m15]
    atr = [None] * n
    a, trs = None, 0.0
    for i in range(1, n):
        pc = close[i - 1]
        tr = max(m15[i][2] - m15[i][3], abs(m15[i][2] - pc), abs(m15[i][3] - pc))
        if i <= na:
            trs += tr
            if i == na:
                a = trs / na
        else:
            a = (a * (na - 1) + tr) / na
        if i >= na:
            atr[i] = a
    out = []
    p1, p2 = [0.0], [0.0]
    for x in close:
        p1.append(p1[-1] + x)
        p2.append(p2[-1] + x * x)
    i = max(L, na) - 1
    while i < n - 1:
        mean = (p1[i + 1] - p1[i + 1 - L]) / L
        sd = math.sqrt(max((p2[i + 1] - p2[i + 1 - L]) / L - mean * mean, 0.0))
        z = (close[i] - mean) / sd if sd > 1e-9 * max(abs(mean), 1.0) else 0.0
        side = 1 if z <= -p["z"] else (-1 if z >= p["z"] else 0)
        if side and atr[i]:
            j = i + 1
            entry = m15[j][1]
            dist = p["stop_atr"] * atr[i]
            stop = entry - side * dist
            if (mean - entry) * side > 0 and dist > 0:
                last = min(n - 1, j + p["max_bars"] - 1)
                exit_p = reason = None
                k = j
                while k <= last:
                    b = (m15[k][1], m15[k][2], m15[k][3], m15[k][4])
                    f = step_bar(side, stop, None, b) if k == j else step_bar(side, stop, mean, b)       # the entry bar: only the stop (worst-case order); the target from the next bar on
                    if f:
                        exit_p, reason = f
                        break
                    k += 1
                if exit_p is None:
                    k = last
                    exit_p, reason = m15[last][4], "time stop"
                hr = (m15[j][0] // 3600) * 3600 - 3600
                cost = entry * (cost_bps or 0.0) / 10000.0
                out.append({"t": m15[j][0], "side": side, "r": (side * (exit_p - entry) - cost) / dist, "reason": reason, "regime": regime_at.get(hr, "UNKNOWN")})
                i = k                 # the next signal is read at the close of the exit bar at the earliest
                continue
        i += 1
    return out


def split_by_regime(trades):
    """Per-regime summary of a trade list: n, win rate, mean R, total R, profit factor."""
    res = {}
    for g in ("ALL",) + RG.STATES + ("UNKNOWN",):
        rs = [t["r"] for t in trades if g == "ALL" or t["regime"] == g]
        if not rs:
            res[g] = {"n": 0, "winRate": None, "meanR": None, "sumR": None, "profitFactor": None}
            continue
        gw, gl = sum(r for r in rs if r > 0), -sum(r for r in rs if r < 0)
        res[g] = {"n": len(rs), "winRate": sum(1 for r in rs if r > 0) / float(len(rs)), "meanR": sum(rs) / len(rs), "sumR": sum(rs), "profitFactor": (gw / gl) if gl > 0 else None}
    return res


class QuantView:
    def __init__(self, store=None, candles=None, now=time.time, cost_path=COST_PATH, cfg=None, q2_path=Q2.CONFIG_PATH, profiles_path=PROFILES_PATH, study_path=STUDY_PATH, q3_path=Q3.CONFIG_PATH):
        self.store = store if store is not None else ReplayStore(now=now)
        self.candles = candles                  # injected CandlesView (the chart's feed); None means the live view is off
        self._now = now
        self.cost_path = cost_path
        self.cfg = cfg if cfg is not None else RG.load_config()
        self.q2_path, self.profiles_path, self.study_path = q2_path, profiles_path, study_path
        self._q2 = None
        self.q3_path = q3_path
        self._q3 = None
        self._lock = threading.Lock()
        self._cache = OrderedDict()

    # ---- helpers
    def _cached(self, key, fn):
        with self._lock:
            if key in self._cache:
                self._cache.move_to_end(key)
                return self._cache[key]
        val = fn()
        with self._lock:
            self._cache[key] = val
            while len(self._cache) > 12:
                self._cache.popitem(last=False)
        return val

    def _cost_bps(self):
        try:
            with open(self.cost_path) as fh:
                v = json.load(fh)["profiles"][PROFILE]["round_trip_bps"]
            return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1000 else 0.0
        except (OSError, ValueError, KeyError):
            return 0.0

    def _window(self, q):
        """(start, asof) from the asof and days params, or raises W.RangeError."""
        asof = _uint_or_neg(q.get("asof", str(DEFAULT_ASOF)))
        days = _int(q.get("days", str(DEFAULT_DAYS)), MIN_DAYS, MAX_DAYS)
        if asof is None:
            raise W.RangeError("asof must be whole unix seconds")
        if days is None:
            raise W.RangeError("days must be a whole number from %d to %d" % (MIN_DAYS, MAX_DAYS))
        W.check_asof(asof, int(self._now()))
        start = asof - days * DAY
        if start < W.MIN_TS:
            raise W.RangeError("the window starts before 2024-10-01 (the replay window begins there); use fewer days or a later asof")
        if W.overlaps_sealed(start, asof):
            raise W.RangeError("the window overlaps the sealed holdout 2025-10-01 to 2026-09-30, which is never read; use a window that ends by 2025-10-01 or starts from 2026-10-01")
        if asof <= start:
            raise W.RangeError("empty window")
        return start, asof

    def _load(self, start, asof, want15=False):
        """Hourly (and 15m) closed bars for [warm-up start, asof), read month by month through the ReplayStore (never a sealed month). Warm-up never crosses into the sealed window."""
        ws = start - RG.warmup_bars(self.cfg) * 3600
        if start >= W.SEAL_END:
            ws = max(ws, W.SEAL_END)
        ws = ws // DAY * DAY
        h1, m15 = [], []
        a = ws
        while a < asof:
            b = min(a + 10 * DAY, asof)
            if W.overlaps_sealed(a, b):
                raise W.RangeError("range overlaps the sealed holdout")
            rows = self.store.minutes(a, b)
            h1.extend(aggregate(rows, "1h", b))
            if want15:
                m15.extend(aggregate(rows, "15m", b))
            a = b
        return h1, m15

    # ---- regime
    def regime(self, query):
        q, err = _query(query, ("asof", "days", "live"))
        if err:
            return 400, {"error": err}
        if "live" in q:
            if q["live"] != "1" or "asof" in q or "days" in q:
                return 400, {"error": "live takes the value 1 and no other parameter"}
            return self._live()
        try:
            start, asof = self._window(q)
            key = ("regime", start, asof)
            body = self._cached(key, lambda: self._regime_body(start, asof))
        except W.RangeError as ex:
            return 400, {"error": str(ex)}
        except Exception as ex:
            return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
        return 200, body

    def _regime_body(self, start, asof):
        h1, _ = self._load(start, asof)
        if len(h1) < 50:
            raise W.RangeError("not enough hourly candles in that window (found %d)" % len(h1))
        a = RG.analyse(h1, self.cfg, keep_from=start)
        return self._shape(a, "hist", start, asof)

    def _shape(self, a, mode, start, end):
        times, series = a["times"], a["series"]
        step = max(1, len(times) // 500)
        price = [[times[i], a["closes"][i]] for i in range(0, len(times), step)]
        ix = dict((s, i) for i, s in enumerate(RG.STATES))
        cur = a["current"]
        body = {"ok": True, "label": RG.LABEL, "note": NOTE, "mode": mode, "start": start, "end": end, "configVersion": a["configVersion"], "states": a["states"],
                "bars": a["bars"], "classified": a["classified"], "share": a["share"], "ribbon": [[r[0], r[1], ix[r[2]]] for r in a["runs"]], "price": price,
                "transition": a["transition"], "expectedHours": a["expectedHours"], "observedMeanRunHours": a["observedMeanRunHours"], "stationary": a["stationary"],
                "forward": a["forward"], "current": cur, "currentSince": (a["runs"][-1][0] if a["runs"] and cur else None)}
        return body

    def _live(self):
        if self.candles is None:
            return 503, {"ok": False, "error": "The live candle feed is not available."}
        code, body = self.candles.get("BTCUSDT", "1h", 1000)
        if code != 200 or not body.get("ok"):
            return 502, {"ok": False, "error": "The candle feed (Binance public klines) is unreachable or returned bad data."}
        now = int(self._now())
        bars = [c[:6] for c in body["candles"] if c[0] + 3600 <= now]           # closed hourly bars only
        if len(bars) < RG.warmup_bars(self.cfg) + 24:
            return 502, {"ok": False, "error": "Not enough hourly candles for the regime rules (%d)." % len(bars)}
        a = RG.analyse(bars, self.cfg)
        shaped = self._shape(a, "live", bars[0][0], bars[-1][0] + 3600)
        shaped["stale"] = bool(body.get("stale"))
        # expected stay: from the long historical matrix (a 40 day sample has too few transitions); fall back to the live sample
        src, exp = "live sample (about 40 days)", a["expectedHours"]
        hist = None
        try:
            start, asof = self._window({})
            hist = self._cached(("regime", start, asof), lambda: self._regime_body(start, asof))
            src, exp = "the allowed year 2024-10 to 2025-09", hist["expectedHours"]
        except Exception:
            pass
        shaped["expectedStayHours"] = exp.get(a["current"]) if a["current"] else None
        shaped["expectedStaySource"] = src
        shaped["next4h"] = None
        try:                                                    # Q3 (D59): where the regime is likely to be in 4 hours, from the same long historical matrix
            rows = hist["transition"]["probs"]
            if a["current"] and all(abs(sum(r) - 1.0) < 1e-9 for r in rows):
                row = MK.matpow(rows, 4)[RG.STATES.index(a["current"])]
                shaped["next4h"] = dict(zip(RG.STATES, row))
        except Exception:
            pass
        return 200, shaped

    # ---- Monte Carlo
    def _demo(self, start, asof):
        def build():
            h1, m15 = self._load(start, asof, True)
            states = RG.classify(h1, self.cfg)
            regime_at = dict((b[0], s) for b, s in zip(h1, states) if s)
            m15 = [b for b in m15 if b[0] >= start]
            tr = demo_trades(m15, regime_at, self._cost_bps())
            return {"trades": tr, "bars15": len(m15)}
        return self._cached(("demo", start, asof), build)

    def montecarlo(self, query):
        allowed = ("source", "asof", "days", "group", "unit", "values", "method", "block", "paths", "horizon", "seed", "balance", "risk", "ruin", "sizing", "strategy")
        q, err = _query(query, allowed, ("source",))
        if err:
            return 400, {"error": err}
        src = q["source"]
        if src not in ("demo", "paste", "momentum", "grid"):
            return 400, {"error": "source must be demo, paste, momentum or grid"}
        if "strategy" in q and src != "grid":
            return 400, {"error": "strategy belongs to source=grid"}
        method = q.get("method", "iid")
        if method not in ("iid", "block"):
            return 400, {"error": "method must be iid or block"}
        block = _int(q.get("block", "1"), 1, 1000)
        paths = _int(q.get("paths", str(MC.DEFAULT_PATHS)), 1, MC.MAX_PATHS)
        horizon = _int(q["horizon"], 1, MC.MAX_HORIZON) if "horizon" in q else None
        seed = _int(q.get("seed", "1"), 0, 999999)
        sizing = q.get("sizing", "compound")
        if sizing not in MC.SIZINGS:
            return 400, {"error": "sizing must be compound or fixed"}
        balance, risk, ruin = _flt(q.get("balance", "1000"), 1, 1e9), _flt(q.get("risk", "1"), 0, 100), _flt(q.get("ruin", "50"), 0.01, 100)
        if None in (block, paths, seed, balance, risk, ruin) or ("horizon" in q and horizon is None):
            return 400, {"error": "block, paths, horizon, seed, balance, risk and ruin must be plain numbers inside their limits (paths 1 to %d, horizon 1 to %d)" % (MC.MAX_PATHS, MC.MAX_HORIZON)}
        extra = {}
        if src == "paste":
            if set(q) & {"asof", "days", "group"}:
                return 400, {"error": "asof, days and group belong to source=demo"}
            unit = q.get("unit", "R")
            if unit not in ("R", "GBP"):
                return 400, {"error": "unit must be R or GBP"}
            raw = q.get("values", "")
            toks = raw.split(",") if raw else []
            if not (MC.MIN_TRADES <= len(toks) <= MAX_VALUES) or not all(NUM_RE.fullmatch(t) for t in toks):
                return 400, {"error": "values must be %d to %d plain numbers separated by commas (like 1.5,-1,2)" % (MC.MIN_TRADES, MAX_VALUES)}
            vals = [float(t) for t in toks]
            if unit == "R" and any(abs(v) > 100 for v in vals):
                return 400, {"error": "an R-multiple above 100 in size is not plausible; check the unit"}
            extra = {"source": "paste"}
        elif src in ("momentum", "grid"):                   # Q3 (D59): the trade list of the momentum timing rule or one row of the strategy grid
            if "values" in q or "unit" in q:
                return 400, {"error": "values and unit belong to source=paste"}
            strat = "momentum" if src == "momentum" else q.get("strategy", "")
            if strat not in ST.STRATEGIES:
                return 400, {"error": "strategy must be one of %s" % ", ".join(ST.STRATEGIES)}
            group = q.get("group", "ALL")
            if group not in GROUPS:
                return 400, {"error": "group must be one of %s" % ", ".join(GROUPS)}
            try:
                start, asof = self._window(q)
                tr = self._q3trades(start, asof)["trades"][strat]
                cb = self._q3cfg()["grid"]["cost_bps"]
            except W.RangeError as ex:
                return 400, {"error": str(ex)}
            except Exception as ex:
                return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
            unit = "R"
            vals = [t["r"] for t in tr if group == "ALL" or t["regime"] == group]
            if len(vals) < MC.MIN_TRADES:
                return 400, {"error": "only %d %s trades in %s for that window; pick ALL or a longer window" % (len(vals), ST.NAMES[strat], group)}
            extra = {"source": src, "strategy": strat, "strategyName": ST.NAMES[strat], "group": group, "window": {"start": start, "end": asof}, "byRegime": split_by_regime(tr), "demoCostBps": cb,
                     "demoNote": ST.NOTES[strat], "costNote": "costs of %g bps on each side (UNVERIFIED), no swap" % cb}
        else:
            if "values" in q or "unit" in q:
                return 400, {"error": "values and unit belong to source=paste"}
            group = q.get("group", "ALL")
            if group not in GROUPS:
                return 400, {"error": "group must be one of %s" % ", ".join(GROUPS)}
            try:
                start, asof = self._window(q)
                demo = self._demo(start, asof)
            except W.RangeError as ex:
                return 400, {"error": str(ex)}
            except Exception as ex:
                return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
            unit = "R"
            vals = [t["r"] for t in demo["trades"] if group == "ALL" or t["regime"] == group]
            if len(vals) < MC.MIN_TRADES:
                return 400, {"error": "only %d demo trades in %s for that window; pick ALL or a longer window" % (len(vals), group)}
            extra = {"source": "demo", "group": group, "window": {"start": start, "end": asof}, "byRegime": split_by_regime(demo["trades"]), "demoRule": DEMO, "demoCostBps": self._cost_bps(),
                     "demoNote": "Demo rule: fade a 2 sigma move from the 48-bar mean on 15m bars, stop 1.5 ATR, target the mean, time stop 8 h. A port of the replay fill logic. Not a strategy candidate."}
        if method == "block" and block > len(vals):
            block = len(vals)
        try:
            res = MC.run(vals, unit=unit, method=method, block=block, n_paths=paths, horizon=horizon, seed=seed, start_balance=balance, risk_pct=risk, ruin_pct=ruin, sizing=sizing)
        except ValueError as ex:
            return 400, {"error": str(ex)}
        res.update(extra)
        res["note"] = NOTE
        return 200, res

    # ====================================================================== Q2 (D58): session clock, size helper, volume profile, confluence study
    def _q2cfg(self):
        if self._q2 is None:
            self._q2 = Q2.load(self.q2_path)
        return self._q2

    def _bars_hist(self, start, asof, tf):
        """Closed bars of tf for [start, asof) from the allowed months only, read in 10 day pieces through the ReplayStore (which never opens a sealed month)."""
        out = []
        a = start // DAY * DAY
        while a < asof:
            b = min(a + 10 * DAY, asof)
            if W.overlaps_sealed(a, b):
                raise W.RangeError("range overlaps the sealed holdout")
            out.extend(aggregate(self.store.minutes(a, b), tf, b))
            a = b
        return out

    def _live_bars(self, tf):
        """-> (closed bars [t,o,h,l,c,v], None) from the chart's candle feed, or (None, (code, body))."""
        if self.candles is None:
            return None, (503, {"ok": False, "error": "The live candle feed is not available."})
        code, body = self.candles.get("BTCUSDT", tf, 1000)
        if code != 200 or not body.get("ok"):
            return None, (502, {"ok": False, "error": "The candle feed (Binance public klines) is unreachable or returned bad data."})
        now, secs = int(self._now()), LIVE_SECONDS[tf]
        return [c[:6] for c in body["candles"] if c[0] + secs <= now], None

    # ---- session volatility clock
    def clock(self, query):
        q, err = _query(query, ("asof", "days", "slot"))
        if err:
            return 400, {"error": err}
        try:
            cfg = self._q2cfg()
        except (OSError, ValueError) as ex:
            return 500, {"ok": False, "error": "config/quant_q2.json is unreadable (%s)." % str(ex)[:120]}
        slot = _int(q.get("slot", str(cfg["clock"]["slots"][0])), 1, 1440)
        if slot not in cfg["clock"]["slots"]:
            return 400, {"error": "slot must be one of %s (minutes)" % ", ".join(str(s) for s in cfg["clock"]["slots"])}
        try:
            start, asof = self._window(q)
            body = self._cached(("clock", start, asof, slot), lambda: self._clock_body(cfg, start, asof, slot))
        except W.RangeError as ex:
            return 400, {"error": str(ex)}
        except Exception as ex:
            return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
        out = dict(body)
        out["marks"] = CK.marks(int(self._now()), cfg["raw"])          # the DST-aware marks follow the clock, not the cache
        out["nowUtc"] = int(self._now())
        return 200, out

    def _clock_body(self, cfg, start, asof, slot):
        bars = self._bars_hist(start, asof, "1h" if slot == 60 else "15m")
        if len(bars) < 48:
            raise W.RangeError("not enough candles in that window (found %d)" % len(bars))
        body = CK.analyse(bars, slot, cfg)
        body.update({"ok": True, "label": RG.LABEL, "note": Q2_NOTE, "start": start, "end": asof, "configVersion": cfg["version"]})
        return body

    # ---- volatility-targeted size helper (a calculator: no src/risk, no order)
    def _profile_costs(self, cfg):
        with open(self.profiles_path) as fh:
            p = json.load(fh)["profiles"][cfg["sizing"]["cost_profile"]]
        c, m = p["contract_size_btc_per_lot"], p["min_lot"]
        if not all(isinstance(x, (int, float)) and not isinstance(x, bool) and x > 0 for x in (c, m)):
            raise ValueError("cost profile contract size and minimum lot must be positive numbers")
        return {"contract": float(c), "min_lot": float(m), "status": str(p.get("status", "UNVERIFIED"))}

    def size(self, query):
        q, err = _query(query, ("balance", "risk", "tf", "stop", "mult", "points"))
        if err:
            return 400, {"error": err}
        try:
            cfg = self._q2cfg()
            prof = self._profile_costs(cfg)
        except (OSError, ValueError, KeyError) as ex:
            return 500, {"ok": False, "error": "A config file is unreadable (%s)." % type(ex).__name__}
        s = cfg["sizing"]
        tf, mode = q.get("tf", s["tfs"][0]), q.get("stop", "atr")
        if tf not in s["tfs"] or mode not in ("atr", "points"):
            return 400, {"error": "tf must be one of %s and stop must be atr or points" % ", ".join(s["tfs"])}
        balance, risk = _flt(q.get("balance", "1000"), 1, 1e7), _flt(q.get("risk", "1"), 0.01, 100)
        mult = _flt(q.get("mult", "1.5"), 0.1, s["max_mult"]) if mode == "atr" else None
        points = _flt(q.get("points", "500"), 1, s["max_points"]) if mode == "points" else None
        if None in (balance, risk) or (mode == "atr" and (mult is None or "points" in q)) or (mode == "points" and (points is None or "mult" in q)):
            return 400, {"error": "balance (1 to 10000000), risk percent (0.01 to 100) and the stop (ATR multiple 0.1 to %g, or points 1 to %d, not both) must be plain numbers inside their limits" % (s["max_mult"], s["max_points"])}
        bars, bad = self._live_bars(tf)
        if bad:
            return bad
        secs = LIVE_SECONDS[tf]
        ctx = SZ.atr_context(bars, s["atr_len"], secs, s["pct_days"], s["min_pct_days"]) if len(bars) > s["atr_len"] + 2 else None
        if ctx is None:
            return 502, {"ok": False, "error": "Not enough candles to compute the ATR (%d)." % len(bars)}
        price = bars[-1][4]
        stop_pts = mult * ctx["atr"] if mode == "atr" else points
        try:
            lots = SZ.lots_for(balance, risk, stop_pts, prof["contract"], s["gbp_per_usd"], s["lot_step"], prof["min_lot"])
        except ValueError as ex:
            return 400, {"error": str(ex)}
        normal = None
        if mode == "atr" and ctx["normalAtr"]:
            normal = SZ.lots_for(balance, risk, mult * ctx["normalAtr"], prof["contract"], s["gbp_per_usd"], s["lot_step"], prof["min_lot"])
        warns = []
        if not ctx["enough"]:
            warns.append("Only %.1f days of %s candles are available (the feed holds 1000 bars), so the percentile is not a %d-day figure." % (ctx["daysUsed"], tf, s["pct_days"]))
        elif ctx["daysUsed"] < s["pct_days"] - 0.5:
            warns.append("The percentile uses %.1f days of %s candles (the feed holds 1000 bars), not %d." % (ctx["daysUsed"], tf, s["pct_days"]))
        if lots["belowMin"]:
            warns.append("The plan is below the minimum lot of %g: even the smallest trade would risk about £%.0f. Use a tighter stop only if the setup allows, or a larger balance or risk share." % (prof["min_lot"], lots["minLotRiskGbp"]))
        if lots["riskGbp"] > s["cap_gbp"]:
            warns.append("The planned risk of £%.0f is above the £%d example ceiling set in config/quant_q2.json. This calculator only displays; it never blocks or changes anything." % (lots["riskGbp"], s["cap_gbp"]))
        body = {"ok": True, "label": RG.LABEL, "note": Q2_NOTE, "tf": tf, "stopMode": mode, "mult": mult, "stopPoints": stop_pts, "price": price, "atr": ctx["atr"], "atrPct": (ctx["atr"] / price * 100.0) if price else None,
                "percentile": ctx["percentile"], "normalAtr": ctx["normalAtr"], "sizeVsNormal": ctx["sizeVsNormal"], "daysUsed": ctx["daysUsed"], "percentileDays": s["pct_days"], "lots": lots, "lotsAtNormalAtr": normal,
                "notionalUsd": lots["lots"] * prof["contract"] * price, "contractSize": prof["contract"], "minLot": prof["min_lot"], "lotStep": s["lot_step"], "gbpPerUsd": s["gbp_per_usd"],
                "gbpPerUsdRange": cfg["raw"]["sizing"]["gbp_per_usd_range"], "costProfile": s["cost_profile"], "costStatus": prof["status"], "capGbp": s["cap_gbp"], "warnings": warns,
                "barTs": ctx["lastBarTs"], "formula": "lots = (balance x risk%%) / (stop in USD x %g BTC per lot x %g GBP per USD), rounded down to %g" % (prof["contract"], s["gbp_per_usd"], s["lot_step"])}
        return 200, body

    # ---- volume profile and SR confluence
    @staticmethod
    def _zones(raw):
        if not raw:
            return [], None
        toks = raw.split(",")
        if len(toks) > MAX_ZONES or not all(ZONES_RE.fullmatch(t) for t in toks):
            return None, "zones must be at most %d pairs like 61250-61000.5 (top-bottom), separated by commas" % MAX_ZONES
        out = []
        for t in toks:
            a, b = t.split("-")
            top, bottom = float(a), float(b)
            if top < bottom:
                return None, "each zone must be written top-bottom with top at least bottom"
            out.append((top, bottom))
        return out, None

    def profile(self, query):
        q, err = _query(query, ("days", "asof", "zones"))
        if err:
            return 400, {"error": err}
        try:
            cfg = self._q2cfg()
        except (OSError, ValueError) as ex:
            return 500, {"ok": False, "error": "config/quant_q2.json is unreadable (%s)." % str(ex)[:120]}
        days = _int(q.get("days", "5"), 1, 365)
        if days not in cfg["profile"]["lookbacks"]:
            return 400, {"error": "days must be one of %s" % ", ".join(str(d) for d in cfg["profile"]["lookbacks"])}
        zones, zerr = self._zones(q.get("zones", ""))
        if zerr:
            return 400, {"error": zerr}
        if "asof" in q:                                   # allowed historical data: 1-minute bars through the replay store
            asof = _uint_or_neg(q["asof"])
            try:
                if asof is None:
                    raise W.RangeError("asof must be whole unix seconds")
                W.check_asof(asof, int(self._now()))
                start = asof - days * DAY
                if start < W.MIN_TS or W.overlaps_sealed(start, asof):
                    raise W.RangeError("the window starts before 2024-10-01 or overlaps the sealed holdout 2025-10-01 to 2026-09-30, which is never read")
                bars = self.store.minutes(start, asof)
            except W.RangeError as ex:
                return 400, {"error": str(ex)}
            except Exception as ex:
                return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
            mode, tf, wanted = "hist", "1m", None
        else:
            tf = cfg["profile"]["tf_by_lookback"][days]
            bars, bad = self._live_bars(tf)
            if bad:
                return bad
            wanted = days * DAY // LIVE_SECONDS[tf]
            bars = bars[-wanted:]
            mode = "live"
            start, asof = (bars[0][0] if bars else None), (bars[-1][0] + LIVE_SECONDS[tf] if bars else None)
        prof = VP.profile(bars, cfg) if bars else None
        if prof is None:
            return 502, {"ok": False, "error": "No volume in that lookback (%d candles)." % len(bars)}
        out_zones = []
        for top, bottom in zones:
            sc_, has_poc, has_hvn = VP.score_channel(top, bottom, prof, cfg)
            out_zones.append({"top": top, "bottom": bottom, "score": sc_, "hasPoc": has_poc, "hasHvn": has_hvn, "tier": VP.tier_of_score(sc_, cfg)})
        pr = dict((k, prof[k]) for k in ("low", "high", "binWidth", "total", "poc", "vah", "val", "hvn", "lvn", "nBars"))
        pr["volumes"] = [round(v, 4) for v in prof["volumes"]]
        f = cfg["confluence"]
        return 200, {"ok": True, "label": RG.LABEL, "note": Q2_NOTE, "mode": mode, "days": days, "tf": tf, "start": start, "end": asof, "profile": pr, "zones": out_zones,
                     "weights": {"poc": f["w_poc"], "hvn": f["w_hvn"], "highMin": f["high_min"], "noneMax": f["none_max"]}, "configVersion": cfg["version"], "barsWanted": wanted, "bars": len(bars)}

    def confluence(self, query):
        """The stored result of the exploratory confluence comparison (docs/q2/confluence_study.json, written by an offline run). A request never recomputes it."""
        if query:
            return 400, {"error": "unexpected parameter"}
        try:
            if os.path.getsize(self.study_path) > MAX_STUDY_BYTES:
                raise ValueError("too large")
            with open(self.study_path) as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            return 200, {"ok": False, "message": "The confluence comparison has not been run (docs/q2/confluence_study.json is missing or unreadable)."}
        if not isinstance(d, dict) or "table" not in d:
            return 200, {"ok": False, "message": "docs/q2/confluence_study.json has an unexpected shape."}
        d = dict(d)
        d["ok"] = True
        d["label"] = RG.LABEL
        return 200, d

    # ====================================================================== Q3 (D59): regime forecast, intraday momentum, strategy x regime grid
    def _q3cfg(self):
        if self._q3 is None:
            self._q3 = Q3.load(self.q3_path)
        return self._q3

    def _q3base(self, start, asof):
        """Hourly and 15-minute bars of the allowed window (the warm-up before `start` included, never a sealed month), the regime analysis of the window and the regime of each hour."""
        def build():
            h1, m15 = self._load(start, asof, True)
            if len(h1) < 50:
                raise W.RangeError("not enough hourly candles in that window (found %d)" % len(h1))
            states = RG.classify(h1, self.cfg)
            return {"m15": m15, "analysis": RG.analyse(h1, self.cfg, keep_from=start), "regime_at": dict((b[0], s) for b, s in zip(h1, states) if s)}
        return self._cached(("q3base", start, asof), build)

    @staticmethod
    def _regime_fn(regime_at):
        """The regime of the last hourly bar that had CLOSED at time t (as the demo rule does): never the bar that is forming."""
        return lambda t: regime_at.get((int(t) // 3600) * 3600 - 3600, "UNKNOWN")

    def _q3boot(self, cfg, start, asof):
        weeks = QS.weeks_between(start, asof)
        return weeks, dict((w, i) for i, w in enumerate(weeks)), self._cached(("q3mults", start, asof), lambda: QS.multiplicities(weeks, cfg["boot"]["resamples"], cfg["boot"]["seed"]))

    def _q3trades(self, start, asof):
        """Every Q3 trade list of the window (demo fade, momentum timing, VWAP reversion, breakout) plus the momentum days of both variants."""
        def build():
            cfg = self._q3cfg()
            base = self._q3base(start, asof)
            m15, rfn = base["m15"], self._regime_fn(base["regime_at"])
            g = cfg["grid"]
            atr = ST.atr_series(m15, g["vwap"]["atr_len"])
            dm = MO.days(m15, start, asof, "main")
            du = MO.days(m15, start, asof, "us")
            demo = demo_trades([b for b in m15 if b[0] >= start], base["regime_at"], cfg["demo_cost_bps_round_trip"])
            trades = {"demo": demo, "momentum": MO.timing_trades(m15, atr, dm, rfn, cfg["momentum"]["cost_bps"]), "vwap": ST.vwap_trades(m15, atr, rfn, g, tuple(g["session"]), start),
                      "breakout": ST.breakout_trades(m15, atr, rfn, g, tuple(g["session"]), start)}
            return {"trades": trades, "daysMain": dm, "daysUs": du, "usTrades": MO.timing_trades(m15, atr, du, rfn, cfg["momentum"]["cost_bps"]), "bars15": len(m15)}
        return self._cached(("q3trades", start, asof), build)

    def _q3guard(self, query, allowed):
        """-> (q, start, asof, cfg, None) or (None, None, None, None, (code, body))."""
        q, err = _query(query, allowed)
        if err:
            return None, None, None, None, (400, {"error": err})
        try:
            cfg = self._q3cfg()
        except (OSError, ValueError) as ex:
            return None, None, None, None, (500, {"ok": False, "error": "config/quant_q3.json is unreadable (%s)." % str(ex)[:120]})
        try:
            start, asof = self._window(q)
        except W.RangeError as ex:
            return None, None, None, None, (400, {"error": str(ex)})
        return q, start, asof, cfg, None

    # ---- regime forecast (Markov)
    def _forecast_body(self, cfg, start, asof):
        base = self._q3base(start, asof)
        a = base["analysis"]
        tr = a["transition"]
        f = cfg["forecast"]
        P = MK.probs_from_counts(tr["counts"])
        if P is None:
            raise W.RangeError("a regime has no observed next hour in that window, so the matrix is incomplete; use a longer window")
        pi = MK.stationary(P)
        ix = dict((s, i) for i, s in enumerate(RG.STATES))
        paths = dict((s, MK.forecast_paths(P, ix[s], f["path_hours"])) for s in RG.STATES)
        conv = MK.convergence(P, pi, f["tv_max"], f["max_hours"]) if pi else {"hours": None, "perStart": [None] * 4, "curve": []}
        weeks, index, mults = self._q3boot(cfg, start, asof)
        cal = MK.calibrate(a["times"], a["series"], ix, f["cal_h"], f["min_fit_days"], f["bins"], index, mults)
        cal["horizonH"], cal["minFitDays"], cal["minBinN"] = f["cal_h"], f["min_fit_days"], cfg["boot"]["min_n"]
        return {"ok": True, "label": RG.LABEL, "note": NOTE, "configVersion": cfg["version"], "states": list(RG.STATES), "start": start, "end": asof, "matrix": P, "rowTotals": tr["rowTotals"], "stationary": pi,
                "paths": paths, "horizons": f["horizons"], "convergence": {"hours": conv["hours"], "perStart": dict(zip(RG.STATES, conv["perStart"])), "curve": conv["curve"], "tvMax": f["tv_max"]},
                "calibration": cal, "hoursClassified": a["classified"]}

    def forecast(self, query):
        q, start, asof, cfg, bad = self._q3guard(query, ("asof", "days", "from"))
        if bad:
            return bad
        frm = q.get("from", "live")
        if frm != "live" and frm not in RG.STATES:
            return 400, {"error": "from must be live or one of %s" % ", ".join(RG.STATES)}
        try:
            body = dict(self._cached(("forecast", start, asof), lambda: self._forecast_body(cfg, start, asof)))
        except W.RangeError as ex:
            return 400, {"error": str(ex)}
        except Exception as ex:
            return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
        cur, since, why = None, None, None
        if frm == "live":
            code, lv = self._live()
            if code == 200 and lv.get("current"):
                cur, since = lv["current"], lv.get("currentSince")
            else:
                why = "The live regime is not available (%s); pick a starting regime." % (lv.get("error", "no data") if isinstance(lv, dict) else "no data")
        else:
            cur = frm
        body["startRegime"], body["startSince"], body["startSource"], body["startNote"] = cur, since, ("live" if frm == "live" else "chosen"), why
        return 200, body

    # ---- intraday momentum
    def _momentum_body(self, cfg, start, asof):
        tr = self._q3trades(start, asof)
        weeks, index, mults = self._q3boot(cfg, start, asof)
        minn = cfg["boot"]["min_n"]
        out = {}
        for name, dys, trades in (("main", tr["daysMain"], tr["trades"]["momentum"]), ("us", tr["daysUs"], tr["usTrades"])):
            st = MO.study(dys, weeks, mults, minn)
            rs = [t["r"] for t in trades]
            ts = QS.trade_stats(rs)
            sel = [(QS.week_of(t["t"]), t["r"]) for t in trades]
            ts["ci95"] = QS.mean_ci(sel, index, mults) if len(sel) >= 2 else None
            ts["meanBps"] = (sum(t["bps"] for t in trades) / len(trades)) if trades else None
            ts["interpretable"] = bool(len(trades) >= minn)
            st["timing"] = ts
            st["scatter"] = [[round(r["x"] * 1e4, 2), round(r["y"] * 1e4, 2)] for r in dys]
            out[name] = st
        out["main"]["primary"] = True
        return {"ok": True, "label": RG.LABEL, "note": NOTE, "configVersion": cfg["version"], "start": start, "end": asof, "costBpsPerSide": cfg["momentum"]["cost_bps"], "minN": minn, "main": out["main"], "us": out["us"],
                "windows": {"main": "first 08:00-09:00 UTC, last 19:00-20:00 UTC, every day", "us": "first hour from the US cash open (13:30 UTC in US summer time, 14:30 in winter), last 19:00-20:00 UTC, Monday to Friday"}}

    def momentum(self, query):
        q, start, asof, cfg, bad = self._q3guard(query, ("asof", "days"))
        if bad:
            return bad
        try:
            body = self._cached(("momentum", start, asof), lambda: self._momentum_body(cfg, start, asof))
        except W.RangeError as ex:
            return 400, {"error": str(ex)}
        except Exception as ex:
            return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
        return 200, body

    # ---- strategy x regime grid
    def _grid_body(self, cfg, start, asof):
        tr = self._q3trades(start, asof)
        weeks, index, mults = self._q3boot(cfg, start, asof)
        g = cfg["grid"]
        res = ST.summarise(tr["trades"], ST.STRATEGIES, weeks, mults, g["min_n"])
        res.update({"ok": True, "label": RG.LABEL, "note": NOTE, "configVersion": cfg["version"], "start": start, "end": asof, "costBpsPerSide": g["cost_bps"], "minN": g["min_n"], "clipR": g["clip_r"], "weeks": len(weeks)})
        return res

    def grid(self, query):
        q, start, asof, cfg, bad = self._q3guard(query, ("asof", "days"))
        if bad:
            return bad
        try:
            body = self._cached(("grid", start, asof), lambda: self._grid_body(cfg, start, asof))
        except W.RangeError as ex:
            return 400, {"error": str(ex)}
        except Exception as ex:
            return 502, {"ok": False, "error": "The historical candle source failed (%s)." % type(ex).__name__}
        return 200, body


def run_confluence_study(store, cfg, progress=None):
    """OFFLINE runner (not a route): the exploratory comparison on the allowed year 2024-10-01 to 2025-09-30 through the ReplayStore (never a sealed month). Returns the JSON-ready result."""
    first_day, last_day = W.MIN_TS, W.SEAL_START - DAY
    lookback = cfg["study"]["lookback"]
    daily = store.dailies_before(W.SEAL_START)
    ts, lo, hi, cl, vol = [], [], [], [], []
    a = first_day - lookback * DAY
    while a < W.SEAL_START:
        b = min(a + 10 * DAY, W.SEAL_START)
        for r in store.minutes(a, b):
            ts.append(r[0])
            hi.append(r[2])
            lo.append(r[3])
            cl.append(r[4])
            vol.append(r[5])
        a = b
    res = CF.run(daily, {"ts": ts, "lo": lo, "hi": hi, "cl": cl, "vol": vol}, first_day, last_day, cfg, progress)
    table = CF.summarise(res, cfg)
    return {"label": RG.LABEL, "configVersion": cfg["version"], "window": {"start": first_day, "end": W.SEAL_START}, "minuteRows": len(ts), "table": table["rows"], "weeks": table["weeks"], "events": table["eventsTotal"],
            "counts": table["counts"], "weights": {"poc": cfg["confluence"]["w_poc"], "hvn": cfg["confluence"]["w_hvn"], "highMin": cfg["confluence"]["high_min"]}, "method": cfg["raw"]["confluence"]["study"]}
