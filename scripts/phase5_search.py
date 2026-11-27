"""Phase 5 pre-registered condition search (work order 3, items P and X). 126 configurations, capped. Development data only.

    python3 -I scripts/phase5_search.py plan              (no data read; prints the configuration list and its sha256)
    python3 -I scripts/phase5_search.py run --execute     (about 10 hours, mostly the 27 Dan Strat 2.0 runs; refuses unless every hash in the plan matches)
        [--new-output PATH]   write to a different results file; REFUSED when any phase5 run is already in the ledger (it would re-run everything as new trials)
        [--retry-crashes]     re-run recorded crashes that never reached the ledger
    python3 -I scripts/phase5_search.py analyze [--skip-code-check]
                              (re-verifies the plan and code hashes, cross-checks the results file against the ledger, then reads data/phase5/results.jsonl and the
                               ledger; writes docs/phase5/results.md + data/phase5/analysis.json)

Same guards as Phase 4 (imported from scripts/phase3_run.py, not copied): plan hash, configuration-list hash, cost-profile file hash and macro-calendar file hash all pinned;
only the 93 development month files 2018-01..2025-09 are opened; 1,440-row embargo; pinned holdout without an unlock line; results only through phase3_run.execute()
(ledgered, split "phase5_search", never informational, crashes counted); the whole run holds the exclusive ledger write lock. Costs come from the calibrated-but-UNVERIFIED
profile in config/cost_profiles.json through a small shim that is installed on THIS script's private copy of the Phase 3 module only (src/strategies/registry.py is
untouched). The sealed holdout is never opened. No orders, no credentials, nothing in src/risk.
"""
import bisect
import hashlib
import importlib.util
import json
import os
import random
import re
import signal
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.backtester import Ledger, load_pin                                         # noqa: E402
from src.backtester.ledger import INFORMATIONAL_SPLITS                              # noqa: E402
from src.explore import costs                                                       # noqa: E402
from src.explore.conditions import (CONDITION_IDS, ConditionGated, RandomGate, load_event_times, make_conditions,   # noqa: E402
                                    measure_both)
from src.explore.dan_strat2 import DanStrat2, in_session                            # noqa: E402
from src.explore.runner import LedgerWriteLock, RunRefused, real_paths              # noqa: E402
from src.strategies import intraday as intraday_rule                                 # noqa: E402
from src.strategies import registry, stats                                          # noqa: E402
from src.strategies.benchmarks import ShortReversal                                 # noqa: E402
from src.strategies.v1a import DipBuyer                                             # noqa: E402

_spec = importlib.util.spec_from_file_location("phase3_run_guards", os.path.join(ROOT, "scripts", "phase3_run.py"))
P3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P3)

SPLIT = "phase5_search"
assert SPLIT not in INFORMATIONAL_SPLITS
CAP = 126                                                  # 3 generic bases x (1 control + 16 conditional + 16 matched) + Dan Strat 2.0 x (1 + 13 + 13)
CAP_TOTAL_NEW = 300                                        # work order 3: new trials in total across everything
BASELINE_TRIALS = 333                                      # ledger trial count before work order 3 (207 Phase 3 + 126 Phase 4)
SPREAD_CHECK_CONDITIONS = ("V_high", "L_fall4h", "L_fall24h")                 # addendum A3: flat costs understate spreads in selloffs; a candidate here needs a spread check
MIN_TRADES = 100                                         # fewer trades than this over the development period: UNDERPOWERED, never a candidate
PROFILE_ID = "vantage_btc_v1"
EVAL_START_TS = 1546300800                                 # 2019-01-01T00:00:00Z
PLAN = os.path.join(ROOT, "docs", "phase5", "search_plan.md")
PLAN_HASH = os.path.join(ROOT, "docs", "phase5", "search_plan.sha256.txt")
OUT_DIR = os.path.join(ROOT, "data", "phase5")
RESULTS = os.path.join(OUT_DIR, "results.jsonl")
REPORT = os.path.join(ROOT, "docs", "phase5", "results.md")
EVENT = "search_plan_p5"

