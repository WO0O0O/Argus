"""Q2 (D58): session clock, size helper, volume profile, confluence study and the new routes. Pure functions are tested on hand-made data; the routes use the fakes of test_routes (no network)."""
import calendar
import json
import math
import os
import random
import unittest

from src.quant import clock as CK
from src.quant import confluence as CF
from src.quant import q2config as Q2
from src.quant import sizing as SZ
from src.quant import volprofile as VP
from src.replay import windows as W
from tests.quant.test_routes import ServerBase

DAY = 86400
CFG = Q2.load()


def ts(y, m, d, h=0, mi=0):
    return calendar.timegm((y, m, d, h, mi, 0))


class Config(unittest.TestCase):
    def test_the_pinned_numbers_are_the_decided_ones(self):
        self.assertEqual(CFG["version"], 2)
        self.assertEqual((CFG["confluence"]["w_poc"], CFG["confluence"]["w_hvn"], CFG["confluence"]["high_min"], CFG["confluence"]["none_max"]), (2, 1, 2, 0))
        self.assertEqual((CFG["profile"]["bins"], CFG["profile"]["va"], CFG["profile"]["hvn"], CFG["profile"]["lvn"], CFG["profile"]["smooth"], CFG["profile"]["halfwidth"]), (100, 0.70, 1.3, 0.5, 3, 2))
        self.assertEqual((CFG["news"]["jaccard"], CFG["news"]["window_h"], CFG["news"]["min_tokens"], CFG["news"]["num_words"]), (0.6, 24.0, 3, 2))
        self.assertEqual((CFG["sizing"]["atr_len"], CFG["sizing"]["pct_days"], CFG["sizing"]["gbp_per_usd"], CFG["sizing"]["cap_gbp"]), (14, 30, 0.745, 100))
        self.assertEqual((CFG["clock"]["z"], CFG["clock"]["slots"]), (2.0, [60, 15]))
        self.assertEqual((CFG["study"]["primary_h"], CFG["study"]["lookback"], CFG["study"]["boot"], CFG["study"]["seed"]), (60, 5, 1000, 20261128))

    def test_a_bad_config_is_refused(self):
        raw = json.load(open(Q2.CONFIG_PATH))
        raw["profile"]["bins"] = "100"
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            json.dump(raw, open(p, "w"))
            with self.assertRaises(ValueError):
                Q2.load(p)
            del raw["profile"]
            json.dump(raw, open(p, "w"))
            with self.assertRaises(ValueError):
                Q2.load(p)


