"""Phase 4 search script: plan integrity, caps, guards and a scratch-ledger smoke run. NEVER calls main(... --execute) (that would be a real run)."""
import ast
import hashlib
import importlib.util
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

from src.backtester import Ledger
from src.backtester.ledger import PROJECT_ANCHOR, PROJECT_LEDGER
from tests.strategies.helpers import walk_with_drops

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location("phase4_search", os.path.join(ROOT, "scripts", "phase4_search.py"))
S4 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S4)
REAL_LEDGER = hashlib.sha256(open(PROJECT_LEDGER, "rb").read()).hexdigest()


class Plan(unittest.TestCase):
    def test_exactly_the_cap_unique_ids_and_family_counts(self):
        items = S4.build_specs()
        ids = [s.strategy_id for s, _ in items]
        self.assertEqual(len(items), S4.CAP)
        self.assertEqual(len(set(ids)), len(ids))
        fam = {}
        for s, _ in items:
            fam[s.family] = fam.get(s.family, 0) + 1
        self.assertEqual(fam, {"gdan2": 24, "gv1a": 24, "grsi2": 12, "grev": 24, "gmom": 36, "gbol": 6})
        for rg in ("none", "RG1", "RG2", "RG3", "RG4", "RG5"):
            self.assertEqual(sum(1 for s, _ in items if s.params["regime"] == rg), 21)

    def test_plan_and_config_hashes_match_the_recorded_files(self):
        self.assertEqual(len(S4.check_plan()), 64)

    def test_edited_plan_or_changed_config_list_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "plan.md")
            shutil.copy(S4.PLAN, p)
            with open(p, "a") as fh:
                fh.write("\nextra line\n")
            with mock.patch.object(S4, "PLAN", p):
                with self.assertRaises(SystemExit):
                    S4.check_plan()
        with mock.patch.object(S4, "configs_sha", return_value="0" * 64):
            with self.assertRaises(SystemExit):
                S4.check_plan()

    def test_every_config_is_a_counted_trial_with_one_day_max_holding(self):
        self.assertNotIn(S4.SPLIT, S4.INFORMATIONAL_SPLITS)
        for s, scn in S4.build_specs():
            self.assertIn(scn, ("S10F0", "S10F5"))
            self.assertIn(scn, __import__("src.strategies.registry", fromlist=["x"]).scenarios_for(s))
            for key in ("time_stop_h", "hold_h"):
                if key in s.params:
                    self.assertLessEqual(s.params[key], 24, s.strategy_id)
            self.assertIsNotNone(s.factory())

    def test_run_without_execute_refuses_and_touches_nothing(self):
        self.assertEqual(S4.main(["x", "run"]), 2)
        self.assertEqual(hashlib.sha256(open(PROJECT_LEDGER, "rb").read()).hexdigest(), REAL_LEDGER)

    def test_source_has_no_informational_unlock_or_risk_references(self):
        src = open(S4.__file__).read()
        tree = ast.parse(src)
        for n in ast.walk(tree):
            if isinstance(n, ast.keyword):
                self.assertNotEqual(n.arg, "informational")
        for bad in ("src.risk", "pinned_dataset", "holdout_unlock", "mt5", "telegram"):
            self.assertNotIn(bad, src)

    def test_plan_doc_states_the_cap_the_split_and_the_null_rule(self):
        txt = open(S4.PLAN).read()
        for needle in ("126 configurations", "phase4_search", "never informational", "honest null", "TOTAL", "never read, unlocked or touched"):
            self.assertIn(needle, txt)


