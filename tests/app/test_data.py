"""Data-layer tests for app/data.py: parsing, malformed input, derived series, and agreement with the Phase 3 analysis."""
import hashlib
import json
import os
import tempfile
import unittest

from app import data
from app.data import Store, day_to_iso, describe, drawdown_series, eval_curve, scenario_text, year_returns
from src.strategies import stats

REAL = os.path.exists(data.RESULTS) and os.path.exists(data.ANALYSIS)


def _write(path, lines):
    with open(path, "w") as fh:
        for ln in lines:
            fh.write((ln if isinstance(ln, str) else json.dumps(ln)) + "\n")


def _run(sid="sma@N50", scn="S10F5", n=10, start=17890, params=None, trades=None):
    days = list(range(start, start + n))
    eq = [10000.0 * (1.01 ** i) for i in range(n)]
    return {"type": "run", "strategy_id": sid, "family": sid.split("@")[0], "scenario": scn, "params": params or {"n": 50},
            "n_trades": 1, "days": days, "equity": eq, "trades": trades if trades is not None else [[1514764860, 1514851260, 5000.0]]}


class SeriesMaths(unittest.TestCase):
    def test_eval_curve_starts_at_eval_day_and_compounds(self):
        d, c = eval_curve([17895, 17896, 17897, 17898], [100.0, 110.0, 121.0, 133.1])
        self.assertEqual(d, [17897, 17898])
        self.assertAlmostEqual(c[0], 100.0 * (121.0 / 110.0), places=9)
        self.assertAlmostEqual(c[1], 100.0 * (121.0 / 110.0) * (133.1 / 121.0), places=9)

    def test_eval_curve_handles_empty_short_and_bad_values(self):
        self.assertEqual(eval_curve([], []), ([], []))
        self.assertEqual(eval_curve([17897], [1.0]), ([], []))
        self.assertEqual(eval_curve([17897, 17898], [0.0, 5.0]), ([], []))           # previous value not positive: skipped
        self.assertEqual(eval_curve([17897, 17898], [None, 5.0]), ([], []))
        self.assertEqual(eval_curve([17897, 17898, 17899], [1.0], 0), ([], []))      # ragged lengths do not raise

    def test_drawdown_matches_stats_max_drawdown(self):
        curve = [100.0, 120.0, 90.0, 95.0, 130.0, 65.0, 70.0]
        self.assertAlmostEqual(max(drawdown_series(curve)), stats.max_drawdown(curve), places=12)
        self.assertEqual(drawdown_series([]), [])
        self.assertEqual(drawdown_series([100.0, 110.0])[0], 0.0)

    def test_year_returns_chain_across_years(self):
        d0 = 17897                                      # 2019-01-01
        days = [d0, d0 + 1, d0 + 365, d0 + 366]         # 2019-01-01, 02, 2020-01-01, 02
        yr = year_returns(days, [110.0, 121.0, 133.1, 146.41])
        self.assertAlmostEqual(yr["2019"], 121.0 / 100.0 - 1.0, places=9)
        self.assertAlmostEqual(yr["2020"], 146.41 / 121.0 - 1.0, places=9)
        self.assertIsNone(yr["2023"])

    def test_text_helpers(self):
        self.assertEqual(day_to_iso(17897), "2019-01-01")
        self.assertIn("10 bps", scenario_text("S10F5"))
        self.assertEqual(scenario_text("weird"), "weird")
        self.assertEqual(data.primary_scenario("v1c@x"), "S10F0")
        self.assertEqual(data.primary_scenario("sma@N50"), "S10F5")
        self.assertIn("50-day", describe("sma@N50", {"n": 50}))
        self.assertEqual(describe("sma@N50", None), data.FAMILY_NAMES["sma"])        # missing params: no exception
        self.assertEqual(describe("mystery@x", {}), "mystery")

    def test_clean_removes_non_finite(self):
        self.assertEqual(data._clean({"a": float("nan"), "b": [float("inf"), 1.0]}), {"a": None, "b": [None, 1.0]})
        self.assertIsNone(data._num(True))
        self.assertIsNone(data._num("1"))


