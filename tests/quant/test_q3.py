"""Q3 (D59): Markov regime forecast, intraday momentum test, strategy x regime grid and their routes. Pure functions are tested on hand-made or seeded synthetic data; the routes use the fakes of test_routes
(no network, a sealed month holds sentinel prices that must never be read)."""
import calendar
import math
import random
import unittest

from app import quant as aq
from src.quant import clock as CK
from src.quant import markov as MK
from src.quant import momentum as MO
from src.quant import q3config as Q3
from src.quant import q3stats as S
from src.quant import q3strat as ST
from src.quant import regime as RG
from src.replay import windows as W
from tests.quant.test_routes import ServerBase

DAY, HOUR, BAR = 86400, 3600, 900
CFG = Q3.load()
G = CFG["grid"]
IX = dict((s, i) for i, s in enumerate(RG.STATES))


def ts(y, m, d, h=0, mi=0):
    return calendar.timegm((y, m, d, h, mi, 0))


def walk_bars(t0, n, seed, vol=0.0015, base=100.0):
    """n ascending 15-minute bars [t,o,h,l,c,v] of a seeded random walk starting at t0."""
    rng = random.Random(seed)
    p, out = base, []
    for i in range(n):
        o = p
        p = max(1.0, o * (1 + rng.gauss(0, vol)))
        out.append([t0 + i * BAR, o, max(o, p) * (1 + abs(rng.gauss(0, vol / 3))), min(o, p) * (1 - abs(rng.gauss(0, vol / 3))), p, 1.0 + rng.random()])
    return out


def rfn(_t):
    return "RANGE"


class Config(unittest.TestCase):
    def test_the_pinned_numbers_are_the_decided_ones(self):
        self.assertEqual(CFG["version"], 1)
        self.assertEqual((CFG["boot"]["resamples"], CFG["boot"]["seed"], CFG["boot"]["min_n"]), (1000, 20261129, 30))
        f = CFG["forecast"]
        self.assertEqual((f["horizons"], f["path_hours"], f["tv_max"], f["cal_h"], f["min_fit_days"], f["bins"]), ([1, 4, 12, 24], 24, 0.05, 4, 60, 10))
        self.assertEqual((CFG["momentum"]["bar"], CFG["momentum"]["cost_bps"]), (15, 3.0))
        self.assertEqual((G["cost_bps"], G["min_n"], G["clip_r"], G["session"]), (3.0, 30, 0.5, [8, 20]))
        self.assertEqual((G["vwap"]["entry_sigma"], G["vwap"]["stop_atr"], G["vwap"]["atr_len"], G["vwap"]["bars"]), (2.0, 1.5, 14, 16))
        self.assertEqual((G["breakout"]["target_r"], G["breakout"]["min_stop_atr"]), (2.0, 0.5))
        self.assertEqual(ST.MIN_SIGMA_BARS, 8)
        self.assertEqual(CFG["demo_cost_bps_round_trip"], 6.0)
        self.assertEqual(aq.DEMO, {"lookback": 48, "z": 2.0, "atr_len": 14, "stop_atr": 1.5, "max_bars": 32})      # D57a is untouched

    def test_a_bad_config_is_refused(self):
        import json
        import os
        import tempfile
        raw = json.load(open(Q3.CONFIG_PATH))
        raw["grid"]["cost_bps_per_side"] = "3"
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            json.dump(raw, open(p, "w"))
            with self.assertRaises(ValueError):
                Q3.load(p)
            del raw["momentum"]
            json.dump(raw, open(p, "w"))
            with self.assertRaises(ValueError):
                Q3.load(p)