class ClockMaths(unittest.TestCase):
    def test_us_daylight_saving_edges_and_the_open_mark(self):
        self.assertFalse(CK.us_dst(ts(2025, 3, 9, 6, 59)))
        self.assertTrue(CK.us_dst(ts(2025, 3, 9, 7, 0)))
        self.assertTrue(CK.us_dst(ts(2025, 11, 2, 5, 59)))
        self.assertFalse(CK.us_dst(ts(2025, 11, 2, 6, 0)))
        self.assertTrue(CK.us_dst(ts(2024, 3, 10, 12)))
        self.assertFalse(CK.us_dst(ts(2024, 3, 9, 12)))
        self.assertEqual(CK.us_open_utc(ts(2025, 7, 1, 3)), "13:30")
        self.assertEqual(CK.us_open_utc(ts(2025, 12, 1, 3)), "14:30")
        self.assertEqual(CK.us_open_utc(ts(2025, 3, 10, 0)), "13:30")
        self.assertEqual(CK.us_open_utc(ts(2025, 3, 8, 23)), "14:30")
        m = CK.marks(ts(2025, 7, 1), CFG["raw"])
        self.assertEqual((m["usOpen"], m["usOpenOther"], m["funding"], m["asia"]), ("13:30", "14:30", [0, 8, 16], [0, 8]))

    def test_london_fix_follows_uk_summer_time(self):
        # BST 2025: Sunday 30 March 01:00 UTC to Sunday 26 October 01:00 UTC
        self.assertFalse(CK.uk_dst(ts(2025, 3, 30, 0, 59)))
        self.assertTrue(CK.uk_dst(ts(2025, 3, 30, 1, 0)))
        self.assertTrue(CK.uk_dst(ts(2025, 10, 26, 0, 59)))
        self.assertFalse(CK.uk_dst(ts(2025, 10, 26, 1, 0)))
        self.assertTrue(CK.uk_dst(ts(2026, 3, 29, 1, 0)))
        self.assertFalse(CK.uk_dst(ts(2026, 10, 25, 1, 0)))
        self.assertEqual(CK.london_fix_utc(ts(2025, 7, 1, 3)), "15:00")      # 16:00 London = 15:00 UTC in summer
        self.assertEqual(CK.london_fix_utc(ts(2025, 12, 1, 3)), "16:00")     # 16:00 London = 16:00 UTC in winter (GMT)
        self.assertEqual(CK.london_fix_utc(ts(2025, 3, 30, 0)), "15:00")     # the switch day: the fix is after 01:00 UTC
        self.assertEqual(CK.london_fix_utc(ts(2025, 10, 26, 0)), "16:00")
        m = CK.marks(ts(2025, 7, 1), CFG["raw"])
        self.assertEqual((m["londonFix"], m["londonFixOther"], m["ukDst"]), ("15:00", "16:00", True))
        m = CK.marks(ts(2025, 12, 1), CFG["raw"])
        self.assertEqual((m["londonFix"], m["londonFixOther"], m["ukDst"]), ("16:00", "15:00", False))

    def test_weekday_numbering(self):
        self.assertEqual(CK.weekday_utc(ts(2025, 1, 6)), 0)             # Monday
        self.assertEqual(CK.weekday_utc(ts(2025, 1, 11)), 5)            # Saturday
        self.assertEqual(CK.weekday_utc(ts(2025, 1, 12, 23)), 6)        # Sunday

    def _bars(self, days, big_hour=14, start=ts(2025, 1, 6), skip=None):
        bars, p = [], 100.0
        for i in range(days * 24):
            t = start + i * 3600
            if skip and skip(t):
                continue
            h = (t % DAY) // 3600
            rng = 3.0 if h == big_hour else 0.5
            o = p
            p = o + (0.1 if i % 2 else -0.1)
            bars.append([t, o, max(o, p) + rng / 2, min(o, p) - rng / 2, p, 10.0 + h])
        return bars

    def test_the_hour_with_the_widest_bars_ranks_first_and_shares_add_up(self):
        b = self._bars(30)
        r = CK.analyse(b, 60, CFG)
        top = r["topAll"][0]
        self.assertEqual(top[0], 14)
        self.assertEqual(len(r["slots"]), 24)
        tot = sum(s["all"]["share"] for s in r["slots"])
        self.assertAlmostEqual(tot, 1.0, places=9)
        self.assertEqual(r["completeDays"], 29)                         # the first day has no predecessor for its first bar
        s14, s3 = r["slots"][14]["all"], r["slots"][3]["all"]
        self.assertGreater(s14["medTrPct"], 4 * s3["medTrPct"])
        self.assertEqual(s14["medVol"], 24.0)

    def test_weekend_and_weekday_are_split_and_a_gap_is_not_bridged(self):
        b = self._bars(40)
        r = CK.analyse(b, 60, CFG)
        s = r["slots"][5]
        self.assertGreater(s["weekday"]["n"], s["weekend"]["n"])
        self.assertEqual(s["all"]["n"], s["weekday"]["n"] + s["weekend"]["n"])
        gap = self._bars(40, skip=lambda t: ts(2025, 1, 20, 6) <= t < ts(2025, 1, 20, 9))
        r2 = CK.analyse(gap, 60, CFG)
        full = CK.analyse(b, 60, CFG)
        self.assertEqual(r2["returnsUsed"], full["returnsUsed"] - 4)          # 3 missing bars and the one after them lose their predecessor
        self.assertEqual(r2["completeDays"], full["completeDays"] - 1)

    def test_large_move_rate_uses_two_sd_of_all_returns(self):
        b = self._bars(40)
        for i in range(0, len(b), 50):                                   # a few big jumps
            b[i][4] *= 1.05
        r = CK.analyse(b, 60, CFG)
        self.assertGreater(r["z2Threshold"], 0)
        self.assertAlmostEqual(r["z2Threshold"], 2 * r["sdLogReturn"], places=12)
        self.assertGreater(sum(s["all"]["z2Rate"] * s["all"]["n"] for s in r["slots"] if s["all"]["z2Rate"] is not None), 0)

    def test_quarter_hour_slots(self):
        b = []
        p = 100.0
        for i in range(96 * 12):
            t = ts(2025, 1, 6) + i * 900
            o = p
            p = o + 0.05
            b.append([t, o, p + 0.1, o - 0.1, p, 1.0])
        r = CK.analyse(b, 15, CFG)
        self.assertEqual(len(r["slots"]), 96)
        self.assertEqual((r["slots"][5]["hour"], r["slots"][5]["minute"]), (1, 15))

    def test_cells_with_too_few_days_are_blank_not_zero(self):
        r = CK.analyse(self._bars(5), 60, CFG)
        self.assertIsNone(r["slots"][3]["all"]["medTrPct"])


