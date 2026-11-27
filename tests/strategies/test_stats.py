"""Statistics: PSR/DSR, stationary bootstrap, CSCV PBO, regimes, folds, labels. Synthetic data only."""
import math
import random
import unittest
from statistics import NormalDist

from src.strategies import stats as S


class TestDailySeries(unittest.TestCase):
    def test_last_value_per_utc_day_and_returns(self):
        ts = [0, 60, 86399 - 60, 86400, 86460, 172800]
        eq = [100, 101, 102, 110, 111, 120]
        d, v = S.daily_last(ts, eq)
        self.assertEqual((d, v), ([0, 1, 2], [102, 111, 120]))
        dd, r = S.daily_returns(d, v)
        self.assertEqual(dd, [1, 2])
        self.assertAlmostEqual(r[0], 111 / 102 - 1)

    def test_max_drawdown(self):
        self.assertAlmostEqual(S.max_drawdown([1, 2, 1, 3, 1.5]), 0.5)


class TestPsrDsr(unittest.TestCase):
    def test_psr_closed_form_normal_returns(self):
        # skew 0, kurt 3: denominator 1 + SR^2/2 ; SR=0.1, T=101 -> z = 0.1*10/sqrt(1.005)
        z = 0.1 * math.sqrt(100) / math.sqrt(1 + 0.005)
        self.assertAlmostEqual(S.psr(0.1, 101, 0.0, 3.0, 0.0), NormalDist().cdf(z), places=12)

    def test_negative_skew_lowers_psr(self):
        self.assertLess(S.psr(0.1, 500, -1.0, 6.0), S.psr(0.1, 500, 0.0, 3.0))

    def test_expected_max_sr_grows_with_trials_and_variance(self):
        a, b, c = S.expected_max_sr(1e-4, 10), S.expected_max_sr(1e-4, 342), S.expected_max_sr(4e-4, 342)
        self.assertLess(a, b)
        self.assertLess(b, c)
        g = S.EULER_GAMMA
        nd = NormalDist()
        self.assertAlmostEqual(b, 1e-2 * ((1 - g) * nd.inv_cdf(1 - 1 / 342) + g * nd.inv_cdf(1 - 1 / (342 * math.e))), places=12)
        self.assertEqual(S.expected_max_sr(1e-4, 1), 0.0)

    def test_dsr_is_lower_with_more_trials(self):
        rng = random.Random(2)
        x = [rng.gauss(0.0008, 0.02) for _ in range(2000)]
        d57 = S.dsr(x, 1e-6, 57)["dsr"]
        d342 = S.dsr(x, 1e-6, 342)["dsr"]
        self.assertLess(d342, d57)
        self.assertLessEqual(d342, S.dsr(x, 1e-6, 342)["psr0"])

    def test_noise_does_not_pass_the_dsr_gate_but_planted_skill_does(self):
        rng = random.Random(9)
        noise = [rng.gauss(0.0, 0.02) for _ in range(2400)]
        skill = [rng.gauss(0.006, 0.02) for _ in range(2400)]
        self.assertLess(S.dsr(noise, 4e-6, 342)["dsr"], 0.95)
        self.assertGreater(S.dsr(skill, 4e-6, 342)["dsr"], 0.95)


