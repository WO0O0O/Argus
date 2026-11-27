"""Edge touches, debounce, the Asia mute window and the alert text."""
import unittest

from src.radar import score as sc
from src.radar import touch as tc
from src.radar.channels import Channel

H = 3600


def scored(tf="1W", bottom=100.0, top=102.0, pivots=3):
    return sc.score_channels([Channel(tf, top, bottom, 20 * pivots, pivots, 7, 0, 0)])[0]


class Zones(unittest.TestCase):
    def test_zone_uses_the_whole_bar_range(self):
        self.assertEqual(tc.zone(103, 110, 102, 100), tc.ABOVE)
        self.assertEqual(tc.zone(90, 99.9, 102, 100), tc.BELOW)
        self.assertEqual(tc.zone(101, 101.5, 102, 100), tc.IN)
        self.assertEqual(tc.zone(99, 103, 102, 100), tc.IN)          # a bar spanning the whole channel overlaps it
        self.assertEqual(tc.zone(102, 105, 102, 100), tc.IN)         # touching the edge exactly counts
        self.assertEqual(tc.zone(95, 100, 102, 100), tc.IN)


class Touches(unittest.TestCase):
    def setUp(self):
        self.ch = scored()
        self.t = tc.TouchTracker(debounce_s=2 * H)

    def feed(self, ts, low, high, close=None):
        return self.t.feed_bar(ts, low, high, high if close is None else close, [self.ch])

    def test_support_touched_from_above_fires_at_the_top_edge_with_long_bias(self):
        self.assertEqual(self.feed(0, 105, 106), [])
        ev = self.feed(60, 101.5, 105)
        self.assertEqual([(e.kind, e.direction, e.edge) for e in ev], [("TOUCH", "long", 102.0)])
        self.assertEqual(ev[0].side(), "support")

    def test_resistance_touched_from_below_fires_at_the_bottom_edge_with_short_bias(self):
        self.assertEqual(self.feed(0, 95, 96), [])
        ev = self.feed(60, 96, 100.5)
        self.assertEqual([(e.kind, e.direction, e.edge) for e in ev], [("TOUCH", "short", 100.0)])
        self.assertEqual(ev[0].side(), "resistance")

    def test_support_and_resistance_are_mirror_images(self):
        """Reflect prices (x -> 202 - x): a support touch from above becomes a resistance touch from below at the mirrored edge."""
        up = tc.TouchTracker(debounce_s=H)
        mirror_ch = scored(bottom=202 - 102.0, top=202 - 100.0)
        down = tc.TouchTracker(debounce_s=H)
        bars = [(0, 105, 106), (60, 104, 105), (120, 101.5, 104), (180, 103, 104), (240, 105, 106), (300, 101, 105)]
        out_a, out_b = [], []
        for ts, lo, hi in bars:
            out_a += [(e.bar_ts, e.kind, e.edge) for e in up.feed_bar(ts, lo, hi, hi, [self.ch])]
            out_b += [(e.bar_ts, e.kind, 202 - e.edge) for e in down.feed_bar(ts, 202 - hi, 202 - lo, 202 - hi, [mirror_ch])]
        self.assertEqual(out_a, out_b)
        self.assertEqual(len(out_a), 1)                                   # the second visit is inside the 1-hour debounce (300 s later)

    def test_staying_outside_or_inside_never_fires_again(self):
        self.feed(0, 105, 106)
        self.assertEqual(len(self.feed(60, 101, 105)), 1)
        self.assertEqual(self.feed(120, 100.5, 101.5), [])                # still inside
        self.assertEqual(self.feed(180, 106, 107), [])                    # left and nowhere near

    def test_already_inside_is_reported_once_as_information(self):
        ev = self.feed(0, 100.5, 101.5)
        self.assertEqual([(e.kind, e.direction, e.edge) for e in ev], [("INSIDE", None, None)])
        self.assertEqual(ev[0].side(), "inside")
        self.assertEqual(self.feed(60, 100.6, 101.4), [])

    def test_debounce_blocks_a_repeat_then_allows_it_after_the_window_and_a_real_exit(self):
        self.feed(0, 105, 106)
        self.assertEqual(len(self.feed(60, 101, 105)), 1)
        self.feed(120, 105, 106)                                          # leaves
        self.assertEqual(self.feed(180, 101, 105), [])                    # back inside the debounce window: silent
        self.feed(240, 105, 106)
        self.assertEqual(len(self.feed(60 + 2 * H, 101, 105)), 1)         # after the window, and the bar before was an exit
        # without an exit there is no new touch even after the window
        t = tc.TouchTracker(debounce_s=60)
        t.feed_bar(0, 105, 106, 106, [self.ch])
        self.assertEqual(len(t.feed_bar(60, 101, 105, 105, [self.ch])), 1)
        self.assertEqual(t.feed_bar(10 * H, 100.5, 101.5, 101, [self.ch]), [])

    def test_a_bar_that_jumps_across_the_whole_channel_still_touches(self):
        self.feed(0, 105, 106)
        ev = self.feed(60, 98, 105, close=99)                             # spans the channel and closes below it
        self.assertEqual(len(ev), 1)
        self.assertTrue(ev[0].through)                                    # flagged: it closed through the far edge

    def test_primed_debounce_survives_a_restart(self):
        key = tc.key_of(self.ch)
        t = tc.TouchTracker(debounce_s=2 * H)
        t.prime({key: 1000})
        t.set_channels([self.ch])
        t.feed_bar(1060, 105, 106, 106, [self.ch])
        self.assertEqual(t.feed_bar(1120, 101, 105, 105, [self.ch]), [])  # inside two hours of the recorded alert

    def test_channel_that_disappears_is_forgotten_but_its_last_fire_is_kept(self):
        self.feed(0, 105, 106)
        self.feed(60, 101, 105)
        self.t.set_channels([])
        self.assertEqual(self.t.watch, {})
        self.assertIn(tc.key_of(self.ch), self.t.fired)


