"""Benchmark suite: expected signals on hand-built series, closed-form costs, and prefix invariance. Synthetic data only."""
import math
import unittest

from src.backtester import prefix_invariance, simulate
from src.strategies import (BollingerReversion, BuyAndHold, DonchianBreakout, Rsi2Reversion, ShortReversal, TrendSma,
                            VolTarget)
from src.strategies.benchmarks import rsi
from tests.backtester.helpers import cfg
from .helpers import DAY0, daily_steps, fills_of, hourly_steps, minute_bars, flat_row, walk_with_drops

D, H = 1440, 60


def entries_exits(res):
    return [(f[0], f[5], f[7]) for f in res.fills if f[8] in ("entry", "close", "tp", "sl", "flip", "end_of_data")]


class TestBuyAndHold(unittest.TestCase):
    def test_enters_on_bar_one_open_and_holds_with_closed_form_pnl(self):
        rows = [(100 + i * 0.1, 100 + i * 0.1 + 0.05, 100 + i * 0.1 - 0.05, 100 + i * 0.1 + 0.02) for i in range(300)]
        bars = minute_bars(rows)
        res = simulate(bars, BuyAndHold(), cfg())
        ent = fills_of(res, "entry")
        self.assertEqual(len(ent), 1)
        self.assertEqual(ent[0][0], 1)
        qty = 1_000_000.0 / bars.close[0]
        self.assertAlmostEqual(ent[0][6], qty)
        self.assertAlmostEqual(res.final_equity, 1_000_000.0 + (bars.close[-1] - bars.open[1]) * qty, places=4)

    def test_costs_on_a_flat_series_equal_commission_plus_funding(self):
        bars = minute_bars([flat_row(100.0)] * 600)
        rate = 0.05 / 8760.0
        res = simulate(bars, BuyAndHold(), cfg(commission_rate=0.0005, fl=rate, fs=rate))
        qty = 1_000_000.0 / 100.0
        held = (bars.ts[-1] + 60) - bars.ts[1]
        expect = 2 * qty * 100.0 * 0.0005 + qty * 100.0 * rate * held / 3600.0
        self.assertAlmostEqual(1_000_000.0 - res.final_equity, expect, places=5)


class TestTrendSma(unittest.TestCase):
    def test_signals_on_hand_built_daily_closes(self):
        prices = [10, 10, 10, 12, 12, 9, 9, 9, 13, 13]
        res = simulate(daily_steps(prices), TrendSma(3), cfg())
        ee = [(f[0], f[5]) for f in res.fills if f[8] in ("entry", "close")]
        # buy after day 3 closes (12 > mean 10.67) -> fills at the open of day 4; sell after day 5 (9 < 11) -> day 6; buy after day 8 -> day 9
        self.assertEqual(ee, [(4 * D, 1), (6 * D, -1), (9 * D, 1)])
        self.assertEqual(fills_of(res, "entry")[0][7], 12.0)
        self.assertAlmostEqual(fills_of(res, "entry")[0][6], 1_000_000.0 / 12.0)    # 1.0 x equity at the decision close

    def test_equal_to_the_mean_is_not_long(self):
        res = simulate(daily_steps([10, 10, 10, 10, 10, 10]), TrendSma(3), cfg())
        self.assertEqual(len(res.fills), 0)

    def test_needs_n_daily_closes_before_trading(self):
        res = simulate(daily_steps([10, 11, 12, 13]), TrendSma(5), cfg())
        self.assertEqual(len(res.fills), 0)


class TestDonchian(unittest.TestCase):
    def test_breakout_entry_and_channel_exit(self):
        closes = [10, 10, 10, 10, 12, 12, 12, 9, 9, 9, 9]
        res = simulate(daily_steps(closes), DonchianBreakout(3, 2), cfg())
        ee = [(f[0], f[5]) for f in res.fills if f[8] in ("entry", "close")]
        # close 12 on day 4 > highest high (10) of days 1..3 -> buy at day 5 open; close 9 on day 7 < lowest low (12) of days 5..6 -> sell at day 8 open
        self.assertEqual(ee, [(5 * D, 1), (8 * D, -1)])

    def test_close_equal_to_the_channel_high_is_not_a_breakout(self):
        res = simulate(daily_steps([10, 10, 10, 10, 10, 10, 10]), DonchianBreakout(3, 2), cfg())
        self.assertEqual(len(res.fills), 0)

    def test_channel_uses_highs_and_lows_of_the_previous_days_only(self):
        closes = [10, 10, 10, 10, 11, 11]
        highs = [None, None, 11.5, None, None, None]            # day 2 has a spike high of 11.5 inside the 3-day channel
        res = simulate(daily_steps(closes, highs=highs), DonchianBreakout(3, 2), cfg())
        # day 4 close 11 does not exceed 11.5; day 5 close 11 vs channel days 2..4 (still 11.5) neither
        self.assertEqual(len(fills_of(res, "entry")), 0)


