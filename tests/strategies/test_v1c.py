"""v1c (SR hierarchy), its tier helper, the intraday rule and the v1a intraday flag. Synthetic data only.

Channels are planted through a stub tier provider so each rule is tested in isolation; the real TierState (bars, warm-up, weekly
aggregation, look-ahead) is tested separately. Prices are around 100, equity 10,000, margin leverage 4 (as the registry sets v1c).
"""
import random
import unittest

from src.backtester import prefix_invariance, simulate
from src.strategies import DipBuyer, SrHierarchy, TierState
from src.strategies import intraday
from src.strategies import mtf
from src.strategies import sr as srmod
from tests.backtester.helpers import cfg
from .helpers import DAY0, daily_steps, flat_row, minute_bars, walk_with_drops

E0 = 10000.0


def at(h, m=0, day=0):
    """Bar index == minutes since DAY0 (a Tuesday, 00:00 UTC); also the ctx.now offset in minutes of an order submitted at that bar's open."""
    return day * 1440 + h * 60 + m


def rows_from(points, total):
    """points: [(index, price)]; price holds until the next point. One flat row per minute; extra raw rows via dict {index: row}."""
    pts = sorted(points)
    rows, k, p = [], 0, pts[0][1]
    for i in range(total):
        while k < len(pts) and pts[k][0] <= i:
            p = pts[k][1]
            k += 1
        rows.append(flat_row(p))
    return rows


class StubTiers:
    def __init__(self, channels, bar_fn=None):
        self.channels = {1: None, 2: None, 3: None}
        self.channels.update(channels)
        self.bar_fn, self.now, self.calls = bar_fn, 0, []
        self.first_avail = {1: None, 2: None, 3: None}

    def update(self, view):
        self.now = view.last_ts + 60

    def last_bar_for_check(self, tier):
        self.calls.append(tier)
        return self.bar_fn(tier, self.now) if self.bar_fn else None


def go(rows, channels, bar_fn=None, **kw):
    p = dict(entry="E2", drop=None, prox=0.005, buffer=0.005, reach=0.03, loss_limit=0.05)
    p.update(kw)
    st = StubTiers(channels, bar_fn)
    s = SrHierarchy(tiers=st, **p)
    res = simulate(minute_bars(rows), s, cfg(balance=E0, leverage=4.0))
    return res, s


def buys(res):
    return [f for f in res.fills if f[5] > 0]


def sells(res):
    return [f for f in res.fills if f[5] < 0]


def notional(f):
    return f[6] * f[7]


A1 = (100.5, 99.5, 30)                         # a tier channel around 100
RES = (108.0, 106.0, 20)                       # a resistance above
BASE = [(0, 110.0), (at(10), 100.2)]           # outside every channel, then inside A1 at 10:00 (signal at the 10:00 bar)


class TestIntradayRule(unittest.TestCase):
    def test_weekday_and_entry_cutoffs(self):
        tue = DAY0
        self.assertEqual(intraday.weekday(tue), 1)
        fri, sat = DAY0 + 3 * 86400, DAY0 + 4 * 86400
        self.assertEqual((intraday.weekday(fri), intraday.weekday(sat)), (4, 5))
        self.assertTrue(intraday.entry_allowed(tue + 17 * 3600 + 59 * 60))
        self.assertFalse(intraday.entry_allowed(tue + 18 * 3600))
        self.assertTrue(intraday.entry_allowed(fri + 11 * 3600 + 59 * 60))
        self.assertFalse(intraday.entry_allowed(fri + 12 * 3600))
        self.assertFalse(intraday.entry_allowed(sat + 10 * 3600))
        self.assertFalse(intraday.entry_allowed(DAY0 + 5 * 86400 + 10 * 3600))                     # Sunday 10:00
        self.assertTrue(intraday.entry_allowed(DAY0 + 6 * 86400 + 10 * 3600))                      # Monday 10:00

    def test_must_flatten_at_20_or_when_the_date_changes(self):
        d = DAY0 // 86400
        self.assertFalse(intraday.must_flatten(DAY0 + 20 * 3600 - 60, d))
        self.assertTrue(intraday.must_flatten(DAY0 + 20 * 3600, d))
        self.assertTrue(intraday.must_flatten(DAY0 + 86400 + 60, d))                  # a data hole across midnight
        self.assertFalse(intraday.must_flatten(DAY0 + 19 * 3600, d, 20))
        self.assertTrue(intraday.must_flatten(DAY0 + 19 * 3600, d, 19))


