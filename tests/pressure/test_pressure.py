"""Institutional pressure (D52): CVD, premium and OI maths by hand, the pinned alert thresholds and the edge/Asia/debounce rule, sources parsing, the view (partial failure, cache, watchdog),
GET /api/pressure, the watcher loop with fakes. No network."""
import calendar
import http.client
import json
import os
import sys
import tempfile
import threading
import unittest

from app import candles as cd, pressure as apress, server as srv
from src.pressure import logic, sources
from tests.app.test_server import FakeStore

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
import pressure_watch as pw    # noqa: E402

CFG = {"coinbase_premium_pct": 0.15, "oi_change_pct": 2.0, "oi_change_window_minutes": 60, "asia_utc": [0, 8], "debounce_minutes": 120, "poll_seconds": 120}
DAY = calendar.timegm((2026, 11, 25, 12, 0, 0))          # 12:00 UTC, outside Asia
NIGHT = calendar.timegm((2026, 11, 25, 3, 0, 0))         # 03:00 UTC, inside Asia


class Maths(unittest.TestCase):
    def test_cvd_by_hand(self):
        cs = [[0, 1, 1, 1, 1, 10.0, 7.0], [60, 1, 1, 1, 1, 10.0, 2.0], [120, 1, 1, 1, 1, 5.0]]       # deltas: 2*7-10 = +4, 2*2-10 = -6, third bar has no taker field
        self.assertEqual(logic.cvd_series(cs), [[0, 4.0], [60, -2.0]])

    def test_premium_by_hand_and_alignment(self):
        # a 4 h Binance bar opening at t=0 closes with the 1 h Coinbase candle that opens at t = 14400 - 3600 = 10800
        cs = [[0, 100, 100, 100, 100.0, 1.0], [14400, 100, 100, 100, 200.0, 1.0]]
        s = logic.premium_series(cs, {10800: 101.0, 14400 + 10800: 199.0}, 14400, 3600)
        self.assertEqual([t for t, _ in s], [0, 14400])
        self.assertAlmostEqual(s[0][1], 1.0, places=9)
        self.assertAlmostEqual(s[1][1], -0.5, places=9)
        self.assertEqual(logic.premium_series(cs, {}, 14400, 3600), [])

    def test_oi_change_by_hand(self):
        oi = [[0, 100.0], [1800, 101.0], [3600, 102.0], [7200, 104.0]]
        self.assertAlmostEqual(logic.oi_change_series(oi)[-1][1], 4.0, places=9)
        self.assertAlmostEqual(logic.oi_change_over(oi, 3600), (104.0 / 102.0 - 1) * 100, places=9)       # against the newest point at least an hour older (t=3600)
        self.assertIsNone(logic.oi_change_over(oi[3:], 3600))
        self.assertEqual(logic.oi_change_series([]), [])

    def test_granularity_choice(self):
        self.assertEqual([sources.cb_granularity_for(t) for t in (60, 300, 900, 3600, 14400, 86400)], [60, 300, 900, 3600, 3600, 86400])


class Rule(unittest.TestCase):
    def test_pinned_config_values(self):
        cfg = pw.load_config()
        self.assertEqual((cfg["coinbase_premium_pct"], cfg["oi_change_pct"], cfg["oi_change_window_minutes"], cfg["asia_utc"], cfg["debounce_minutes"]), (0.15, 2.0, 60, [0, 8], 120))
        self.assertIn("before any outcome was observed", cfg["pinned"])

    def test_first_poll_records_only_then_edge_trigger(self):
        ev = logic.Evaluator(CFG)
        self.assertEqual(ev.poll(DAY, 0.30, None), [])                      # first poll: state only
        self.assertEqual(ev.poll(DAY + 120, 0.31, None), [])                # still on: not an edge
        self.assertEqual(ev.poll(DAY + 240, 0.00, None), [])
        fired = ev.poll(DAY + 360, 0.20, None)
        self.assertEqual([k for k, _ in fired], ["premium_up"])
        self.assertIn("0.15%", fired[0][1])

    def test_debounce_120_minutes_and_each_kind_on_its_own(self):
        ev = logic.Evaluator(CFG)
        ev.poll(DAY, 0.0, 0.0)
        self.assertEqual([k for k, _ in ev.poll(DAY + 120, -0.2, 2.5)], ["premium_down", "oi_up"])
        ev.poll(DAY + 240, 0.0, 0.0)
        self.assertEqual(ev.poll(DAY + 360, -0.2, None), [])                # inside the 2 h debounce
        ev.poll(DAY + 480, 0.0, 0.0)
        self.assertEqual([k for k, _ in ev.poll(DAY + 120 + 7200, -0.2, None)], ["premium_down"])     # 2 h after the first fire

    def test_asia_window_mutes_and_the_threshold_boundary_counts(self):
        ev = logic.Evaluator(CFG)
        ev.poll(NIGHT, 0.0, 0.0)
        self.assertEqual(ev.poll(NIGHT + 120, 0.5, 5.0), [])                # muted at 03:00 UTC
        ev2 = logic.Evaluator(CFG)
        ev2.poll(DAY, 0.0, 0.0)
        self.assertEqual([k for k, _ in ev2.poll(DAY + 120, 0.15, 0.0)], ["premium_up"])        # exactly the threshold counts
        self.assertEqual(logic.conditions(0.149, -1.99, CFG), {"premium_up": False, "premium_down": False, "oi_up": False, "oi_down": False})


