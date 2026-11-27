"""Exploratory run path (M2): ONE strategy, ONE cost case, through the guarded, ledgered engine.

Lives outside src/backtester, src/strategies and scripts/phase3_run.py, so the Phase 3 code_hash stays valid. Nothing here
bypasses a guard: it reuses scripts/phase3_run.py's own guard functions (pin check, ledger/anchor check, dev-only file filter,
1,440-row embargo, holdout-unlock check) and calls src.backtester.run() with split "exploratory", which is a TRIAL split (counted,
never informational). The hypothesis is appended to the ledger BEFORE the run, so the rule precedes the result.

Public API:
    load_allowlist(paths)              verify the pinned allowlist, return it
    preview(req, paths)                validate and return what a run WOULD do plus a confirmation token; reads only
    run_exploratory(req, paths, token) execute after the token matches the current ledger head and trial count

`paths` is required (no default), so a test or caller must name the ledger it intends to touch. `real_paths()` is the project's.
"""
import fcntl
import hashlib
import importlib.util
import json
import math
import os
import re
import time
from dataclasses import dataclass

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src.backtester import Ledger, load_pin, run                                  # noqa: E402
from src.backtester.ledger import (AnchorError, INFORMATIONAL_SPLITS, PROJECT_ANCHOR, PROJECT_LEDGER,   # noqa: E402
                                   canon, is_informational, sha)
from src.strategies import registry, stats                                        # noqa: E402
from src.strategies.benchmarks import (BollingerReversion, BuyAndHold, DonchianBreakout, Rsi2Reversion,   # noqa: E402
                                       ShortReversal, TrendSma, VolTarget)
from src.strategies.v1a import DipBuyer                                           # noqa: E402
from src.explore.dan_strat2 import DanStrat2                                      # noqa: E402

SPLIT = "exploratory"
LABEL = "EXPLORATORY"
HYPOTHESIS_MIN, HYPOTHESIS_MAX = 12, 200
_REQ_KEYS = {"family", "params", "scenario", "hypothesis"}
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
assert SPLIT not in INFORMATIONAL_SPLITS           # an exploratory run must always be a counted trial

_spec = importlib.util.spec_from_file_location("phase3_run_guards", os.path.join(ROOT, "scripts", "phase3_run.py"))
P3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P3)                       # defines functions and constants only; main() is not called


_PATHLIKE = re.compile(r"(?:/[^\s'\"):;,]+)+")
LOCK_GRACE_S = 10.0


def safe_text(text, limit=300):
    """Plain text for the client: filesystem paths removed, length bounded."""
    return _PATHLIKE.sub("<path>", str(text))[:limit]


class RunRefused(Exception):
    """A guard or validation refused the request. The message is plain English; paths are always stripped."""

    def __init__(self, message=""):
        super().__init__(safe_text(message))


class RunBusy(RunRefused):
    """Another exploratory run holds the lock."""


@dataclass(frozen=True)
class Paths:
    ledger: str
    anchor: str
    holdout_json: str
    pin_hash: str
    binance_dir: str
    allowlist: str
    allowlist_hash: str
    results: str
    lock: str
    flock: str = ""          # cross-process ledger-write lock file; default: next to `lock`


def real_paths():
    return Paths(ledger=PROJECT_LEDGER, anchor=PROJECT_ANCHOR, holdout_json=P3.HOLDOUT_JSON, pin_hash=P3.HOLDOUT_PIN_HASH,
                 binance_dir=P3.BINANCE_DIR, allowlist=os.path.join(ROOT, "config", "allowlist.json"),
                 allowlist_hash=os.path.join(ROOT, "config", "allowlist.sha256.txt"),
                 results=os.path.join(ROOT, "data", "exploratory", "results.jsonl"),
                 lock=os.path.join(ROOT, "data", "exploratory", "run.lock"),
                 flock=os.path.join(ROOT, "data", "exploratory", "ledger.flock"))


