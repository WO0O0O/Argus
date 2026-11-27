"""Multi-timeframe channels: the port stays intact, per-timeframe parameters, prefix invariance and the closed-candle rule across timeframes."""
import contextlib
import io
import unittest

from src.radar import candles as cd
from src.radar import channels as chn
from tests.radar.synth import DAY, daily_walk


class PortStillWorks(unittest.TestCase):
    def test_selfcheck_of_the_port_passes(self):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            chn.port().selfcheck()
        self.assertIn("selfcheck OK", buf.getvalue())

    def test_port_source_is_the_unmodified_file_path(self):
        self.assertTrue(chn.SR_PATH.endswith("scripts/sr_channels.py"))


class Parameters(unittest.TestCase):
    def test_every_timeframe_has_a_documented_parameter_set(self):
        self.assertEqual(set(chn.PARAMS), set(cd.TIMEFRAMES))
        for tf, p in chn.PARAMS.items():
            self.assertGreaterEqual(p["prd"], 1)
            self.assertGreaterEqual(p["loopback"], p["prd"] * 2, tf)
            self.assertGreaterEqual(p["width_bars"], 2, tf)
        self.assertEqual(chn.PARAMS["1D"], {"prd": 10, "width_bars": 300, "loopback": 290})      # TradingView defaults for the daily view
        self.assertEqual(chn.COMMON, {"chan_w": 5, "minstrength": 1, "maxnumsr": 6})

    def test_slower_timeframes_use_no_longer_pivot_windows_than_the_default(self):
        prds = [chn.PARAMS[tf]["prd"] for tf in cd.TIMEFRAMES]
        self.assertEqual(prds, sorted(prds, reverse=True))        # coarser candles use shorter pivot windows (10 monthly bars each side would leave no pivots)


class Series(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.daily = daily_walk(2600, seed=5, vol=0.035)
        cls.all = chn.analyse_all(cls.daily)

    def test_every_timeframe_produces_channels_on_long_history(self):
        for tf in ("1D", "5D", "1W", "1M"):
            self.assertGreater(len(self.all[tf].latest()), 0, tf)
            self.assertLessEqual(len(self.all[tf].latest()), 6)

    def test_channel_details_are_consistent(self):
        for tf in cd.TIMEFRAMES:
            for c in self.all[tf].latest():
                self.assertGreaterEqual(c.top, c.bottom)
                self.assertGreaterEqual(c.pivots, 1)
                self.assertGreaterEqual(c.strength, 20)
                self.assertGreaterEqual(c.touches, 0)
                self.assertLessEqual(c.last_pivot_ts, c.calc_ts)
                self.assertEqual(c.tf, tf)

    def test_prefix_invariance_per_timeframe(self):
        for tf in cd.TIMEFRAMES:
            full = self.all[tf]
            for frac in (0.4, 0.55, 0.7, 0.9):
                n = int(len(full.candles) * frac)
                part = chn.analyse(full.candles[:n], tf)
                self.assertEqual(part.states, full.states[:n], (tf, n))

    def test_prefix_invariance_across_the_daily_input(self):
        """channels at time t computed from the data cut at t equal the channels computed from all the data: nothing from the future leaks in."""
        full = self.all
        for n in (1500, 1801, 2203, 2599):
            part = chn.analyse_all(self.daily[:n])
            t = self.daily[n - 1][0] + DAY                      # the moment the last row has closed
            for q in (t, t - 3 * DAY, t - 40 * DAY, t - 400 * DAY):
                self.assertEqual(chn.channels_at(part, q), chn.channels_at(full, q), (n, q))

    def test_a_higher_timeframe_candle_is_used_only_after_it_closed(self):
        daily = daily_walk(1500, seed=9)
        first_sunday = next(i for i in range(800, 1400) if (daily[i][0] // DAY + 3) % 7 == 6)
        spiked = list(daily)
        t0, o, h, l, c = spiked[first_sunday]
        spiked[first_sunday] = (t0, o, h * 4, l, c)               # a huge Sunday high: it belongs to a weekly (and maybe 5D / 1M) candle not yet closed
        a, b = chn.analyse_all(daily), chn.analyse_all(spiked)
        close_of_week = t0 + DAY                                   # the end of that Sunday: the week closes here
        for q in (t0, t0 + 3600, close_of_week - 1):
            for tf in ("1W", "1M", "1Y"):
                self.assertEqual(a[tf].at(q), b[tf].at(q), (tf, q))
        self.assertEqual(a["1W"].at(close_of_week - 1), b["1W"].at(close_of_week - 1))

    def test_state_before_warm_up_is_empty(self):
        self.assertEqual(self.all["1D"].at(self.daily[0][0] + 5 * DAY), ())
        self.assertEqual(self.all["1W"].at(0), ())

    def test_deterministic(self):
        again = chn.analyse_all(self.daily)
        for tf in cd.TIMEFRAMES:
            self.assertEqual(again[tf].states, self.all[tf].states)


if __name__ == "__main__":
    unittest.main()
