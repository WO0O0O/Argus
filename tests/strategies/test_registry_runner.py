"""Pre-registered trial list, runner guards, end-to-end ledgered run on synthetic data, analysis arithmetic, and static
checks that no strategy or runner code can reach the holdout or the unledgered simulate()."""
import ast
import importlib.util
import json
import math
import os
import random
import shutil
import tempfile
import unittest

from src.backtester import Ledger
from src.strategies import registry
from tests.backtester.helpers import ROOT
from .helpers import DAY0, walk_with_drops

_spec = importlib.util.spec_from_file_location("phase3_run", os.path.join(ROOT, "scripts", "phase3_run.py"))
P3 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(P3)


class TestRegistry(unittest.TestCase):
    def test_exact_preregistered_counts(self):
        self.assertEqual(len(registry.v1a_trials()), 34)
        self.assertEqual(len(registry.benchmark_trials()), 23)
        # v1 (frozen history): 57 configurations x 6 scenarios = 342
        self.assertEqual(len(registry.all_trials_v1()), 57)
        self.assertEqual(len(registry.OVERNIGHT_SCENARIOS), 6)
        # v2 (live): 23 + 2 + 21 = 46 configurations; 23 x 6 + 2 x 3 + 21 x 3 = 207 runs
        self.assertEqual((len(registry.benchmark_trials()), len(registry.v1a_baseline_trials()), len(registry.v1c_trials())),
                         (23, 2, 21))
        self.assertEqual(len(registry.all_trials()), 46)
        self.assertEqual(len(registry.INTRADAY_SCENARIOS), 3)
        self.assertEqual(registry.expected_run_count(), 207)
        self.assertEqual(registry.expected_run_count(), 23 * 6 + 2 * 3 + 21 * 3)

    def test_prereg_v2_text_states_the_same_counts(self):
        with open(P3.PREREG) as fh:
            txt = fh.read()
        for needle in ("23 (benchmarks) + 2 (v1a baseline) + 21 (v1c) = 46", "23 x 6 + 2 x 3 + 21 x 3 = 138 + 6 + 63 = 207",
                       "| core | entry {E1T1.0, E1T2.0, E2} x X {0.5%, 1.5%} x L {3%, 5%}, scaling | 12 |",
                       "| control | no-scaling control for E1T1.0, E1T2.0, E2 at X 0.5%, L 5% | 3 |", "| total v1c | | 21 |"):
            self.assertIn(needle, txt)
        v1c = registry.v1c_trials()
        self.assertEqual(len([t for t in v1c if not t.params["scaling"]]), 3)
        self.assertEqual(len({t.strategy_id for t in v1c}), 21)

    def test_intraday_families_use_spread_scenarios_without_funding_and_primary_s10f0(self):
        for t in registry.v1a_baseline_trials() + registry.v1c_trials():
            self.assertTrue(t.intraday)
            self.assertEqual(registry.scenarios_for(t), ("S5F0", "S10F0", "S20F0"))
            self.assertEqual(registry.primary_scenario(t.strategy_id), "S10F0")
            self.assertEqual(registry.run_config(t, "S10F0").costs.funding_long_per_hour, 0.0)
        for t in registry.benchmark_trials():
            self.assertFalse(t.intraday)
            self.assertEqual(registry.primary_scenario(t.strategy_id), "S10F5")
        self.assertEqual({t.leverage for t in registry.v1c_trials()}, {4.0})

    def test_v1a_blocks(self):
        v = registry.v1a_trials()
        base = [t for t in v if not t.params["ladder"] and t.params["exit"] != "sr15"]
        self.assertEqual(len(base), 24)
        lad = [t for t in v if t.params["ladder"]]
        self.assertEqual(len(lad), 6)
        self.assertTrue(all(t.params["stop"] == 0.03 and t.params["session"] == "all" for t in lad))
        sr15 = [t for t in v if t.params["exit"] == "sr15"]
        self.assertEqual(len(sr15), 4)
        self.assertEqual({t.params["drop"] for t in v}, {0.01, 0.02})
        self.assertEqual({t.params["stop"] for t in v}, {0.02, 0.03})

    def test_benchmark_family_sizes(self):
        counts = {}
        for t in registry.benchmark_trials():
            counts[t.family] = counts.get(t.family, 0) + 1
        self.assertEqual(counts, {"buyhold": 1, "sma": 3, "donchian": 2, "voltarget": 2, "rsi2": 4, "bollinger": 2, "reversal": 9})

    def test_ids_unique_family_prefix_and_fresh_instances(self):
        ts = registry.all_trials()
        self.assertEqual(len({t.strategy_id for t in ts}), 46)
        for t in ts:
            self.assertEqual(t.strategy_id.split("@")[0], t.family)
            a, b = t.factory(), t.factory()
            self.assertIsNot(a, b)
            self.assertTrue(callable(a.on_bar))
        self.assertEqual({t.family for t in ts if t.netting}, {"voltarget"})

    def test_scenarios_become_proportional_commission_and_hourly_funding(self):
        spec = registry.benchmark_trials()[0]
        c = registry.run_config(spec, "S10F5")
        self.assertAlmostEqual(c.costs.commission_rate, 0.0005)             # 10 bps round trip = 5 bps per side
        self.assertAlmostEqual(c.costs.funding_long_per_hour, 0.05 / 8760)
        self.assertEqual(c.costs.spread, 0.0)
        self.assertEqual(c.cost_scale, 1.0)
        self.assertAlmostEqual(registry.run_config(spec, "S20F5").costs.commission_rate, 0.001)
        self.assertAlmostEqual(registry.run_config(spec, "S10F11").costs.funding_long_per_hour, 0.11 / 8760)
        self.assertEqual(registry.run_config(spec, "S10F0").costs.funding_long_per_hour, 0.0)
        self.assertEqual(c.account.leverage, 2.0)
        self.assertEqual(registry.PRIMARY, "S10F5")