# ---------------------------------------------------------------- allowlist
def _sha_file(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def load_allowlist(paths):
    """The allowlist, only if its sha256 equals the recorded one. Any edit blocks runs until the hash is re-recorded."""
    try:
        with open(paths.allowlist_hash) as fh:
            m = re.search(r"^sha256\s+([0-9a-f]{64})\s*$", fh.read(), re.M)
        actual = _sha_file(paths.allowlist)
        with open(paths.allowlist, "rb") as fh:
            data = json.loads(fh.read().decode("utf-8"))
    except (OSError, ValueError):
        raise RunRefused("the strategy allowlist or its hash record is missing or unreadable")
    if not m or m.group(1) != actual:
        raise RunRefused("the strategy allowlist does not match its recorded hash; it must be reviewed and re-recorded")
    fams = data.get("families") if isinstance(data, dict) else None
    if not isinstance(fams, dict) or not fams:
        raise RunRefused("the strategy allowlist is malformed")
    return data


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v)


def _check_param(name, v, rule):
    t = rule.get("type")
    if t == "int":
        if isinstance(v, bool) or not isinstance(v, int) or not (rule["min"] <= v <= rule["max"]):
            raise RunRefused("%s must be a whole number from %s to %s" % (name, rule["min"], rule["max"]))
        return v
    if t == "float":
        if not _num(v) or not (rule["min"] <= v <= rule["max"]):
            raise RunRefused("%s must be a number from %s to %s" % (name, rule["min"], rule["max"]))
        return float(v)
    if t == "enum":
        if not isinstance(v, str) or v not in rule["values"]:
            raise RunRefused("%s must be one of %s" % (name, ", ".join(rule["values"])))
        return v
    if t == "bool":
        if not isinstance(v, bool):
            raise RunRefused("%s must be true or false" % name)
        return v
    raise RunRefused("allowlist rule for %s has an unknown type" % name)


def _fmt(v):
    return repr(v) if isinstance(v, float) else str(v).lower() if isinstance(v, bool) else str(v)      # full precision: no collisions


def _build(family, p):
    if family == "buyhold":
        return BuyAndHold()
    if family == "sma":
        return TrendSma(p["n"])
    if family == "donchian":
        return DonchianBreakout(p["n"], p["m"])
    if family == "voltarget":
        return VolTarget(p["target"])
    if family == "rsi2":
        return Rsi2Reversion(p["entry"], p["time_stop_h"])
    if family == "bollinger":
        return BollingerReversion(p["time_stop_h"])
    if family == "reversal":
        return ShortReversal(p["lookback_h"], p["hold_h"])
    if family == "v1a":
        return DipBuyer(p["drop"], p["exit"], p["stop"], p["session"], p["ladder"], p["intraday"])
    if family == "dan2":
        drop = p["drop"] if p["entry"] == "E1" else None
        if p["entry"] == "E1" and not p["drop"] > 0:
            raise RunRefused("entry E1 needs a drop above 0")
        try:
            return DanStrat2(p["entry"], drop, p["prox"], p["buffer"], p["reach"], p["loss_limit"], p["regime"], p["session"],
                             p["macro"], p["blowoff"])
        except ValueError:
            raise RunRefused("those Dan Strat 2.0 settings are not valid together")
    raise RunRefused("no builder for family %r" % family)


def validate(req, allowlist):
    """(TrialSpec, scenario, hypothesis, clean_params) or RunRefused. Reads nothing but the already-verified allowlist."""
    if not isinstance(req, dict) or set(req) - _REQ_KEYS or not {"family", "params", "hypothesis"} <= set(req):
        raise RunRefused("the request must have exactly: family, params, hypothesis (and optionally scenario)")
    fam = req["family"]
    fams = allowlist["families"]
    if not isinstance(fam, str) or fam not in fams:
        raise RunRefused("that strategy family is not on the allowlist")
    rules = fams[fam]["params"]
    given = req["params"]
    if not isinstance(given, dict) or set(given) != set(rules):
        raise RunRefused("params must be exactly: %s" % (", ".join(sorted(rules)) or "(none)"))
    params = {k: _check_param(k, given[k], rules[k]) for k in rules}
    hyp = req["hypothesis"]
    if not isinstance(hyp, str):
        raise RunRefused("a one-line hypothesis is required")
    hyp = hyp.strip()
    if not (HYPOTHESIS_MIN <= len(hyp) <= HYPOTHESIS_MAX) or "\n" in hyp or "\r" in hyp or not hyp.isprintable():
        raise RunRefused("the hypothesis must be one printable line of %d to %d characters" % (HYPOTHESIS_MIN, HYPOTHESIS_MAX))
    label = "E_" + "_".join("%s%s" % (k, _fmt(params[k])) for k in sorted(params)) if params else "E_base"
    if not re.match(r"^[A-Za-z0-9_.\-]+$", label):
        raise RunRefused("could not build a safe strategy label")
    intraday = bool(fams[fam].get("intraday", params.get("intraday", False)))
    spec = registry.TrialSpec(fam, label, params, lambda: _build(fam, params), netting=bool(fams[fam].get("netting", False)),
                              intraday=intraday, leverage=float(fams[fam].get("leverage", registry.LEVERAGE)))
    scn = req.get("scenario") or registry.primary_scenario(spec.strategy_id if not intraday else spec.strategy_id + "_intraday")
    if not isinstance(scn, str) or scn not in registry.scenarios_for(spec):
        raise RunRefused("that cost case is not available for this strategy")
    return spec, scn, hyp, params


