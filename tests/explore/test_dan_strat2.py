"""Dan Strat 2.0 (src/explore/dan_strat2.py) and the regime rules. Synthetic data only, except one comparison with the stored BTC closes."""
import calendar
import importlib.util
import json
import os
import unittest

from src.backtester import simulate
from src.explore import regimes
from src.explore.dan_strat2 import DanStrat2, in_session, macro_blackout
from src.explore.regimes import RegimeTracker
from tests.backtester.helpers import cfg
from tests.strategies.helpers import DAY0, flat_row, minute_bars
from tests.strategies.test_v1c import A1, E0, RES, StubTiers, at, buys, rows_from, sells

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def go2(rows, channels, **kw):
    p = dict(entry="E2", drop=None, prox=0.005, buffer=0.005, reach=0.03, loss_limit=0.05, regime="none", session="on", macro=True, blowoff=True)
    p.update(kw)
    s = DanStrat2(tiers=StubTiers(channels), **p)
    return simulate(minute_bars(rows), s, cfg(balance=E0, leverage=4.0)), s


class TestRegimeTracker(unittest.TestCase):
    def test_none_is_always_true_and_undefined_flags_are_not_green(self):
        t = RegimeTracker()
        self.assertTrue(t.ok("none"))
        for r in ("RG1", "RG2", "RG3", "RG4", "RG5"):
            self.assertFalse(t.ok(r), r)               # no history: not confirmed
        with self.assertRaises(ValueError):
            t.ok("RG9")

    def test_rg1_needs_100_closes_and_follows_the_average(self):
        t = RegimeTracker()
        for i in range(99):
            t.push(100.0)
        self.assertIsNone(t.flags["RG1"])
        t.push(100.0)
        self.assertFalse(t.flags["RG1"])               # equal to the average is not above it
        t.push(101.0)
        self.assertTrue(t.flags["RG1"])

    def test_rg2_rg3_follow_a_trend_and_a_reversal(self):
        up, dn = RegimeTracker(), RegimeTracker()
        for i in range(120):
            up.push(100.0 + i)
            dn.push(300.0 - i)
        self.assertTrue(up.ok("RG2") and up.ok("RG3") and up.ok("RG5"))
        self.assertFalse(dn.ok("RG2") or dn.ok("RG3"))
        self.assertFalse(dn.ok("RG5"))                  # 300 -> 181 is a fall of more than 20 percent in 90 days

    def test_rg4_calm_versus_volatile_and_history_requirement(self):
        t = RegimeTracker()
        p = 100.0
        for i in range(260):
            p *= 1.02 if i % 2 else 0.98 if i < 200 else 1.0005       # volatile first, then calm
            t.push(p)
        self.assertTrue(t.flags["RG4"])
        short = RegimeTracker()
        for i in range(100):
            short.push(100.0 + i % 3)
        self.assertIsNone(short.flags["RG4"])

    def test_uses_only_pushed_closes(self):
        a, b = RegimeTracker(), RegimeTracker()
        for i in range(150):
            a.push(100.0 + i * 0.1)
            b.push(100.0 + i * 0.1)
        fa = dict(a.flags)
        b.push(10.0)                                   # a later (different) close cannot change what `a` already reported
        self.assertEqual(fa, a.flags)

    @unittest.skipUnless(os.path.exists(os.path.join(ROOT, "data", "phase3", "results.jsonl")), "stored closes not present")
    def test_matches_the_recut_script_on_real_btc_closes(self):
        spec = importlib.util.spec_from_file_location("regime_recut", os.path.join(ROOT, "scripts", "regime_recut.py"))
        rc = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(rc)
        with open(os.path.join(ROOT, "data", "phase3", "results.jsonl")) as fh:
            meta = json.loads(fh.readline())
        days, closes = meta["btc_days"], meta["btc_closes"]
        ref = rc.regimes_by_day(days, closes)
        t = RegimeTracker()
        checked = 0
        for i in range(1, len(days)):
            flags = t.push(closes[i - 1])               # the completed previous day
            for rg in ("RG1", "RG2", "RG3", "RG4", "RG5"):
                self.assertEqual(flags[rg], ref[days[i]][rg], (days[i], rg))
                checked += 1
        self.assertGreater(checked, 10000)


class TestSessionAndMacro(unittest.TestCase):
    def test_session_window_is_8_to_17_utc(self):
        d = calendar.timegm((2023, 11, 14, 0, 0, 0))
        self.assertFalse(in_session(d + 7 * 3600 + 3599))
        self.assertTrue(in_session(d + 8 * 3600))
        self.assertTrue(in_session(d + 16 * 3600 + 3599))
        self.assertFalse(in_session(d + 17 * 3600))

    def test_macro_blackout_standing_approximation(self):
        first_fri = calendar.timegm((2023, 11, 3, 12, 30, 0))     # Friday 3 Nov: first Friday
        self.assertTrue(macro_blackout(first_fri))
        self.assertFalse(macro_blackout(calendar.timegm((2023, 11, 10, 12, 30, 0)) + 7 * 86400))   # 17 Nov Friday, not first, not 10-12
        self.assertTrue(macro_blackout(calendar.timegm((2023, 11, 10, 12, 0, 0))))
        self.assertTrue(macro_blackout(calendar.timegm((2023, 11, 12, 12, 59, 59))))
        self.assertFalse(macro_blackout(calendar.timegm((2023, 11, 10, 13, 0, 0))))
        self.assertFalse(macro_blackout(calendar.timegm((2023, 11, 10, 11, 59, 59))))
        self.assertFalse(macro_blackout(calendar.timegm((2023, 11, 14, 12, 30, 0))))