class StoreParsing(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.res = os.path.join(self.tmp.name, "results.jsonl")
        self.ana = os.path.join(self.tmp.name, "analysis.json")

    def tearDown(self):
        self.tmp.cleanup()

    def test_missing_files_give_empty_not_error(self):
        s = Store(self.res, self.ana)
        self.assertEqual(s.runs_list(), [])
        self.assertIsNone(s.run_detail("sma@N50~S10F5"))
        ov = s.overview({})
        self.assertFalse(ov["hasRuns"])
        self.assertTrue(any("No analysis" in t for t in ov["headline"]))

    def test_malformed_lines_are_skipped_and_counted(self):
        _write(self.res, [{"type": "meta", "first_ts": 1514764800, "last_ts": 1759190340, "rows": 5},
                          "{not json", "[1,2,3]", "", _run(), {"type": "run", "strategy_id": 5, "scenario": "x"},
                          {"type": "crash", "strategy_id": "bad@x", "scenario": "S10F5"}, '{"type": "run", "strat'])
        s = Store(self.res, self.ana)
        rows = s.runs_list()
        self.assertEqual([r["id"] for r in rows], ["sma@N50~S10F5"])
        ov = s.overview({})
        self.assertEqual(ov["badLines"], 3)
        self.assertEqual(ov["crashes"], 1)
        self.assertEqual(ov["dataRange"]["from"][:10], "2018-01-01")

    def test_corrupt_analysis_is_ignored(self):
        _write(self.res, [_run()])
        with open(self.ana, "w") as fh:
            fh.write("{broken")
        s = Store(self.res, self.ana)
        r = s.runs_list()[0]
        self.assertIsNone(r["deflatedSharpe"])
        self.assertIsNone(r["verdict"])
        self.assertIsNotNone(r["returnRaw"])                 # computed from the recorded series

    def test_dsr_only_for_primary_scenario_and_labels_present(self):
        _write(self.res, [_run(scn="S10F5"), _run(scn="S5F5")])
        with open(self.ana, "w") as fh:
            json.dump({"n_trials_ledger": 7, "configs": {"sma@N50": {
                "label": "NULL", "gates": {"dsr": False}, "dsr": {"dsr": 0.01}, "positive_folds": 1,
                "scenarios": {"S10F5": {"sharpe_ann": 0.5}, "S5F5": {"sharpe_ann": 0.6}}}}}, fh)
        rows = {r["scenario"]: r for r in Store(self.res, self.ana).runs_list()}
        self.assertEqual(rows["S10F5"]["deflatedSharpe"], 0.01)
        self.assertEqual(rows["S10F5"]["verdict"], "NULL")
        self.assertIsNone(rows["S5F5"]["deflatedSharpe"])
        self.assertIsNone(rows["S5F5"]["verdict"])
        self.assertEqual(rows["S5F5"]["sharpeRaw"], 0.6)

    def test_trial_count_mismatch_warns(self):
        _write(self.res, [_run()])
        with open(self.ana, "w") as fh:
            json.dump({"n_trials_ledger": 7, "configs": {"sma@N50": {"label": "NULL", "dsr": {"dsr": 0.01}}}}, fh)
        ov = Store(self.res, self.ana).overview({"trials": {"count": 9}})
        self.assertTrue(any(t.startswith("WARNING") for t in ov["headline"]))

    def test_detail_trades_capped_and_unknown_ids(self):
        many = [["x", 1, 2], [1, 2]] + [[1514764860 + i, 1514764900 + i, 1.0] for i in range(500)]
        _write(self.res, [_run(trades=many)])
        s = Store(self.res, self.ana)
        d = s.run_detail("sma@N50~S10F5")
        self.assertEqual(len(d["trades"]), data.MAX_TRADES_SHOWN)
        self.assertEqual(d["tradesTotal"], 502)
        for bad in ("", "nope", "a~b", "../../etc/passwd", "sma@N50~", "~S10F5", "x" * 1000, None, 5, "sma@N50~S10F5~S10F5"):
            self.assertIsNone(s.run_detail(bad), repr(bad))

    def test_run_without_series_says_so(self):
        r = _run()
        r["days"], r["equity"] = [], []
        _write(self.res, [r])
        d = Store(self.res, self.ana).run_detail("sma@N50~S10F5")
        self.assertEqual(d["curve"]["days"], [])
        self.assertIsNone(d["metrics"]["returnRaw"])

    def test_cache_refreshes_when_file_changes(self):
        _write(self.res, [_run()])
        s = Store(self.res, self.ana)
        self.assertEqual(len(s.runs_list()), 1)
        _write(self.res, [_run(), _run(scn="S5F5")])
        self.assertEqual(len(s.runs_list()), 2)


class FamilyGrouping(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.res = os.path.join(self.tmp.name, "results.jsonl")
        self.ana = os.path.join(self.tmp.name, "analysis.json")
        _write(self.res, [_run("sma@N50", "S10F5"), _run("sma@N100", "S10F5", params={"n": 100}), _run("sma@N100", "S5F5", params={"n": 100}),
                          _run("v1c@a", "S10F0", params={}), _run("v1c@a_ctl", "S10F0", params={}), _run("buyhold@base", "S10F5", params={})])
        cfg = lambda lab, d, sh: {"label": lab, "dsr": {"dsr": d}, "scenarios": {"S10F5": {"sharpe_ann": sh, "total_return": 1.0},
                                                                              "S10F0": {"sharpe_ann": sh, "total_return": 1.0}}}
        with open(self.ana, "w") as fh:
            json.dump({"n_trials_ledger": 6, "configs": {
                "sma@N50": cfg("NULL", 0.01, 0.5), "sma@N100": cfg("INCONCLUSIVE", 0.30, 0.4),
                "v1c@a": cfg("NULL", 0.02, 0.1), "v1c@a_ctl": cfg("NULL", 0.90, 0.9), "buyhold@base": cfg("NULL", 0.001, 1.0)}}, fh)

    def tearDown(self):
        self.tmp.cleanup()

    def test_one_entry_per_family_primary_cost_case_only(self):
        f = Store(self.res, self.ana).families()
        fams = {x["family"]: x for x in f["families"]}
        self.assertEqual(set(fams), {"sma", "v1c", "buyhold"})
        self.assertEqual(fams["sma"]["nVariants"], 2)                      # the S5F5 run is not a variant
        self.assertTrue(all(v["isPrimary"] for x in f["families"] for v in x["variants"]))

    def test_representative_is_best_deflated_sharpe_excluding_controls(self):
        fams = {x["family"]: x for x in Store(self.res, self.ana).families()["families"]}
        self.assertEqual(fams["sma"]["representative"]["strategyId"], "sma@N100")
        self.assertEqual(fams["v1c"]["representative"]["strategyId"], "v1c@a")      # the control has a higher DSR but is not a candidate
        self.assertEqual(fams["v1c"]["nControls"], 1)
        self.assertEqual(len(fams["v1c"]["variants"]), 2)                           # the control is still listed

    def test_families_sorted_by_representative_deflated_sharpe_and_carry_selection_note(self):
        f = Store(self.res, self.ana).families()
        d = [x["representative"]["deflatedSharpe"] for x in f["families"]]
        self.assertEqual(d, sorted(d, reverse=True))
        self.assertIn("selection", f["selectionNote"])
        self.assertIn("deflated", f["selectionNote"])
        for x in f["families"]:
            self.assertTrue(x["blurb"] or x["family"] not in data.FAMILY_BLURB)

    def test_empty_store_gives_no_families(self):
        with tempfile.TemporaryDirectory() as t:
            self.assertEqual(Store(os.path.join(t, "r"), os.path.join(t, "a")).families()["families"], [])

    def test_headline_main_and_markets_present(self):
        ov = Store(self.res, self.ana).overview({"holdoutSealed": True})
        self.assertEqual(ov["nFamilies"], 3)
        self.assertEqual(ov["nVariants"], 5)
        self.assertIn("No strategy has passed", ov["headlineMain"])
        self.assertEqual([m["id"] for m in data.MARKETS if m["available"]], ["BTC"])


@unittest.skipUnless(REAL, "Phase 3 outputs not present")
class RealFamilies(unittest.TestCase):
    def test_every_primary_config_belongs_to_exactly_one_family(self):
        s = Store()
        f = s.families()["families"]
        with open(data.ANALYSIS) as fh:
            cfgs = json.load(fh)["configs"]
        self.assertEqual(sum(x["nVariants"] for x in f), len(cfgs))
        self.assertTrue(all(not x["representative"]["isControl"] for x in f))


class LedgerStatusReadOnly(unittest.TestCase):
    def test_missing_ledger_reports_failed_without_raising_or_creating(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "nope.jsonl")
            st = Store(ledger_path=p, anchor_path=os.path.join(t, "a.txt"), holdout_path=os.path.join(t, "h.json"),
                       pin_record_path=os.path.join(t, "r.txt")).ledger_status()
            self.assertEqual(st["state"], "FAILED")
            self.assertFalse(os.path.exists(p))
            self.assertEqual(os.listdir(t), [])

    def test_real_ledger_status_does_not_modify_ledger_anchor_or_pin(self):
        from src.export import ledger_status as ts
        paths = [ts.PROJECT_LEDGER, ts.PROJECT_ANCHOR, ts.PROJECT_HOLDOUT, ts.PROJECT_PIN_RECORD]
        if not all(os.path.exists(p) for p in paths):
            self.skipTest("project ledger files not present")

        def snap():
            return [(hashlib.sha256(open(p, "rb").read()).hexdigest(), os.stat(p).st_mtime_ns) for p in paths]
        before = snap()
        st = Store().ledger_status()
        self.assertEqual(st["state"], "OK")
        self.assertFalse(st["costs"]["calibrated"])
        self.assertEqual(before, snap())


@unittest.skipUnless(REAL, "Phase 3 outputs not present")
class AgreesWithPhase3Analysis(unittest.TestCase):
    """The app recomputes return, drawdown and per-year returns from the stored daily equity; they must match analysis.json."""

    @classmethod
    def setUpClass(cls):
        from tests.explore.test_runner import copy_baseline_ledger
        cls._tmp = tempfile.TemporaryDirectory()
        led = os.path.join(cls._tmp.name, "trials.jsonl")
        copy_baseline_ledger(led, os.path.join(cls._tmp.name, "anchor.txt"))      # the 207-trial state the stored analysis was computed at
        cls.store = Store(ledger_path=led)
        cls.rows = {r["strategyId"]: r for r in cls.store.runs_list() if r["isPrimary"]}
        with open(data.ANALYSIS) as fh:
            cls.cfgs = json.load(fh)["configs"]

    def test_every_primary_config_present(self):
        self.assertEqual(set(self.rows), set(self.cfgs))
        with open(data.ANALYSIS) as fh:
            expected = json.load(fh)["completeness"]["completed"]
        self.assertEqual(len(self.store.runs_list()), expected)

    def test_return_and_drawdown_match(self):
        for sid, c in self.cfgs.items():
            self.assertAlmostEqual(self.rows[sid]["returnRaw"], c["total_return"], places=7, msg=sid)
            self.assertAlmostEqual(self.rows[sid]["maxDrawdown"], c["max_drawdown"], places=7, msg=sid)

    def test_years_match_fold_returns(self):
        for sid, c in list(self.cfgs.items())[:12]:
            d = self.store.run_detail(self.rows[sid]["id"])
            for y, v in c["fold_returns"].items():
                self.assertAlmostEqual(d["yearReturns"][y], v, places=7, msg=(sid, y))

    def test_dsr_and_verdict_come_from_analysis(self):
        for sid, c in self.cfgs.items():
            self.assertEqual(self.rows[sid]["verdict"], c["label"])
            self.assertEqual(self.rows[sid]["deflatedSharpe"], c["dsr"]["dsr"])


if __name__ == "__main__":
    unittest.main()
