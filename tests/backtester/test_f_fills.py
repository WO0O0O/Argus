"""Acceptance test F: stop and limit fill rules on synthetic gap and touch cases (spread 0 unless stated)."""
import unittest

from src.backtester import simulate
from .helpers import Script, cfg, bars_from

B = (100.0, 100.0, 100.0, 100.0)


def mk(rows, pre=2):
    return bars_from([B] * pre + rows)


def exits(r, reason):
    return [f for f in r.fills if f[8] == reason]


class TestFills(unittest.TestCase):
    C = dict(stop_slip=0.2, gap_slip=0.5)

    def test_long_sl_gap_fills_at_open_with_gap_slippage(self):
        b = mk([B, (93.0, 94.0, 92.0, 93.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, sl=95.0)}), cfg(**self.C))
        x = exits(r, "sl")[0]
        self.assertEqual((x[0], x[7]), (3, 93.0 - 0.5))

    def test_long_sl_touch_fills_at_stop_minus_slippage(self):
        b = mk([B, (100.0, 100.0, 95.0, 97.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, sl=95.0)}), cfg(**self.C))
        x = exits(r, "sl")[0]
        self.assertEqual((x[0], x[7]), (3, 95.0 - 0.2))

    def test_short_sl_gap_and_touch(self):
        b = mk([B, (108.0, 109.0, 107.0, 108.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("sell", 1, sl=105.0)}), cfg(**self.C))
        self.assertEqual(exits(r, "sl")[0][7], 108.0 + 0.5)
        b = mk([B, (100.0, 105.0, 99.0, 103.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("sell", 1, sl=105.0)}), cfg(**self.C))
        self.assertEqual(exits(r, "sl")[0][7], 105.0 + 0.2)

    def test_stop_triggers_include_half_spread_on_the_bid(self):
        # long SL at 95, bar low 95.4, spread 1.0 -> bid low 94.9 <= 95 : triggers
        b = mk([B, (100.0, 100.0, 95.4, 97.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, sl=95.0)}), cfg(spread=1.0, **self.C))
        self.assertEqual(len(exits(r, "sl")), 1)
        # low 95.6 -> bid low 95.1 > 95 : no trigger
        b = mk([B, (100.0, 100.0, 95.6, 97.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, sl=95.0)}), cfg(spread=1.0, **self.C))
        self.assertEqual(len(exits(r, "sl")), 0)

    def test_limit_touch_only_does_not_fill_with_zero_fraction(self):
        b = mk([(100.0, 100.0, 98.0, 99.0), (99.0, 99.0, 97.99, 99.0), B])
        r = simulate(b, Script({1: lambda c, v: c.limit("buy", 1, 98.0)}), cfg())
        ent = [f for f in r.fills if f[8] == "entry"]
        self.assertEqual(len(ent), 1)
        self.assertEqual((ent[0][0], ent[0][7]), (3, 98.0))   # fills only when price trades through by 1 tick

    def test_limit_fills_at_limit_price_even_when_bar_gaps_better(self):
        b = mk([(96.0, 97.0, 95.0, 96.0), B])
        r = simulate(b, Script({1: lambda c, v: c.limit("buy", 1, 98.0)}), cfg())
        ent = [f for f in r.fills if f[8] == "entry"][0]
        self.assertEqual((ent[0], ent[7]), (2, 98.0))         # no price improvement

    def test_limit_touch_partial_fill_with_fraction(self):
        b = mk([(100.0, 100.0, 98.0, 99.0), (99.0, 99.0, 97.99, 99.0), B])
        r = simulate(b, Script({1: lambda c, v: c.limit("buy", 4, 98.0)}), cfg(touch=0.5))
        ent = [f for f in r.fills if f[8] == "entry"]
        self.assertEqual([(f[0], f[6]) for f in ent], [(2, 2.0), (3, 2.0)])   # touch: 50% of 4; then through: the whole remaining 2

    def test_sell_limit_mirror(self):
        b = mk([(100.0, 102.0, 100.0, 101.0), (101.0, 102.01, 101.0, 101.0)])
        r = simulate(b, Script({1: lambda c, v: c.limit("sell", 1, 102.0)}), cfg())
        ent = [f for f in r.fills if f[8] == "entry"]
        self.assertEqual((ent[0][0], ent[0][7]), (3, 102.0))

    def test_sl_beats_tp_in_same_bar(self):
        b = mk([B, (100.0, 106.0, 94.0, 100.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, sl=95.0, tp=105.0)}), cfg())
        self.assertEqual(len(exits(r, "sl")), 1)
        self.assertEqual(len(exits(r, "tp")), 0)

    def test_tp_through_by_tick_fills_at_tp(self):
        b = mk([B, (100.0, 105.01, 100.0, 105.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, tp=105.0)}), cfg())
        self.assertEqual(exits(r, "tp")[0][7], 105.0)
        b = mk([B, (100.0, 105.0, 100.0, 105.0), B])      # touch only
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, tp=105.0)}), cfg())
        self.assertEqual(len(exits(r, "tp")), 0)

    def test_tp_not_eligible_on_entry_bar_of_limit_fill(self):
        b = mk([(100.0, 100.0, 97.9, 99.5), (99.5, 99.01, 99.0, 99.0)][:1] + [(99.5, 99.5, 99.0, 99.2), (99.0, 99.01, 99.0, 99.0)])
        # bar2: low 97.9 -> limit 98 fills; high 100.0 > tp 99 but TP must wait for bar 3 (high 99.5 -> bid high >= 99.01)
        r = simulate(b, Script({1: lambda c, v: c.limit("buy", 1, 98.0, tp=99.0)}), cfg())
        tp = exits(r, "tp")
        self.assertEqual(len(tp), 1)
        self.assertEqual(tp[0][0], 3)                 # not bar 2 (the entry bar)

    def test_stop_entry_order_gap_fill(self):
        b = mk([(105.0, 106.0, 104.0, 105.0), B])
        r = simulate(b, Script({1: lambda c, v: c.stop("buy", 1, 103.0)}), cfg(**self.C))
        ent = [f for f in r.fills if f[8] == "entry"][0]
        self.assertEqual((ent[0], ent[7]), (2, 105.0 + 0.5))

    def test_no_order_fills_in_its_submission_bar(self):
        # bar index 3 spans a huge range; an order submitted at callback 3 may not fill in bar 3, only in bar 4+
        b = mk([B, B, (100.0, 200.0, 1.0, 100.0), B, B])
        r = simulate(b, Script({4: lambda c, v: (c.limit("buy", 1, 99.0), c.market("buy", 1))}), cfg())
        for f in r.fills:
            self.assertGreater(f[0], 4)

    def test_cancelled_and_expired_orders_do_not_fill(self):
        b = mk([B, B, (100.0, 100.0, 90.0, 95.0), B, B])
        ids = {}
        r = simulate(b, Script({1: lambda c, v: ids.setdefault("a", c.limit("buy", 1, 98.0, expire_bars=1)),
                                2: lambda c, v: None}), cfg())
        self.assertEqual([f for f in r.fills if f[8] == "entry"], [])
        r = simulate(b, Script({1: lambda c, v: ids.update(b=c.limit("buy", 1, 98.0)),
                                2: lambda c, v: c.cancel(ids["b"])}), cfg())
        self.assertEqual([f for f in r.fills if f[8] == "entry"], [])

    def test_market_order_gapping_through_its_own_sl_opens_and_is_stopped_not_rejected(self):
        b = mk([(90.0, 91.0, 89.0, 90.0), B])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, sl=99.0)}), cfg(**self.C))
        self.assertEqual(r.rejections, [])
        self.assertEqual([(f[0], f[7]) for f in r.fills if f[8] in ("entry", "sl")], [(2, 90.0), (2, 89.5)])

    def test_bad_sl_side_rejected(self):
        b = mk([B, B, B])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1, sl=105.0)}), cfg())
        self.assertEqual([x[2] for x in r.rejections], ["bad_sl_tp_side"])


if __name__ == "__main__":
    unittest.main()