class TestGuards(unittest.TestCase):
    def test_recorded_prereg_hash_matches_the_file(self):
        h = P3.check_prereg()
        with open(P3.PREREG_HASH) as fh:
            self.assertIn(h, fh.readline())

    def test_v1_and_v2_files_are_frozen_and_the_runner_points_at_v2_1(self):
        self.assertTrue(P3.PREREG.endswith("preregistration_v2_1.md"))
        self.assertTrue(P3.PREREG_HASH.endswith("preregistration_v2_1.sha256.txt"))
        self.assertEqual(P3.check_prereg(P3.PREREG_V1, P3.PREREG_V1_HASH),
                         "38f2c3b2b4c3c5349ed49759a02b663ba95c2630aa81f79fbae0cdda5ce1445a")
        self.assertEqual(P3.check_prereg(P3.PREREG_V2, P3.PREREG_V2_HASH),
                         "a7021843cdecdbc8ea44043fad588e0398e19ff3c71223fe32f6255ececa87cf")
        self.assertEqual(P3.check_prereg(), "b4e8ed4085bb8f7ce5e10842478630294db41c269d5ecd0f292a2083c95e5e77")

    def test_pbo_benchmarks_group_is_the_23_benchmarks_only(self):
        ids = [t.strategy_id for t in registry.all_trials()]
        g = P3.pbo_groups(ids)
        self.assertEqual(len(g["benchmarks"]), 23)
        self.assertEqual((len(g["v1a"]), len(g["v1c"]), len(g["all"])), (2, 21, 46))
        self.assertFalse(any(s.startswith(("v1a@", "v1c@")) for s in g["benchmarks"]))

    def test_refuses_when_the_prereg_changes(self):
        d = tempfile.mkdtemp()
        try:
            shutil.copy(P3.PREREG, os.path.join(d, "p.md"))
            shutil.copy(P3.PREREG_HASH, os.path.join(d, "h.txt"))
            P3.check_prereg(os.path.join(d, "p.md"), os.path.join(d, "h.txt"))
            with open(os.path.join(d, "p.md"), "a") as fh:
                fh.write("\nsneaky edit\n")
            with self.assertRaises(P3.GuardError):
                P3.check_prereg(os.path.join(d, "p.md"), os.path.join(d, "h.txt"))
            with open(os.path.join(d, "h.txt"), "w") as fh:
                fh.write("garbage\n")
            with self.assertRaises(P3.GuardError):
                P3.check_prereg(os.path.join(d, "p.md"), os.path.join(d, "h.txt"))
        finally:
            shutil.rmtree(d)

    def test_dev_file_filter_never_names_a_holdout_month(self):
        d = tempfile.mkdtemp()
        try:
            for n in ("BTCUSDT_1m_2017-12.csv", "BTCUSDT_1m_2018-01.csv", "BTCUSDT_1m_2025-09.csv", "BTCUSDT_1m_2025-10.csv",
                      "BTCUSDT_1m_2026-03.csv", "MANIFEST.json", "BTCUSDT_1m_2025-9.csv", "x_BTCUSDT_1m_2024-01.csv"):
                open(os.path.join(d, n), "w").close()
            got = [os.path.basename(p) for p in P3.dev_files(d)]
            self.assertEqual(got, ["BTCUSDT_1m_2018-01.csv", "BTCUSDT_1m_2025-09.csv"])
        finally:
            shutil.rmtree(d)

    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "data", "raw", "binance")), "needs data/raw/binance (download with scripts/fetch_binance_history.py)")
    def test_real_directory_listing_selects_exactly_2018_01_to_2025_09_without_reading_any_file(self):
        got = [os.path.basename(p) for p in P3.dev_files()]
        self.assertEqual(len(got), 93)
        self.assertEqual(got[0], "BTCUSDT_1m_2018-01.csv")
        self.assertEqual(got[-1], "BTCUSDT_1m_2025-09.csv")
        self.assertFalse(any(g >= "BTCUSDT_1m_2025-10.csv" for g in got))

    def test_pin_constants_match_the_pinned_holdout(self):
        pin = P3.load_pin()
        self.assertEqual(pin.start_epoch, P3.EXPECTED_HOLDOUT_START)
        self.assertEqual(pin.symbol, "BTCUSDT")

    def test_run_command_needs_execute_and_plan_reads_no_data(self):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            self.assertEqual(P3.main(["x", "run"]), 2)
            self.assertEqual(P3.main(["x", "plan"]), 0)
        self.assertIn("ledgered runs: 207", buf.getvalue())

    def test_static_scan_no_unledgered_or_holdout_calls(self):
        forbidden_calls = {"simulate", "unlock", "holdout", "pinned_dataset", "Dataset"}
        files = [os.path.join(ROOT, "scripts", "phase3_run.py")]
        pkg = os.path.join(ROOT, "src", "strategies")
        files += [os.path.join(pkg, f) for f in os.listdir(pkg) if f.endswith(".py")]
        for path in files:
            with open(path) as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                if isinstance(node, ast.Call):
                    f = node.func
                    name = f.attr if isinstance(f, ast.Attribute) else (f.id if isinstance(f, ast.Name) else None)
                    self.assertNotIn(name, forbidden_calls, "%s calls %s" % (path, name))
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [a.name for a in node.names]
                    for n in names:
                        self.assertNotIn(n, forbidden_calls, "%s imports %s" % (path, n))

    def test_static_scan_no_informational_identifier_or_split_string(self):
        files = [os.path.join(ROOT, "scripts", "phase3_run.py")]
        pkg = os.path.join(ROOT, "src", "strategies")
        files += [os.path.join(pkg, f) for f in os.listdir(pkg) if f.endswith(".py")]
        for path in files:
            with open(path) as fh:
                tree = ast.parse(fh.read())
            for node in ast.walk(tree):
                names = []
                if isinstance(node, ast.Name):
                    names.append(node.id)
                elif isinstance(node, ast.Attribute):
                    names.append(node.attr)
                elif isinstance(node, ast.keyword) and node.arg:
                    names.append(node.arg)
                elif isinstance(node, ast.arg):
                    names.append(node.arg)
                elif isinstance(node, ast.alias):
                    names += [node.name.split(".")[-1], node.asname or ""]
                elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
                    names.append(node.name)
                for n in names:
                    self.assertNotEqual(n, "informational", "%s uses the identifier 'informational'" % path)
                if isinstance(node, ast.Constant) and isinstance(node.value, str):
                    self.assertNotIn("replay_informational", node.value, path)
                    self.assertNotEqual(node.value, "informational", path)

    def test_execute_refuses_a_non_trial_split(self):
        d = tempfile.mkdtemp()
        try:
            bars = walk_with_drops(500, seed=1)
            with self.assertRaises(P3.GuardError):
                P3.execute([registry.benchmark_trials()[0]], ["S10F5"], bars, Ledger(os.path.join(d, "l.jsonl")),
                           os.path.join(d, "r.jsonl"), split="replay_" + "informational", log=lambda m: None)
        finally:
            shutil.rmtree(d)

    @unittest.skipUnless(os.path.isdir(os.path.join(ROOT, "data", "raw", "binance")), "needs data/raw/binance (download with scripts/fetch_binance_history.py)")
    def test_dev_file_check_needs_93_contiguous_months(self):
        names = []
        for y in range(2018, 2026):
            for m in range(1, 13):
                if (y, m) <= (2025, 9):
                    names.append("/x/BTCUSDT_1m_%d-%02d.csv" % (y, m))
        self.assertTrue(P3.check_dev_files(names))
        self.assertEqual(len(names), 93)
        for bad in (names[:-1], names[:5] + names[6:], names + ["/x/BTCUSDT_1m_2025-10.csv"], names[1:] + [names[0]]):
            with self.assertRaises(P3.GuardError):
                P3.check_dev_files(bad)
        self.assertTrue(P3.check_dev_files(P3.dev_files()))                 # the real directory listing (names only)

    def test_pin_check_status_and_hash(self):
        status, h = P3.check_pin_files()
        self.assertEqual(status, "CONFIRMED")
        d = tempfile.mkdtemp()
        try:
            hj, hh = os.path.join(d, "h.json"), os.path.join(d, "h.txt")
            shutil.copy(P3.HOLDOUT_JSON, hj)
            shutil.copy(P3.HOLDOUT_PIN_HASH, hh)
            self.assertEqual(P3.check_pin_files(hj, hh)[0], "CONFIRMED")
            with open(hj, "a") as fh:
                fh.write(" ")
            with self.assertRaises(P3.GuardError):
                P3.check_pin_files(hj, hh)
            with open(P3.HOLDOUT_JSON) as fh:
                body = fh.read().replace("CONFIRMED", "PROPOSED")
            with open(hj, "w") as fh:
                fh.write(body)
            with open(hh, "w") as fh:
                fh.write("sha256  %s\n" % P3.sha256_file(hj))
            with self.assertRaises(P3.GuardError):
                P3.check_pin_files(hj, hh)
        finally:
            shutil.rmtree(d)

    def test_code_hash_is_stable_and_covers_the_named_files(self):
        h = P3.code_hash()
        self.assertEqual(h, P3.code_hash())
        self.assertEqual(len(h), 64)
        d = tempfile.mkdtemp()
        try:
            for sub in ("src/backtester", "src/strategies", "scripts"):
                os.makedirs(os.path.join(d, sub))
                for n in ("a.py",) if sub != "scripts" else ("sr_channels.py", "phase3_run.py"):
                    with open(os.path.join(d, sub, n), "w") as fh:
                        fh.write("x=1\n")
            h1 = P3.code_hash(d)
            with open(os.path.join(d, "src/strategies/a.py"), "w") as fh:
                fh.write("x=2\n")
            self.assertNotEqual(P3.code_hash(d), h1)
            with open(os.path.join(d, "src/strategies/a.py"), "w") as fh:
                fh.write("x=1\n")
            self.assertEqual(P3.code_hash(d), h1)
            with open(os.path.join(d, "src/backtester/b.py"), "w") as fh:
                fh.write("y=1\n")
            self.assertNotEqual(P3.code_hash(d), h1)
        finally:
            shutil.rmtree(d)

    def test_strategy_package_has_no_file_or_network_access(self):
        pkg = os.path.join(ROOT, "src", "strategies")
        for f in os.listdir(pkg):
            if f.endswith(".py"):
                with open(os.path.join(pkg, f)) as fh:
                    src = fh.read()
                for bad in ("open(", "socket", "urllib", "requests", "subprocess", "os.system", "load_csv", "data/raw"):
                    if f == "sr.py" and bad == "open(":
                        continue
                    self.assertNotIn(bad, src, "%s uses %s" % (f, bad))


