"""Acceptance test G: append-only ledger written by run(), one line per run, tamper-evident."""
import json
import unittest

from src.backtester import Ledger, run
from .helpers import Script, SmaBreakout, TempLedger, cfg, random_walk


def put(path, text):
    with open(path, "w") as fh:
        fh.write(text)


class TestLedger(unittest.TestCase):
    def setUp(self):
        self.tl = TempLedger()
        self.addCleanup(self.tl.cleanup)
        self.led = self.tl.ledger
        self.bars = random_walk(800, seed=2)

    def lines(self):
        with open(self.tl.path) as fh:
            return [l for l in fh.read().split("\n") if l]

    def test_every_run_appends_exactly_one_line_and_trial_index_increments(self):
        for i in range(4):
            before = len(self.lines())
            run(self.bars, SmaBreakout(), cfg(spread=2.0), self.led, "sma@v1", {"n": 20}, split="adhoc")
            self.assertEqual(len(self.lines()), before + 1)
        recs = self.led.entries()
        self.assertEqual([r["trial_index"] for r in recs], [1, 2, 3, 4])
        self.assertEqual([r["idx"] for r in recs], [0, 1, 2, 3])
        for k in ("ts", "strategy_id", "config_hash", "data_hash", "split", "metrics", "trial_index", "prev_hash",
                  "hash", "result_hash", "trial_key"):
            self.assertIn(k, recs[0])
        self.assertTrue(self.led.verify()[0])
        self.assertEqual(self.led.trial_count(), 4)

    def test_run_with_zero_trades_and_failed_run_still_ledgered_or_raise_before_write(self):
        run(self.bars, Script({}), cfg(), self.led, "noop@v1")
        self.assertEqual(len(self.lines()), 1)

        class Boom:
            def on_bar(self, v, c):
                raise RuntimeError("boom")
        with self.assertRaises(RuntimeError):
            run(self.bars, Boom(), cfg(), self.led, "boom@v1")
        self.assertEqual(len(self.lines()), 1)   # crashed simulations write nothing (documented)

    def test_tamper_detection(self):
        for _ in range(3):
            run(self.bars, SmaBreakout(), cfg(spread=2.0), self.led, "sma@v1")
        n, head = self.led.anchor()
        ls = self.lines()
        # 1. edit a value inside an earlier line
        rec = json.loads(ls[0])
        rec["metrics"]["net_pnl"] = 123456.0
        edited = ls[:]
        edited[0] = json.dumps(rec, sort_keys=True, separators=(",", ":"))
        put(self.tl.path, "\n".join(edited) + "\n")
        self.assertFalse(Ledger(self.tl.path).verify()[0])
        # 2. delete a middle line
        put(self.tl.path, "\n".join([ls[0], ls[2]]) + "\n")
        self.assertFalse(Ledger(self.tl.path).verify()[0])
        # 3. truncate the tail: chain valid but anchor catches it
        put(self.tl.path, "\n".join(ls[:2]) + "\n")
        led2 = Ledger(self.tl.path)
        self.assertTrue(led2.verify()[0])
        self.assertFalse(led2.verify(expected_count=n)[0])
        self.assertFalse(led2.verify(expected_head=head)[0])
        # restore and confirm intact
        put(self.tl.path, "\n".join(ls) + "\n")
        self.assertTrue(Ledger(self.tl.path).verify(expected_count=n, expected_head=head)[0])

    def test_cost_scenarios_are_one_distinct_trial_but_three_runs(self):
        for m in (1.0, 1.5, 2.0):
            run(self.bars, SmaBreakout(), cfg(spread=2.0, scale=m), self.led, "sma@v1", {"n": 20})
        run(self.bars, SmaBreakout(30), cfg(spread=2.0), self.led, "sma@v1", {"n": 30})
        self.assertEqual(self.led.trial_count(), 4)
        self.assertEqual(self.led.distinct_trials(), 2)
        self.assertEqual(self.led.trial_count(family="sma"), 4)

    def test_reopening_continues_the_chain(self):
        run(self.bars, SmaBreakout(), cfg(spread=2.0), self.led, "sma@v1")
        led2 = Ledger(self.tl.path)
        run(self.bars, SmaBreakout(), cfg(spread=2.0), led2, "sma@v1")
        self.assertTrue(Ledger(self.tl.path).verify()[0])
        self.assertEqual(Ledger(self.tl.path).entries()[1]["trial_index"], 2)

    def test_ledger_api_has_no_rewrite_methods(self):
        for name in ("delete", "remove", "update", "rewrite", "truncate", "clear"):
            self.assertFalse(hasattr(Ledger, name))


if __name__ == "__main__":
    unittest.main()
