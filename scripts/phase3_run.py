"""Phase 3 runner (pre-registration v2): benchmarks, v1a baseline and the v1c SR-hierarchy family, on the DEVELOPMENT view only.

    python3 -I scripts/phase3_run.py plan                 (no data read; prints the trial list and counts)
    python3 -I scripts/phase3_run.py run --execute        (4M-bar runs, hours; refuses unless the prereg hash matches)
        [--new-output PATH]   write to a different results file (REQUIRED if the code changed since the stored results)
        [--retry-crashes]     re-run recorded crashes that never reached the ledger
    python3 -I scripts/phase3_run.py analyze              (reads data/phase3/results.jsonl and the ledger; writes analysis files)

NOT RUN ON REAL DATA IN THE JOB THAT WROTE IT. Guards: (1) docs/phase3/preregistration_v2_1.md must hash to the value recorded in
docs/phase3/preregistration_v2_1.sha256.txt (the frozen v1 and v2 files must still match their records); (2) only BTCUSDT_1m_YYYY-MM.csv files for 2018-01 to 2025-09 are ever opened (file-name
filter, so the holdout months 2025-10 onward are never read); (3) every loaded timestamp must be below the pinned holdout start and
the last 1,440 rows are dropped as an embargo; (4) the pinned holdout must not already have an unlock line in the ledger; (5) results
come only from src.backtester.run() (ledgered); a crash is logged to the ledger as a counted run line. No Dataset is built and the
holdout accessor is never called.
"""
import hashlib
import json
import os
import re
import sys
import time
import traceback

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.backtester import Ledger, concat, load_csv, load_pin, run          # noqa: E402
from src.backtester.engine import RunConfig                                 # noqa: E402,F401
from src.backtester.ledger import (INFORMATIONAL_SPLITS as _NOT_TRIAL_SPLITS, AnchorError,   # noqa: E402
                                     sha as _sha, write_anchor)
from src.strategies import registry, stats                                   # noqa: E402

PREREG_V1 = os.path.join(ROOT, "docs", "phase3", "preregistration.md")          # frozen history (v1)
PREREG_V1_HASH = os.path.join(ROOT, "docs", "phase3", "preregistration.sha256.txt")
PREREG_V2 = os.path.join(ROOT, "docs", "phase3", "preregistration_v2.md")          # frozen history (v2)
PREREG_V2_HASH = os.path.join(ROOT, "docs", "phase3", "preregistration_v2.sha256.txt")
PREREG = os.path.join(ROOT, "docs", "phase3", "preregistration_v2_1.md")             # LIVE (v2.1)
PREREG_HASH = os.path.join(ROOT, "docs", "phase3", "preregistration_v2_1.sha256.txt")
BINANCE_DIR = os.path.join(ROOT, "data", "raw", "binance")
PROJECT_LEDGER = os.path.join(ROOT, "data", "ledger", "trials.jsonl")
OUT_DIR = os.path.join(ROOT, "data", "phase3")
RESULTS = os.path.join(OUT_DIR, "results.jsonl")
EXPECTED_HOLDOUT_START = 1759276800        # 2025-10-01T00:00:00Z, docs/phase2/holdout.json
EMBARGO_ROWS = 1440
FIRST_MONTH, LAST_MONTH = (2018, 1), (2025, 9)
EVAL_START_DAY = 17897                     # 2019-01-01 as days since epoch
SPLIT = "dev_view"
HOLDOUT_JSON = os.path.join(ROOT, "docs", "phase2", "holdout.json")
HOLDOUT_PIN_HASH = os.path.join(ROOT, "docs", "phase2", "holdout_pin.sha256.txt")
N_DEV_FILES = 93
BANNER = ("UNCALIBRATED COSTS (placeholder spread/funding; v1a/v1c assumptions unconfirmed; SR port unvalidated; macro not tested)")
EXPOSURE_NOTE = ("APPROXIMATE: exposure = entry notional (qty x entry price) held over its calendar-day overlap, divided by the "
                 "prior day's closing equity; no mark-to-market drift, ladder legs counted as separate trades")
MAX_DD_NOTE = ("max_drawdown is on the compounded DAILY-close curve from the evaluation start (2019-01-01), starting at the first "
               "daily return (the initial 1.0 is not a peak), not intraday and not from the 10,000 initial balance")
_FILE_RE = re.compile(r"^BTCUSDT_1m_(\d{4})-(\d{2})\.csv$")


