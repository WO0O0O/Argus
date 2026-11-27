"""Phase 5 conditions, the random exposure-matched gate and the gating wrapper. Synthetic data only (plus a read of the macro calendar file)."""
import calendar
import os
import unittest

from src.backtester import simulate
from src.explore import conditions as C
from src.explore.conditions import (ConditionGated, MacroWindowCond, MoveCond, RandomGate, SessionCond, VolCond, WeekdayCond, load_event_times,
                                    make_conditions, measure_open_fractions)
from src.strategies.benchmarks import ShortReversal
from tests.backtester.helpers import cfg
from tests.strategies.helpers import hourly_steps

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
H = 3600


def ts(*a):
    return calendar.timegm(a)


def feed(cond, hours, price=100.0, t0=0, rng=None, last=None):
    """Feed `hours` hours of minute bars to a stateful condition; rng(h) -> (lo, hi) of that hour (a one-minute spike carries the extremes)."""
    for h in range(hours):
        lo, hi = rng(h) if rng else (price, price)
        for m in range(60):
            t = t0 + h * H + m * 60
            cond.update(t, price, hi if m == 10 else price, lo if m == 20 else price, price)
    return t0 + hours * H


class TestTimeConditions(unittest.TestCase):
    def test_session_windows_partition_the_day(self):
        cs = [SessionCond("a", 0, 8), SessionCond("b", 8, 12), SessionCond("c", 12, 17), SessionCond("d", 17, 22)]
        day = ts(2023, 11, 14, 0, 0, 0)
        for hour in range(24):
            n = sum(1 for c in cs if c.open(day + hour * H))
            self.assertEqual(n, 1 if hour < 22 else 0, hour)                 # 22:00-24:00 belongs to no declared window
        self.assertTrue(cs[1].open(day + 8 * H))
        self.assertFalse(cs[1].open(day + 12 * H))
        self.assertTrue(cs[2].open(day + 12 * H))

    def test_weekday_uses_utc_with_monday_zero(self):
        mon = ts(2023, 11, 13, 12, 0, 0)
        for i, name in enumerate(("mon", "tue", "wed", "thu", "fri", "sat", "sun")):
            t = mon + i * 86400
            self.assertTrue(WeekdayCond(name, (i,)).open(t), name)
            self.assertFalse(WeekdayCond("x", ((i + 1) % 7,)).open(t))
        self.assertTrue(WeekdayCond("we", (5, 6)).open(mon + 5 * 86400 + 23 * H))
        self.assertFalse(WeekdayCond("we", (5, 6)).open(ts(2023, 11, 17, 23, 59, 59)))
        self.assertTrue(WeekdayCond("we", (5, 6)).open(ts(2023, 11, 18, 0, 0, 0)))

    def test_macro_windows_never_overlap_the_30_minute_blackout_and_respect_edges(self):
        e = ts(2023, 11, 14, 13, 30, 0)
        pre, post, later = MacroWindowCond("p", [e], -3 * H, -1800), MacroWindowCond("q", [e], 1800, 3 * H), MacroWindowCond("r", [e], 3 * H, 12 * H)
        self.assertTrue(pre.open(e - 3 * H) and pre.open(e - 1801))
        self.assertFalse(pre.open(e - 3 * H - 1) or pre.open(e - 1800) or pre.open(e))
        self.assertFalse(post.open(e + 1799))
        self.assertTrue(post.open(e + 1800) and post.open(e + 3 * H - 1))
        self.assertFalse(post.open(e + 3 * H))
        self.assertTrue(later.open(e + 3 * H) and later.open(e + 12 * H - 1))
        self.assertFalse(later.open(e + 12 * H))
        for t in range(e - 1800, e + 1800, 60):                               # the +-30 minute blackout is in no window
            self.assertFalse(pre.open(t) or post.open(t) or later.open(t), t)

    def test_macro_window_with_several_events_and_none(self):
        ev = [1000 * H, 1010 * H, 1011 * H]
        c = MacroWindowCond("c", ev, 1800, 3 * H)
        self.assertTrue(c.open(1010 * H + 2 * H))
        self.assertTrue(c.open(1011 * H + 2 * H))                              # inside the window of the second event
        self.assertFalse(c.open(1005 * H))
        self.assertFalse(MacroWindowCond("c", [], 0, H).open(5))

    def test_real_calendar_file_loads_sorted_and_in_the_development_period(self):
        ev = load_event_times()
        self.assertEqual(len(ev), 296)
        self.assertEqual(ev, sorted(ev))
        self.assertGreaterEqual(ev[0], ts(2019, 1, 1, 0, 0, 0))
        self.assertLess(ev[-1], ts(2025, 10, 1, 0, 0, 0))                       # nothing from the sealed holdout period


