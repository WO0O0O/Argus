"""Phase 5 search script: plan integrity, caps, controls, cost shim, guards and a scratch-ledger end-to-end run. NEVER calls main(... --execute) on the real ledger."""
import ast
import contextlib
import hashlib
import importlib.util
import io
import json
import os
import tempfile
import unittest
from unittest import mock

from src.backtester import Ledger
from src.backtester.ledger import PROJECT_LEDGER
from src.explore import conditions, costs

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location("phase5_search", os.path.join(ROOT, "scripts", "phase5_search.py"))
S5 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(S5)
REAL_LEDGER = hashlib.sha256(open(PROJECT_LEDGER, "rb").read()).hexdigest()


class Plan(unittest.TestCase):
    def test_exactly_126_unique_ids_four_bases_with_controls_and_the_compatible_conditions(self):
        specs = S5.build_specs()
        ids = [s.strategy_id for s in specs]
        self.assertEqual((len(specs), len(set(ids)), S5.CAP), (126, 126, 126))
        for fam in ("p5dip1sr", "p5dip2f2", "p5bounce"):
            mine = [s for s in specs if s.family == fam]
            self.assertEqual(len(mine), 33)
            self.assertEqual(sum(1 for s in mine if s.params["control"] == "none"), 1)
            self.assertEqual(sorted(s.params["condition"] for s in mine if s.params["control"] == "cond"), sorted(conditions.CONDITION_IDS))
            self.assertEqual(sorted(s.params["condition"] for s in mine if s.params["control"] == "matched"), sorted(conditions.CONDITION_IDS))
        d2 = [s for s in specs if s.family == "p5dan2"]
        self.assertEqual(len(d2), 27)
        want = sorted(set(conditions.CONDITION_IDS) - {"S_asia", "S_evening", "D_weekend"})              # the conditions its built-in rules make impossible are not run
        self.assertEqual(len(want), 13)
        self.assertEqual(sorted(s.params["condition"] for s in d2 if s.params["control"] == "cond"), want)
        self.assertEqual(sorted(s.params["condition"] for s in d2 if s.params["control"] == "matched"), want)
        self.assertEqual(sum(1 for s in d2 if s.params["control"] == "none"), 1)
        self.assertTrue(all(s.params["dan2"] == S5.DAN2_PARAMS and s.leverage == 4.0 for s in d2))
        self.assertTrue(all(s.params["profile"] == "vantage_btc_v1" and s.params["hold_cap_h"] == 24 and not s.intraday and not s.netting for s in specs))

    def test_dan2_parameter_set_is_one_fixed_documented_set_and_is_the_real_strategy(self):
        from src.explore.dan_strat2 import DanStrat2
        self.assertEqual(S5.DAN2_PARAMS, {"entry": "E1", "drop": 0.01, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": 0.05, "regime": "none", "session": "on",
                                          "macro": True, "blowoff": True})
        spec = [s for s in S5.build_specs() if s.strategy_id == "p5dan2@none"][0]
        S5.STATE["fractions_dan2"] = {}
        gated = spec.factory()
        self.assertIsInstance(gated.inner, DanStrat2)
        self.assertEqual((gated.inner.entry, gated.inner.drop, gated.inner.loss_limit, gated.inner.session), ("E1", 0.01, 0.05, "on"))
        txt = open(S5.PLAN).read()
        self.assertIn("NOT from any Phase 4 result", txt)
        self.assertIn("generic dip buyers, Dan-Strat-inspired (not Dan Strat 2.0)", txt)
        self.assertIn("Generic dip buyer (Dan-Strat-inspired", S5.BASES[0][1])
        self.assertFalse(S5.dan2_eligible(1790812800 + 5 * 86400 + 3 * 3600))                    # not in the 08:00-17:00 window

    def test_dan2_exposure_match_uses_the_strategys_own_eligible_minutes(self):
        import calendar
        mon_10 = calendar.timegm((2024, 1, 1, 10, 0, 0))          # Monday
        self.assertTrue(S5.dan2_eligible(mon_10))
        self.assertFalse(S5.dan2_eligible(mon_10 + 7 * 3600))       # 17:00 is outside
        self.assertFalse(S5.dan2_eligible(mon_10 + 5 * 86400))      # Saturday
        fri_13 = calendar.timegm((2024, 1, 5, 13, 0, 0))
        self.assertFalse(S5.dan2_eligible(fri_13))                  # Friday entries stop at 12:00
        self.assertTrue(S5.dan2_eligible(fri_13 - 3 * 3600))

    def test_budget_leaves_a_large_reserve_under_the_300_cap(self):
        self.assertEqual(S5.CAP_TOTAL_NEW, 300)
        self.assertLessEqual(S5.CAP, 130)
        self.assertEqual(S5.CAP_TOTAL_NEW - S5.CAP, 174)
        txt = open(S5.PLAN).read()
        for needle in ("exactly **99 configurations**", "reserve is therefore 201", "333", "300 new trials"):     # the original text is kept
            self.assertIn(needle, txt)
        for needle in ("**126 configurations**", "The reserve is therefore **174**", "333 + 126 = **459**", "about 10 hours", "supersedes the original text"):
            self.assertIn(needle, txt)

    def test_hashes_match_and_every_pin_is_checked(self):
        self.assertEqual(len(S5.check_plan()), 64)
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "plan.md")
            open(p, "w").write(open(S5.PLAN).read() + "\nextra\n")
            with mock.patch.object(S5, "PLAN", p):
                with self.assertRaises(SystemExit):
                    S5.check_plan()
        for target in ("configs_sha", "_file_sha"):
            with mock.patch.object(S5, target, return_value="0" * 64):
                with self.assertRaises(SystemExit):
                    S5.check_plan()
        with mock.patch.object(S5.costs, "file_sha256", return_value="1" * 64):
            with self.assertRaises(SystemExit):
                S5.check_plan()

    def test_plan_text_states_the_rules_the_code_enforces(self):
        txt = open(S5.PLAN).read()
        for needle in ("leave-one-year-out", "fewer than **100 trades**", "BOTH the unconditioned control and its exposure-matched random control", "UNDERPOWERED",
                       "Cost stress", "never informational", "sealed 12 months", "honest null", "vantage_btc_v1"):
            self.assertIn(needle.lower(), txt.lower()) if needle == "Cost stress" else self.assertIn(needle, txt)
        self.assertEqual(S5.MIN_TRADES, 100)

    def test_run_without_execute_refuses_and_touches_nothing(self):
        self.assertEqual(S5.main(["x", "run"]), 2)
        self.assertEqual(hashlib.sha256(open(PROJECT_LEDGER, "rb").read()).hexdigest(), REAL_LEDGER)

    def test_source_has_no_informational_unlock_or_risk_references(self):
        src = open(S5.__file__).read()
        for n in ast.walk(ast.parse(src)):
            if isinstance(n, ast.keyword):
                self.assertNotEqual(n.arg, "informational")
        for bad in ("src.risk", "pinned_dataset", "holdout_unlock", "mt5", "telegram"):
            self.assertNotIn(bad, src)
        self.assertNotIn(S5.SPLIT, S5.INFORMATIONAL_SPLITS)

    def test_code_hash_covers_engine_strategies_explore_and_both_scripts(self):
        src = open(S5.__file__).read()
        body = src[src.index("def code_hash"):src.index("class _CostShim")]
        for needle in ("src/backtester", "src/strategies", "src/explore", "scripts/phase3_run.py", "scripts/phase5_search.py"):
            self.assertIn(needle, body)


