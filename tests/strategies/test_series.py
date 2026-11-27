"""ClosedBars: complete higher-timeframe bars only, available on the very bar that completes them, never earlier."""
import unittest

from src.backtester import HistoryView, simulate
from src.strategies import ClosedBars
from .helpers import DAY0, minute_bars, flat_row, walk_with_drops
from tests.backtester.helpers import cfg


class Probe:
    def __init__(self, tf, keep):
        self.cb = ClosedBars(tf, keep)
        self.events = []     # (view.n - 1, number of new bars, last bar t_open)

    def on_bar(self, view, ctx):
        k = self.cb.update(view)
        if k:
            self.events.append((view.n - 1, k, self.cb.bars[-1][0]))
        # the cache must always equal the engine's own answer
        ref = view.resampled(self.cb.tf, self.cb.keep)
        if self.cb.bars:
            assert self.cb.bars == ref[-len(self.cb.bars):], "cache differs from view.resampled"


class TestClosedBars(unittest.TestCase):
    def test_hourly_bar_appears_on_the_closing_minute_only(self):
        bars = walk_with_drops(400, seed=1)
        p = Probe(60, 10)
        simulate(bars, p, cfg())
        # hour buckets complete at minute index 59, 119, ...
        self.assertEqual([e[0] for e in p.events], [59, 119, 179, 239, 299, 359])
        self.assertTrue(all(e[1] == 1 for e in p.events))
        self.assertEqual([e[2] for e in p.events], [DAY0 + 3600 * k for k in range(6)])

    def test_matches_view_resampled_exactly(self):
        bars = walk_with_drops(1500, seed=2)
        got = {}

        class S:
            cb = ClosedBars(15, 6)

            def on_bar(self, view, ctx):
                self.cb.update(view)
                got[view.n] = (list(self.cb.bars), view.resampled(15, 6))
        simulate(bars, S(), cfg())
        for n, (a, b) in got.items():
            self.assertEqual(a, b[-len(a):] if a else [], n)
            self.assertEqual(len(a), len(b), n)

    def test_gap_hides_the_hole_but_stays_consistent(self):
        rows = [flat_row(100.0)] * 130
        a = minute_bars(rows)
        # drop minutes 70..149 (an 80-minute hole), keep the rest
        rows2 = [flat_row(101.0)] * 100
        from array import array
        from src.backtester import Bars
        ts = list(a.ts[:70]) + [DAY0 + 60 * (150 + i) for i in range(100)]
        allrows = rows[:70] + rows2
        b = Bars("TEST", array("q", ts), [r[0] for r in allrows], [r[1] for r in allrows], [r[2] for r in allrows],
                 [r[3] for r in allrows], [1.0] * len(allrows))
        p = Probe(60, 10)
        simulate(b, p, cfg())
        # hour 0 completes at row 59; hour 1 [60,120) has rows 60..69 only and completes when row 70 (minute 150) arrives
        self.assertEqual(p.events[0][0], 59)
        self.assertEqual(p.events[1][0], 70)
        self.assertEqual(p.cb.bars[1][0], DAY0 + 3600)

    def test_no_lookahead_future_bars_do_not_change_the_cache(self):
        bars = walk_with_drops(900, seed=5)
        full = Probe(60, 10)
        simulate(bars, full, cfg())
        part = Probe(60, 10)
        simulate(bars.slice(0, 500), part, cfg())
        self.assertEqual([e for e in full.events if e[0] < 500], part.events)


if __name__ == "__main__":
    unittest.main()