class TestStateConditions(unittest.TestCase):
    def test_vol_state_needs_history_uses_only_past_percentiles_and_flags_extremes(self):
        hi_c, lo_c = VolCond("h", "high"), VolCond("l", "low")
        calm = lambda h: (99.9, 100.1) if h % 2 else (99.8, 100.2)              # small, slightly varying ranges
        t = 0
        for c in (hi_c, lo_c):
            t = feed(c, 24 + 520, rng=calm)
        big = lambda h: (95.0, 105.0)
        t2 = feed(hi_c, 30, rng=big, t0=t)
        feed(lo_c, 30, rng=big, t0=t)
        self.assertTrue(hi_c.open(t2))
        self.assertFalse(lo_c.open(t2))
        t3 = feed(lo_c, 27, rng=lambda h: (99.99, 100.01), t0=t2)                # then a very quiet day
        self.assertTrue(lo_c.open(t3))

    def test_vol_state_is_false_before_enough_samples(self):
        c = VolCond("h", "high")
        t = feed(c, 24 + 100, rng=lambda h: (90.0, 110.0))
        self.assertFalse(c.open(t))

    def test_vol_rejects_a_bad_mode(self):
        with self.assertRaises(ValueError):
            VolCond("x", "medium")

    def test_move_conditions_fire_only_after_the_lookback_and_only_in_their_direction(self):
        fall, rise = MoveCond("f", 4 * H, -0.03, "fall"), MoveCond("r", 4 * H, 0.03, "rise")
        px = lambda m: 100.0 if m < 5 * 60 else 100.0 - (m - 5 * 60) * 0.02          # a steady fall of 1.2 percent an hour after hour 5
        seen_fall, seen_rise, early = False, False, False
        for m in range(12 * 60):
            t = m * 60
            fall.update(t, px(m), px(m), px(m), px(m))
            rise.update(t, px(m), px(m), px(m), px(m))
            if m < 4 * 60:
                early = early or fall.open(t + 60)
            seen_fall = seen_fall or fall.open(t + 60)
            seen_rise = seen_rise or rise.open(t + 60)
        self.assertFalse(early)                                                    # not before 4 hours of history exist
        self.assertTrue(seen_fall)
        self.assertFalse(seen_rise)

    def test_move_rise_and_bad_direction(self):
        c = MoveCond("r", 4 * H, 0.03, "rise")
        for m in range(8 * 60):
            p = 100.0 if m < 4 * 60 else 100.0 + (m - 4 * 60) * 0.03
            c.update(m * 60, p, p, p, p)
        self.assertTrue(c.open(8 * 60 * 60))
        with self.assertRaises(ValueError):
            MoveCond("x", H, 0.1, "sideways")

    def test_state_conditions_do_not_peek_at_the_current_bar_when_deciding_the_next_fill(self):
        c = MoveCond("f", H, -0.01, "fall")
        for m in range(70):
            c.update(m * 60, 100.0, 100.0, 100.0, 100.0)
        before = c.open(70 * 60)
        self.assertFalse(before)
        c.update(70 * 60, 100.0, 100.0, 97.0, 97.0)                               # the next closed bar crashes: only now does the state change
        self.assertTrue(c.open(71 * 60))


class TestRandomGateAndFractions(unittest.TestCase):
    def test_random_gate_is_deterministic_and_matches_p(self):
        g = RandomGate("r", 0.3, "salt")
        opens = [g.open(h * H + 17) for h in range(20000)]
        self.assertAlmostEqual(sum(opens) / len(opens), 0.3, delta=0.015)
        g2 = RandomGate("r", 0.3, "salt")
        self.assertEqual(opens, [g2.open(h * H + 17) for h in range(20000)])
        self.assertNotEqual(opens, [RandomGate("r", 0.3, "other").open(h * H) for h in range(20000)])
        self.assertTrue(all(g.open(h * H) == g.open(h * H + 3599) for h in range(200)))      # constant within an hour
        self.assertFalse(any(RandomGate("z", 0.0, "s").open(h * H) for h in range(500)))
        self.assertTrue(all(RandomGate("o", 1.0, "s").open(h * H) for h in range(500)))
        with self.assertRaises(ValueError):
            RandomGate("bad", 1.5, "s")

    def test_measured_fractions_for_time_conditions(self):
        t0 = ts(2023, 1, 2, 0, 0, 0)                                                # a Monday
        n = 28 * 1440
        tsl = [t0 + 60 * i for i in range(n)]
        f = [100.0] * n
        fr, total = measure_open_fractions(tsl, f, f, f, f, [t0 + 3 * 86400 + 13 * H], t0)
        self.assertEqual(total, n)
        self.assertAlmostEqual(fr["S_asia"], 8 / 24, places=2)
        self.assertAlmostEqual(fr["S_london"], 4 / 24, places=2)
        self.assertAlmostEqual(fr["D_weekend"], 2 / 7, places=2)
        self.assertAlmostEqual(fr["D_mon"], 1 / 7, places=2)
        self.assertGreater(fr["M_post"], 0.0)
        self.assertEqual(fr["L_fall4h"], 0.0)
        self.assertEqual(set(fr), set(C.CONDITION_IDS))

    def test_sixteen_conditions_with_the_declared_ids(self):
        cs = make_conditions([])
        self.assertEqual(tuple(cs), C.CONDITION_IDS)
        self.assertEqual(len(cs), 16)
        self.assertIsNot(make_conditions([])["V_low"], cs["V_low"])               # fresh stateful objects each call


