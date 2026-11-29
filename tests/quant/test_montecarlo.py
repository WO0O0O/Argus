"""Monte Carlo maths (Q1, D57): known cases, seeded reproducibility, block contiguity, validation."""
import random
import unittest

from src.quant import montecarlo as MC


class Maths(unittest.TestCase):
    def test_percentile_interpolates(self):
        self.assertEqual(MC.percentile([1, 2, 3, 4, 5], 50), 3)
        self.assertEqual(MC.percentile([1, 2, 3, 4, 5], 0), 1)
        self.assertEqual(MC.percentile([1, 2, 3, 4, 5], 100), 5)
        self.assertAlmostEqual(MC.percentile([0, 10], 25), 2.5)
        self.assertEqual(MC.percentile([7], 90), 7)

    def test_all_winners_never_ruin_and_never_draw_down(self):
        r = MC.run([1.0, 2.0, 0.5] * 20, n_paths=300, seed=3)
        self.assertEqual(r["ruin"]["probability"], 0.0)
        self.assertEqual(r["maxDrawdown"]["percentiles"]["p95"], 0.0)
        self.assertEqual(r["losingStreak"]["max"], 0)
        self.assertEqual(r["finalReturn"]["probProfit"], 1.0)
        self.assertTrue(any("winner" in w for w in r["warnings"]))

    def test_all_losers_always_ruin_with_a_full_streak(self):
        r = MC.run([-1.0] * 50, n_paths=200, risk_pct=2.0, ruin_pct=30.0, horizon=40, sizing="fixed")
        self.assertEqual(r["ruin"]["probability"], 1.0)          # 40 trades x 2% = 80% loss, past the 30% line
        self.assertEqual(r["losingStreak"]["percentiles"]["p5"], 40.0)
        self.assertEqual(r["finalReturn"]["probProfit"], 0.0)

    def test_constant_sequence_has_zero_band_width(self):
        r = MC.run([0.5] * 30, n_paths=200, risk_pct=1.0, start_balance=1000, sizing="fixed")
        b = r["bands"]
        for k in range(len(b["idx"])):
            self.assertAlmostEqual(b["p95"][k] - b["p5"][k], 0.0, places=9)
            self.assertAlmostEqual(b["p75"][k] - b["p25"][k], 0.0, places=9)
        self.assertAlmostEqual(b["p50"][-1], 1000 + 30 * 0.5 * 10.0)       # R x 1% of 1000
        self.assertAlmostEqual(b["p50"][0], 1000.0)

    def test_money_model_r_and_gbp(self):
        a = MC.run([2.0, 2.0], unit="R", horizon=1, n_paths=10, start_balance=2000, risk_pct=1.5, sizing="fixed")
        self.assertAlmostEqual(a["bands"]["p50"][-1], 2000 + 2.0 * 0.015 * 2000)
        c = MC.run([2.0, 2.0], unit="R", horizon=2, n_paths=10, start_balance=2000, risk_pct=1.5)           # compounding is the default: 1.5% of the CURRENT balance
        self.assertEqual(c["sizing"], "compound")
        self.assertAlmostEqual(c["bands"]["p50"][-1], 2000 * 1.03 ** 2)
        g = MC.run([25.0, 25.0], unit="GBP", horizon=2, n_paths=10, start_balance=2000)
        self.assertAlmostEqual(g["bands"]["p50"][-1], 2050.0)

    def test_seeded_runs_repeat_exactly_and_other_seeds_differ(self):
        vals = [random.Random(i).gauss(0.1, 1.0) for i in range(60)]
        a = MC.run(vals, n_paths=400, seed=11)
        b = MC.run(vals, n_paths=400, seed=11)
        c = MC.run(vals, n_paths=400, seed=12)
        self.assertEqual(a, b)
        self.assertNotEqual(a["bands"], c["bands"])

    def test_block_bootstrap_keeps_blocks_contiguous(self):
        vals = [float(i) for i in range(20)]
        rng = random.Random(7)
        path = MC.draw_path(rng, vals, 40, 5)
        self.assertEqual(len(path), 40)
        for s in range(0, 40, 5):
            blk = path[s:s + 5]
            for x, y in zip(blk, blk[1:]):
                self.assertEqual(y, (x + 1) % 20)                  # original order, wrapping round the end

    def test_block_one_is_iid_and_a_partial_last_block_is_cut(self):
        vals = [float(i) for i in range(10)]
        self.assertEqual(len(MC.draw_path(random.Random(1), vals, 7, 3)), 7)
        self.assertEqual(MC.draw_path(random.Random(2), vals, 5, 1), random.Random(2).choices(vals, k=5))

    def test_block_keeps_streaks_longer_than_iid(self):
        vals = ([1.0] * 15 + [-1.0] * 15) * 3                      # perfectly clustered results
        iid = MC.run(vals, n_paths=500, seed=1, method="iid")
        blk = MC.run(vals, n_paths=500, seed=1, method="block", block=15)
        self.assertGreater(blk["losingStreak"]["mean"], iid["losingStreak"]["mean"])

    def test_warning_under_200_trades_and_none_over(self):
        vals = [(-1.0 if i % 3 else 2.0) for i in range(120)]
        self.assertTrue(any("fewer than 200" in w for w in MC.run(vals, n_paths=1000)["warnings"]))
        vals2 = [(-1.0 if i % 3 else 2.0) for i in range(250)]
        self.assertFalse(any("fewer than 200" in w for w in MC.run(vals2, n_paths=1000)["warnings"]))

    def test_histograms_count_every_path(self):
        r = MC.run([1.0, -1.0, 0.5, -0.5] * 10, n_paths=500)
        for h in (r["maxDrawdown"]["hist"], r["finalReturn"]["hist"]):
            self.assertEqual(sum(h["counts"]), 500)
            self.assertEqual(len(h["edges"]), len(h["counts"]) + 1)
        self.assertEqual(sum(r["losingStreak"]["counts"]), 500)

    def test_band_indices_cover_zero_to_horizon(self):
        r = MC.run([1.0, -1.0] * 20, n_paths=50, points=10)
        self.assertEqual(r["bands"]["idx"][0], 0)
        self.assertEqual(r["bands"]["idx"][-1], 40)
        self.assertLessEqual(len(r["bands"]["idx"]), 10)

    def test_bad_arguments_are_refused(self):
        ok = [1.0, -1.0, 2.0]
        bad = [dict(values=[1.0]), dict(values=[1.0, float("nan")]), dict(values=[1.0, float("inf")]), dict(values=[1.0, True]), dict(values=[1.0, "2"]), dict(values=[1.0, 1e9]),
               dict(values=ok, n_paths=MC.MAX_PATHS + 1), dict(values=ok, n_paths=0), dict(values=ok, horizon=MC.MAX_HORIZON + 1), dict(values=ok, method="shuffle"), dict(values=ok, unit="USD"),
               dict(values=ok, method="block", block=99), dict(values=ok, seed=-1), dict(values=ok, risk_pct=101), dict(values=ok, ruin_pct=0), dict(values=ok, start_balance=0)]
        for kw in bad:
            with self.assertRaises(ValueError, msg=str(kw)):
                MC.run(**kw)

    def test_max_drawdown_and_lowest_equity_by_hand(self):
        # start 1000, results +100 -50 -80 +30 -40: equity 1000 1100 1050 970 1000 960; peak 1100; deepest fall 1100 - 960 = 140
        eq, dd, mn, streak = MC.path_metrics([100, -50, -80, 30, -40], 1000.0, unit="GBP")
        self.assertEqual(eq, [1000, 1100, 1050, 970, 1000, 960])
        self.assertEqual((dd, mn, streak), (140, 960, 2))
        eq, dd, mn, streak = MC.path_metrics([-10, -10, 5], 100.0, unit="GBP")
        self.assertEqual((dd, mn, streak), (20, 80, 2))

    def test_ruin_when_the_balance_equals_the_line_and_not_when_one_penny_above(self):
        # start 1000, ruin at 20% loss = 800; two trades of -100 land exactly on 800
        r = MC.run([-100.0, -100.0], unit="GBP", horizon=2, n_paths=20, start_balance=1000, ruin_pct=20)
        self.assertEqual(r["ruin"]["probability"], 1.0)
        self.assertEqual(r["ruin"]["level"], 800.0)
        r = MC.run([-99.99, -99.99], unit="GBP", horizon=2, n_paths=20, start_balance=1000, ruin_pct=20)
        self.assertEqual(r["ruin"]["probability"], 0.0)

    def test_the_balance_never_goes_below_zero_and_a_floored_path_is_ruined(self):
        r = MC.run([-1.0] * 30, unit="R", horizon=30, n_paths=50, start_balance=1000, risk_pct=10, sizing="fixed", ruin_pct=100)       # 10 x 10% of the start = 0 after 10 trades
        self.assertEqual(min(r["bands"]["p5"]), 0.0)
        self.assertEqual(r["bands"]["p50"][-1], 0.0)
        self.assertEqual(r["ruin"]["probability"], 1.0)
        self.assertGreaterEqual(r["finalReturn"]["percentiles"]["p5"], -100.0)
        self.assertEqual(r["finalReturn"]["hist"]["edges"][0], -100.0)
        eq, dd, mn, streak = MC.path_metrics([-1.0] * 5, 100.0, sizing="fixed", frac=0.5, unit="R")
        self.assertEqual(eq, [100, 50, 0, 0, 0, 0])                    # flat at 0 after it reaches 0
        self.assertEqual((dd, mn, streak), (100, 0, 2))      # the streak stops counting once the account is gone

    def test_compounding_never_reaches_zero_without_a_loss_above_100_percent_of_the_balance(self):
        r = MC.run([-1.0] * 100, unit="R", horizon=100, n_paths=20, start_balance=1000, risk_pct=10)
        self.assertAlmostEqual(r["bands"]["p50"][-1], 1000 * 0.9 ** 100, places=6)
        self.assertGreater(r["bands"]["p50"][-1], 0)
        big = MC.run([-5.0, -5.0], unit="R", horizon=2, n_paths=10, start_balance=1000, risk_pct=50)                  # 1 + (-5 x 0.5) < 0 on the first trade: floored at 0
        self.assertEqual(big["bands"]["p50"][-1], 0.0)
        self.assertEqual(big["ruin"]["probability"], 1.0)

    def test_ruin_odds_and_the_chart_agree(self):
        vals = [(-1.0 if i % 2 else 1.4) for i in range(200)]
        crossed, clear = 0, 0
        for risk, ruin in ((5, 40), (8, 30), (2, 60), (10, 20), (20, 50)):
            r = MC.run(vals, n_paths=1500, seed=3, risk_pct=risk, ruin_pct=ruin)
            b, lvl, prob = r["bands"], r["ruin"]["level"], r["ruin"]["probability"]
            self.assertEqual(r["ruin"]["paths"], round(prob * r["nPaths"]))
            self.assertGreaterEqual(min(b["p5"]), 0.0)
            hit = False
            for name, q in (("p5", 0.05), ("p25", 0.25), ("p50", 0.50), ("p75", 0.75), ("p95", 0.95)):
                if min(b[name]) <= lvl:
                    # at some sampled trade the q-quantile of the account is at or under the line, so at least a share q of paths were under it then: ruin odds >= that share
                    hit = True
                    self.assertGreaterEqual(prob, q - 0.01, (risk, ruin, name))
            if hit:
                crossed += 1
            elif prob == 0.0:
                clear += 1
        self.assertGreaterEqual(crossed, 1)       # the crossing branch really ran
        self.assertGreaterEqual(clear, 1)         # and the never-touches branch (zero ruin, no band at the line)

    def test_paths_x_trades_is_capped_and_says_so(self):
        r = MC.run([1.0, -1.0, 0.5] * 100, n_paths=MC.MAX_PATHS, horizon=MC.MAX_HORIZON)
        self.assertEqual(r["nPaths"] * r["horizon"], MC.MAX_STEPS)
        self.assertEqual(r["requestedPaths"], MC.MAX_PATHS)
        self.assertTrue(any("Paths reduced from 10000 to 4000" in w for w in r["warnings"]), r["warnings"])
        small = MC.run([1.0, -1.0, 0.5] * 100, n_paths=2000, horizon=500)
        self.assertEqual(small["nPaths"], 2000)
        self.assertFalse(any("Paths reduced" in w for w in small["warnings"]))

    def test_the_cap_keeps_a_run_under_a_few_seconds(self):
        import time
        t = time.time()
        MC.run([(-1.0 if i % 3 else 2.0) for i in range(1000)], n_paths=MC.MAX_PATHS, horizon=MC.MAX_HORIZON, method="block", block=5)
        self.assertLess(time.time() - t, 8.0)

    def test_sizing_must_be_known(self):
        with self.assertRaises(ValueError):
            MC.run([1.0, -1.0], sizing="martingale")

    def test_ten_thousand_paths_is_allowed(self):
        r = MC.run([1.0, -1.0, 0.3] * 10, n_paths=MC.MAX_PATHS, horizon=30)
        self.assertEqual(r["nPaths"], MC.MAX_PATHS)
        self.assertEqual(r["label"], "In-sample, not proven")


if __name__ == "__main__":
    unittest.main()
