"""Acceptance test C: closed-form PnL checks with zero costs."""
import unittest

from src.backtester import simulate
from .helpers import Script, cfg, bars_from


def trend(n=30):
    return bars_from([(100.0 + 1.5 * i, 102.0 + 1.5 * i, 99.0 + 1.5 * i, 101.0 + 1.5 * i) for i in range(n)])


class TestClosedForm(unittest.TestCase):
    def test_buy_and_hold_to_end_of_data(self):
        b = trend()
        r = simulate(b, Script({0: lambda c, v: c.market("buy", 2.5)}), cfg(balance=10000.0))
        expect = (b.close[-1] - b.open[1]) * 2.5      # enter open[1], marked out at last close (zero spread)
        self.assertAlmostEqual(r.final_equity, 10000.0 + expect, delta=1e-6)
        self.assertAlmostEqual(r.final_balance, 10000.0 + expect, delta=1e-6)
        self.assertAlmostEqual(r.equity[-1], 10000.0 + expect, delta=1e-6)

    def test_equity_marked_to_market_every_bar(self):
        b = trend()
        r = simulate(b, Script({0: lambda c, v: c.market("buy", 2.0)}), cfg(balance=10000.0))
        for i in range(1, len(b)):
            self.assertAlmostEqual(r.equity[i], 10000.0 + (b.close[i] - b.open[1]) * 2.0, delta=1e-6)
        self.assertAlmostEqual(r.equity[0], 10000.0, delta=1e-9)

    def test_zero_cost_round_trip_long_and_short(self):
        b = trend()
        for side, sgn in (("buy", 1), ("sell", -1)):
            r = simulate(b, Script({3: lambda c, v, s=side: c.market(s, 4.0),
                                    20: lambda c, v: c.close()}), cfg(balance=10000.0))
            move = b.open[21] - b.open[4]
            self.assertEqual(len(r.trades), 1)
            self.assertAlmostEqual(r.trades[0][14], sgn * move * 4.0, delta=1e-6)
            self.assertAlmostEqual(r.final_balance, 10000.0 + sgn * move * 4.0, delta=1e-6)
            self.assertEqual((r.trades[0][3], r.trades[0][6]), (4, 21))


if __name__ == "__main__":
    unittest.main()
