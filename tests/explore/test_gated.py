"""Gated wrapper and IntradayMomentum. Synthetic data only."""
import os
import unittest

from src.backtester import simulate
from src.explore.gated import Gated, IntradayMomentum
from src.strategies import DipBuyer
from src.strategies.benchmarks import Rsi2Reversion, ShortReversal
from tests.backtester.helpers import cfg
from tests.strategies.helpers import hourly_steps, walk_with_drops

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
E0 = 10000.0
# DAY0 is Tuesday 2023-11-14 00:00 UTC; one price per hour.
DROP = [100.0] * 9 + [97.0] * 12 + [97.0] * 3                 # a 3 percent fall at 09:00 (bar index 9), held flat afterwards
RISE = [100.0] * 9 + [103.0] * 15


def run(prices, strat):
    return simulate(hourly_steps(prices), strat, cfg(balance=E0, leverage=2.0))


def buys(res):
    return [f for f in res.fills if f[5] > 0]


def sells(res):
    return [f for f in res.fills if f[5] < 0]


class TestGate(unittest.TestCase):
    def test_open_gate_is_identical_to_the_bare_strategy(self):
        bare = run(DROP, ShortReversal(1, 3))
        gated = run(DROP, Gated(ShortReversal(1, 3), regime="none", session="off", macro=True))
        self.assertEqual(len(buys(bare)), 1)
        self.assertEqual(bare.fills, gated.fills)
        self.assertEqual(bare.result_hash(), gated.result_hash())

    def test_unconfirmed_regime_blocks_every_buy(self):
        g = Gated(ShortReversal(1, 3), regime="RG1")
        res = run(DROP, g)
        self.assertEqual(len(buys(res)), 0)
        self.assertGreater(g.stats["bars_gate_closed"], 0)
        self.assertEqual(g.stats["bars_gate_open"], 0)

    def test_session_gate_blocks_outside_08_17_and_allows_inside(self):
        early = [100.0] * 3 + [97.0] * 21                      # the fall is seen at 03:00 UTC
        res = run(early, Gated(ShortReversal(1, 3), session="on"))
        self.assertEqual(len(buys(res)), 0)
        res = run(DROP, Gated(ShortReversal(1, 3), session="on"))      # the fall is seen at 09:00 UTC
        self.assertEqual(len(buys(res)), 1)

    def test_hold_cap_closes_anything_open_too_long(self):
        g = Gated(ShortReversal(1, 6), max_hold_h=2)
        res = run(DROP, g)
        self.assertEqual(len(buys(res)), 1)
        self.assertEqual(len(sells(res)), 1)
        self.assertEqual(g.stats["hold_cap_closes"], 1)
        held = sells(res)[0][0] - buys(res)[0][0]
        self.assertLessEqual(held, 3 * 60 + 2)                  # about 2 hours (plus the bar it is noticed on), not the 6-hour time stop

    def test_default_hold_cap_is_one_day(self):
        self.assertEqual(Gated(ShortReversal(1, 3)).max_hold_s, 24 * 3600)

    def test_delegates_stats_and_campaigns_and_sells_always_pass(self):
        inner = DipBuyer(0.01, "fix1", 0.02, "all", False, True)
        g = Gated(inner, regime="none")
        self.assertIsNone(g.campaigns)
        self.assertIn("signals", g.stats)
        self.assertIn("bars_gate_open", g.stats)

    def test_bad_parameters(self):
        for kw in ({"regime": "RG7"}, {"session": "x"}):
            with self.assertRaises(ValueError):
                Gated(ShortReversal(1, 3), **kw)

    def test_module_does_not_touch_risk_or_engine_guards(self):
        import src.explore.gated as m
        src = open(m.__file__).read()
        for bad in ("src.risk", "informational", "unlock", "ledger"):
            self.assertNotIn(bad, src)


class TestMomentum(unittest.TestCase):
    def test_buys_after_a_rise_not_after_a_fall(self):
        up = run(RISE, IntradayMomentum(1, 3, 0.02))
        dn = run(DROP, IntradayMomentum(1, 3, 0.02))
        self.assertEqual(len(buys(up)), 1)
        self.assertEqual(len(buys(dn)), 0)

    def test_holds_exactly_the_hold_hours(self):
        res = run(RISE, IntradayMomentum(1, 3, 0.02))
        self.assertEqual(len(sells(res)), 1)
        self.assertAlmostEqual((sells(res)[0][0] - buys(res)[0][0]) / 60.0, 3.0, delta=1.1)