class TestEntryAndProximity(unittest.TestCase):
    def test_enters_inside_the_channel_at_the_next_open_with_tp_at_the_resistance_lower_edge(self):
        res, s = go(rows_from(BASE, at(21)), {1: [A1, RES]})
        b = buys(res)
        self.assertEqual(len(b), 1)
        self.assertEqual(b[0][0], at(10) + 1)                                  # signal bar at(10), fill at the next bar
        self.assertAlmostEqual(notional(b[0]), 0.25 * E0, delta=1.0)           # tier 1: unit x 1
        self.assertEqual(res.submissions[0][7], 106.0)                         # tp = lower edge of the resistance
        self.assertEqual(s.stats["entries"], 1)

    def test_proximity_above_the_top_is_limited_to_x(self):
        top = A1[0]
        near = top * 1.004                      # within X = 0.5%
        far = top * 1.006
        r1, _ = go(rows_from([(0, 110.0), (at(10), near)], at(12)), {1: [A1, RES]})
        r2, _ = go(rows_from([(0, 110.0), (at(10), far)], at(12)), {1: [A1, RES]})
        self.assertEqual((len(buys(r1)), len(buys(r2))), (1, 0))

    def test_price_below_the_bottom_is_not_support(self):
        res, _ = go(rows_from([(0, 110.0), (at(10), 99.4)], at(12)), {1: [A1, RES]})
        self.assertEqual(len(buys(res)), 0)

    def test_no_resistance_means_no_trade_and_a_count(self):
        res, s = go(rows_from(BASE, at(12)), {1: [A1]})
        self.assertEqual(len(buys(res)), 0)
        self.assertEqual(s.stats["skip_no_tp"], 1)

    def test_tp_rule_any_versus_ge_tier(self):
        ch = {2: [(100.5, 99.5, 30), (103.0, 102.0, 9)], 1: [(101.2, 100.9, 9)]}
        r_any, _ = go(rows_from(BASE, at(12)), ch, tp_rule="any")
        r_ge, _ = go(rows_from(BASE, at(12)), ch, tp_rule="ge_tier")
        self.assertEqual(r_any.submissions[0][7], 100.9)                      # the nearest resistance of any tier
        self.assertEqual(r_ge.submissions[0][7], 102.0)                       # only tiers >= the entry tier (2)

    def test_e1_needs_the_overreaction_drop_and_a_channel(self):
        ch = {1: [A1, RES]}
        drop_rows = rows_from([(0, 101.5), (at(10), 101.5)], at(12))
        drop_rows[at(10) + 1] = (101.5, 101.5, 100.2, 100.2)                   # 1.28% drop in one minute into the channel
        for i in range(at(10) + 2, at(12)):
            drop_rows[i] = flat_row(100.2)
        res, s = go(drop_rows, ch, entry="E1", drop=0.01)
        self.assertEqual(len(buys(res)), 1)
        slow = rows_from([(0, 101.5)] + [(at(8) + 2 * k, 101.5 - 0.013 * k) for k in range(100)], at(12))   # a slow slide, never 1% in 15 min
        res2, _ = go(slow, ch, entry="E1", drop=0.01)
        self.assertEqual(len(buys(res2)), 0)
        res3, _ = go(drop_rows, ch, entry="E1", drop=0.02)
        self.assertEqual(len(buys(res3)), 0)                                   # 1.28% is below T = 2%

    def test_signal_is_a_rising_edge_only(self):
        res, s = go(rows_from(BASE, at(19)), {1: [A1, RES]})
        self.assertEqual(s.stats["signals"], 1)

    def test_cooldown_after_an_abandon(self):
        pts = BASE + [(at(10, 20), 98.9), (at(10, 30), 100.2), (at(10, 40), 98.9)]
        res, s = go(rows_from(pts, at(12)), {1: [A1, RES, (98.0, 97.0, 5)]})
        self.assertEqual(s.stats["exit_abandon"], 1)
        self.assertGreaterEqual(s.stats["skip_cooldown"], 1)                    # re-entry inside the 60 minutes is refused


class TestSizing(unittest.TestCase):
    def test_multiplier_by_tier(self):
        for tier, mult in ((1, 1), (2, 2), (3, 4)):
            res, _ = go(rows_from(BASE, at(12)), {tier: [A1], 1: [RES]} if tier != 1 else {1: [A1, RES]})
            self.assertAlmostEqual(notional(buys(res)[0]), 0.25 * mult * E0, delta=1.0, msg=tier)

    def test_control_has_one_fixed_leg(self):
        for tier in (1, 3):
            res, _ = go(rows_from(BASE, at(12)), {tier: [A1], 1: [RES]} if tier != 1 else {1: [A1, RES]}, scaling=False)
            self.assertAlmostEqual(notional(buys(res)[0]), 0.5 * E0, delta=1.0)