class Costs(unittest.TestCase):
    def test_shim_gives_the_calibrated_profile_and_delegates_everything_else(self):
        shim = S5._CostShim(costs.load_profiles())
        spec = S5.build_specs()[0]
        self.assertEqual(shim.scenarios_for(spec), ("vantage_btc_v1",))
        c = shim.run_config(spec, "vantage_btc_v1").to_dict()
        self.assertAlmostEqual(c["costs"]["commission_rate"], 0.00015)
        self.assertAlmostEqual(c["costs"]["funding_long_per_hour"], 0.182 / 8760)
        self.assertEqual(shim.SYMBOL, S5.registry.SYMBOL)                      # unknown names fall through to the registry

    def test_registry_itself_is_not_modified_by_the_script(self):
        spec = S5.registry.benchmark_trials()[0]
        self.assertEqual(S5.registry.run_config(spec, "S10F5").to_dict()["costs"]["commission_rate"], 0.0005)
        self.assertNotIsInstance(S5.registry, S5._CostShim)                                      # the real module is never replaced
        self.assertIn("S10F5", S5.registry.scenarios_for(spec))                                 # Phase 3 and 4 placeholder scenarios keep their meaning
        self.assertNotIn("vantage_btc_v1", S5.registry.scenarios_for(spec))
        self.assertEqual(S5.registry.__name__, "src.strategies.registry")