# ---------------------------------------------------------------- ledger-side checks (read only)
def _open_ledger(paths):
    led = Ledger(paths.ledger, create=False, anchor_path=paths.anchor, auto_anchor=paths.anchor)
    return led


def _ledger_state(paths):
    """(ledger, entries, head_hash, trial_count). Refuses on a broken chain or anchor mismatch."""
    from src.backtester.ledger import GENESIS, check_anchor
    try:
        led = _open_ledger(paths)
        ok, msg = led.verify()
        if not ok:
            raise RunRefused("the ledger chain is broken: %s" % msg)
        aok, amsg = check_anchor(paths.ledger, paths.anchor)
        if not aok:
            raise RunRefused("the ledger does not match its anchor: %s" % amsg)
        entries = led.entries()
    except (OSError, ValueError, KeyError):
        raise RunRefused("the ledger could not be read")
    if not entries:
        raise RunRefused("the ledger is empty; refusing to run")
    return led, entries, (entries[-1]["hash"] if entries else GENESIS), led.trial_count()


def _duplicate(entries, spec, cfg_dict):
    """A prior counted run of the same family, params and cost configuration (any id). Re-running it adds a trial and no information."""
    for e in entries:
        if (e.get("event") == "run" and not e.get("crashed") and not is_informational(e) and e.get("family") == spec.family
                and e.get("params") == spec.params and e.get("config") == cfg_dict):
            return e
    return None


def _token(req_clean, head, count, allow_sha):
    return hashlib.sha256(canon({"req": req_clean, "head": head, "count": count, "allow": allow_sha}).encode("ascii")).hexdigest()


def preview(req, paths):
    """What a run would do. Reads only (allowlist, ledger, anchor). The token binds the request to the ledger as it is NOW."""
    allow = load_allowlist(paths)
    spec, scn, hyp, params = validate(req, allow)
    led, entries, head, count = _ledger_state(paths)
    cfg_dict = registry.run_config(spec, scn).to_dict()
    dup = _duplicate(entries, spec, cfg_dict)
    if dup is not None:
        raise RunRefused("this exact strategy, settings and cost case already ran (trial %s); repeating it would add a trial and no information" % dup.get("trial_index"))
    clean = {"family": spec.family, "params": params, "scenario": scn, "hypothesis": hyp}
    return {"strategyId": spec.strategy_id, "family": spec.family, "params": params, "scenario": scn, "hypothesis": hyp,
            "label": LABEL, "split": SPLIT, "trialCountNow": count, "trialCountAfter": count + 1, "permanent": True,
            "ledgerHead": head, "token": _token(clean, head, count, _sha_file(paths.allowlist))}