class GuardError(SystemExit):
    pass


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        h.update(fh.read())
    return h.hexdigest()


def check_prereg(prereg_path=PREREG, hash_path=PREREG_HASH):
    """Refuses (GuardError) unless the pre-registration file hashes to the recorded value. Returns the hash."""
    with open(hash_path) as fh:
        first = fh.readline().strip()
    m = re.search(r"sha256:\s*([0-9a-f]{64})", first)
    if not m:
        raise GuardError("cannot read the recorded prereg hash from %s" % hash_path)
    actual = sha256_file(prereg_path)
    if actual != m.group(1):
        raise GuardError("PREREG HASH MISMATCH: recorded %s, file is %s. Refusing to run." % (m.group(1), actual))
    return actual


def dev_files(directory=BINANCE_DIR, first=FIRST_MONTH, last=LAST_MONTH):
    """Names of the development-view month files, chosen by FILE NAME. Later months are never opened."""
    out = []
    for name in sorted(os.listdir(directory)):
        m = _FILE_RE.match(name)
        if m and first <= (int(m.group(1)), int(m.group(2))) <= last:
            out.append(os.path.join(directory, name))
    return out


def check_dev_files(files):
    """Exactly 93 development files, contiguous months 2018-01 .. 2025-09. Names only; nothing is opened."""
    months = []
    for f in files:
        m = _FILE_RE.match(os.path.basename(f))
        if not m:
            raise GuardError("unexpected development file name %r" % f)
        months.append((int(m.group(1)), int(m.group(2))))
    want, y, mo = [], FIRST_MONTH[0], FIRST_MONTH[1]
    while (y, mo) <= LAST_MONTH:
        want.append((y, mo))
        y, mo = (y + 1, 1) if mo == 12 else (y, mo + 1)
    if len(files) != N_DEV_FILES or months != want:
        raise GuardError("development files are not exactly the %d contiguous months 2018-01..2025-09 (found %d)" % (
            N_DEV_FILES, len(files)))
    return True


def check_pin_files(holdout_json=HOLDOUT_JSON, pin_hash=HOLDOUT_PIN_HASH):
    """Pin check only (no market data): holdout.json status CONFIRMED and its sha256 equals the recorded one.
    Returns (status, sha256)."""
    with open(holdout_json, "rb") as fh:
        raw = fh.read()
    actual = hashlib.sha256(raw).hexdigest()
    with open(pin_hash) as fh:
        text = fh.read()
    m = re.search(r"^sha256\s+([0-9a-f]{64})\s*$", text, re.M)
    if not m:
        raise GuardError("cannot read the recorded holdout pin hash from %s" % pin_hash)
    if m.group(1) != actual:
        raise GuardError("HOLDOUT PIN HASH MISMATCH: recorded %s, holdout.json is %s" % (m.group(1), actual))
    status = json.loads(raw.decode("utf-8")).get("status")
    if status != "CONFIRMED":
        raise GuardError("holdout.json status is %r, not CONFIRMED" % status)
    return status, actual


def check_ledger_ready(ledger, anchor_path=None):
    """Startup guard: the anchor matches the ledger and the ledger already holds at least one line (the Phase 2 replay)."""
    from src.backtester.ledger import PROJECT_ANCHOR, check_anchor
    ok, msg = check_anchor(ledger.path, anchor_path or PROJECT_ANCHOR)
    if not ok:
        raise GuardError("ledger/anchor check failed: %s" % msg)
    if len(ledger.entries()) < 1:
        raise GuardError("the project ledger is empty (expected at least the Phase 2 replay line); refusing to start")
    return msg


def code_hash(root=ROOT):
    """sha256 over the sorted (relative path, content) of src/backtester/*.py, src/strategies/*.py, scripts/sr_channels.py
    and scripts/phase3_run.py."""
    paths = []
    for sub in ("src/backtester", "src/strategies"):
        d = os.path.join(root, sub)
        paths += [os.path.join(sub, n) for n in os.listdir(d) if n.endswith(".py")]
    paths += ["scripts/sr_channels.py", "scripts/phase3_run.py"]
    h = hashlib.sha256()
    for rel in sorted(paths):
        with open(os.path.join(root, rel), "rb") as fh:
            body = fh.read()
        h.update(rel.encode() + b"\0" + hashlib.sha256(body).hexdigest().encode() + b"\n")
    return h.hexdigest()


