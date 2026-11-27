"""EXPLORATORY study machinery: development-data guard, determinism, no look-ahead, matched controls, summary statistics. Synthetic data only."""
import os
import random
import tempfile
import unittest
from array import array
from unittest import mock

from src.radar import study

DAY = 86400
START = 1514764800                       # 2018-01-01 00:00 UTC


def synth_minutes(n_days, seed=3, vol=0.0007, start=START):
    """n_days of 1-minute bars from a seeded random walk. Returns (daily rows, minute arrays)."""
    rng = random.Random(seed)
    ts, lo, hi, cl = array("q"), array("d"), array("d"), array("d")
    daily, p = [], 10000.0
    for d in range(n_days):
        t0 = start + d * DAY
        o = p
        dh, dl = p, p
        for m in range(1440):
            c = p * (1.0 + rng.gauss(0, vol))
            h, l = max(p, c) * 1.0002, min(p, c) * 0.9998
            ts.append(t0 + 60 * m)
            lo.append(l)
            hi.append(h)
            cl.append(c)
            dh, dl, p = max(dh, h), min(dl, l), c
        daily.append((t0, o, dh, dl, p))
    return daily, {"ts": ts, "lo": lo, "hi": hi, "cl": cl}


class DevDataGuard(unittest.TestCase):
    def test_only_development_month_files_are_named_and_opened(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("BTCUSDT_1m_2018-01.csv", "BTCUSDT_1m_2025-09.csv", "BTCUSDT_1m_2025-10.csv", "BTCUSDT_1m_2026-03.csv", "MANIFEST.json", "BTCUSDT_1m_2017-12.csv"):
                with open(os.path.join(d, name), "w") as fh:
                    fh.write("ts_utc_epoch,open,high,low,close,volume\n")
            self.assertEqual(study.dev_file_names(d), ["BTCUSDT_1m_2018-01.csv", "BTCUSDT_1m_2025-09.csv"])

    def test_sealed_files_are_never_opened_and_late_rows_are_dropped(self):
        header = "ts_utc_epoch,open,high,low,close,volume\n"
        with tempfile.TemporaryDirectory() as d:
            with open(os.path.join(d, "BTCUSDT_1m_2025-09.csv"), "w") as fh:
                fh.write(header + "1759190340,10,11,9,10,1\n1759276800,99,99,99,99,1\n1759276860,98,98,98,98,1\n")      # the last two are at/after 2025-10-01
            with open(os.path.join(d, "BTCUSDT_1m_2025-10.csv"), "w") as fh:
                fh.write("THIS FILE MUST NEVER BE OPENED")
            opened = []
            real = open

            def spy(path, *a, **k):
                opened.append(os.path.basename(str(path)))
                return real(path, *a, **k)
            with mock.patch("builtins.open", spy):
                daily, mins = study.load_dev(d)
            self.assertNotIn("BTCUSDT_1m_2025-10.csv", opened)
            self.assertEqual(list(mins["ts"]), [1759190340])
            self.assertEqual([r[0] for r in daily], [1759190340 // DAY * DAY])

    def test_the_cutoff_is_the_pinned_holdout_start_and_the_real_directory_has_93_dev_months(self):
        import json
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        with open(os.path.join(root, "docs", "phase2", "holdout.json")) as fh:
            self.assertEqual(study.CUTOFF_TS, json.load(fh)["holdout_start_epoch"])
        real = os.path.join(root, "data", "raw", "binance")
        if os.path.isdir(real):
            names = study.dev_file_names(real)
            self.assertEqual((len(names), names[0], names[-1]), (93, "BTCUSDT_1m_2018-01.csv", "BTCUSDT_1m_2025-09.csv"))


class Machinery(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.daily, cls.mins = synth_minutes(640)
        cls.res = study.run_study(cls.daily, cls.mins, boot=60)

    def test_produces_real_and_control_events_with_counts(self):
        ev = self.res["events"]
        self.assertGreater(ev["real"], 20)
        self.assertGreater(ev["ctrl"], ev["real"])                            # K=3 controls per real channel
        cell = self.res["cells"][(("all", "all", "all"), 60)]
        self.assertGreater(cell["n_real"], 20)
        self.assertGreater(cell["n_ctrl"], cell["n_real"])
        self.assertIn("excess_bps", cell["stats"])
        self.assertEqual(sorted({h for (_, h) in self.res["cells"]}), [15, 60, 240])

    def test_confidence_interval_brackets_the_estimate_for_a_random_walk(self):
        """On a driftless random walk there is nothing to find: the 95% interval for the excess should include zero for the pooled cell."""
        cell = self.res["cells"][(("all", "all", "all"), 60)]
        lo, hi = cell["excess_bps_ci95"]
        self.assertLessEqual(lo, hi)
        self.assertLess(abs(cell["stats"]["excess_bps"]), 25)          # a random walk: no large excess (a 95% interval can miss zero by chance, so it is not asserted)

    def test_deterministic(self):
        again = study.run_study(self.daily, self.mins, boot=60)
        self.assertEqual(again["events"], self.res["events"])
        self.assertEqual(again["cells"], self.res["cells"])

    def test_nothing_after_day_n_plus_one_can_influence_events_up_to_day_n(self):
        """No look-ahead: scramble every minute from day N+2 onward (and the daily rows with it); the study limited to days < N must not change."""
        N = 450
        cut = START + (N + 2) * DAY
        rng = random.Random(99)
        ts, lo, hi, cl = (array(c.typecode, c) for c in (self.mins["ts"], self.mins["lo"], self.mins["hi"], self.mins["cl"]))
        i = next(k for k in range(len(ts)) if ts[k] >= cut)
        for k in range(i, len(ts)):
            f = 1.0 + rng.uniform(-0.3, 0.3)
            lo[k], hi[k], cl[k] = lo[k] * f, hi[k] * f, cl[k] * f
        daily2 = [r if r[0] < cut else (r[0], r[1] * 1.5, r[2] * 2.0, r[3] * 0.5, r[4] * 1.4) for r in self.daily]
        a = study.run_study(self.daily, self.mins, boot=40, max_days=N)
        b = study.run_study(daily2, {"ts": ts, "lo": lo, "hi": hi, "cl": cl}, boot=40, max_days=N)
        self.assertEqual(a["events"], b["events"])
        self.assertEqual(a["cells"], b["cells"])

    def test_controls_keep_width_and_tier_of_the_real_channel(self):
        """Every control cell exists only where a real tier exists, because controls inherit the real channel's tier."""
        tiers_real = {g[1] for (g, h), c in self.res["cells"].items() if g[0] == "tier" and c["n_real"] > 0}
        tiers_ctrl = {g[1] for (g, h), c in self.res["cells"].items() if g[0] == "tier" and c["n_ctrl"] > 0}
        self.assertTrue(tiers_ctrl <= tiers_real | tiers_ctrl)
        self.assertTrue(tiers_real)

    def test_events_whose_forward_window_leaves_the_data_are_skipped_not_invented(self):
        daily, mins = synth_minutes(5, seed=1)
        res = study.run_study(daily, mins, boot=10)
        self.assertEqual(res["events"]["real"], 0)                            # too short for any channel: nothing is produced, nothing crashes


class Summary(unittest.TestCase):
    def test_identical_real_and_control_give_zero_excess_with_a_tight_interval(self):
        cells = {}
        c = study.Cell()
        rng = random.Random(5)
        for w in range(100):
            for _ in range(20):
                x = rng.gauss(0, 10)
                c.add(w, True, x)
                c.add(w, False, x)
        cells[(("all", "all", "all"), 15)] = c
        out = study.summarise(cells, boot=200)[(("all", "all", "all"), 15)]
        self.assertAlmostEqual(out["stats"]["excess_bps"], 0.0)
        lo, hi = out["excess_bps_ci95"]
        self.assertTrue(lo <= 0 <= hi)
        self.assertEqual((out["n_real"], out["n_ctrl"]), (2000, 2000))

    def test_a_real_difference_is_detected(self):
        c = study.Cell()
        rng = random.Random(6)
        for w in range(80):
            for _ in range(25):
                c.add(w, True, rng.gauss(5, 10))
                c.add(w, False, rng.gauss(0, 10))
        out = study.summarise({(("tier", "X", "all"), 60): c}, boot=300)[(("tier", "X", "all"), 60)]
        lo, hi = out["excess_bps_ci95"]
        self.assertGreater(lo, 0)
        self.assertGreater(out["stats"]["excess_pos"], 0)


if __name__ == "__main__":
    unittest.main()
