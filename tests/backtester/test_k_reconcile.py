"""Tests for scripts/phase2_replay_reconcile.py: the decomposition identity, the time-offset detectors on planted errors,
and that the full report is deterministic and does not touch the project ledger."""
import hashlib
import importlib.util
import os
import subprocess
import sys
import unittest

from .helpers import COINBASE, ROOT, bars_from, random_walk

SCRIPT = os.path.join(ROOT, "scripts", "phase2_replay_reconcile.py")
REAL_LEDGER = os.path.join(ROOT, "data", "ledger", "trials.jsonl")


def load_module():
    spec = importlib.util.spec_from_file_location("phase2_replay_reconcile", SCRIPT)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def mid(b, i):
    """A price strictly inside bar i (not the open, which also lies in the previous bar of a continuous series)."""
    return (b.high[i] + b.low[i]) / 2.0


def sha_file(p):
    with open(p, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class TestReconcileFunctions(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.m = load_module()

    def trade(self, k, d, lots, o, c, entry, exit_, gross):
        return dict(k=k, dir=d, lots=lots, o=o, c=c, entry=entry, exit=exit_, gross=gross, net=gross)

    def test_identity_entry_plus_exit_plus_fx_equals_gap_and_signs(self):
        t0 = 1_700_000_040
        rows = [(100.0, 100.0, 100.0, 100.0)] * 3 + [(100.0, 101.0, 99.0, 100.0)] + [(100.0, 100.0, 100.0, 100.0)] * 6 + [(110.0, 111.0, 109.0, 110.0)] * 3
        b = bars_from(rows, t0=t0)
        F = self.m.F
        long_ = self.trade(1, 1, 2.0, t0 + 3 * 60 + 10, t0 + 10 * 60 + 5, 99.0, 108.0, F * 2.0 * 9.0 - 0.5)
        short = self.trade(2, -1, 1.0, t0 + 3 * 60, t0 + 10 * 60, 101.0, 112.0, F * 1.0 * (101.0 - 112.0) + 0.25)
        d = self.m.decompose([long_, short], b)
        r1, r2 = d["rows"]
        # long: engine entry 100, exit 110 -> entry term = F*2*(99-100), exit term = F*2*(110-108)
        self.assertAlmostEqual(r1["ent"], F * 2.0 * (99.0 - 100.0), places=9)
        self.assertAlmostEqual(r1["exi"], F * 2.0 * (110.0 - 108.0), places=9)
        self.assertAlmostEqual(r1["fx"], 0.5, places=9)
        # short: direction flips the sign of both offsets
        self.assertAlmostEqual(r2["ent"], F * -1.0 * (101.0 - 100.0), places=9)
        self.assertAlmostEqual(r2["exi"], F * -1.0 * (110.0 - 112.0), places=9)
        for r in d["rows"]:
            self.assertAlmostEqual(r["ent"] + r["exi"] + r["fx"], r["gap"], places=9)
        self.assertAlmostEqual(d["ent"] + d["exi"] + d["fx"], d["gap"], places=9)
        self.assertAlmostEqual(d["gap"], d["eng"] - d["log"], places=9)
        self.assertAlmostEqual(d["per_lot"]["gap"], d["gap"] / 3.0, places=9)

    def test_same_minute_trade_is_forced_to_next_bar_and_out_of_range_is_skipped(self):
        t0 = 1_700_000_040
        b = bars_from([(100.0, 100.0, 100.0, 100.0), (101.0, 101.0, 101.0, 101.0), (102.0, 102.0, 102.0, 102.0)], t0=t0)
        same = self.trade(1, 1, 1.0, t0 + 5, t0 + 20, 100.0, 101.0, 1.0)      # same minute -> exit at the next bar open
        self.assertEqual(self.m.engine_prices(b, same)[:2], (100.0, 101.0))
        late = self.trade(2, 1, 1.0, t0 + 60, t0 + 3600, 100.0, 101.0, 1.0)
        self.assertIsNone(self.m.engine_prices(b, late))
        self.assertEqual(self.m.decompose([same, late], b)["skipped"], 1)

    def test_shift_scan_finds_a_planted_one_to_three_minute_close_error(self):
        b = random_walk(3000, seed=21, vol=0.0012)
        for planted in (1, 2, 3):
            trades = []
            for k, i in enumerate(range(100, 2800, 37)):
                j = i + 20 + (k % 7)
                # the logged exit PRICE belongs to minute j, but the logged time is `planted` minutes late
                trades.append(self.trade(k, 1, 1.0, b.ts[i], b.ts[j + planted], mid(b, i), mid(b, j), 0.0))
            cont = {s: self.m.containment(trades, b, "c", 3, 0, shift_min=s) for s in range(-3, 4)}
            self.assertEqual(max(cont, key=cont.get), -planted)       # shifting the close time back by `planted` fixes it
            self.assertGreater(cont[-planted], 0.99)
            self.assertLess(cont[0], cont[-planted] - 0.1)       # adjacent minutes overlap, so the margin is modest
            self.assertGreater(self.m.containment(trades, b, "o", 3, 0), 0.99)    # the open column is untouched

    def test_utc_offset_scan_finds_a_planted_hour_error_on_one_column_only(self):
        b = random_walk(6000, seed=23, vol=0.0012)
        trades = []
        for k, i in enumerate(range(400, 5000, 53)):
            j = i + 25
            # open column is exported correctly (UTC+3 handled by the loader). The close column is really UTC+2:
            # its true UTC time is one hour later than the loader's conversion assumes.
            trades.append(self.trade(k, 1, 1.0, b.ts[i], b.ts[j] - 3600, mid(b, i), mid(b, j), 0.0))
        co = {h: self.m.containment(trades, b, "c", h, 0) for h in range(0, 6)}
        op = {h: self.m.containment(trades, b, "o", h, 0) for h in range(0, 6)}
        self.assertEqual(max(op, key=op.get), 3)
        self.assertEqual(max(co, key=co.get), 2)                       # the detector separates the two columns
        self.assertGreater(co[2], 0.99)
        self.assertLess(co[3], 0.5)

    def test_implied_fx_uses_only_trades_with_enough_price_move(self):
        t = [self.trade(1, 1, 1.0, 0, 0, 100.0, 200.0, 74.0), self.trade(2, 1, 1.0, 0, 0, 100.0, 110.0, 7.0)]
        fx = self.m.implied_fx(t, min_usd=50.0)
        self.assertEqual(list(fx), [1])
        self.assertAlmostEqual(fx[1], 0.74, places=9)


@unittest.skipUnless(os.path.exists(COINBASE) and os.path.exists(os.path.join(ROOT, "context", "trad-data-2025.csv")),
                     "needs data/raw/coinbase_btcusd_1m.csv and context/trad-data-2025.csv (gitignored data)")
class TestReconcileReport(unittest.TestCase):
    def run_report(self):
        out = subprocess.run([sys.executable, "-I", SCRIPT], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(out.returncode, 0, out.stderr)
        return out.stdout

    def test_report_is_deterministic_leaves_project_ledger_alone_and_matches_engine(self):
        before = sha_file(REAL_LEDGER)
        a = self.run_report()
        b = self.run_report()
        self.assertEqual(a, b)
        self.assertEqual(sha_file(REAL_LEDGER), before)
        self.assertIn("engine run (temp ledger) GBP-eq 15056.40 | analytic replay 15056.40 | difference 0.000000", a)
        self.assertIn("60.11 GBP/lot", a)


if __name__ == "__main__":
    unittest.main()
