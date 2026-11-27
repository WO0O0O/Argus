"""Evaluate a chosen strategy on closed 1-minute bars and report what it would do on the LAST bar. No orders are placed anywhere.

The strategy runs inside the real backtest engine (`simulate`, no ledger, no trial) on the bars fetched so far; an order the strategy submits after the
final closed bar is the signal. This reuses the exact strategy code that was backtested, so there is no second implementation to drift. The strategy
request is validated by the explore runner against the hashed allowlist (family and parameter ranges), so only listed strategies can be evaluated.
"""
from array import array

from src.backtester import BUY, SELL, Bars, simulate
from src.explore import runner
from src.strategies import registry

from . import constants as C

DEFAULT_HYPOTHESIS = "Alert-layer evaluation of a listed strategy; no run is recorded."


class SignalError(Exception):
    pass


def strategy_key(req):
    import hashlib
    import json
    core = {"family": req.get("family"), "params": req.get("params"), "scenario": req.get("scenario")}
    return hashlib.sha256(json.dumps(core, sort_keys=True).encode()).hexdigest()[:16]


def build_bars(rows):
    if len(rows) < 2:
        raise SignalError("not enough bars")
    try:
        return Bars("BTCUSDT", array("q", [r[0] for r in rows]), [r[1] for r in rows], [r[2] for r in rows], [r[3] for r in rows],
                    [r[4] for r in rows], [r[5] for r in rows])
    except ValueError as e:
        raise SignalError("bad bars: %s" % e)


def evaluate(rows, req, paths, now, seed_rows=None):
    """-> {"signals": [{"type": "BUY"|"CLOSE", "bar_ts", "ref_price", "sl", "tp"}], "last_ts", "stale": bool, "strategy_id"}"""
    full = dict(req)
    full.setdefault("hypothesis", DEFAULT_HYPOTHESIS)
    try:
        allow = runner.load_allowlist(paths)                               # RunRefused (plain text) if the allowlist is not the approved one
        spec, scn, _hyp, _params = runner.validate(full, allow)
    except runner.RunRefused as e:                                         # one bad or refused strategy must never kill the poll or the briefing
        raise SignalError("strategy refused: %s" % str(e)[:150])
    bars = build_bars(rows)
    last_ts = bars.ts[len(bars) - 1]
    out = {"signals": [], "last_ts": last_ts, "stale": (now - (last_ts + 60)) > C.MAX_BAR_AGE_SECONDS, "strategy_id": spec.strategy_id}
    if out["stale"]:
        return out
    strat = spec.factory()
    if seed_rows:
        from .daily import seed_regime_state
        first_day = bars.ts[0] // 86400 * 86400
        seed_regime_state(strat, [c for t, c in seed_rows if t < first_day])           # daily closes only; see src/alerts/daily.py (D29)
    try:
        res = simulate(bars, strat, registry.run_config(spec, scn))
    except Exception as e:
        raise SignalError("strategy failed: %s" % type(e).__name__)
    n = len(bars) - 1
    close = bars.close[n]
    for sub in res.submissions:
        bar, _oid, kind, side, _qty, _price, sl, tp, reduce_only = sub
        if bar != n or kind != "market":
            continue
        if side == BUY and not reduce_only:
            out["signals"].append({"type": "BUY", "bar_ts": last_ts, "ref_price": close, "sl": sl, "tp": tp})
        elif side == SELL:
            out["signals"].append({"type": "CLOSE", "bar_ts": last_ts, "ref_price": close, "sl": None, "tp": None})
    return out