def jb(x):
    return json.dumps(x).encode()


def fake_fetch(fail=()):
    calls = []

    def f(url):
        calls.append(url)
        for name in fail:
            if name in url:
                raise RuntimeError("down: " + name)
        if "api.exchange.coinbase.com" in url:
            g = int(url.split("granularity=")[1])
            return jb([[1_700_000_000 + 10800, 1, 2, 1, 101.0, 5], [1_700_000_000, 1, 2, 1, 100.0, 5]]) if g == 3600 else jb([[1_700_000_000, 1, 2, 1, 100.5, 5]])
        if "openInterestHist" in url:
            return jb([{"symbol": "BTCUSDT", "sumOpenInterest": str(100 + i), "timestamp": (1_700_000_000 + i * 3600) * 1000} for i in range(5)])
        if "premiumIndex" in url:
            return jb({"lastFundingRate": "0.0001", "nextFundingTime": 1_700_030_000_000, "markPrice": "100.0"})
        if "ticker/price" in url:
            return jb({"symbol": "BTCUSDT", "price": "100.0"})
        raise AssertionError(url)
    f.calls = calls
    return f


class Sources(unittest.TestCase):
    def test_parsers_and_hosts(self):
        f = fake_fetch()
        self.assertEqual(sources.coinbase_closes(f, 3600), {1_700_010_800: 101.0, 1_700_000_000: 100.0})
        self.assertEqual(sources.open_interest_hist(f, 3600)[0], [1_700_000_000, 100.0])
        self.assertEqual(sources.funding(f), {"rate": 0.0001, "nextTs": 1_700_030_000, "mark": 100.0})
        self.assertAlmostEqual(sources.premium_now(f), (100.5 / 100.0 - 1) * 100, places=9)
        hosts = {u.split("/")[2] for u in f.calls}
        self.assertEqual(hosts, {"api.exchange.coinbase.com", "fapi.binance.com", "api.binance.com"})
        self.assertTrue(all(u.startswith("https://") for u in f.calls))

    def test_whitelists_and_bad_shapes(self):
        f = fake_fetch()
        with self.assertRaises(ValueError):
            sources.coinbase_closes(f, 120)
        with self.assertRaises(ValueError):
            sources.open_interest_hist(f, 123)
        for bad in (b"[]", b"{}", b'"x"'):
            with self.assertRaises(ValueError):
                sources.coinbase_closes(lambda u, b=bad: b, 60)
        with self.assertRaises(ValueError):
            sources.funding(lambda u: jb({"lastFundingRate": "9", "nextFundingTime": 1}))


def klines(n, t0):
    return json.dumps([[(t0 + i * 14400) * 1000, "100", "101", "99", "100", "10", 0, "0", 1, "6", "0", "0"] for i in range(n)]).encode()


