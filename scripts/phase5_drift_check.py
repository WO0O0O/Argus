"""Phase 5 drift check (ANALYSIS ONLY, read-only on the stored results; no engine run, no trial, no ledger line).

    python3 -I scripts/phase5_drift_check.py [--strategy p5bounce@none]

Question: how much of a strategy's stored daily result could simply be BTC's own upward drift? It compares the strategy's stored daily equity (data/phase5/results.jsonl,
net of the engine's costs and funding) with BTC buy-and-hold built from the BTC closes stored in the same file's meta line, scaled to the strategy's exposure three ways:
  A. time in market (share of 2019-01-01 to the last bar with at least one trade open; assumes the strategy is fully invested while in the market),
  B. beta (the slope of the strategy's daily returns on BTC's daily returns),
  C. stored-notional exposure (sum of notional x time held / (mean daily equity x elapsed time)).
Each scaled hold is shown without costs (gross) and with the profile's long funding charged on every day (config/cost_profiles.json, vantage_btc_v1, UNVERIFIED); one
round-trip cost on entry is ignored (a few bps once). The strategy is NET of costs and funding, so the gross hold flatters the comparison. t-statistics are naive (they ignore
autocorrelation). Descriptive and post hoc: it was chosen after seeing the results. Writes data/phase5/drift_check.json only.
"""
import json
import math
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(ROOT, "data", "phase5", "results.jsonl")
COSTS = os.path.join(ROOT, "config", "cost_profiles.json")
OUT = os.path.join(ROOT, "data", "phase5", "drift_check.json")
START_DAY = 17897                      # 2019-01-01, the evaluation start used everywhere in this project


def load(path, strategy):
    meta, run = None, None
    with open(path, "r", encoding="utf-8") as fh:
        for line in fh:
            r = json.loads(line)
            if r.get("type") == "meta":
                meta = r
            elif r.get("type") == "run" and r.get("strategy_id") == strategy:
                run = r
    if meta is None or run is None:
        raise SystemExit("meta line or strategy %s not found in %s" % (strategy, path))
    return meta, run


def comp(xs):
    v = 1.0
    for x in xs:
        v *= 1.0 + x
    return v - 1.0


def sharpe(xs):
    m = sum(xs) / len(xs)
    sd = math.sqrt(sum((x - m) ** 2 for x in xs) / (len(xs) - 1))
    return m / sd * math.sqrt(365) if sd > 0 else None


def merged_time_share(trades, t0, t1):
    iv = sorted((max(a, t0), min(b, t1)) for a, b, _n in trades if b > t0 and a < t1)
    tot, ca, cb = 0, None, None
    for a, b in iv:
        if cb is None or a > cb:
            if cb is not None:
                tot += cb - ca
            ca, cb = a, b
        else:
            cb = max(cb, b)
    if cb is not None:
        tot += cb - ca
    return tot / float(t1 - t0)


def stats_vs(strategy_rets, hold_rets):
    ex = [a - b for a, b in zip(strategy_rets, hold_rets)]
    m = sum(ex) / len(ex)
    sd = math.sqrt(sum((x - m) ** 2 for x in ex) / (len(ex) - 1))
    return {"return": comp(hold_rets), "sharpe": sharpe(hold_rets), "excess_mean_bps_per_day": m * 1e4, "excess_naive_t": m / (sd / math.sqrt(len(ex))) if sd > 0 else None}


def compute(path=RESULTS, costs_path=COSTS, strategy="p5bounce@none"):
    meta, run = load(path, strategy)
    btc = dict(zip(meta["btc_days"], meta["btc_closes"]))
    days, eq = run["days"], run["equity"]
    rs, rb = {}, {}
    for i in range(1, len(days)):
        if days[i] >= START_DAY and eq[i - 1] > 0 and days[i] - 1 in btc and days[i] in btc:
            rs[days[i]] = eq[i] / eq[i - 1] - 1.0
            rb[days[i]] = btc[days[i]] / btc[days[i] - 1] - 1.0
    common = sorted(rs)
    a, b = [rs[d] for d in common], [rb[d] for d in common]
    ma, mb = sum(a) / len(a), sum(b) / len(b)
    cov = sum((x - ma) * (y - mb) for x, y in zip(a, b)) / (len(a) - 1)
    vb = sum((y - mb) ** 2 for y in b) / (len(b) - 1)
    va = sum((x - ma) ** 2 for x in a) / (len(a) - 1)
    beta, corr = cov / vb, cov / math.sqrt(va * vb)
    t0, t1 = START_DAY * 86400, (days[-1] + 1) * 86400
    k_time = merged_time_share(run.get("trades") or [], t0, t1)
    mean_eq = sum(eq[i] for i in range(len(days)) if days[i] >= START_DAY) / max(1, sum(1 for d in days if d >= START_DAY))
    k_notional = sum((t[1] - t[0]) * t[2] for t in (run.get("trades") or []) if t[0] >= t0) / (mean_eq * (t1 - t0))
    with open(costs_path, "r", encoding="utf-8") as fh:
        funding = json.load(fh)["profiles"]["vantage_btc_v1"]["funding_long_annual_pct"] / 100.0 / 365.0
    out = {"strategy": strategy, "days": len(common), "from_day": common[0], "to_day": common[-1], "strategy_return": comp(a), "strategy_sharpe": sharpe(a), "strategy_mean_bps_per_day": ma * 1e4,
           "btc_buy_hold_return": comp(b), "btc_buy_hold_sharpe": sharpe(b), "correlation_with_btc": corr, "beta_to_btc": beta,
           "scalings": {"time_in_market": k_time, "beta": beta, "stored_notional_exposure": k_notional},
           "comparison": {}, "funding_annual_pct_applied": funding * 365 * 100,
           "notes": ["Descriptive and post hoc: chosen after seeing the results; no trial, no ledger line.",
                     "The strategy is net of engine costs and funding. 'gross' holds carry none; 'net_funding' holds are charged the profile's long funding on every day (UNVERIFIED), "
                     "one entry cost ignored.",
                     "t is naive (ignores autocorrelation). The data cannot exclude zero excess where |t| is small."]}
    for name, k in out["scalings"].items():
        out["comparison"][name] = {"gross": stats_vs(a, [k * x for x in b]), "net_funding": stats_vs(a, [k * x - k * funding for x in b])}
    return out


def main(argv):
    strategy = "p5bounce@none"
    if "--strategy" in argv:
        strategy = argv[argv.index("--strategy") + 1]
    res = compute(strategy=strategy)
    with open(OUT, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    print("wrote", OUT)
    print("strategy %s: return %+.0f%%, Sharpe %.2f; BTC hold %+.0f%% Sharpe %.2f; correlation %.2f, beta %.2f" % (
        strategy, res["strategy_return"] * 100, res["strategy_sharpe"], res["btc_buy_hold_return"] * 100, res["btc_buy_hold_sharpe"], res["correlation_with_btc"], res["beta_to_btc"]))
    for name, k in res["scalings"].items():
        for kind in ("gross", "net_funding"):
            c = res["comparison"][name][kind]
            print("  scaled to %-24s k=%.3f %-11s hold %+.0f%%  excess %+.2f bps/day (naive t %.2f)" % (name, k, kind, c["return"] * 100, c["excess_mean_bps_per_day"], c["excess_naive_t"]))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