class ScratchSmoke(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.led = os.path.join(self.d, "trials.jsonl")
        self.anchor = os.path.join(self.d, "anchor.txt")
        from tests.explore.test_runner import copy_baseline_ledger
        copy_baseline_ledger(self.led, self.anchor)

    def tearDown(self):
        shutil.rmtree(self.d)
        self.assertEqual(hashlib.sha256(open(PROJECT_LEDGER, "rb").read()).hexdigest(), REAL_LEDGER)

    def test_execute_on_a_ledger_copy_counts_every_run_never_informational_and_resumes(self):
        items = S4.build_specs()
        pick = [s for s, sc in items if sc == "S10F5" and s.family in ("grev", "gmom")][:4]
        bars = walk_with_drops(60000, seed=5, drops=(10000, 30000, 50000), vol=0.0006, drop_pct=0.02)
        led = Ledger(self.led, create=False, anchor_path=self.anchor, auto_anchor=self.anchor)
        n0 = led.trial_count()
        out = os.path.join(self.d, "results.jsonl")
        S4.P3.execute(pick, ["S10F5"], bars, led, out, split=S4.SPLIT, prereg_hash="x" * 64, code_hash_value="c" * 64,
                      pin_status="CONFIRMED", pin_sha="p" * 64, loaded_last_ts=0, log=lambda *a: None)
        led2 = Ledger(self.led, create=False)
        self.assertEqual(led2.trial_count(), n0 + 4)
        self.assertEqual(led2.informational_count(), 0)                        # the one private informational replay row is not part of the public ledger
        runs = [e for e in led2.entries() if e.get("split") == S4.SPLIT]
        self.assertEqual(len(runs), 4)
        self.assertTrue(all("informational" not in e for e in runs))
        S4.P3.execute(pick, ["S10F5"], bars, led, out, split=S4.SPLIT, prereg_hash="x" * 64, code_hash_value="c" * 64,
                      pin_status="CONFIRMED", pin_sha="p" * 64, loaded_last_ts=0, log=lambda *a: None)
        self.assertEqual(Ledger(self.led, create=False).trial_count(), n0 + 4)   # resume: nothing re-run
        self.assertTrue(Ledger(self.led, create=False).verify()[0])

    def test_changed_code_hash_refuses_resume(self):
        items = S4.build_specs()
        pick = [s for s, sc in items if sc == "S10F5"][:1]
        bars = walk_with_drops(5000, seed=6, drops=(2000,), vol=0.0006, drop_pct=0.02)
        led = Ledger(self.led, create=False, anchor_path=self.anchor, auto_anchor=self.anchor)
        out = os.path.join(self.d, "r.jsonl")
        S4.P3.execute(pick, ["S10F5"], bars, led, out, split=S4.SPLIT, prereg_hash="x" * 64, code_hash_value="a" * 64,
                      pin_status="CONFIRMED", pin_sha="p" * 64, loaded_last_ts=0, log=lambda *a: None)
        with self.assertRaises(SystemExit):
            S4.P3.execute(pick, ["S10F5"], bars, led, out, split=S4.SPLIT, prereg_hash="x" * 64, code_hash_value="b" * 64,
                          pin_status="CONFIRMED", pin_sha="p" * 64, loaded_last_ts=0, log=lambda *a: None)

    def test_loyo_stability_flags_a_one_year_result(self):
        days = [17897 + i for i in range(7 * 365)]
        flat = [0.0] * len(days)
        one_year = [0.01 if S4._year(d) == 2021 else -0.0001 for d in days]
        self.assertLess(S4._loyo_min(days, one_year), 0.0)                      # dropping 2021 leaves a loser
        steady = [0.001] * len(days)
        self.assertGreater(S4._loyo_min(days, steady), 0.0)
        self.assertEqual(S4._loyo_min(days, flat), 0.0)


class DecisionRules(unittest.TestCase):
    def test_candidate_needs_the_label_and_a_positive_leave_one_year_out_minimum(self):
        self.assertTrue(S4.is_candidate("CANDIDATE", 1e-4))
        self.assertTrue(S4.is_candidate("CANDIDATE (regime-limited: bear, bull)", 1e-4))
        self.assertFalse(S4.is_candidate("CANDIDATE", -1e-5))
        self.assertFalse(S4.is_candidate("CANDIDATE", 0.0))
        self.assertFalse(S4.is_candidate("CANDIDATE", None))
        self.assertFalse(S4.is_candidate("INCONCLUSIVE", 1.0))
        self.assertFalse(S4.is_candidate("NULL", 1.0))

    def fabricate(self, d, specs, crash=None):
        import json
        import random
        with open(os.path.join(ROOT, "data", "phase3", "results.jsonl")) as fh:
            meta = json.loads(fh.readline())
        days = [x for x in meta["btc_days"] if x >= 17896]
        path = os.path.join(d, "results.jsonl")
        rnd = random.Random(9)
        with open(path, "w") as fh:
            fh.write(json.dumps({"type": "meta", "btc_days": meta["btc_days"], "btc_closes": meta["btc_closes"]}) + "\n")
            for sid, mu, sd in specs:
                eq, v = [], 10000.0
                for _ in days:
                    v *= 1.0 + mu + rnd.gauss(0.0, sd)
                    eq.append(v)
                fh.write(json.dumps({"type": "run", "strategy_id": sid, "scenario": "S10F5", "days": days, "equity": eq, "n_trades": 5}) + "\n")
            if crash:
                fh.write(json.dumps({"type": "crash", "strategy_id": crash, "scenario": "S10F5", "error": "orphan: already ledgered", "ledgered": True}) + "\n")
        return path

    def test_analyze_applies_every_section_5_rule_and_lists_crashes_orphans_and_missing(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            led = os.path.join(d, "trials.jsonl")
            from tests.explore.test_runner import copy_baseline_ledger
            copy_baseline_ledger(led, os.path.join(d, "anchor.txt"))
            path = self.fabricate(d, [("gx@A_none", 0.0001, 0.01), ("gx@A_RG1", 0.004, 0.006), ("gx@A_RG2", 0.0001, 0.01), ("gx@A_RG3", 0.0001, 0.01)]
                                  + [("gf@F%d_none" % i, 0.0001, 0.01) for i in range(24)], crash="gx@A_RG4")
            res = S4.analyze(path, led, boot=300)
            c = res["configs"]
            self.assertTrue(c["gx@A_RG1"]["candidate"], (c["gx@A_RG1"]["label"], c["gx@A_RG1"]["gates"], c["gx@A_RG1"]["loyo_min_mean_daily"]))
            self.assertFalse(c["gx@A_none"]["candidate"])
            self.assertIn("gx@A_RG1", [r["config"] for r in res["regime_counts"]])           # candidate AND beats its control
            rh = {r["config"]: r for r in res["regime_helps"]}
            self.assertTrue(rh["gx@A_RG1"]["beats_control"])
            self.assertFalse(rh["gx@A_RG2"]["candidate"])
            self.assertNotIn("gx@A_RG2", [r["config"] for r in res["regime_counts"]])
            self.assertEqual([x["id"] for x in res["crash_details"]], ["gx@A_RG4"])
            self.assertEqual(res["orphans"], ["gx@A_RG4"])
            self.assertEqual(len(res["missing"]), S4.CAP)                                      # none of the 126 real ids is present
            rep = os.path.join(d, "r.md")
            S4.write_report(res, rep)
            txt = open(rep).read()
            self.assertIn("Candidates (all four Phase 3 gates AND leave-one-year-out", txt)
            self.assertIn("Regimes that count", txt)
            self.assertIn("Crashed, orphaned or missing", txt)
            self.assertIn("gx@A_RG4", txt)

    def test_a_candidate_that_does_not_beat_its_control_is_not_counted(self):
        import shutil
        with tempfile.TemporaryDirectory() as d:
            led = os.path.join(d, "trials.jsonl")
            from tests.explore.test_runner import copy_baseline_ledger
            copy_baseline_ledger(led, os.path.join(d, "anchor.txt"))
            path = self.fabricate(d, [("gx@A_none", 0.004, 0.006), ("gx@A_RG1", 0.004, 0.006)]
                                  + [("gf@F%d_none" % i, 0.0001, 0.01) for i in range(24)])     # both strong: the gate adds nothing
            res = S4.analyze(path, led, boot=300)
            self.assertTrue(res["configs"]["gx@A_RG1"]["candidate"])
            self.assertEqual(res["regime_counts"], [])


class RunSearchEndToEnd(unittest.TestCase):
    """main(run --execute) with every path pointing at COPIES in a scratch dir and synthetic development data."""

    def setUp(self):
        from tests.explore.test_runner import Scratch
        self.sc = Scratch("setUp")
        self.sc.setUp()
        self.out = os.path.join(self.sc.d, "phase4", "results.jsonl")
        self.n0 = len(self.sc.lines())

    def tearDown(self):
        self.sc.tearDown()

    def go(self):
        with mock.patch.object(S4, "real_paths", return_value=self.sc.paths), mock.patch.object(S4, "RESULTS", self.out):
            return S4.main(["x", "run", "--execute"])

    def test_registers_plan_runs_both_scenario_groups_counts_all_126_and_resumes(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            self.assertEqual(self.go(), 0)
        out = buf.getvalue()
        self.assertIn("caffeinate -i", out)
        self.assertIn("ledger write-lock holder", out)
        led = Ledger(self.sc.ledger, create=False)
        lines = self.sc.lines()
        self.assertEqual(len(lines), self.n0 + 1 + S4.CAP)
        plan = [e for e in lines if e.get("event") == "search_plan"]
        self.assertEqual(len(plan), 1)
        self.assertEqual(plan[0]["code_sha256"], S4.code_hash())
        self.assertEqual(plan[0]["configs_sha256"], S4.configs_sha())
        self.assertEqual(plan[0]["cap"], 126)
        self.assertLess(plan[0]["idx"], min(e["idx"] for e in lines if e.get("split") == S4.SPLIT and e.get("event") == "run"))   # plan before any run
        runs = [e for e in lines if e.get("event") == "run" and e.get("split") == S4.SPLIT]
        self.assertEqual(len(runs), S4.CAP)
        self.assertTrue(all("informational" not in e and not e.get("crashed") for e in runs))
        self.assertEqual(sum(1 for e in runs if e["config"]["costs"]["funding_long_per_hour"] == 0.0), 48 + 0)      # S10F0 group first: 24 dan2 + 24 v1a
        self.assertEqual(led.informational_count(), 0)        # the private informational replay row is not in the public ledger
        self.assertTrue(led.verify()[0])
        from src.backtester.ledger import check_anchor
        self.assertTrue(check_anchor(self.sc.ledger, self.sc.anchor)[0])
        with open(self.out) as fh:
            res_lines = [json.loads(x) for x in fh]
        self.assertEqual(sum(1 for r in res_lines if r.get("type") == "run"), S4.CAP)
        self.assertEqual(sum(1 for r in res_lines if r.get("type") == "end"), 2)                  # one end line per execute() call
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.go(), 0)                                                          # resume: nothing re-run
        self.assertEqual(len(self.sc.lines()), self.n0 + 1 + S4.CAP)

    def test_a_different_plan_in_the_ledger_or_changed_rule_code_refuses_and_writes_nothing(self):
        led = Ledger(self.sc.ledger, create=False, anchor_path=self.sc.anchor, auto_anchor=self.sc.anchor)
        led.append({"event": "search_plan", "plan_sha256": "0" * 64, "code_sha256": S4.code_hash(), "cap": 126})
        n = len(self.sc.lines())
        with self.assertRaises(SystemExit) as c:
            self.go()
        self.assertIn("DIFFERENT plan", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)
        self.assertFalse(os.path.exists(self.out))

    def test_changed_rule_code_after_registration_refuses(self):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(self.go(), 0)
        n = len(self.sc.lines())
        with mock.patch.object(S4, "code_hash", return_value="f" * 64):
            with self.assertRaises(SystemExit) as c:
                self.go()
        self.assertIn("rule code changed", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)

    def test_code_hash_covers_engine_strategies_explore_and_both_phase_scripts(self):
        import re
        src = open(S4.__file__).read()
        body = src[src.index("def code_hash"):src.index("# ----", src.index("def code_hash"))]
        for needle in ("src/backtester", "src/strategies", "src/explore", "scripts/phase3_run.py", "scripts/phase4_search.py"):
            self.assertIn(needle, body)


if __name__ == "__main__":
    unittest.main()