def load_dev(directory=BINANCE_DIR, pin=None, info=None):
    pin = pin or load_pin()
    if pin.start_epoch != EXPECTED_HOLDOUT_START or pin.symbol != "BTCUSDT":
        raise GuardError("holdout pin differs from the pre-registered one (start %r, symbol %r)" % (pin.start_epoch, pin.symbol))
    files = dev_files(directory)
    check_dev_files(files)
    bars = concat("BTCUSDT", [load_csv(p, "BTCUSDT") for p in files])
    if bars.ts[-1] >= pin.start_epoch:
        raise GuardError("a loaded timestamp is at or after the holdout start")
    if info is not None:
        info["loaded_rows"], info["loaded_last_ts"] = len(bars), bars.ts[-1]
    return bars.slice(0, len(bars) - EMBARGO_ROWS)


def _daily_close_meta(bars):
    d, c = stats.daily_last(bars.ts, bars.close)
    return d, c


def _read_lines(path):
    out = []
    if os.path.exists(path):
        with open(path) as fh:
            for line in fh:
                if line.strip():
                    out.append(json.loads(line))
    return out


def _state(path):
    """(meta, done, crashed) from a results file. A later run line supersedes an earlier crash for the same pair."""
    meta, done, crashed = None, set(), {}
    for r in _read_lines(path):
        t = r.get("type")
        if t == "meta":
            meta = r
        elif t == "run":
            done.add((r["strategy_id"], r["scenario"]))
            crashed.pop((r["strategy_id"], r["scenario"]), None)
        elif t == "crash":
            crashed[(r["strategy_id"], r["scenario"])] = r
    return meta, done, crashed


