"""Replay (work order 9, D54, D55): the sealed window is never read, served, computed on or stored; boundary straddles at the endpoint; aggregation; channels as of (no look-ahead);
fill logic, swap, costs and the rule engine on hand-checked fixtures (run through node on app/static/replay.js); whitelists. No network: the fetcher is a fake."""
import calendar
import http.client
import json
import os
import re
import shutil
import subprocess
import tempfile
import threading
import unittest
from unittest import mock

from app import replay as app_replay
from app import server as srv
from src.radar import channels as chn
from src.replay import channels as rch, store as st, windows as W
from tests.app.test_server import FakeStore
from tests.radar.synth import daily_walk

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RUNNER = os.path.join(ROOT, "tests", "replay", "core_runner.js")
NODE = shutil.which("node")
DAY = 86400
NOW = calendar.timegm((2026, 11, 26, 12, 0, 0))
HDR = "ts_utc_epoch,open,high,low,close,volume\n"


def ts(*a):
    return calendar.timegm(a + (0,) * (6 - len(a)))


def write_month(raw_dir, ym, rows):
    with open(os.path.join(raw_dir, "BTCUSDT_1m_%s.csv" % ym), "w") as fh:
        fh.write(HDR)
        for t, p in rows:
            fh.write("%d,%s,%s,%s,%s,1.0\n" % (t, p, p + 1, p - 1, p))


def make_raw(d):
    """Allowed month 2025-09 (the last 3 hours of the month, plus 2025-08 whole last day) and SENTINEL rows in the sealed months 2025-10 and 2026-09, plus 2025-12."""
    os.makedirs(d, exist_ok=True)
    write_month(d, "2025-08", [(ts(2025, 8, 31) + 60 * i, 100.0 + (i % 7)) for i in range(1440)])
    write_month(d, "2025-09", [(ts(2025, 9, 30, 21) + 60 * i, 200.0 + i) for i in range(180)])
    write_month(d, "2025-10", [(W.SEAL_START + 60 * i, 999999.0) for i in range(120)])
    write_month(d, "2025-12", [(ts(2025, 12, 5) + 60 * i, 888888.0) for i in range(120)])
    write_month(d, "2026-09", [(W.SEAL_END - 7200 + 60 * i, 777777.0) for i in range(120)])


def klines(rows):
    return json.dumps([[t * 1000, str(p), str(p + 1), str(p - 1), str(p), "2.0", 0, "0", 1, "0", "0", "0"] for t, p in rows]).encode()


class Fetch:
    """Fake Binance. Returns 1m rows for the requested window PLUS poisoned rows (one inside the sealed window, one outside the requested day) that the store must drop."""
    def __init__(self):
        self.urls = []

    def __call__(self, url):
        self.urls.append(url)
        q = dict(x.split("=") for x in url.split("?")[1].split("&"))
        a, b = int(q["startTime"]) // 1000, (int(q["endTime"]) + 1) // 1000
        rows = [(t, 50000.0 + (t - a) / 60.0) for t in range(a, min(b, a + 1000 * 60), 60)]
        rows += [(W.SEAL_END - 60, 1.0), (b + 3600, 2.0)]
        return klines(rows)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raw = os.path.join(self.tmp.name, "raw")
        make_raw(self.raw)
        self.fetch = Fetch()
        self.store = st.ReplayStore(raw_dir=self.raw, cache_dir=os.path.join(self.tmp.name, "cache"), fetcher=self.fetch, now=lambda: NOW)

    def tearDown(self):
        self.tmp.cleanup()


class Windows(unittest.TestCase):
    def test_constants_and_boundaries(self):
        self.assertEqual(W.SEAL_START, ts(2025, 10, 1))
        self.assertEqual(W.SEAL_END, ts(2026, 10, 1))
        self.assertEqual(W.MIN_TS, ts(2024, 10, 1))
        self.assertFalse(W.overlaps_sealed(W.SEAL_START - 3600, W.SEAL_START))        # ends exactly at the seal start: allowed
        self.assertTrue(W.overlaps_sealed(W.SEAL_START - 3600, W.SEAL_START + 1))
        self.assertTrue(W.overlaps_sealed(W.SEAL_END - 1, W.SEAL_END + 3600))
        self.assertFalse(W.overlaps_sealed(W.SEAL_END, W.SEAL_END + 3600))
        self.assertTrue(W.overlaps_sealed(W.MIN_TS, W.SEAL_END + 60))                  # spanning the whole sealed year

    def test_check_range(self):
        self.assertEqual(W.check_range(W.SEAL_START - 3600, W.SEAL_START, "1m", NOW), (W.SEAL_START - 3600, W.SEAL_START, False))
        self.assertEqual(W.check_range(W.SEAL_END, W.SEAL_END + 3600, "1m", NOW)[2], False)
        s, e, clamped = W.check_range(NOW - 3600, NOW + 99999, "1m", NOW)
        self.assertEqual((e, clamped), (NOW, True))
        for a, b, tf in [(W.SEAL_START - 60, W.SEAL_START + 60, "1m"), (W.SEAL_END - 60, W.SEAL_END + 60, "1m"), (W.SEAL_START + 5, W.SEAL_START + 600, "1m"),
                         (W.SEAL_START - 600, W.SEAL_END + 600, "1h"), (W.MIN_TS - 60, W.MIN_TS + 600, "1m"), (W.MIN_TS + 100, W.MIN_TS + 50, "1m"), (NOW + 10, NOW + 100, "1m"),
                         (W.MIN_TS, W.MIN_TS + 1501 * 60, "1m"), (W.MIN_TS, W.MIN_TS + 71 * DAY, "1d"), (W.MIN_TS, W.MIN_TS + 71 * DAY, "4h"), (W.MIN_TS, W.MIN_TS + 600, "2m")]:
            with self.assertRaises(W.RangeError, msg=(a, b, tf)):
                W.check_range(a, b, tf, NOW)

    def test_check_asof(self):
        for ok in (W.MIN_TS, W.SEAL_START, W.SEAL_END, NOW):
            self.assertEqual(W.check_asof(ok, NOW), ok)
        for bad in (W.SEAL_START + 1, W.SEAL_END - 1, W.MIN_TS - 1, NOW + 1, "5", True):
            with self.assertRaises(W.RangeError, msg=bad):
                W.check_asof(bad, NOW)


