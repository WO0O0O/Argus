"""Quant routes (Q1, D57): whitelists, bounds, the Host/Origin gate, sealed requests refused, the demo rule's fills. No network: candles and the replay store are fakes."""
import calendar
import http.client
import json
import os
import random
import tempfile
import threading
import unittest

from app import quant as aq
from app import server as srv
from src.replay import store as st, windows as W
from tests.app.test_server import FakeStore

NOW = calendar.timegm((2026, 11, 26, 12, 0, 0))
HDR = "ts_utc_epoch,open,high,low,close,volume\n"


def write_month(raw, ym, start, days, seed, base):
    rng = random.Random(seed)
    p = base
    with open(os.path.join(raw, "BTCUSDT_1m_%s.csv" % ym), "w") as fh:
        fh.write(HDR)
        for i in range(days * 1440):
            o = p
            p = max(10.0, o * (1 + rng.gauss(0, 0.0006)))
            fh.write("%d,%r,%r,%r,%r,1.0\n" % (start + 60 * i, o, max(o, p) * 1.0002, min(o, p) * 0.9998, p))


class FakeCandles:
    def __init__(self, n=1000, ok=True):
        self.n, self.ok, self.calls = n, ok, []

    def get(self, sym, tf, limit):
        self.calls.append((sym, tf, limit))
        if not self.ok:
            return 502, {"ok": False}
        t0 = (NOW // 3600) * 3600 - self.n * 3600
        rng = random.Random(2)
        rows, p = [], 60000.0
        for i in range(self.n + 1):                          # the last row is the forming hour and must be dropped
            o = p
            p = o * (1 + rng.gauss(0, 0.004))
            rows.append([t0 + i * 3600, o, max(o, p) * 1.001, min(o, p) * 0.999, p, 1.0])
        return 200, {"ok": True, "candles": rows, "stale": False}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raw = os.path.join(self.tmp.name, "raw")
        os.makedirs(self.raw)
        write_month(self.raw, "2025-08", calendar.timegm((2025, 8, 1, 0, 0, 0)), 31, 1, 100000.0)
        write_month(self.raw, "2025-09", calendar.timegm((2025, 9, 1, 0, 0, 0)), 30, 2, 100000.0)
        write_month(self.raw, "2025-10", W.SEAL_START, 3, 3, 999999.0)           # sentinel inside the sealed year: must never be opened
        write_month(self.raw, "2026-09", W.SEAL_END - 5 * 86400, 5, 4, 888888.0)   # sentinel at the end of the sealed year
        write_month(self.raw, "2026-10", W.SEAL_END, 31, 5, 100000.0)             # the first allowed month after the seal
        self.store = st.ReplayStore(raw_dir=self.raw, cache_dir=os.path.join(self.tmp.name, "cache"), fetcher=lambda u: (_ for _ in ()).throw(AssertionError("no network")), now=lambda: NOW)
        self.candles = FakeCandles()
        self.view = aq.QuantView(store=self.store, candles=self.candles, now=lambda: NOW)

    def tearDown(self):
        self.tmp.cleanup()


class ServerBase(Base):
    def setUp(self):
        super().setUp()
        res = os.path.join(self.tmp.name, "r.jsonl")
        open(res, "w").close()
        self.server = srv.AppServer(0, FakeStore(res, os.path.join(self.tmp.name, "a.json")), quant=self.view)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.thread.start()

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def get(self, path, method="GET", headers=None, host=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            c.putheader("Host", host or "127.0.0.1:%d" % self.port)
            c.putheader("Content-Length", "0")
            for k, v in (headers or {}).items():
                c.putheader(k, v)
            c.endheaders()
            r = c.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw.decode() or "null")
            except ValueError:
                return r.status, raw
        finally:
            c.close()



class Endpoint(ServerBase):
    HIST = "asof=%d&days=30" % W.SEAL_START

    # ---- regime
    def test_regime_on_an_allowed_window_works_and_never_opens_a_sealed_month(self):
        code, j = self.get("/api/quant/regime?" + self.HIST)
        self.assertEqual(code, 200, j)
        self.assertEqual(j["label"], "In-sample, not proven")
        self.assertEqual(j["states"], ["TREND_UP", "TREND_DOWN", "RANGE", "HIGH_VOL"])
        for row in j["transition"]["probs"]:
            self.assertTrue(abs(sum(row) - 1) < 1e-9 or sum(row) == 0)
        self.assertGreater(j["classified"], 600)
        self.assertEqual(j["end"], W.SEAL_START)
        self.assertFalse([p for p in self.store.opened if "2025-10" in p or "2026-0" in p], self.store.opened)

    def test_sealed_and_straddling_requests_are_refused(self):
        S, E = W.SEAL_START, W.SEAL_END
        bad = [(S + 3600, 30), (S + 86400 * 30, 30), (E - 3600, 30), (E, 30), (E + 86400 * 3, 30), (S + 1, 7)]
        for asof, days in bad:
            code, j = self.get("/api/quant/regime?asof=%d&days=%d" % (asof, days))
            self.assertEqual(code, 400, (asof, days, j))
            code, j = self.get("/api/quant/montecarlo?source=demo&asof=%d&days=%d" % (asof, days))
            self.assertEqual(code, 400, (asof, days, j))
        code, j = self.get("/api/quant/regime?asof=%d&days=365" % (S + 86400 * 100))           # window reaching back into the seal from the far side
        self.assertEqual(code, 400)
        self.assertFalse([p for p in self.store.opened if "2025-10" in p])

    def test_window_before_the_replay_floor_is_refused(self):
        code, j = self.get("/api/quant/regime?asof=%d&days=365" % (W.MIN_TS + 86400 * 100))
        self.assertEqual(code, 400)
        self.assertIn("2024-10-01", j["error"])

    def test_regime_params_are_whitelisted_and_bounded(self):
        bad = ["asof=abc&days=30", "asof=%d&days=6" % W.SEAL_START, "asof=%d&days=366" % W.SEAL_START, "asof=%d&days=30&x=1" % W.SEAL_START, "asof=%d&asof=%d&days=30" % (W.SEAL_START, W.SEAL_START),
               "asof=%d&days=3.5" % W.SEAL_START, "asof=%d&days=-30" % W.SEAL_START, "live=2", "live=1&days=30", "live=1&asof=%d" % W.SEAL_START, "asof=99999999999999&days=30", "asof=%d&days=30%%00" % W.SEAL_START, "garbage"]
        for q in bad:
            code, j = self.get("/api/quant/regime?" + q)
            self.assertEqual(code, 400, q)
        code, j = self.get("/api/quant/regime?asof=%d&days=30&live=1" % W.SEAL_START)
        self.assertEqual(code, 400)

    def test_live_regime_uses_the_injected_candles_drops_the_forming_hour_and_falls_back_for_the_duration(self):
        code, j = self.get("/api/quant/regime?live=1")
        self.assertEqual(code, 200, j)
        self.assertEqual(self.candles.calls, [("BTCUSDT", "1h", 1000)])
        self.assertEqual(j["mode"], "live")
        self.assertIn(j["current"], j["states"])
        self.assertIn("allowed year", j["expectedStaySource"])          # the duration comes from the long historical matrix, not the 40 day live sample
        self.assertTrue(j["expectedStayHours"] is None or j["expectedStayHours"] >= 1.0)
        self.assertLessEqual(j["end"], (NOW // 3600) * 3600)

    def test_live_regime_reports_a_dead_feed(self):
        self.view.candles = FakeCandles(ok=False)
        code, j = self.get("/api/quant/regime?live=1")
        self.assertEqual(code, 502)

    def test_a_window_after_the_seal_clamps_the_warm_up_at_the_seal_and_never_reads_the_sealed_months(self):
        seen = []
        real = self.store.minutes

        def spy(a, b):
            seen.append((a, b))
            return real(a, b)
        self.store.minutes = spy
        asof = W.SEAL_END + 30 * 86400
        code, j = self.get("/api/quant/regime?asof=%d&days=30" % asof)
        self.assertEqual(code, 200, j)
        self.assertEqual(j["start"], W.SEAL_END)
        self.assertTrue(seen and min(a for a, b in seen) >= W.SEAL_END, seen[:3])          # the warm-up (about 10 days) was clamped, not pushed back into the sealed year
        self.assertLess(j["classified"], j["bars"])                                         # so the first hours have no state yet
        self.assertGreater(j["bars"], 700)
        self.assertFalse([p for p in self.store.opened if "2026-09" in p or "2025-10" in p], self.store.opened)
        code, j = self.get("/api/quant/montecarlo?source=demo&asof=%d&days=30&paths=500" % asof)
        self.assertEqual(code, 200, j)
        self.assertFalse([p for p in self.store.opened if "2026-09" in p or "2025-10" in p], self.store.opened)

    def test_the_365_day_window_ends_exactly_at_the_replay_floor(self):
        self.assertEqual(self.view._window({"asof": str(W.SEAL_START), "days": "365"}), (W.MIN_TS, W.SEAL_START))     # the default window starts on 2024-10-01 exactly
        with self.assertRaises(W.RangeError):
            self.view._window({"asof": str(W.SEAL_START - 1), "days": "365"})                                      # one second earlier would start before the floor
        with self.assertRaises(W.RangeError):
            self.view._window({"asof": str(W.SEAL_START + 1), "days": "7"})
        code, j = self.get("/api/quant/regime?asof=%d&days=365" % (W.SEAL_START - 1))
        self.assertEqual(code, 400)
        self.assertIn("2024-10-01", j["error"])

    # ---- monte carlo, paste
    def test_paste_runs_and_is_reproducible(self):
        vals = ",".join(["1.5", "-1", "-1", "2.2", "-1", "0.8"] * 10)
        q = "/api/quant/montecarlo?source=paste&unit=R&values=%s&paths=500&seed=4" % vals
        c1, a = self.get(q)
        c2, b = self.get(q)
        self.assertEqual((c1, c2), (200, 200), a)
        self.assertEqual(a, b)
        self.assertTrue(any("fewer than 200" in w for w in a["warnings"]))
        self.assertEqual(a["label"], "In-sample, not proven")
        self.assertEqual(a["sample"]["n"], 60)

    def test_paste_whitelist(self):
        base = "/api/quant/montecarlo?source=paste&values="
        bad = [base + "1,2,abc", base + "1,2,1e3", base + "1,2,,3", base + "1", base + "", base + "1,2,0x10", base + "1,2,NaN", base + "1,2,-", base + "1,2,1.23456", base + "1,2,%2B3",
               base + ",".join(["1"] * 1001), base + "1,2,200", base + "1,2&values=3,4", base + "1,2&evil=1", base + "1,2&paths=10001", base + "1,2&paths=0", base + "1,2&method=shuffle",
               base + "1,2&unit=EUR", base + "1,2&asof=1", base + "1,2&group=RANGE", base + "1,2&risk=101", base + "1,2&ruin=0", base + "1,2&block=0", base + "1,2&seed=-1", base + "1,2&horizon=1001",
               "/api/quant/montecarlo?values=1,2", "/api/quant/montecarlo?source=other", "/api/quant/montecarlo"]
        for q in bad:
            code, j = self.get(q)
            self.assertEqual(code, 400, q)
        code, j = self.get(base + ",".join(["1.5"] * 1000) + "&paths=1000&horizon=10")
        self.assertEqual(code, 200)                                         # exactly 1000 numbers is allowed, the query is longer than the general 2000 cap
        code, j = self.get(base + "-1.5,2,3.25&unit=GBP&paths=1000")
        self.assertEqual(code, 200)

    def test_a_thousand_longest_allowed_values_fit_under_the_cap(self):
        longest = "-999999.9999"
        self.assertTrue(aq.NUM_RE.fullmatch(longest))
        vals = ",".join([longest] * 1000)
        q = "/api/quant/montecarlo?source=paste&unit=GBP&method=block&block=10&paths=1000&horizon=10&seed=999999&balance=999999999&risk=100&ruin=100&sizing=compound&values=" + vals
        self.assertGreater(len(q), 13000)
        self.assertLess(len(q) - len("/api/quant/montecarlo?"), srv.QUANT_MAX_QUERY)
        code, j = self.get(q)
        self.assertEqual(code, 200, j)
        self.assertEqual(j["sample"]["n"], 1000)
        code, _ = self.get("/api/quant/montecarlo?source=paste&values=1,2&sizing=martingale")
        self.assertEqual(code, 400)

    def test_only_the_montecarlo_route_gets_the_long_query(self):
        code, _ = self.get("/api/quant/regime?" + "a=1&" * 700)
        self.assertIn(code, (400, 414))
        code, _ = self.get("/api/health?" + "a=1&" * 700)
        self.assertIn(code, (400, 414))
        code, j = self.get("/api/quant/montecarlo?source=paste&values=" + ",".join(["1"] * 1500))
        self.assertEqual(code, 400)                                         # too many numbers, but it got past the length gate

    # ---- monte carlo, demo
    def test_demo_source_returns_trades_by_regime_and_respects_the_group(self):
        code, j = self.get("/api/quant/montecarlo?source=demo&%s&paths=500" % self.HIST)
        self.assertEqual(code, 200, j)
        self.assertEqual(j["source"], "demo")
        self.assertEqual(j["byRegime"]["ALL"]["n"], j["sample"]["n"])
        parts = sum(j["byRegime"][g]["n"] for g in ("TREND_UP", "TREND_DOWN", "RANGE", "HIGH_VOL", "UNKNOWN"))
        self.assertEqual(parts, j["byRegime"]["ALL"]["n"])
        g = next(k for k in ("RANGE", "HIGH_VOL", "TREND_UP", "TREND_DOWN") if j["byRegime"][k]["n"] >= 2)
        code, j2 = self.get("/api/quant/montecarlo?source=demo&%s&paths=500&group=%s" % (self.HIST, g))
        self.assertEqual(code, 200)
        self.assertEqual(j2["sample"]["n"], j["byRegime"][g]["n"])
        self.assertFalse([p for p in self.store.opened if "2025-10" in p])
        code, _ = self.get("/api/quant/montecarlo?source=demo&%s&group=BOGUS" % self.HIST)
        self.assertEqual(code, 400)
        code, _ = self.get("/api/quant/montecarlo?source=demo&%s&values=1,2" % self.HIST)
        self.assertEqual(code, 400)

    # ---- the gate and the verbs
    def test_the_gate_and_the_verbs(self):
        q = "/api/quant/regime?" + self.HIST
        self.assertEqual(self.get(q, host="evil.example")[0], 403)
        self.assertEqual(self.get(q, headers={"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.get(q, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.get("/api/quant/montecarlo?source=paste&values=1,2", host="evil.example")[0], 403)
        for m in ("POST", "PUT", "DELETE", "PATCH"):
            self.assertIn(self.get(q, method=m)[0], (403, 404, 405), m)
        self.assertEqual(self.get("/api/quant/other")[0], 404)
        self.assertEqual(self.get("/quant.js")[0], 200)


class DemoRule(unittest.TestCase):
    def bar(self, t, o, h, l, c):
        return [t, o, h, l, c, 1.0]

    def test_step_bar_is_a_port_of_the_replay_logic(self):
        self.assertEqual(aq.step_bar(1, 95, 105, (96, 97, 94, 96)), (95, "stop"))
        self.assertEqual(aq.step_bar(1, 95, 105, (94, 97, 93, 96)), (94, "stop-gap"))          # opens below the stop: fills at the open
        self.assertEqual(aq.step_bar(1, 95, 105, (106, 107, 105, 106)), (106, "target-gap"))
        self.assertEqual(aq.step_bar(1, 95, 105, (100, 106, 94, 100)), (95, "stop"))           # both reachable: the stop first
        self.assertEqual(aq.step_bar(1, 95, 105, (100, 106, 99, 100)), (105, "target"))
        self.assertEqual(aq.step_bar(-1, 105, 95, (104, 106, 103, 104)), (105, "stop"))
        self.assertIsNone(aq.step_bar(1, 95, 105, (100, 101, 99, 100)))

    def series(self, n=300, seed=1):
        rng = random.Random(seed)
        p, out = 100.0, []
        for i in range(n):
            o = p
            p = o * (1 + rng.gauss(0, 0.004))
            out.append(self.bar(i * 900, o, max(o, p) * 1.001, min(o, p) * 0.999, p))
        return out

    def test_entries_use_only_data_known_at_the_signal_bar_and_fill_at_the_next_open(self):
        bars = self.series(600, 3)
        base = aq.demo_trades(bars, {}, 0.0)
        self.assertGreater(len(base), 3)
        k = base[len(base) // 2]
        i = next(j for j, b in enumerate(bars) if b[0] == k["t"])
        alt = [list(b) for b in bars]
        for j in range(i, len(alt)):                              # change the fill bar and everything after it
            f = 1 + 0.01 * ((j % 5) - 2)
            alt[j][1:5] = [x * f for x in alt[j][1:5]]
        got = aq.demo_trades(alt, {}, 0.0)
        self.assertEqual([t for t in got if t["t"] < k["t"]], [t for t in base if t["t"] < k["t"]])      # earlier trades are untouched
        self.assertTrue(all(t["side"] in (1, -1) for t in base))

    def test_one_position_at_a_time_and_costs_lower_r(self):
        bars = self.series(900, 5)
        a = aq.demo_trades(bars, {}, 0.0)
        b = aq.demo_trades(bars, {}, 20.0)
        self.assertEqual(len(a), len(b))
        self.assertTrue(all(y["r"] < x["r"] for x, y in zip(a, b)))
        ts = [t["t"] for t in a]
        self.assertEqual(ts, sorted(ts))
        self.assertEqual(len(ts), len(set(ts)))
        self.assertTrue(all(t["reason"] in ("stop", "stop-gap", "target", "target-gap", "time stop") for t in a))

    def test_regime_at_entry_is_the_last_closed_hour(self):
        bars = self.series(600, 3)
        t = aq.demo_trades(bars, {}, 0.0)[0]["t"]
        hr = (t // 3600) * 3600 - 3600
        got = aq.demo_trades(bars, {hr: "RANGE"}, 0.0)[0]
        self.assertEqual(got["regime"], "RANGE")
        self.assertEqual(aq.demo_trades(bars, {hr + 3600: "RANGE"}, 0.0)[0]["regime"], "UNKNOWN")      # the hour still forming is never used


if __name__ == "__main__":
    unittest.main()