class TestBootstrap(unittest.TestCase):
    def test_deterministic_and_covers_the_mean(self):
        rng = random.Random(1)
        x = [rng.gauss(0.001, 0.01) for _ in range(800)]
        a = S.bootstrap_ci(x, 10, 300, 5)
        b = S.bootstrap_ci(x, 10, 300, 5)
        self.assertEqual(a, b)
        self.assertLess(a[0], a[2])
        self.assertGreater(a[1], a[2])

    def test_zero_mean_noise_interval_straddles_zero_and_drift_does_not(self):
        rng = random.Random(4)
        noise = [rng.gauss(0, 0.01) for _ in range(1500)]
        drift = [rng.gauss(0.004, 0.01) for _ in range(1500)]
        lo, hi, _ = S.bootstrap_ci(noise, 10, 400, 1)
        self.assertLess(lo, 0)
        self.assertGreater(hi, 0)
        self.assertGreater(S.bootstrap_ci(drift, 10, 400, 1)[0], 0)

    def test_block_bootstrap_widens_the_interval_for_autocorrelated_data(self):
        rng = random.Random(6)
        x, v = [], 0.0
        for _ in range(2000):
            v = 0.9 * v + rng.gauss(0, 0.01)
            x.append(v)
        iid = S.bootstrap_ci(x, 1.0000001, 300, 3)
        blk = S.bootstrap_ci(x, 20, 300, 3)
        self.assertGreater(blk[1] - blk[0], iid[1] - iid[0])


class TestCscv(unittest.TestCase):
    def test_enumerates_all_splits(self):
        rng = random.Random(3)
        ser = [[rng.gauss(0, 0.02) for _ in range(160)] for _ in range(5)]
        r = S.cscv_pbo(ser, S=8)
        self.assertEqual(r["n_splits"], 70)                          # C(8,4)
        r16 = S.cscv_pbo([[rng.gauss(0, .02) for _ in range(160)] for _ in range(4)], S=16)
        self.assertEqual(r16["n_splits"], 12870)                     # C(16,8)

    def test_planted_skill_gives_low_pbo_and_pure_noise_does_not(self):
        rng = random.Random(5)
        noise = [[rng.gauss(0, 0.02) for _ in range(800)] for _ in range(9)]
        skilled = noise + [[rng.gauss(0.005, 0.02) for _ in range(800)]]
        self.assertLess(S.cscv_pbo(skilled, 16)["pbo"], 0.1)
        pbos = []
        for seed in range(30):
            r = random.Random(100 + seed)
            pbos.append(S.cscv_pbo([[r.gauss(0, 0.02) for _ in range(160)] for _ in range(11)], 8)["pbo"])
        self.assertGreater(sum(pbos) / len(pbos), 0.35)               # noise: near one half, not near zero

    def test_identical_configs_do_not_crash(self):
        x = [0.001 * ((i % 3) - 1) for i in range(160)]
        r = S.cscv_pbo([x, list(x), list(x)], 8)
        self.assertEqual(r["n_splits"], 70)

    def test_input_checks(self):
        with self.assertRaises(ValueError):
            S.cscv_pbo([[0.0] * 100], 8)
        with self.assertRaises(ValueError):
            S.cscv_pbo([[0.0] * 100, [0.0] * 90], 8)
        with self.assertRaises(ValueError):
            S.cscv_pbo([[0.0] * 100, [0.0] * 100], 7)


class TestRegimes(unittest.TestCase):
    def test_labels_use_only_earlier_closes(self):
        days = list(range(300))
        closes = [100.0 * (1.005 ** i) for i in days]                # steadily rising: +62% per 90 days
        reg = S.regime_by_day(days, closes)
        self.assertIsNone(reg[0]); self.assertIsNone(reg[90])
        self.assertEqual(reg[91], "bull")
        c2 = list(closes)
        c2[150] = 1.0                                                # change day 150's own close
        reg2 = S.regime_by_day(days, c2)
        self.assertEqual(reg2[150], reg[150])                        # day 150's regime does not see its own close
        self.assertNotEqual(reg2[151], reg[151])                     # but the next day does

    def test_thresholds(self):
        days = list(range(200))
        up = S.regime_by_day(days, [100.0 * 1.0 for _ in days])
        self.assertEqual(up[150], "range")
        bear = S.regime_by_day(days, [100.0 * (0.99 ** i) for i in days])
        self.assertEqual(bear[150], "bear")

    def test_summary_flags(self):
        days = list(range(300))
        reg = {d: ("bull" if d < 100 else "range" if d < 200 else "bear") for d in days}
        rets = [0.001] * 300
        s = S.regime_summary(days, rets, reg)
        self.assertTrue(s["all_three"])
        rets2 = [0.001] * 200 + [-0.001] * 100
        s2 = S.regime_summary(days, rets2, reg)
        self.assertTrue(s2["regime_limited"])
        self.assertEqual(s2["positive_regimes"], ["bull", "range"])
        s3 = S.regime_summary(days[:100], rets[:100], reg)           # only bull has >= 30 days
        self.assertTrue(s3["single_or_none"])


