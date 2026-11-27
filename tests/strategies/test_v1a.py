"""v1a: trigger math, entry timing, exits, session, cooldown, ladder, costs, SR exit, prefix invariance. Synthetic data only."""
import os
import unittest

from src.backtester import prefix_invariance, run, simulate
from src.strategies import DipBuyer
from src.strategies import sr as srmod
from tests.backtester.helpers import TempLedger, cfg
from .helpers import DAY0, fills_of, flat_row, minute_bars, walk_with_drops


def path(segments):
    """segments: list of (n_bars, price) flat segments or single explicit rows."""
    rows = []
    for s in segments:
        if isinstance(s, tuple) and len(s) == 2:
            rows.extend([flat_row(s[1])] * s[0])
        else:
            rows.append(s)
    return rows


def dip_row(prev, low):
    return (prev, prev, low, low)


class TestTrigger(unittest.TestCase):
    def run_dd(self, rows, **kw):
        s = DipBuyer(**{"drop": 0.01, "exit_kind": "fix2", "stop": 0.03, **kw})
        res = simulate(minute_bars(rows), s, cfg())
        return s, res

    def test_exact_threshold_fires_just_below_does_not(self):
        s, res = self.run_dd(path([(40, 100.0), dip_row(100.0, 99.0), (5, 99.0)]))
        self.assertEqual(s.stats["signals"], 1)                      # (100 - 99) / 100 = 1.0% exactly
        s, res = self.run_dd(path([(40, 100.0), dip_row(100.0, 99.01), (5, 99.01)]))
        self.assertEqual(s.stats["signals"], 0)

    def test_window_is_exactly_15_one_minute_bars(self):
        spike = (98.5, 100.0, 98.5, 98.5)
        # spike at bar 40; a dip at bar 54 (spike is still the oldest bar of the 15-bar window) fires; at bar 55 it does not
        for dip_at, expect in ((54, 1), (55, 0)):
            rows = path([(40, 98.5), spike, (dip_at - 41, 98.5), dip_row(98.5, 97.9), (5, 97.9)])
            s, _ = self.run_dd(rows, drop=0.02)
            self.assertEqual(s.stats["signals"], expect, dip_at)

    def test_uses_highs_not_closes(self):
        # the window max HIGH is 100 although every close is 98.5: drop measured from the high
        rows = path([(40, 98.5), (98.5, 100.0, 98.5, 98.5), (3, 98.5), dip_row(98.5, 97.9)])
        s, _ = self.run_dd(rows, drop=0.02)
        self.assertEqual(s.stats["signals"], 1)

    def test_rising_edge_fires_once_while_condition_persists(self):
        s, res = self.run_dd(path([(40, 100.0), dip_row(100.0, 98.9), (10, 98.9)]))
        self.assertEqual(s.stats["signals"], 1)
        self.assertEqual(len(fills_of(res, "entry")), 1)

    def test_entry_fills_at_next_bar_open_and_levels_anchor_on_signal_close(self):
        rows = path([(40, 100.0), dip_row(100.0, 98.9), (98.9, 98.9, 98.9, 98.9), (5, 98.9)])
        rows[41] = (98.7, 98.9, 98.7, 98.9)                          # next open differs from the signal close
        s, res = self.run_dd(rows, exit_kind="fix1", stop=0.02)
        sub = res.submissions[0]
        self.assertEqual(sub[0], 40)                                 # submitted on the signal bar
        self.assertAlmostEqual(sub[6], 98.9 * 0.98)                  # sl
        self.assertAlmostEqual(sub[7], 98.9 * 1.01)                  # tp
        entry = fills_of(res, "entry")[0]
        self.assertEqual(entry[0], 41)                               # next bar
        self.assertEqual(entry[7], 98.7)                             # open of bar 41, not the signal close
        self.assertAlmostEqual(sub[4], 1_000_000.0 / 98.9)           # notional = 1.0 x equity / signal close


