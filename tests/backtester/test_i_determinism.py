"""Acceptance test I: determinism."""
import unittest

from array import array

from src.backtester import Bars, run
from .helpers import SmaBreakout, TempLedger, cfg, random_walk


class TestDeterminism(unittest.TestCase):
    def test_identical_inputs_identical_outputs(self):
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        out = []
        for seed in (8, 8):
            bars = random_walk(2500, seed=seed)
            res, met, rec = run(bars, SmaBreakout(), cfg(spread=3.0, commission_rate=1e-4, fl=1e-5, fs=1e-5,
                                                         stop_slip=1.0, gap_slip=2.0), tl.ledger, "sma@v1", {"n": 20})
            out.append((res.result_hash(), met, rec["data_hash"], rec["config_hash"], list(res.equity)))
        self.assertEqual(out[0], out[1])
        a, b = tl.ledger.entries()
        for k in ("result_hash", "data_hash", "config_hash", "trial_key", "metrics"):
            self.assertEqual(a[k], b[k])
        self.assertNotEqual(a["hash"], b["hash"])        # chain differs (idx/prev_hash/ts) as designed

    def test_data_and_result_hash_change_when_one_price_changes(self):
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        b1 = random_walk(2500, seed=8)
        cl = array("d", b1.close)
        cl[1200] *= 1.001
        hi, lo = array("d", b1.high), array("d", b1.low)   # keep close inside [low, high] (Bars now validates it)
        hi[1200], lo[1200] = max(hi[1200], cl[1200]), min(lo[1200], cl[1200])
        b2 = Bars("TEST", b1.ts, b1.open, hi, lo, cl, b1.volume)
        self.assertNotEqual(b1.data_hash(), b2.data_hash())
        r1 = run(b1, SmaBreakout(), cfg(spread=3.0), tl.ledger, "sma@v1")[0]
        r2 = run(b2, SmaBreakout(), cfg(spread=3.0), tl.ledger, "sma@v1")[0]
        self.assertNotEqual(r1.result_hash(), r2.result_hash())

    def test_data_hash_is_content_not_object_identity(self):
        b1 = random_walk(300, seed=1)
        b2 = random_walk(300, seed=1)
        self.assertEqual(b1.data_hash(), b2.data_hash())
        self.assertNotEqual(b1.data_hash(), random_walk(300, seed=2).data_hash())


if __name__ == "__main__":
    unittest.main()
