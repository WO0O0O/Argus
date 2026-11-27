"""M2 tests: the exploratory run path. EVERY test works on a COPY of the ledger, anchor, pin and allowlist in a scratch dir and on
synthetic development data. The real ledger is never opened for writing, and one test proves its bytes are unchanged."""
import ast
import calendar
import hashlib
import json
import os
import random
import shutil
import tempfile
import unittest
from unittest import mock

from src.backtester import Ledger
from src.backtester.ledger import PROJECT_ANCHOR, PROJECT_LEDGER, check_anchor
from src.explore import runner
from src.explore.runner import Paths, RunBusy, RunRefused

ROOT = runner.ROOT
REAL_LEDGER_SHA = hashlib.sha256(open(PROJECT_LEDGER, "rb").read()).hexdigest()
REAL_ANCHOR_SHA = hashlib.sha256(open(PROJECT_ANCHOR, "rb").read()).hexdigest()


BASELINE_LINES = 207                      # the Phase 3 ledger: 207 trials (the private informational replay row is not in the public ledger)


def copy_baseline_ledger(dst_ledger, dst_anchor):
    """Copy the first 207 lines of the project ledger (the state before Phase 4) and write a matching anchor. Keeps scratch tests independent of
    how many real runs the ledger has grown by since. The real files are only read."""
    from src.backtester.ledger import write_anchor
    with open(PROJECT_LEDGER) as fh:
        lines = [ln for ln in fh if ln.strip()][:BASELINE_LINES]
    with open(dst_ledger, "w") as fh:
        fh.writelines(lines)
    ok, msg = write_anchor(dst_ledger, dst_anchor)
    assert ok, msg