class TestWrapper(unittest.TestCase):
    DROP = [100.0] * 9 + [97.0] * 15

    def go(self, strat, prices=None):
        return simulate(hourly_steps(prices or self.DROP), strat, cfg(balance=10000.0, leverage=2.0))

    def test_closed_condition_blocks_every_buy_open_equals_bare(self):
        bare = self.go(ShortReversal(1, 3))
        self.assertEqual(sum(1 for f in bare.fills if f[5] > 0), 1)
        always = self.go(ConditionGated(ShortReversal(1, 3), RandomGate("o", 1.0, "s")))
        self.assertEqual(bare.fills, always.fills)
        never = ConditionGated(ShortReversal(1, 3), RandomGate("z", 0.0, "s"))
        res = self.go(never)
        self.assertEqual(len(res.fills), 0)
        self.assertGreater(never.stats["bars_closed"], 0)

    def test_session_condition_gates_by_fill_time_and_state_stays_consistent(self):
        prices = []
        for day in range(3):
            prices += [100.0 if h not in (3, 10) else 97.0 for h in range(24)]
        g = ConditionGated(ShortReversal(1, 2), SessionCond("s", 8, 12))
        res = self.go(g, prices)
        buys = [f for f in res.fills if f[5] > 0]
        sells = [f for f in res.fills if f[5] < 0]
        self.assertEqual(len(buys), len(sells))
        self.assertGreaterEqual(len(buys), 1)
        for f in buys:
            self.assertTrue(8 * H <= f[1] % 86400 < 12 * H + 120, f[1] % 86400)

    def test_hold_cap_closes_old_positions(self):
        g = ConditionGated(ShortReversal(1, 6), RandomGate("o", 1.0, "s"), max_hold_h=2)
        res = self.go(g)
        self.assertEqual(g.stats["hold_cap_closes"], 1)

    def test_prefix_invariance_decisions_on_truncated_data_are_identical(self):
        """Evidence item 6: a decision at time t must not depend on bars after t. Run the SAME wrapped strategy on the full series and on a truncated prefix; every fill
        that is clearly inside the prefix (before the forced end-of-data close) must be identical. V_high, a move condition, the random gate and a macro window."""
        import random
        rng = random.Random(11)
        prices, p = [], 100.0
        for h in range(1100):
            vol = 0.04 if (h // 150) % 2 else 0.004                       # alternating calm and violent stretches so V_high and the move conditions toggle
            p *= 1.0 + rng.uniform(-vol, vol)
            prices.append(p)
        full = hourly_steps(prices)
        cut_hours = 900
        pre = hourly_steps(prices[:cut_hours])
        events = [full.ts[0] + k * 37 * H + 5 * H for k in range(40)]
        makers = {"V_high": lambda: VolCond("v", "high"), "L_fall4h": lambda: MoveCond("m", 4 * H, -0.02, "fall"), "random": lambda: RandomGate("r", 0.4, "salt"),
                  "M_post": lambda: MacroWindowCond("w", events, 30 * 60, 3 * H)}
        horizon = pre.ts[-1] - 6 * H                                      # leave room before the truncated run's forced close at its last bar
        for name, mk in makers.items():
            res_full = simulate(full, ConditionGated(ShortReversal(1, 3), mk()), cfg(balance=10000.0, leverage=2.0))
            res_pre = simulate(pre, ConditionGated(ShortReversal(1, 3), mk()), cfg(balance=10000.0, leverage=2.0))
            a = [f for f in res_full.fills if f[1] <= horizon]
            b = [f for f in res_pre.fills if f[1] <= horizon]
            self.assertGreater(len(a), 0, name)                           # the comparison is not vacuous
            self.assertEqual(a, b, name)

    def test_measure_both_matches_the_plain_measure_and_masks_the_denominator(self):
        t0 = ts(2024, 1, 1, 0, 0, 0)
        n = 3 * 1440
        tt = [t0 + 60 * i for i in range(n)]
        flat = [100.0] * n
        mask = lambda now: 8 * H <= now % 86400 < 12 * H
        fa, ta, fm, tm = C.measure_both(tt, flat, flat, flat, flat, [], t0, mask)
        plain, tp = C.measure_open_fractions(tt, flat, flat, flat, flat, [], t0)
        self.assertEqual((fa, ta), (plain, tp))
        self.assertEqual(tm, 3 * 4 * 60)
        self.assertAlmostEqual(fm["S_london"], 1.0)                      # inside the mask the 08-12 session is always open
        self.assertAlmostEqual(fm["S_overlap"], 0.0)
        self.assertAlmostEqual(fa["S_london"], 4 / 24.0, places=3)
        fa2, ta2, fm2, tm2 = C.measure_both(tt, flat, flat, flat, flat, [], t0)
        self.assertEqual((fm2, tm2), (fa2, ta2))                         # no mask: both pairs agree

    def test_module_has_no_risk_ledger_or_broker_code(self):
        src = open(C.__file__).read()
        for bad in ("src.risk", "Ledger", "informational", "mt5", "telegram"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