class TestVolTarget(unittest.TestCase):
    def weight(self, closes, target, lookback):
        w = closes[-(lookback + 1):]
        rets = [w[i] / w[i - 1] - 1 for i in range(1, len(w))]
        m = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
        return min(1.0, target / (sd * math.sqrt(365)))

    def test_initial_size_follows_the_target_and_small_changes_do_not_trade(self):
        prices = [100, 101, 100, 101, 100, 101, 100, 101, 100, 101, 100, 101, 100, 101]
        res = simulate(daily_steps(prices), VolTarget(0.10, lookback=5), cfg(netting=True))
        ent = [f for f in res.fills if f[8] == "entry"]
        self.assertEqual(len(ent), 1)                                  # the other decisions stay inside the 10% band
        w = self.weight(prices[:6], 0.10, 5)
        self.assertLess(w, 1.0)
        self.assertAlmostEqual(ent[0][6], w * 1_000_000.0 / 101.0, places=4)   # decision after day 5 (close 101)
        self.assertEqual(ent[0][0], 6 * D)

    def test_weight_is_capped_at_one_and_vol_spike_reduces_the_position(self):
        calm = [100 + (i % 2) * 0.1 for i in range(8)]
        wild = [100, 112, 100, 112, 100, 112]
        res = simulate(daily_steps(calm + wild), VolTarget(0.5, lookback=5), cfg(netting=True))
        first = [f for f in res.fills if f[8] == "entry"][0]
        self.assertAlmostEqual(first[6] * first[7], 1_000_000.0 * first[7] / first[7] * 1.0, delta=1_000_000.0 * 0.002)  # cap: ~1.0 x equity
        sells = [f for f in res.fills if f[5] == -1 and f[8] != "end_of_data"]
        self.assertTrue(sells, "a volatility spike must reduce the position")
        held = sum(f[6] for f in res.fills if f[5] == 1 and f[8] == "entry")
        self.assertLess(sum(f[6] for f in sells), held + 1e-9)         # never sells more than is held (stays long only)

    def test_never_goes_short(self):
        wild = [100, 130, 90, 140, 80, 150, 70, 160, 60, 170]
        res = simulate(daily_steps(wild), VolTarget(0.3, lookback=5), cfg(netting=True))
        for f in res.fills:
            self.assertTrue(f[5] == 1 or f[8] in ("flip", "close", "end_of_data", "tp", "sl"), f)
        net = 0.0
        for f in res.fills:
            net += f[5] * f[6]
            self.assertGreaterEqual(net, -1e-9)


class TestRsi(unittest.TestCase):
    def test_wilder_rsi2_hand_values(self):
        self.assertAlmostEqual(rsi([10, 11, 10]), 50.0)
        self.assertAlmostEqual(rsi([10, 11, 12, 11]), 50.0)
        self.assertAlmostEqual(rsi([10, 11, 12, 13]), 100.0)
        self.assertAlmostEqual(rsi([13, 12, 11, 10]), 0.0)
        self.assertAlmostEqual(rsi([10, 10, 10, 9]), 0.0)
        self.assertAlmostEqual(rsi([10, 12, 11, 11.5]), 75.0)       # g=.75, l=.25, RS=3
        self.assertEqual(rsi([10, 10, 10, 10]), 50.0)
        self.assertIsNone(rsi([10, 11]))

    def test_entry_below_threshold_and_exit_above_60(self):
        prices = [100.0] * 70 + [99.0, 97.0, 96.0, 97.0, 99.0, 102.0, 103.0, 103.0, 103.0]
        res = simulate(hourly_steps(prices), Rsi2Reversion(entry=10, time_stop_hours=72), cfg())
        closes = prices
        exp_in = exp_out = None
        for k in range(61, len(closes)):                               # decision at the end of hour k (k+1 closes)
            r = rsi(closes[max(0, k + 1 - 60):k + 1])
            if exp_in is None and r < 10:
                exp_in = k + 1
            elif exp_in is not None and exp_out is None and r > 60:
                exp_out = k + 1
                break
        ee = [(f[0], f[5]) for f in res.fills if f[8] in ("entry", "close")]
        self.assertEqual(ee[:2], [(exp_in * H, 1), (exp_out * H, -1)])
        self.assertEqual(exp_in, 71)                                  # first down hour: RSI(2) = 0

    def test_time_stop_exits_exactly_after_the_hours(self):
        prices = [100.0] * 70 + [99.0] + [99.0] * 100
        res = simulate(hourly_steps(prices), Rsi2Reversion(entry=10, time_stop_hours=24), cfg())
        ee = [(f[0], f[5]) for f in res.fills if f[8] in ("entry", "close")]
        self.assertEqual(ee[0], (71 * H, 1))
        self.assertEqual(ee[1], ((71 + 24) * H, -1))