class Decision(unittest.TestCase):
    def test_candidate_needs_label_loyo_trades_and_both_controls(self):
        f = S5.is_candidate
        self.assertTrue(f("CANDIDATE", 1e-4, 150, True, True))
        self.assertTrue(f("CANDIDATE (regime-limited: bear, bull)", 1e-4, 150, True, True))
        self.assertFalse(f("CANDIDATE", -1e-5, 150, True, True))
        self.assertFalse(f("CANDIDATE", 1e-4, 99, True, True))                  # underpowered
        self.assertFalse(f("CANDIDATE", 1e-4, 150, False, True))                # does not beat the matched random gate
        self.assertFalse(f("CANDIDATE", 1e-4, 150, True, False))
        self.assertFalse(f("INCONCLUSIVE", 1.0, 1000, True, True))
        self.assertFalse(f("CANDIDATE", None, 150, True, True))
        self.assertTrue(f("CANDIDATE", 1e-4, 150, True, True, funding_ok=True))
        self.assertFalse(f("CANDIDATE", 1e-4, 150, True, True, funding_ok=False))              # a session condition whose funding-corrected return is not above zero

    def test_rollover_nights_count_exact_21_utc_crossings(self):
        import calendar
        mon = calendar.timegm((2024, 1, 1, 0, 0, 0))                                          # Monday
        r = lambda d, h, m=0: mon + d * 86400 + h * 3600 + m * 60
        self.assertEqual(S5.rollover_nights(r(0, 20), r(0, 22)), [0])                          # Monday 20:00 to 22:00 crosses Monday's rollover
        self.assertEqual(S5.rollover_nights(r(0, 21), r(0, 23)), [])                           # entry exactly at the rollover is not charged
        self.assertEqual(S5.rollover_nights(r(0, 20), r(0, 21)), [])                           # exit exactly at the rollover is not charged
        self.assertEqual(S5.rollover_nights(r(0, 21, 1), r(2, 21, 1)), [1, 2])                 # Tue and Wed nights; Monday's was already past at entry
        self.assertEqual(S5.rollover_nights(r(0, 8), r(0, 20)), [])                            # intraday flat before the rollover: never crosses
        self.assertEqual(S5.rollover_nights(r(4, 20), r(7, 8)), [4, 5, 6])                    # Fri, Sat, Sun nights

    def test_funding_columns_weights_and_corrected_return(self):
        import calendar
        mon = calendar.timegm((2024, 1, 1, 0, 0, 0))
        day0 = mon // 86400
        wed_in, wed_out = mon + 2 * 86400 + 20 * 3600, mon + 2 * 86400 + 22 * 3600           # crosses Wednesday's rollover, 2 h held
        sat_in, sat_out = mon + 5 * 86400 + 20 * 3600, mon + 5 * 86400 + 22 * 3600           # crosses Saturday's rollover (not charged)
        rec = {"days": [day0 + i for i in range(8)], "equity": [10000.0] * 8, "trades": [[wed_in, wed_out, 10000.0], [sat_in, sat_out, 10000.0]]}
        f = S5.funding_columns(rec, 18.2)
        self.assertAlmostEqual(f["single_wed"], 0.0007 * 100.0, places=9)                      # one charged night on 10,000 of notional: 0.07 pp
        self.assertAlmostEqual(f["triple_wed"], 0.0021 * 100.0, places=9)
        self.assertAlmostEqual(f["engine_hourly"], 2 * (0.182 / 8760.0) * 2 * 100.0, places=9)
        fc = S5.funding_corrected(0.05, f)
        self.assertAlmostEqual(fc["single_wed"], 5.0 + f["engine_hourly"] - f["single_wed"], places=9)
        self.assertEqual(fc["worst"], min(fc["single_wed"], fc["triple_wed"]))
        self.assertLess(fc["triple_wed"], fc["single_wed"])
        self.assertIsNone(S5.funding_columns({"days": [], "equity": [], "trades": []}, 18.2))
        self.assertIsNone(S5.funding_corrected(0.1, None))

    def test_time_in_market_merges_overlapping_legs_and_clips_to_the_window(self):
        self.assertAlmostEqual(S5.time_in_market([[0, 50, 1.0], [25, 75, 1.0], [200, 250, 1.0]], 0, 1000), 125 / 1000.0)
        self.assertAlmostEqual(S5.time_in_market([[0, 100, 1.0]], 50, 150), 0.5)
        self.assertEqual(S5.time_in_market([], 0, 100), 0.0)

    def test_permutation_null_is_deterministic_and_sensible(self):
        none = [0.01, -0.02, 0.03, 0.0, -0.01, 0.02, 0.0, -0.03] * 10
        good = [0.03 if r > 0 else 0.0 for r in none]                                          # picked only the winning days
        bad = [-0.03 if r < 0 else 0.0 for r in none]
        p_good = S5.perm_null(good, none, 400, 1)
        p_bad = S5.perm_null(bad, none, 400, 1)
        self.assertLess(p_good, 0.05)
        self.assertGreater(p_bad, 0.95)
        self.assertEqual(S5.perm_null(good, none, 400, 1), p_good)
        self.assertIsNone(S5.perm_null([0.0] * 5, none[:5], 10, 1))
        self.assertIsNone(S5.perm_null([0.1], [0.1, 0.2], 10, 1))

    def test_stress_drag_is_first_order_and_uses_stored_notionals(self):
        rec = {"days": [100, 101, 102], "equity": [10000.0, 10000.0, 10000.0], "trades": [[100 * 86400 + 5, 100 * 86400 + 900, 10000.0], [101 * 86400, 101 * 86400 + 60, 5000.0]]}
        self.assertAlmostEqual(S5.stress_drag(rec, 3.0), 3.0 / 1e4 * (1.0 + 0.5) * 100.0, places=9)
        self.assertIsNone(S5.stress_drag({"days": [], "equity": [], "trades": []}, 3.0))


