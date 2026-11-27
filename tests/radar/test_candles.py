"""Higher-timeframe candle builder: alignment, brute-force OHLC, closed-only, prefix invariance, outage tolerance."""
import datetime
import unittest

from src.radar import candles as cd
from tests.radar.synth import DAY, MONDAY_2020_01_06, daily_walk


def _iso(day):
    return datetime.date.fromordinal(719163 + day)


class Alignment(unittest.TestCase):
    def test_week_starts_monday_and_ends_sunday(self):
        d0 = MONDAY_2020_01_06 // DAY
        for k in range(7):
            first, last = cd.period_bounds(d0 + k, "1W")
            self.assertEqual((first, last), (d0, d0 + 6))
            self.assertEqual(_iso(first).weekday(), 0)
            self.assertEqual(_iso(last).weekday(), 6)

    def test_month_and_year_bounds_including_leap_february(self):
        d = datetime.date(2024, 2, 10).toordinal() - 719163
        first, last = cd.period_bounds(d, "1M")
        self.assertEqual((_iso(first), _iso(last)), (datetime.date(2024, 2, 1), datetime.date(2024, 2, 29)))
        first, last = cd.period_bounds(d, "1Y")
        self.assertEqual((_iso(first), _iso(last)), (datetime.date(2024, 1, 1), datetime.date(2024, 12, 31)))

    def test_five_day_blocks_are_fixed_in_epoch_days(self):
        self.assertEqual(cd.period_bounds(0, "5D"), (0, 4))
        self.assertEqual(cd.period_bounds(4, "5D"), (0, 4))
        self.assertEqual(cd.period_bounds(5, "5D"), (5, 9))
        self.assertEqual(cd.period_bounds(-1, "5D"), (-5, -1))

    def test_unknown_timeframe(self):
        with self.assertRaises(ValueError):
            cd.period_bounds(10, "3D")


class BuildMatchesBruteForce(unittest.TestCase):
    def test_every_candle_equals_the_aggregate_of_its_days(self):
        daily = daily_walk(900)
        for tf in ("5D", "1W", "1M", "1Y"):
            got = cd.build(daily, tf)
            self.assertGreater(len(got), 0, tf)
            for start, o, h, l, c, closes in got:
                first, last = cd.period_bounds(start // DAY, tf)
                days = [r for r in daily if first <= r[0] // DAY <= last]
                self.assertEqual(len(days), last - first + 1, tf)
                self.assertEqual((start, closes), (first * DAY, (last + 1) * DAY))
                self.assertEqual((o, h, l, c), (days[0][1], max(r[2] for r in days), min(r[3] for r in days), days[-1][4]), tf)

    def test_daily_timeframe_is_the_input(self):
        daily = daily_walk(20)
        self.assertEqual([c[:5] for c in cd.build(daily, "1D")], daily)

    def test_partial_first_period_is_dropped_and_the_open_period_is_not_emitted(self):
        daily = daily_walk(30, start=MONDAY_2020_01_06 + 2 * DAY)        # starts on a Wednesday
        weeks = cd.build(daily, "1W")
        self.assertEqual(weeks[0][0], MONDAY_2020_01_06 + 7 * DAY)        # the first (partial) week is skipped
        self.assertTrue(all(w[5] <= daily[-1][0] + DAY for w in weeks))
        # the last row is a Thursday: its week is still open and must not be emitted
        self.assertLess(weeks[-1][0], daily[-1][0] - 3 * DAY)

    def test_missing_day_drops_short_periods_but_long_periods_tolerate_a_short_outage(self):
        daily = daily_walk(120)
        gap = daily[:10] + daily[11:]                                      # remove one day inside the first full week/month
        week_starts = {c[0] for c in cd.build(gap, "1W")}
        lost = [c for c in cd.build(daily, "1W") if c[0] not in week_starts]
        self.assertEqual(len(lost), 1)                                     # exactly the week that lost a day
        full_m = cd.build(daily, "1M")
        gap_m = cd.build(gap, "1M")
        self.assertEqual(len(full_m), len(gap_m))                          # one missing day in a month is tolerated (nothing is filled)
        many = [r for i, r in enumerate(daily) if not (40 <= i < 44)]      # four days missing: more than the tolerance
        self.assertLess(len(cd.build(many, "1M")), len(full_m))


class NoLookAhead(unittest.TestCase):
    def test_prefix_invariance_for_every_cut_and_timeframe(self):
        daily = daily_walk(430)
        for tf in cd.TIMEFRAMES:
            full = cd.build(daily, tf)
            for n in range(1, len(daily) + 1, 3):
                part = cd.build(daily[:n], tf)
                self.assertEqual(part, full[:len(part)], (tf, n))

    def test_a_candle_is_never_emitted_before_its_last_day_has_arrived(self):
        daily = daily_walk(430)
        for tf in ("5D", "1W", "1M", "1Y"):
            for n in range(1, len(daily) + 1):
                for c in cd.build(daily[:n], tf):
                    self.assertLessEqual(c[5], daily[n - 1][0] + DAY, (tf, n))      # closes_at is not after the end of the last day used

    def test_changing_the_last_day_of_a_week_cannot_change_anything_before_it_closes(self):
        daily = daily_walk(60)
        sunday = [i for i, r in enumerate(daily) if (r[0] // DAY + 3) % 7 == 6][1]
        spiked = list(daily)
        t, o, h, l, c = spiked[sunday]
        spiked[sunday] = (t, o, h * 3, l, c)
        before = daily[:sunday]
        self.assertEqual(cd.build(before, "1W"), cd.build(spiked[:sunday], "1W"))
        self.assertNotEqual(cd.build(daily[:sunday + 1], "1W"), cd.build(spiked[:sunday + 1], "1W"))


class CheckDaily(unittest.TestCase):
    def test_rejects_bad_rows(self):
        good = daily_walk(5)
        self.assertTrue(cd.check_daily(good))
        with self.assertRaises(ValueError):
            cd.check_daily([(good[0][0] + 5,) + good[0][1:]])
        with self.assertRaises(ValueError):
            cd.check_daily([good[1], good[0]])
        with self.assertRaises(ValueError):
            cd.check_daily([(good[0][0], 10, 9, 8, 9)])


if __name__ == "__main__":
    unittest.main()