def execute(specs, scenarios, bars, ledger, out_path, split=SPLIT, prereg_hash="", log=print, retry_crashes=False,
            code_hash_value=None, pin_status=None, pin_sha=None, loaded_last_ts=None):
    """Run every (spec, scenario) not yet in out_path through the LEDGERED engine path.

    Crash policy: a failure inside the engine run (strategy bug) is ledgered as a counted crash line and recorded in
    out_path as type 'crash'. A failure AFTER the engine ledgered the run (daily-series post-processing) is recorded as a
    crash with ledgered=True and is never re-run (that would double-ledger). A recorded crash is skipped on resume unless
    retry_crashes, and even then only if it never reached the ledger. An existing run in the ledger with the same config
    hash and data hash that is missing from out_path (killed between ledger append and results write) is recorded as an
    orphan crash and not re-run."""
    if split in _NOT_TRIAL_SPLITS:                                  # a hidden non-trial run must be impossible from here
        raise GuardError("split %r is a non-trial split; Phase 3 runs are always trials" % split)
    chash = code_hash_value or code_hash()
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    meta, done, crashed = _state(out_path)
    if meta is not None:
        if meta.get("code_hash") != chash:
            raise GuardError("CODE HASH MISMATCH: results were produced by code %s, current code is %s. Resume refused; "
                             "pass --new-output PATH to start a separate results file." % (meta.get("code_hash"), chash))
        if meta.get("data_hash") != bars.data_hash():
            raise GuardError("DATA HASH MISMATCH against the stored results; resume refused")
    elif os.path.exists(out_path) and _read_lines(out_path):
        raise GuardError("results file has no meta line; refusing to append")
    ledgered = {}
    for e in (ledger.entries() if meta is not None else ()):        # orphan check applies to a RESUME only
        if e.get("event") == "run" and not e.get("crashed") and e.get("split") == split:
            ledgered[(e.get("config_hash"), e.get("data_hash"))] = e
    with open(out_path, "a") as out:
        if meta is None:
            d, c = _daily_close_meta(bars)
            out.write(json.dumps({"type": "meta", "prereg_sha256": prereg_hash, "data_hash": bars.data_hash(),
                                  "code_hash": chash, "pin_status": pin_status, "holdout_pin_sha256": pin_sha,
                                  "rows": len(bars), "first_ts": bars.ts[0], "last_ts": bars.ts[-1],
                                  "loaded_last_ts": loaded_last_ts, "started_utc": _now(),
                                  "btc_days": d, "btc_closes": c}) + "\n")
            out.flush()
            os.fsync(out.fileno())                          # the meta line must be on disk before the first ledgered run
        for spec in specs:
            allowed = registry.scenarios_for(spec)
            for sc in (allowed if scenarios is None else [x for x in scenarios if x in allowed]):
                key = (spec.strategy_id, sc)
                if key in done:
                    continue
                if key in crashed and not (retry_crashes and not crashed[key].get("ledgered")):
                    continue
                cfg = registry.run_config(spec, sc)
                ckey = _sha({"cfg": cfg.to_dict(), "params": spec.params, "id": spec.strategy_id})
                prior = ledgered.get((ckey, bars.data_hash()))
                if prior is not None:
                    _write_crash(out, spec, sc, ckey, "orphan: run already in the ledger but missing from the results file",
                                 prior["hash"], True)
                    log("ORPHAN %s %s: already ledgered, not re-run" % key)
                    continue
                strat = spec.factory()
                t0 = time.time()
                rec = None
                try:
                    res, metrics, rec = run(bars, strat, cfg, ledger, spec.strategy_id, spec.params, split=split)
                    days, eq = stats.daily_last(bars.ts, res.equity)
                    trades = [(t[4], t[7], t[2] * t[5]) for t in res.trades]      # entry_ts, exit_ts, qty * entry_price
                    line = json.dumps({
                        "type": "run", "strategy_id": spec.strategy_id, "family": spec.family, "scenario": sc,
                        "config_key": ckey, "params": spec.params, "trial_index": rec["trial_index"],
                        "ledger_hash": rec["hash"], "result_hash": rec["result_hash"], "n_trades": metrics["n_trades"],
                        "strategy_stats": getattr(strat, "stats", None), "campaigns": getattr(strat, "campaigns", None), "days": days, "equity": eq, "trades": trades})
                except Exception as e:                                           # a crash is a trial: record it, go on
                    if isinstance(e, AnchorError):
                        # 'line appended but re-anchoring failed' = the line IS in the ledger and the anchor is stale. Never
                        # retry the append: re-anchor once (write_anchor only), record the pair as ledgered-but-lost, then STOP the run (GuardError).
                        # Any other anchor error means tamper/mismatch: stop the whole run.
                        apath = getattr(ledger, "_auto_anchor", None)
                        if not str(e).startswith("line appended but re-anchoring failed") or not apath:
                            raise
                        ok, msg = write_anchor(ledger.path, apath, "scripts/phase3_run.py recovery (self-recorded)")
                        if not ok:
                            raise
                        last = ledger.entries()[-1]
                        _write_crash(out, spec, sc, ckey, "anchor stale after append, re-anchored: %s" % e,
                                     last["hash"], True)
                        log("ANCHOR RECOVERY %s %s: line present, re-anchored; STOPPING" % key)
                        raise GuardError("ANCHOR RECOVERY for %s %s: its ledger line is present and the anchor was re-written, but "
                                         "the result was lost and must NOT be re-run. Run stopped: the owner must decide before "
                                         "anything resumes." % key)
                    err = "%s: %s" % (type(e).__name__, str(e)[:200])
                    if rec is None:                                              # never reached the ledger: count it
                        ledger.append({"event": "run", "strategy_id": spec.strategy_id, "family": spec.family,
                                       "params": spec.params, "split": split, "crashed": True, "scenario": sc,
                                       "error": err, "config_hash": ckey,
                                       "trial_key": hashlib.sha256(("crash|%s|%s" % key).encode()).hexdigest(),
                                       "data_hash": bars.data_hash()})
                    _write_crash(out, spec, sc, ckey, err, rec["hash"] if rec else None, rec is not None)
                    log("CRASH %s %s: %s" % (spec.strategy_id, sc, traceback.format_exc(limit=3)))
                    continue
                out.write(line + "\n")
                out.flush()
                log("%s %s trades=%d net=%.4f %.1fs" % (spec.strategy_id, sc, metrics["n_trades"], metrics["return"],
                                                         time.time() - t0))
        out.write(json.dumps({"type": "end", "ended_utc": _now()}) + "\n")


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def _write_crash(out, spec, sc, ckey, err, ledger_hash, ledgered):
    out.write(json.dumps({"type": "crash", "strategy_id": spec.strategy_id, "family": spec.family, "scenario": sc,
                          "config_key": ckey, "error": err, "ledger_hash": ledger_hash, "ledgered": ledgered,
                          "utc": _now()}) + "\n")
    out.flush()