class TestBollinger(unittest.TestCase):
    def test_enters_below_lower_band_and_exits_at_the_mean(self):
        prices = [100.0] * 20 + [98.0, 99.0, 100.0, 100.0, 100.0]
        res = simulate(hourly_steps(prices), BollingerReversion(time_stop_hours=72), cfg())
        ee = [(f[0], f[5]) for f in res.fills if f[8] in ("entry", "close")]
        self.assertEqual(ee, [(21 * H, 1), (23 * H, -1)])

    def test_flat_series_never_trades_close_equal_to_band_is_not_below(self):
        res = simulate(hourly_steps([100.0] * 60), BollingerReversion(72), cfg())
        self.assertEqual(len(res.fills), 0)

    def test_uses_population_stdev_and_two_sigma(self):
        # 19 x 100 and one 98.2: mean 99.91, popstd = sqrt((19*.09^2 + 1.71^2)/20) -> lower band = mean - 2*popstd
        prices = [100.0] * 19 + [98.2] + [98.2] * 3
        w = prices[:20]
        mean = sum(w) / 20
        sd = math.sqrt(sum((x - mean) ** 2 for x in w) / 20)
        self.assertLess(98.2, mean - 2 * sd)
        res = simulate(hourly_steps(prices), BollingerReversion(72), cfg())
        self.assertEqual(fills_of(res, "entry")[0][0], 20 * H)

    def test_population_not_sample_stdev_decides_a_borderline_close(self):
        base = [99.0, 101.0] * 9 + [100.0]
        c = None
        for k in range(0, 4000):
            x = 99.0 - k * 0.001
            w = base + [x]
            mean = sum(w) / 20
            pop = math.sqrt(sum((v - mean) ** 2 for v in w) / 20)
            smp = math.sqrt(sum((v - mean) ** 2 for v in w) / 19)
            if x < mean - 2 * pop and x >= mean - 2 * smp:         # below the band only under the population stdev
                c = x
                break
        self.assertIsNotNone(c)
        res = simulate(hourly_steps(base + [c, c, c]), BollingerReversion(72), cfg())
        self.assertEqual(fills_of(res, "entry")[0][0], 20 * H)


class TestShortReversal(unittest.TestCase):
    def test_buy_after_minus_1_1pct_hold_exactly_h_hours(self):
        prices = [100.0, 100.0, 100.0, 98.9, 98.9, 98.9, 98.9, 98.9, 98.9]
        for L, Hh in ((1, 2), (2, 2), (1, 4)):
            res = simulate(hourly_steps(prices), ShortReversal(L, Hh), cfg())
            ee = [(f[0], f[5]) for f in res.fills if f[8] in ("entry", "close")]
            self.assertEqual(ee[0], (4 * H, 1), (L, Hh))
            self.assertEqual(ee[1], ((4 + Hh) * H, -1), (L, Hh))

    def test_minus_0_9pct_is_not_enough(self):
        res = simulate(hourly_steps([100.0, 100.0, 100.0, 99.1, 99.1, 99.1, 99.1]), ShortReversal(1, 1), cfg())
        self.assertEqual(len(res.fills), 0)

    def test_signal_during_a_position_is_ignored(self):
        prices = [100.0, 100.0, 98.0, 96.0, 94.0, 94.0, 94.0, 94.0, 94.0, 94.0]
        res = simulate(hourly_steps(prices), ShortReversal(1, 4), cfg())
        ee = [(f[0], f[5]) for f in res.fills if f[8] in ("entry", "close")]
        self.assertEqual(ee, [(3 * H, 1), (7 * H, -1)])               # -2.04% and -2.1% signals during the hold are ignored


class TestNoLookAhead(unittest.TestCase):
    def test_prefix_invariance_every_benchmark(self):
        bars = walk_with_drops(24 * 60 * 20, seed=17, vol=0.0007)
        factories = {
            "buyhold": (BuyAndHold, False),
            "sma": (lambda: TrendSma(3), False),
            "donchian": (lambda: DonchianBreakout(3, 2), False),
            "voltarget": (lambda: VolTarget(0.4, lookback=5), True),
            "rsi2": (lambda: Rsi2Reversion(30, 24), False),
            "bollinger": (lambda: BollingerReversion(24, n=10), False),
            "reversal": (lambda: ShortReversal(1, 2, threshold=-0.003), False),
        }
        for name, (fac, netting) in factories.items():
            c = cfg(commission_rate=0.0005, fl=1e-5, fs=1e-5, netting=netting)
            res = simulate(bars, fac(), c)
            self.assertGreaterEqual(len(res.fills), 1, name)
            rep = prefix_invariance(bars, fac, c, [5000, 12345, 20000, 28000])
            self.assertTrue(rep["ok"], (name, rep["problems"]))

    def test_decision_uses_only_a_completed_daily_bar(self):
        # a huge move inside day 3 must not be visible to the SMA decision until day 3 has completed
        prices = [10, 10, 10, 10, 10, 10]
        bars = daily_steps(prices)
        rows = [(bars.open[i], bars.high[i], bars.low[i], bars.close[i]) for i in range(len(bars))]
        for i in range(3 * D, 3 * D + 700):
            rows[i] = (20.0, 20.0, 20.0, 20.0)                        # mid-day-3 spike that reverses before the day closes
        for i in range(3 * D + 700, 4 * D):
            rows[i] = (10.0, 10.0, 10.0, 10.0)
        res = simulate(minute_bars(rows), TrendSma(3), cfg())
        self.assertEqual(len(res.fills), 0)                           # the daily close is 10, not 20


if __name__ == "__main__":
    unittest.main()
