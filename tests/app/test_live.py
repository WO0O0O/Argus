"""Live deflation (recomputed at the CURRENT ledger trial count) and page-started explorations. Uses COPIES of the ledger."""
import json
import os
import shutil
import tempfile
import unittest

from app import data
from app.data import Store
from src.backtester import Ledger

REAL = os.path.exists(data.RESULTS) and os.path.exists(data.ANALYSIS)


@unittest.skipUnless(REAL, "Phase 3 outputs not present")
class LiveDeflationAndExplorations(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.led = os.path.join(self.tmp.name, "trials.jsonl")
        from tests.explore.test_runner import copy_baseline_ledger
        copy_baseline_ledger(self.led, os.path.join(self.tmp.name, "anchor.txt"))
        self.expl = os.path.join(self.tmp.name, "expl.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def test_live_deflation_matches_analysis_at_same_count_and_tightens_when_trials_grow(self):
        s = Store(ledger_path=self.led, exploratory_path=self.expl)
        rows = {r["strategyId"]: r for r in s.runs_list() if r["isPrimary"]}
        self.assertIsNotNone(s._deflation()[0])
        with open(data.ANALYSIS) as fh:
            a = json.load(fh)
        n = a["n_trials_ledger"]
        self.assertEqual(s._deflation()[1], n)
        for sid, c in a["configs"].items():
            self.assertAlmostEqual(rows[sid]["deflatedSharpe"], c["dsr"]["dsr"], places=12, msg=sid)
        before = rows["sma@N50"]["deflatedSharpe"]
        led = Ledger(self.led)                                  # a COPY: add 40 counted trials
        for i in range(40):
            led.append({"event": "run", "strategy_id": "x@%d" % i, "family": "x", "params": {}, "split": "exploratory",
                        "trial_key": "k%d" % i, "config_hash": "c%d" % i})
        s2 = Store(ledger_path=self.led, exploratory_path=self.expl)
        after = [r for r in s2.runs_list() if r["id"] == "sma@N50~S10F5"][0]["deflatedSharpe"]
        self.assertEqual(s2._deflation()[1], n + 40)
        self.assertLess(after, before)                          # more trials, stricter correction
        ov = s2.overview({"trials": {"count": n + 40}, "holdoutSealed": True})
        self.assertEqual(ov["dsrTrials"], n + 40)
        self.assertFalse(any(t.startswith("WARNING") for t in ov["headline"]))

    def test_explorations_are_separate_labelled_and_never_become_families(self):
        days = list(range(17890, 17990))
        line = {"type": "run", "label": "EXPLORATORY", "hypothesis": "Test hypothesis for the page.", "strategy_id": "sma@E_n20",
                "family": "sma", "scenario": "S10F5", "split": "exploratory", "params": {"n": 20}, "trial_index": 208, "n_trades": 3,
                "days": days, "equity": [10000.0 * 1.003 ** i for i in range(100)], "trades": [[1514764860, 1514851260, 5.0]],
                "started_utc": "2026-11-05T01:00:00Z"}
        with open(self.expl, "w") as fh:
            fh.write(json.dumps(line) + "\n")
        s = Store(ledger_path=self.led, exploratory_path=self.expl)
        ex = s.explorations()["explorations"]
        self.assertEqual(len(ex), 1)
        self.assertEqual(ex[0]["verdict"], "EXPLORATORY")
        self.assertIn("Test hypothesis", ex[0]["hypothesis"])
        self.assertIsNotNone(ex[0]["deflatedSharpe"])
        fams = {f["family"]: f for f in s.families()["families"]}
        self.assertEqual(fams["sma"]["nVariants"], 3)           # explorations are not variants of the pre-registered set
        d = s.run_detail("sma@E_n20~S10F5")
        self.assertTrue(d["exploratory"])
        self.assertEqual(d["verdict"], "EXPLORATORY")
        self.assertEqual(d["trialIndex"], 208)
        self.assertIsNone(Store(exploratory_path=os.path.join(self.tmp.name, "none.jsonl")).run_detail("sma@E_n20~S10F5"))

    def test_unreadable_ledger_shows_a_visible_warning_not_a_silent_fallback(self):
        with open(self.led, "w") as fh:
            fh.write("this is not a ledger\n")
        ov = Store(ledger_path=self.led, exploratory_path=self.expl).overview({"holdoutSealed": True})
        self.assertTrue(ov["liveDeflationWarning"])
        self.assertTrue(any(t.startswith("WARNING") and "ledger could not be read" in t for t in ov["headline"]))
        ok = Store(ledger_path=os.path.join(self.tmp.name, "absent.jsonl"), exploratory_path=self.expl).overview({"holdoutSealed": True})
        self.assertTrue(ok["liveDeflationWarning"])

    def test_two_exploratory_lines_with_the_same_id_do_not_overwrite_each_other(self):
        days = list(range(17890, 17990))

        def line(idx, mult):
            return json.dumps({"type": "run", "label": "EXPLORATORY", "hypothesis": "h%d long enough" % idx, "strategy_id": "sma@E_n20",
                               "family": "sma", "scenario": "S10F5", "split": "exploratory", "params": {"n": 20}, "trial_index": idx,
                               "n_trades": 1, "days": days, "equity": [10000.0 * mult ** i for i in range(100)], "trades": []})
        with open(self.expl, "w") as fh:
            fh.write(line(208, 1.003) + "\n" + line(209, 0.998) + "\n")
        s = Store(ledger_path=self.led, exploratory_path=self.expl)
        ex = s.explorations()["explorations"]
        self.assertEqual(sorted(x["trialIndex"] for x in ex), [208, 209])
        self.assertNotEqual(ex[0]["returnRaw"], ex[1]["returnRaw"])          # each computed from its own series
        self.assertEqual(s.run_detail("sma@E_n20~S10F5")["trialIndex"], 209)  # a lookup resolves to the latest, never a mix


if __name__ == "__main__":
    unittest.main()
