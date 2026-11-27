"""Score (deterministic, symmetric) and the context indicators."""
import unittest

from src.radar import indicators as ind
from src.radar import score as sc
from src.radar.channels import Channel


def ch(tf, bottom, top, pivots=2):
    return Channel(tf, top, bottom, 20 * pivots, pivots, 5, 1000, 2000)


class Score(unittest.TestCase):
    def test_timeframe_weights_are_strictly_increasing(self):
        w = [sc.TF_WEIGHT[t] for t in ("1D", "5D", "1W", "1M", "1Y")]
        self.assertEqual(w, sorted(set(w)))

    def test_base_is_weight_times_capped_pivots(self):
        one = sc.score_channels([ch("1W", 100, 101, pivots=3)])[0]
        self.assertEqual((one.base, one.confluence, one.score), (9.0, 0.0, 9.0))
        capped = sc.score_channels([ch("1W", 100, 101, pivots=9)])[0]
        self.assertEqual(capped.base, sc.TF_WEIGHT["1W"] * sc.PIVOT_CAP)

    def test_higher_timeframe_scores_higher_for_the_same_pivots(self):
        scores = [sc.score_channels([ch(t, 100, 101)])[0].score for t in ("1D", "5D", "1W", "1M", "1Y")]
        self.assertEqual(scores, sorted(set(scores)))

    def test_confluence_only_counts_other_timeframes_and_overlap(self):
        a, b, c = ch("1D", 100, 102), ch("1W", 101, 103), ch("1M", 200, 210)
        out = sc.score_channels([a, b, c])
        self.assertEqual(out[0].confluence, 0.5 * sc.TF_WEIGHT["1W"])           # 1D overlaps 1W only
        self.assertEqual(out[1].confluence, 0.5 * sc.TF_WEIGHT["1D"])
        self.assertEqual(out[2].confluence, 0.0)                                 # far away
        same_tf = sc.score_channels([ch("1D", 100, 102), ch("1D", 101, 103)])
        self.assertEqual([x.confluence for x in same_tf], [0.0, 0.0])            # same timeframe is not confluence
        two_in_same_other_tf = sc.score_channels([ch("1D", 100, 102), ch("1W", 100, 101), ch("1W", 101, 102)])
        self.assertEqual(two_in_same_other_tf[0].confluence, 0.5 * sc.TF_WEIGHT["1W"])   # a timeframe counts once

    def test_touching_edges_overlap(self):
        self.assertTrue(sc.overlaps(10, 5, 15, 10))
        self.assertFalse(sc.overlaps(10, 5, 15, 10.01))

    def test_symmetric_for_support_and_resistance(self):
        """Reflecting every level (x -> K - x) leaves every score and tier unchanged: scoring never looks at which side price is on."""
        chans = [ch("1D", 90, 92), ch("1W", 91, 95, 3), ch("1M", 120, 125), ch("5D", 60, 62, 1), ch("1Y", 61, 70, 2)]
        K = 300.0
        mirrored = [Channel(c.tf, K - c.bottom, K - c.top, c.strength, c.pivots, c.touches, c.last_pivot_ts, c.calc_ts) for c in chans]
        a, b = sc.score_channels(chans), sc.score_channels(mirrored)
        self.assertEqual([(x.score, x.tier) for x in a], [(x.score, x.tier) for x in b])

    def test_side_is_symmetric(self):
        c = ch("1D", 100, 102)
        self.assertEqual(sc.side(c, 110), "support")
        self.assertEqual(sc.side(c, 90), "resistance")
        self.assertEqual(sc.side(c, 101), "inside")

    def test_tiers(self):
        self.assertEqual([sc.tier_of(x) for x in (0, 3.9, 4, 7.9, 8, 11.9, 12, 40)], ["WEAK", "WEAK", "MODERATE", "MODERATE", "STRONG", "STRONG", "MAJOR", "MAJOR"])

    def test_deterministic(self):
        chans = [ch("1D", 90, 92), ch("1W", 91, 95, 3)]
        self.assertEqual(sc.score_channels(chans), sc.score_channels(list(chans)))


class Indicators(unittest.TestCase):
    PRICES = [44.34, 44.09, 44.15, 43.61, 44.33, 44.83, 45.10, 45.42, 45.84, 46.08, 45.89, 46.03, 45.61, 46.28, 46.28, 46.00, 46.03, 46.41, 46.22, 45.64]

    def test_rsi_matches_wilders_published_example(self):
        # StockCharts' RSI worksheet (Wilder smoothing) lists 70.53, 66.32, 66.55, 69.41, 66.36, 57.97 (they round the first averages, so we allow 0.1).
        got = [ind.rsi(self.PRICES[:k]) for k in range(15, 21)]
        for g, want in zip(got, (70.53, 66.32, 66.55, 69.41, 66.36, 57.97)):
            self.assertAlmostEqual(g, want, delta=0.1)

    def test_rsi_edge_cases(self):
        self.assertIsNone(ind.rsi([1.0] * 14))
        self.assertEqual(ind.rsi([float(i) for i in range(30)]), 100.0)
        self.assertEqual(ind.rsi([float(30 - i) for i in range(30)]), 0.0)
        self.assertEqual(ind.rsi([5.0] * 30), 50.0)

    def test_ema(self):
        self.assertIsNone(ind.ema([1.0] * 9, 10))
        self.assertAlmostEqual(ind.ema([5.0] * 50, 10), 5.0)
        self.assertAlmostEqual(ind.ema([1.0, 2.0, 3.0, 4.0], 2), 3.5)    # seed 1.5, k=2/3: 2.5 then 3.5
        up = [float(i) for i in range(1, 300)]
        self.assertLess(ind.ema(up, 200), ind.ema(up, 50))                                   # a faster EMA of a rising series is higher

    def test_context_and_line(self):
        d = [100.0 + i * 0.5 for i in range(260)] + [400.0]
        ctx = ind.context([100.0 + i for i in range(40)], d)
        line = ind.context_line(ctx)
        self.assertIn("RSI(14) 1h 100 | 1d", line)
        self.assertIn("above EMA50", line)
        self.assertIn("above EMA200", line)
        self.assertNotIn("\n", line)
        self.assertEqual(ind.context_line(ind.context([], [])), "RSI(14) 1h n/a | 1d n/a. Daily: n/a EMA50, n/a EMA200.")


if __name__ == "__main__":
    unittest.main()