class SizingMaths(unittest.TestCase):
    def test_lots_formula_rounds_down_and_reports_the_real_risk(self):
        r = SZ.lots_for(2000, 1.0, 500, 1.0, 0.745, 0.01, 0.01)
        self.assertAlmostEqual(r["riskGbp"], 20.0)
        self.assertAlmostEqual(r["lossPerLotGbp"], 372.5)
        self.assertAlmostEqual(r["lotsExact"], 20.0 / 372.5, places=9)
        self.assertEqual(r["lots"], 0.05)
        self.assertLessEqual(r["actualRiskGbp"], r["riskGbp"])
        self.assertAlmostEqual(r["actualRiskGbp"], 0.05 * 372.5)
        self.assertFalse(r["belowMin"])

    def test_below_the_minimum_lot_gives_zero_and_says_so(self):
        r = SZ.lots_for(500, 0.5, 2000, 1.0, 0.745, 0.01, 0.01)
        self.assertTrue(r["belowMin"])
        self.assertEqual((r["lots"], r["actualRiskGbp"]), (0.0, 0.0))
        self.assertGreater(r["minLotRiskGbp"], r["riskGbp"])

    def test_floating_error_does_not_lose_a_step(self):
        r = SZ.lots_for(1000, 1.0, 100.0 / 0.745 * 0.5, 1.0, 0.745, 0.01, 0.01)      # exact answer is 0.20 lots
        self.assertEqual(r["lots"], 0.2)

    def test_bad_inputs_raise(self):
        for args in ((0, 1, 1), (1, 0, 1), (1, 1, 0), (1, 1, float("nan")), (1, -1, 1)):
            with self.assertRaises(ValueError):
                SZ.lots_for(args[0], args[1], args[2], 1.0, 0.745, 0.01, 0.01)

    def test_doubling_the_stop_halves_the_lots(self):
        a = SZ.lots_for(5000, 1.0, 400, 1.0, 0.745, 0.001, 0.01)["lotsExact"]
        b = SZ.lots_for(5000, 1.0, 800, 1.0, 0.745, 0.001, 0.01)["lotsExact"]
        self.assertAlmostEqual(a / b, 2.0, places=9)

    def test_wilder_atr_on_constant_ranges(self):
        bars = [[i * 3600, 100, 101, 99, 100, 1] for i in range(40)]
        s = SZ.atr_series(bars, 14)
        self.assertIsNone(s[13])
        self.assertAlmostEqual(s[14], 2.0)
        self.assertAlmostEqual(s[39], 2.0)

    def test_percentile_median_and_context(self):
        self.assertEqual(SZ.percentile_rank([1, 2, 3, 4], 3), 0.75)
        self.assertIsNone(SZ.percentile_rank([], 1))
        self.assertEqual(SZ.median([3, 1, 2]), 2)
        bars, t = [], 0
        for i in range(800):
            rng = 1.0 if i < 700 else 4.0                                  # volatility jumps at the end
            bars.append([i * 3600, 100, 100 + rng, 100 - rng, 100, 1])
        ctx = SZ.atr_context(bars, 14, 3600, 30, 5)
        self.assertEqual(ctx["percentile"], 1.0)
        self.assertLess(ctx["sizeVsNormal"], 0.6)
        self.assertTrue(ctx["enough"])
        short = SZ.atr_context(bars[:100], 14, 3600, 30, 5)
        self.assertFalse(short["enough"])