# ---------------------------------------------------------------- analysis
def _load_results(path):
    """(meta, runs, crashes, end): runs/crashes keyed by (strategy_id, scenario); a later run supersedes a crash."""
    meta, runs, crashes, end = None, {}, {}, None
    for r in _read_lines(path):
        t = r["type"]
        if t == "meta":
            meta = r
        elif t == "end":
            end = r
        elif t == "crash":
            k = (r["strategy_id"], r["scenario"])
            if k not in runs:
                crashes[k] = r
        else:
            k = (r["strategy_id"], r["scenario"])
            runs[k] = r
            crashes.pop(k, None)
    return meta, runs, crashes, end


def completeness(runs, crashes):
    expected = [(sp.strategy_id, sc) for sp in registry.all_trials() for sc in registry.scenarios_for(sp)]
    missing = [k for k in expected if k not in runs and k not in crashes]
    return {"expected": len(expected), "completed": len([k for k in expected if k in runs]),
            "crashed": len([k for k in expected if k in crashes]), "missing": len(missing),
            "missing_pairs": [list(k) for k in missing], "crashed_pairs": sorted([list(k) for k in crashes])}


def crosscheck_ledger(runs, ledger_path):
    """Every results line's ledger_hash/result_hash must equal a ledger run line (matched by hash)."""
    by_hash = {}
    for e in Ledger(ledger_path).entries():
        by_hash[e.get("hash")] = e
    bad = []
    for k, r in sorted(runs.items()):
        e = by_hash.get(r.get("ledger_hash"))
        if e is None:
            bad.append({"pair": list(k), "problem": "ledger_hash not in ledger"})
        elif e.get("result_hash") != r.get("result_hash") or e.get("strategy_id") != r.get("strategy_id"):
            bad.append({"pair": list(k), "problem": "result_hash/strategy_id differ from the ledger line"})
    return {"checked": len(runs), "mismatches": len(bad), "details": bad}


def _returns(run_rec, start_day=EVAL_START_DAY):
    d, r = stats.daily_returns(run_rec["days"], run_rec["equity"])
    keep = [(a, b) for a, b in zip(d, r) if a >= start_day]
    return [a for a, _ in keep], [b for _, b in keep]