# a chain of adjacent deeper channels, each within the abandon buffer of the previous one's bottom
CHAIN = {3: [(100.5, 99.5, 30), (99.8, 98.9, 30), (99.2, 98.3, 30), (98.6, 97.7, 30)], 1: [RES]}
CHAIN_PTS = BASE + [(at(10, 10), 99.2), (at(10, 20), 98.7), (at(10, 30), 98.1)]


class TestAddsAndCap(unittest.TestCase):
    def test_adds_at_deeper_channels_and_the_cap_binds(self):
        res, s = go(rows_from(CHAIN_PTS, at(21)), CHAIN, loss_limit=0.5)
        b = buys(res)
        self.assertGreaterEqual(s.stats["adds"], 1)
        self.assertEqual(len(b), 1 + s.stats["adds"])
        self.assertLessEqual(len(b), 4)
        self.assertGreaterEqual(s.stats["skip_cap"], 1)                                          # the 2.0 x equity cap blocked an add
        peak = max(c[3] for c in s.campaigns)
        self.assertLessEqual(peak, 2.0 + 0.05)
        self.assertAlmostEqual(notional(b[0]), 1.0 * E0, delta=1.0)                              # tier 3 entry: 4 units

    def test_cap_clips_the_second_leg_to_the_headroom(self):
        res, s = go(rows_from(CHAIN_PTS, at(10, 15)), CHAIN, loss_limit=0.5)
        b = buys(res)
        self.assertEqual(len(b), 2)
        total = notional(b[0]) * (99.2 / b[0][7]) + notional(b[1])
        self.assertLessEqual(total, 2.0 * (E0 - 100.0) + 5.0)
        self.assertLess(notional(b[1]), E0)                                                      # clipped below the 4 units

    def test_at_most_three_adds(self):
        n = 8
        ch = {1: [(100.5 * 0.994 ** i, 99.5 * 0.994 ** i, 30) for i in range(n)] + [RES]}
        pts = [(0, 110.0)] + [(at(10, 5 * i), 100.2 * 0.994 ** i) for i in range(n)]
        res, s = go(rows_from(pts, at(12)), ch, loss_limit=0.5, buffer=0.01)
        self.assertEqual(s.stats["adds"], 3)
        self.assertEqual(len(buys(res)), 4)

    def test_control_never_adds(self):
        res, s = go(rows_from(CHAIN_PTS, at(12)), CHAIN, loss_limit=0.5, scaling=False)
        self.assertEqual(len(buys(res)), 1)
        self.assertEqual(s.stats["adds"], 0)

    def test_no_add_for_the_same_or_a_shallower_channel_or_upward(self):
        ch = {1: [A1, RES]}
        res, s = go(rows_from(BASE + [(at(10, 10), 99.7), (at(10, 20), 100.4)], at(12)), ch)
        self.assertEqual(s.stats["adds"], 0)

    def test_stronger_tier_overlap_allows_an_add(self):
        ch = {1: [A1, RES], 2: [(99.0, 98.0, 5)]}
        res, s = go(rows_from(BASE + [(at(10, 10), 99.2)], at(12)), ch, loss_limit=0.5)
        self.assertEqual(s.stats["adds"], 1)
        self.assertAlmostEqual(notional(buys(res)[1]), 0.5 * E0, delta=E0 * 0.02)                # tier 2 multiplier


