"""Acceptance test D: spread, commission and funding reduce PnL by exactly the stated amounts."""
import unittest

from src.backtester import simulate
from .helpers import Script, cfg, flat


def expected(scale, qty=3.0, price=100.0, spread=2.0, cr=0.001, cpu=0.5, fl=0.0001, hours=1.0):
    s = spread * scale
    ask, bid = price + s / 2, price - s / 2
    spr = s * qty
    comm = (qty * ask * cr * scale + qty * cpu * scale) + (qty * bid * cr * scale + qty * cpu * scale)
    fund = qty * price * fl * scale * hours
    return spr, comm, fund


class TestCosts(unittest.TestCase):
    def run_rt(self, scale):
        b = flat(200, 100.0)
        c = cfg(spread=2.0, commission_rate=0.001, commission_per_unit=0.5, fl=0.0001, scale=scale, balance=10000.0)
        # buy fills open bar 1; close order fills open bar 61 -> held bars 1..60 = exactly 3600 s
        return simulate(b, Script({0: lambda c_, v: c_.market("buy", 3.0), 60: lambda c_, v: c_.close()}), c)

    def test_exact_decomposition_each_scenario(self):
        for scale in (1.0, 1.5, 2.0):
            r = self.run_rt(scale)
            spr, comm, fund = expected(scale)
            t = r.trades[0]
            self.assertAlmostEqual(t[9], -spr, delta=1e-9, msg="gross = -spread*qty")
            self.assertAlmostEqual(t[10], spr, delta=1e-9)
            self.assertAlmostEqual(t[12], comm, delta=1e-9)
            self.assertAlmostEqual(t[13], fund, delta=1e-9)
            self.assertAlmostEqual(t[14], -(spr + comm + fund), delta=1e-9)
            self.assertAlmostEqual(r.final_balance, 10000.0 - (spr + comm + fund), delta=1e-9)
            self.assertAlmostEqual(r.cost_spread, spr, delta=1e-9)
            self.assertAlmostEqual(r.cost_commission, comm, delta=1e-9)
            self.assertAlmostEqual(r.cost_funding, fund, delta=1e-9)

    def test_scenarios_scale_costs_by_exact_factors(self):
        base = self.run_rt(1.0)
        tot1 = base.cost_spread + base.cost_commission + base.cost_funding
        for m in (1.5, 2.0):
            r = self.run_rt(m)
            self.assertAlmostEqual(r.cost_funding, base.cost_funding * m, delta=1e-9)
            self.assertAlmostEqual(r.cost_spread, base.cost_spread * m, delta=1e-9)
            self.assertAlmostEqual(10000.0 - r.final_balance, (10000.0 - base.final_balance) * m, delta=1e-6)

    def test_short_pays_short_funding_rate_only(self):
        b = flat(200, 100.0)
        c = cfg(spread=0.0, fl=0.001, fs=0.0002, balance=10000.0)
        r = simulate(b, Script({0: lambda c_, v: c_.market("sell", 2.0), 60: lambda c_, v: c_.close()}), c)
        self.assertAlmostEqual(r.trades[0][13], 2.0 * 100.0 * 0.0002 * 1.0, delta=1e-9)

    def test_no_cost_when_zero(self):
        r = simulate(flat(100), Script({0: lambda c, v: c.market("buy", 1), 10: lambda c, v: c.close()}), cfg())
        self.assertEqual(r.final_balance, 1_000_000.0)


if __name__ == "__main__":
    unittest.main()
