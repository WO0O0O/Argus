"""Regime classifier (Q1, D57): no look-ahead, Markov maths on hand-checked sequences, warm-up, forward stats."""
import copy
import math
import random
import unittest

from src.quant import regime as RG

CFG = RG.load_config()
HR = 3600


def walk(n, seed=1, start=50000.0, vol=0.004, drift=0.0, t0=1700000000 // HR * HR, cycle=True):
    rng = random.Random(seed)
    bars, p = [], start
    for i in range(n):
        o = p
        c = o * math.exp(rng.gauss(drift, vol * (3.0 if cycle and (i // 300) % 3 == 1 else 1.0)))
        hi = max(o, c) * (1 + abs(rng.gauss(0, vol / 3)))
        lo = min(o, c) * (1 - abs(rng.gauss(0, vol / 3)))
        bars.append([t0 + i * HR, o, hi, lo, c, 1.0])
        p = c
    return bars


class Config(unittest.TestCase):
    def test_thresholds_are_the_ones_pinned_in_d57(self):
        self.assertEqual((CFG["ema_len"], CFG["slope_lookback_bars"], CFG["slope_min_atr"]), (50, 12, 0.5))
        self.assertEqual((CFG["atr_len"], CFG["atr_pct_window"], CFG["atr_pct_min_history"], CFG["atr_pct_high"]), (14, 720, 240, 0.80))
        self.assertEqual((CFG["er_len"], CFG["er_min"]), (24, 0.25))
        self.assertEqual(CFG["version"], 1)


class Classify(unittest.TestCase):
    def test_warmup_is_none_then_every_bar_has_one_of_four_states(self):
        bars = walk(1500)
        st = RG.classify(bars, CFG)
        w = RG.warmup_bars(CFG)
        self.assertTrue(all(s is None for s in st[:w - 1]))
        self.assertTrue(all(s in RG.STATES for s in st[w + 5:]))

    def test_no_lookahead_changing_the_future_never_moves_the_past(self):
        bars = walk(1600, seed=4)
        base = RG.classify(bars, CFG)
        for k in (400, 900, 1300):
            alt = copy.deepcopy(bars)
            rng = random.Random(k)
            for i in range(k + 1, len(alt)):
                f = math.exp(rng.gauss(0, 0.05))
                alt[i][1:5] = [x * f for x in alt[i][1:5]]
            got = RG.classify(alt, CFG)
            self.assertEqual(got[:k + 1], base[:k + 1], "state up to bar %d moved when only later bars changed" % k)
            self.assertNotEqual(got[k + 1:], base[k + 1:])

    @staticmethod
    def linear(slope, seed=2, n=1000):
        """Arithmetic trend with constant-size noise. (Price-proportional drift would push the ATR, which is in price units, to the top of its own history: a documented limit of the D57 rule.)"""
        rng = random.Random(seed)
        out = []
        for i in range(n):
            c = 1000.0 + slope * i + rng.gauss(0, 0.1)
            out.append([i * HR, c, c + 0.1 + abs(rng.gauss(0, 0.05)), c - 0.1 - abs(rng.gauss(0, 0.05)), c, 1.0])
        return out

    def test_a_steady_uptrend_is_mostly_trend_up_and_a_steady_downtrend_trend_down(self):
        up = RG.classify(self.linear(0.08), CFG)[-300:]
        self.assertGreater(up.count("TREND_UP") / 300.0, 0.5)
        self.assertEqual(up.count("TREND_DOWN"), 0)
        dn = RG.classify(self.linear(-0.08), CFG)[-300:]
        self.assertGreater(dn.count("TREND_DOWN") / 300.0, 0.5)
        self.assertEqual(dn.count("TREND_UP"), 0)

    def test_a_noisy_oscillation_with_no_drift_is_mostly_range(self):
        rng = random.Random(3)
        bars = []
        for i in range(1000):
            c = 100.0 + 2.0 * math.sin(i / 3.0) + rng.gauss(0, 0.3)
            bars.append([i * HR, c, c + 0.4 + abs(rng.gauss(0, 0.1)), c - 0.4 - abs(rng.gauss(0, 0.1)), c, 1.0])
        st = RG.classify(bars, CFG)[-500:]
        self.assertGreater(st.count("RANGE") / 500.0, 0.6)

    def test_a_volatility_burst_after_calm_is_high_vol(self):
        calm = walk(700, seed=3, vol=0.0008)
        last = calm[-1][4]
        burst = walk(30, seed=9, start=last, vol=0.02, t0=calm[-1][0] + HR)
        st = RG.classify(calm + burst, CFG)
        self.assertEqual(st[-1], "HIGH_VOL")

    def test_a_missing_hour_is_not_bridged(self):
        bars = walk(1500, seed=4)
        gap = [b for i, b in enumerate(bars) if i != 700]                  # one hour missing
        st = RG.classify(gap, CFG)
        w = RG.warmup_bars(CFG)
        self.assertTrue(all(s is None for s in st[700:700 + w - 1]), "the bars just after a gap must be unknown until the indicators have history again")
        self.assertEqual(st[:700], RG.classify(bars[:700], CFG))              # before the gap nothing changes
        self.assertEqual(st[700 + w + 20:], RG.classify(gap[700:], CFG)[w + 20:])      # after it, it is a fresh series
        self.assertTrue(all(s in RG.STATES for s in st[700 + w + 20:]))

    def test_too_few_bars_gives_all_none(self):
        self.assertEqual(RG.classify(walk(100), CFG), [None] * 100)
        self.assertEqual(RG.classify([], CFG), [])


class Markov(unittest.TestCase):
    SEQ = ["RANGE", "RANGE", "TREND_UP", "TREND_UP", "TREND_UP", "RANGE", "HIGH_VOL", "HIGH_VOL", "RANGE", "TREND_DOWN"]

    def test_counts_and_rows_by_hand(self):
        tr = RG.transitions(self.SEQ)
        ix = dict((s, i) for i, s in enumerate(RG.STATES))
        c = tr["counts"]
        self.assertEqual(c[ix["RANGE"]][ix["RANGE"]], 1)
        self.assertEqual(c[ix["RANGE"]][ix["TREND_UP"]], 1)
        self.assertEqual(c[ix["RANGE"]][ix["HIGH_VOL"]], 1)
        self.assertEqual(c[ix["RANGE"]][ix["TREND_DOWN"]], 1)
        self.assertEqual(c[ix["TREND_UP"]][ix["TREND_UP"]], 2)
        self.assertEqual(sum(map(sum, c)), len(self.SEQ) - 1)
        self.assertAlmostEqual(tr["probs"][ix["RANGE"]][ix["RANGE"]], 0.25)

    def test_rows_sum_to_one_or_are_empty_on_random_data(self):
        st = RG.classify(walk(2500, seed=6), CFG)
        tr = RG.transitions(st)
        for i, row in enumerate(tr["probs"]):
            self.assertTrue(abs(sum(row) - 1.0) < 1e-12 or tr["rowTotals"][i] == 0)

    def test_none_and_time_gaps_break_a_pair(self):
        tr = RG.transitions(["RANGE", None, "RANGE", "RANGE"])
        self.assertEqual(sum(map(sum, tr["counts"])), 1)
        tr = RG.transitions(["RANGE", "RANGE", "RANGE"], [0, HR, 5 * HR])
        self.assertEqual(sum(map(sum, tr["counts"])), 1)

    def test_expected_duration_is_one_over_one_minus_pii(self):
        tr = {"probs": [[0.8, 0, 0.2, 0], [0, 0, 1.0, 0], [0.5, 0, 0.5, 0], [0, 0, 0, 0]], "rowTotals": [10, 5, 4, 0], "counts": [[0] * 4] * 4}
        d = RG.expected_durations(tr)
        self.assertAlmostEqual(d[0], 5.0)
        self.assertAlmostEqual(d[2], 2.0)
        self.assertIsNone(d[3])                                   # never visited
        tr["probs"][1] = [0, 1.0, 0, 0]
        self.assertIsNone(RG.expected_durations(tr)[1])           # never leaves

    def test_stationary_matches_the_known_two_state_answer(self):
        # P = [[0.9, 0.1], [0.5, 0.5]] has stationary (5/6, 1/6)
        tr = {"probs": [[0.9, 0.1, 0, 0], [0.5, 0.5, 0, 0], [0] * 4, [0] * 4], "rowTotals": [10, 10, 0, 0], "counts": [[9, 1, 0, 0], [5, 5, 0, 0], [0] * 4, [0] * 4]}
        pi = RG.stationary(tr)
        self.assertAlmostEqual(pi[0], 5 / 6.0, places=6)
        self.assertAlmostEqual(pi[1], 1 / 6.0, places=6)
        self.assertEqual(pi[2:], [None, None])                    # never seen: n/a, not 0
        self.assertAlmostEqual(sum(x for x in pi if x is not None), 1.0)

    def test_stationary_of_real_run_sums_to_one_and_is_left_invariant(self):
        tr = RG.transitions(RG.classify(walk(4000, seed=8), CFG))
        pi = RG.stationary(tr)
        self.assertTrue(all(x is not None for x in pi))
        self.assertAlmostEqual(sum(pi), 1.0, places=9)
        for j in range(4):
            self.assertAlmostEqual(sum(pi[i] * tr["probs"][i][j] for i in range(4)), pi[j], places=5)

    def test_a_state_with_no_outgoing_transition_is_n_a_not_absorbing(self):
        # TREND_UP is seen once, as the very last hour: it has no row, so it must not be treated as "stays forever"
        tr = RG.transitions(["RANGE", "RANGE", "HIGH_VOL", "RANGE", "TREND_UP"])
        ix = dict((s, i) for i, s in enumerate(RG.STATES))
        self.assertEqual(tr["rowTotals"][ix["TREND_UP"]], 0)
        self.assertIsNone(RG.expected_durations(tr)[ix["TREND_UP"]])
        pi = RG.stationary(tr)
        self.assertIsNone(pi[ix["TREND_UP"]])
        self.assertIsNone(pi[ix["TREND_DOWN"]])
        self.assertAlmostEqual(sum(x for x in pi if x is not None), 1.0)
        self.assertGreater(pi[ix["RANGE"]], 0)
        self.assertEqual(RG.stationary(RG.transitions([None, None])), [None] * 4)

    def test_a_state_whose_only_moves_go_into_a_state_with_no_row_is_n_a_not_a_self_loop(self):
        # TREND_UP goes to RANGE once and RANGE is the last hour: RANGE has no outgoing row, so TREND_UP must not become a 100% self-loop
        tr = RG.transitions(["TREND_UP", "RANGE"])
        ix = dict((s, i) for i, s in enumerate(RG.STATES))
        self.assertEqual(tr["rowTotals"][ix["TREND_UP"]], 1)
        self.assertEqual(tr["rowTotals"][ix["RANGE"]], 0)
        self.assertEqual(RG.stationary(tr), [None] * 4)
        # a chain of orphans: up to down to range, range is last. Dropping range orphans down, which orphans up: all n/a
        self.assertEqual(RG.stationary(RG.transitions(["TREND_UP", "TREND_DOWN", "RANGE"])), [None] * 4)
        # a state that really loops stays
        pi = RG.stationary(RG.transitions(["TREND_UP", "RANGE", "HIGH_VOL", "HIGH_VOL", "HIGH_VOL"]))
        self.assertAlmostEqual(pi[ix["HIGH_VOL"]], 1.0, places=6)

    def test_run_lengths(self):
        runs = RG.run_lengths(["RANGE", "RANGE", "TREND_UP", None, "TREND_UP"], [0, HR, 2 * HR, 3 * HR, 4 * HR])
        self.assertEqual(runs, [[0, 2 * HR, "RANGE"], [2 * HR, 3 * HR, "TREND_UP"], [4 * HR, 5 * HR, "TREND_UP"]])


class Forward(unittest.TestCase):
    def test_rising_prices_give_hit_rate_one_and_a_known_mean(self):
        bars = [[i * HR, 100.0, 101.0, 99.0, 100.0 * 1.01 ** i, 1.0] for i in range(60)]
        st = ["RANGE"] * 60
        f = RG.forward_stats(bars, st)
        self.assertEqual(f["h1"]["RANGE"]["hitUp"], 1.0)
        self.assertAlmostEqual(f["h1"]["RANGE"]["mean"], math.log(1.01) * 100, places=9)
        self.assertAlmostEqual(f["h4"]["RANGE"]["mean"], 4 * math.log(1.01) * 100, places=9)
        self.assertEqual(f["h1"]["RANGE"]["n"], 59)
        self.assertEqual(f["h24"]["TREND_UP"]["n"], 0)
        self.assertIsNone(f["h24"]["TREND_UP"]["mean"])

    def test_returns_skip_horizons_that_cross_a_data_gap(self):
        bars = [[0, 1, 1, 1, 100, 1], [HR, 1, 1, 1, 101, 1], [5 * HR, 1, 1, 1, 150, 1]]
        f = RG.forward_stats(bars, ["RANGE"] * 3, (1,))
        self.assertEqual(f["h1"]["RANGE"]["n"], 1)

    def test_analyse_drops_warmup_bars_from_the_report(self):
        bars = walk(1200, seed=5)
        keep = bars[400][0]
        a = RG.analyse(bars, CFG, keep_from=keep)
        self.assertEqual(a["bars"], 800)
        self.assertEqual(a["times"][0], keep)
        self.assertEqual(a["series"], RG.classify(bars, CFG)[400:])        # the same states as with the warm-up present
        self.assertEqual(a["label"], "In-sample, not proven")


if __name__ == "__main__":
    unittest.main()