# ---------------------------------------------------------------- run lock (one run at a time; no manual unlock)
class RunLock:
    """One exploratory run at a time. The PID file is written to a temp file and hard-linked into place, so it is never seen
    half-written. An empty or unparsable lock is treated as BUSY for LOCK_GRACE_S seconds, then as stale. There is no manual unlock."""

    def __init__(self, path):
        self.path, self.held = path, False

    @staticmethod
    def _alive(pid):
        if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
            return False                                          # pid 0 / -1 would signal whole process groups
        try:
            os.kill(pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except (OverflowError, ValueError, TypeError):
            return False                                          # absurd pid in a garbled lock file: treat as dead, never a 500

    @staticmethod
    def holder(path):
        """(pid or None, age_seconds). pid None means empty or unparsable."""
        try:
            age = max(0.0, time.time() - os.stat(path).st_mtime)
            with open(path) as fh:
                pid = int(json.load(fh).get("pid", 0))
            return (pid if pid > 0 else None), age
        except (OSError, ValueError, TypeError, AttributeError):
            try:
                return None, max(0.0, time.time() - os.stat(path).st_mtime)
            except OSError:
                return None, 0.0

    def _publish(self):
        tmp = "%s.%d.tmp" % (self.path, os.getpid())
        with open(tmp, "w") as fh:
            json.dump({"pid": os.getpid(), "started": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}, fh)
            fh.flush()
            os.fsync(fh.fileno())
        try:
            os.link(tmp, self.path)                              # atomic; fails if a lock exists
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        for attempt in (0, 1):
            try:
                self._publish()
            except FileExistsError:
                pid, age = self.holder(self.path)
                if pid is None and age < LOCK_GRACE_S:
                    raise RunBusy("another exploratory run is starting; wait a moment")
                if pid is not None and self._alive(pid):
                    raise RunBusy("another exploratory run is in progress; wait for it to finish")
                if attempt == 1:
                    raise RunBusy("could not take the run lock")
                try:
                    os.remove(self.path)                         # the holder died (or the file is stale garbage): automatic, not a user control
                except OSError:
                    pass
                continue
            self.held = True
            return self
        raise RunBusy("could not take the run lock")

    def __exit__(self, *exc):
        if self.held:
            pid, _ = self.holder(self.path)
            if pid == os.getpid():
                try:
                    os.remove(self.path)
                except OSError:
                    pass
            self.held = False
        return False


class LedgerWriteLock:
    """Exclusive flock on a dedicated file, held from before the ledger is opened for the run through the append and the result
    write. It serialises writers INSIDE this program. phase3_run.py does not take it: never run phase3_run.py --execute while
    page runs are enabled."""

    def __init__(self, paths):
        self.path = paths.flock or os.path.join(os.path.dirname(paths.lock), "ledger.flock")
        self.fd = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            os.close(fd)
            raise RunBusy("another process is writing to the ledger; wait for it to finish")
        self.fd = fd
        return self

    def __exit__(self, *exc):
        if self.fd is not None:
            try:
                fcntl.flock(self.fd, fcntl.LOCK_UN)
            finally:
                os.close(self.fd)
                self.fd = None
        return False


def writer_lock_busy(paths):
    """True if ANY process (a page run or the Phase 4 search) holds the exclusive ledger write lock. Probes without keeping the lock."""
    path = paths.flock or os.path.join(os.path.dirname(paths.lock), "ledger.flock")
    if not os.path.exists(path):
        return False
    try:
        fd = os.open(path, os.O_RDWR)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        fcntl.flock(fd, fcntl.LOCK_UN)
        return False
    finally:
        os.close(fd)


def lock_status(paths):
    """{"busy": bool, "writer": bool, "since": None} for the UI. Busy if a page run holds the run lock (an empty or garbled lock counts as busy
    during the grace period) OR any process holds the ledger write lock (e.g. the Phase 4 search). Reads only."""
    run_busy = False
    if os.path.exists(paths.lock):
        pid, age = RunLock.holder(paths.lock)
        run_busy = (pid is None and age < LOCK_GRACE_S) or (pid is not None and RunLock._alive(pid))
    writer = writer_lock_busy(paths)
    return {"busy": bool(run_busy or writer), "writer": bool(writer), "since": None}


# ---------------------------------------------------------------- the run
def _write_result(path, line):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "a") as fh:
        fh.write(json.dumps(line) + "\n")
        fh.flush()
        os.fsync(fh.fileno())