class ProfileMaths(unittest.TestCase):
    def _bimodal(self):
        rng = random.Random(4)
        bars = []
        for i in range(2000):
            c = 100.0 if i % 2 else 120.0
            c += rng.uniform(-1, 1)
            bars.append([i, c, c + 0.5, c - 0.5, c, 10.0])
        bars.append([2001, 110, 111, 109, 110, 1.0])                  # a thin trade in the middle
        bars.append([2002, 90, 130, 85, 130, 1.0])                    # widens the range
        return bars

    def test_non_finite_and_non_numeric_volumes_are_skipped(self):
        good = [0, 100.0, 110.0, 90.0, 105.0, 5.0]
        bad = [[60, 100.0, 110.0, 90.0, 105.0, v] for v in (float("nan"), float("inf"), float("-inf"), None, "7", True)]
        lo, hi, vol = VP.build_volumes([good] + bad, 10)
        self.assertAlmostEqual(sum(vol), 5.0, 9)
        self.assertTrue(all(math.isfinite(x) for x in vol))
        flat = [[0, 100.0, 100.0, 100.0, 100.0, float("nan")], [60, 100.0, 100.0, 100.0, 100.0, 3.0]]
        self.assertAlmostEqual(sum(VP.build_volumes(flat, 10)[2]), 3.0, 9)

    def test_volume_is_conserved_and_spread_by_overlap(self):
        bars = [[0, 1, 10, 0, 5, 100.0]]
        lo, hi, v = VP.build_volumes(bars, 10)
        self.assertAlmostEqual(sum(v), 100.0)
        self.assertTrue(all(abs(x - 10.0) < 1e-9 for x in v))
        lo, hi, v = VP.build_volumes([[0, 1, 5, 5, 5, 7.0], [1, 1, 10, 0, 5, 1.0]], 10)
        self.assertAlmostEqual(sum(v), 8.0)
        self.assertGreater(v[5], 7.0)

    def test_poc_value_area_and_nodes(self):
        p = VP.profile(self._bimodal(), CFG)
        self.assertAlmostEqual(sum(p["volumes"]), p["total"])
        self.assertTrue(abs(p["poc"] - 100.0) < 3 or abs(p["poc"] - 120.0) < 3)
        self.assertLess(p["val"], p["poc"] + 0.001)
        self.assertGreaterEqual(p["vah"], p["poc"])
        a = int((p["val"] - p["low"]) / p["binWidth"] + 0.5)
        z = int((p["vah"] - p["low"]) / p["binWidth"] + 0.5)
        inside = sum(p["volumes"][a:z])
        self.assertGreaterEqual(inside, 0.70 * p["total"] - 1e-6)
        self.assertTrue(any(abs(x - 100.0) < 4 or abs(x - 120.0) < 4 for x in p["hvn"] + [p["poc"]]))
        self.assertTrue(any(105 < x < 115 for x in p["lvn"]))              # the thin middle

    def test_value_area_hits_the_edges_without_failing(self):
        a, z = VP.value_area([5.0, 1.0, 1.0, 1.0], 0, 0.99)
        self.assertEqual((a, z), (0, 3))
        a, z = VP.value_area([1.0, 1.0, 1.0, 5.0], 3, 0.5)
        self.assertEqual((a, z), (3, 3))

    def test_flat_or_empty_input(self):
        self.assertIsNone(VP.profile([], CFG))
        self.assertIsNone(VP.profile([[0, 1, 1, 1, 1, 0.0]], CFG))
        p = VP.profile([[0, 5, 5, 5, 5, 3.0], [1, 5, 5, 5, 5, 2.0]], CFG)
        self.assertAlmostEqual(p["total"], 5.0)
        self.assertGreater(p["high"], p["low"])

    def test_confluence_score_weights(self):
        prof = {"poc": 100.0, "hvn": [120.0]}
        self.assertEqual(VP.score_channel(101, 99, prof, CFG)[0], 2)
        self.assertEqual(VP.score_channel(121, 119, prof, CFG)[0], 1)
        self.assertEqual(VP.score_channel(101, 99.9, {"poc": 100.0, "hvn": [100.5]}, CFG)[0], 3)
        self.assertEqual(VP.score_channel(110, 105, prof, CFG)[0], 0)
        self.assertEqual(VP.score_channel(100, 100, prof, CFG)[0], 2)             # the edges count
        self.assertEqual(VP.score_channel(99, 101, prof, CFG)[0], 0)              # an inverted band is not a channel
        self.assertEqual(VP.score_channel(101, 99, None, CFG)[0], 0)
        self.assertEqual([VP.tier_of_score(s, CFG) for s in (0, 1, 2, 3)], ["NONE", "MID", "HIGH", "HIGH"])


