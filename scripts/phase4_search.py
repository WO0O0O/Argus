"""Phase 4 pre-registered regime search (work order 2, item P/X). 126 configurations, capped. Development data only.

    python3 -I scripts/phase4_search.py plan              (no data read; prints the configuration list and its sha256)
    python3 -I scripts/phase4_search.py run --execute     (multi-hour; refuses unless the plan hash and the config-list hash match)
        [--new-output PATH]   write to a different results file (re-runs all 126 as NEW ledger trials; a changed rule-code hash is refused regardless, see plan section 6)
        [--retry-crashes]     re-run recorded crashes that never reached the ledger
    python3 -I scripts/phase4_search.py analyze           (reads data/phase4/results.jsonl and the ledger; writes docs/phase4/results.md + data/phase4/analysis.json)

Guards (all reused from scripts/phase3_run.py, imported, not copied): the plan file must hash to the recorded value and list the same configs;
only the 93 development month files 2018-01..2025-09 are opened (by file name); the last 1,440 rows are dropped as an embargo; every loaded
timestamp is below the pinned holdout start; the pinned holdout has no unlock line; results come only from src.backtester.run() through
phase3_run.execute() (ledgered, split "phase4_search", never informational, crashes counted); the whole search holds the app's exclusive ledger
write lock, so page-started runs are refused while it runs. The sealed holdout is never opened. No orders, no credentials, nothing in src/risk.
"""
import hashlib
import importlib.util
import json
import os
import re
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.backtester import Ledger, load_pin                                         # noqa: E402
from src.backtester.ledger import INFORMATIONAL_SPLITS                              # noqa: E402
from src.explore.dan_strat2 import DanStrat2                                        # noqa: E402
from src.explore.runner import LedgerWriteLock, RunRefused, real_paths              # noqa: E402
from src.explore.gated import Gated, IntradayMomentum                               # noqa: E402
from src.explore.regimes import RULES                                               # noqa: E402
from src.strategies import registry, stats                                          # noqa: E402
from src.strategies.benchmarks import BollingerReversion, Rsi2Reversion, ShortReversal    # noqa: E402
from src.strategies.v1a import DipBuyer                                             # noqa: E402

_spec = importlib.util.spec_from_file_location("phase3_run_guards", os.path.join(ROOT, "scripts", "phase3_run.py"))
P3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P3)

SPLIT = "phase4_search"
assert SPLIT not in INFORMATIONAL_SPLITS
CAP = 126                                                  # hard cap on configurations (= ledgered runs; one cost case each)
PLAN = os.path.join(ROOT, "docs", "phase4", "search_plan.md")
PLAN_HASH = os.path.join(ROOT, "docs", "phase4", "search_plan.sha256.txt")
OUT_DIR = os.path.join(ROOT, "data", "phase4")
RESULTS = os.path.join(OUT_DIR, "results.jsonl")
REPORT = os.path.join(ROOT, "docs", "phase4", "results.md")
MIN_YEAR_POSITIVE = 5


def _spec_gated(family, label, params, inner_factory, intraday, leverage=2.0, session="off"):
    p = dict(params, regime=params["regime"], session=session, macro=True)
    return registry.TrialSpec(family, label, p, lambda: Gated(inner_factory(), p["regime"], session, True), netting=False,
                              intraday=intraday, leverage=leverage)


