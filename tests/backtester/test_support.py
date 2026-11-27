"""Supporting tests: loaders, timestamp units, gaps, position bookkeeping, fetch-script parsing (offline)."""
import importlib.util
import io
import os
import tempfile
import unittest
import zipfile

from src.backtester import load_csv, simulate
from src.backtester.data import ts_to_seconds
from .helpers import ROOT, Script, bars_from, cfg, flat


def load_fetch_module():
    spec = importlib.util.spec_from_file_location("fetch_bh", os.path.join(ROOT, "scripts", "fetch_binance_history.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class TestData(unittest.TestCase):
    def test_timestamp_unit_detection(self):
        self.assertEqual(ts_to_seconds(1700000000), 1700000000)
        self.assertEqual(ts_to_seconds(1700000000000), 1700000000)
        self.assertEqual(ts_to_seconds(1700000000000000), 1700000000)

    def test_loaders_header_order_independent_and_hash_equal(self):
        with tempfile.TemporaryDirectory() as d:
            a, b = os.path.join(d, "a.csv"), os.path.join(d, "b.csv")
            with open(a, "w") as f:
                f.write("ts_utc_epoch,low,high,open,close,volume\n1700000040,9,12,10,11,1\n1700000100,10,13,11,12,2\n")
            with open(b, "w") as f:
                f.write("ts_utc_epoch,open,high,low,close,volume\n1700000040000,10,12,9,11,1\n1700000100000,11,13,10,12,2\n")
            ba, bb = load_csv(a, "X"), load_csv(b, "X")
            self.assertEqual(ba.data_hash(), bb.data_hash())
            self.assertEqual(list(ba.ts), [1700000040, 1700000100])

    def test_gap_counting_and_no_forward_fill(self):
        b = bars_from([(1, 2, 1, 1)] * 3, t0=0)
        from array import array
        from src.backtester import Bars
        g = Bars("X", array("q", [0, 60, 300]), [1, 1, 1], [2, 2, 2], [1, 1, 1], [1, 1, 1], [1, 1, 1])
        self.assertEqual(g.gaps(), [(60, 300, 3)])
        self.assertEqual(len(g), 3)
        self.assertEqual(b.gaps(), [])

    def test_non_monotonic_or_bad_ohlc_rejected(self):
        from array import array
        from src.backtester import Bars
        with self.assertRaises(ValueError):
            Bars("X", array("q", [60, 60]), [1, 1], [2, 2], [1, 1], [1, 1], [1, 1])
        with self.assertRaises(ValueError):
            Bars("X", array("q", [60, 120]), [1, 1], [0.5, 2], [1, 1], [1, 1], [1, 1])

    @unittest.skipUnless(os.path.exists(os.path.join(ROOT, "data", "raw", "coinbase_btcusd_1m.csv")), "needs data/raw/coinbase_btcusd_1m.csv (download with scripts/fetch_public_data.py)")
    def test_real_coinbase_file_loads_without_gaps(self):
        b = load_csv(os.path.join(ROOT, "data", "raw", "coinbase_btcusd_1m.csv"), "BTCUSD")
        self.assertEqual(len(b), 155521)
        self.assertEqual(b.gaps(), [])


class TestBookkeeping(unittest.TestCase):
    def test_hedging_keeps_separate_positions(self):
        b = flat(40)
        r = simulate(b, Script({0: lambda c, v: (c.market("buy", 1, sl=90.0), c.market("buy", 2, tp=110.0)),
                                5: lambda c, v: c.close()}), cfg(netting=False))
        self.assertEqual(len([f for f in r.fills if f[8] == "entry"]), 2)
        self.assertEqual(len(r.trades), 2)
        self.assertEqual(sorted(t[2] for t in r.trades), [1.0, 2.0])

    def test_netting_averages_and_flips(self):
        rows = [(100, 100, 100, 100)] * 3 + [(110, 110, 110, 110)] * 3 + [(120, 120, 120, 120)] * 6
        b = bars_from(rows)
        acts = {0: lambda c, v: c.market("buy", 1),      # fills bar1 @100
                2: lambda c, v: c.market("buy", 1),      # fills bar3 @110 -> avg 105, qty 2
                4: lambda c, v: c.market("sell", 3)}     # fills bar5 @110: closes 2, flips to short 1
        r = simulate(b, Script(acts), cfg(netting=True, close_at_end=False))
        self.assertEqual(len(r.trades), 1)
        self.assertEqual(r.trades[0][2], 2.0)
        self.assertAlmostEqual(r.trades[0][5], 105.0)
        self.assertAlmostEqual(r.trades[0][14], (110 - 105) * 2.0)
        self.assertEqual(r.fills[-1][8], "entry")           # remainder opened short
        self.assertEqual(r.fills[-1][5], -1)

    def test_netting_reduce_only_does_not_flip(self):
        b = flat(20)
        r = simulate(b, Script({0: lambda c, v: c.market("buy", 1), 3: lambda c, v: c.close()}), cfg(netting=True))
        self.assertEqual(len(r.trades), 1)

    def test_mae_mfe_tracked(self):
        rows = [(100, 100, 100, 100)] * 2 + [(100, 108, 96, 104)] * 2 + [(104, 104, 104, 104)] * 3
        r = simulate(bars_from(rows), Script({0: lambda c, v: c.market("buy", 2)}), cfg())
        t = r.trades[0]
        self.assertAlmostEqual(t[15], (96 - 100) * 2.0)
        self.assertAlmostEqual(t[16], (108 - 100) * 2.0)


class TestFetchParser(unittest.TestCase):
    def zip_bytes(self, name, text):
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w") as z:
            z.writestr(name, text)
        return bio.getvalue()

    def test_parse_handles_us_and_ms_and_drops_bad_rows(self):
        m = load_fetch_module()
        txt = ("1735689600000000,1,2,0.5,1.5,10,x,x,x,x,x,x\n"       # us
               "1735689660000000,1.5,2,1,1.2,5,x,x,x,x,x,x\n"
               "garbage,1,2,3\n"
               "1735689720000,1,2,0.5,1,0,x,x,x,x,x,x\n"             # ms
               "1735689780000000,1,0.5,2,1,1,x,x,x,x,x,x\n"         # high < low -> bad
               "1735689814000000,1,2,0.5,1,1,x,x,x,x,x,x\n")        # :34 s offset -> misaligned, dropped
        rows, bad, mis = m.parse_zip(self.zip_bytes("A.csv", txt), "A.csv")
        self.assertEqual([r[0] for r in rows], [1735689600, 1735689660, 1735689720])
        self.assertEqual(bad, 2)
        self.assertEqual(mis, 1)

    def test_parse_rejects_unexpected_members_and_path_tricks(self):
        m = load_fetch_module()
        with self.assertRaises(ValueError):
            m.parse_zip(self.zip_bytes("../evil.csv", "1,1,1,1,1,1"), "A.csv")
        bio = io.BytesIO()
        with zipfile.ZipFile(bio, "w") as z:
            z.writestr("A.csv", "1,1,1,1,1,1")
            z.writestr("B.csv", "x")
        with self.assertRaises(ValueError):
            m.parse_zip(bio.getvalue(), "A.csv")


if __name__ == "__main__":
    unittest.main()