class View(unittest.TestCase):
    def make(self, fail=()):
        self.now = [1_700_000_000.0 + 20 * 14400]
        cv = cd.CandlesView(lambda u: klines(30, 1_700_000_000 - 14400), now=lambda: self.now[0])
        self.f = fake_fetch(fail)
        return apress.PressureView(cv, fetch=self.f, now=lambda: self.now[0])

    def test_all_sources_and_cache(self):
        v = self.make()
        code, d = v.get("BTCUSDT", "4h")
        self.assertEqual((code, d["ok"], d["warnings"]), (200, True, []))
        self.assertEqual(d["funding"]["rate"], 0.0001)
        self.assertEqual(d["oi"]["period"], "4h")
        self.assertIn("UNTESTED", d["label"])
        n = len(self.f.calls)
        v.get("BTCUSDT", "4h")
        self.assertEqual(len(self.f.calls), n)
        self.now[0] += 31
        v.get("BTCUSDT", "4h")
        self.assertGreater(len(self.f.calls), n)

    def test_the_60_minute_oi_change_always_comes_from_the_5m_history(self):
        v = self.make()
        _, d = v.get("BTCUSDT", "4h")
        oi_urls = [u for u in self.f.calls if "openInterestHist" in u]
        self.assertTrue(any("period=4h" in u for u in oi_urls) and any("period=5m" in u for u in oi_urls))
        self.assertAlmostEqual(d["oi"]["changeWindowPct"], (104.0 / 103.0 - 1) * 100, places=9)       # hourly fixture rows 100..104: the last hour
        self.assertEqual(d["oi"]["windowMinutes"], 60)
        v2 = self.make()
        v2.get("BTCUSDT", "1h")
        self.assertEqual(len([u for u in self.f.calls if "openInterestHist" in u]), 1)               # a 1h history already is a fine enough base: no extra call
        v3 = self.make(fail=("period=5m",))
        _, d3 = v3.get("BTCUSDT", "4h")
        self.assertIsNone(d3["oi"]["changeWindowPct"])                                                # the change is hidden, not taken from the 4h history
        self.assertTrue(any("5m" in w["source"] for w in d3["warnings"]))

    def test_one_failing_source_does_not_blank_the_others(self):
        v = self.make(fail=("api.exchange.coinbase.com",))
        _, d = v.get("BTCUSDT", "4h")
        self.assertTrue(d["ok"] and d["premium"] is None and d["oi"] is not None and d["funding"] is not None)
        self.assertEqual([w["source"] for w in d["warnings"]], ["coinbase"])
        self.assertIn("RuntimeError: down", d["warnings"][0]["error"])

    def test_everything_failing_is_a_visible_error_with_detail(self):
        v = self.make(fail=("coinbase", "fapi"))
        _, d = v.get("BTCUSDT", "4h")
        self.assertEqual((d["ok"], d["error"]), (False, "No pressure source answered."))
        self.assertIn("coinbase", d["detail"])

    def test_watchdog_a_refresh_stuck_for_180_s_is_replaced(self):
        v = self.make()
        key = ("BTCUSDT", "4h")
        v._inflight[key] = (999, self.now[0])                                  # a refresh that started now and never returns
        code, d = v.get("BTCUSDT", "4h")
        self.assertEqual((d["ok"], d.get("loading")), (False, True))   # busy and nothing cached: loading, no second fetch
        self.assertEqual(self.f.calls, [])
        self.now[0] += 181
        code, d = v.get("BTCUSDT", "4h")
        self.assertTrue(d["ok"])                                        # the dead refresh was replaced
        self.assertNotIn(key, v._inflight)


class LateJob(unittest.TestCase):
    def test_a_replaced_job_finishing_late_does_not_overwrite_newer_data_or_clear_the_marker(self):
        now = [1_700_000_000.0]
        v = apress.PressureView(None, fetch=None, now=lambda: now[0])
        key = ("BTCUSDT", "4h")

        def slow_compute(symbol, tf, t):
            # while this (old) job runs, the watchdog replaced it: a newer job owns the marker and has already cached newer data
            v._inflight[key] = (77, t + 500)
            v._cache[key] = {"at": t + 400, "body": {"ok": True, "marker": "newer"}}
            return {"ok": True, "premium": {"series": []}, "oi": None, "funding": None, "warnings": [], "marker": "old"}, []
        v._compute = slow_compute
        v.get("BTCUSDT", "4h")
        self.assertEqual(v._inflight[key], (77, now[0] + 500))
        self.assertEqual(v._cache[key]["body"]["marker"], "newer")


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        res = os.path.join(cls.tmp.name, "r.jsonl")
        open(res, "w").close()
        now = 1_700_000_000.0 + 20 * 14400
        cv = cd.CandlesView(lambda u: klines(30, 1_700_000_000 - 14400), now=lambda: now)
        cls.f = fake_fetch()
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "a.json")), candles=cv, pressure=apress.PressureView(cv, fetch=cls.f, now=lambda: now))
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def req(self, method, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hd = {"Host": "127.0.0.1:%d" % self.port}
        hd.update(headers or {})
        c.request(method, path, headers=hd)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_ok_whitelist_and_get_only(self):
        st, body = self.req("GET", "/api/pressure?symbol=BTCUSDT&tf=4h")
        self.assertEqual((st, json.loads(body)["ok"]), (200, True))
        n = len(self.f.calls)
        for q in ("", "?symbol=BTCUSDT", "?tf=4h", "?symbol=ETHUSDT&tf=4h", "?symbol=BTCUSDT&tf=3m", "?symbol=BTCUSDT&tf=4h&x=1", "?symbol=BTCUSDT&symbol=BTCUSDT&tf=4h"):
            self.assertEqual(self.req("GET", "/api/pressure" + q)[0], 400, q)
        self.assertEqual(len(self.f.calls), n)
        for m in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req(m, "/api/pressure?symbol=BTCUSDT&tf=4h")[0], 405)
        self.assertIn(self.req("POST", "/api/pressure")[0], (403, 404, 415))
        self.assertEqual(self.req("GET", "/api/pressure?symbol=BTCUSDT&tf=4h", {"Host": "evil.example"})[0], 403)