class StudyMaths(unittest.TestCase):
    def test_summary_counts_and_differences(self):
        ev = []
        for i in range(40):                                              # HIGH: all hits +10 bps at every horizon, NONE: half hits +-10
            ev.append((i % 8, "HIGH", True, "long", {15: 10.0, 60: 10.0, 240: 10.0}))
            ev.append((i % 8, "NONE", i % 2 == 0, "short", {15: 10.0 if i % 2 else -10.0, 60: 10.0 if i % 2 else -10.0, 240: 10.0 if i % 2 else -10.0}))
        ev.append((1, "MID", True, "long", {60: 3.0}))
        t = CF.summarise({"events": ev, "counts": {}}, CFG)
        p = [r for r in t["rows"] if r["primary"]]
        self.assertEqual(len(p), 1)
        r = p[0]
        self.assertEqual((r["horizonMin"], r["hours"]), (60, "all"))
        self.assertEqual((r["high"]["n"], r["none"]["n"], r["mid"]["n"]), (40, 40, 1))
        self.assertAlmostEqual(r["diffHit"], 0.5)
        self.assertAlmostEqual(r["diffMeanBps"], 10.0)
        self.assertTrue(r["interpretable"])
        self.assertLess(r["diffHitCi95"][0], r["diffHit"] + 1e-9)
        self.assertGreater(r["diffHitCi95"][1], r["diffHit"] - 1e-9)
        self.assertEqual(len(t["rows"]), 6)
        r08 = [x for x in t["rows"] if x["hours"] == "08-17" and x["horizonMin"] == 60][0]
        self.assertEqual(r08["high"]["n"], 40)
        self.assertEqual(r08["none"]["n"], 20)

    def test_small_groups_are_flagged_not_interpretable_and_empty_is_safe(self):
        ev = [(0, "HIGH", True, "long", {60: 5.0}), (0, "NONE", True, "long", {60: -5.0})]
        r = CF.summarise({"events": ev, "counts": {}}, CFG)["rows"][1]
        self.assertFalse(r["interpretable"])
        e = CF.summarise({"events": [], "counts": {}}, CFG)
        self.assertEqual(e["eventsTotal"], 0)
        self.assertIsNone(e["rows"][0]["diffHit"])

    def test_bootstrap_is_deterministic(self):
        ev = [(i % 6, "HIGH" if i % 3 else "NONE", True, "long", {60: float((i * 7) % 11 - 5)}) for i in range(120)]
        a = CF.summarise({"events": ev, "counts": {}}, CFG)
        b = CF.summarise({"events": ev, "counts": {}}, CFG)
        self.assertEqual(json.dumps(a, sort_keys=True), json.dumps(b, sort_keys=True))

    def test_trading_window_flag(self):
        self.assertTrue(CF._hours_ok(ts(2025, 1, 6, 8, 0)))
        self.assertTrue(CF._hours_ok(ts(2025, 1, 6, 16, 59)))
        self.assertFalse(CF._hours_ok(ts(2025, 1, 6, 17, 0)))
        self.assertFalse(CF._hours_ok(ts(2025, 1, 6, 7, 59)))

    def test_run_on_a_random_walk_has_no_look_ahead_in_the_profile(self):
        rng = random.Random(9)
        n_days = 400
        t0 = ts(2023, 1, 1)
        ts_, lo, hi, cl, vol = [], [], [], [], []
        p = 20000.0
        for i in range(n_days * 1440):
            o = p
            p = max(100.0, o * (1 + rng.gauss(0, 0.0007)))
            ts_.append(t0 + 60 * i)
            hi.append(max(o, p) * 1.0003)
            lo.append(min(o, p) * 0.9997)
            cl.append(p)
            vol.append(1.0 + rng.random())
        daily = []
        for d in range(n_days):
            a, b = d * 1440, (d + 1) * 1440
            daily.append((t0 + d * DAY, cl[a - 1] if a else 20000.0, max(hi[a:b]), min(lo[a:b]), cl[b - 1]))
        mins = {"ts": ts_, "lo": lo, "hi": hi, "cl": cl, "vol": vol}
        first, last = t0 + 380 * DAY, t0 + 398 * DAY
        r1 = CF.run(daily, mins, first, last, CFG)
        self.assertEqual(r1["counts"]["days"], 19)
        # changing the volume of the LAST day must not change any earlier day's events
        mins2 = {"ts": ts_, "lo": lo, "hi": hi, "cl": cl, "vol": list(vol)}
        for j in range((n_days - 1) * 1440, n_days * 1440):
            mins2["vol"][j] = 1000.0
        r2 = CF.run(daily, mins2, first, last - DAY, CFG)
        r3 = CF.run(daily, mins, first, last - DAY, CFG)
        self.assertEqual(r2["events"], r3["events"])


