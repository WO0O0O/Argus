"""Acceptance test H: holdout lock, logged one-time unlock, folds never touch holdout/embargo."""
import unittest

from src.backtester import Dataset, HoldoutLockedError, purged_kfold, walk_forward
from .helpers import TempLedger, random_walk


class TestHoldout(unittest.TestCase):
    def setUp(self):
        self.tl = TempLedger()
        self.addCleanup(self.tl.cleanup)
        self.bars = random_walk(2000, seed=4)
        self.hs = self.bars.ts[1500]
        self.ds = Dataset(self.bars, self.hs, embargo_bars=100, ledger=self.tl.ledger, test_mode=True)

    def test_locked_until_unlock(self):
        with self.assertRaises(HoldoutLockedError):
            self.ds.holdout()
        self.assertEqual(len(self.tl.ledger.entries()), 0)

    def test_search_and_folds_exclude_embargo_and_holdout(self):
        s = self.ds.search()
        self.assertEqual(len(s), 1400)
        self.assertLess(s.ts[-1], self.hs - 100 * 60 + 1)
        folds = self.ds.folds(train=400, test=200, step=200, purge=10, embargo=5)
        self.assertGreater(len(folds), 2)
        for f in folds:
            self.assertLessEqual(f.test[1], 1400)
            for a, b in f.train:
                self.assertLessEqual(b, 1400)
        with self.assertRaises(ValueError):
            self.ds.slice_search(1300, 1450)

    def test_unlock_is_logged_once_and_then_readable(self):
        self.ds.unlock("final one-time evaluation of frozen candidate X")
        recs = self.tl.ledger.entries()
        self.assertEqual(len(recs), 1)
        self.assertEqual(recs[0]["event"], "holdout_unlock")
        self.assertEqual(recs[0]["data_hash"], self.bars.data_hash())
        self.assertIn("final one-time", recs[0]["reason"])
        h = self.ds.holdout()
        self.assertEqual(len(h), 500)
        self.assertEqual(h.ts[0], self.hs)
        with self.assertRaises(HoldoutLockedError):
            self.ds.unlock("again")
        self.assertEqual(len(self.tl.ledger.entries()), 1)
        self.assertTrue(self.tl.ledger.verify()[0])

    def test_unlock_requires_reason_and_ledger(self):
        with self.assertRaises(ValueError):
            self.ds.unlock("  ")
        ds2 = Dataset(self.bars, self.hs, 0, ledger=None, test_mode=True)
        with self.assertRaises(HoldoutLockedError):
            ds2.unlock("reason")
        with self.assertRaises(HoldoutLockedError):
            ds2.holdout()

    def test_no_public_attribute_returns_holdout_rows(self):
        public = [a for a in dir(self.ds) if not a.startswith("_")]
        self.assertEqual(sorted(public), sorted(["embargo_bars", "folds", "holdout", "holdout_start_ts",
                                                 "search", "search_len", "slice_search", "unlock"]))

    def test_walk_forward_purge_arithmetic(self):
        folds = walk_forward(1000, train=300, test=100, step=100, purge=20, embargo=15, anchored=False)
        self.assertEqual(folds[0].test, (300, 400))
        self.assertEqual(folds[0].train, ((0, 280),))
        self.assertEqual(folds[1].test, (400, 500))
        self.assertEqual(folds[1].train, ((100, 380),))
        for f in folds:
            for a, b in f.train:
                self.assertLessEqual(b, f.test[0] - 20)      # purge respected
                self.assertLessEqual(a, b)
        self.assertEqual(folds[-1].test[1], 1000)
        tests = [f.test for f in folds]
        for i in range(len(tests) - 1):
            self.assertLessEqual(tests[i][1], tests[i + 1][0])   # disjoint, ordered test windows
        anch = walk_forward(1000, 300, 100, 100, purge=20, anchored=True)
        self.assertEqual(anch[2].train, ((0, 480),))

    def test_purged_kfold_removes_purge_and_embargo(self):
        folds = purged_kfold(1000, 5, purge=10, embargo=7)
        for f in folds:
            a, b = f.test
            for s, e in f.train:
                self.assertTrue(e <= a - 10 or s >= b + 7)
        self.assertEqual([f.test for f in folds], [(0, 200), (200, 400), (400, 600), (600, 800), (800, 1000)])


if __name__ == "__main__":
    unittest.main()