class TestExits(unittest.TestCase):
    def base(self, tail, **kw):
        rows = path([(40, 100.0), dip_row(100.0, 98.9), (3, 98.9)] + tail)
        s = DipBuyer(**{"drop": 0.01, "exit_kind": "fix1", "stop": 0.02, "session": "all", **kw})
        return s, simulate(minute_bars(rows), s, cfg())

    def test_take_profit_hit(self):
        s, res = self.base([(4, 99.5), (1, 100.2), (3, 100.2)])
        tp = fills_of(res, "tp")
        self.assertEqual(len(tp), 1)
        self.assertAlmostEqual(tp[0][7], 98.9 * 1.01)

    def test_stop_hit_then_cooldown_blocks_a_new_entry_until_it_expires(self):
        rows = path([(40, 100.0), dip_row(100.0, 98.8), (1, 98.8), (98.8, 98.8, 96.0, 96.0), (27, 96.0),
                     dip_row(96.0, 94.9), (49, 94.9), dip_row(94.9, 93.7), (10, 93.7), (200, 93.7)])
        s = DipBuyer(0.01, "fix1", 0.02)
        res = simulate(minute_bars(rows), s, cfg())
        self.assertEqual(len(fills_of(res, "sl")), 1)
        self.assertEqual(s.stats["stops"], 1)
        self.assertEqual(s.stats["signals"], 3)
        self.assertEqual(s.stats["skip_cooldown"], 1)                # the second drop is inside the 60-minute cooldown
        self.assertEqual(s.stats["entries"], 2)                      # the third (after the cooldown) trades

    def test_time_stop_after_24h_is_a_market_close_not_a_stop(self):
        rows = path([(40, 100.0), dip_row(100.0, 98.9), (1500, 98.9)])
        s = DipBuyer(0.01, "fix2", 0.03)
        res = simulate(minute_bars(rows), s, cfg())
        entry = fills_of(res, "entry")[0]
        close = fills_of(res, "close")
        self.assertEqual(len(close), 1)
        self.assertEqual(entry[0], 41)
        self.assertEqual(close[0][0], 41 + 1440)                     # exactly 24 hours after the entry open
        self.assertEqual(s.stats["stops"], 0)


class TestSession(unittest.TestCase):
    def one(self, minute_of_day, session):
        rows = path([(minute_of_day, 100.0), dip_row(100.0, 98.9), (30, 98.9)])
        s = DipBuyer(0.01, "fix2", 0.03, session)
        simulate(minute_bars(rows), s, cfg())
        return s.stats

    def test_session_checks_the_entry_bar_open_time(self):
        # the signal bar's own minute is m; the entry bar opens at m+1
        self.assertEqual(self.one(7 * 60 + 30, "0817")["skip_session"], 1)       # entry 07:31
        self.assertEqual(self.one(7 * 60 + 59, "0817")["entries"], 1)            # entry 08:00 is inside
        self.assertEqual(self.one(16 * 60 + 58, "0817")["entries"], 1)           # entry 16:59 is inside
        self.assertEqual(self.one(16 * 60 + 59, "0817")["skip_session"], 1)      # entry 17:00 is outside
        self.assertEqual(self.one(7 * 60 + 30, "all")["entries"], 1)


class TestLadder(unittest.TestCase):
    def test_adds_on_a_further_1pct_drop_max_two_all_legs_share_levels_and_total_notional_is_one_equity(self):
        rows = path([(40, 100.0), dip_row(100.0, 98.9), (2, 98.9), (97.8, 97.8, 97.8, 97.8), (2, 97.8),
                     (96.8, 96.8, 96.8, 96.8), (2, 96.8), (96.0, 96.0, 96.0, 96.0), (3, 96.0), (101.0, 101.0, 96.0, 101.0),
                     (3, 101.0)])
        s = DipBuyer(0.01, "fix2", 0.03, ladder=True)
        res = simulate(minute_bars(rows), s, cfg())
        entries = fills_of(res, "entry")
        self.assertEqual(len(entries), 3)
        self.assertEqual(s.stats["adds"], 2)
        subs = [x for x in res.submissions if x[2] == "market" and x[3] == 1 and not x[8]]
        self.assertEqual(len(subs), 3)
        self.assertTrue(all(x[6] == subs[0][6] and x[7] == subs[0][7] for x in subs))     # shared SL and TP
        self.assertAlmostEqual(subs[0][6], 98.9 * 0.97)
        total_notional = sum(x[4] * 1.0 for x in subs[:1]) * 98.9
        self.assertAlmostEqual(total_notional, 1_000_000.0 / 3, places=3)                 # first leg = equity / 3
        self.assertAlmostEqual(subs[1][4] * 97.8, 1_000_000.0 / 3, places=3)             # equal NOTIONAL legs
        self.assertEqual(len(fills_of(res, "tp")), 3)                                    # campaign leaves together at the TP

    def test_no_add_without_a_further_1pct(self):
        rows = path([(40, 100.0), dip_row(100.0, 98.9), (2, 98.9), (98.2, 98.2, 98.2, 98.2), (10, 98.2)])
        s = DipBuyer(0.01, "fix2", 0.03, ladder=True)
        simulate(minute_bars(rows), s, cfg())
        self.assertEqual(s.stats["adds"], 0)