def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def run_exploratory(req, paths, token):
    """Execute one confirmed exploratory run. Every refusal is a RunRefused with a plain message."""
    pv = preview(req, paths)                                   # validates, checks chain and anchor, refuses duplicates
    if not isinstance(token, str) or not _HEX64.match(token) or token != pv["token"]:
        raise RunRefused("the confirmation is stale or does not match: the ledger or the request changed. Review and confirm again.")
    allow = load_allowlist(paths)
    spec, scn, hyp, params = validate(req, allow)
    with LedgerWriteLock(paths), RunLock(paths.lock):
        pv2 = preview(req, paths)                              # re-check under the lock
        if pv2["token"] != token:
            raise RunRefused("the ledger changed while waiting for the lock. Review and confirm again.")
        # holdout and data guards (the same functions the Phase 3 runner uses)
        try:
            pin_status, pin_sha = P3.check_pin_files(paths.holdout_json, paths.pin_hash)
            pin = load_pin(paths.holdout_json)
        except (P3.GuardError, OSError, ValueError) as e:
            raise RunRefused("holdout pin check failed: %s" % e)
        if pin.status != "CONFIRMED" or pin.sha256 != pin_sha:
            raise RunRefused("holdout pin is not confirmed or does not match its record")
        led, entries, head, count = _ledger_state(paths)
        if pin.holdout_id in led.unlocked_holdout_ids():
            raise RunRefused("the holdout has an unlock line in the ledger; exploration must not run after an unlock")
        try:
            P3.check_ledger_ready(led, paths.anchor)
            info = {}
            bars = P3.load_dev(paths.binance_dir, pin=pin, info=info)     # dev files by name, embargo, below holdout start
        except P3.GuardError as e:
            raise RunRefused("data guard refused: %s" % e)
        cfg = registry.run_config(spec, scn)
        # the rule precedes the result: record the hypothesis in the ledger first
        led.append({"event": "exploration_hypothesis", "label": LABEL, "split": SPLIT, "strategy_id": spec.strategy_id,
                    "family": spec.family, "params": params, "scenario": scn, "hypothesis": hyp, "data_hash": bars.data_hash()})
        started = _now()
        rec = None
        try:
            res, metrics, rec = run(bars, spec.factory(), cfg, led, spec.strategy_id, params, split=SPLIT)
            days, eq = stats.daily_last(bars.ts, res.equity)
            trades = [(t[4], t[7], t[2] * t[5]) for t in res.trades]
            line = {"type": "run", "label": LABEL, "hypothesis": hyp, "strategy_id": spec.strategy_id, "family": spec.family,
                    "scenario": scn, "split": SPLIT, "params": params, "trial_index": rec["trial_index"],
                    "ledger_hash": rec["hash"], "result_hash": rec["result_hash"], "config_key": rec["config_hash"],
                    "n_trades": metrics["n_trades"], "started_utc": started, "ended_utc": _now(),
                    "data_hash": bars.data_hash(), "days": days, "equity": eq, "trades": trades}
        except AnchorError as e:
            raise RunRefused("the ledger anchor needs attention (%s). The run may be recorded; do not retry until it is checked." % e)
        except Exception as e:                                  # a crash is still a trial: count it, never retry silently
            if rec is None:
                led.append({"event": "run", "strategy_id": spec.strategy_id, "family": spec.family, "params": params,
                            "split": SPLIT, "crashed": True, "scenario": scn, "error": "%s: %s" % (type(e).__name__, str(e)[:200]),
                            "config_hash": sha({"cfg": cfg.to_dict(), "params": params, "id": spec.strategy_id}),
                            "trial_key": hashlib.sha256(("crash|%s|%s" % (spec.strategy_id, scn)).encode()).hexdigest(),
                            "data_hash": bars.data_hash()})
            raise RunRefused("the run failed (%s) and was recorded as a counted trial" % type(e).__name__)
        try:
            _write_result(paths.results, line)
        except OSError:
            raise RunRefused("the run is in the ledger (trial %d) but its chart data could not be saved" % rec["trial_index"])
    return {"strategyId": spec.strategy_id, "trialIndex": rec["trial_index"], "trialCountAfter": led.trial_count(),
            "ledgerHash": rec["hash"], "label": LABEL,
            "metrics": {k: metrics.get(k) for k in ("return", "sharpe_daily_ann", "max_drawdown_pct", "n_trades")}}