BASE = [(0, 110.0), (at(10), 100.2)]                 # signal at the 10:00 bar (inside the window)
EARLY = [(0, 110.0), (at(3), 100.2)]                 # signal at 03:00 UTC (outside the window)


class TestGates(unittest.TestCase):
    def test_enters_inside_the_window_like_v1c(self):
        res, s = go2(rows_from(BASE, at(21)), {1: [A1, RES]})
        self.assertEqual(len(buys(res)), 1)
        self.assertEqual(s.stats["skip_session"], 0)

    def test_session_gate_blocks_a_03_utc_signal_and_off_allows_it(self):
        res, s = go2(rows_from(EARLY, at(21)), {1: [A1, RES]})
        self.assertEqual(len(buys(res)), 0)
        self.assertEqual(s.stats["skip_session"], 1)
        res, s = go2(rows_from(EARLY, at(21)), {1: [A1, RES]}, session="off")
        self.assertEqual(len(buys(res)), 1)

    def test_regime_gate_blocks_without_confirmed_history(self):
        res, s = go2(rows_from(BASE, at(21)), {1: [A1, RES]}, regime="RG1")
        self.assertEqual(len(buys(res)), 0)
        self.assertEqual(s.stats["skip_regime"], 1)

    def test_regime_gate_follows_the_previous_days_closes_and_never_the_current_day(self):
        def rows_for(day_prices):
            rows = []
            for p in day_prices:
                rows.extend([flat_row(p)] * 1440)
            tail = rows_from([(0, 110.0), (at(10), 100.2)], at(21))      # day 'N': 110 until 10:00, then into the channel
            return rows + tail
        up = [50.0 + 0.5 * i for i in range(120)]                         # rising: last close 109.5 above its 100-day average
        down = [150.0 - 0.3 * i for i in range(120)]                      # falling: below its average
        res_up, s_up = go2(rows_for(up), {1: [A1, RES]}, regime="RG1", macro=False)
        res_dn, s_dn = go2(rows_for(down), {1: [A1, RES]}, regime="RG1", macro=False)
        self.assertEqual(len(buys(res_up)), 1)
        self.assertEqual(len(buys(res_dn)), 0)
        self.assertEqual(s_dn.stats["skip_regime"], 1)

    def test_blow_off_rule_closes_everything_on_a_3_percent_surge_within_30_minutes(self):
        pts = [(0, 110.0), (at(10), 100.2), (at(10) + 20, 104.0)]
        res, s = go2(rows_from(pts, at(21)), {1: [A1, RES]})
        self.assertEqual(len(buys(res)), 1)
        self.assertEqual(len(sells(res)), 1)
        self.assertEqual(s.stats["exit_blowoff"], 1)
        self.assertLess(sells(res)[0][0], at(11))          # out within the hour, not at the 20:00 flat
        res, s = go2(rows_from(pts, at(21)), {1: [A1, RES]}, blowoff=False)
        self.assertEqual(s.stats["exit_blowoff"], 0)
        self.assertEqual(s.stats["exit_flat"], 1)

    def test_every_position_is_flat_by_20_utc(self):
        res, s = go2(rows_from(BASE, at(23)), {1: [A1, RES]}, blowoff=False)
        self.assertEqual(len(buys(res)), 1)
        self.assertLessEqual(sells(res)[0][0], at(20) + 1)

    def test_bad_parameters_are_refused(self):
        for kw in ({"regime": "RG9"}, {"session": "maybe"}):
            with self.assertRaises(ValueError):
                DanStrat2(entry="E2", drop=None, prox=0.005, buffer=0.005, reach=0.03, loss_limit=0.05, **kw)
        with self.assertRaises(ValueError):
            DanStrat2(entry="E1", drop=None, prox=0.005, buffer=0.005, reach=0.03, loss_limit=0.05)

    def test_module_is_outside_the_phase3_hash_inputs_and_src_risk(self):
        import src.explore.dan_strat2 as m
        self.assertTrue(os.path.realpath(m.__file__).startswith(os.path.join(ROOT, "src", "explore")))
        src = open(m.__file__).read()
        self.assertNotIn("import risk", src)
        self.assertNotIn("src.risk", src)
        self.assertEqual(regimes.RULES, ("none", "RG1", "RG2", "RG3", "RG4", "RG5"))


if __name__ == "__main__":
    unittest.main()
