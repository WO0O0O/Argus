"""Phase 4 results as their own labelled group in the app: read-only, counts honest, archive hides only."""
import json
import os
import tempfile
import unittest

from app import data
from app.data import Store

P4 = os.path.exists(data.PHASE4_RESULTS) and os.path.exists(data.PHASE4_ANALYSIS) and os.path.exists(data.RESULTS)


def synth(d, with_candidate=False):
    days = list(range(17890, 18100))
    runs = os.path.join(d, "results.jsonl")
    with open(runs, "w") as fh:
        for sid, mult in (("gx@A_none", 1.001), ("gx@A_RG1", 1.002), ("gy@B_none", 0.999)):
            fh.write(json.dumps({"type": "run", "strategy_id": sid, "scenario": "S10F5", "days": days, "equity": [10000.0 * mult ** i for i in range(len(days))],
                                 "n_trades": 4, "trades": []}) + "\n")
    an = os.path.join(d, "analysis.json")
    json.dump({"n_total_trials": 333, "var_sr_trials": 0.0009, "regime_counts": [], "configs": {
        "gx@A_none": {"label": "NULL", "candidate": False, "dsr": {"dsr": 0.001}, "sharpe_ann": 0.2, "positive_folds": 2, "loyo_min_mean_daily": -0.0001},
        "gx@A_RG1": {"label": "CANDIDATE" if with_candidate else "NULL", "candidate": with_candidate, "dsr": {"dsr": 0.5}, "sharpe_ann": 0.9, "positive_folds": 6,
                     "loyo_min_mean_daily": 0.0002},
        "gy@B_none": {"label": "NULL", "candidate": False, "dsr": {"dsr": 0.0}, "sharpe_ann": -0.5, "positive_folds": 0, "loyo_min_mean_daily": -0.001}}}, open(an, "w"))
    return runs, an


class Synthetic(unittest.TestCase):
    def test_groups_by_family_picks_best_deflated_and_counts_candidates(self):
        with tempfile.TemporaryDirectory() as d:
            runs, an = synth(d, with_candidate=True)
            s = Store(results_path=os.path.join(d, "none.jsonl"), analysis_path=os.path.join(d, "none.json"), phase4_path=runs, phase4_analysis_path=an,
                      archive_path=os.path.join(d, "arch.json"), exploratory_path=os.path.join(d, "e.jsonl"))
            p = s.phase4()
            self.assertTrue(p["present"])
            self.assertEqual((p["nConfigs"], p["nCandidates"]), (3, 1))
            fams = {f["family"]: f for f in p["families"]}
            self.assertEqual(fams["gx"]["representative"]["strategyId"], "gx@A_RG1")          # best deflated Sharpe of the family
            self.assertEqual(fams["gx"]["nVariants"], 2)
            self.assertIn("selection", p["note"])
            self.assertIn("counted trial", p["note"])
            det = s.run_detail("gx@A_RG1~S10F5")
            self.assertEqual(det["group"], "phase4")
            self.assertFalse(det["exploratory"])
            self.assertEqual(det["verdict"], "CANDIDATE")
            self.assertTrue(det["curve"]["days"])
            self.assertEqual(det["metrics"]["sharpeRaw"], 0.9)

    def test_missing_phase4_files_give_a_plain_empty_group(self):
        with tempfile.TemporaryDirectory() as d:
            s = Store(phase4_path=os.path.join(d, "x"), phase4_analysis_path=os.path.join(d, "y"), results_path=os.path.join(d, "a"),
                      analysis_path=os.path.join(d, "b"), exploratory_path=os.path.join(d, "c"))
            self.assertEqual(s.phase4()["present"], False)
            self.assertIsNone(s.run_detail("gx@A_none~S10F5"))

    def test_archive_flags_but_never_removes(self):
        with tempfile.TemporaryDirectory() as d:
            runs, an = synth(d)
            arch = os.path.join(d, "arch.json")
            json.dump({"status": "x", "archived": {"gy": {"date": "2026-11-11", "reason": "null"}}}, open(arch, "w"))
            kw = dict(results_path=os.path.join(d, "n"), analysis_path=os.path.join(d, "m"), phase4_path=runs, phase4_analysis_path=an,
                      exploratory_path=os.path.join(d, "e"))
            with_a = Store(archive_path=arch, **kw).phase4()
            without = Store(archive_path=os.path.join(d, "none.json"), **kw).phase4()
            self.assertEqual([f["family"] for f in with_a["families"]], [f["family"] for f in without["families"]])
            self.assertEqual(sum(f["nVariants"] for f in with_a["families"]), 3)
            self.assertTrue([f for f in with_a["families"] if f["family"] == "gy"][0]["archived"])
            self.assertFalse([f for f in without["families"] if f["family"] == "gy"][0]["archived"])