class Store(Base):
    def test_sealed_month_files_are_never_opened_and_no_sealed_row_is_returned(self):
        rows = self.store.minutes(ts(2025, 9, 30, 22), W.SEAL_START)
        self.assertEqual(len(rows), 120)
        self.assertTrue(all(r[0] < W.SEAL_START for r in rows))
        self.store.dailies_before(NOW)
        self.store.bars(W.MIN_TS, ts(2025, 9, 1), "1d")
        names = [os.path.basename(p) for p in self.store.opened]
        for bad in ("2025-10", "2025-11", "2025-12", "2026-01", "2026-05", "2026-09"):
            self.assertFalse([n for n in names if bad in n], (bad, names))
        self.assertTrue(any("2025-09" in n for n in names))

    def test_straddling_and_sealed_ranges_are_refused_by_the_store_itself(self):
        for a, b in [(W.SEAL_START - 60, W.SEAL_START + 60), (W.SEAL_END - 60, W.SEAL_END + 60), (W.SEAL_START, W.SEAL_END)]:
            with self.assertRaises(W.RangeError):
                self.store.minutes(a, b)

    def test_poisoned_rows_in_a_month_file_are_dropped(self):
        write_month(self.raw, "2025-09", [(ts(2025, 9, 30, 23, 50), 5.0), (W.SEAL_START, 666.0), (W.SEAL_START + 60, 666.0)])
        s2 = st.ReplayStore(raw_dir=self.raw, cache_dir=os.path.join(self.tmp.name, "c2"), fetcher=self.fetch, now=lambda: NOW)
        self.assertEqual([r[0] for r in s2.minutes(ts(2025, 9, 30, 23), W.SEAL_START)], [ts(2025, 9, 30, 23, 50)])
        self.assertEqual(s2._load_month(2025, 9)[-1][0], ts(2025, 9, 30, 23, 50))

    def test_fetched_days_never_start_before_the_floor_and_drop_poison(self):
        a = W.SEAL_END + 3 * DAY
        rows = self.store.minutes(a, a + 3600)
        self.assertEqual(len(rows), 60)
        self.assertTrue(self.fetch.urls)
        for u in self.fetch.urls:
            q = dict(x.split("=") for x in u.split("?")[1].split("&"))
            self.assertGreaterEqual(int(q["startTime"]) // 1000, W.SEAL_END)
            self.assertTrue(u.startswith("https://api.binance.com/api/v3/klines?"))
        self.assertTrue(all(r[0] >= W.SEAL_END for r in self.store.minutes(W.SEAL_END, W.SEAL_END + 3600)))
        self.assertNotIn(1.0, [r[1] for r in self.store.minutes(W.SEAL_END, W.SEAL_END + 3600)])     # the poisoned row at SEAL_END - 60 was dropped

    def test_complete_days_are_cached_on_disk_and_not_refetched_and_the_forming_day_is_not(self):
        a = W.SEAL_END + 2 * DAY
        self.store.minutes(a, a + 600)
        n = len(self.fetch.urls)
        self.assertTrue(os.path.isfile(self.store.day_path(a)))
        s2 = st.ReplayStore(raw_dir=self.raw, cache_dir=self.store.cache_dir, fetcher=self.fetch, now=lambda: NOW)
        self.assertEqual(len(s2.minutes(a, a + 600)), 10)
        self.assertEqual(len(self.fetch.urls), n)
        today = NOW // DAY * DAY
        self.store.minutes(today, today + 600)
        self.assertFalse(os.path.isfile(self.store.day_path(today)))

    def test_a_short_day_is_never_cached_permanently(self):
        class Short(Fetch):
            def __call__(self, url):
                rows = json.loads(Fetch.__call__(self, url).decode())
                return json.dumps(rows[:300] if len(self.urls) == 1 else []).encode()       # the feed dies after one short page
        s2 = st.ReplayStore(raw_dir=self.raw, cache_dir=os.path.join(self.tmp.name, "c3"), fetcher=Short(), now=lambda: NOW)
        a = W.SEAL_END + 4 * DAY
        s2.minutes(a, a + 600)
        self.assertFalse(os.path.isfile(s2.day_path(a)))

    def test_every_allowed_span_fits_the_fetch_budget(self):
        for tf in W.TF_SECONDS:
            days_touched = W.max_span_bars(tf) * W.TF_SECONDS[tf] // DAY + 2
            self.assertLessEqual(days_touched, st.MAX_FETCH_DAYS, tf)

    def test_fetch_guard_refuses_a_day_before_the_floor(self):
        for d in (W.SEAL_END - DAY, W.SEAL_START, W.SEAL_START + 5 * DAY):
            with self.assertRaises(W.RangeError):
                self.store._fetch_day(d)
        self.assertEqual(self.fetch.urls, [])

    def test_a_day_that_a_local_file_covers_is_not_fetched(self):
        # no local file after the seal in this fixture, so everything >= SEAL_END is fetched; check the local path is used before the seal
        self.store.minutes(ts(2025, 8, 31), ts(2025, 8, 31, 1))
        self.assertEqual(self.fetch.urls, [])

    def test_aggregation(self):
        rows = [[ts(2025, 1, 1) + 60 * i, 10.0 + i, 20.0 + i, 5.0 + i, 11.0 + i, 2.0] for i in range(12)]
        b5 = st.aggregate(rows, "5m")
        self.assertEqual(len(b5), 3)
        self.assertEqual(b5[0], [ts(2025, 1, 1), 10.0, 24.0, 5.0, 15.0, 10.0])        # open of the first, high max, low min, close of the last, volume sum
        self.assertEqual(b5[1][0], ts(2025, 1, 1) + 300)
        self.assertEqual(len(st.aggregate(rows, "5m", end=ts(2025, 1, 1) + 600)), 2)    # the bar that has not closed by `end` is dropped
        self.assertEqual(len(st.aggregate(rows, "5m", end=ts(2025, 1, 1) + 599)), 1)
        self.assertEqual(len(st.aggregate(rows, "1m")), 12)
        d = st.aggregate([[ts(2025, 1, 1) + 3600 * i, 1.0, 2.0 + i, 0.5, 1.5, 1.0] for i in range(30)], "1d")
        self.assertEqual((d[0][0], d[1][0], d[0][2]), (ts(2025, 1, 1), ts(2025, 1, 2), 25.0))
        self.assertEqual(st.aggregate([[ts(2025, 1, 1, 3), 1.0, 2.0, 0.5, 1.5, 1.0]], "4h")[0][0], ts(2025, 1, 1, 0))

    def test_bars_returns_only_closed_bars_within_the_range(self):
        bars = self.store.bars(ts(2025, 8, 31), ts(2025, 8, 31, 2, 30), "1h")
        self.assertEqual([b[0] for b in bars], [ts(2025, 8, 31), ts(2025, 8, 31, 1)])
        m = self.store.bars(ts(2025, 8, 31), ts(2025, 8, 31, 0, 7), "5m")
        self.assertEqual(len(m), 1)

    def test_daily_derivation_matches_the_minutes(self):
        d = self.store.month_daily(2025, 8)
        self.assertEqual(len(d), 1)
        mins = self.store.minutes(ts(2025, 8, 31), ts(2025, 9, 1))
        self.assertEqual(d[0], (ts(2025, 8, 31), mins[0][1], max(r[2] for r in mins), min(r[3] for r in mins), mins[-1][4]))
        self.assertEqual(self.store.month_daily(2025, 10), [])                      # a sealed month is empty by construction
        self.assertEqual(self.store.month_daily(2026, 9), [])
        self.assertTrue(all(r[0] < W.SEAL_START for r in self.store.dailies_before(NOW)))


class Channels(Base):
    def test_no_look_ahead_channel_at_asof_equals_channel_on_truncated_data(self):
        rows = daily_walk(900)
        asof = rows[700][0]
        full = rch.compute(rows, asof)
        trunc = rch.compute([r for r in rows if r[0] + DAY <= asof], asof)
        self.assertGreater(len(full["channels"]), 0)
        self.assertEqual(full, trunc)
        # stronger: the raw channel state (no filtering inside compute) of a truncated series equals the state of the full series at asof
        closed = [r for r in rows if r[0] + DAY <= asof]
        a = chn.channels_at(chn.analyse_all(closed), asof)
        b = chn.channels_at(chn.analyse_all(rows), asof)
        self.assertEqual(a, b)
        self.assertEqual(full["dailyThrough"], closed[-1][0])

    def test_future_rows_cannot_change_the_answer(self):
        rows = daily_walk(900)
        asof = rows[600][0]
        poisoned = [r for r in rows if r[0] + DAY <= asof] + [(r[0], 1e9, 1e9, 1e-3, 1e9) for r in rows if r[0] + DAY > asof]
        self.assertEqual(rch.compute(rows, asof), rch.compute(poisoned, asof))

    def test_after_the_sealed_year_channels_are_disabled_and_no_daily_is_read(self):
        class Boom:
            def dailies_before(self, a):
                raise AssertionError("must not read daily data for an asof after the seal")
        r = rch.ChannelsAsOf(Boom()).get(W.SEAL_END + DAY)
        self.assertTrue(r["disabled"])
        self.assertEqual(r["channels"], [])
        self.assertIn("D54", r["reason"])
        r2 = rch.ChannelsAsOf(Boom()).get(W.SEAL_END)
        self.assertTrue(r2["disabled"])

    def test_asof_inside_the_seal_raises(self):
        for a in (W.SEAL_START + 1, W.SEAL_END - 1, W.SEAL_START + 100 * DAY):
            with self.assertRaises(W.RangeError):
                rch.ChannelsAsOf(self.store).get(a)

    def test_asof_at_the_seal_start_uses_only_dailies_before_it(self):
        seen = []

        class Spy:
            def dailies_before(self, a):
                seen.append(a)
                return [r for r in daily_walk(60, start=W.SEAL_START - 60 * DAY)]
        out = rch.ChannelsAsOf(Spy()).get(W.SEAL_START)
        self.assertEqual(seen, [W.SEAL_START])
        self.assertLessEqual(out["dailyThrough"], W.SEAL_START - DAY)


class Endpoint(Base):
    def setUp(self):
        super().setUp()
        res = os.path.join(self.tmp.name, "r.jsonl")
        open(res, "w").close()
        view = app_replay.ReplayView(store=self.store, now=lambda: NOW)
        self.server = srv.AppServer(0, FakeStore(res, os.path.join(self.tmp.name, "a.json")), replay=view)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def get(self, path, method="GET"):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            c.putheader("Host", "127.0.0.1:%d" % self.port)
            c.putheader("Content-Length", "0")
            c.endheaders()
            r = c.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw.decode() or "null")
            except ValueError:
                return r.status, raw
        finally:
            c.close()

    def cq(self, a, b, tf="1m"):
        return self.get("/api/replay/candles?start=%d&end=%d&tf=%s" % (a, b, tf))

    def test_boundary_straddles_on_candles_are_400_and_edges_are_ok(self):
        S, E = W.SEAL_START, W.SEAL_END
        for a, b in [(S - 60, S + 60), (E - 60, E + 60), (S + 30, S + 90), (E - 90, E - 30), (S - 3600, E + 3600), (S, E), (S - 1, S + 1), (E - 1, E + 1)]:
            code, j = self.cq(a, b)
            self.assertEqual(code, 400, (a, b))
            self.assertIn("sealed", j["error"])
        code, j = self.cq(S - 3600, S)                                  # ends exactly at the seal start
        self.assertEqual(code, 200)
        self.assertTrue(all(c[0] + 60 <= S for c in j["candles"]))
        self.assertFalse(j["clipped"])
        code, j = self.cq(E, E + 3600)                                  # starts exactly at the seal end
        self.assertEqual(code, 200)
        self.assertTrue(all(c[0] >= E for c in j["candles"]))

    def test_candles_do_not_leak_sentinel_rows(self):
        code, j = self.cq(ts(2025, 9, 30, 21), W.SEAL_START)
        self.assertEqual(code, 200)
        self.assertEqual(len(j["candles"]), 180)
        self.assertNotIn(999999.0, [c[1] for c in j["candles"]])
        code, j = self.cq(ts(2025, 9, 30, 21), W.SEAL_START, "1h")
        self.assertEqual([c[0] for c in j["candles"]], [ts(2025, 9, 30, 21), ts(2025, 9, 30, 22), ts(2025, 9, 30, 23)])

    def test_channels_endpoint_refuses_the_sealed_window_and_disables_after_it(self):
        S, E = W.SEAL_START, W.SEAL_END
        for a in (S + 1, S + 3600, E - 1, (S + E) // 2):
            code, j = self.get("/api/replay/channels?asof=%d" % a)
            self.assertEqual(code, 400, a)
            self.assertIn("sealed", j["error"])
        code, j = self.get("/api/replay/channels?asof=%d" % S)
        self.assertEqual((code, j["disabled"]), (200, False))
        code, j = self.get("/api/replay/channels?asof=%d" % E)
        self.assertEqual((code, j["disabled"]), (200, True))
        code, j = self.get("/api/replay/channels?asof=%d" % (NOW - 3600))
        self.assertTrue(j["disabled"])
        self.assertEqual(self.fetch.urls, [])                                # a channels request after the seal fetched nothing

    def test_channels_at_the_seal_start_with_real_dailies_run_dailies_before_and_compute(self):
        import random
        rng = random.Random(5)
        p = 50000.0
        for mo, days in ((6, 30), (7, 31)):
            rows = []
            for d in range(days):
                for hh in range(24):
                    p *= 1 + rng.gauss(0, 0.004)
                    rows.append((ts(2025, mo, 1 + d, hh), p))
            write_month(self.raw, "2025-%02d" % mo, rows)
        code, j = self.get("/api/replay/channels?asof=%d" % W.SEAL_START)
        self.assertEqual(code, 200)
        self.assertFalse(j["disabled"])
        self.assertEqual(j["dailyThrough"], ts(2025, 9, 30))
        self.assertGreaterEqual(j["nDaily"], 60)
        self.assertIsNotNone(j["context"])
        self.assertTrue(any("2025-09" in os.path.basename(x) for x in self.store.opened))
        self.assertFalse([x for x in self.store.opened if any(m in os.path.basename(x) for m in ("2025-10", "2025-12", "2026-09"))])

    def test_future_and_too_early(self):
        self.assertEqual(self.get("/api/replay/channels?asof=%d" % (NOW + 5))[0], 400)
        self.assertEqual(self.get("/api/replay/channels?asof=%d" % (W.MIN_TS - 5))[0], 400)
        self.assertEqual(self.cq(W.MIN_TS - 60, W.MIN_TS + 60)[0], 400)
        self.assertEqual(self.cq(NOW + 60, NOW + 600)[0], 400)

    def test_end_in_the_future_is_clamped_with_a_visible_flag(self):
        code, j = self.cq(NOW - 600, NOW + 5000)
        self.assertEqual(code, 200)
        self.assertTrue(j["clipped"])
        self.assertLessEqual(j["end"], NOW)

    def test_param_whitelists(self):
        base = "/api/replay/candles?start=%d&end=%d&tf=1m" % (W.MIN_TS, W.MIN_TS + 600)
        bad = [base + "&x=1", "/api/replay/candles?start=1&tf=1m", "/api/replay/candles", "/api/replay/candles?start=a&end=b&tf=1m", "/api/replay/candles?start=%d&end=%d&tf=2m" % (W.MIN_TS, W.MIN_TS + 600),
               "/api/replay/candles?start=%d&start=%d&end=%d&tf=1m" % (W.MIN_TS, W.MIN_TS, W.MIN_TS + 600), "/api/replay/candles?start=%d&end=%d&tf=1M" % (W.MIN_TS, W.MIN_TS + 600),
               "/api/replay/candles?start=1.5&end=%d&tf=1m" % (W.MIN_TS + 600), "/api/replay/candles?start=%d&end=%d&tf=1m" % (W.MIN_TS, W.MIN_TS + 1501 * 60),
               "/api/replay/channels", "/api/replay/channels?asof=abc", "/api/replay/channels?asof=%d&x=1" % W.MIN_TS, "/api/replay/channels?asof=1&asof=2", "/api/replay/info?x=1"]
        for p in bad:
            self.assertEqual(self.get(p)[0], 400, p)
        self.assertEqual(self.get("/api/replay/info")[0], 200)
        for p in ("/api/replay/candles", "/api/replay/channels", "/api/replay/info"):
            self.assertNotEqual(self.get(p, method="POST")[0], 200)

    def test_info_carries_costs_from_the_v2_file_and_the_windows(self):
        code, j = self.get("/api/replay/info")
        self.assertEqual(code, 200)
        self.assertEqual((j["sealedStart"], j["sealedEnd"], j["minTs"]), (W.SEAL_START, W.SEAL_END, W.MIN_TS))
        self.assertEqual(j["cost"]["swapLongAnnualPct"], -20.0)
        self.assertEqual(j["cost"]["swapShortAnnualPct"], 0.0)
        self.assertEqual(j["cost"]["tripleSwapDay"], "FRIDAY")
        self.assertEqual(j["cost"]["roundTripBps"], 3.0)
        self.assertEqual(j["gbpPerUsd"], 0.76)
        self.assertEqual((j["maxBars"]["1d"], j["maxBars"]["4h"]), (70, 420))

    def test_incomplete_cost_profile_gives_cost_none(self):
        full = json.load(open(os.path.join(ROOT, "config", "cost_profiles_vantage_v2.json")))
        for drop in ("round_trip_bps", "swap_long_annual_pct", "swap_short_annual_pct"):
            for bad in (None, "x", True):
                d = json.loads(json.dumps(full))
                if bad is None and False:
                    pass
                d["profiles"]["vantage_btcusd_v2"][drop] = bad
                path = os.path.join(self.tmp.name, "cost_bad.json")
                with open(path, "w") as fh:
                    json.dump(d, fh)
                self.assertIsNone(app_replay.ReplayView(store=self.store, now=lambda: NOW, cost_path=path).info()["cost"], (drop, bad))
            del d["profiles"]["vantage_btcusd_v2"][drop]
            with open(path, "w") as fh:
                json.dump(d, fh)
            self.assertIsNone(app_replay.ReplayView(store=self.store, now=lambda: NOW, cost_path=path).info()["cost"], drop)
        self.assertIsNone(app_replay.ReplayView(store=self.store, now=lambda: NOW, cost_path=os.path.join(self.tmp.name, "missing.json")).info()["cost"])
        self.assertIsNotNone(app_replay.ReplayView(store=self.store, now=lambda: NOW).info()["cost"])

    def test_the_replay_script_is_served_and_the_page_loads_it(self):
        code, raw = self.get("/replay.js")
        self.assertEqual(code, 200)
        self.assertIn(b"TradeReplayCore", raw)


@unittest.skipUnless(NODE, "node is not installed")
class Core(unittest.TestCase):
    PROF = {"swapLongAnnualPct": -20.0, "swapShortAnnualPct": 0.0, "roundTripBps": 3.0, "swapHourUtc": 22}
    ZERO = {"swapLongAnnualPct": 0.0, "swapShortAnnualPct": 0.0, "roundTripBps": 0.0, "swapHourUtc": 22}

    def call(self, fn, *args):
        r = subprocess.run([NODE, RUNNER], input=json.dumps({"fn": fn, "args": list(args)}), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def rule(self, **kw):
        r = subprocess.run([NODE, RUNNER], input=json.dumps({"rule": kw}), capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_fills_stop_first_and_gaps(self):
        L = {"side": 1, "stop": 100, "target": 110}
        self.assertEqual(self.call("stepBar", L, {"o": 105, "h": 112, "l": 99}), {"price": 100, "reason": "stop"})          # both reachable: the stop first
        self.assertEqual(self.call("stepBar", L, {"o": 98, "h": 112, "l": 97}), {"price": 98, "reason": "stop-gap"})        # opens beyond the stop: filled at the open
        self.assertEqual(self.call("stepBar", L, {"o": 111, "h": 115, "l": 109}), {"price": 111, "reason": "target-gap"})
        self.assertEqual(self.call("stepBar", L, {"o": 105, "h": 112, "l": 101}), {"price": 110, "reason": "target"})
        self.assertIsNone(self.call("stepBar", L, {"o": 105, "h": 109, "l": 101}))
        self.assertIsNone(self.call("stepBar", {"side": 1, "stop": None, "target": None}, {"o": 1, "h": 1e9, "l": 0}))
        S = {"side": -1, "stop": 110, "target": 100}
        self.assertEqual(self.call("stepBar", S, {"o": 105, "h": 111, "l": 99}), {"price": 110, "reason": "stop"})
        self.assertEqual(self.call("stepBar", S, {"o": 112, "h": 113, "l": 108}), {"price": 112, "reason": "stop-gap"})
        self.assertEqual(self.call("stepBar", S, {"o": 99, "h": 103, "l": 98}), {"price": 99, "reason": "target-gap"})
        self.assertEqual(self.call("stepBar", S, {"o": 105, "h": 109, "l": 99}), {"price": 100, "reason": "target"})

    def test_swap_nights(self):
        thu10, fri10, mon10 = ts(2025, 1, 2, 10), ts(2025, 1, 3, 10), ts(2025, 1, 6, 10)
        self.assertEqual(self.call("swapNights", thu10, fri10, 22), 1)                       # Thursday 22:00 once
        self.assertEqual(self.call("swapNights", fri10, mon10, 22), 3)                       # Friday 22:00 counts triple, Saturday and Sunday 0
        self.assertEqual(self.call("swapNights", ts(2025, 1, 3, 23), ts(2025, 1, 4, 23), 22), 0)    # Saturday rollover only
        self.assertEqual(self.call("swapNights", ts(2025, 1, 2, 22), ts(2025, 1, 3, 22), 22), 3)    # entry at the rollover instant is not charged; exit at the next one is
        self.assertEqual(self.call("swapNights", ts(2025, 1, 2, 10), ts(2025, 1, 2, 21, 59), 22), 0)  # closed before the rollover
        self.assertEqual(self.call("swapNights", ts(2025, 1, 1, 12), ts(2025, 1, 6, 12), 22), 1 + 1 + 3)   # Wed, Thu, Fri(3)

    def test_swap_and_spread_amounts(self):
        n = ts(2025, 1, 2, 10)
        self.assertAlmostEqual(self.call("swapUsd", 1, 1.0, 100000.0, n, n + DAY, self.PROF), 100000.0 * 0.20 / 365, places=6)       # long: 20% a year of the price, one night
        self.assertEqual(self.call("swapUsd", -1, 1.0, 100000.0, n, n + DAY, self.PROF), 0)                                           # short: 0
        self.assertAlmostEqual(self.call("swapUsd", 1, 0.5, 100000.0, ts(2025, 1, 3, 10), ts(2025, 1, 6, 10), self.PROF), 0.5 * 100000.0 * 0.20 / 365 * 3, places=6)
        self.assertAlmostEqual(self.call("spreadUsd", 1.0, 100000.0, 3.0), 15.0)                                                      # half of 3 bps of 100000

    def test_close_trade_costs_and_r(self):
        pos = {"side": 1, "lots": 1.0, "entryT": ts(2025, 1, 2, 10), "entryPrice": 100000.0, "stop": 99000.0, "target": None}
        t = self.call("closeTrade", pos, ts(2025, 1, 2, 12), 101000.0, "manual", self.PROF, 0.76)
        self.assertAlmostEqual(t["gross"], 1000.0)
        self.assertAlmostEqual(t["spread"], 15.0 + 15.15)
        self.assertEqual(t["swap"], 0)
        self.assertAlmostEqual(t["pnlUsd"], 1000.0 - 30.15)
        self.assertAlmostEqual(t["pnlGbp"], (1000.0 - 30.15) * 0.76)
        self.assertAlmostEqual(t["r"], (1000.0 - 30.15) / 1000.0)
        held = self.call("closeTrade", pos, ts(2025, 1, 3, 10), 100000.0, "manual", self.PROF, 0.76)       # held over Thursday 22:00: one night of swap
        self.assertAlmostEqual(held["swap"], 100000.0 * 0.20 / 365)
        self.assertAlmostEqual(held["pnlUsd"], -(30.0) - 100000.0 * 0.20 / 365)
        short = self.call("closeTrade", dict(pos, side=-1, stop=101000.0), ts(2025, 1, 3, 10), 99000.0, "target", self.PROF, 0.76)
        self.assertAlmostEqual(short["gross"], 1000.0)
        self.assertEqual(short["swap"], 0)
        nostop = self.call("closeTrade", dict(pos, stop=None), ts(2025, 1, 2, 12), 101000.0, "manual", self.ZERO, 0.76)
        self.assertIsNone(nostop["r"])

    def test_metrics(self):
        trades = [{"pnlUsd": 2.0, "r": 2.0}, {"pnlUsd": -1.0, "r": -1.0}, {"pnlUsd": 1.0, "r": None}]
        m = self.call("metrics", trades, [[0, 0], [1, 2], [2, 1], [3, 2], [4, 0.5]])
        self.assertEqual((m["n"], m["wins"]), (3, 2))
        self.assertAlmostEqual(m["winRate"], 2 / 3)
        self.assertAlmostEqual(m["avgR"], 0.5)
        self.assertAlmostEqual(m["pf"], 3.0)
        self.assertAlmostEqual(m["total"], 2.0)
        self.assertAlmostEqual(m["maxDD"], 1.5)                                              # peak 2 then 0.5
        self.assertIsNone(self.call("metrics", [], [])["winRate"])

    def bars(self, rows, t0=ts(2025, 1, 2, 12), step=900):
        return [[t0 + i * step] + r + [1.0] for i, r in enumerate(rows)]

    P = {"minTier": "WEAK", "side": "long", "rsiOp": None, "rsiVal": None, "emaFilter": False, "asiaBlock": False, "stopMode": "pct", "stopVal": 1, "targetMode": "r", "targetVal": 2,
         "sessionEnd": False, "endHour": 20, "lots": 1, "gbpPerUsd": 0.76}
    CH = [{"tf": "1D", "top": 100.0, "bottom": 95.0, "score": 5.0, "tier": "STRONG"}]

    def test_rule_engine_long_fixture_hand_checked(self):
        # bar: [o, h, l, c]. prev close 105. bar1 touches the channel top 100 (low 99.5): limit entry at 100 (bar opens above), stop 1% = 99.0, target 2R = 102. On the ENTRY bar only the stop is evaluated (the high of 105 may have printed before the fill), l 99.5 does not reach 99, so the position stays open;
        # bar2 (o 101.5, h 103) is the first bar that can fill the target: 102. bar3 does not touch. bar4 (prev close 101) low 99 touches: entry 100 (open 101 above top), stop 99 is reached by low 99 -> the stop first: -1.
        rows = [[105, 106, 104, 105], [104, 105, 99.5, 102], [101.5, 103, 101, 102.5], [103, 104, 100.5, 101], [101, 102, 99, 100.5]]
        out = self.rule(bars=self.bars(rows), step=900, channels=self.CH, rsi=None, ema=None, p=self.P, prof=self.ZERO)
        tr = out["trades"]
        self.assertEqual(len(tr), 2)
        self.assertEqual((tr[0]["entryPrice"], tr[0]["exitPrice"], tr[0]["reason"]), (100.0, 102.0, "target"))
        self.assertEqual(tr[0]["entryT"], self.bars(rows)[1][0])
        self.assertEqual(tr[0]["exitT"], self.bars(rows)[2][0] + 900)                       # exits on bar2, never on the entry bar
        self.assertAlmostEqual(tr[0]["pnlUsd"], 2.0)
        self.assertAlmostEqual(tr[0]["r"], 2.0)
        self.assertEqual((tr[1]["entryPrice"], tr[1]["exitPrice"], tr[1]["reason"]), (100.0, 99.0, "stop"))
        self.assertAlmostEqual(tr[1]["r"], -1.0)
        m = out["metrics"]
        self.assertEqual((m["n"], m["wins"]), (2, 1))
        self.assertAlmostEqual(m["avgR"], 0.5)
        self.assertAlmostEqual(m["pf"], 2.0)
        self.assertAlmostEqual(m["total"], 1.0)
        self.assertAlmostEqual(m["maxDD"], 1.0)

    def test_entry_bar_cannot_fill_the_target_even_if_its_high_reaches_it(self):
        rows = [[105, 106, 104, 105], [104, 110, 99.5, 109]]                                   # the entry bar reaches 110, far above the 2R target of 102
        out = self.rule(bars=self.bars(rows), step=900, channels=self.CH, rsi=None, ema=None, p=self.P, prof=self.ZERO)
        self.assertEqual([t["reason"] for t in out["trades"]], ["end of period"])           # not "target"
        self.assertAlmostEqual(out["trades"][0]["exitPrice"], 109.0)
        gap = self.rule(bars=self.bars([[105, 106, 104, 105], [104, 110, 98.5, 109]]), step=900, channels=self.CH, rsi=None, ema=None, p=self.P, prof=self.ZERO)
        self.assertEqual((gap["trades"][0]["reason"], gap["trades"][0]["exitPrice"]), ("stop", 99.0))   # the stop IS credited on the entry bar

    def test_triple_swap_day_from_the_profile(self):
        t0, t1 = ts(2025, 1, 1, 12), ts(2025, 1, 2, 12)                                      # Wednesday 22:00 rollover
        pos = {"side": 1, "lots": 1.0, "entryT": t0, "entryPrice": 100000.0, "stop": None, "target": None}
        wed = self.call("closeTrade", pos, t1, 100000.0, "manual", dict(self.PROF, tripleDow=3), 0.76)
        std = self.call("closeTrade", pos, t1, 100000.0, "manual", self.PROF, 0.76)
        self.assertAlmostEqual(wed["swap"], 3 * std["swap"])

    def test_rule_engine_short_fixture(self):
        ch = [{"tf": "1W", "top": 110.0, "bottom": 108.0, "score": 6.0, "tier": "STRONG"}]
        rows = [[100, 101, 99, 100], [107, 109, 106, 107], [107, 107.5, 106, 106.5]]
        p = dict(self.P, side="short", targetMode="pct", targetVal=1)
        out = self.rule(bars=self.bars(rows), step=900, channels=ch, rsi=None, ema=None, p=p, prof=self.ZERO)
        t = out["trades"][0]
        self.assertEqual((t["side"], t["entryPrice"]), (-1, 108.0))                           # limit sell at the channel bottom (the bar opens below it)
        self.assertAlmostEqual(t["exitPrice"], 108.0 * 0.99)
        self.assertEqual(t["reason"], "target")
        self.assertAlmostEqual(t["pnlUsd"], 108.0 * 0.01)

    def test_rule_engine_filters_tier_asia_rsi_ema_and_session_end(self):
        rows = [[105, 106, 104, 105], [104, 105, 99.5, 102]]
        b = self.bars(rows)
        self.assertEqual(len(self.rule(bars=b, step=900, channels=self.CH, rsi=None, ema=None, p=dict(self.P, minTier="MAJOR"), prof=self.ZERO)["trades"]), 0)
        self.assertEqual(len(self.rule(bars=self.bars(rows, t0=ts(2025, 1, 2, 3)), step=900, channels=self.CH, rsi=None, ema=None, p=dict(self.P, asiaBlock=True), prof=self.ZERO)["trades"]), 0)
        self.assertEqual(len(self.rule(bars=b, step=900, channels=self.CH, rsi=50, ema=None, p=dict(self.P, rsiOp="<=", rsiVal=30), prof=self.ZERO)["trades"]), 0)
        self.assertEqual(len(self.rule(bars=b, step=900, channels=self.CH, rsi=25, ema=None, p=dict(self.P, rsiOp="<=", rsiVal=30), prof=self.ZERO)["trades"]), 1)
        cold = self.rule(bars=b, step=900, channels=self.CH, rsi=None, ema=None, p=dict(self.P, rsiOp="<=", rsiVal=30), prof=self.ZERO)
        self.assertEqual((len(cold["trades"]), cold["skipped"]["warm"]), (0, 1))                 # RSI not warm: no trade, counted
        self.assertEqual(len(self.rule(bars=b, step=900, channels=self.CH, rsi=None, ema=-1, p=dict(self.P, emaFilter=True), prof=self.ZERO)["trades"]), 0)
        self.assertEqual(len(self.rule(bars=b, step=900, channels=self.CH, rsi=None, ema=1, p=dict(self.P, emaFilter=True), prof=self.ZERO)["trades"]), 1)
        # session end: enter at 19:30 (target and stop far away), flat at the open of the 20:00 bar
        rows2 = [[105, 106, 104, 105], [104, 105, 99.5, 102], [103, 104, 102.5, 103.5]]
        p = dict(self.P, targetMode="pct", targetVal=50, stopVal=10, sessionEnd=True, endHour=20)
        out = self.rule(bars=self.bars(rows2, t0=ts(2025, 1, 2, 19), step=1800), step=1800, channels=self.CH, rsi=None, ema=None, p=p, prof=self.ZERO)
        self.assertEqual(len(out["trades"]), 1)
        self.assertEqual((out["trades"][0]["reason"], out["trades"][0]["exitPrice"]), ("session end", 103.0))
        self.assertAlmostEqual(out["trades"][0]["pnlUsd"], 3.0)

    def test_rule_engine_open_position_is_closed_at_the_end_and_swap_is_charged_if_held(self):
        rows = [[105, 106, 104, 105], [104, 105, 99.5, 102], [102, 103, 101, 102]]
        p = dict(self.P, targetMode="pct", targetVal=50, stopVal=10)
        out = self.rule(bars=self.bars(rows, t0=ts(2025, 1, 2, 21), step=1800), step=1800, channels=self.CH, rsi=None, ema=None, p=p, prof=self.PROF)
        t = out["trades"][0]
        self.assertEqual(t["reason"], "end of period")
        self.assertAlmostEqual(t["swap"], 100.0 * 0.20 / 365)                                  # entered 21:30, closed 22:30: held over Thursday 22:00
        self.assertAlmostEqual(t["spread"], 100.0 * 1.5 / 10000 + 102.0 * 1.5 / 10000)

    def test_rule_engine_never_asks_for_the_future(self):
        rows = [[105, 106, 104, 105], [104, 105, 99.5, 102], [104, 106, 103, 105]]
        b = self.bars(rows)
        out = self.rule(bars=b, step=900, channels=self.CH, rsi=25, ema=1, p=dict(self.P, rsiOp="<=", rsiVal=30, emaFilter=True), prof=self.ZERO)
        last = b[-1][0]
        for k in ("channels", "rsi", "ema"):
            self.assertTrue(all(t <= last for t in out["calls"][k]), k)
        self.assertEqual(out["calls"]["channels"][0], b[1][0])                                 # the first question is asked at the second bar's own time, never later


class StaticAndGuards(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = open(os.path.join(ROOT, "app", "static", "replay.js")).read()
        cls.html = open(os.path.join(ROOT, "app", "static", "index.html")).read()

    def test_replay_script_is_text_only_get_only_and_storage_is_wrapped(self):
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "method:", "POST", "srcdoc", "javascript:", "http://", "https://", "cdn"):
            self.assertNotIn(bad, self.js.replace('"http://www.w3.org/2000/svg"', ""), bad)       # the SVG namespace is the only URL-like string
        self.assertEqual(len(re.findall(r"fetch\(", self.js)), 1)
        self.assertIn("credentials: \"same-origin\"", self.js)
        calls = [m.start() for m in re.finditer(r"window\.localStorage\.", self.js)]
        self.assertGreaterEqual(len(calls), 5)
        for i in calls:
            self.assertIn("try {", self.js[max(0, i - 260):i], self.js[i:i + 50])
        self.assertEqual(sorted(set(re.findall(r"/api/replay/(\w+)", self.js))), ["candles", "channels", "info"])

    def test_page_loads_the_replay_script_before_app_js(self):
        self.assertEqual(re.findall(r'<script src="([^"]+)"', self.html), ["/vendor/lightweight-charts.js", "/vendor/lightweight-charts-drawing.js", "/replay.js", "/quant.js", "/app.js"])

    def test_the_variants_counter_and_the_honesty_text_are_present(self):
        for needle in ("Variants tried on this period", "NOT a test", "NOT written to the research ledger", "docs/HOW_WE_TEST.md", "overfits", "random start".capitalize().replace("Random start", "Random start"), "Asia block", "UNVERIFIED"):
            self.assertIn(needle, self.js, needle)
        self.assertNotIn("data/ledger", self.js.replace("data/ledger is never touched", ""))

    def test_missing_cost_profile_disables_replay_instead_of_zero_costs(self):
        self.assertIn("Replay is disabled: the cost profile", self.js)
        self.assertIn('throw new Error("no cost profile")', self.js)
        self.assertNotIn("R.info.cost || {}", self.js)
        self.assertIn("var R = { disabled: true,", self.js)                                      # disabled until a complete profile has loaded
        self.assertIn('if (R.disabled || !costOk(c)) throw new Error("no cost profile")', self.js)     # prof() validates all three numbers
        for fn in ("function startSession(cfg) {\n    if (R.disabled) return;", "function runRule(cfg, p, out, chartHost) {\n    if (R.disabled) return;", "function setMode(m) {\n      if (R.disabled) return;"):
            self.assertIn(fn, self.js, fn)
        self.assertIn("R.disabled = !costOk(c)", self.js)
        self.assertIn("tripleSwapDay", self.js)

    def test_node_syntax(self):
        if NODE:
            r = subprocess.run([NODE, "--check", os.path.join(ROOT, "app", "static", "replay.js")], capture_output=True, text=True, timeout=30)
            self.assertEqual(r.returncode, 0, r.stderr)

    def test_replay_never_writes_to_the_ledger_or_data_outside_its_cache(self):
        for rel in ("src/replay/store.py", "src/replay/channels.py", "src/replay/windows.py", "app/replay.py"):
            src = open(os.path.join(ROOT, rel)).read()
            self.assertNotIn("ledger", src.lower().replace("never touches the ledger", ""), rel)
        src = open(os.path.join(ROOT, "src", "replay", "store.py")).read()
        for m in re.finditer(r"open\(([^)]*)\"w\"", src):
            self.assertTrue(any(k in m.group(1) for k in ("tmp",)), m.group(0))


if __name__ == "__main__":
    unittest.main()