class CandlesTakerField(unittest.TestCase):
    def test_taker_buy_is_returned_when_plausible(self):
        raw = json.dumps([[1_700_000_000_000, "1", "2", "0.5", "1.5", "10", 0, "0", 1, "6", "0", "0"], [1_700_000_060_000, "1", "2", "0.5", "1.5", "10", 0, "0", 1, "99", "0", "0"],
                          [1_700_000_120_000, "1", "2", "0.5", "1.5", "10"]]).encode()
        rows = cd.parse_klines(raw, "1m", 0)
        self.assertEqual(rows[0], [1_700_000_000, 1.0, 2.0, 0.5, 1.5, 10.0, 6.0])
        self.assertEqual(len(rows[1]), 6)                 # taker buy above the volume is implausible: dropped, the bar stays
        self.assertEqual(len(rows[2]), 6)


class Watcher(unittest.TestCase):
    def test_loop_alerts_on_a_crossing_and_once_notifies_nothing(self):
        outs, popups = [], []
        seq = iter([0.0, 0.0, 0.3, 0.3])

        def factory():
            p = next(seq)

            def f(url):
                if "api.exchange.coinbase.com" in url:
                    return jb([[1_700_000_000, 1, 2, 1, 100.0 * (1 + p / 100.0), 5]])
                if "ticker/price" in url:
                    return jb({"price": "100.0"})
                if "openInterestHist" in url:
                    return jb([{"sumOpenInterest": "100", "timestamp": 1_700_000_000_000}, {"sumOpenInterest": "100", "timestamp": (1_700_000_000 + 7200) * 1000}])
                raise AssertionError(url)
            return f
        t = [float(DAY)]

        def clock():
            t[0] += 120
            return t[0]
        pw.run_loop(CFG, factory, sleep=lambda s: None, clock=clock, out=outs.append, notifier=lambda a, b: popups.append((a, b)), max_polls=4)
        self.assertEqual(len(popups), 1)
        self.assertIn("Coinbase premium above +0.15%", popups[0][1])
        self.assertIn("context, untested", popups[0][0])
        outs2, pops2 = [], []
        pw.run_loop(CFG, lambda: (lambda url: jb([[1_700_000_000, 1, 2, 1, 100.3, 5]]) if "coinbase" in url else jb({"price": "100.0"}) if "ticker" in url else jb([{"sumOpenInterest": "100", "timestamp": 1_700_000_000_000}])),
                    once=True, clock=lambda: float(DAY), out=outs2.append, notifier=lambda a, b: pops2.append(b))
        self.assertEqual(pops2, [])

    def test_notifier_is_osascript_only_with_a_fixed_argument_list(self):
        calls = []
        pw.notify("t", 'say "hi"', run=lambda args, **k: calls.append(args), platform="darwin")
        self.assertEqual(calls[0][0], "osascript")
        self.assertEqual(calls[0][1], "-e")
        self.assertFalse(pw.notify("t", "b", run=lambda *a, **k: calls.append(1), platform="linux"))
        src = open(os.path.join(ROOT, "scripts", "pressure_watch.py")).read()
        for bad in ("telegram", "TELEGRAM", "shell=True", "os.system"):
            self.assertNotIn(bad, src.replace("no Telegram", "").replace("never Telegram", ""))

    def test_pidfile_helpers(self):
        import subprocess
        with tempfile.TemporaryDirectory() as d:
            pf = os.path.join(d, "sub", "w.pid")
            pw.write_pidfile(pf)
            self.assertEqual(open(pf).read(), str(os.getpid()))
            self.assertFalse(pw.other_running(pf))                                 # our own pid is not "another" watcher
            dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "scripts/pressure_watch.py"])
            try:
                import time
                time.sleep(0.4)
                open(pf, "w").write(str(dummy.pid))
                self.assertTrue(pw.other_running(pf))
            finally:
                dummy.kill()
                dummy.wait()
            self.assertFalse(pw.other_running(pf))                                 # stale
            for junk in ("garbage", "", "12abc", "-5", "99999999999999999999", "\x00\xff"):
                with open(pf, "w", errors="replace") as fh:
                    fh.write(junk)
                self.assertFalse(pw.other_running(pf), repr(junk))                 # garbage content never counts as a running watcher and never raises
            self.assertFalse(pw.other_running(os.path.join(d, "missing.pid")))

    def test_bad_config_is_refused(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "c.json")
            for bad in ({}, dict(CFG, coinbase_premium_pct=-1), dict(CFG, asia_utc=[0]), dict(CFG, debounce_minutes="x")):
                with open(p, "w") as fh:
                    json.dump(bad, fh)
                with self.assertRaises(ValueError):
                    pw.load_config(p)


if __name__ == "__main__":
    unittest.main()