def build_specs():
    """The complete, capped configuration list: (TrialSpec, scenario). Order is fixed."""
    out = []
    for entry, drop in (("E1", 0.01), ("E2", None)):                                # A: Dan Strat 2.0 (SR hierarchy)
        for ll in (0.03, 0.05):
            for rg in RULES:
                p = {"entry": entry, "drop": drop, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": ll,
                     "regime": rg, "session": "on", "macro": True, "blowoff": True}
                lab = "%s_L%g_%s" % (entry, ll * 100, rg)
                out.append((registry.TrialSpec("gdan2", lab, p, lambda p=p: DanStrat2(p["entry"], p["drop"], p["prox"], p["buffer"], p["reach"],
                                                                                        p["loss_limit"], p["regime"], "on", True, True),
                                                netting=False, intraday=True, leverage=4.0), "S10F0"))
    for drop in (0.01, 0.02):                                                       # B: simple dip buyer v1a, flat intraday
        for ex in ("sr1h", "fix1"):
            for rg in RULES:
                p = {"drop": drop, "exit": ex, "stop": 0.02, "regime": rg}
                lab = "T%g_%s_%s" % (drop * 100, ex, rg)
                out.append((_spec_gated("gv1a", lab, p, lambda d=drop, e=ex: DipBuyer(d, e, 0.02, "all", False, True), True), "S10F0"))
    for entry in (5, 10):                                                           # C: RSI(2) hourly, 24h time stop
        for rg in RULES:
            p = {"entry": entry, "time_stop_h": 24, "regime": rg}
            out.append((_spec_gated("grsi2", "E%d_ts24_%s" % (entry, rg), p, lambda e=entry: Rsi2Reversion(e, 24), False), "S10F5"))
    for L in (1, 2):                                                                # D: short reversal
        for H in (2, 4):
            for rg in RULES:
                p = {"lookback_h": L, "hold_h": H, "regime": rg}
                out.append((_spec_gated("grev", "L%d_H%d_%s" % (L, H, rg), p, lambda L=L, H=H: ShortReversal(L, H), False), "S10F5"))
    for L, thr in ((1, 0.01), (2, 0.015), (4, 0.02)):                               # E: intraday momentum (new)
        for H in (2, 4):
            for rg in RULES:
                p = {"lookback_h": L, "threshold": thr, "hold_h": H, "regime": rg}
                out.append((_spec_gated("gmom", "L%d_T%g_H%d_%s" % (L, thr * 100, H, rg), p, lambda L=L, H=H, t=thr: IntradayMomentum(L, H, t), False),
                            "S10F5"))
    for rg in RULES:                                                                # F: Bollinger, 24h time stop
        p = {"time_stop_h": 24, "regime": rg}
        out.append((_spec_gated("gbol", "ts24_%s" % rg, p, lambda: BollingerReversion(24), False), "S10F5"))
    return out


def plan_text(items=None):
    items = items or build_specs()
    lines = ["# configurations (%d), one cost case each; id | cost case | params" % len(items)]
    for spec, scn in items:
        lines.append("%s | %s | %s" % (spec.strategy_id, scn, json.dumps(spec.params, sort_keys=True)))
    return "\n".join(lines) + "\n"


def configs_sha():
    return hashlib.sha256(plan_text().encode()).hexdigest()


def check_plan():
    """Plan file hashes to the recorded value AND records the sha256 of the exact configuration list this script builds."""
    with open(PLAN_HASH) as fh:
        m = re.search(r"sha256:\s*([0-9a-f]{64})", fh.readline())
    if not m:
        raise P3.GuardError("cannot read the recorded plan hash")
    body = open(PLAN, "rb").read()
    if hashlib.sha256(body).hexdigest() != m.group(1):
        raise P3.GuardError("SEARCH PLAN HASH MISMATCH: the plan file changed after it was recorded. Refusing to run.")
    c = re.search(r"configs_sha256:\s*([0-9a-f]{64})", body.decode())
    if not c or c.group(1) != configs_sha():
        raise P3.GuardError("the configuration list built by this script differs from the one the plan pins. Refusing to run.")
    items = build_specs()
    ids = [s.strategy_id for s, _ in items]
    if len(items) != CAP or len(set(ids)) != len(ids):
        raise P3.GuardError("configuration count is not exactly the cap (%d) or ids are not unique" % CAP)
    return m.group(1)


def code_hash():
    """sha256 over every source that defines the rules or the engine: src/backtester, src/strategies, src/explore, scripts/phase3_run.py,
    scripts/sr_channels.py and this script. Recorded in the ledger search_plan event at registration; a later difference refuses the run."""
    paths = []
    for sub in ("src/backtester", "src/strategies", "src/explore"):
        d = os.path.join(ROOT, sub)
        paths += [os.path.join(sub, n) for n in os.listdir(d) if n.endswith(".py")]
    paths += ["scripts/phase3_run.py", "scripts/sr_channels.py", "scripts/phase4_search.py"]
    h = hashlib.sha256()
    for rel in sorted(paths):
        h.update(rel.encode() + b"\0" + hashlib.sha256(open(os.path.join(ROOT, rel), "rb").read()).hexdigest().encode() + b"\n")
    return h.hexdigest()


# ---------------------------------------------------------------- analysis
def _compound(x):
    v = 1.0
    for r in x:
        v *= 1.0 + r
    return v - 1.0