class TestLadderGuardAndRejection(unittest.TestCase):
    class Ctx:
        def __init__(self):
            self.orders = []

        def market(self, side, qty, sl=None, tp=None):
            self.orders.append((side, qty, sl, tp))
            return len(self.orders)

    class Pos:
        id, entry_price = 1, 100.0

    def test_ladder_add_only_if_sl_below_close_below_tp(self):
        for close, expect in ((98.5, 1), (97.0, 0), (96.9, 0), (101.0, 0)):       # sl=97, tp=101 (close <= 99 passes the step)
            s = DipBuyer(0.01, "fix1", 0.03, ladder=True)
            s._sl, s._tp, s._legs, s._leg_notional = 97.0, 101.0, 1, 1000.0
            ctx = self.Ctx()
            s._maybe_add(ctx, close, [self.Pos()])
            self.assertEqual(len(ctx.orders), expect, close)
        s = DipBuyer(0.01, "fix1", 0.03, ladder=True)                              # tp below the close: rejected by the guard
        s._sl, s._tp, s._legs, s._leg_notional = 90.0, 95.0, 1, 1000.0
        ctx = self.Ctx()
        s._maybe_add(ctx, 98.0, [self.Pos()])
        self.assertEqual(ctx.orders, [])

    def test_entry_rejected_at_fill_is_not_a_stop_and_starts_no_cooldown(self):
        # leverage 0.5 makes the engine reject the 1.0 x equity entry for margin; the entry bar's low is below the stop
        rows = path([(40, 100.0), dip_row(100.0, 98.9), (98.9, 98.9, 95.0, 95.0), (20, 95.0), dip_row(95.0, 93.9), (20, 93.9)])
        s = DipBuyer(0.01, "fix1", 0.02)
        res = simulate(minute_bars(rows), s, cfg(leverage=0.5))
        self.assertTrue(any(r[2] == "margin" for r in res.rejections))
        self.assertEqual(len(fills_of(res, "entry")), 0)
        self.assertEqual(s.stats["stops"], 0)
        self.assertEqual(s.stats["skip_cooldown"], 0)                              # the 2nd signal is within 60 min of the 1st
        self.assertEqual(s.stats["signals"], 2)
        self.assertEqual(s.stats["skip_rejected"], 2)
        self.assertEqual(s.stats["entries"], 0)                                    # not inflated by the rejected fills
        self.assertEqual(s._cool_until, 0)

    def test_a_real_stop_still_starts_the_cooldown(self):
        rows = path([(40, 100.0), dip_row(100.0, 98.8), (1, 98.8), (98.8, 98.8, 96.0, 96.0), (27, 96.0)])
        s = DipBuyer(0.01, "fix1", 0.02)
        simulate(minute_bars(rows), s, cfg())
        self.assertEqual(s.stats["stops"], 1)
        self.assertGreater(s._cool_until, 0)


class TestCosts(unittest.TestCase):
    def test_commission_spread_and_funding_are_applied_with_closed_forms(self):
        rows = path([(40, 100.0), dip_row(100.0, 98.8), (30, 98.8), (98.8, 100.5, 98.8, 100.5), (3, 100.5)])
        s = DipBuyer(0.01, "fix1", 0.03)
        c = cfg(spread=0.0, commission_rate=0.0005, fl=0.05 / 8760.0, fs=0.05 / 8760.0)
        res = simulate(minute_bars(rows), s, c)
        t = res.trades[0]
        d = dict(zip(res.TRADE_FIELDS, t))
        qty = 1_000_000.0 / 98.8
        tp = 98.8 * 1.01
        self.assertAlmostEqual(d["gross"], (tp - 98.8) * qty, places=6)
        self.assertAlmostEqual(d["commission"], qty * 98.8 * 0.0005 + qty * tp * 0.0005, places=6)
        held = d["exit_ts"] - d["entry_ts"]
        self.assertAlmostEqual(d["funding"], qty * 98.8 * (0.05 / 8760.0) * held / 3600.0, places=6)
        self.assertAlmostEqual(d["net"], d["gross"] - d["commission"] - d["funding"], places=6)

    def test_cost_scenarios_scale_the_net_pnl_down(self):
        rows = path([(40, 100.0), dip_row(100.0, 98.8), (30, 98.8), (98.8, 100.5, 98.8, 100.5), (3, 100.5)])
        nets = []
        for bps in (0.0, 5.0, 20.0):
            res = simulate(minute_bars(rows), DipBuyer(0.01, "fix1", 0.03), cfg(commission_rate=bps / 2e4))
            nets.append(res.final_equity)
        self.assertGreater(nets[0], nets[1])
        self.assertGreater(nets[1], nets[2])