class TestFoldsAndLabels(unittest.TestCase):
    def test_yearly_returns_compound(self):
        d0 = 17897                                                   # 2019-01-01
        days = [d0, d0 + 1, d0 + 365, d0 + 366]                      # 2019-01-01, 02, 2020-01-01, 02
        yr = S.yearly_returns(days, [0.10, 0.10, 0.05, 0.05])
        self.assertAlmostEqual(yr[2019], 1.1 * 1.1 - 1)
        self.assertAlmostEqual(yr[2020], 1.05 * 1.05 - 1)

    def regime(self, kind):
        return {"all_three": kind == 3, "regime_limited": kind == 2, "single_or_none": kind < 2,
                "positive_regimes": ["bull", "range", "bear"][:kind]}

    def folds(self, n_pos):
        return {y: (0.1 if y - 2019 < n_pos else -0.1) for y in range(2019, 2026)}

    def test_candidate_requires_all_four_gates(self):
        ok = S.label_config(self.folds(5), 0.001, 0.0002, 0.97, self.regime(3))
        self.assertEqual(ok["label"], "CANDIDATE")
        self.assertEqual(S.label_config(self.folds(4), 0.001, 0.0002, 0.97, self.regime(3))["label"], "INCONCLUSIVE")
        self.assertEqual(S.label_config(self.folds(5), 0.001, -0.0001, 0.97, self.regime(3))["label"], "INCONCLUSIVE")
        self.assertEqual(S.label_config(self.folds(5), 0.001, 0.0002, 0.94, self.regime(3))["label"], "INCONCLUSIVE")
        self.assertEqual(S.label_config(self.folds(5), 0.001, 0.0002, 0.97, self.regime(1))["label"], "INCONCLUSIVE")
        self.assertTrue(S.label_config(self.folds(5), 0.001, 0.0002, 0.97, self.regime(2))["label"].startswith("CANDIDATE (regime-limited"))

    def test_null_rules(self):
        self.assertEqual(S.label_config(self.folds(6), -0.0001, -0.001, 0.2, self.regime(3))["label"], "NULL")
        self.assertEqual(S.label_config(self.folds(3), 0.0005, 0.0, 0.9, self.regime(3))["label"], "NULL")
        self.assertEqual(S.label_config(self.folds(4), 0.0005, 0.0, 0.9, self.regime(3))["label"], "INCONCLUSIVE")
        self.assertEqual(S.label_config(self.folds(7), 0.0005, None, None, self.regime(3))["label"], "INCONCLUSIVE")


class TestExposure(unittest.TestCase):
    def test_notional_seconds_and_union_time_per_day(self):
        d = 100
        t0 = d * 86400
        trades = [(t0 + 3600, t0 + 7200, 1000.0), (t0 + 5400, t0 + 9000, 500.0), (t0 + 86400 - 1800, t0 + 86400 + 1800, 200.0)]
        r = S.exposure_per_day(trades, [d, d + 1])
        self.assertAlmostEqual(r[d][0], 1000 * 3600 + 500 * 3600 + 200 * 1800)
        self.assertAlmostEqual(r[d][1], (9000 - 3600) + 1800)        # union of overlapping spans plus the late-night span
        self.assertAlmostEqual(r[d + 1][0], 200 * 1800)


if __name__ == "__main__":
    unittest.main()