def analyze(results_path=RESULTS, ledger_path=PROJECT_LEDGER, boot=2000, seed=20261015, start_day=EVAL_START_DAY, log=print):
    meta, runs, crashes, end = _load_results(results_path)
    ledger = Ledger(ledger_path)
    n_total = ledger.trial_count()
    n_distinct_configs = len({k[0] for k in runs})
    ids = sorted({k[0] for k in runs if k[1] == registry.primary_scenario(k[0])})
    series, daysets = {}, {}
    for sid in ids:
        daysets[sid], series[sid] = _returns(runs[(sid, registry.primary_scenario(sid))], start_day)
    var_sr = stats.mean_sd([stats.daily_sharpe(series[s]) for s in ids])[1] ** 2
    regimes = stats.regime_by_day(meta["btc_days"], meta["btc_closes"])
    bh = series.get("buyhold@base")
    out = {"banner": BANNER, "exposure_note": EXPOSURE_NOTE, "max_drawdown_note": MAX_DD_NOTE,
           "completeness": completeness(runs, crashes), "ledger_crosscheck": crosscheck_ledger(runs, ledger_path),
           "meta": {k: meta.get(k) for k in ("prereg_sha256", "data_hash", "code_hash", "pin_status", "holdout_pin_sha256",
                                              "rows", "first_ts", "last_ts", "loaded_last_ts", "started_utc")},
           "ended_utc": (end or {}).get("ended_utc"),
           "n_trials_ledger": n_total, "n_distinct_configs": n_distinct_configs, "var_sr_trials": var_sr,
           "eval_days": len(next(iter(series.values()))) if series else 0, "configs": {}, "pbo": {}}
    for sid in ids:
        x, days = series[sid], daysets[sid]
        rec = runs[(sid, registry.primary_scenario(sid))]
        folds = stats.yearly_returns(days, x)
        ci_lo, ci_hi, mean = stats.bootstrap_ci(x, 10, boot, seed)
        dd = stats.dsr(x, var_sr, n_total)
        dd57 = stats.dsr(x, var_sr, max(n_distinct_configs, 2))
        reg = stats.regime_summary(days, x, regimes)
        lab = stats.label_config(folds, mean, ci_lo, dd["dsr"], reg)
        eqs = {d: v for d, v in zip(rec["days"], rec["equity"])}
        expo = stats.exposure_per_day([tuple(t) for t in rec["trades"]], days)
        ex_g = [expo[d][0] / 86400.0 / eqs.get(d - 1, 1.0) for d in days if eqs.get(d - 1, 0) > 0]
        exposure = sum(ex_g) / len(ex_g) if ex_g else 0.0
        in_mkt = sum(v[1] for v in expo.values()) / (86400.0 * len(days)) if days else 0.0
        entry = {"label": lab["label"], "gates": lab["gates"], "positive_folds": lab["positive_folds"],
                 "fold_returns": folds, "mean_daily": mean, "ci95": [ci_lo, ci_hi], "dsr": dd, "dsr_n_distinct_configs": dd57["dsr"],
                 "regimes": reg, "avg_gross_exposure_approx": exposure, "time_in_market_approx": in_mkt, "n_trades": rec["n_trades"],
                 "total_return": _compound(x), "max_drawdown": stats.max_drawdown(_curve(x)),
                 "strategy_stats": rec.get("strategy_stats")}
        if rec.get("campaigns") is not None:
            entry["risk"] = campaign_report(rec["campaigns"], x, (rec.get("params") or {}).get("loss_limit"))
        if bh is not None and sid != "buyhold@base":
            diff = [a - exposure * b for a, b in zip(x, bh)]
            lo, hi, m = stats.bootstrap_ci(diff, 10, boot, seed)
            entry["vs_buyhold_return_diff"] = _compound(x) - _compound(bh)
            entry["vs_exposure_matched_daily_diff"] = {"mean": m, "ci95": [lo, hi]}
        entry["scenarios"] = {}
        for sc in registry.SCENARIOS:
            if (sid, sc) in runs:
                xs = _returns(runs[(sid, sc)], start_day)[1]
                entry["scenarios"][sc] = {"total_return": _compound(xs), "sharpe_ann": stats.daily_sharpe(xs) * 365 ** 0.5}
        out["configs"][sid] = entry
    for sid in ids:
        if sid.startswith("v1c@") and not sid.endswith("_ctl") and out["configs"][sid].get("risk"):
            out["configs"][sid]["risk"]["scaling_label"] = scaling_label(out["configs"][sid]["risk"])
    for sid in ids:                                           # scaling versus its matched no-scaling control (v2 section E)
        ctl = sid + "_ctl"
        if sid.startswith("v1c@") and ctl in series and len(series[ctl]) == len(series[sid]):
            diff = [a - b for a, b in zip(series[sid], series[ctl])]
            lo, hi, m = stats.bootstrap_ci(diff, 10, boot, seed)
            out["configs"][sid]["scaling_vs_control"] = {
                "control": ctl, "mean_daily_diff": m, "ci95": [lo, hi],
                "total_return_diff": _compound(series[sid]) - _compound(series[ctl]),
                "max_drawdown_diff": out["configs"][sid]["max_drawdown"] - out["configs"][ctl]["max_drawdown"],
                "label": scaling_label(out["configs"][sid].get("risk"))}
    groups = pbo_groups(ids)
    for g, members in groups.items():
        if len(members) >= 4:
            out["pbo"][g] = stats.cscv_pbo([series[s] for s in members], 16)
    return out


def pbo_groups(ids):
    """PBO groups (v2.1 change 4a): `benchmarks` is the 23 benchmarks only; v1a baseline and v1c are separate."""
    return {"v1a": [s for s in ids if s.startswith("v1a@")], "v1c": [s for s in ids if s.startswith("v1c@")],
            "reversal": [s for s in ids if s.startswith("reversal@")], "rsi2": [s for s in ids if s.startswith("rsi2@")],
            "benchmarks": [s for s in ids if not s.startswith(("v1a@", "v1c@"))], "all": list(ids)}


GATE_MIN_ADD_SHARE = 0.10


def scaling_label(risk):
    """v2.1 informativeness gate: under 10% of campaigns with an add = no evidence either way about scaling."""
    if not risk or risk["with_adds_share"] < GATE_MIN_ADD_SHARE:
        return "NOT INFORMATIVE ON SCALING"
    return "informative"