def analyze(results_path=RESULTS, ledger_path=None, boot=2000, seed=20261111):
    from src.backtester.ledger import PROJECT_LEDGER
    meta, runs, crashes, _end = P3._load_results(results_path)
    n_total = Ledger(ledger_path or PROJECT_LEDGER, create=False).trial_count()
    ids = sorted(k[0] for k in runs)
    series, days = {}, {}
    for sid in ids:
        rec = runs[(sid, [k[1] for k in runs if k[0] == sid][0])]
        days[sid], series[sid] = P3._returns(rec)
    var_sr = stats.mean_sd([stats.daily_sharpe(series[s]) for s in ids])[1] ** 2
    regimes = stats.regime_by_day(meta["btc_days"], meta["btc_closes"])
    expected = [sp.strategy_id for sp, _ in build_specs()]
    out = {"n_configs": len(ids), "n_total_trials": n_total, "var_sr_trials": var_sr, "crashed": sorted(k[0] for k in crashes), "configs": {},
           "crash_details": [{"id": k[0], "scenario": k[1], "error": str(v.get("error"))[:200], "ledgered": bool(v.get("ledgered"))}
                             for k, v in sorted(crashes.items())],
           "orphans": sorted(k[0] for k, v in crashes.items() if "orphan" in str(v.get("error", "")).lower()),
           "missing": [i for i in expected if i not in ids and i not in {k[0] for k in crashes}]}
    for sid in ids:
        x, d = series[sid], days[sid]
        folds = stats.yearly_returns(d, x)
        lo, hi, mean = stats.bootstrap_ci(x, 10, boot, seed)
        dd = stats.dsr(x, var_sr, n_total)
        reg = stats.regime_summary(d, x, regimes)
        lab = stats.label_config(folds, mean, lo, dd["dsr"], reg)
        out["configs"][sid] = {"loyo_min_mean_daily": _loyo_min(d, x), "label": lab["label"], "gates": lab["gates"], "positive_folds": lab["positive_folds"], "fold_returns": folds,
                               "mean_daily": mean, "ci95": [lo, hi], "dsr": dd, "regimes": reg, "total_return": _compound(x),
                               "max_drawdown": stats.max_drawdown(_curve(x)), "sharpe_ann": stats.daily_sharpe(x) * 365 ** 0.5}
        c = out["configs"][sid]
        # plan section 5: CANDIDATE needs all four Phase 3 gates AND a leave-one-year-out minimum strictly above zero (no single year carries it)
        c["loyo_ok"] = c["loyo_min_mean_daily"] is not None and c["loyo_min_mean_daily"] > 0
        c["candidate"] = is_candidate(c["label"], c["loyo_min_mean_daily"])
    out["regime_helps"] = _regime_helps(out["configs"], series, boot, seed)
    out["regime_counts"] = [r for r in out["regime_helps"] if r["beats_control"] and r["candidate"]]
    return out


def is_candidate(label, loyo_min):
    """Plan section 5: label_config says CANDIDATE (all four Phase 3 gates; 'CANDIDATE (regime-limited: ...)' means the market-regime gate was met in
    exactly two of bull/bear/range) AND the leave-one-year-out minimum is above zero."""
    return bool(str(label).startswith("CANDIDATE") and loyo_min is not None and loyo_min > 0)


def _regime_helps(configs, series, boot, seed):
    """Plan section 5: a regime only COUNTS if a gated config is a CANDIDATE and beats its own regime-none control (mean of the paired daily
    difference above zero with the bootstrap CI lower bound above zero). Computed for every gated config; counted only when both hold."""
    rows = []
    for sid, c in sorted(configs.items()):
        fam, lab = sid.split("@")
        base, rg = lab.rsplit("_", 1)
        if rg == "none":
            continue
        ctl = "%s@%s_none" % (fam, base)
        row = {"config": sid, "control": ctl, "regime": rg, "candidate": c["candidate"], "mean_diff": None, "ci_lo": None, "beats_control": False}
        if ctl in series and len(series[ctl]) == len(series[sid]):
            diff = [a - b for a, b in zip(series[sid], series[ctl])]
            lo, hi, m = stats.bootstrap_ci(diff, 10, boot, seed)
            row.update(mean_diff=m, ci_lo=lo, beats_control=bool(m is not None and m > 0 and lo is not None and lo > 0))
        rows.append(row)
    return rows


def _year(day):
    import datetime
    return (datetime.date(1970, 1, 1) + datetime.timedelta(days=int(day))).year


def _loyo_min(days, x):
    """Leave-one-year-out stability: the smallest mean daily return over the 7 subsets that each drop one calendar year (2019-2025).
    No parameter is fitted, so this is a stability check, not a refit. A negative value means one year carries the result."""
    yrs = [_year(d) for d in days]
    best = None
    for y in range(2019, 2026):
        sub = [r for r, yy in zip(x, yrs) if yy != y]
        if sub:
            m = sum(sub) / len(sub)
            best = m if best is None else min(best, m)
    return best