class EndToEnd(unittest.TestCase):
    def setUp(self):
        from tests.explore.test_runner import Scratch
        self.sc = Scratch("setUp")
        self.sc.setUp()
        self.out = os.path.join(self.sc.d, "phase5", "results.jsonl")
        self.n0 = len(self.sc.lines())

    def tearDown(self):
        self.sc.tearDown()
        S5.STATE["fractions"] = None
        S5.STATE["fractions_dan2"] = None

    def go(self, *extra):
        with mock.patch.object(S5, "real_paths", return_value=self.sc.paths), mock.patch.object(S5, "RESULTS", self.out):
            buf = io.StringIO()
            with contextlib.redirect_stdout(buf):
                rc = S5.main(["x", "run", "--execute"] + list(extra))
        return rc, buf.getvalue()

    def test_registers_runs_all_126_with_the_calibrated_costs_resumes_and_analyzes(self):
        rc, out = self.go()
        self.assertEqual(rc, 0)
        self.assertIn("caffeinate -i", out)
        self.assertIn("measured open fractions", out)
        lines = self.sc.lines()
        self.assertEqual(len(lines), self.n0 + 1 + S5.CAP)
        reg = [e for e in lines if e.get("event") == S5.EVENT]
        self.assertEqual(len(reg), 1)
        r = reg[0]
        self.assertEqual((r["phase"], r["cap"], r["cost_profile"]), (5, 126, "vantage_btc_v1"))
        for k in ("plan_sha256", "configs_sha256", "code_sha256", "cost_profiles_sha256", "macro_history_sha256"):
            self.assertRegex(r[k], r"^[0-9a-f]{64}$")
        self.assertEqual(r["code_sha256"], S5.code_hash())
        self.assertEqual(set(r["gate_fractions"]), set(conditions.CONDITION_IDS))
        gf = r["gate_fractions"]
        self.assertTrue(all(0.0 <= v <= 1.0 for v in gf.values()))
        self.assertLessEqual(gf["S_asia"] + gf["S_london"] + gf["S_overlap"] + gf["S_evening"], 1.0 + 1e-9)       # the session windows are disjoint
        self.assertAlmostEqual(gf["D_mon"] + gf["D_midweek"] + gf["D_fri"] + gf["D_weekend"], 1.0, places=9)        # the weekday groups partition the week
        runs = [e for e in lines if e.get("event") == "run" and e.get("split") == S5.SPLIT]
        self.assertEqual(len(runs), 126)
        self.assertTrue(all("informational" not in e and not e.get("crashed") for e in runs))
        self.assertLess(r["idx"], min(e["idx"] for e in runs))                    # registration precedes every run
        for e in runs:
            self.assertAlmostEqual(e["config"]["costs"]["commission_rate"], 0.00015)            # the calibrated numbers are in every ledger row
            self.assertAlmostEqual(e["config"]["costs"]["funding_long_per_hour"], 0.182 / 8760)
        led = Ledger(self.sc.ledger, create=False)
        self.assertEqual(led.informational_count(), 0)        # the private informational replay row is not in the public ledger
        self.assertTrue(led.verify()[0])
        with open(self.out) as fh:
            res = [json.loads(x) for x in fh]
        runlines = [x for x in res if x.get("type") == "run"]
        self.assertEqual(len(runlines), 126)
        self.assertEqual({x["scenario"] for x in runlines}, {"vantage_btc_v1"})          # the cost label travels with every result
        rc2, _ = self.go()
        self.assertEqual(rc2, 0)
        self.assertEqual(len(self.sc.lines()), self.n0 + 1 + S5.CAP)                       # resume: nothing re-run
        g2 = r["gate_fractions_dan2"]
        self.assertEqual(set(g2), set(S5.DAN2_CONDITIONS))
        self.assertTrue(all(0.0 <= v <= 1.0 for v in g2.values()))
        self.assertAlmostEqual(g2["D_mon"] + g2["D_midweek"] + g2["D_fri"], 1.0, places=9)                       # within the strategy's own minutes the weekday groups partition them
        self.assertAlmostEqual(g2["S_london"] + g2["S_overlap"], 1.0, places=9)                                   # and so do its two session halves (08-12 and 12-17)
        a = S5.analyze(self.out, self.sc.ledger, boot=200, perms=50)
        self.assertEqual(a["integrity"]["results_runs"], 126)
        self.assertEqual(a["integrity"]["ledger_only"], [])
        self.assertEqual(a["gate_fractions_dan2"], g2)
        for sid, c in a["configs"].items():
            self.assertIn("funding_pp", c)
            self.assertIn("time_in_market", c)
        for row in a["controls"]:
            self.assertIn("none_trades", row)
            self.assertIn("matched_time_in_market", row)
            self.assertIn("perm_p_vs_none", row)
        self.assertEqual(a["n_configs"], 126)
        self.assertEqual(len(a["controls"]), 61)                                           # every conditional config has both controls
        self.assertEqual(a["n_total_trials"], 207 + 126)
        self.assertEqual(a["gate_fractions"], r["gate_fractions"])
        for sid, c in a["configs"].items():
            self.assertIn("candidate", c)
            if sid.endswith("@none") or "@rnd_" in sid:
                self.assertFalse(c["candidate"])
        rep = os.path.join(self.sc.d, "r.md")
        S5.write_report(a, rep)
        txt = open(rep).read()
        for needle in ("Candidates", "Condition tests against their controls", "Per condition", "Per-year picture", "vantage_btc_v1 (status UNVERIFIED)",
                       "Exposure beside each control", "matched on hours, not on entries", "21:00 UTC rollover", "UNTESTABLE", "does not mean 'no edge'", "Integrity: plan hash re-verified",
                       "spread-versus-volatility", "Perm p"):
            self.assertIn(needle, txt)
        self.assertIn("p5dan2@S_london", txt)

    def test_analyze_refuses_a_changed_code_hash_unless_skipped_and_then_says_so(self):
        self.assertEqual(self.go()[0], 0)
        with mock.patch.object(S5, "code_hash", return_value="e" * 64):
            with self.assertRaises(SystemExit) as c:
                S5.analyze(self.out, self.sc.ledger, boot=50, perms=5)
            self.assertIn("rule code changed", str(c.exception))
            a = S5.analyze(self.out, self.sc.ledger, boot=50, perms=5, skip_code_check=True)
        self.assertTrue(a["integrity"]["code_check_skipped"])
        self.assertIn("CODE HASH DIFFERS", a["integrity"]["warnings"][0])
        rep = os.path.join(self.sc.d, "r2.md")
        S5.write_report(a, rep)
        self.assertIn("**WARNING: CODE HASH DIFFERS", open(rep).read())

    def test_analyze_refuses_a_changed_plan_a_missing_registration_and_a_result_with_no_ledger_line(self):
        self.assertEqual(self.go()[0], 0)
        with mock.patch.object(S5, "check_plan", side_effect=S5.P3.GuardError("SEARCH PLAN HASH MISMATCH")):
            with self.assertRaises(SystemExit) as c:
                S5.analyze(self.out, self.sc.ledger, boot=50, perms=5)
        self.assertIn("PLAN HASH MISMATCH", str(c.exception))
        with open(self.out) as fh:                                                         # a forged result: ledger_hash that is not in the ledger
            lines = [json.loads(x) for x in fh]
        for x in lines:
            if x.get("type") == "run":
                x["ledger_hash"] = "0" * 64
                break
        forged = os.path.join(self.sc.d, "forged.jsonl")
        with open(forged, "w") as fh:
            fh.write("\n".join(json.dumps(x) for x in lines) + "\n")
        with self.assertRaises(SystemExit) as c:
            S5.analyze(forged, self.sc.ledger, boot=50, perms=5)
        self.assertIn("no matching ledger line", str(c.exception))
        empty = os.path.join(self.sc.d, "empty_ledger_results.jsonl")
        with mock.patch.object(S5.P3, "_load_results", return_value=(lines[0], {}, {}, None)):
            led = Ledger(self.sc.ledger, create=False)
            with mock.patch.object(Ledger, "entries", return_value=[e for e in led.entries() if e.get("event") != S5.EVENT]):
                with self.assertRaises(SystemExit) as c:
                    S5.analyze(empty, self.sc.ledger, boot=50, perms=5)
        self.assertIn("no Phase 5 registration", str(c.exception))

    def test_new_output_is_refused_once_any_phase5_run_is_in_the_ledger(self):
        self.assertEqual(self.go()[0], 0)
        n = len(self.sc.lines())
        other = os.path.join(self.sc.d, "other_results.jsonl")
        with self.assertRaises(SystemExit) as c:
            self.go("--new-output", other)
        self.assertIn("--new-output is refused", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)
        self.assertFalse(os.path.exists(other))

    def test_a_missing_results_file_is_refused_when_runs_are_already_in_the_ledger(self):
        self.assertEqual(self.go()[0], 0)
        n = len(self.sc.lines())
        os.remove(self.out)
        with self.assertRaises(SystemExit) as c:
            self.go()
        self.assertIn("results file", str(c.exception))
        self.assertIn("missing", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)
        self.assertFalse(os.path.exists(self.out))

    def test_remaining_runs_are_clamped_at_zero_in_the_cap_check(self):
        self.assertEqual(self.go()[0], 0)
        n = len(self.sc.lines())
        ph = S5.check_plan()
        # 126 runs are in the ledger; with CAP patched to 100 the remainder would be -26. Unclamped: 126 - 26 = 100 <= 110 would pass (lenient). Clamped to 0: 126 > 110 refuses.
        with mock.patch.object(S5, "CAP", 100), mock.patch.object(S5, "check_plan", return_value=ph), mock.patch.object(S5, "BASELINE_TRIALS", 207), \
                mock.patch.object(S5, "CAP_TOTAL_NEW", 110):
            with self.assertRaises(SystemExit) as c:
                self.go()
        self.assertIn("cap", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)

    def test_a_crash_is_counted_never_retried_silently_and_retry_reruns_only_that_config(self):
        calls = {"n": 0, "on": True}
        real = S5.ConditionGated

        class flaky(real):                                                                  # the 5th strategy built raises inside the engine run (a recorded, counted crash)
            def __init__(self, *a, **k):
                super().__init__(*a, **k)
                calls["n"] += 1
                self._boom = calls["on"] and calls["n"] == 5

            def on_bar(self, view, ctx):
                if self._boom:
                    raise RuntimeError("synthetic strategy crash")
                super().on_bar(view, ctx)
        with mock.patch.object(S5, "ConditionGated", flaky):
            self.assertEqual(self.go()[0], 0)
        lines = self.sc.lines()
        crashed = [e for e in lines if e.get("event") == "run" and e.get("split") == S5.SPLIT and e.get("crashed")]
        good = [e for e in lines if e.get("event") == "run" and e.get("split") == S5.SPLIT and not e.get("crashed")]
        self.assertEqual((len(crashed), len(good)), (1, 125))                              # the crash IS a counted trial
        with open(self.out) as fh:
            res = [json.loads(x) for x in fh]
        self.assertEqual([x["type"] for x in res].count("crash"), 1)
        n = len(self.sc.lines())
        calls["on"] = False
        with mock.patch.object(S5, "ConditionGated", flaky):
            self.assertEqual(self.go()[0], 0)                                              # plain resume: nothing re-run, the crash stays a crash
        self.assertEqual(len(self.sc.lines()), n)
        a = S5.analyze(self.out, self.sc.ledger, boot=50, perms=5)
        self.assertEqual(len(a["crashed"]), 1)
        self.assertEqual(a["n_configs"], 125)
        self.assertEqual(a["crash_details"][0]["error"].split(":")[0], "RuntimeError")
        with mock.patch.object(S5, "ConditionGated", flaky):
            self.assertEqual(self.go("--retry-crashes")[0], 0)                             # only the crashed config is re-run, as a NEW counted trial
        self.assertEqual(len(self.sc.lines()), n + 1)
        a2 = S5.analyze(self.out, self.sc.ledger, boot=50, perms=5)
        self.assertEqual((a2["n_configs"], len(a2["crashed"])), (126, 0))

    def test_first_ctrl_c_finishes_the_current_run_then_stops_and_resume_completes(self):
        import signal as sig
        seen = {"n": 0}
        real = S5.ConditionGated

        def interrupting(inner, gate, hold):
            seen["n"] += 1
            if seen["n"] == 3:
                os.kill(os.getpid(), sig.SIGINT)                                           # the handler only sets a flag; this run must still complete
            return real(inner, gate, hold)
        before = sig.getsignal(sig.SIGINT)
        with mock.patch.object(S5, "ConditionGated", interrupting):
            rc, out = self.go()
        self.assertEqual(rc, 0)
        self.assertIs(sig.getsignal(sig.SIGINT), before)                                   # the previous handler is restored
        self.assertIn("will FINISH and be recorded", out)
        self.assertIn("stopping before", out)
        runs = [e for e in self.sc.lines() if e.get("event") == "run" and e.get("split") == S5.SPLIT]
        self.assertEqual(len(runs), 3)                                                     # the third run finished and was ledgered; no fourth started
        self.assertEqual(self.go()[0], 0)
        runs = [e for e in self.sc.lines() if e.get("event") == "run" and e.get("split") == S5.SPLIT]
        self.assertEqual(len(runs), 126)                                                   # resume: exactly the rest, no duplicates, no orphans
        a = S5.analyze(self.out, self.sc.ledger, boot=50, perms=5)
        self.assertEqual((a["n_configs"], a["orphans"], a["integrity"]["ledger_only"]), (126, [], []))

    def test_stoppable_hands_out_specs_until_stopped_and_banner_text_matches_behaviour(self):
        st = S5._Stoppable([type("S", (), {"strategy_id": str(i)})() for i in range(5)])
        got = []
        for s in st:
            got.append(s.strategy_id)
            if len(got) == 2:
                st.stop = True
        self.assertEqual(got, ["0", "1"])
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            S5.banner("x.jsonl", type("P", (), {"flock": None})())
        t = buf.getvalue()
        self.assertIn("Ctrl-C ONCE: the current run finishes and is recorded", t)
        self.assertIn("Ctrl-C TWICE aborts now", t)
        self.assertNotIn("about 1 to 2 hours", t)
        self.assertIn("ABOUT 10 HOURS", t)

    def test_a_different_registered_plan_or_changed_code_refuses_and_writes_nothing(self):
        led = Ledger(self.sc.ledger, create=False, anchor_path=self.sc.anchor, auto_anchor=self.sc.anchor)
        led.append({"event": S5.EVENT, "phase": 5, "plan_sha256": "0" * 64, "code_sha256": S5.code_hash()})
        n = len(self.sc.lines())
        with self.assertRaises(SystemExit) as c:
            self.go()
        self.assertIn("DIFFERENT plan", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)
        self.assertFalse(os.path.exists(self.out))

    def test_changed_rule_code_after_registration_refuses(self):
        self.assertEqual(self.go()[0], 0)
        n = len(self.sc.lines())
        with mock.patch.object(S5, "code_hash", return_value="f" * 64):
            with self.assertRaises(SystemExit) as c:
                self.go()
        self.assertIn("rule code changed", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)

    def test_trial_cap_refuses_before_any_write(self):
        n = len(self.sc.lines())
        with mock.patch.object(S5, "BASELINE_TRIALS", 0), mock.patch.object(S5, "CAP_TOTAL_NEW", 250):       # 207 existing + 126 would be 333 > 250
            with self.assertRaises(SystemExit) as c:
                self.go()
        self.assertIn("cap", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)

    def test_changed_open_fractions_after_registration_refuse(self):
        self.assertEqual(self.go()[0], 0)
        led = Ledger(self.sc.ledger, create=False)
        n = len(self.sc.lines())
        real = S5.measure_both

        def shifted(*a, **k):
            f, t, f2, t2 = real(*a, **k)
            f["S_asia"] += 0.01
            return f, t, f2, t2

        def shifted_dan2(*a, **k):
            f, t, f2, t2 = real(*a, **k)
            f2["S_london"] += 0.01
            return f, t, f2, t2
        with mock.patch.object(S5, "measure_both", shifted):
            with self.assertRaises(SystemExit) as c:
                self.go()
        self.assertIn("open fractions", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)
        with mock.patch.object(S5, "measure_both", shifted_dan2):
            with self.assertRaises(SystemExit) as c:
                self.go()
        self.assertIn("Dan Strat open fractions", str(c.exception))
        self.assertEqual(len(self.sc.lines()), n)


if __name__ == "__main__":
    unittest.main()
