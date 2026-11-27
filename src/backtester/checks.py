"""Empirical look-ahead detector (Freqtrade lookahead-analysis idea): prefix invariance.

Runs the strategy on the full data and on data truncated at each cut, then requires identical order submissions,
rejections, fills (excluding end_of_data closes) and equity for all bars before the cut. Uses simulate() directly:
these are diagnostic replays of a configuration and are not themselves trials (documented in design.md).
"""
from .engine import simulate
from .ledger import sha


def prefix_invariance(bars, strategy_factory, cfg, cuts):
    full = simulate(bars, strategy_factory(), cfg)
    problems = []
    for cut in cuts:
        part = simulate(bars.slice(0, cut), strategy_factory(), cfg)
        last = cut - 1
        f_sub = [s for s in full.submissions if s[0] <= last]
        f_fil = [f for f in full.fills if f[0] <= last and f[8] != "end_of_data"]
        f_rej = [x for x in full.rejections if x[0] <= last]
        p_fil = [f for f in part.fills if f[8] != "end_of_data"]
        if f_sub != part.submissions:
            problems.append((cut, "submissions differ"))
        if f_fil != p_fil:
            problems.append((cut, "fills differ"))
        if f_rej != part.rejections:
            problems.append((cut, "rejections differ"))
        if list(full.equity[:cut]) != list(part.equity):
            problems.append((cut, "equity differs"))
    return {"ok": not problems, "problems": problems, "cuts": list(cuts)}


def ledgered_prefix_invariance(bars, strategy_factory, cfg, cuts, ledger, strategy_id, params=None):
    """prefix_invariance() plus one `prefix_check` ledger line, so diagnostic replays leave a trace. The line has
    event "prefix_check" (not "run"): it is NOT a trial and does not change trial_count(). The underlying
    configuration must still be ledgered through engine.run()."""
    out = prefix_invariance(bars, strategy_factory, cfg, cuts)
    cfg_d = cfg.to_dict()
    ledger.append({"event": "prefix_check", "strategy_id": strategy_id, "params": params or {},
                   "config_hash": sha({"cfg": cfg_d, "params": params or {}, "id": strategy_id}),
                   "data_hash": bars.data_hash(), "data_rows": len(bars), "cuts": list(cuts),
                   "ok": out["ok"], "problems": [list(p) for p in out["problems"]]})
    return out