def campaign_report(campaigns, daily, loss_limit=None):
    """Risk report from the strategy's campaign records [open_ts, close_ts, legs, peak_leverage, mae_frac, pnl_frac, reason, tier]."""
    reasons = {}
    for c in campaigns:
        reasons[c[6]] = reasons.get(c[6], 0) + 1
    return {"campaigns": len(campaigns), "max_adverse_excursion": max((c[4] for c in campaigns), default=0.0),
            "worst_campaign_pnl": min((c[5] for c in campaigns), default=0.0),
            "worst_day": min(daily) if daily else 0.0, "peak_leverage": max((c[3] for c in campaigns), default=0.0),
            "loss_limit_hits": reasons.get("loss_limit", 0), "exits_by_reason": reasons,
            "with_adds": sum(1 for c in campaigns if c[2] > 1), "adds_total": sum(c[2] - 1 for c in campaigns),
            "with_adds_share": (sum(1 for c in campaigns if c[2] > 1) / len(campaigns)) if campaigns else 0.0,
            # overshoot of the loss limit: how far beyond -L the campaign actually lost (closed-bar exit fills at the next open)
            "loss_limit_overshoot_max": max([-c[5] - loss_limit for c in campaigns if c[6] == "loss_limit"], default=0.0)
            if loss_limit is not None else None}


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


# ---------------------------------------------------------------- CLI
def main(argv):
    cmd = argv[1] if len(argv) > 1 else "plan"
    specs = registry.all_trials()
    if cmd == "plan":
        print("configurations: %d (benchmarks %d, v1a baseline %d, v1c %d); ledgered runs: %d" % (
            len(specs), len(registry.benchmark_trials()), len(registry.v1a_baseline_trials()), len(registry.v1c_trials()),
            registry.expected_run_count()))
        for s in specs:
            print(s.strategy_id)
        return 0
    check_prereg(PREREG_V1, PREREG_V1_HASH)                 # the frozen v1 and v2 files must be untouched
    check_prereg(PREREG_V2, PREREG_V2_HASH)
    prereg_hash = check_prereg()
    if cmd == "run":
        if "--execute" not in argv:
            print("refusing: pass --execute to start the multi-hour development-view run")
            return 2
        pin_status, pin_sha = check_pin_files()
        pin = load_pin()
        if pin.status != "CONFIRMED" or pin.sha256 != pin_sha:
            raise GuardError("load_pin disagrees with the recorded pin (status %r)" % pin.status)
        out_path = RESULTS
        if "--new-output" in argv:
            out_path = os.path.abspath(argv[argv.index("--new-output") + 1])
            if os.path.exists(out_path):
                raise GuardError("--new-output path already exists: %s" % out_path)
        ledger = Ledger(PROJECT_LEDGER)
        if pin.holdout_id in ledger.unlocked_holdout_ids():
            raise GuardError("the holdout has an unlock line in the ledger; stage 1 must not run after an unlock")
        ok, msg = ledger.verify()
        if not ok:
            raise GuardError("ledger chain broken: %s" % msg)
        print("ledger check:", check_ledger_ready(ledger))
        info = {}
        bars = load_dev(pin=pin, info=info)
        print("development view: %d rows, last ts %d, data_hash %s" % (len(bars), bars.ts[-1], bars.data_hash()))
        print(BANNER)
        execute(specs, None, bars, ledger, out_path, prereg_hash=prereg_hash,
                retry_crashes="--retry-crashes" in argv, pin_status=pin_status, pin_sha=pin_sha,
                loaded_last_ts=info.get("loaded_last_ts"))
        return 0
    if cmd == "analyze":
        res = analyze()
        print(BANNER)
        cp = res["completeness"]
        print("completed %d / %d, crashed %d, missing %d; ledger cross-check mismatches: %d" % (
            cp["completed"], cp["expected"], cp["crashed"], cp["missing"], res["ledger_crosscheck"]["mismatches"]))
        os.makedirs(OUT_DIR, exist_ok=True)
        with open(os.path.join(OUT_DIR, "analysis.json"), "w") as fh:
            json.dump(res, fh, indent=1, sort_keys=True, default=str)
        for sid, c in res["configs"].items():
            print("%-36s %-22s folds+ %d  DSR %s  CI[%+.5f,%+.5f]" % (
                sid, c["label"], c["positive_folds"], "%.3f" % c["dsr"]["dsr"] if c["dsr"]["dsr"] is not None else "NA",
                c["ci95"][0], c["ci95"][1]))
        print("PBO:", {g: round(v["pbo"], 3) for g, v in res["pbo"].items()})
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv))