class AsiaWindow(unittest.TestCase):
    def test_default_window_is_00_to_08_utc_and_end_is_exclusive(self):
        self.assertEqual(tc.DEFAULT_ASIA, (0, 8))
        self.assertTrue(tc.in_asia(0))
        self.assertTrue(tc.in_asia(7 * H + 3599))
        self.assertFalse(tc.in_asia(8 * H))
        self.assertFalse(tc.in_asia(23 * H))
        self.assertTrue(tc.in_asia(5 * 86400 + 3 * H))                    # any day

    def test_window_can_wrap_midnight_and_can_be_disabled(self):
        self.assertTrue(tc.in_asia(23 * H, (22, 6)))
        self.assertTrue(tc.in_asia(5 * H, (22, 6)))
        self.assertFalse(tc.in_asia(12 * H, (22, 6)))
        self.assertFalse(tc.in_asia(3 * H, (0, 0)))


class Text(unittest.TestCase):
    def setUp(self):
        self.near = sc.score_channels([Channel("1W", 102.0, 100.0, 60, 3, 7, 0, 0), Channel("1M", 96.0, 94.0, 40, 2, 4, 0, 0), Channel("1Y", 125.0, 120.0, 40, 2, 4, 0, 0)])
        self.ch = self.near[0]

    def event(self, direction="long", edge=102.0, through=False, kind="TOUCH"):
        return tc.Event(kind, tc.key_of(self.ch), "1W", self.ch.top, self.ch.bottom, direction, edge, 12 * H, 102.5, through)

    def test_touch_message_has_every_required_field(self):
        txt = tc.format_alert(self.event(), self.near, "RSI(14) 1h 31 | 1d 44. Daily: below EMA50 (-4.1%), above EMA200 (+8.3%).", "Macro: no window active.", False, asia_text="00:00-08:00")
        for need in ("SUPPORT touched from above", "long bias", "1W channel 100.00-102.00", "tier " + self.ch.tier, "score %.1f" % self.ch.score, "3 pivots", "edge touched 102.00",
                     "If it fails, next stronger", "1Y 120-125", "if it holds, next stronger", "Context: RSI(14) 1h 31", "ALERT ONLY"):
            self.assertIn(need, txt)
        self.assertNotIn("MUTED", txt)

    def test_decimals_apply_to_the_neighbour_channels_and_default_to_whole_numbers(self):
        near = sc.score_channels([Channel("1W", 3602.5, 3600.25, 60, 3, 7, 0, 0), Channel("1M", 3521.75, 3519.5, 40, 2, 4, 0, 0), Channel("1Y", 3890.0, 3880.5, 40, 2, 4, 0, 0)])
        ev = tc.Event("TOUCH", tc.key_of(near[0]), "1W", near[0].top, near[0].bottom, "long", 3602.5, 12 * H, 3603.0, False)
        two = tc.format_alert(ev, near, "ctx", "", False, symbol="PAXGUSDT", decimals=2)
        zero = tc.format_alert(ev, near, "ctx", "", False, symbol="PAXGUSDT")
        self.assertIn("1Y 3,880.50-3,890.00", two)
        self.assertIn("PAXGUSDT 3,603.00", two)
        self.assertIn("1Y 3,880-3,890", zero)                                 # default: whole numbers, exactly as before for BTC
        self.assertNotIn("3,880.50-3,890.00", zero)

    def test_distance_to_next_stronger_channel_is_measured_from_the_touched_edge_in_the_right_direction(self):
        # long: failing means going DOWN; the 1M channel (score 10) is below and stronger than the 1W (score 9) only if its score is higher; build explicit scores
        a = sc.score_channels([Channel("1W", 102.0, 100.0, 60, 2, 3, 0, 0), Channel("1M", 96.0, 94.0, 40, 3, 3, 0, 0)])
        nb = tc.next_stronger(a[0], a, lambda c: c.score, "below", 100.0)
        self.assertIsNotNone(nb)
        self.assertEqual(nb[0].tf, "1M")
        self.assertAlmostEqual(nb[1], (100.0 - 96.0) / 100.0 * 100.0)
        self.assertIsNone(tc.next_stronger(a[0], a, lambda c: c.score, "above", 102.0))

    def test_short_bias_swaps_the_failure_and_hold_directions(self):
        ev = self.event(direction="short", edge=100.0)
        txt = tc.format_alert(ev, self.near, "ctx", "", False)
        self.assertIn("RESISTANCE touched from below", txt)
        self.assertIn("short bias", txt)
        fail = txt.split("If it fails, next stronger")[1].split(";")[0]
        self.assertIn("above", fail)

    def test_muted_and_through_and_inside_wording(self):
        txt = tc.format_alert(self.event(through=True), self.near, "ctx", "", True, asia_text="00:00-08:00")
        self.assertTrue(txt.startswith("[MUTED: ASIA SESSION, INFO ONLY]"))
        self.assertIn("CLOSED THROUGH", txt)
        self.assertIn("00:00-08:00 UTC", txt)
        self.assertIn("No notification, no Telegram", txt)
        inside = tc.format_alert(self.event(direction=None, edge=None, kind="INSIDE"), self.near, "ctx", "", False)
        self.assertIn("ALREADY INSIDE", inside)
        self.assertNotIn("bias", inside)


if __name__ == "__main__":
    unittest.main()