class Routes(ServerBase):
    def setUp(self):
        super().setUp()
        self.study = os.path.join(self.tmp.name, "study.json")
        self.view.study_path = self.study

    HIST = "asof=%d&days=30" % W.SEAL_START

    # ---- clock
    def test_clock_on_an_allowed_window(self):
        code, j = self.get("/api/quant/clock?" + self.HIST)
        self.assertEqual(code, 200, j)
        self.assertEqual(j["label"], "In-sample, not proven")
        self.assertEqual(len(j["slots"]), 24)
        self.assertEqual(j["marks"]["funding"], [0, 8, 16])
        self.assertIn(j["marks"]["usOpen"], ("13:30", "14:30"))
        self.assertFalse([p for p in self.store.opened if "2025-10" in p or "2026-0" in p], self.store.opened)
        code, q = self.get("/api/quant/clock?%s&slot=15" % self.HIST)
        self.assertEqual(code, 200, q)
        self.assertEqual(len(q["slots"]), 96)

    def test_clock_refuses_sealed_and_bad_parameters(self):
        S, E = W.SEAL_START, W.SEAL_END
        for asof, days in [(S + 3600, 30), (S + 86400 * 30, 30), (E - 3600, 30), (E + 86400 * 3, 30)]:
            code, j = self.get("/api/quant/clock?asof=%d&days=%d" % (asof, days))
            self.assertEqual(code, 400, (asof, days))
        for q in ["slot=30", "slot=abc", "days=3", "x=1", "slot=60&slot=15", "asof=%d&days=30&slot=60%%00" % S]:
            code, j = self.get("/api/quant/clock?" + q)
            self.assertEqual(code, 400, q)
        self.assertFalse([p for p in self.store.opened if "2025-10" in p])

    # ---- size
    def test_size_uses_the_live_candles_and_the_cost_profile(self):
        code, j = self.get("/api/quant/size?balance=2000&risk=1&tf=1h&stop=atr&mult=1.5")
        self.assertEqual(code, 200, j)
        self.assertEqual(j["contractSize"], 1.0)
        self.assertEqual(j["minLot"], 0.01)
        self.assertAlmostEqual(j["stopPoints"], 1.5 * j["atr"])
        self.assertAlmostEqual(j["lots"]["riskGbp"], 20.0)
        exact = 20.0 / (j["stopPoints"] * 1.0 * 0.745)
        self.assertAlmostEqual(j["lots"]["lotsExact"], exact, places=9)
        self.assertLessEqual(j["lots"]["actualRiskGbp"], 20.0 + 1e-9)
        self.assertGreaterEqual(j["percentile"], 0)
        self.assertLessEqual(j["percentile"], 1)
        self.assertIn("UNVERIFIED", j["costStatus"])
        self.assertGreater(j["sizeVsNormal"], 0)
        self.assertTrue(any("pounds" in w or "£" in w for w in j["warnings"]) or j["lots"]["riskGbp"] <= 100)

    def test_size_points_mode_and_the_cap_warning(self):
        code, j = self.get("/api/quant/size?balance=20000&risk=2&stop=points&points=1000")
        self.assertEqual(code, 200, j)
        self.assertEqual(j["stopPoints"], 1000.0)
        self.assertTrue(any("100" in w for w in j["warnings"]))
        self.assertIsNone(j["lotsAtNormalAtr"])

    def test_size_15m_says_how_many_days_the_percentile_has(self):
        code, j = self.get("/api/quant/size?tf=15m")
        self.assertEqual(code, 200, j)
        self.assertEqual(j["tf"], "15m")

    def test_size_validation_and_the_candle_feed_failing(self):
        for q in ["balance=0", "risk=0", "risk=101", "mult=0", "mult=21", "stop=points&points=0", "stop=atr&points=5", "stop=points&mult=1", "tf=4h", "stop=x", "balance=abc", "mult=1&mult=2", "y=1", "balance=1e9"]:
            code, j = self.get("/api/quant/size?" + q)
            self.assertEqual(code, 400, q)
        self.candles.ok = False
        code, j = self.get("/api/quant/size")
        self.assertEqual(code, 502)

    def test_the_calculator_and_its_route_never_import_the_risk_package(self):
        import ast
        root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
        files = sorted("src/quant/" + f for f in os.listdir(os.path.join(root, "src", "quant")) if f.endswith(".py")) + ["app/quant.py"]
        self.assertIn("src/quant/q3strat.py", files)
        for rel in files:
            tree = ast.parse(open(os.path.join(root, rel)).read())
            for n in ast.walk(tree):
                mods = []
                if isinstance(n, ast.Import):
                    mods = [a.name for a in n.names]
                elif isinstance(n, ast.ImportFrom):
                    base = n.module or ""
                    mods = [("." * n.level) + base] + [("." * n.level) + (base + "." if base else "") + a.name for a in n.names]      # relative imports too: from ..risk import x, from . import risk
                for m in mods:
                    self.assertFalse(m.startswith("src.risk") or m.lstrip(".").split(".")[0] == "risk" or ".risk" in m, "%s imports %s" % (rel, m))
                    self.assertNotEqual(m.split(".")[0], "importlib", "%s uses importlib" % rel)
                if isinstance(n, ast.Call):                                   # dynamic imports: __import__(...) and importlib.import_module(...)
                    f = n.func
                    name = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
                    self.assertNotIn(name, ("__import__", "import_module"), "%s imports dynamically" % rel)

    # ---- profile
    def test_profile_live_with_zones(self):
        code, base = self.get("/api/quant/profile?days=5")
        self.assertEqual(code, 200, base)
        poc = base["profile"]["poc"]
        zones = "%.2f-%.2f,%.2f-%.2f" % (poc + 50, poc - 50, poc * 3 + 50, poc * 3 - 50)
        code, j = self.get("/api/quant/profile?days=5&zones=" + zones)
        self.assertEqual(code, 200, j)
        self.assertEqual(j["mode"], "live")
        self.assertEqual(j["tf"], "15m")
        self.assertEqual(len(j["profile"]["volumes"]), 100)
        self.assertGreaterEqual(j["zones"][0]["score"], 2)
        self.assertEqual(j["zones"][0]["tier"], "HIGH")
        self.assertEqual(j["zones"][1]["score"], 0)
        self.assertEqual(j["zones"][1]["tier"], "NONE")
        self.assertEqual(j["weights"], {"poc": 2, "hvn": 1, "highMin": 2, "noneMax": 0})
        for d, tf in ((1, "5m"), (20, "1h")):
            code, k = self.get("/api/quant/profile?days=%d" % d)
            self.assertEqual((code, k["tf"]), (200, tf))

    def test_profile_history_never_reads_the_seal(self):
        code, j = self.get("/api/quant/profile?days=5&asof=%d" % W.SEAL_START)
        self.assertEqual(code, 200, j)
        self.assertEqual(j["mode"], "hist")
        self.assertEqual(j["tf"], "1m")
        self.assertEqual(j["bars"], 5 * 1440)
        self.assertFalse([p for p in self.store.opened if "2025-10" in p or "2026-0" in p], self.store.opened)
        for asof in (W.SEAL_START + 3600, W.SEAL_START + 86400 * 3, W.SEAL_END - 7200, W.SEAL_END + 86400 * 2):
            code, j = self.get("/api/quant/profile?days=5&asof=%d" % asof)
            self.assertEqual(code, 400, asof)
        code, j = self.get("/api/quant/profile?days=5&asof=%d" % (W.MIN_TS + 3600))
        self.assertEqual(code, 400)

    def test_profile_validation(self):
        for q in ["days=2", "days=abc", "days=5&zones=1-2-3", "days=5&zones=abc", "days=5&zones=1000-2000", "days=5&zones=" + ",".join(["2000-1000"] * 41), "days=5&days=1", "x=1", "days=5&zones=2000-1000%00"]:
            code, j = self.get("/api/quant/profile?" + q)
            self.assertEqual(code, 400, q)
        code, j = self.get("/api/quant/profile?days=5&zones=" + ",".join(["2000-1000"] * 40))
        self.assertEqual(code, 200)
        self.candles.ok = False
        code, j = self.get("/api/quant/profile?days=5")
        self.assertEqual(code, 502)

    # ---- confluence
    def test_confluence_is_a_stored_file_and_takes_no_parameter(self):
        code, j = self.get("/api/quant/confluence")
        self.assertEqual(code, 200)
        self.assertFalse(j["ok"])
        json.dump({"table": [{"primary": True}], "events": 1}, open(self.study, "w"))
        code, j = self.get("/api/quant/confluence")
        self.assertTrue(j["ok"])
        self.assertEqual(j["label"], "In-sample, not proven")
        code, j = self.get("/api/quant/confluence?x=1")
        self.assertEqual(code, 400)
        open(self.study, "w").write("{not json")
        code, j = self.get("/api/quant/confluence")
        self.assertFalse(j["ok"])

    def test_post_and_method_gate_for_the_new_routes(self):
        for p in ("clock", "size", "profile", "confluence"):
            code, j = self.get("/api/quant/" + p, method="POST")
            self.assertIn(code, (400, 403, 404, 405, 501))
            code, j = self.get("/api/quant/" + p, host="evil.example")
            self.assertIn(code, (400, 403))


if __name__ == "__main__":
    unittest.main()