@unittest.skipUnless(P4, "Phase 4 outputs not present")
class RealPhase4(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s = Store()
        cls.p = cls.s.phase4()
        with open(data.PHASE4_ANALYSIS) as fh:
            cls.a = json.load(fh)

    def test_126_configs_six_families_and_counts_match_the_analysis(self):
        self.assertEqual(self.p["nConfigs"], 126)
        self.assertEqual(len(self.a["configs"]), 126)
        self.assertEqual(sorted(f["family"] for f in self.p["families"]), ["gbol", "gdan2", "gmom", "grev", "grsi2", "gv1a"])
        self.assertEqual(sum(f["nVariants"] for f in self.p["families"]), 126)
        self.assertEqual(self.p["nCandidates"], sum(1 for c in self.a["configs"].values() if c["candidate"]))
        self.assertEqual(self.p["labels"], {k: sum(1 for c in self.a["configs"].values() if c["label"] == k) for k in set(c["label"] for c in self.a["configs"].values())})

    def test_deflated_figures_equal_stats_dsr_at_the_live_trial_count(self):
        """Never skipped: the expected value is recomputed with the same formula at the CURRENT ledger count, so it keeps testing as the ledger grows."""
        from src.strategies import stats
        live = self.p["liveTrials"]
        self.assertIsNotNone(live)
        runs = {}
        with open(data.PHASE4_RESULTS) as fh:
            for line in fh:
                r = json.loads(line)
                if r.get("type") == "run":
                    runs[r["strategy_id"]] = r
        n = 0
        for f in self.p["families"]:
            for v in f["variants"]:
                rets = data.eval_returns(runs[v["strategyId"]]["days"], runs[v["strategyId"]]["equity"])
                want = stats.dsr(rets, self.a["var_sr_trials"], live)["dsr"]
                self.assertAlmostEqual(v["deflatedSharpe"], want, places=10, msg=v["strategyId"])
                n += 1
        self.assertEqual(n, 126)
        if live == self.a["n_total_trials"]:                              # at the analysis count it must also equal the stored figure
            for f in self.p["families"]:
                for v in f["variants"]:
                    self.assertAlmostEqual(v["deflatedSharpe"], self.a["configs"][v["strategyId"]]["dsr"]["dsr"], places=10)

    def test_losing_null_families_are_archived_and_inconclusive_ones_are_not(self):
        arch = {f["family"]: bool(f["archived"]) for f in self.p["families"]}
        for fam in ("gdan2", "gv1a", "grsi2", "gbol"):
            self.assertTrue(arch[fam], fam)
        for fam in ("grev", "gmom"):
            self.assertFalse(arch[fam], fam)
        for f in self.p["families"]:
            if f["archived"]:
                self.assertFalse(any(v["verdict"] != "NULL" for v in f["variants"]), f["family"])      # only all-NULL families are archived

    def test_phase3_views_are_unchanged_by_phase4(self):
        self.assertEqual(len(self.s.families()["families"]), 9)
        self.assertEqual(sum(f["nVariants"] for f in self.s.families()["families"]), 46)
        self.assertEqual(len(self.s.runs_list()), 207)
        self.assertTrue(any("Phase 4 regime search" in t for t in self.s.overview({"holdoutSealed": True})["headline"]))

    def test_a_phase4_run_opens_with_series_gates_and_regimes(self):
        rid = self.p["families"][0]["representative"]["id"]
        d = self.s.run_detail(rid)
        self.assertEqual(d["group"], "phase4")
        self.assertTrue(d["curve"]["days"])
        self.assertIsNotNone(d["gates"])
        self.assertIsNotNone(d["regimes"])


class Static(unittest.TestCase):
    def test_front_end_labels_the_group_and_shows_trial_counts(self):
        js = open(os.path.join(os.path.dirname(data.__file__), "static", "app.js")).read()
        for needle in ("/api/phase4", "Phase 4 regime search", "Trials counted in the ledger now", "Candidates:", "Show archived"):
            self.assertIn(needle, js)


if __name__ == "__main__":
    unittest.main()