class TestRefusedEntriesDoNotDesyncInnerState(unittest.TestCase):
    """A refused buy returns None to the inner strategy (like a margin rejection). Its internal state must stay consistent: no phantom exits,
    every buy that fills is exited exactly once, and an always-open gate is identical to the bare strategy."""

    @staticmethod
    def minute_run(strat, n=3 * 1440, drops=()):
        bars = walk_with_drops(n, seed=11, drops=drops, vol=0.0001, drop_pct=0.016, drop_len=8)
        return simulate(bars, strat, cfg(balance=E0, leverage=2.0))

    DROPS = (3 * 60 + 10, 10 * 60 + 10, 14 * 60 + 5, 1440 + 4 * 60, 1440 + 11 * 60, 2 * 1440 + 9 * 60 + 30, 2 * 1440 + 20 * 60 + 5)

    def check_consistent(self, res):
        self.assertEqual(len(buys(res)), len(sells(res)))              # every filled buy is exited exactly once, nothing else sells
        open_qty = 0.0
        for f in sorted(res.fills, key=lambda f: (f[0], f[2])):
            open_qty += f[6] if f[5] > 0 else -f[6]
            self.assertGreaterEqual(open_qty, -1e-9)                   # never short: no phantom exit
        self.assertAlmostEqual(open_qty, 0.0, places=6)

    def test_v1a_open_gate_equals_bare_and_session_gate_refuses_outside_entries_cleanly(self):
        def mk():
            return DipBuyer(0.01, "fix1", 0.02, "all", False, True)
        bare = self.minute_run(mk(), drops=self.DROPS)
        self.assertGreaterEqual(len(buys(bare)), 4)
        self.check_consistent(bare)
        opened = self.minute_run(Gated(mk(), regime="none", session="off", macro=False), drops=self.DROPS)
        self.assertEqual(bare.fills, opened.fills)
        self.assertEqual(bare.result_hash(), opened.result_hash())
        g = Gated(mk(), regime="none", session="on", macro=False)
        res = self.minute_run(g, drops=self.DROPS)
        self.check_consistent(res)
        self.assertGreaterEqual(len(buys(res)), 1)
        self.assertLess(len(buys(res)), len(buys(bare)))                # some entries were refused
        for f in buys(res):
            self.assertTrue(8 * 3600 <= f[1] % 86400 < 17 * 3600 + 120, f[1] % 86400)      # fills only inside the window
        self.assertGreater(g.stats["skip_rejected"], 0)                 # the inner strategy saw the refusals as rejections
        self.assertEqual(g.stats["entries"], len(buys(res)))            # and never counted a refused buy as an entry

    def test_hourly_families_stay_consistent_under_refusals(self):
        prices = []
        for day in range(4):                                            # falls at 03:00 (outside) and 10:00 (inside) every day
            for h in range(24):
                prices.append(100.0 if h not in (3, 10) else 97.0)
        for make in (lambda: ShortReversal(1, 2), lambda: IntradayMomentum(1, 2, 0.02), lambda: Rsi2Reversion(10, 6)):
            bare = run(prices, make())
            self.check_consistent(bare)
            self.assertEqual(bare.fills, run(prices, Gated(make(), "none", "off", False)).fills)
            gated = run(prices, Gated(make(), "none", "on", False))
            self.check_consistent(gated)
            for f in buys(gated):
                self.assertTrue(8 * 3600 <= f[1] % 86400 < 17 * 3600 + 120)

    def test_regime_refusals_leave_no_open_inner_state(self):
        g = Gated(DipBuyer(0.01, "fix1", 0.02, "all", False, True), regime="RG1", session="off", macro=False)
        res = self.minute_run(g, drops=self.DROPS)
        self.assertEqual(len(res.fills), 0)
        self.assertGreater(g.stats["signals"], 0)                       # signals were seen and refused, state stayed idle
        self.assertEqual(g.stats["entries"], 0)


if __name__ == "__main__":
    unittest.main()