class TestExits(unittest.TestCase):
    Z = (98.0, 97.0, 5)                          # a deeper channel that keeps support "reachable" without being nearby

    def test_abandon_uses_the_buffer_below_the_channel_bottom(self):
        ch = {1: [A1, RES, self.Z]}
        thr = 99.5 * (1 - 0.005)                 # 99.0025
        hold, s1 = go(rows_from(BASE + [(at(10, 10), thr + 0.05)], at(12)), ch)
        gone, s2 = go(rows_from(BASE + [(at(10, 10), thr - 0.05)], at(12)), ch)
        self.assertEqual((s1.stats["exit_abandon"], s2.stats["exit_abandon"]), (0, 1))
        self.assertEqual(len(sells(gone)), 1)

    def test_abandon_on_tier2_waits_for_a_complete_1h_bar_closed_after_the_signal(self):
        rows = rows_from(BASE + [(at(10, 10), 98.9)], at(14))

        def bar_fn(tier, now):                     # the last COMPLETE 1h bar: (t_open, close)
            t_open = (now // 3600) * 3600 - 3600
            return (t_open, rows[(t_open + 3599 - DAY0) // 60][3]) if t_open >= DAY0 else None
        ch = {2: [A1], 1: [RES, self.Z]}
        res, s = go(rows, ch, bar_fn)
        self.assertEqual(s.stats["exit_abandon"], 1)
        sell = sells(res)[0]
        self.assertGreaterEqual(sell[1], DAY0 + 11 * 3600)                     # not before the 10:00-11:00 bar has closed
        self.assertEqual(set(s.tiers.calls), {2})

    def test_abandon_on_tier3_ignores_a_stale_bar(self):
        calls = []
        rows = rows_from(BASE + [(at(10, 10), 98.9)], at(14))

        def bar_fn(tier, now):
            calls.append(tier)
            return (DAY0 - 86400, 98.0)             # yesterday's daily bar, closed before the signal: must be ignored
        res, s = go(rows, {3: [A1], 1: [RES, self.Z]}, bar_fn)
        self.assertEqual(set(calls), {3})
        self.assertEqual(s.stats["exit_abandon"], 0)

    def test_abandon_on_tier3_fires_on_a_complete_1h_close_below_the_anchor(self):
        rows = rows_from(BASE + [(at(10, 10), 98.9)], at(14))

        def bar_fn(tier, now):
            t_open = (now // 3600) * 3600 - 3600
            return (t_open, rows[(t_open + 3599 - DAY0) // 60][3]) if t_open >= DAY0 else None
        res, s = go(rows, {3: [A1], 1: [RES, self.Z]}, bar_fn)
        self.assertEqual(s.stats["exit_abandon"], 1)
        self.assertEqual(set(s.tiers.calls), {3})
        self.assertGreaterEqual(sells(res)[0][1], DAY0 + 11 * 3600)

    def test_anchor_is_the_deepest_strongest_channel_within_d_not_the_first(self):
        Q = (98.6, 97.7, 30)                      # same tier and strength as A1, deeper, inside D = 3% of 100.2
        thr_a = 99.5 * 0.995
        held, s1 = go(rows_from(BASE + [(at(10, 10), thr_a - 0.1)], at(12)), {1: [A1, RES, Q]})
        gone, s2 = go(rows_from(BASE + [(at(10, 10), 97.7 * 0.995 - 0.1)], at(12)), {1: [A1, RES, Q]})
        self.assertEqual((s1.stats["exit_abandon"], s2.stats["exit_abandon"]), (0, 1))     # v2 would have abandoned the first
        # D interaction: with D = 0.5% the deeper channel is out of reach, the anchor is the entry channel again
        near, s3 = go(rows_from(BASE + [(at(10, 10), thr_a - 0.1)], at(12)), {1: [A1, RES, Q]}, reach=0.005)
        self.assertEqual(s3.stats["exit_abandon"], 1)

    def test_anchor_ignores_tiers_below_the_entry_tier_and_prefers_the_highest_tier(self):
        low = (97.5, 96.5, 99)
        rows = rows_from(BASE + [(at(10, 10), 98.9)], at(14))

        def bar_fn(tier, now):
            t_open = (now // 3600) * 3600 - 3600
            return (t_open, rows[(t_open + 3599 - DAY0) // 60][3]) if t_open >= DAY0 else None
        r, s = go(rows, {2: [A1], 1: [low, RES]}, bar_fn)
        self.assertEqual(s.stats["exit_abandon"], 1)                          # the tier-1 channel is below the entry tier 2
        hi = (97.5, 96.5, 1)
        r2, s2 = go(rows, {1: [A1, RES], 3: [hi]}, bar_fn)
        self.assertEqual(s2.stats["exit_abandon"], 0)                         # tier-3 channel (weak) outranks the stronger tier-1 one

    def test_adds_are_possible_when_the_next_channel_is_deeper_than_the_buffer(self):
        B = (97.0, 96.0, 30)
        pts = BASE + [(at(10, 10), 96.5)]
        res, s = go(rows_from(pts, at(21)), {1: [A1, RES, B]}, reach=0.06, loss_limit=0.5)
        self.assertEqual((s.stats["adds"], s.stats["exit_abandon"]), (1, 0))
        res2, s2 = go(rows_from(pts, at(21)), {1: [A1, RES, B]}, reach=0.03, loss_limit=0.5)
        self.assertEqual((s2.stats["adds"], s2.stats["exit_abandon"]), (0, 1))   # D = 3%: B is out of reach, the old behaviour

    def test_take_profit_inside_the_entry_bar_is_a_campaign_not_a_rejection(self):
        rows = rows_from(BASE, at(12))
        rows[at(10) + 1] = (100.2, 107.0, 100.2, 106.5)
        res, s = go(rows, {1: [A1, RES]})
        self.assertEqual(s.stats["skip_rejected"], 0)
        self.assertEqual(s.stats["entries"], 1)
        self.assertEqual(len(s.campaigns), 1)
        self.assertEqual((s.campaigns[0][6], s.stats["exit_tp"]), ("tp", 1))
        self.assertGreater(s.campaigns[0][5], 0.0)

    def test_no_reachable_support_exit_only_when_under_water(self):
        ch = {1: [A1, RES]}
        down, s1 = go(rows_from(BASE + [(at(10, 10), 99.4)], at(12)), ch)
        up, s2 = go(rows_from(BASE + [(at(10, 10), 103.0)], at(12)), ch, reach=0.01)
        self.assertEqual(s1.stats["exit_no_support"], 1)
        self.assertEqual(s2.stats["exit_no_support"], 0)

    def test_reach_distance_d(self):
        ch = {1: [A1, RES, (99.0, 98.0, 5)]}        # support just under: top 99.0 is 0.4% below 99.4
        near, s1 = go(rows_from(BASE + [(at(10, 10), 99.4)], at(12)), ch, reach=0.01)
        far, s2 = go(rows_from(BASE + [(at(10, 10), 99.4)], at(12)), ch, reach=0.002)
        self.assertEqual((s1.stats["exit_no_support"], s2.stats["exit_no_support"]), (0, 1))

    def test_loss_limit_uses_the_bar_low_and_the_threshold(self):
        ch = {3: [A1], 1: [RES]}                    # 1.0 x E0 notional
        kw = dict(buffer=0.5, reach=0.5, loss_limit=0.03)
        rows = rows_from(BASE, at(12))
        rows[at(10, 30)] = (100.2, 100.2, 96.9, 100.2)                          # low: loss 10000/100.2 x 3.3 = 329 > 300
        hit, s = go(rows, ch, **kw)
        rows2 = rows_from(BASE, at(12))
        rows2[at(10, 30)] = (100.2, 100.2, 97.5, 100.2)                         # loss 269 < 300
        ok, s2 = go(rows2, ch, **kw)
        self.assertEqual((s.stats["exit_loss_limit"], s2.stats["exit_loss_limit"]), (1, 0))
        self.assertEqual(s.campaigns[0][6], "loss_limit")
        self.assertAlmostEqual(s.campaigns[0][4], 0.0329, delta=0.001)          # max adverse excursion share of E0
        self.assertEqual(sells(hit)[0][0], at(10, 30) + 1)                      # market close at the next open

    def test_take_profit_ends_the_campaign_without_a_cooldown(self):
        res, s = go(rows_from(BASE + [(at(10, 30), 107.0)], at(12)), {1: [A1, RES]})
        self.assertEqual(s.stats["exit_tp"], 1)
        self.assertEqual(sells(res)[0][7], 106.0)


class TestIntradayEngine(unittest.TestCase):
    def test_position_open_at_1959_is_flat_at_the_2000_open(self):
        res, s = go(rows_from(BASE, at(22)), {1: [A1, RES]})
        sub = [x for x in res.submissions if x[8]]                              # reduce-only close
        self.assertEqual(sub[0][0], at(19, 59))                                 # submitted when the 19:59 bar closes (ctx.now = 20:00)
        self.assertEqual(sells(res)[0][1], DAY0 + 20 * 3600)                    # fills at the 20:00 open
        self.assertEqual(res.trades[0][7], DAY0 + 20 * 3600)
        self.assertEqual(s.stats["exit_flat"], 1)

    def test_flat_hour_19_sensitivity(self):
        res, _ = go(rows_from(BASE, at(22)), {1: [A1, RES]}, flat_hour=19)
        self.assertEqual(sells(res)[0][1], DAY0 + 19 * 3600)

    def test_entry_cutoff_at_1800(self):
        ok, _ = go(rows_from([(0, 110.0), (at(17, 58), 100.2)], at(20)), {1: [A1, RES]})        # ctx.now 17:59
        late, s = go(rows_from([(0, 110.0), (at(17, 59), 100.2)], at(20)), {1: [A1, RES]})      # ctx.now 18:00
        self.assertEqual((len(buys(ok)), len(buys(late))), (1, 0))
        self.assertEqual(s.stats["skip_time"], 1)

    def test_friday_cutoff_and_weekend(self):
        fri, sat = 3, 4
        ok, _ = go(rows_from([(0, 110.0), (at(11, 58, fri), 100.2)], at(20, 0, fri)), {1: [A1, RES]})
        late, _ = go(rows_from([(0, 110.0), (at(11, 59, fri), 100.2)], at(20, 0, fri)), {1: [A1, RES]})
        wkend, _ = go(rows_from([(0, 110.0), (at(10, 0, sat), 100.2)], at(20, 0, sat)), {1: [A1, RES]})
        self.assertEqual((len(buys(ok)), len(buys(late)), len(buys(wkend))), (1, 0, 0))

    def test_friday_position_is_flat_by_2000_so_nothing_crosses_the_weekend(self):
        res, _ = go(rows_from([(0, 110.0), (at(9, 0, 3), 100.2)], at(23, 0, 4)), {1: [A1, RES]})
        self.assertEqual(sells(res)[0][1], DAY0 + 3 * 86400 + 20 * 3600)
        self.assertEqual(len(res.trades), 1)

    def test_adds_respect_the_entry_cutoff(self):
        pts = [(0, 110.0), (at(17, 40), 100.2), (at(17, 50), 99.2)]
        res, s = go(rows_from(pts, at(18, 30)), CHAIN, loss_limit=0.5)
        self.assertGreaterEqual(s.stats["adds"], 1)                                                  # 17:50 add: ctx.now 17:51 < 18:00
        pts2 = [(0, 110.0), (at(17, 40), 100.2), (at(18, 5), 99.2)]
        res2, s2 = go(rows_from(pts2, at(19, 30)), CHAIN, loss_limit=0.5)
        self.assertEqual(s2.stats["adds"], 0)


class TestV1aIntraday(unittest.TestCase):
    def run_dd(self, hour, intr):
        rows = rows_from([(0, 100.0), (at(hour), 100.0)], at(hour) + 1500)
        rows[at(hour)] = (100.0, 100.0, 98.5, 98.5)
        for i in range(at(hour) + 1, len(rows)):
            rows[i] = flat_row(98.5)
        s = DipBuyer(0.01, "fix2", 0.03, "all", False, intr)
        return simulate(minute_bars(rows), s, cfg(balance=E0, leverage=4.0)), s

    def test_flat_at_2000_only_when_intraday(self):
        res, s = self.run_dd(10, True)
        self.assertEqual(len(res.trades), 1)
        self.assertEqual(res.trades[0][7], DAY0 + 20 * 3600)
        self.assertEqual(s.stats["flats"], 1)
        res2, _ = self.run_dd(10, False)
        self.assertGreater(res2.trades[0][7], DAY0 + 86400 - 1)                  # the v1 behaviour: held to the 24 h time stop

    def test_late_entry_refused_when_intraday(self):
        res, s = self.run_dd(18, True)
        self.assertEqual(len(res.trades), 0)
        self.assertEqual(s.stats["skip_intraday"], 1)
        res2, _ = self.run_dd(18, False)
        self.assertEqual(len(res2.trades), 1)


class TestGateAndReport(unittest.TestCase):
    def test_informativeness_gate_and_report_fields(self):
        import importlib.util
        import os
        from tests.backtester.helpers import ROOT
        sp = importlib.util.spec_from_file_location("p3g", os.path.join(ROOT, "scripts", "phase3_run.py"))
        P3 = importlib.util.module_from_spec(sp)
        sp.loader.exec_module(P3)
        camps = [[0, 1, 1, 0.5, 0.01, 0.002, "tp", 1]] * 18 + [[0, 1, 3, 1.2, 0.04, -0.056, "loss_limit", 2]] * 2
        r = P3.campaign_report(camps, [0.01, -0.03], 0.05)
        self.assertEqual((r["adds_total"], r["with_adds"], r["campaigns"]), (4, 2, 20))
        self.assertAlmostEqual(r["with_adds_share"], 0.10)
        self.assertAlmostEqual(r["loss_limit_overshoot_max"], 0.006)         # lost 5.6% against a 5% limit
        self.assertEqual(P3.scaling_label(r), "informative")                  # exactly 10% passes
        r2 = P3.campaign_report(camps[:19] + [camps[0]], [0.0], 0.05)
        self.assertEqual(P3.scaling_label(r2), "NOT INFORMATIVE ON SCALING")
        self.assertEqual(P3.scaling_label(P3.campaign_report([], [], 0.05)), "NOT INFORMATIVE ON SCALING")
        self.assertEqual(P3.scaling_label(None), "NOT INFORMATIVE ON SCALING")


class TestTierState(unittest.TestCase):
    def test_best_support_prefers_the_longest_timeframe_then_strength(self):
        ch = {1: [(100.5, 99.5, 50)], 2: [(100.5, 99.5, 10), (100.4, 99.6, 20)], 3: None}
        self.assertEqual(mtf.best_support(100.0, ch, 0.005), (2, 100.4, 99.6, 20))
        ch[3] = [(100.5, 99.0, 1)]
        self.assertEqual(mtf.best_support(100.0, ch, 0.005)[0], 3)
        self.assertIsNone(mtf.best_support(99.4, {1: [(100.5, 99.5, 5)]}, 0.005))               # fell through
        self.assertIsNone(mtf.best_support(100.5 * 1.006, {1: [(100.5, 99.5, 5)]}, 0.005))      # beyond X above the top
        self.assertIsNotNone(mtf.best_support(100.5 * 1.004, {1: [(100.5, 99.5, 5)]}, 0.005))
        self.assertIsNone(mtf.best_support(100.0, {1: None, 2: None, 3: None}, 0.005))

    def test_reachable(self):
        self.assertTrue(mtf.reachable(100.0, {1: [(100.5, 99.5, 1)]}, 0.01))                     # inside
        self.assertTrue(mtf.reachable(100.0, {2: [(99.5, 98.0, 1)]}, 0.01))                      # top 0.5% below
        self.assertFalse(mtf.reachable(100.0, {2: [(98.5, 98.0, 1)]}, 0.01))                     # top 1.5% below
        self.assertFalse(mtf.reachable(100.0, {1: [(103.0, 101.0, 1)]}, 0.5))                    # entirely above price

    def test_check_bar_maps_the_reference_tier_to_the_next_shorter_timeframe(self):
        ts = TierState(lambda tier, bars: None)
        ts._h.bars = [(0, 1, 1, 1, 11.0, 1)]
        ts._d.bars = [(0, 1, 1, 1, 22.0, 1)]
        self.assertIsNone(ts.last_bar_for_check(1))
        self.assertEqual(ts.last_bar_for_check(2), (0, 11.0))
        self.assertEqual(ts.last_bar_for_check(3), (0, 11.0))                     # v2.1: tier 3 also uses the 1h close

    def test_weekly_bars_are_monday_aligned_and_incomplete_weeks_dropped(self):
        ts = TierState(lambda tier, bars: None)
        d0 = DAY0 // 86400                                                                        # a Tuesday
        days = [(d * 86400, 1.0, 2.0 + d, 0.5, 1.5, 1.0) for d in range(d0, d0 + 20)]             # Tue .. Sun (3 weeks later)
        done = ts.feed_daily(days)
        self.assertEqual(done, 2)                                                                  # week 1 (Tue start) dropped; 2 full weeks
        self.assertEqual(ts.weeks_dropped, 1)
        self.assertEqual(intraday.weekday(ts.weeks[0][0]), 0)                                      # Monday 00:00
        self.assertEqual(ts.weeks[1][0] - ts.weeks[0][0], 7 * 86400)
        self.assertEqual(ts.weeks[0][2], max(b[2] for b in days if ts.weeks[0][0] <= b[0] < ts.weeks[0][0] + 7 * 86400))

    def test_a_missing_day_drops_the_week(self):
        ts = TierState(lambda tier, bars: None)
        d0 = (DAY0 // 86400) - 1                                                                   # Monday
        days = [(d * 86400, 1.0, 2.0, 0.5, 1.5, 1.0) for d in range(d0, d0 + 7) if d != d0 + 3]
        self.assertEqual(ts.feed_daily(days), 0)

    def test_weekly_tier_needs_300_weeks_and_is_never_forward_filled(self):
        rnd = random.Random(5)
        ts = TierState()
        d0 = (DAY0 // 86400) - 1                                                                   # Monday
        p, first = 100.0, None
        for w in range(340):
            days = []
            for k in range(7):
                o = p
                p = o * (1 + rnd.gauss(0, 0.03))
                days.append(((d0 + 7 * w + k) * 86400, o, max(o, p) * 1.01, min(o, p) * 0.99, p, 1.0))
            if ts.feed_daily(days):
                ts.channels[3] = ts._chan(3, ts.weeks)
                if ts.channels[3] is not None and first is None:
                    first = len(ts.weeks)
                if len(ts.weeks) < 300:
                    self.assertIsNone(ts.channels[3], len(ts.weeks))
        self.assertIsNotNone(first)
        self.assertGreaterEqual(first, 300)

    def run_tiers(self, bars, chan_fn, probe):
        ts = TierState(chan_fn)
        seen = {}

        class Rec:
            def on_bar(self, view, ctx):
                ts.update(view)
                if view.n in probe:
                    seen[view.n] = dict(ts.channels)
        simulate(bars, Rec(), cfg(balance=E0, leverage=4.0))
        return ts, seen

    def test_1h_warmup_through_the_view(self):
        bars = walk_with_drops(14 * 1440, seed=6, drops=(), vol=0.002)
        ts, seen = self.run_tiers(bars, None, (300 * 60 - 1,))
        self.assertIsNone(seen[300 * 60 - 1][1])                                                   # 299 hourly bars: not valid
        self.assertIsNotNone(ts.channels[1])
        self.assertGreaterEqual(ts.first_avail[1], DAY0 + 300 * 3600)
        self.assertIsNone(ts.channels[2])                                                          # 14 days: the daily tier is unavailable

    def test_1d_warmup_through_the_view_and_the_weekly_tier_stays_empty(self):
        rnd = random.Random(3)
        prices = [100.0]
        for _ in range(309):
            prices.append(max(10.0, prices[-1] * (1 + rnd.gauss(0, 0.04))))
        bars = daily_steps(prices, highs=[p * 1.02 for p in prices], lows=[p * 0.98 for p in prices])
        ts, seen = self.run_tiers(bars, lambda tier, b: None if tier == 1 else mtf.default_chan_fn(tier, b), (300 * 1440 - 1,))
        self.assertIsNone(seen[300 * 1440 - 1][2])                                                 # 299 daily bars: not valid
        self.assertIsNotNone(ts.channels[2])                                                       # valid once 300 daily bars + a pivot exist
        self.assertGreaterEqual(ts.first_avail[2], DAY0 + 300 * 86400)
        self.assertIsNone(ts.channels[3])                                                          # 44 weeks only: unavailable, not filled
        self.assertIsNone(ts.first_avail[3])


class TestNoLookAhead(unittest.TestCase):
    def test_prefix_invariance_with_planted_channels_on_every_tier(self):
        def chan_fn(tier, bars):
            c = bars[-1][4]
            return ((c * 1.004, c * 0.996, 10),) if len(bars) >= 2 else None
        bars = walk_with_drops(9 * 1440, seed=21, drops=(3000, 6000, 9000), vol=0.0007, drop_pct=0.02)
        cuts = [3010, 6005, 9004, 9 * 1440 - 7, 5 * 1440 + 1, 7 * 1440 + 59]
        for kind in ("E1", "E2"):
            for scaling in (True, False):
                def fac(kind=kind, scaling=scaling):
                    return SrHierarchy(kind, 0.01 if kind == "E1" else None, 0.005, 0.005, 0.03, 0.05, "any", scaling, 20,
                                       tiers=TierState(chan_fn))
                rep = prefix_invariance(bars, fac, cfg(commission_rate=0.0005, balance=E0, leverage=4.0), cuts)
                self.assertTrue(rep["ok"], (kind, scaling, rep["problems"]))
                s = fac()
                res = simulate(bars, s, cfg(balance=E0, leverage=4.0))
                self.assertGreaterEqual(s.stats["entries"], 1, (kind, scaling, s.stats))

    def test_prefix_invariance_with_the_real_port_and_v1a_intraday(self):
        bars = walk_with_drops(24 * 60 * 21, seed=8, drops=(3000, 21000, 24000, 27000), vol=0.0006, drop_pct=0.02)
        c = cfg(commission_rate=0.0005, balance=E0, leverage=4.0)
        cuts = [3010, 21005, 24004, 27500]
        rep = prefix_invariance(bars, lambda: SrHierarchy("E2", None, 0.01, 0.005, 0.03, 0.05), c, cuts)
        self.assertTrue(rep["ok"], rep["problems"])
        rep = prefix_invariance(bars, lambda: DipBuyer(0.01, "sr1h", 0.02, "all", False, True), c, cuts)
        self.assertTrue(rep["ok"], rep["problems"])


if __name__ == "__main__":
    unittest.main()