def sha_file(p):
    with open(p, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def write_months(directory, last_rows=3200, per_month=40, skip=None, extra_holdout=False):
    os.makedirs(directory, exist_ok=True)
    rnd = random.Random(7)
    price, y, m = 10000.0, 2018, 1
    while (y, m) <= (2025, 9):
        t0 = calendar.timegm((y, m, 1, 0, 0, 0))
        n = last_rows if (y, m) == (2025, 9) else per_month
        if (y, m) != skip:
            with open(os.path.join(directory, "BTCUSDT_1m_%04d-%02d.csv" % (y, m)), "w") as fh:
                fh.write("ts_utc_epoch,open,high,low,close,volume\n")
                for i in range(n):
                    o = price
                    price = max(100.0, price * (1 + rnd.uniform(-0.002, 0.002)))
                    fh.write("%d,%.2f,%.2f,%.2f,%.2f,1.0\n" % (t0 + 60 * i, o, max(o, price) * 1.0004, min(o, price) * 0.9996, price))
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    if extra_holdout:                                    # a holdout-month file must never be opened: garbage content proves it
        with open(os.path.join(directory, "BTCUSDT_1m_2025-10.csv"), "w") as fh:
            fh.write("THIS IS NOT CSV AND MUST NEVER BE READ\n")


class Scratch(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ledger = os.path.join(self.d, "trials.jsonl")
        self.anchor = os.path.join(self.d, "ledger_anchor.txt")
        self.hold = os.path.join(self.d, "holdout.json")
        self.pinh = os.path.join(self.d, "holdout_pin.sha256.txt")
        self.allow = os.path.join(self.d, "allowlist.json")
        self.allowh = os.path.join(self.d, "allowlist.sha256.txt")
        copy_baseline_ledger(self.ledger, self.anchor)
        shutil.copy(runner.P3.HOLDOUT_JSON, self.hold)
        shutil.copy(runner.P3.HOLDOUT_PIN_HASH, self.pinh)
        shutil.copy(os.path.join(ROOT, "config", "allowlist.json"), self.allow)
        shutil.copy(os.path.join(ROOT, "config", "allowlist.sha256.txt"), self.allowh)
        self.bin = os.path.join(self.d, "binance")
        write_months(self.bin)
        self.paths = Paths(self.ledger, self.anchor, self.hold, self.pinh, self.bin, self.allow, self.allowh,
                           os.path.join(self.d, "exploratory", "results.jsonl"), os.path.join(self.d, "exploratory", "run.lock"))

    def tearDown(self):
        shutil.rmtree(self.d)
        # the real files are never touched by any test in this module
        self.assertEqual(sha_file(PROJECT_LEDGER), REAL_LEDGER_SHA)
        self.assertEqual(sha_file(PROJECT_ANCHOR), REAL_ANCHOR_SHA)

    def req(self, **kw):
        r = {"family": "sma", "params": {"n": 20}, "hypothesis": "A 20-day trend filter should cut drawdowns on BTC."}
        r.update(kw)
        return r

    def go(self, req=None):
        req = req or self.req()
        return runner.run_exploratory(req, self.paths, runner.preview(req, self.paths)["token"])

    def lines(self):
        with open(self.ledger) as fh:
            return [json.loads(x) for x in fh if x.strip()]


class Allowlist(Scratch):
    def test_real_allowlist_hash_is_recorded_and_verifies(self):
        al = runner.load_allowlist(self.paths)
        self.assertIn("sma", al["families"])
        self.assertEqual(set(al["families"]), {"buyhold", "sma", "donchian", "voltarget", "rsi2", "bollinger", "reversal", "v1a", "dan2"})

    def test_edited_allowlist_is_refused_until_rerecorded(self):
        with open(self.allow, "a") as fh:
            fh.write(" ")
        with self.assertRaises(RunRefused) as c:
            runner.preview(self.req(), self.paths)
        self.assertIn("recorded hash", str(c.exception))

    def test_missing_files_refused(self):
        os.remove(self.allowh)
        with self.assertRaises(RunRefused):
            runner.preview(self.req(), self.paths)

    def test_every_family_has_a_builder_and_a_valid_default_request(self):
        al = runner.load_allowlist(self.paths)
        samples = {"buyhold": {}, "sma": {"n": 50}, "donchian": {"n": 20, "m": 10}, "voltarget": {"target": 0.3},
                   "rsi2": {"entry": 5, "time_stop_h": 24}, "bollinger": {"time_stop_h": 24}, "reversal": {"lookback_h": 2, "hold_h": 2},
                   "v1a": {"drop": 0.015, "exit": "sr1h", "stop": 0.02, "session": "all", "ladder": False, "intraday": False}}
        for fam, params in samples.items():
            spec, scn, hyp, clean = runner.validate({"family": fam, "params": params, "hypothesis": "x" * 20}, al)
            self.assertIsNotNone(spec.factory())
            self.assertIn(scn, ("S10F5", "S10F0"))


class Dan2(Scratch):
    P = {"entry": "E2", "drop": 0.0, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": 0.05, "regime": "RG1", "session": "on",
         "macro": True, "blowoff": True}

    def test_validates_as_intraday_with_the_intraday_primary_scenario(self):
        al = runner.load_allowlist(self.paths)
        spec, scn, hyp, params = runner.validate({"family": "dan2", "params": dict(self.P), "hypothesis": "Dip buys only when above the 100-day average."}, al)
        self.assertEqual(scn, "S10F0")
        self.assertTrue(spec.intraday)
        self.assertEqual(spec.leverage, 4.0)
        self.assertTrue(spec.strategy_id.startswith("dan2@E_"))
        self.assertIsNotNone(spec.factory())

    def test_leverage_matches_the_v1c_margin_setting_and_the_recorded_hash_verifies(self):
        from src.strategies import registry
        al = runner.load_allowlist(self.paths)                         # raises unless sha256(allowlist.json) equals the recorded hash
        self.assertEqual(al["families"]["dan2"]["leverage"], registry.V1C_LEVERAGE)
        self.assertIn("margin", al["families"]["dan2"]["leverage_note"])
        rec = open(os.path.join(ROOT, "config", "allowlist.sha256.txt")).read()
        self.assertIn(sha_file(os.path.join(ROOT, "config", "allowlist.json")), rec)

    def test_e1_needs_a_drop_and_bad_values_are_refused(self):
        al = runner.load_allowlist(self.paths)
        bad = dict(self.P, entry="E1", drop=0.0)
        spec = runner.validate({"family": "dan2", "params": bad, "hypothesis": "x" * 20}, al)[0]
        with self.assertRaises(RunRefused):
            spec.factory()
        for kw in ({"regime": "RG9"}, {"session": "x"}, {"macro": 1}, {"prox": 0.5}, {"loss_limit": 0.5}):
            with self.assertRaises(RunRefused):
                runner.validate({"family": "dan2", "params": dict(self.P, **kw), "hypothesis": "x" * 20}, al)

    def test_runs_through_the_guarded_path_on_the_copy_and_is_counted(self):
        n0 = Ledger(self.ledger, create=False).trial_count()
        self.go({"family": "dan2", "params": dict(self.P), "hypothesis": "Regime-gated Dan Strat should trade less and lose less."})
        led = Ledger(self.ledger, create=False)
        self.assertEqual(led.trial_count(), n0 + 1)
        last = self.lines()[-1]
        self.assertEqual((last["split"], last["family"]), ("exploratory", "dan2"))
        self.assertNotIn("informational", last)


class Validation(Scratch):
    def refuses(self, req, text=None):
        before = sha_file(self.ledger)
        with self.assertRaises(RunRefused) as c:
            runner.preview(req, self.paths)
        if text:
            self.assertIn(text, str(c.exception))
        self.assertEqual(sha_file(self.ledger), before)

    def test_bad_requests(self):
        self.refuses("sma")
        self.refuses(None)
        self.refuses({})
        self.refuses(self.req(extra=1), "exactly")
        self.refuses({"family": "sma", "params": {"n": 20}}, "exactly")
        self.refuses(self.req(family="rm -rf"), "allowlist")
        self.refuses(self.req(family=["sma"]), "allowlist")
        self.refuses(self.req(family="v1c"), "allowlist")

    def test_param_checks(self):
        for bad in ({"n": 19}, {"n": 301}, {"n": 20.5}, {"n": True}, {"n": "20"}, {"n": None}, {"n": float("nan")}, {}, {"n": 20, "x": 1}):
            self.refuses(self.req(params=bad))
        self.refuses(self.req(family="voltarget", params={"target": 5}))
        self.refuses(self.req(family="voltarget", params={"target": float("inf")}))
        self.refuses(self.req(family="v1a", params={"drop": 0.01, "exit": "evil", "stop": 0.02, "session": "all", "ladder": False, "intraday": False}))
        self.refuses(self.req(family="v1a", params={"drop": 0.01, "exit": "sr1h", "stop": 0.02, "session": "all", "ladder": 1, "intraday": False}))

    def test_hypothesis_rules(self):
        for bad in ("", "short", "x" * 201, "line one\nline two is here", "tab\tcharacter in the middle of it", None, 5, ["a"]):
            self.refuses(self.req(hypothesis=bad), "hypothesis")

    def test_scenario_must_be_allowed(self):
        self.refuses(self.req(scenario="S5F0"), "cost case")         # intraday-only scenario for an overnight family
        self.refuses(self.req(scenario="../../x"), "cost case")
        self.refuses(self.req(scenario=5), "cost case")
        self.assertEqual(runner.preview(self.req(scenario="S5F5"), self.paths)["scenario"], "S5F5")

    def test_preview_is_read_only_and_reports_trial_counts(self):
        before = (sha_file(self.ledger), sha_file(self.anchor))
        pv = runner.preview(self.req(), self.paths)
        self.assertEqual((sha_file(self.ledger), sha_file(self.anchor)), before)
        led = Ledger(self.ledger, create=False)
        self.assertEqual(pv["trialCountNow"], led.trial_count())
        self.assertEqual(pv["trialCountAfter"], led.trial_count() + 1)
        self.assertTrue(pv["permanent"])
        self.assertEqual(pv["label"], "EXPLORATORY")
        self.assertEqual(pv["split"], "exploratory")
        self.assertRegex(pv["token"], r"^[0-9a-f]{64}$")
        self.assertTrue(pv["strategyId"].startswith("sma@E_"))

    def test_already_registered_configuration_is_refused_as_duplicate(self):
        self.refuses(self.req(params={"n": 50}), "already ran")            # sma@N50 S10F5 is in the Phase 3 ledger
        self.refuses(self.req(family="buyhold", params={}), "already ran")
        self.refuses(self.req(family="rsi2", params={"entry": 5, "time_stop_h": 24}), "already ran")

    def test_broken_ledger_or_anchor_refused(self):
        with open(self.anchor) as fh:
            txt = fh.read()
        with open(self.anchor, "w") as fh:
            fh.write(txt.replace("count  ", "count  9"))
        self.refuses(self.req(), "anchor")


class EndToEnd(Scratch):
    def test_run_appends_hypothesis_then_one_counted_exploratory_run(self):
        n0, c0 = len(self.lines()), Ledger(self.ledger, create=False).counts()
        out = self.go()
        ls = self.lines()
        self.assertEqual(len(ls), n0 + 2)
        hyp, run = ls[-2], ls[-1]
        self.assertEqual(hyp["event"], "exploration_hypothesis")
        self.assertEqual(hyp["label"], "EXPLORATORY")
        self.assertIn("20-day trend filter", hyp["hypothesis"])
        self.assertEqual(run["event"], "run")
        self.assertEqual(run["split"], "exploratory")
        self.assertNotIn("informational", run)                              # never informational
        self.assertEqual(run["strategy_id"], hyp["strategy_id"])
        self.assertLess(hyp["idx"], run["idx"])                             # the rule is on the ledger before the result
        c1 = Ledger(self.ledger, create=False).counts()
        self.assertEqual(c1["trial_count"], c0["trial_count"] + 1)
        self.assertEqual(c1["informational_count"], c0["informational_count"])
        self.assertEqual(out["trialCountAfter"], c0["trial_count"] + 1)
        self.assertEqual(out["label"], "EXPLORATORY")
        ok, msg = check_anchor(self.ledger, self.anchor)
        self.assertTrue(ok, msg)
        self.assertTrue(Ledger(self.ledger, create=False).verify()[0])

    def test_result_line_has_series_and_hypothesis(self):
        self.go()
        with open(self.paths.results) as fh:
            rows = [json.loads(x) for x in fh]
        self.assertEqual(len(rows), 1)
        r = rows[0]
        self.assertEqual((r["type"], r["label"], r["split"]), ("run", "EXPLORATORY", "exploratory"))
        self.assertTrue(r["days"] and len(r["days"]) == len(r["equity"]))
        self.assertEqual(r["ledger_hash"], self.lines()[-1]["hash"])
        self.assertIn("hypothesis", r)

    def test_same_request_cannot_run_twice_and_lock_is_released(self):
        req = self.req()
        self.go(req)
        self.assertFalse(os.path.exists(self.paths.lock))
        with self.assertRaises(RunRefused) as c:
            runner.preview(req, self.paths)
        self.assertIn("already ran", str(c.exception))

    def test_stale_or_wrong_token_refused_and_ledger_unchanged(self):
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        before = sha_file(self.ledger)
        for bad in (None, "", "x", "0" * 64, tok[:-1] + ("0" if tok[-1] != "0" else "1"), 5):
            with self.assertRaises(RunRefused):
                runner.run_exploratory(req, self.paths, bad)
        # a token for a different request does not work either
        other = runner.preview(self.req(params={"n": 30}), self.paths)["token"]
        with self.assertRaises(RunRefused):
            runner.run_exploratory(req, self.paths, other)
        self.assertEqual(sha_file(self.ledger), before)
        # and a token goes stale when the ledger moves on
        self.go(self.req(params={"n": 40}))
        with self.assertRaises(RunRefused) as c:
            runner.run_exploratory(req, self.paths, tok)
        self.assertIn("stale", str(c.exception))

    def test_two_runs_increment_trials_and_keep_chain_valid(self):
        self.go(self.req(params={"n": 21}))
        self.go(self.req(params={"n": 22}))
        led = Ledger(self.ledger, create=False)
        self.assertEqual(led.counts()["trial_count"], 209)
        self.assertTrue(led.verify()[0])
        self.assertTrue(check_anchor(self.ledger, self.anchor)[0])

    def test_crash_is_recorded_as_a_counted_trial(self):
        class Boom:
            def on_bar(self, view, ctx):
                raise ValueError("boom")
        c0 = Ledger(self.ledger, create=False).trial_count()
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        with mock.patch.object(runner, "_build", return_value=Boom()):
            with self.assertRaises(RunRefused) as c:
                runner.run_exploratory(req, self.paths, tok)
        self.assertIn("counted trial", str(c.exception))
        led = Ledger(self.ledger, create=False)
        self.assertEqual(led.trial_count(), c0 + 1)
        last = self.lines()[-1]
        self.assertTrue(last.get("crashed"))
        self.assertEqual(last["split"], "exploratory")
        self.assertFalse(os.path.exists(self.paths.lock))
        self.assertFalse(os.path.exists(self.paths.results))


class Guards(Scratch):
    def test_lock_held_by_a_live_process_blocks(self):
        os.makedirs(os.path.dirname(self.paths.lock))
        with open(self.paths.lock, "w") as fh:
            json.dump({"pid": os.getpid(), "started": "now"}, fh)
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        before = sha_file(self.ledger)
        with self.assertRaises(RunBusy):
            runner.run_exploratory(req, self.paths, tok)
        self.assertEqual(sha_file(self.ledger), before)
        self.assertTrue(runner.lock_status(self.paths)["busy"])
        self.assertTrue(os.path.exists(self.paths.lock))                    # a live lock is never removed

    def test_stale_lock_from_a_dead_process_is_cleared_automatically(self):
        os.makedirs(os.path.dirname(self.paths.lock))
        with open(self.paths.lock, "w") as fh:
            json.dump({"pid": 2 ** 22 + 12345, "started": "then"}, fh)
        self.assertFalse(runner.lock_status(self.paths)["busy"])
        self.go()
        self.assertFalse(os.path.exists(self.paths.lock))

    def _lock_with(self, text, age_s):
        os.makedirs(os.path.dirname(self.paths.lock), exist_ok=True)
        with open(self.paths.lock, "w") as fh:
            fh.write(text)
        old = os.stat(self.paths.lock).st_mtime - age_s
        os.utime(self.paths.lock, (old, old))

    def test_fresh_empty_or_garbled_lock_is_busy_not_stale(self):
        for text in ("", "not json", "[]", '{"pid": "x"}'):
            self._lock_with(text, 0)
            req = self.req()
            tok = runner.preview(req, self.paths)["token"]
            n = len(self.lines())
            with self.assertRaises(RunBusy, msg=repr(text)):
                runner.run_exploratory(req, self.paths, tok)
            self.assertEqual(len(self.lines()), n)
            self.assertTrue(runner.lock_status(self.paths)["busy"])
            os.remove(self.paths.lock)

    def test_old_empty_or_garbled_lock_is_cleared_after_the_grace_period(self):
        for text in ("", "not json"):
            self._lock_with(text, runner.LOCK_GRACE_S + 5)
            self.assertFalse(runner.lock_status(self.paths)["busy"])
        self.go()
        self.assertFalse(os.path.exists(self.paths.lock))

    def test_lock_is_published_atomically_and_leaves_no_temp_files(self):
        with runner.RunLock(self.paths.lock):
            with open(self.paths.lock) as fh:
                self.assertEqual(json.load(fh)["pid"], os.getpid())
        self.go()
        leftovers = [n for n in os.listdir(os.path.dirname(self.paths.lock)) if n.endswith(".tmp") or n == "run.lock"]
        self.assertEqual(leftovers, [])

    def test_exclusive_flock_refuses_a_second_writer_and_leaves_ledger_unchanged(self):
        import fcntl
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        n = len(self.lines())
        os.makedirs(os.path.dirname(self.paths.lock), exist_ok=True)
        fd = os.open(os.path.join(os.path.dirname(self.paths.lock), "ledger.flock"), os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            with self.assertRaises(RunBusy) as c:
                runner.run_exploratory(req, self.paths, tok)
            self.assertIn("writing to the ledger", str(c.exception))
            self.assertEqual(len(self.lines()), n)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        runner.run_exploratory(req, self.paths, tok)                # once released the same confirmed request runs
        self.assertEqual(len(self.lines()), n + 2)

    def test_flock_held_by_another_process_blocks_the_run(self):
        import subprocess
        import sys
        import time
        os.makedirs(os.path.dirname(self.paths.lock), exist_ok=True)
        fpath = os.path.join(os.path.dirname(self.paths.lock), "ledger.flock")
        code = ("import fcntl,os,sys,time\nfd=os.open(sys.argv[1],os.O_RDWR|os.O_CREAT)\nfcntl.flock(fd,fcntl.LOCK_EX)\n"
                "print('held',flush=True)\ntime.sleep(6)\n")
        p = subprocess.Popen([sys.executable, "-I", "-c", code, fpath], stdout=subprocess.PIPE, text=True)
        try:
            self.assertEqual(p.stdout.readline().strip(), "held")
            req = self.req()
            tok = runner.preview(req, self.paths)["token"]
            n = len(self.lines())
            with self.assertRaises(RunBusy):
                runner.run_exploratory(req, self.paths, tok)
            self.assertEqual(len(self.lines()), n)
        finally:
            p.kill()
            p.wait()
        time.sleep(0.2)
        self.go()

    def test_ui_lock_status_shows_any_ledger_writer_not_only_the_run_lock(self):
        import fcntl
        self.assertFalse(runner.lock_status(self.paths)["busy"])
        os.makedirs(os.path.dirname(self.paths.lock), exist_ok=True)
        fd = os.open(os.path.join(os.path.dirname(self.paths.lock), "ledger.flock"), os.O_RDWR | os.O_CREAT)
        fcntl.flock(fd, fcntl.LOCK_EX)                              # e.g. the Phase 4 search holds the write lock
        try:
            st = runner.lock_status(self.paths)
            self.assertTrue(st["busy"] and st["writer"])
            self.assertTrue(runner.writer_lock_busy(self.paths))
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self.assertFalse(runner.lock_status(self.paths)["busy"])       # the probe itself did not keep the lock
        self.assertFalse(runner.writer_lock_busy(self.paths))
        self.go()                                                    # and a run can still take it afterwards

    def test_no_filesystem_path_reaches_the_client_text(self):
        os.remove(self.hold)                                         # the pin check will fail with an OSError naming a path
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        with self.assertRaises(RunRefused) as c:
            runner.run_exploratory(req, self.paths, tok)
        msg = str(c.exception)
        self.assertNotIn(self.d, msg)
        self.assertNotIn("/var", msg)
        self.assertNotIn("/Users", msg)
        self.assertEqual(runner.safe_text("x /Users/a/b.py and '/tmp/z' end"), "x <path> and '<path>' end")
        self.assertNotIn("/", runner.safe_text(RunRefused("failed at /private/var/x/y.txt: nope")))

    def test_close_float_params_get_distinct_ids(self):
        al = runner.load_allowlist(self.paths)
        a = runner.validate({"family": "voltarget", "params": {"target": 0.30000001}, "hypothesis": "x" * 20}, al)[0]
        b = runner.validate({"family": "voltarget", "params": {"target": 0.30000002}, "hypothesis": "x" * 20}, al)[0]
        c = runner.validate({"family": "voltarget", "params": {"target": 0.3}, "hypothesis": "x" * 20}, al)[0]
        self.assertEqual(len({a.strategy_id, b.strategy_id, c.strategy_id}), 3)
        self.assertEqual(c.strategy_id, "voltarget@E_target0.3")

    def test_exporter_and_status_accept_exploration_lines(self):
        from src.export import ledger_status as ts
        before = ts.build_status(self.ledger, self.anchor, self.hold, self.pinh)
        self.go()
        after = ts.build_status(self.ledger, self.anchor, self.hold, self.pinh)
        self.assertEqual(after["state"], "OK")
        self.assertEqual(after["trials"]["count"], before["trials"]["count"] + 1)
        self.assertEqual(after["trials"]["informational"], before["trials"]["informational"])
        self.assertEqual(after["ledger"]["lineCount"], before["ledger"]["lineCount"] + 2)       # hypothesis line + run line
        self.assertTrue(after["ledger"]["anchorMatch"])
        self.assertEqual(after["runsSummary"]["total"], before["runsSummary"]["total"] + 1)    # hypothesis line is not a run
        self.assertEqual(after["runs"][-1]["split"], "exploratory")
        self.assertFalse(after["runs"][-1]["informational"])
        self.assertEqual(ts.render(after).count('"schemaVersion"'), 1)

    def test_pin_not_confirmed_or_edited_is_refused(self):
        with open(self.hold) as fh:
            d = json.load(fh)
        d["status"] = "PROPOSED"
        with open(self.hold, "w") as fh:
            json.dump(d, fh)
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        before = sha_file(self.ledger)
        with self.assertRaises(RunRefused) as c:
            runner.run_exploratory(req, self.paths, tok)
        self.assertIn("holdout pin", str(c.exception))
        self.assertEqual(sha_file(self.ledger), before)

    def test_unlocked_holdout_stops_exploration(self):
        led = Ledger(self.ledger, create=False, auto_anchor=self.anchor)
        pin = runner.load_pin(self.hold)
        led.append({"event": "holdout_unlock", "holdout_id": pin.holdout_id})
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        n = len(self.lines())
        with self.assertRaises(RunRefused) as c:
            runner.run_exploratory(req, self.paths, tok)
        self.assertIn("unlock", str(c.exception))
        self.assertEqual(len(self.lines()), n)

    def test_missing_month_file_is_refused_before_any_ledger_write(self):
        shutil.rmtree(self.bin)
        write_months(self.bin, skip=(2021, 6))
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        n = len(self.lines())
        with self.assertRaises(RunRefused) as c:
            runner.run_exploratory(req, self.paths, tok)
        self.assertIn("data guard", str(c.exception))
        self.assertEqual(len(self.lines()), n)                              # no hypothesis line either

    def test_holdout_month_file_is_never_opened(self):
        shutil.rmtree(self.bin)
        write_months(self.bin, extra_holdout=True)
        out = self.go()                                                     # would raise on the garbage file if it were read
        self.assertEqual(out["label"], "EXPLORATORY")

    def test_data_ending_at_or_after_holdout_start_is_refused(self):
        # a dev file whose timestamps run into the holdout window (name says 2025-09 but content is October)
        path = os.path.join(self.bin, "BTCUSDT_1m_2025-09.csv")
        with open(path, "w") as fh:
            fh.write("ts_utc_epoch,open,high,low,close,volume\n")
            for i in range(3000):
                t = 1759276800 - 600 * 60 + 60 * i                         # crosses 2025-10-01T00:00:00Z
                fh.write("%d,100,101,99,100,1\n" % t)
        req = self.req()
        tok = runner.preview(req, self.paths)["token"]
        with self.assertRaises(RunRefused):
            runner.run_exploratory(req, self.paths, tok)


class LockPidRobustness(unittest.TestCase):
    def test_absurd_pids_are_not_alive_and_do_not_raise(self):
        for pid in (10 ** 30, -1, 2 ** 70, "x", None):
            self.assertFalse(runner.RunLock._alive(pid), pid)


class StaticChecks(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(runner.__file__) as fh:
            cls.src = fh.read()
        cls.tree = ast.parse(cls.src)

    def test_never_passes_informational_or_uses_an_informational_split(self):
        for node in ast.walk(self.tree):
            if isinstance(node, ast.keyword):
                self.assertNotEqual(node.arg, "informational")
        self.assertEqual(runner.SPLIT, "exploratory")
        self.assertNotIn(runner.SPLIT, runner.INFORMATIONAL_SPLITS)
        for bad in ("replay_informational",):
            self.assertNotIn(bad, self.src)

    def test_no_holdout_accessors_and_no_risk_or_broker_imports(self):
        names = {n.id for n in ast.walk(self.tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(self.tree) if isinstance(n, ast.Attribute)}
        for bad in ("unlock", "pinned_dataset", "Dataset", "HoldoutPin", "write_anchor", "holdout", "mt5_client", "telegram_bot"):
            self.assertNotIn(bad, names, bad)
        imports = [n for n in ast.walk(self.tree) if isinstance(n, (ast.Import, ast.ImportFrom))]
        for n in imports:
            mod = getattr(n, "module", None) or ""
            self.assertNotIn("risk", mod)
            self.assertNotIn("execution", mod)
            self.assertNotIn("socket", mod)
            self.assertNotIn("urllib", mod)
            self.assertNotIn("subprocess", mod)

    def test_runner_is_outside_the_phase3_code_hash_inputs(self):
        self.assertTrue(os.path.realpath(runner.__file__).startswith(os.path.join(ROOT, "src", "explore")))
        with open(os.path.join(ROOT, "scripts", "phase3_run.py")) as fh:
            body = fh.read()
        self.assertIn('for sub in ("src/backtester", "src/strategies")', body)     # code_hash covers only these two directories
        self.assertNotIn("src/explore", body)

    def test_allowlist_has_no_risk_or_execution_entries_and_sane_ranges(self):
        with open(os.path.join(ROOT, "config", "allowlist.json")) as fh:
            al = json.load(fh)
        for fam, d in al["families"].items():
            self.assertLessEqual(float(d["leverage"]), 4.0, fam)
            for k, r in d["params"].items():
                if r["type"] in ("int", "float"):
                    self.assertLess(r["min"], r["max"], (fam, k))
                    self.assertGreaterEqual(r["min"], 0, (fam, k))
        self.assertNotIn("risk", json.dumps(al).lower().replace("risk_", "").replace("not a risk", ""))


if __name__ == "__main__":
    unittest.main()