# The real Dan Strat 2.0 (addendum A1): ONE parameter set, fixed in advance from the documented rules (overview.md sections 3 and 4, dan_strat_spec.md) and the centre of the
# pre-registered Phase 3 v1c grid (docs/phase3/preregistration_v2.md C8 defaults), NOT from any Phase 4 result: E1 dip entry with the smaller documented drop (1%), proximity
# 0.5% (the lower pre-registered value), abandon buffer 0.5%, reach 3% (the v1c defaults), campaign loss limit 5% (the larger pre-registered value, closest to the documented
# the example campaign risk on the example float), no regime gate, session window 08:00-17:00 UTC on, macro-blackout proxy on, blow-off rule on. Flat by 20:00 UTC (built in).
DAN2_PARAMS = {"entry": "E1", "drop": 0.01, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": 0.05, "regime": "none", "session": "on", "macro": True, "blowoff": True}
DAN2_LEVERAGE = registry.V1C_LEVERAGE                       # margin setting only (as Phase 3 and 4); the strategy caps notional at 2.0 x equity
# Conditions compatible with the built-in intraday rule (weekdays only, entries 08:00-17:00 UTC, Friday entries before 12:00): the rest could never open (S_asia, S_evening,
# D_weekend) and are not run for this base.
DAN2_CONDITIONS = tuple(c for c in CONDITION_IDS if c not in ("S_asia", "S_evening", "D_weekend"))
GENERIC_CONDITIONS = tuple(CONDITION_IDS)

BASES = (("p5dip1sr", "Generic dip buyer (Dan-Strat-inspired, NOT Dan Strat 2.0): 1% fall in 15 min, exit at resistance (1h channels), 2% stop, max 24 h",
          lambda: DipBuyer(0.01, "sr1h", 0.02, "all", False, False), GENERIC_CONDITIONS, 2.0),
         ("p5dip2f2", "Generic dip buyer (Dan-Strat-inspired, NOT Dan Strat 2.0): 2% fall in 15 min, fixed +2% target, 2% stop, max 24 h",
          lambda: DipBuyer(0.02, "fix2", 0.02, "all", False, False), GENERIC_CONDITIONS, 2.0),
         ("p5bounce", "Bounce: buy after a 2-hour fall of 1% or more, hold 4 h", lambda: ShortReversal(2, 4), GENERIC_CONDITIONS, 2.0),
         ("p5dan2", "Dan Strat 2.0 (src/explore/dan_strat2.py, one fixed documented parameter set, intraday rules built in)",
          lambda: DanStrat2(DAN2_PARAMS["entry"], DAN2_PARAMS["drop"], DAN2_PARAMS["prox"], DAN2_PARAMS["buffer"], DAN2_PARAMS["reach"], DAN2_PARAMS["loss_limit"],
                            DAN2_PARAMS["regime"], DAN2_PARAMS["session"], DAN2_PARAMS["macro"], DAN2_PARAMS["blowoff"]), DAN2_CONDITIONS, DAN2_LEVERAGE))
DAN2_FAMILY = "p5dan2"

# fractions: share of ALL minutes each condition is open (generic bases); fractions_dan2: share of the minutes in which Dan Strat 2.0's own built-in rules allow an
# entry (weekday, 08:00-17:00 UTC, Friday before 12:00) -- the exposure match for the Dan Strat base. Filled at run time; never part of the plan hash.
STATE = {"fractions": None, "fractions_dan2": None, "events": None}


def dan2_eligible(now):
    """Minutes at which Dan Strat 2.0's built-in rules allow an entry (the macro-blackout proxy and the regime state are NOT applied: they are small and state-dependent)."""
    return intraday_rule.entry_allowed(now) and in_session(now)


def _events():
    if STATE["events"] is None:
        STATE["events"] = load_event_times()
    return STATE["events"]


def _factory(base_fn, cond_id, control, fam=None):
    def make():
        inner = base_fn()
        if control == "none":
            gate = RandomGate("always", 1.0, "always")
        elif control == "cond":
            gate = make_conditions(_events())[cond_id]
        else:
            key = "fractions_dan2" if fam == DAN2_FAMILY else "fractions"
            if not STATE[key] or cond_id not in STATE[key]:
                raise RuntimeError("open fractions have not been measured")
            gate = RandomGate("rnd_" + cond_id, STATE[key][cond_id], ("p5d2|%s" if fam == DAN2_FAMILY else "p5|%s") % cond_id)
        return ConditionGated(inner, gate, 24)
    return make


def _params(fam, cid, control):
    p = {"base": fam, "condition": cid, "control": control, "profile": PROFILE_ID, "hold_cap_h": 24}
    if fam == DAN2_FAMILY:
        p["dan2"] = dict(DAN2_PARAMS)
        p["leverage"] = DAN2_LEVERAGE
        if control == "matched":
            p["match"] = "share of Dan Strat entry-eligible minutes (weekday, 08-17 UTC, Friday before 12) in which the condition is open"
    return p


def build_specs():
    """The complete, capped configuration list (fixed order): list of TrialSpec. One cost case (the calibrated profile) for every config."""
    out = []
    for fam, desc, base_fn, conds, lev in BASES:
        out.append(registry.TrialSpec(fam, "none", _params(fam, None, "none"), _factory(base_fn, None, "none", fam), netting=False, intraday=False, leverage=lev))
        for cid in conds:
            out.append(registry.TrialSpec(fam, cid, _params(fam, cid, "cond"), _factory(base_fn, cid, "cond", fam), netting=False, intraday=False, leverage=lev))
        for cid in conds:
            out.append(registry.TrialSpec(fam, "rnd_" + cid, _params(fam, cid, "matched"), _factory(base_fn, cid, "matched", fam), netting=False, intraday=False, leverage=lev))
    return out


def plan_text(specs=None):
    specs = specs or build_specs()
    lines = ["# configurations (%d), one cost case each (%s); id | params" % (len(specs), PROFILE_ID)]
    for s in specs:
        lines.append("%s | %s" % (s.strategy_id, json.dumps(s.params, sort_keys=True)))
    return "\n".join(lines) + "\n"


def configs_sha():
    return hashlib.sha256(plan_text().encode()).hexdigest()


def _file_sha(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def check_plan():
    """Plan file hashes to the recorded value; it pins the configuration list, the cost-profile file and the macro-calendar file by sha256; exactly CAP unique ids."""
    with open(PLAN_HASH) as fh:
        m = re.search(r"sha256:\s*([0-9a-f]{64})", fh.readline())
    if not m:
        raise P3.GuardError("cannot read the recorded plan hash")
    body = open(PLAN, "rb").read()
    if hashlib.sha256(body).hexdigest() != m.group(1):
        raise P3.GuardError("SEARCH PLAN HASH MISMATCH: the plan file changed after it was recorded. Refusing to run.")
    text = body.decode()
    for label, actual in (("configs_sha256", configs_sha()), ("cost_profiles_sha256", costs.file_sha256()),
                          ("macro_history_sha256", _file_sha(os.path.join(ROOT, "config", "macro_history.csv")))):
        c = re.search(r"%s:\s*([0-9a-f]{64})" % label, text)
        if not c or c.group(1) != actual:
            raise P3.GuardError("%s in the plan does not match the current file or list. Refusing to run." % label)
    specs = build_specs()
    ids = [s.strategy_id for s in specs]
    if len(specs) != CAP or len(set(ids)) != len(ids):
        raise P3.GuardError("configuration count is not exactly the cap (%d) or ids are not unique" % CAP)
    return m.group(1)


def code_hash():
    paths = []
    for sub in ("src/backtester", "src/strategies", "src/explore"):
        d = os.path.join(ROOT, sub)
        paths += [os.path.join(sub, n) for n in os.listdir(d) if n.endswith(".py")]
    paths += ["scripts/phase3_run.py", "scripts/sr_channels.py", "scripts/phase5_search.py"]
    h = hashlib.sha256()
    for rel in sorted(paths):
        h.update(rel.encode() + b"\0" + hashlib.sha256(open(os.path.join(ROOT, rel), "rb").read()).hexdigest().encode() + b"\n")
    return h.hexdigest()


class _CostShim:
    """Installed on this script's PRIVATE copy of phase3_run only: scenario names are cost-profile ids; everything else is the registry."""

    def __init__(self, profiles):
        self._p = profiles

    def scenarios_for(self, spec):
        return (PROFILE_ID,)

    def run_config(self, spec, scenario):
        return costs.run_config(spec, self._p[scenario])

    def __getattr__(self, name):
        return getattr(registry, name)


# ---------------------------------------------------------------- analysis
def _compound(x):
    v = 1.0
    for r in x:
        v *= 1.0 + r
    return v - 1.0


def _curve(x):
    v, out = 1.0, []
    for r in x:
        v *= 1.0 + r
        out.append(v)
    return out


def _year(day):
    import datetime
    return (datetime.date(1970, 1, 1) + datetime.timedelta(days=int(day))).year


def _loyo_min(days, x):
    yrs = [_year(d) for d in days]
    best = None
    for y in range(2019, 2026):
        sub = [r for r, yy in zip(x, yrs) if yy != y]
        if sub:
            m = sum(sub) / len(sub)
            best = m if best is None else min(best, m)
    return best


def is_candidate(label, loyo_min, n_trades, beats_matched, beats_none, funding_ok=True):
    """Plan section 5: the four Phase 3 gates (label), a leave-one-year-out minimum above zero, at least MIN_TRADES trades, and for conditional configs a win over BOTH
    the unconditioned control and the exposure-matched random-gate control. For SESSION conditions (S_*) the funding-corrected return (addendum A2) must also be above zero
    under both rollover conventions (`funding_ok`). The 'none' control and the matched controls are never candidates themselves."""
    return bool(str(label).startswith("CANDIDATE") and loyo_min is not None and loyo_min > 0 and (n_trades or 0) >= MIN_TRADES and beats_matched and beats_none and funding_ok)


def _eq_at(days, eq, t):
    d = int(t) // 86400
    i = max(0, min(len(days) - 1, bisect.bisect_right(days, d) - 1))
    return eq[i]


def stress_drag(rec, extra_bps):
    """First-order cost stress with NO new trials: extra round-trip bps x notional / equity at entry, summed over the stored trades (percentage points of equity,
    additive, approximate). Uses the stored entry notionals and the daily equity series."""
    days, eq = rec.get("days") or [], rec.get("equity") or []
    if not days or not eq:
        return None
    drag = 0.0
    for t in rec.get("trades") or []:
        e = _eq_at(days, eq, t[0])
        if e > 0:
            drag += extra_bps / 1e4 * float(t[2]) / e
    return drag * 100.0


# ---- addendum A2: funding recomputed from stored trades at the exact 21:00 UTC rollover (no extra trials)
ROLLOVER_H = 21
NIGHT_RATE = 0.0007                                          # 0.070% of position value per charged night (cost_profiles.json derivation, UNVERIFIED)
NIGHT_WEIGHTS = {"single_wed": {0: 1, 1: 1, 2: 1, 3: 1, 4: 1, 5: 0, 6: 0},          # Mon-Fri nights charged once (Wednesday assumed single), Sat and Sun not charged (observed)
                 "triple_wed": {0: 1, 1: 1, 2: 3, 3: 1, 4: 1, 5: 0, 6: 0}}          # the usual FX-style convention: Wednesday night charged three times (UNVERIFIED for this account)


def rollover_nights(t0, t1):
    """Weekdays (Monday = 0) of the UTC date of every 21:00 UTC instant strictly between t0 and t1 (entry and exit exactly at the rollover are not charged)."""
    r = (int(t0) // 86400) * 86400 + ROLLOVER_H * 3600
    if r <= t0:
        r += 86400
    out = []
    while r < t1:
        out.append((r // 86400 + 3) % 7)
        r += 86400
    return out


def funding_columns(rec, annual_pct):
    """Percentage points of equity, additive and approximate (like stress_drag): the engine's hourly accrual on every calendar hour held (annual_pct a year), and the
    exact-rollover charge under the two night conventions. None when the record has no equity series."""
    days, eq = rec.get("days") or [], rec.get("equity") or []
    if not days or not eq:
        return None
    hourly = {"engine_hourly": 0.0, "single_wed": 0.0, "triple_wed": 0.0}
    for t in rec.get("trades") or []:
        e = _eq_at(days, eq, t[0])
        if e <= 0:
            continue
        notional = float(t[2])
        hourly["engine_hourly"] += notional * annual_pct / 100.0 / 8760.0 * max(0.0, (t[1] - t[0]) / 3600.0) / e
        nights = rollover_nights(t[0], t[1])
        for k, w in NIGHT_WEIGHTS.items():
            hourly[k] += notional * NIGHT_RATE * sum(w[n] for n in nights) / e
    return {k: v * 100.0 for k, v in hourly.items()}


def funding_corrected(total_return, f):
    """Return in pp with the engine's hourly funding swapped for the exact-rollover charge, per convention, and the worse of the two."""
    if f is None:
        return None
    base = total_return * 100.0
    out = {k: base + f["engine_hourly"] - f[k] for k in ("single_wed", "triple_wed")}
    out["worst"] = min(out.values())
    return out


def time_in_market(trades, t0, t1):
    """Share of [t0, t1) covered by at least one open trade (overlapping legs merged), from the stored entry and exit times."""
    iv = sorted((max(a, t0), min(b, t1)) for a, b, _n in trades if b > t0 and a < t1)
    tot, cur_a, cur_b = 0, None, None
    for a, b in iv:
        if cur_b is None or a > cur_b:
            if cur_b is not None:
                tot += cur_b - cur_a
            cur_a, cur_b = a, b
        else:
            cur_b = max(cur_b, b)
    if cur_b is not None:
        tot += cur_b - cur_a
    return tot / float(t1 - t0) if t1 > t0 else None


def perm_null(cond_x, none_x, n=1000, seed=20261114):
    """Descriptive permutation null built from the STORED unconditioned control (no new trials): the conditional config was active on k days; pick k random active days of
    the unconditioned control, sum their daily returns, repeat. One-sided p = share of draws at least as good as the conditional config's own total (with the +1 correction).
    A day-level null, because stored trades carry no per-trade profit."""
    if len(cond_x) != len(none_x):
        return None
    k = sum(1 for r in cond_x if r != 0.0)
    pool = [r for r in none_x if r != 0.0]
    if k == 0 or not pool:
        return None
    k = min(k, len(pool))
    obs = sum(cond_x)
    rng = random.Random(seed)
    hit = sum(1 for _ in range(n) if sum(rng.sample(pool, k)) >= obs)
    return (hit + 1.0) / (n + 1.0)


def verify_integrity(runs, crashes, led, reg_ev, skip_code_check=False):
    """Addendum A9: re-verify the plan and code hashes and cross-check the results file against the ledger before any number is reported.
    Raises GuardError when the plan hash or the files it pins changed, when the registered plan or code differ (code check can be skipped, loudly), or when a results line
    has no matching ledger line. Returns a dict that goes into analysis.json and the report."""
    plan_hash = check_plan()                                                         # plan file, configs list, cost profile, calendar: all re-verified
    chash = code_hash()
    info = {"plan_sha256": plan_hash, "code_sha256": chash, "registered": bool(reg_ev), "code_check_skipped": bool(skip_code_check), "warnings": []}
    if not reg_ev:
        raise P3.GuardError("the ledger holds no Phase 5 registration event; nothing to analyse")
    for e in reg_ev:
        if e.get("plan_sha256") != plan_hash:
            raise P3.GuardError("the ledger registration is for a DIFFERENT plan than the one on disk; refusing to analyse")
        if e.get("code_sha256") != chash:
            if not skip_code_check:
                raise P3.GuardError("the rule code changed since the plan was registered in the ledger; refusing to analyse (pass --skip-code-check to override; "
                                    "the report then says so)")
            info["warnings"].append("CODE HASH DIFFERS FROM THE REGISTERED RUN: current %s, registered %s" % (chash[:12], e.get("code_sha256", "")[:12]))
    ledger_runs = [e for e in led.entries() if e.get("event") == "run" and e.get("split") == SPLIT]
    good = {e.get("hash"): e for e in ledger_runs if not e.get("crashed")}
    bad = [e for e in ledger_runs if e.get("crashed")]
    unmatched = sorted(k[0] for k, r in runs.items() if r.get("ledger_hash") not in good)
    if unmatched:
        raise P3.GuardError("results lines with no matching ledger line (not a recorded trial): %s" % ", ".join(unmatched[:10]))
    known = {r.get("ledger_hash") for r in runs.values()} | {r.get("ledger_hash") for r in crashes.values() if r.get("ledger_hash")}
    info.update({"ledger_runs": len(good), "ledger_crashed_lines": len(bad), "results_runs": len(runs),
                 "ledger_only": sorted(e.get("strategy_id", "?") for h, e in good.items() if h not in known)})
    mism = [k[0] for k, r in runs.items() if good[r["ledger_hash"]].get("strategy_id") != k[0]]
    if mism:
        raise P3.GuardError("results lines whose ledger line belongs to a different strategy: %s" % ", ".join(mism[:10]))
    return info


def analyze(results_path=RESULTS, ledger_path=None, boot=2000, seed=20261114, skip_code_check=False, perms=1000):
    from src.backtester.ledger import PROJECT_LEDGER
    meta, runs, crashes, _end = P3._load_results(results_path)
    led = Ledger(ledger_path or PROJECT_LEDGER, create=False)
    n_total = led.trial_count()
    reg_ev = [e for e in led.entries() if e.get("event") == EVENT]
    integrity = verify_integrity(runs, crashes, led, reg_ev, skip_code_check)
    gate_fractions = reg_ev[0].get("gate_fractions") if reg_ev else None          # the open shares registered in the ledger before the first run
    gate_fractions_dan2 = reg_ev[0].get("gate_fractions_dan2") if reg_ev else None
    ids = sorted(k[0] for k in runs)
    series, days, recs = {}, {}, {}
    for sid in ids:
        rec = runs[(sid, [k[1] for k in runs if k[0] == sid][0])]
        recs[sid] = rec
        days[sid], series[sid] = P3._returns(rec)
    var_sr = stats.mean_sd([stats.daily_sharpe(series[s]) for s in ids])[1] ** 2
    regimes = stats.regime_by_day(meta["btc_days"], meta["btc_closes"])
    stress = costs.load_profiles()
    extra = stress["vantage_btc_v1_stress"]["round_trip_bps"] - stress[PROFILE_ID]["round_trip_bps"]
    expected = [s.strategy_id for s in build_specs()]
    out = {"n_configs": len(ids), "n_total_trials": n_total, "var_sr_trials": var_sr, "cost_profile": PROFILE_ID, "cost_status": stress[PROFILE_ID]["status"],
           "gate_fractions": gate_fractions, "gate_fractions_dan2": gate_fractions_dan2, "integrity": integrity, "crashed": sorted(k[0] for k in crashes), "configs": {},
           "crash_details": [{"id": k[0], "error": str(v.get("error"))[:200]} for k, v in sorted(crashes.items())],
           "orphans": sorted(k[0] for k, v in crashes.items() if "orphan" in str(v.get("error", "")).lower()),
           "missing": [i for i in expected if i not in ids and i not in {k[0] for k in crashes}]}
    for sid in ids:
        x, d = series[sid], days[sid]
        folds = stats.yearly_returns(d, x)
        lo, hi, mean = stats.bootstrap_ci(x, 10, boot, seed)
        dd = stats.dsr(x, var_sr, n_total)
        reg = stats.regime_summary(d, x, regimes)
        lab = stats.label_config(folds, mean, lo, dd["dsr"], reg)
        half = len(x) // 2
        out["configs"][sid] = {"label": lab["label"], "gates": lab["gates"], "positive_folds": lab["positive_folds"], "fold_returns": folds,
                               "loyo_min_mean_daily": _loyo_min(d, x), "mean_daily": mean, "ci95": [lo, hi], "dsr": dd, "regimes": reg,
                               "total_return": _compound(x), "max_drawdown": stats.max_drawdown(_curve(x)), "sharpe_ann": stats.daily_sharpe(x) * 365 ** 0.5,
                               "n_trades": recs[sid].get("n_trades"), "underpowered": (recs[sid].get("n_trades") or 0) < MIN_TRADES,
                               "first_half_mean_daily": sum(x[:half]) / half if half else None, "second_half_mean_daily": sum(x[half:]) / (len(x) - half) if len(x) > half else None,
                               "cost_stress_drag_pp": stress_drag(recs[sid], extra)}
        cf = out["configs"][sid]
        f = funding_columns(recs[sid], stress[PROFILE_ID]["funding_long_annual_pct"])
        cf["funding_pp"] = f
        cf["funding_corrected_pp"] = funding_corrected(cf["total_return"], f)
        cf["time_in_market"] = time_in_market(recs[sid].get("trades") or [], EVAL_START_TS, meta["last_ts"])
    out["controls"] = _controls(out["configs"], series, boot, seed)
    for row in out["controls"]:
        c = out["configs"][row["config"]]
        for which in ("none", "matched"):
            o = out["configs"].get(row[which])
            row[which + "_trades"] = o["n_trades"] if o else None
            row[which + "_time_in_market"] = o["time_in_market"] if o else None
        row["perm_p_vs_none"] = perm_null(series[row["config"]], series[row["none"]], perms, seed) if row["none"] in series else None
        cid = row["condition"]
        c["perm_p_vs_none"] = row["perm_p_vs_none"]
        c["session_condition"] = cid.startswith("S_")
        fc = c["funding_corrected_pp"]
        funding_ok = (not c["session_condition"]) or bool(fc is not None and fc["worst"] > 0)
        c["funding_ok"] = funding_ok
        c["needs_spread_check"] = cid in SPREAD_CHECK_CONDITIONS
        c["candidate"] = is_candidate(c["label"], c["loyo_min_mean_daily"], c["n_trades"], row["beats_matched"], row["beats_none"], funding_ok)
    for sid, c in out["configs"].items():
        c.setdefault("candidate", False)
    out["candidates"] = sorted(s for s, c in out["configs"].items() if c["candidate"])
    return out


def _paired(a, b, boot, seed):
    if len(a) != len(b) or not a:
        return None, None
    lo, hi, m = stats.bootstrap_ci([p - q for p, q in zip(a, b)], 10, boot, seed)
    return m, lo


def _controls(configs, series, boot, seed):
    rows = []
    for sid in sorted(configs):
        fam, lab = sid.split("@")
        if lab == "none" or lab.startswith("rnd_"):
            continue
        none, rnd = "%s@none" % fam, "%s@rnd_%s" % (fam, lab)
        m1, l1 = _paired(series[sid], series[none], boot, seed) if none in series else (None, None)
        m2, l2 = _paired(series[sid], series[rnd], boot, seed) if rnd in series else (None, None)
        rows.append({"config": sid, "base": fam, "condition": lab, "none": none, "matched": rnd,
                     "mean_diff_vs_none": m1, "ci_lo_vs_none": l1, "beats_none": bool(m1 is not None and m1 > 0 and l1 is not None and l1 > 0),
                     "mean_diff_vs_matched": m2, "ci_lo_vs_matched": l2, "beats_matched": bool(m2 is not None and m2 > 0 and l2 is not None and l2 > 0)})
    return rows


def write_report(res, path=REPORT):
    cf = res["configs"]
    labels = {}
    for c in cf.values():
        labels[c["label"]] = labels.get(c["label"], 0) + 1
    L = ["# Phase 5 results: conditions and periods (generated by scripts/phase5_search.py analyze)", "",
         "%d configurations, development data 2018-01..2025-09, cost profile **%s (status %s)**. Deflated at the TOTAL ledger trial count: %d. Variance of trial Sharpes: %.6f "
         "(this search's configurations)." % (res["n_configs"], res["cost_profile"], res["cost_status"], res["n_total_trials"], res["var_sr_trials"]), "",
         "Verdict counts: " + ", ".join("%d %s" % (v, k) for k, v in sorted(labels.items())) + ". Crashed: %d. Underpowered (under %d trades): %d." % (
             len(res["crashed"]), MIN_TRADES, sum(1 for c in cf.values() if c["underpowered"])), "",
         "## Candidates (four gates, leave-one-year-out above zero, enough trades, beats BOTH controls, session conditions also funding-corrected above zero)", "",
         ("%d: %s" % (len(res["candidates"]), ", ".join(res["candidates"]))) if res["candidates"] else "None. This is an honest null under the pre-registered rules.", ""]
    for sid in res["candidates"]:
        if cf[sid].get("needs_spread_check"):
            L += ["**%s is a candidate in a high-volatility or after-a-fall state: it needs VERIFIED costs and a spread-versus-volatility check before it counts (plan addendum A3).**" % sid, ""]
    ig = res.get("integrity") or {}
    L += ["Integrity: plan hash re-verified; %d results lines matched to the ledger (%d ledger run lines, %d crashed ledger lines; ledger-only: %s). %s" % (
        ig.get("results_runs", 0), ig.get("ledger_runs", 0), ig.get("ledger_crashed_lines", 0), ", ".join(ig.get("ledger_only") or []) or "none",
        " ".join("**WARNING: %s**" % w for w in ig.get("warnings") or [])), "",
          "**Underpowered** (under %d trades) means UNTESTABLE with this much history. It does not mean 'no edge', and it is never reported as a failure of the idea." % MIN_TRADES, "",
          "## Condition tests against their controls (every conditional config)", "",
          "Open share: share of ALL minutes the condition is open (generic bases) or of Dan Strat entry-eligible minutes (p5dan2). Controls are matched on hours, not on entries. "
          "Perm p: day-level permutation null from the stored unconditioned control (descriptive, no new trials).", "",
          "| Config | Open share | Trades | Deflated Sharpe | Raw Sharpe | Return | Worst fall | +years | LOYO min (bps) | vs unconditioned (CI low, bps) | vs matched random (CI low, bps) | Perm p | Cost stress drag (pp) | Power |",
          "|---|---|---|---|---|---|---|---|---|---|---|---|---|---|"]
    gf = res.get("gate_fractions") or {}
    gf2 = res.get("gate_fractions_dan2") or {}
    for r in sorted(res["controls"], key=lambda r: (r["base"], -(cf[r["config"]]["dsr"]["dsr"] or 0))):
        c = cf[r["config"]]
        g = gf2 if r["base"] == DAN2_FAMILY else gf
        L.append("| %s | %s | %s | %.4f | %.2f | %+.0f%% | %.0f%% | %d | %.2f | %s (%s) | %s (%s) | %s | %s | %s |" % (
            r["config"], ("%.1f%%" % (g[r["condition"]] * 100)) if r["condition"] in g else "n/a", c["n_trades"], c["dsr"]["dsr"] or 0, c["sharpe_ann"],
            c["total_return"] * 100, c["max_drawdown"] * 100, c["positive_folds"], (c["loyo_min_mean_daily"] or 0) * 1e4,
            "yes" if r["beats_none"] else "no", "%.2f" % ((r["ci_lo_vs_none"] or 0) * 1e4), "yes" if r["beats_matched"] else "no", "%.2f" % ((r["ci_lo_vs_matched"] or 0) * 1e4),
            "n/a" if r.get("perm_p_vs_none") is None else "%.3f" % r["perm_p_vs_none"],
            "n/a" if c["cost_stress_drag_pp"] is None else "%.1f" % c["cost_stress_drag_pp"], "UNTESTABLE" if c["underpowered"] else "ok"))
    L += ["", "## Exposure beside each control (trades and time in market; matched on hours, not on entries)", "",
          "| Config | Trades | Time in market | Unconditioned: trades / time | Matched random: trades / time |", "|---|---|---|---|---|"]
    fmt = lambda t: "n/a" if t is None else "%.1f%%" % (t * 100)
    for r in sorted(res["controls"], key=lambda r: (r["base"], r["config"])):
        c = cf[r["config"]]
        L.append("| %s | %s | %s | %s / %s | %s / %s |" % (r["config"], c["n_trades"], fmt(c.get("time_in_market")), r.get("none_trades"), fmt(r.get("none_time_in_market")),
                                                           r.get("matched_trades"), fmt(r.get("matched_time_in_market"))))
    L += ["", "## Funding recomputed at the exact 21:00 UTC rollover (percentage points of equity, approximate; session conditions are judged on the corrected column)", "",
          "Engine = hourly accrual on every calendar hour held. Single = Mon-Fri nights charged once (Wednesday assumed single), Sat and Sun not charged. Triple-Wed = Wednesday night charged "
          "three times (the usual FX-style convention, UNVERIFIED for this account). Corrected = engine return with its hourly funding swapped for the exact charge; the worse of the two is used.", "",
          "| Config | Return (engine) | Engine funding | Rollover single | Rollover triple-Wed | Corrected single | Corrected triple-Wed | Session funding test |", "|---|---|---|---|---|---|---|---|"]
    for r in sorted(res["controls"], key=lambda r: (r["base"], r["config"])):
        c = cf[r["config"]]
        f, fc = c.get("funding_pp"), c.get("funding_corrected_pp")
        if f is None or fc is None:
            L.append("| %s | n/a | | | | | | |" % r["config"])
            continue
        L.append("| %s | %+.1f | %.2f | %.2f | %.2f | %+.1f | %+.1f | %s |" % (r["config"], c["total_return"] * 100, f["engine_hourly"], f["single_wed"], f["triple_wed"], fc["single_wed"],
                                                                              fc["triple_wed"], ("pass" if c["funding_ok"] else "FAIL") if c["session_condition"] else "n/a"))
    L += ["", "## Per condition: how many of the base entries (3 generic, 1 Dan Strat 2.0 where compatible) beat the matched random gate (descriptive, not a test)", "",
          "| Condition | beats matched | beats unconditioned |", "|---|---|---|"]
    for cid in CONDITION_IDS:
        rs = [r for r in res["controls"] if r["condition"] == cid]
        L.append("| %s | %d of %d | %d of %d |" % (cid, sum(r["beats_matched"] for r in rs), len(rs), sum(r["beats_none"] for r in rs), len(rs)))
    L += ["", "## Per-year picture (return by calendar year, percent), controls and conditional configs with a deflated Sharpe above zero at 4 decimals", "",
          "| Config | " + " | ".join(str(y) for y in range(2019, 2026)) + " |", "|---|" + "---|" * 7]
    for sid in sorted(cf, key=lambda s: -(cf[s]["dsr"]["dsr"] or 0))[:20]:
        fr = cf[sid]["fold_returns"]
        L.append("| %s | " % sid + " | ".join(("%+.0f" % (fr.get(y, 0) * 100)) for y in range(2019, 2026)) + " |")
    L += ["", "## Crashed, orphaned or missing (counted trials with no result; listed, not hidden)", "",
          "Crashed: %s. Orphans: %s. Missing: %s." % (", ".join("%s (%s)" % (d["id"], d["error"][:60]) for d in res["crash_details"]) or "none",
                                                      ", ".join(res["orphans"]) or "none", ", ".join(res["missing"][:20]) or "none"), "",
          "## Reading", "", "See the hand-written findings after the run. The numbers above are generated and unedited. Costs are flat while real spreads widen in selloffs: any result in V_high, "
          "L_fall4h or L_fall24h needs verified costs and a spread-versus-volatility check before it counts. An UNTESTABLE configuration says nothing about whether an edge exists."]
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
        res = analyze(skip_code_check="--skip-code-check" in argv)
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
        print("refusing: pass --execute to start the development-view search")
        return 2
    return run_search(real_paths(), argv, plan_hash)


def banner(out_path, paths):
    print("=" * 78)
    print("PHASE 5 SEARCH: %d configurations. EXPECT ABOUT 10 HOURS: 27 Dan Strat 2.0 runs at about 19 minutes each (about 8.5 hours) plus 99 generic runs at about" % CAP)
    print("30 seconds each, plus a few minutes to measure the open shares. Run it overnight under `caffeinate -i` so the Mac does not sleep.")
    print("Monitor from another terminal (read-only):")
    print("  results so far (of %d):   grep -c '\"type\": \"run\"' %s" % (CAP, out_path))
    print("  crashes / orphans:         grep -c -E 'crash|orphan' %s ; look for CRASH / ORPHAN lines in this output" % out_path)
    print("  ledger write-lock holder:  lsof %s   (this process holds it for the whole run)" % (paths.flock or "data/exploratory/ledger.flock"))
    print("  memory of this process:    ps -o rss=,etime= -p %d   (RSS in KB)" % os.getpid())
    print("Cost profile: %s (UNVERIFIED, derived from the owner's own trades). Ctrl-C ONCE: the current run finishes and is recorded, then the search stops; rerun to resume." % PROFILE_ID)
    print("Ctrl-C TWICE aborts now: the run in progress is abandoned (a run is ledgered only AFTER its simulation, so normally nothing of it is counted and resume repeats it).")
    print("A changed source file refuses resume.")
    print("=" * 78, flush=True)


class _Stoppable:
    """Iterable of specs that stops handing out new ones once `stop` is set (first Ctrl-C): phase3_run.execute() then finishes the current run, records it and ends."""

    def __init__(self, specs):
        self.specs, self.stop = specs, False

    def __iter__(self):
        for s in self.specs:
            if self.stop:
                print("stopping before %s as requested; rerun the same command to resume" % s.strategy_id, flush=True)
                return
            yield s


def _install_sigint(stoppable):
    """First Ctrl-C: finish the current run, then stop. Second Ctrl-C: raise KeyboardInterrupt now. Returns the previous handler (None off the main thread)."""
    import threading
    if threading.current_thread() is not threading.main_thread():
        return None
    count = {"n": 0}

    def handler(signum, frame):
        count["n"] += 1
        if count["n"] == 1:
            stoppable.stop = True
            print("\nCtrl-C received: the current run will FINISH and be recorded, then the search stops. Rerun the same command to resume. "
                  "Press Ctrl-C again to abort NOW (the run in progress is abandoned; if its ledger line was already written, resume lists it as an ORPHAN: counted, not re-run).", flush=True)
        else:
            raise KeyboardInterrupt
    return signal.signal(signal.SIGINT, handler)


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
    profiles = costs.load_profiles()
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
            plans = [e for e in ledger.entries() if e.get("event") == EVENT]
            for e in plans:
                if e.get("plan_sha256") != plan_hash:
                    raise P3.GuardError("the ledger already holds a Phase 5 plan for a DIFFERENT plan; refusing. A new plan is a new pre-registration with its own review.")
                if e.get("code_sha256") != chash:
                    raise P3.GuardError("the rule code changed since this plan was registered in the ledger; refusing. Restore the registered code.")
            done5 = sum(1 for e in ledger.entries() if e.get("event") == "run" and e.get("split") == SPLIT)
            if done5 > 0 and "--new-output" in argv:
                raise P3.GuardError("--new-output is refused: %d Phase 5 runs are already in the ledger and a new results file would re-run all of them as NEW counted trials" % done5)
            if done5 > 0 and not os.path.exists(out_path):
                raise P3.GuardError("the results file %s is missing but %d Phase 5 runs are already in the ledger; refusing (starting fresh would re-run them as NEW "
                                    "counted trials). Restore the results file." % (out_path, done5))
            remaining = max(0, CAP - done5)
            if ledger.trial_count() - BASELINE_TRIALS + remaining > CAP_TOTAL_NEW:
                raise P3.GuardError("running the remaining configurations would take the new trials past the cap of %d" % CAP_TOTAL_NEW)
            info = {}
            bars = P3.load_dev(paths.binance_dir, pin=pin, info=info)
            print("development view: %d rows, data_hash %s" % (len(bars), bars.data_hash()))
            banner(out_path, paths)
            fractions, total, fractions_d2, total_d2 = measure_both(bars.ts, bars.open, bars.high, bars.low, bars.close, _events(), EVAL_START_TS, dan2_eligible)
            fractions_d2 = {k: v for k, v in fractions_d2.items() if k in DAN2_CONDITIONS}
            STATE["fractions"], STATE["fractions_dan2"] = fractions, fractions_d2
            print("measured open fractions over %d minutes from 2019-01-01: %s" % (total, json.dumps({k: round(v, 4) for k, v in fractions.items()})))
            print("Dan Strat entry-eligible minutes: %d; open fractions among them: %s" % (total_d2, json.dumps({k: round(v, 4) for k, v in fractions_d2.items()})))
            if plans and plans[0].get("gate_fractions") and any(abs(plans[0]["gate_fractions"].get(k, -1) - v) > 1e-12 for k, v in fractions.items()):
                raise P3.GuardError("measured open fractions differ from the ones registered in the ledger; refusing")
            if plans and plans[0].get("gate_fractions_dan2") and any(abs(plans[0]["gate_fractions_dan2"].get(k, -1) - v) > 1e-12 for k, v in fractions_d2.items()):
                raise P3.GuardError("measured Dan Strat open fractions differ from the ones registered in the ledger; refusing")
            if not plans:
                ledger.append({"event": EVENT, "phase": 5, "plan_sha256": plan_hash, "configs_sha256": configs_sha(), "code_sha256": chash, "cap": CAP,
                               "cost_profiles_sha256": costs.file_sha256(), "macro_history_sha256": _file_sha(os.path.join(ROOT, "config", "macro_history.csv")),
                               "gate_fractions": fractions, "gate_fractions_dan2": fractions_d2, "split": SPLIT, "cost_profile": PROFILE_ID,
                               "note": "pre-registered condition search; plan, rule-code, cost-profile and calendar hashes recorded before the first run"})
            P3.registry = _CostShim(profiles)                      # this script's private copy of phase3_run only
            todo = _Stoppable(build_specs())
            old = _install_sigint(todo)
            try:
                P3.execute(todo, [PROFILE_ID], bars, ledger, out_path, split=SPLIT, prereg_hash=plan_hash, retry_crashes="--retry-crashes" in argv,
                           code_hash_value=chash, pin_status=pin_status, pin_sha=pin_sha, loaded_last_ts=info.get("loaded_last_ts"))
            finally:
                if old is not None:
                    signal.signal(signal.SIGINT, old)
    except RunRefused as e:
        print("refused:", e)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