class MatrixPowers(unittest.TestCase):
    P = [[0.8, 0.0, 0.15, 0.05], [0.0, 0.7, 0.2, 0.1], [0.05, 0.03, 0.9, 0.02], [0.1, 0.05, 0.25, 0.6]]

    def test_every_forecast_row_sums_to_one_and_matches_matrix_powers(self):
        paths = MK.forecast_paths(self.P, 2, 24)
        self.assertEqual(len(paths), 25)
        self.assertEqual(paths[0], [0.0, 0.0, 1.0, 0.0])
        for v in paths:
            self.assertAlmostEqual(sum(v), 1.0, 9)
            self.assertTrue(all(x >= 0 for x in v))
        for h in (1, 4, 12, 24):
            M = MK.matpow(self.P, h)
            for row in M:
                self.assertAlmostEqual(sum(row), 1.0, 9)
            for i in range(4):
                v = MK.forecast_paths(self.P, i, h)[h]
                for j in range(4):
                    self.assertAlmostEqual(M[i][j], v[j], 9)
        self.assertEqual(MK.matpow(self.P, 1), self.P)

    def test_a_hand_checked_two_step(self):
        P = [[0.5, 0.5, 0, 0], [0.5, 0.5, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]
        self.assertEqual(MK.forecast_paths(P, 0, 2)[2], [0.5, 0.5, 0.0, 0.0])
        self.assertEqual(MK.forecast_paths(P, 2, 5)[5], [0.0, 0.0, 1.0, 0.0])

    def test_the_long_run_matches_the_stationary_distribution_and_the_start_stops_mattering(self):
        pi = MK.stationary(self.P)
        self.assertAlmostEqual(sum(pi), 1.0, 9)
        long_run = MK.matpow(self.P, 400)
        for row in long_run:
            for j in range(4):
                self.assertAlmostEqual(row[j], pi[j], 6)
        # pi is unchanged by one more step
        nxt = MK.vecmat(pi, self.P)
        for j in range(4):
            self.assertAlmostEqual(nxt[j], pi[j], 8)
        c = MK.convergence(self.P, pi, 0.05, 1000)
        n = c["hours"]
        self.assertTrue(n is not None and n >= 2)
        for s in range(4):                                                      # from every start the distance is within the limit at n, and for the worst start it was not at n - 1
            self.assertLessEqual(MK.tv(MK.forecast_paths(self.P, s, n)[n], pi), 0.05 + 1e-12)
        self.assertGreater(max(MK.tv(MK.forecast_paths(self.P, s, n - 1)[n - 1], pi) for s in range(4)), 0.05)
        self.assertEqual(len(c["curve"]), 73)
        self.assertEqual(c["hours"], max(c["perStart"]))

    def test_identical_rows_forget_the_start_after_one_hour(self):
        row = [0.1, 0.2, 0.3, 0.4]
        P = [row[:] for _ in range(4)]
        pi = MK.stationary(P)
        for j in range(4):
            self.assertAlmostEqual(pi[j], row[j], 9)
        self.assertEqual(MK.convergence(P, pi, 0.05, 100)["hours"], 1)

    def test_a_chain_with_no_single_long_run_has_no_stationary_distribution(self):
        P = [[1, 0, 0, 0], [0, 1, 0, 0], [0, 0, 0.5, 0.5], [0, 0, 0.5, 0.5]]
        self.assertIsNone(MK.stationary(P))

    def test_the_stationary_agrees_with_the_regime_module(self):
        counts = [[80, 0, 15, 5], [0, 70, 20, 10], [5, 3, 90, 2], [10, 5, 25, 60]]
        tr = {"counts": counts, "rowTotals": [sum(r) for r in counts]}
        a = RG.stationary(tr)
        b = MK.stationary(MK.probs_from_counts(counts))
        for i in range(4):
            self.assertAlmostEqual(a[i], b[i], 6)

    def test_an_incomplete_matrix_is_refused(self):
        self.assertIsNone(MK.probs_from_counts([[1, 0, 0, 0], [0, 0, 0, 0], [0, 0, 1, 0], [0, 0, 0, 1]]))


def chain_states(n, seed):
    """n hourly regimes from a seeded Markov chain (with a few unknown hours), times starting at a midnight."""
    rng = random.Random(seed)
    P = MatrixPowers.P
    s, st = 2, []
    for _ in range(n):
        r, acc, nxt = rng.random(), 0.0, 3
        for j in range(4):
            acc += P[s][j]
            if r < acc:
                nxt = j
                break
        s = nxt
        st.append(RG.STATES[s])
    return st


class Calibration(unittest.TestCase):
    T0 = ts(2025, 1, 1)

    def run_preds(self, states, hmin=60):
        times = [self.T0 + i * HOUR for i in range(len(states))]
        return times, list(MK.predictions(times, states, IX, 4, hmin))

    def test_the_forecast_of_an_hour_never_uses_later_data(self):
        n = 24 * 130
        base = chain_states(n, 5)
        times, p0 = self.run_preds(base)
        self.assertGreater(len(p0), 1000)
        cut = 24 * 90 + 7
        alt = base[:cut + 1] + chain_states(n - cut - 1, 99)[::-1]                          # a different future (everything after position `cut`)
        alt = [("TREND_UP" if s == "RANGE" else "RANGE") if i > cut else s for i, s in enumerate(alt)]
        _, p1 = self.run_preds(alt)
        early0 = [(k, p, pi, a) for k, p, pi, a, _o in p0 if k <= cut]
        early1 = [(k, p, pi, a) for k, p, pi, a, _o in p1 if k <= cut]
        self.assertGreater(len(early0), 100)
        self.assertEqual(early0, early1)                                                    # same forecasts, same stationary baseline, same starting regime
        late = [(k, p) for k, p, _pi, _a, _o in p0 if k > cut + 24]
        late1 = [(k, p) for k, p, _pi, _a, _o in p1 if k > cut + 24]
        self.assertNotEqual(late, late1)                                                    # sanity: the changed future really does change later forecasts

    def test_the_fit_is_the_counts_so_far_and_refits_at_midnight(self):
        n = 24 * 100
        st = chain_states(n, 14)
        for i in range(24 * 75, n):                                                          # a completely different second part
            st[i] = "TREND_UP" if i % 2 else "HIGH_VOL"
        times, preds = self.run_preds(st)
        self.assertEqual(preds[0][0], 24 * 60)                                               # the first forecast is exactly min_fit_days after the first transition
        checked = 0
        for k, p, pi, a, out in preds:
            m = (k // 24) * 24                                                               # the latest 00:00 UTC bar at or before the hour
            counts = [[0] * 4 for _ in range(4)]
            for j in range(1, m + 1):                                                        # only transitions that ended at or before that bar
                counts[IX[st[j - 1]]][IX[st[j]]] += 1
            P = MK.probs_from_counts(counts)
            want = MK.matpow(P, 4)[a]
            for j in range(4):
                self.assertAlmostEqual(p[j], want[j], 9)
            checked += 1
        self.assertGreater(checked, 900)

    def test_brier_scores_are_the_hand_computed_ones(self):
        n = 24 * 100
        st = chain_states(n, 11)
        times = [self.T0 + i * HOUR for i in range(n)]
        weeks = S.weeks_between(times[0], times[-1] + HOUR)
        index = dict((w, i) for i, w in enumerate(weeks))
        mults = S.multiplicities(weeks, 100, 1)
        res = MK.calibrate(times, st, IX, 4, 60, 10, index, mults)
        am = ab = 0.0
        k = 0
        for t, p, pi, s0, out in MK.predictions(times, st, IX, 4, 60):
            if out is None:
                continue
            o = [1.0 if j == out else 0.0 for j in range(4)]
            am += sum((p[j] - o[j]) ** 2 for j in range(4))
            ab += sum((pi[j] - o[j]) ** 2 for j in range(4))
            k += 1
        self.assertEqual(res["n"], k)
        self.assertAlmostEqual(res["brierMarkov"], am / k, 9)
        self.assertAlmostEqual(res["brierBaseline"], ab / k, 9)
        self.assertAlmostEqual(res["diff"], (am - ab) / k, 9)
        self.assertLess(res["diff"], 0)                                                     # a genuinely sticky chain beats the long-run mix
        self.assertEqual(sum(b["n"] for b in res["reliability"]), 4 * k)                    # every (hour, regime) pair is in exactly one bin
        self.assertEqual(len(res["reliability"]), 10)
        for b in res["reliability"]:
            if b["n"]:
                self.assertTrue(b["lo"] <= b["meanPred"] <= b["hi"] + 1e-12)
        lo, hi = res["diffCi95"]
        self.assertTrue(lo <= res["diff"] <= hi or abs(res["diff"] - lo) < 0.05)

    def test_a_missing_hour_and_unknown_regimes_are_skipped_not_bridged(self):
        n = 24 * 90
        st = chain_states(n, 3)
        times = [self.T0 + i * HOUR for i in range(n)]
        del times[2000], st[2000]
        for i in range(500, 520):
            st[i] = None
        at = dict((t, i) for i, t in enumerate(times))
        seen_none = 0
        for k, p, pi, a, out in MK.predictions(times, st, IX, 4, 60):
            self.assertIsNotNone(st[k])
            j = at.get(times[k] + 4 * HOUR)
            if out is None:
                seen_none += 1
                self.assertTrue(j is None or st[j] is None)
            else:
                self.assertEqual(IX[st[j]], out)
        self.assertGreater(seen_none, 0)


class Windows(unittest.TestCase):
    def flat_day(self, d, first_off, bump=1.01):
        """One UTC day of 15m bars at 100, except that the hour from first_off rises to 100 x bump (open of its first bar 100, close of its last 100 x bump); the 19:00 hour is flat."""
        out = []
        for i in range(96):
            t = d + i * BAR
            o = c = 100.0
            if first_off <= i * BAR < first_off + 3600:
                k = (i * BAR - first_off) // BAR
                o = 100.0 * bump ** (k / 4.0) if k else 100.0
                c = 100.0 * bump ** ((k + 1) / 4.0)
            out.append([t, o, max(o, c), min(o, c), c, 1.0])
        return out

    def test_the_main_windows_are_fixed_at_utc(self):
        for d in (ts(2025, 1, 15), ts(2025, 7, 9)):
            self.assertEqual(MO.first_start(d, "main"), 8 * 3600)
            bars = self.flat_day(d, 8 * 3600)
            r = MO.days(bars, d, d + DAY, "main")
            self.assertEqual(len(r), 1)
            self.assertAlmostEqual(r[0]["x"], math.log(1.01), 9)
            self.assertAlmostEqual(r[0]["y"], 0.0, 12)

    def test_the_us_first_window_is_dst_aware(self):
        summer, winter = ts(2025, 7, 9), ts(2025, 1, 15)                              # both Wednesdays
        self.assertEqual(MO.first_start(summer, "us"), 13 * 3600 + 1800)
        self.assertEqual(MO.first_start(winter, "us"), 14 * 3600 + 1800)
        for d, off in ((summer, 13 * 3600 + 1800), (winter, 14 * 3600 + 1800)):
            r = MO.days(self.flat_day(d, off), d, d + DAY, "us")
            self.assertEqual(len(r), 1, d)
            self.assertAlmostEqual(r[0]["x"], math.log(1.01), 9)                       # the rise sits exactly in the DST-aware window
        # the same winter data read with the summer window sees nothing
        wrong = MO.days(self.flat_day(winter, 14 * 3600 + 1800), winter, winter + DAY, "main")
        self.assertAlmostEqual(wrong[0]["x"], 0.0, 12)

    def test_the_switch_days_of_2025(self):
        # US clocks went forward on Sunday 2025-03-09 and back on Sunday 2025-11-02; the Friday before and the Monday after each switch
        for y, m, d, want in ((2025, 3, 7, "14:30"), (2025, 3, 10, "13:30"), (2025, 10, 31, "13:30"), (2025, 11, 3, "14:30")):
            t = ts(y, m, d)
            self.assertEqual(CK.us_open_utc(t), want, (y, m, d))
            hh, mm = want.split(":")
            self.assertEqual(MO.first_start(t, "us"), int(hh) * 3600 + int(mm) * 60)
        self.assertIsNone(MO.first_start(ts(2025, 3, 8), "us"))                        # Saturday
        self.assertIsNone(MO.first_start(ts(2025, 3, 9), "us"))                        # Sunday
        self.assertEqual(MO.first_start(ts(2025, 3, 8), "main"), 8 * 3600)             # the main variant uses every day

    def test_incomplete_windows_are_dropped(self):
        d = ts(2025, 7, 9)
        bars = self.flat_day(d, 8 * 3600)
        del bars[34]                                                                    # 08:30 missing
        self.assertEqual(MO.days(bars, d, d + DAY, "main"), [])

    def test_the_timing_rule_uses_the_sign_of_the_first_hour_and_trades_the_last(self):
        d = ts(2025, 7, 9)
        up = self.flat_day(d, 8 * 3600, 1.01)
        down = self.flat_day(d + DAY, 8 * 3600, 0.99)
        warm = walk_bars(d - 2 * DAY, 2 * 96, 1, vol=0.0005)
        # last hour rises 0.5% on the up day and falls 0.5% on the down day, so both trades win
        for bars, d0, f in ((up, d, 1.005), (down, d + DAY, 0.995)):
            for i in range(76, 80):
                k = i - 76
                o = 100.0 * f ** (k / 4.0)
                c = 100.0 * f ** ((k + 1) / 4.0)
                bars[i] = [d0 + i * BAR, o, max(o, c), min(o, c), c, 1.0]
        allb = warm + up + down
        atr = ST.atr_series(allb, 14)
        dys = MO.days(allb, d, d + 2 * DAY, "main")
        self.assertEqual([r["x"] > 0 for r in dys], [True, False])
        tr = MO.timing_trades(allb, atr, dys, rfn, 3.0)
        self.assertEqual([t["side"] for t in tr], [1, -1])
        for t in tr:
            self.assertGreater(t["bps"], 40)                                            # about 50 bps gross less 6 bps costs
            self.assertLess(t["bps"], 50)
            self.assertEqual(t["t"] % DAY, 19 * 3600)
            self.assertEqual(t["exitT"] % DAY, 20 * 3600 - 0)


class RegimeAtEntry(unittest.TestCase):
    """The regime of a Q3 trade is the last hourly bar that had CLOSED at the entry: an entry at 19:00 uses the 18:00 bar (D59), through the REAL app.quant _regime_fn."""

    def test_the_real_regime_fn_uses_the_last_closed_hour(self):
        d = ts(2025, 7, 9)
        at = {d + 17 * HOUR: "RANGE", d + 18 * HOUR: "TREND_UP", d + 19 * HOUR: "HIGH_VOL", d + 9 * HOUR: "TREND_DOWN"}
        fn = aq.QuantView._regime_fn(at)
        self.assertEqual(fn(d + 19 * HOUR), "TREND_UP")                      # exactly 19:00: the 18:00 bar has just closed, the 19:00 bar is forming
        self.assertEqual(fn(d + 19 * HOUR + BAR), "TREND_UP")
        self.assertEqual(fn(d + 20 * HOUR - 1), "TREND_UP")
        self.assertEqual(fn(d + 20 * HOUR), "HIGH_VOL")
        self.assertEqual(fn(d + 10 * HOUR + BAR), "TREND_DOWN")             # 10:15 uses the 09:00 bar
        self.assertEqual(fn(d + 12 * HOUR), "UNKNOWN")

    def test_the_timing_rule_entered_at_1900_carries_the_1800_regime(self):
        d = ts(2025, 7, 9)
        warm = walk_bars(d - 2 * DAY, 2 * 96, 1, vol=0.0005)
        day = Windows().flat_day(d, 8 * 3600, 1.01)
        allb = warm + day
        atr = ST.atr_series(allb, 14)
        dys = MO.days(allb, d, d + DAY, "main")
        at = {d + 18 * HOUR: "TREND_UP", d + 19 * HOUR: "HIGH_VOL"}
        tr = MO.timing_trades(allb, atr, dys, aq.QuantView._regime_fn(at), 3.0)
        self.assertEqual([t["regime"] for t in tr], ["TREND_UP"])
        self.assertEqual(tr[0]["t"], d + 19 * HOUR)
        only_forming = MO.timing_trades(allb, atr, dys, aq.QuantView._regime_fn({d + 19 * HOUR: "HIGH_VOL"}), 3.0)
        self.assertEqual([t["regime"] for t in only_forming], ["UNKNOWN"])      # the forming hour is never used

    def test_with_a_real_classified_regime_map(self):
        n_days = 22
        t0 = ts(2025, 6, 2)
        bars = walk_bars(t0, n_days * 96, 31, vol=0.002)
        hourly = []
        for h0 in range(0, n_days * 24):
            chunk = bars[h0 * 4:(h0 + 1) * 4]
            hourly.append([chunk[0][0], chunk[0][1], max(c[2] for c in chunk), min(c[3] for c in chunk), chunk[-1][4], sum(c[5] for c in chunk)])
        states = RG.classify(hourly, RG.load_config())
        at = dict((b[0], s) for b, s in zip(hourly, states) if s)
        self.assertGreater(len(at), 100)
        atr = ST.atr_series(bars, 14)
        dys = MO.days(bars, t0, t0 + n_days * DAY, "main")
        tr = MO.timing_trades(bars, atr, dys, aq.QuantView._regime_fn(at), 3.0)
        known = 0
        for t in tr:
            want = at.get(t["t"] - HOUR, "UNKNOWN")                            # the 18:00 bar of that day
            self.assertEqual(t["regime"], want)
            known += 1 if want != "UNKNOWN" else 0
        self.assertGreater(known, 3)


class StepBar(unittest.TestCase):
    def test_the_fill_logic_is_the_same_as_the_replay_port(self):
        rng = random.Random(8)
        for _ in range(3000):
            o = rng.uniform(90, 110)
            h = o + rng.uniform(0, 5)
            lo = o - rng.uniform(0, 5)
            c = rng.uniform(lo, h)
            side = rng.choice((1, -1))
            stop = rng.choice((None, rng.uniform(85, 115)))
            tgt = rng.choice((None, rng.uniform(85, 115)))
            self.assertEqual(ST.step_bar(side, stop, tgt, (o, h, lo, c)), aq.step_bar(side, stop, tgt, (o, h, lo, c)))


class Strategies(unittest.TestCase):
    def test_vwap_reversion_hand_example(self):
        d = ts(2025, 7, 9)
        warm = walk_bars(d - DAY, 96, 4, vol=0.001)
        # session: 12 quiet bars, then a sharp drop (a close far below the session VWAP), then a recovery through the VWAP
        sess = []
        for i in range(48):
            t = d + 8 * 3600 + i * BAR
            c = 100.0 + (0.05 if i % 2 else -0.05)
            sess.append([t, 100.0, c + 0.1, c - 0.1, c, 1.0])
        sig = 12
        sess[sig] = [sess[sig][0], 100.0, 100.05, 97.9, 98.0, 1.0]               # close 98.0 is far below the VWAP (about 99.9)
        sess[sig + 1] = [sess[sig + 1][0], 98.1, 98.5, 97.95, 98.3, 1.0]         # next open 98.1: the entry
        for i in range(sig + 2, sig + 6):                                        # rises to the VWAP
            sess[i] = [sess[i][0], 98.3 + 0.5 * (i - sig - 2), 98.9 + 0.5 * (i - sig - 2), 98.2 + 0.5 * (i - sig - 2), 98.8 + 0.5 * (i - sig - 2), 1.0]
        tail = [[d + 8 * 3600 + 48 * BAR + k * BAR, 100.0, 100.1, 99.9, 100.0, 1.0] for k in range(48 - 0)]
        pre = [[0, 100.0, 100.1, 99.9, 100.0, 1.0] for _ in range(32)]              # 00:00 to 08:00
        bars = warm + pre + sess + tail
        for i, b in enumerate(bars):                                              # a continuous series
            b[0] = d - DAY + i * BAR
        # the warm-up day is the previous day (96 bars); the session starts at index 96 + 32 = 08:00 of day d
        self.assertEqual(bars[96 + 32][0], d + 8 * 3600)
        atr = ST.atr_series(bars, 14)
        tr = [x for x in ST.vwap_trades(bars, atr, rfn, G, (8, 20), None) if x["t"] >= d]
        self.assertGreaterEqual(len(tr), 1)
        t = tr[0]
        self.assertEqual(t["side"], 1)
        self.assertEqual(t["t"], d + 8 * 3600 + (sig + 1) * BAR)                  # filled at the open of the bar AFTER the signal
        # independent re-computation of the target and stop
        q = list(range(96 + 32, 96 + 32 + sig + 1))
        cpv = sum((bars[i][2] + bars[i][3] + bars[i][4]) / 3.0 * bars[i][5] for i in q)
        cv = sum(bars[i][5] for i in q)
        vwap = cpv / cv
        entry = bars[96 + 32 + sig + 1][1]
        dist = 1.5 * atr[96 + 32 + sig]
        self.assertEqual(entry, 98.1)
        self.assertEqual(t["reason"], "target")
        self.assertAlmostEqual(t["r"], (vwap - entry - entry * 2 * 3.0 / 1e4) / dist, 9)

    def test_the_vwap_time_stop_is_a_timestamp_so_missing_bars_cannot_stretch_the_hold(self):
        d = ts(2025, 7, 9)
        warm = walk_bars(d - DAY, 96, 4, vol=0.001)
        pre = [[d + i * BAR, 100.0, 100.1, 99.9, 100.0, 1.0] for i in range(32)]
        sess = []
        for i in range(48):
            t = d + 8 * 3600 + i * BAR
            c = 100.0 + (0.05 if i % 2 else -0.05)
            sess.append([t, 100.0, c + 0.1, c - 0.1, c, 1.0])
        sig = 12
        sess[sig] = [sess[sig][0], 100.0, 100.05, 97.9, 98.0, 1.0]
        for i in range(sig + 1, 48):                                              # after the entry: flat at 98.3, never near the target (about 99.9) or the stop
            sess[i] = [sess[i][0], 98.3, 98.4, 98.2, 98.3, 1.0]
        t_entry = sess[sig + 1][0]
        full = warm + pre + sess
        gap = warm + pre + [b for k, b in enumerate(sess) if not (sig + 3 <= k <= sig + 8)]          # six bars missing after the entry
        for bars, label in ((full, "no gap"), (gap, "gap")):
            atr = ST.atr_series(bars, 14)
            tr = [x for x in ST.vwap_trades(bars, atr, rfn, G, (8, 20), None) if x["t"] == t_entry]
            self.assertEqual(len(tr), 1, label)
            self.assertEqual(tr[0]["reason"], "time stop", label)
            self.assertEqual(tr[0]["exitT"], t_entry + 16 * BAR, label)           # 4 hours after the entry bar opened, with or without missing bars

    def test_breakout_hand_example(self):
        d = ts(2025, 7, 9)
        warm = walk_bars(d - DAY, 32, 6, vol=0.0008, base=100.0)[:32]
        bars = [b[:] for b in warm]
        # day d from 00:00 to 08:00: 32 flat bars
        for i in range(32):
            t = d + i * BAR
            bars.append([t, 100.0, 100.2, 99.8, 100.0, 1.0])
        # fix the timeline: the warm-up bars must end right before d 00:00
        for i, b in enumerate(bars):
            b[0] = d - 32 * BAR + i * BAR
        # opening range 08:00-09:00: low 100, high 101
        for k in range(4):
            bars.append([d + 8 * 3600 + k * BAR, 100.5, 101.0 if k == 1 else 100.8, 100.0 if k == 2 else 100.2, 100.5, 1.0])
        bars.append([d + 9 * 3600, 100.6, 101.7, 100.5, 101.5, 1.0])               # close 101.5 above 101: the signal
        bars.append([d + 9 * 3600 + BAR, 101.6, 104.9, 101.5, 104.5, 1.0])         # the entry bar: only the stop can fill here (it would not), the high 104.9 is ignored for the target
        bars.append([d + 9 * 3600 + 2 * BAR, 104.5, 105.0, 104.0, 104.8, 1.0])     # the next bar reaches the 2R target (104.8)
        for k in range(3, 44):
            bars.append([d + 9 * 3600 + k * BAR, 104.5, 104.6, 104.4, 104.5, 1.0])
        atr = ST.atr_series(bars, 14)
        tr = ST.breakout_trades(bars, atr, rfn, G, (8, 20), None)
        self.assertEqual(len(tr), 1)
        t = tr[0]
        self.assertEqual((t["side"], t["reason"]), (1, "target"))
        self.assertEqual(t["t"], d + 9 * 3600 + BAR)
        entry, stop = 101.6, 100.0
        dist = entry - stop
        target = entry + 2 * dist
        self.assertAlmostEqual(t["r"], (target - entry - entry * 2 * 3.0 / 1e4) / dist, 9)

    def test_a_breakout_with_a_tiny_stop_is_skipped(self):
        d = ts(2025, 7, 9)
        bars = []
        for i in range(32 + 96):
            t = d - 96 * BAR + i * BAR
            bars.append([t, 100.0, 103.0, 97.0, 100.0, 1.0])                         # big ATR (about 6)
        for k in range(4):
            bars.append([d + 8 * 3600 + k * BAR, 100.0, 100.3, 99.9, 100.0, 1.0])
        bars.append([d + 9 * 3600, 100.0, 100.4, 100.0, 100.35, 1.0])
        for k in range(1, 40):
            bars.append([d + 9 * 3600 + k * BAR, 100.4, 100.5, 100.3, 100.4, 1.0])
        # restore a continuous timeline
        for i, b in enumerate(bars):
            b[0] = d - 96 * BAR + i * BAR if i < 32 + 96 else b[0]
        atr = ST.atr_series(bars, 14)
        self.assertEqual(ST.breakout_trades(bars, atr, rfn, G, (8, 20), None), [])

    def test_each_strategy_has_no_look_ahead(self):
        n_days = 12
        t0 = ts(2025, 6, 2)
        bars = walk_bars(t0, n_days * 96, 21, vol=0.002)
        T = t0 + 8 * DAY + 13 * 3600 + 1800                                          # a moment in the middle of a session
        rng = random.Random(77)
        pert = [b[:] for b in bars]
        p = bars[[b[0] for b in bars].index(T) - 1][4]
        for b in pert:
            if b[0] >= T:
                o = p
                p = max(1.0, o * (1 + rng.gauss(0, 0.01)))
                b[1], b[4] = o, p
                b[2], b[3] = max(o, p) * 1.003, min(o, p) * 0.997
                b[5] = 1.0 + rng.random() * 5
        trunc = [b[:] for b in bars if b[0] < t0 + 8 * DAY]                          # cut at a midnight
        cut_mid = t0 + 8 * DAY

        def all_trades(bs, start):
            atr = ST.atr_series(bs, 14)
            dm = MO.days(bs, start, bs[-1][0] + BAR, "main")
            du = MO.days(bs, start, bs[-1][0] + BAR, "us")
            demo = aq.demo_trades([b for b in bs if b[0] >= start], {}, 6.0)
            for t in demo:
                t["exitT"] = t["t"] + 8 * HOUR                                        # an upper bound for the exit: the time stop
            return {"demo": demo, "momentum": MO.timing_trades(bs, atr, dm, rfn, 3.0), "us": MO.timing_trades(bs, atr, du, rfn, 3.0),
                    "vwap": ST.vwap_trades(bs, atr, rfn, G, (8, 20), start), "breakout": ST.breakout_trades(bs, atr, rfn, G, (8, 20), start)}
        base = all_trades(bars, t0 + DAY)
        perturbed = all_trades(pert, t0 + DAY)
        cut = all_trades(trunc, t0 + DAY)
        for name in base:
            for other, cutoff in ((perturbed, T), (cut, cut_mid)):
                a = [t for t in base[name] if t["exitT"] <= cutoff]
                b = [t for t in other[name] if t["exitT"] <= cutoff]
                self.assertEqual(a, b, "%s changed when only later bars were changed" % name)
            self.assertGreaterEqual(len([t for t in base[name] if t["exitT"] <= T]), 1 if name != "us" else 0, name)

    def test_every_trade_is_filled_after_its_signal_and_inside_the_session(self):
        bars = walk_bars(ts(2025, 6, 2), 30 * 96, 5, vol=0.002)
        atr = ST.atr_series(bars, 14)
        for name, tr in (("vwap", ST.vwap_trades(bars, atr, rfn, G, (8, 20), None)), ("breakout", ST.breakout_trades(bars, atr, rfn, G, (8, 20), None))):
            self.assertTrue(tr, name)
            for t in tr:
                o = t["t"] % DAY
                self.assertTrue(8 * 3600 + 3 * BAR <= o <= 19 * 3600, (name, o))        # never before 08:45 and never after the 19:00 bar
                self.assertLessEqual(t["exitT"], t["t"] // DAY * DAY + 20 * 3600)       # closed by 20:00 UTC: no overnight, no swap
                self.assertGreater(t["exitT"], t["t"])

    def test_grid_summary_and_the_primary_comparison(self):
        rng = random.Random(3)
        t0 = ts(2025, 1, 6)
        trades = {"vwap": [], "demo": [], "momentum": [], "breakout": []}
        for i in range(400):
            reg = rng.choice(RG.STATES)
            r = rng.gauss(0.3 if reg == "RANGE" else -0.1, 1.0)
            trades["vwap"].append({"t": t0 + i * 6 * HOUR, "r": r, "regime": reg})
        weeks = S.weeks_between(t0, t0 + 400 * 6 * HOUR)
        mults = S.multiplicities(weeks, 200, 5)
        res = ST.summarise(trades, ST.STRATEGIES, weeks, mults, 30)
        self.assertEqual(res["columns"], ["ALL", "TREND_UP", "TREND_DOWN", "RANGE", "HIGH_VOL"])
        v = [r for r in res["rows"] if r["strategy"] == "vwap"][0]["cells"]
        self.assertEqual(v["ALL"]["n"], 400)
        self.assertEqual(sum(v[s]["n"] for s in RG.STATES), 400)
        allr = [t["r"] for t in trades["vwap"]]
        rng_r = [t["r"] for t in trades["vwap"] if t["regime"] == "RANGE"]
        self.assertAlmostEqual(v["ALL"]["meanR"], sum(allr) / len(allr), 12)
        p = res["primary"]
        self.assertAlmostEqual(p["diff"], sum(rng_r) / len(rng_r) - sum(allr) / len(allr), 12)
        self.assertEqual((p["nRange"], p["nAll"]), (len(rng_r), 400))
        self.assertGreater(p["diff"], 0)
        self.assertTrue(p["ci95"][0] < p["diff"] < p["ci95"][1])
        self.assertTrue(v["ALL"]["interpretable"])
        empty = [r for r in res["rows"] if r["strategy"] == "demo"][0]["cells"]["ALL"]
        self.assertEqual((empty["n"], empty["meanR"], empty["interpretable"]), (0, None, False))

    def test_a_cell_under_30_trades_is_not_interpretable(self):
        t0 = ts(2025, 1, 6)
        tr = {"vwap": [{"t": t0 + i * HOUR, "r": 1.0 if i % 2 else -1.0, "regime": "RANGE" if i < 29 else "TREND_UP"} for i in range(40)]}
        weeks = S.weeks_between(t0, t0 + 40 * HOUR)
        res = ST.summarise(tr, ("vwap",), weeks, S.multiplicities(weeks, 100, 1), 30)
        c = res["rows"][0]["cells"]
        self.assertEqual((c["RANGE"]["n"], c["RANGE"]["interpretable"], c["TREND_UP"]["n"], c["TREND_UP"]["interpretable"], c["ALL"]["interpretable"]), (29, False, 11, False, True))
        self.assertFalse(res["primary"]["interpretable"])


class Stats(unittest.TestCase):
    def test_ols_on_an_exact_line_and_with_noise(self):
        pairs = [(x, 2.0 * x + 1.0) for x in range(10)]
        f = S.ols_pairs(pairs)
        self.assertAlmostEqual(f["slope"], 2.0, 12)
        self.assertAlmostEqual(f["intercept"], 1.0, 12)
        self.assertAlmostEqual(f["r2"], 1.0, 12)
        rng = random.Random(1)
        pairs = [(x, 0.5 * x + rng.gauss(0, 1)) for x in [rng.gauss(0, 1) for _ in range(500)]]
        f = S.ols_pairs(pairs)
        self.assertTrue(0.4 < f["slope"] < 0.6)
        self.assertGreater(f["t"], 10)
        self.assertAlmostEqual(f["t"], f["slope"] / f["se"], 12)
        self.assertIsNone(S.ols_pairs([(1, 1), (1, 2), (1, 3)])["slope"])

    def test_the_week_blocks_and_the_intervals_are_reproducible(self):
        self.assertEqual(S.week_of(ts(2025, 1, 6)), S.week_of(ts(2025, 1, 12, 23, 59)))          # Monday to Sunday
        self.assertEqual(S.week_of(ts(2025, 1, 13)), S.week_of(ts(2025, 1, 6)) + 1)
        w = S.weeks_between(ts(2025, 1, 6), ts(2025, 2, 3))
        self.assertEqual(len(w), 4)
        a, b = S.multiplicities(w, 50, 7), S.multiplicities(w, 50, 7)
        self.assertEqual(a, b)
        for m in a:
            self.assertEqual(sum(m), 4)
        idx = dict((x, i) for i, x in enumerate(w))
        rows = [(w[i % 4], float(i % 7)) for i in range(80)]
        lo, hi = S.mean_ci(rows, idx, S.multiplicities(w, 400, 2))
        self.assertTrue(lo < sum(r for _w, r in rows) / 80 < hi)

    def test_momentum_study_finds_a_planted_slope_and_none_in_noise(self):
        rng = random.Random(9)
        t0 = ts(2025, 1, 6)
        planted, noise = [], []
        for i in range(400):
            x = rng.gauss(0, 0.004)
            wk = S.week_of(t0 + i * DAY)
            planted.append({"x": x, "y": 0.4 * x + rng.gauss(0, 0.003), "week": wk})
            noise.append({"x": x, "y": rng.gauss(0, 0.003), "week": wk})
        weeks = S.weeks_between(t0, t0 + 400 * DAY)
        mults = S.multiplicities(weeks, 300, 4)
        a = MO.study(planted, weeks, mults, 30)
        b = MO.study(noise, weeks, mults, 30)
        self.assertTrue(a["slopeCi95"][0] > 0 and 0.3 < a["fit"]["slope"] < 0.5)
        self.assertGreater(a["hit"]["rate"], 0.55)
        self.assertTrue(b["slopeCi95"][0] < 0 < b["slopeCi95"][1])
        self.assertTrue(0.4 < b["hit"]["rate"] < 0.6)


class Routes(ServerBase):
    HIST = "asof=%d&days=30" % W.SEAL_START
    SEALED = [(W.SEAL_START + 3600, 30), (W.SEAL_START + 86400 * 30, 30), (W.SEAL_END - 3600, 30), (W.SEAL_END, 30), (W.SEAL_END + 86400 * 3, 30), (W.SEAL_START + 1, 7)]

    def test_the_sealed_window_is_refused_by_every_q3_route_and_never_opened(self):
        for asof, days in self.SEALED:
            for path in ("forecast", "momentum", "grid"):
                code, j = self.get("/api/quant/%s?asof=%d&days=%d" % (path, asof, days))
                self.assertEqual(code, 400, (path, asof, days, j))
            code, j = self.get("/api/quant/montecarlo?source=momentum&asof=%d&days=%d" % (asof, days))
            self.assertEqual(code, 400, (asof, days, j))
            code, j = self.get("/api/quant/montecarlo?source=grid&strategy=vwap&asof=%d&days=%d" % (asof, days))
            self.assertEqual(code, 400, (asof, days, j))
        code, j = self.get("/api/quant/grid?asof=%d&days=365" % (W.SEAL_START + 86400 * 100))
        self.assertEqual(code, 400)
        code, j = self.get("/api/quant/momentum?asof=%d&days=365" % (W.MIN_TS + 86400 * 100))
        self.assertEqual(code, 400)
        self.assertFalse([p for p in self.store.opened if "2025-10" in p or "2026-09" in p], self.store.opened)

    def test_momentum_and_grid_answer_on_an_allowed_window_without_touching_the_seal(self):
        code, m = self.get("/api/quant/momentum?" + self.HIST)
        self.assertEqual(code, 200, m)
        self.assertEqual(m["label"], "In-sample, not proven")
        self.assertGreater(m["main"]["n"], 20)
        self.assertTrue(m["main"]["primary"])
        self.assertEqual(len(m["main"]["scatter"]), m["main"]["n"])
        self.assertIn("slope", m["main"]["fit"])
        self.assertLessEqual(m["us"]["n"], m["main"]["n"])
        code, g = self.get("/api/quant/grid?" + self.HIST)
        self.assertEqual(code, 200, g)
        self.assertEqual([r["strategy"] for r in g["rows"]], ["demo", "momentum", "vwap", "breakout"])
        self.assertEqual(g["columns"], ["ALL", "TREND_UP", "TREND_DOWN", "RANGE", "HIGH_VOL"])
        self.assertEqual(g["costBpsPerSide"], 3.0)
        self.assertIn("primary", g)
        self.assertEqual(g["rows"][1]["cells"]["ALL"]["n"], m["main"]["timing"]["n"])         # the grid's momentum row is the study's timing rule
        self.assertFalse([p for p in self.store.opened if "2025-10" in p or "2026-09" in p], self.store.opened)

    def test_the_forecast_answers_or_says_the_matrix_is_incomplete(self):
        code, j = self.get("/api/quant/forecast?from=RANGE&" + self.HIST)
        self.assertIn(code, (200, 400), j)
        if code == 400:
            self.assertIn("matrix is incomplete", j["error"])
        else:
            for s in j["states"]:
                for v in j["paths"][s]:
                    self.assertAlmostEqual(sum(v), 1.0, 9)
            self.assertEqual(j["startRegime"], "RANGE")
        self.assertFalse([p for p in self.store.opened if "2025-10" in p or "2026-09" in p], self.store.opened)

    def test_the_montecarlo_runs_on_the_momentum_and_grid_trades(self):
        code, a = self.get("/api/quant/montecarlo?source=momentum&paths=300&" + self.HIST)
        self.assertEqual(code, 200, a)
        self.assertEqual((a["source"], a["strategy"], a["unit"]), ("momentum", "momentum", "R"))
        self.assertEqual(a["sample"]["n"], a["byRegime"]["ALL"]["n"])
        code, b = self.get("/api/quant/montecarlo?source=grid&strategy=vwap&group=ALL&paths=300&" + self.HIST)
        self.assertEqual(code, 200, b)
        self.assertEqual(b["strategy"], "vwap")
        code, c = self.get("/api/quant/grid?" + self.HIST)
        self.assertEqual(b["sample"]["n"], [r for r in c["rows"] if r["strategy"] == "vwap"][0]["cells"]["ALL"]["n"])
        for s in ("demo", "breakout"):
            code, d = self.get("/api/quant/montecarlo?source=grid&strategy=%s&paths=300&%s" % (s, self.HIST))
            self.assertIn(code, (200, 400), d)

    def test_the_route_whitelist_holds(self):
        bad = ["/api/quant/forecast?from=NOPE", "/api/quant/forecast?from=live&from=RANGE", "/api/quant/forecast?x=1", "/api/quant/forecast?days=3",
               "/api/quant/momentum?x=1", "/api/quant/momentum?asof=abc", "/api/quant/momentum?days=366&asof=%d" % W.SEAL_START, "/api/quant/grid?strategy=vwap", "/api/quant/grid?asof=1&asof=2",
               "/api/quant/montecarlo?source=momentum&strategy=vwap", "/api/quant/montecarlo?source=demo&strategy=vwap", "/api/quant/montecarlo?source=grid", "/api/quant/montecarlo?source=grid&strategy=nope",
               "/api/quant/montecarlo?source=grid&strategy=vwap&group=NOPE", "/api/quant/montecarlo?source=other", "/api/quant/montecarlo?source=grid&strategy=vwap&values=1,2,3",
               "/api/quant/montecarlo?source=paste&values=1,2,3&strategy=vwap"]
        for q in bad:
            code, j = self.get(q)
            self.assertEqual(code, 400, (q, j))
        for p in ("forecast", "momentum", "grid"):
            for m in ("POST", "PUT", "DELETE", "PATCH"):
                self.assertIn(self.get("/api/quant/" + p, method=m)[0], (403, 404, 405, 501), (p, m))
            self.assertEqual(self.get("/api/quant/%s?%s" % (p, self.HIST), host="evil.example")[0], 403)
        self.assertEqual(self.get("/api/quant/other")[0], 404)

    def test_the_live_regime_carries_the_next_four_hours_when_the_history_allows(self):
        code, j = self.get("/api/quant/regime?live=1")
        self.assertEqual(code, 200, j)
        self.assertIn("next4h", j)
        if j["next4h"] is not None:
            self.assertAlmostEqual(sum(j["next4h"].values()), 1.0, 9)
            self.assertEqual(set(j["next4h"]), set(RG.STATES))


if __name__ == "__main__":
    unittest.main()
