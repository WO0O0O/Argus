"""Acceptance test E: margin, stop-out at the configured level, equity floor."""
import unittest

from src.backtester import simulate
from .helpers import Script, cfg, bars_from


def series(rows):
    return bars_from([(100.0, 100.0, 100.0, 100.0)] * 5 + rows)


class TestMargin(unittest.TestCase):
    def test_gap_beyond_equity_stops_out_at_gap_open_and_floors_balance(self):
        # qty 10 at 100, balance 200, leverage 10 -> margin 100. Gap open at 70: equity -100.
        b = series([(70.0, 71.0, 69.0, 70.0)] * 5)
        c = cfg(balance=200.0, leverage=10.0, stop_out=50.0, gap_slip=0.5)
        r = simulate(b, Script({2: lambda c_, v: c_.market("buy", 10.0)}), c)
        so = [f for f in r.fills if f[8] == "stop_out"]
        self.assertEqual(len(so), 1)
        self.assertEqual(so[0][0], 5)                          # the gap bar
        self.assertAlmostEqual(so[0][7], 70.0 - 0.5, delta=1e-9)  # gap open less gap slippage
        self.assertEqual(r.stop_outs, 1)
        self.assertAlmostEqual(r.nbp_adjustment, 305.0 - 200.0, delta=1e-9)   # loss 305 on 200 balance
        self.assertEqual(r.final_balance, 0.0)
        self.assertGreaterEqual(min(r.equity), 0.0)
        self.assertEqual(r.equity[-1], 0.0)

    def test_stage_a_open_liquidation_mae_uses_open_only_not_the_bar_range(self):
        # Job O: bar 5 opens 70, low 69. The open-price liquidation (exit 69.5) was exposed to the open only, so
        # MAE = (69.5 - 100) * 10 = -305 (the realised excursion), not the bar low (-310).
        b = series([(70.0, 71.0, 69.0, 70.0)] * 5)
        c = cfg(balance=200.0, leverage=10.0, stop_out=50.0, gap_slip=0.5)
        r = simulate(b, Script({2: lambda c_, v: c_.market("buy", 10.0)}), c)
        t = r.trade_dicts()[0]
        self.assertEqual(t["reason"], "stop_out")
        self.assertAlmostEqual(t["mae"], -305.0, delta=1e-9)
        self.assertAlmostEqual(t["mfe"], 0.0, delta=1e-9)

    def test_gap_stopout_without_floor_needed(self):
        b = series([(82.0, 83.0, 81.0, 82.0)] * 3)
        c = cfg(balance=200.0, leverage=10.0, stop_out=50.0, gap_slip=0.5)
        r = simulate(b, Script({2: lambda c_, v: c_.market("buy", 10.0)}), c)
        self.assertAlmostEqual(r.final_balance, 200.0 + 10.0 * (81.5 - 100.0), delta=1e-9)
        self.assertEqual(r.nbp_adjustment, 0.0)

    def test_no_nbp_lets_balance_go_negative(self):
        b = series([(70.0, 71.0, 69.0, 70.0)] * 3)
        c = cfg(balance=200.0, leverage=10.0, gap_slip=0.5, nbp=False)
        r = simulate(b, Script({2: lambda c_, v: c_.market("buy", 10.0)}), c)
        self.assertAlmostEqual(r.final_balance, 200.0 - 305.0, delta=1e-9)

    def test_non_gap_stopout_at_analytic_level_zero_spread(self):
        # bar 5: open 100, low 80, no gap. Analytic: p = (q*e - B) / (q*(1 - so/(100*lev)))
        b = series([(100.0, 100.0, 80.0, 82.0), (82.0, 83.0, 81.0, 82.0)])
        c = cfg(balance=200.0, leverage=10.0, stop_out=50.0)
        r = simulate(b, Script({2: lambda c_, v: c_.market("buy", 10.0)}), c)
        p = (10 * 100.0 - 200.0) / (10 * (1 - 50.0 / (100 * 10.0)))
        so = [f for f in r.fills if f[8] == "stop_out"][0]
        self.assertAlmostEqual(so[7], p, delta=1e-6)
        # and the margin level there equals the configured level
        bal = 200.0 + 10 * (so[7] - 100.0)
        self.assertAlmostEqual(bal + 0.0, 10 * p / 10.0 * 0.5, delta=1e-5)

    def test_non_gap_stopout_with_spread(self):
        h = 0.5
        b = series([(100.0, 100.0, 80.0, 82.0), (82.0, 83.0, 81.0, 82.0)])
        c = cfg(spread=2 * h, balance=200.0, leverage=10.0, stop_out=50.0)
        r = simulate(b, Script({2: lambda c_, v: c_.market("buy", 10.0)}), c)
        e = 100.0 + h
        p = (10 * (e + h) - 200.0) / (10 * (1 - 50.0 / (100 * 10.0)))
        so = [f for f in r.fills if f[8] == "stop_out"][0]
        self.assertAlmostEqual(so[7], p - h, delta=1e-6)

    def test_short_side_stopout_on_rally(self):
        b = series([(100.0, 120.0, 100.0, 118.0), (118.0, 119.0, 117.0, 118.0)])
        c = cfg(balance=200.0, leverage=10.0, stop_out=50.0)
        r = simulate(b, Script({2: lambda c_, v: c_.market("sell", 10.0)}), c)
        # level(p) = (B + q(e - p)) / (q p/lev) *100 = so  -> p = (q e + B)/(q (1 + so/(100 lev)))
        p = (10 * 100.0 + 200.0) / (10 * (1 + 0.5 / 10.0))
        so = [f for f in r.fills if f[8] == "stop_out"][0]
        self.assertAlmostEqual(so[7], p, delta=1e-6)
        self.assertEqual(r.stop_outs, 1)

    def test_over_leveraged_order_is_rejected_and_recorded(self):
        b = series([(100.0, 100.0, 100.0, 100.0)] * 3)
        r = simulate(b, Script({2: lambda c_, v: c_.market("buy", 30.0)}), cfg(balance=200.0, leverage=10.0))
        self.assertEqual([x[2] for x in r.rejections], ["margin"])
        self.assertEqual(len(r.trades), 0)
        self.assertEqual(r.final_balance, 200.0)

    def test_exact_margin_boundary_is_accepted(self):
        b = series([(100.0, 100.0, 100.0, 100.0)] * 3)
        r = simulate(b, Script({2: lambda c_, v: c_.market("buy", 20.0)}), cfg(balance=200.0, leverage=10.0))
        self.assertEqual(r.rejections, [])


if __name__ == "__main__":
    unittest.main()