class TestSupportResistance(unittest.TestCase):
    def test_windowed_state_equals_full_history_state(self):
        import random
        rng = random.Random(3)
        p, H, L = 100.0, [], []
        for _ in range(2200):
            p += rng.gauss(0, 1)
            H.append(p + abs(rng.gauss(0, .5)))
            L.append(p - abs(rng.gauss(0, .5)))
        full = srmod._sr().compute(H, L)
        for cut in range(900, 2200, 53):
            w = srmod.latest_channels(H[max(0, cut - srmod.SR_WINDOW):cut], L[max(0, cut - srmod.SR_WINDOW):cut])
            self.assertEqual(w, full[cut - 1], cut)

    def test_nearest_resistance_picks_the_lowest_lower_edge_at_least_0_1pct_above(self):
        ch = ((120.0, 118.0, 50), (110.0, 108.0, 40), (100.2, 100.05, 35), (100.0, 99.9, 30), (90.0, 88.0, 20))
        self.assertEqual(srmod.nearest_resistance(ch, 100.0), 108.0)       # 99.9 is below the ref, 100.05 is not 0.1% above it
        self.assertIsNone(srmod.nearest_resistance(ch, 125.0))
        self.assertIsNone(srmod.nearest_resistance(None, 100.0))

    def test_sr_exit_target_equals_an_independent_recomputation_from_complete_hourly_bars_only(self):
        bars = walk_with_drops(3 * 24 * 60 * 7, seed=21, drops=(24000,), vol=0.0006, drop_pct=0.02)
        s = DipBuyer(0.01, "sr1h", 0.03)
        res = simulate(bars, s, cfg())
        subs = [x for x in res.submissions if x[2] == "market" and not x[8]]
        self.assertTrue(subs, "synthetic series should produce at least one SR trade")
        sub = subs[0]
        j = sub[0]                                    # signal bar index
        sr = srmod._sr()
        rows = [(bars.ts[i], bars.low[i], bars.high[i], bars.open[i], bars.close[i]) for i in range(j + 1)]
        hb = sr.resample(rows, 60)                    # COMPLETE hourly buckets within bars 0..j only
        states = sr.compute([b[2] for b in hb], [b[3] for b in hb])
        ref = bars.close[j]
        want = srmod.nearest_resistance(states[-1], ref)
        self.assertIsNotNone(want)
        self.assertAlmostEqual(sub[7], want, places=9)
        self.assertGreater(sub[7], ref * 1.001 - 1e-9)

    def test_no_resistance_means_no_trade_and_it_is_counted(self):
        # a steadily rising series has no channel above the price; the drop signal finds none
        s = DipBuyer(0.01, "sr1h", 0.03)
        rows = path([(1200, 100.0), dip_row(100.0, 98.9), (30, 98.9)])
        simulate(minute_bars(rows), s, cfg())
        self.assertEqual(s.stats["entries"], 0)
        self.assertEqual(s.stats["skip_no_sr"], s.stats["signals"])


class TestLookAhead(unittest.TestCase):
    def test_prefix_invariance_for_every_exit_kind_and_the_ladder(self):
        bars = walk_with_drops(24 * 60 * 21, seed=8, drops=(3000, 21000, 24000, 27000), vol=0.0006, drop_pct=0.02)
        for kind in ("fix1", "sr1h", "sr15"):
            for ladder in (False, True):
                rep = prefix_invariance(bars, lambda k=kind, l=ladder: DipBuyer(0.01, k, 0.03, "all", l),
                                        cfg(commission_rate=0.0005, fl=1e-5, fs=1e-5), [3010, 21005, 24004, 27500])
                self.assertTrue(rep["ok"], (kind, ladder, rep["problems"]))

    def test_the_strategies_actually_trade_in_that_series(self):
        bars = walk_with_drops(24 * 60 * 21, seed=8, drops=(3000, 21000, 24000, 27000), vol=0.0006, drop_pct=0.02)
        for kind in ("fix1", "sr1h", "sr15"):
            s = DipBuyer(0.01, kind, 0.03)
            res = simulate(bars, s, cfg())
            self.assertGreaterEqual(s.stats["entries"], 1, (kind, s.stats))
            self.assertGreaterEqual(len(res.trades), 1, kind)

    def test_goes_through_the_ledgered_run_path(self):
        tl = TempLedger()
        try:
            bars = walk_with_drops(5000, seed=4, drops=(2000,), vol=0.0006, drop_pct=0.02)
            res, metrics, rec = run(bars, DipBuyer(0.01, "fix1", 0.03), cfg(), tl.ledger, "v1a@test", {"x": 1})
            self.assertEqual(tl.ledger.trial_count(), 1)
            self.assertEqual(rec["split"], "adhoc")
        finally:
            tl.cleanup()


if __name__ == "__main__":
    unittest.main()