def _curve(x):
    v, out = 1.0, []
    for r in x:
        v *= 1.0 + r
        out.append(v)
    return out


def write_report(res, path=REPORT):
    cf = res["configs"]
    labels = {}
    for c in cf.values():
        labels[c["label"]] = labels.get(c["label"], 0) + 1
    rows = sorted(cf.items(), key=lambda kv: -(kv[1]["dsr"]["dsr"] or 0))
    L = ["# Phase 4 regime search: results (generated by scripts/phase4_search.py analyze)", "",
         "%d configurations, development data 2018-01..2025-09 only, placeholder costs (uncalibrated). Deflated at the TOTAL ledger trial count: %d. "
         "Variance of trial Sharpes: %.6f (this search's configurations)." % (res["n_configs"], res["n_total_trials"], res["var_sr_trials"]), "",
         "Verdict counts: " + ", ".join("%d %s" % (v, k) for k, v in sorted(labels.items())) + ". Crashed: %d." % len(res["crashed"]), "",
         "## Ranked by deflated Sharpe (top 20)", "", "| Config | Verdict | Deflated Sharpe | Sharpe (raw) | Return (raw) | Max DD | +years of 7 | 95% CI of mean daily (bps) | Worst leave-one-year-out mean (bps) |", "|---|---|---|---|---|---|---|---|---|"]
    for sid, c in rows[:20]:
        L.append("| %s | %s | %.4f | %.2f | %+.0f%% | %.0f%% | %d | [%.2f, %.2f] | %.2f |" % (sid, c["label"], c["dsr"]["dsr"] or 0, c["sharpe_ann"], c["total_return"] * 100,
                                                                                   c["max_drawdown"] * 100, c["positive_folds"], c["ci95"][0] * 1e4, c["ci95"][1] * 1e4,
                                                                                   (c["loyo_min_mean_daily"] or 0) * 1e4))
    L += ["", "## Does a regime gate help? Gated Sharpe minus the same entry without a gate (control = regime none)", "",
          "| Entry family | RG1 | RG2 | RG3 | RG4 | RG5 |", "|---|---|---|---|---|---|"]
    fams = {}
    for sid, c in cf.items():
        fam, lab = sid.split("@")
        base, rg = lab.rsplit("_", 1)
        fams.setdefault(fam, {}).setdefault(base, {})[rg] = c["sharpe_ann"]
    for fam in sorted(fams):
        cells = []
        for rg in ("RG1", "RG2", "RG3", "RG4", "RG5"):
            diffs = [v[rg] - v["none"] for v in fams[fam].values() if rg in v and "none" in v]
            cells.append("%+.2f (%d/%d better)" % (sum(diffs) / len(diffs), sum(1 for d in diffs if d > 0), len(diffs)) if diffs else "n/a")
        L.append("| %s | %s |" % (fam, " | ".join(cells)))
    cands = [sid for sid, c in cf.items() if c["candidate"]]
    L += ["", "## Candidates (all four Phase 3 gates AND leave-one-year-out minimum above zero)", "",
          ("%d: %s" % (len(cands), ", ".join(cands))) if cands else "None. This is an honest null under the pre-registered rules.", "",
          "## Regimes that count (gated config is a candidate AND beats its own regime-none control, paired CI above zero)", "",
          ("%d: %s" % (len(res["regime_counts"]), ", ".join("%s (%s)" % (r["config"], r["regime"]) for r in res["regime_counts"])))
          if res["regime_counts"] else "None.", "",
          "## Crashed, orphaned or missing configurations (counted trials with no result; listed, not hidden)", "",
          "Crashed: %s. Orphans (ledgered but missing from results): %s. Missing (never started): %s." % (
              ", ".join("%s (%s)" % (d["id"], d["error"][:60]) for d in res["crash_details"]) or "none",
              ", ".join(res["orphans"]) or "none", ", ".join(res["missing"][:20]) or "none")]
    L += ["", "## Reading", "", "See the hand-written findings section appended below after the run. Numbers above are generated and unedited."]
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w") as fh:
        fh.write("\n".join(L) + "\n")