class TestExecute(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.ledger = Ledger(os.path.join(self.d, "l.jsonl"))
        self.out = os.path.join(self.d, "r.jsonl")
        self.bars = walk_with_drops(8000, seed=12, drops=(3000, 6000), vol=0.0006, drop_pct=0.02)

    def tearDown(self):
        shutil.rmtree(self.d)

    def specs(self):
        by = {t.strategy_id: t for t in registry.all_trials()}
        return [by["buyhold@base"], by["reversal@L1_H1"]]

    def test_each_run_is_one_ledger_line_and_reruns_are_skipped(self):
        logs = []
        P3.execute(self.specs(), ["S10F5", "S20F5"], self.bars, self.ledger, self.out, prereg_hash="abc", log=logs.append)
        self.assertEqual(self.ledger.trial_count(), 4)
        self.assertEqual(self.ledger.distinct_trials(), 4)                   # costs differ, so the engine counts 4 distinct keys
        ok, msg = self.ledger.verify()
        self.assertTrue(ok, msg)
        with open(self.out) as fh:
            lines = [json.loads(x) for x in fh]
        self.assertEqual(lines[0]["type"], "meta")
        self.assertEqual(len([x for x in lines if x["type"] == "run"]), 4)
        self.assertEqual(lines[0]["data_hash"], self.bars.data_hash())
        for x in self.ledger.entries():
            self.assertEqual(x["split"], "dev_view")
            self.assertEqual(x["data_hash"], self.bars.data_hash())
        P3.execute(self.specs(), ["S10F5", "S20F5"], self.bars, self.ledger, self.out, log=logs.append)
        self.assertEqual(self.ledger.trial_count(), 4)                       # resumable: nothing re-run, nothing double counted

    def test_higher_cost_scenario_gives_lower_equity(self):
        P3.execute(self.specs()[:1], ["S5F5", "S20F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        with open(self.out) as fh:
            runs = {(r["strategy_id"], r["scenario"]): r for r in map(json.loads, fh) if r["type"] == "run"}
        self.assertGreater(runs[("buyhold@base", "S5F5")]["equity"][-1], runs[("buyhold@base", "S20F5")]["equity"][-1])

    def test_a_crash_is_logged_as_a_counted_trial_and_the_loop_continues(self):
        class Boom:
            def on_bar(self, view, ctx):
                if view.n == 100:
                    raise RuntimeError("strategy bug")

        bad = registry.TrialSpec("boom", "x", {"a": 1}, Boom)
        logs = []
        P3.execute([bad] + self.specs()[:1], ["S10F5"], self.bars, self.ledger, self.out, log=logs.append)
        ents = self.ledger.entries()
        self.assertEqual(self.ledger.trial_count(), 2)
        crash = [e for e in ents if e.get("crashed")]
        self.assertEqual(len(crash), 1)
        self.assertEqual(crash[0]["strategy_id"], "boom@x")
        self.assertTrue(any("CRASH" in m for m in logs))
        self.assertTrue(self.ledger.verify()[0])


    def lines(self):
        with open(self.out) as fh:
            return [json.loads(z) for z in fh]

    def test_meta_records_code_pin_and_end_and_a_changed_code_hash_refuses_resume(self):
        P3.execute(self.specs()[:1], ["S10F5"], self.bars, self.ledger, self.out, pin_status="CONFIRMED", pin_sha="p" * 64,
                   loaded_last_ts=123, log=lambda m: None)
        meta = self.lines()[0]
        self.assertEqual(meta["code_hash"], P3.code_hash())
        self.assertEqual((meta["pin_status"], meta["holdout_pin_sha256"], meta["loaded_last_ts"]), ("CONFIRMED", "p" * 64, 123))
        self.assertTrue(self.lines()[-1]["type"] == "end" and self.lines()[-1]["ended_utc"])
        n = self.ledger.trial_count()
        with self.assertRaises(P3.GuardError) as cm:
            P3.execute(self.specs(), ["S10F5"], self.bars, self.ledger, self.out, code_hash_value="0" * 64, log=lambda m: None)
        self.assertIn("--new-output", str(cm.exception))
        self.assertEqual(self.ledger.trial_count(), n)                           # nothing ran
        P3.execute(self.specs(), ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)   # same code: resumes
        self.assertEqual(self.ledger.trial_count(), 2)
        other = os.path.join(self.d, "new.jsonl")                                # an explicit new output path is allowed
        P3.execute(self.specs()[:1], ["S10F5"], self.bars, self.ledger, other, code_hash_value="0" * 64, log=lambda m: None)
        with open(other) as fh:
            self.assertEqual(json.loads(fh.readline())["code_hash"], "0" * 64)

    def test_crash_after_the_ledger_append_is_recorded_not_rerun_and_not_double_ledgered(self):
        real = P3.stats.daily_last
        calls = []

        def flaky(ts, vals):
            calls.append(1)
            if len(calls) == 2:                                                   # 1 = meta, 2 = first run's post-processing
                raise RuntimeError("post-processing bug")
            return real(ts, vals)
        P3.stats.daily_last = flaky
        try:
            P3.execute(self.specs(), ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        finally:
            P3.stats.daily_last = real
        crashes = [r for r in self.lines() if r["type"] == "crash"]
        self.assertEqual(len(crashes), 1)
        self.assertTrue(crashes[0]["ledgered"])
        self.assertTrue(crashes[0]["ledger_hash"] and crashes[0]["config_key"])
        self.assertEqual(self.ledger.trial_count(), 2)                            # both runs ledgered exactly once
        P3.execute(self.specs(), ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        P3.execute(self.specs(), ["S10F5"], self.bars, self.ledger, self.out, retry_crashes=True, log=lambda m: None)
        self.assertEqual(self.ledger.trial_count(), 2)                            # no re-run, even with --retry-crashes
        self.assertEqual(len([r for r in self.lines() if r["type"] == "crash"]), 1)
        _, runs, cr, _ = P3._load_results(self.out)
        cp = P3.completeness(runs, cr)
        self.assertEqual((cp["completed"], cp["crashed"], cp["expected"]), (1, 1, 207))
        self.assertEqual(cp["missing"], 205)

    def test_anchor_failure_after_append_is_never_retried_only_reanchored(self):
        import src.backtester.ledger as L
        anchor = os.path.join(self.d, "anchor.txt")
        led = Ledger(os.path.join(self.d, "a.jsonl"), auto_anchor=anchor)
        led.append({"event": "note", "x": 1})
        L.write_anchor(led.path, anchor)
        real, calls = L.write_anchor, []

        def failing_once(*a, **k):
            calls.append(1)
            return (False, "disk") if len(calls) == 1 else real(*a, **k)
        L.write_anchor = failing_once
        try:
            with self.assertRaises(P3.GuardError) as cm:                              # the run STOPS
                P3.execute(self.specs(), ["S10F5"], self.bars, led, self.out, log=lambda m: None)
        finally:
            L.write_anchor = real
        self.assertIn("the owner must decide", str(cm.exception))
        self.assertEqual(led.trial_count(), 1)                                        # only the first run was ledgered; nothing after
        self.assertTrue(led.verify()[0])
        self.assertTrue(L.check_anchor(led.path, anchor)[0])                          # the anchor is current again
        c = [r for r in self.lines() if r["type"] == "crash"]
        self.assertEqual(len(c), 1)
        self.assertTrue(c[0]["ledgered"])
        self.assertIn("re-anchored", c[0]["error"])
        self.assertTrue(c[0]["ledger_hash"])
        P3.execute(self.specs(), ["S10F5"], self.bars, led, self.out, retry_crashes=True, log=lambda m: None)
        by = {r["strategy_id"] for r in self.lines() if r["type"] == "run"}
        self.assertEqual(led.trial_count(), 2)                                        # lost pair NOT re-run; the other pair now runs
        self.assertEqual(len(by), 1)

    def test_kill_after_first_ledger_append_before_first_result_line_does_not_double_ledger(self):
        # LOGICAL simulation (SystemExit raised in post-processing), not a durability test of fsync or a real SIGKILL
        real = P3.stats.daily_last
        calls = []

        def kill(ts, vals):
            calls.append(1)
            if len(calls) == 2:                                                   # first run's post-processing
                raise SystemExit("killed")                                        # not an Exception: nothing catches it
            return real(ts, vals)
        P3.stats.daily_last = kill
        try:
            with self.assertRaises(SystemExit):
                P3.execute(self.specs(), ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        finally:
            P3.stats.daily_last = real
        self.assertEqual([r["type"] for r in self.lines()], ["meta"])
        self.assertEqual(self.ledger.trial_count(), 1)
        P3.execute(self.specs(), ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        self.assertEqual(self.ledger.trial_count(), 2)                            # the killed pair was NOT run again
        self.assertIn("orphan", [r for r in self.lines() if r["type"] == "crash"][0]["error"])
        self.assertEqual(len([r for r in self.lines() if r["type"] == "run"]), 1)

    def test_startup_guard_needs_matching_anchor_and_a_nonempty_ledger(self):
        import src.backtester.ledger as L
        anchor = os.path.join(self.d, "anc.txt")
        led = Ledger(os.path.join(self.d, "g.jsonl"))
        with self.assertRaises(P3.GuardError):                                    # empty ledger (and no anchor)
            P3.check_ledger_ready(led, anchor)
        led.append({"event": "run", "strategy_id": "r@1", "family": "r", "trial_key": "k", "split": "replay_" + "informational"})
        with self.assertRaises(P3.GuardError):                                    # non-empty but no anchor
            P3.check_ledger_ready(led, anchor)
        L.write_anchor(led.path, anchor)
        self.assertIn("ok", P3.check_ledger_ready(led, anchor))
        led.append({"event": "run", "strategy_id": "r@2", "family": "r", "trial_key": "k2", "split": "dev_view"})
        self.assertIn("1 appended", P3.check_ledger_ready(led, anchor))
        with open(led.path, "w") as fh:                                           # truncate behind the anchor
            fh.write("")
        with self.assertRaises(P3.GuardError):
            P3.check_ledger_ready(Ledger(led.path, create=False), anchor)

    def test_engine_crash_is_not_rerun_on_resume_unless_retry_crashes(self):
        class Boom:
            def on_bar(self, view, ctx):
                if view.n == 100:
                    raise RuntimeError("strategy bug")
        bad = registry.TrialSpec("boom", "x", {"a": 1}, Boom)
        P3.execute([bad], ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        c = [r for r in self.lines() if r["type"] == "crash"]
        self.assertEqual((len(c), c[0]["ledgered"], c[0]["strategy_id"]), (1, False, "boom@x"))
        self.assertEqual(self.ledger.trial_count(), 1)
        P3.execute([bad], ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        self.assertEqual(self.ledger.trial_count(), 1)                            # skipped
        P3.execute([bad], ["S10F5"], self.bars, self.ledger, self.out, retry_crashes=True, log=lambda m: None)
        self.assertEqual(self.ledger.trial_count(), 2)                            # retried: a second counted crash line

    def test_run_in_ledger_but_missing_from_results_is_an_orphan_not_a_rerun(self):
        P3.execute(self.specs()[:1], ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        keep = self.lines()[0]                                                    # simulate a kill before the results write
        with open(self.out, "w") as fh:
            fh.write(json.dumps(keep) + "\n")
        P3.execute(self.specs()[:1], ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        self.assertEqual(self.ledger.trial_count(), 1)
        c = [r for r in self.lines() if r["type"] == "crash"]
        self.assertEqual(len(c), 1)
        self.assertIn("orphan", c[0]["error"])

    def test_crosscheck_flags_a_result_that_disagrees_with_the_ledger(self):
        P3.execute(self.specs(), ["S10F5"], self.bars, self.ledger, self.out, log=lambda m: None)
        _, runs, _, _ = P3._load_results(self.out)
        self.assertEqual(P3.crosscheck_ledger(runs, self.ledger.path)["mismatches"], 0)
        k = sorted(runs)[0]
        runs[k] = dict(runs[k], result_hash="f" * 64)
        runs[sorted(runs)[1]] = dict(runs[sorted(runs)[1]], ledger_hash="e" * 64)
        cc = P3.crosscheck_ledger(runs, self.ledger.path)
        self.assertEqual(cc["mismatches"], 2)


class TestAnalyze(unittest.TestCase):
    """Arithmetic of the analysis on hand-made daily equity series (no engine, no real data)."""

    def make(self, d):
        start_day = 17897 - 5                        # a few days before 2019-01-01
        end_day = start_day + 2480
        days = list(range(start_day, end_day))
        rng = random.Random(77)
        meta = {"type": "meta", "prereg_sha256": "x", "data_hash": "h", "rows": 1, "first_ts": 0, "last_ts": 1,
                "btc_days": days, "btc_closes": [100.0 * math.exp(0.6 * math.sin(2 * math.pi * i / 500)) for i in range(len(days))]}
        runs = []

        def eq(mu, sd):
            v, out = 10000.0, []
            for _ in days:
                v *= 1 + rng.gauss(mu, sd)
                out.append(v)
            return out
        specs = {"buyhold@base": (0.0008, 0.03), "reversal@L1_H1": (0.01, 0.01), "reversal@L1_H2": (0.0, 0.01),
                 "reversal@L2_H1": (0.0, 0.01), "reversal@L2_H2": (-0.001, 0.01), "rsi2@E5_ts24": (0.0, 0.01)}
        for sid, (mu, sd) in specs.items():
            runs.append({"type": "run", "strategy_id": sid, "family": sid.split("@")[0], "scenario": "S10F5", "params": {},
                         "trial_index": 1, "ledger_hash": "", "result_hash": "", "n_trades": 10, "strategy_stats": None,
                         "days": days, "equity": eq(mu, sd), "trades": [(days[10] * 86400, days[20] * 86400, 5000.0)]})
        runs.append(dict(runs[1], scenario="S20F5"))
        with open(os.path.join(d, "r.jsonl"), "w") as fh:
            fh.write(json.dumps(meta) + "\n")
            for r in runs:
                fh.write(json.dumps(r) + "\n")
        led = Ledger(os.path.join(d, "l.jsonl"))
        for i in range(30):
            led.append({"event": "run", "strategy_id": "s@%d" % i, "family": "s", "trial_key": str(i), "split": "dev_view"})
        led.append({"event": "run", "strategy_id": "info@1", "family": "info", "trial_key": "z", "split": "replay_informational"})
        return os.path.join(d, "r.jsonl"), led.path

    def test_labels_pbo_and_trial_count(self):
        d = tempfile.mkdtemp()
        try:
            rp, lp = self.make(d)
            out = P3.analyze(rp, lp, boot=60, start_day=17897)
            self.assertEqual(out["n_trials_ledger"], 30)                      # the informational line is excluded
            self.assertEqual(out["n_distinct_configs"], 6)
            cfgs = out["configs"]
            self.assertEqual(cfgs["reversal@L1_H1"]["label"], "CANDIDATE")
            self.assertEqual(cfgs["reversal@L1_H1"]["positive_folds"], 7)
            self.assertNotEqual(cfgs["reversal@L2_H2"]["label"], "CANDIDATE")
            self.assertEqual(cfgs["reversal@L2_H2"]["label"], "NULL")
            self.assertIn("S20F5", cfgs["reversal@L1_H1"]["scenarios"])
            self.assertAlmostEqual(cfgs["reversal@L1_H1"]["scenarios"]["S20F5"]["total_return"], cfgs["reversal@L1_H1"]["total_return"])
            self.assertAlmostEqual(cfgs["reversal@L1_H1"]["time_in_market_approx"], 10 / out["eval_days"], places=6)
            self.assertIn("UNCALIBRATED COSTS", out["banner"])
            self.assertIn("placeholder spread/funding", out["banner"])
            self.assertIn("APPROXIMATE", out["exposure_note"])
            self.assertEqual(out["completeness"]["expected"], 207)
            self.assertEqual(out["completeness"]["completed"], 7)
            self.assertEqual(out["completeness"]["missing"], 200)
            self.assertEqual(out["ledger_crosscheck"]["mismatches"], 7)           # hand-made lines carry no real ledger hash
            self.assertIn("benchmarks", out["pbo"])                           # 6 configs >= 4
            self.assertNotIn("v1a", out["pbo"])
            self.assertIn("vs_buyhold_return_diff", cfgs["reversal@L1_H1"])
            self.assertEqual(out["pbo"]["benchmarks"]["n_splits"], 12870)
        finally:
            shutil.rmtree(d)


if __name__ == "__main__":
    unittest.main()