# ---------------------------------------------------------------- CLI
def main(argv):
    cmd = argv[1] if len(argv) > 1 else "plan"
    if cmd == "plan":
        t = plan_text()
        print(t, end="")
        print("# configs_sha256: %s" % hashlib.sha256(t.encode()).hexdigest())
        return 0
    if cmd == "analyze":
        res = analyze()
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(os.path.join(OUT_DIR, "analysis.json"), "w") as fh:
            json.dump(res, fh, indent=1, sort_keys=True, default=str)
        write_report(res)
        print("wrote", REPORT, "configs", res["n_configs"], "trials", res["n_total_trials"])
        return 0
    if cmd != "run":
        print(__doc__)
        return 2
    plan_hash = check_plan()
    if "--execute" not in argv:
        print("refusing: pass --execute to start the multi-hour development-view search")
        return 2
    return run_search(real_paths(), argv, plan_hash)


def banner(out_path, paths):
    print("=" * 78)
    print("PHASE 4 SEARCH: %d configurations, expect about 4 to 9 hours (the 24 gdan2 runs take ~19 min each). Recommended: run under `caffeinate -i` so the Mac does not sleep." % CAP)
    print("Monitor from another terminal (read-only):")
    print("  results so far (of %d):   grep -c '\"type\": \"run\"' %s" % (CAP, out_path))
    print("  crashes / orphans:         grep -c -E 'crash|orphan' %s ; look for CRASH / ORPHAN lines in this output" % out_path)
    print("  ledger write-lock holder:  lsof %s   (this process holds it for the whole run)" % paths.flock)
    print("  memory of this process:    ps -o rss=,etime= -p %d   (RSS in KB)" % os.getpid())
    print("Ctrl-C stops after the current run; the search resumes from results.jsonl. A changed source file refuses resume.")
    print("=" * 78, flush=True)


def run_search(paths, argv, plan_hash):
    """Execute the registered search. All paths explicit (tests pass scratch copies); never opens the holdout."""
    pin_status, pin_sha = P3.check_pin_files(paths.holdout_json, paths.pin_hash)
    pin = load_pin(paths.holdout_json)
    if pin.status != "CONFIRMED" or pin.sha256 != pin_sha:
        raise P3.GuardError("load_pin disagrees with the recorded pin")
    out_path = RESULTS
    if "--new-output" in argv:
        out_path = os.path.abspath(argv[argv.index("--new-output") + 1])
        if os.path.exists(out_path):
            raise P3.GuardError("--new-output path already exists")
    try:
        with LedgerWriteLock(paths):
            ledger = Ledger(paths.ledger, create=False, anchor_path=paths.anchor, auto_anchor=paths.anchor)
            if pin.holdout_id in ledger.unlocked_holdout_ids():
                raise P3.GuardError("the holdout has an unlock line in the ledger; the search must not run after an unlock")
            ok, msg = ledger.verify()
            if not ok:
                raise P3.GuardError("ledger chain broken: %s" % msg)
            print("ledger check:", P3.check_ledger_ready(ledger, paths.anchor))
            chash = code_hash()
            plans = [e for e in ledger.entries() if e.get("event") == "search_plan"]
            for e in plans:
                if e.get("plan_sha256") != plan_hash:
                    raise P3.GuardError("the ledger already holds a search_plan for a DIFFERENT plan (%s...); refusing. A new plan is a new "
                                        "pre-registration with its own review." % str(e.get("plan_sha256"))[:12])
                if e.get("code_sha256") != chash:
                    raise P3.GuardError("the rule code changed since this plan was registered in the ledger (code %s... now %s...); refusing. "
                                        "Restore the registered code." % (str(e.get("code_sha256"))[:12], chash[:12]))
            info = {}
            bars = P3.load_dev(paths.binance_dir, pin=pin, info=info)
            print("development view: %d rows, data_hash %s" % (len(bars), bars.data_hash()))
            banner(out_path, paths)
            if not plans:
                ledger.append({"event": "search_plan", "plan_sha256": plan_hash, "configs_sha256": configs_sha(), "code_sha256": chash, "cap": CAP,
                               "split": SPLIT, "note": "pre-registered regime search; plan and rule-code hash recorded before the first run"})
            items = build_specs()
            for scn in ("S10F0", "S10F5"):
                specs = [sp for sp, sc in items if sc == scn]
                P3.execute(specs, [scn], bars, ledger, out_path, split=SPLIT, prereg_hash=plan_hash, retry_crashes="--retry-crashes" in argv,
                           code_hash_value=chash, pin_status=pin_status, pin_sha=pin_sha, loaded_last_ts=info.get("loaded_last_ts"))
    except RunRefused as e:
        print("refused:", e)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
