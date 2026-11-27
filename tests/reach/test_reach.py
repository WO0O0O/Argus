"""Reach probabilities (D51): hand-checkable first-passage numbers, empirical touch rate on a tiny fixture, the 2026-10-01 floor, the view composition (radar edges, GEX only on request), the GET endpoint."""
import http.client
import json
import math
import os
import tempfile
import threading
import unittest

from app import candles as cd, reach as areach, server as srv
from src.alerts.feed import HARD_FLOOR_TS
from src.reach import model
from tests.app.test_server import FakeStore

FLOOR = 1790812800


def candle(h, l, c, t=0):
    return [t, c, h, l, c, 1.0]


class Probability(unittest.TestCase):
    def test_first_passage_by_hand(self):
        # sigma 1% per sqrt(hour), level 1% away: z = 1 for 1 h -> erfc(1/sqrt2) = 0.31731; 4 h: z = 0.5 -> 0.61708; 24 h: z = 0.2041 -> 0.8379
        self.assertAlmostEqual(model.reach_probability(0.01, 0.01, 1), 0.317311, places=5)
        self.assertAlmostEqual(model.reach_probability(0.01, 0.01, 4), 0.617075, places=5)
        self.assertAlmostEqual(model.reach_probability(0.01, 0.01, 24), math.erfc(0.2041241452 / math.sqrt(2)), places=9)
        self.assertAlmostEqual(model.reach_probability(0.02, 0.01, 1), 0.045500, places=5)       # z = 2: 2 * (1 - Phi(2)) = 0.0455

    def test_properties(self):
        self.assertEqual(model.reach_probability(0.0, 0.01, 1), 1.0)
        self.assertEqual(model.reach_probability(-0.01, 0.01, 1), model.reach_probability(0.01, 0.01, 1))      # symmetric, driftless
        self.assertGreater(model.reach_probability(0.01, 0.01, 4), model.reach_probability(0.01, 0.01, 1))
        self.assertLess(model.reach_probability(0.03, 0.01, 4), model.reach_probability(0.01, 0.01, 4))
        for bad in ((0.01, 0.0, 1), (0.01, -1.0, 1), (0.01, 0.01, 0), (float("nan"), 0.01, 1), (0.01, float("inf"), 1)):
            self.assertEqual(model.reach_probability(*bad), 0.0, bad)

    def test_realized_sigma_by_hand(self):
        closes = [100.0 if i % 2 == 0 else 101.0 for i in range(31)]            # 30 returns, +a and -a alternating, a = ln(1.01)
        a = math.log(1.01)
        self.assertAlmostEqual(model.realized_sigma_hour(closes), a * math.sqrt(30.0 / 29.0), places=9)
        self.assertIsNone(model.realized_sigma_hour(closes[:20]))                # fewer than 24 returns


class Empirical(unittest.TestCase):
    def test_up_by_hand(self):
        cs = [candle(h, 99.0, 100.0) for h in (100.0, 101.0, 100.0, 102.0, 100.0)]
        d = math.log(101.0 / 100.0)
        # 1 h: starts 0..3 look at the next high: 101 (hit), 100, 102 (hit), 100 -> 2 of 4
        self.assertEqual(model.empirical_touch(cs, d, "up", 1), {"rate": 0.5, "n": 4})
        # 2 h: starts 0..2 (a start needs 2 candles after it): max(101, 100), max(100, 102), max(102, 100) all reach 1% -> 3 of 3
        self.assertEqual(model.empirical_touch(cs, d, "up", 2), {"rate": 1.0, "n": 3})
        self.assertEqual(model.empirical_touch(cs, 0.05, "up", 2), {"rate": 0.0, "n": 3})
        self.assertEqual(model.empirical_touch(cs[:1], d, "up", 1), {"rate": None, "n": 0})

    def test_down_by_hand(self):
        cs = [candle(101.0, l, 100.0) for l in (99.0, 98.0, 99.0, 100.0)]
        d = abs(math.log(98.0 / 100.0))
        self.assertEqual(model.empirical_touch(cs, d, "down", 1), {"rate": 1 / 3.0, "n": 3})      # only the start whose next low is 98 reaches 2%

    def test_level_row(self):
        cs = [candle(h, 99.0, 100.0) for h in (100.0, 101.0, 100.0, 102.0, 100.0)]
        r = model.level_row({"label": "x", "price": 101.0}, 100.0, 0.01, cs)
        self.assertEqual((r["side"], round(r["distancePct"], 6)), ("above", 1.0))
        self.assertAlmostEqual(r["model"]["1h"], model.reach_probability(math.log(1.01), 0.01, 1), places=12)
        self.assertEqual(r["empirical"]["1h"], {"rate": 0.5, "n": 4})
        self.assertEqual(model.level_row({"label": "y", "price": 99.0}, 100.0, 0.01, cs)["side"], "below")

    def test_label_states_model_untested_no_edge(self):
        for w in ("MODEL PROBABILITY", "UNTESTED", "NO EDGE CLAIM"):
            self.assertIn(w, model.LABEL)


def klines(n, t0_s, price=60000.0, wiggle=0.004):
    rows = []
    for i in range(n):
        p = price * (1 + wiggle * (1 if i % 2 else -1))
        rows.append([(t0_s + i * 3600) * 1000, str(p), str(p * 1.003), str(p * 0.997), str(p), "10", 0, "0", 1, "0", "0", "0"])
    return json.dumps(rows).encode()


class Floor(unittest.TestCase):
    def test_constants_agree(self):
        self.assertEqual((model.FLOOR_TS, cd.FLOOR_TS), (HARD_FLOOR_TS, HARD_FLOOR_TS))

    def test_a_start_before_the_floor_is_clamped_and_early_rows_are_dropped(self):
        urls = []

        def fetch(url):
            urls.append(url)
            return klines(40, FLOOR - 10 * 3600)                    # the (fake) feed ignores startTime and returns rows from before the floor
        v = cd.CandlesView(fetch, now=lambda: float(FLOOR + 3600))
        code, d = v.get("BTCUSDT", "1h", 1000, since=FLOOR - 400 * 86400)
        self.assertEqual(code, 200)
        self.assertIn("startTime=%d" % (FLOOR * 1000), urls[0])
        self.assertTrue(all(r[0] >= FLOOR for r in d["candles"]))
        self.assertEqual(len(d["candles"]), 30)

    def test_the_ordinary_get_has_no_start_time(self):
        urls = []
        v = cd.CandlesView(lambda u: urls.append(u) or klines(5, FLOOR), now=lambda: float(FLOOR))
        v.get("BTCUSDT", "1h", 5)
        self.assertNotIn("startTime", urls[0])


class FakeChannels:
    def __init__(self, present=True):
        self.present = present

    def get(self, symbol):
        if not self.present:
            return {"present": False}
        return {"present": True, "channels": [
            {"tf": "1W", "tier": "STRONG", "score": 9.0, "top": 59000.0, "bottom": 58000.0},       # below price 60000: top edge 59000
            {"tf": "1D", "tier": "WEAK", "score": 2.0, "top": 62000.0, "bottom": 61000.0},        # above: bottom edge 61000
            {"tf": "5D", "tier": "MODERATE", "score": 5.0, "top": 60500.0, "bottom": 59500.0}]}   # inside: skipped


class FakeGex:
    def __init__(self):
        self.calls = 0

    def get(self, symbol, days):
        self.calls += 1
        return 200, {"ok": True, "gammaFlip": 63000.0, "callWall": {"strike": 65000.0}, "putWall": {"strike": 55000.0}}


class View(unittest.TestCase):
    def make(self, channels=None, n=60):
        self.now = [float(FLOOR + 20 * 86400)]
        t0 = int(self.now[0]) - n * 3600
        cv = cd.CandlesView(lambda u: klines(n, t0), now=lambda: self.now[0])
        self.gex = FakeGex()
        return areach.ReachView(cv, channels or FakeChannels(), self.gex, now=lambda: self.now[0])

    def test_levels_from_radar_edges_and_numbers(self):
        v = self.make()
        code, d = v.get("BTCUSDT")
        self.assertEqual((code, d["ok"], d["withGex"]), (200, True, False))
        labels = {lv["label"]: lv for lv in d["levels"]}
        self.assertEqual(sorted(labels), ["1D WEAK resistance (low edge)", "1W STRONG support (high edge)"])
        self.assertEqual((labels["1W STRONG support (high edge)"]["price"], labels["1W STRONG support (high edge)"]["side"]), (59000.0, "below"))
        self.assertEqual((labels["1D WEAK resistance (low edge)"]["price"], labels["1D WEAK resistance (low edge)"]["side"]), (61000.0, "above"))
        self.assertGreater(d["sigmaHour"], 0)
        self.assertEqual(self.gex.calls, 0)                                   # GEX (a Deribit call) only on request
        for lv in d["levels"]:
            self.assertTrue(0.0 <= lv["model"]["1h"] <= lv["model"]["4h"] <= lv["model"]["24h"] <= 1.0)
            self.assertEqual(set(lv["empirical"]), {"1h", "4h", "24h"})
        self.assertIn("UNTESTED", d["label"])
        self.assertTrue(d["since"] >= FLOOR)

    def test_gex_levels_only_when_asked_and_cache_60_s(self):
        v = self.make()
        _, d = v.get("BTCUSDT", True)
        self.assertEqual(sorted(lv["label"] for lv in d["levels"] if lv["src"] == "gex"), ["GEX call wall", "GEX flip", "GEX put wall"])
        self.assertEqual(self.gex.calls, 1)
        v.get("BTCUSDT", True)
        self.assertEqual(self.gex.calls, 1)
        self.now[0] += 61
        v.get("BTCUSDT", True)
        self.assertEqual(self.gex.calls, 2)

    def test_the_forming_hourly_candle_is_not_used_for_sigma_or_the_empirical_rate(self):
        now = float(FLOOR + 20 * 86400)
        cv = cd.CandlesView(lambda u: klines(60, int(now) - 1800 - 59 * 3600), now=lambda: now)        # the newest candle opened 30 minutes ago
        _, d = areach.ReachView(cv, FakeChannels(), FakeGex(), now=lambda: now).get("BTCUSDT")
        self.assertEqual((d["ok"], d["formingDropped"], d["candles"]), (True, True, 59))
        _, d2 = self.make().get("BTCUSDT")
        self.assertEqual((d2["formingDropped"], d2["candles"]), (False, 60))

    def test_a_failed_or_expired_gex_is_a_visible_note_not_a_silent_omission(self):
        class DeadGex:
            def get(self, symbol, days):
                return 200, {"ok": False, "expired": True, "error": "GEX data EXPIRED: 70 minutes old."}
        v = self.make()
        v._gex = DeadGex()
        _, d = v.get("BTCUSDT", True)
        self.assertTrue(any("GEX levels left out" in n and "EXPIRED" in n for n in d["notes"]))
        self.assertEqual([lv for lv in d["levels"] if lv["src"] == "gex"], [])
        _, d2 = self.make().get("BTCUSDT", False)
        self.assertEqual(d2["notes"], [])

    def test_no_radar_state_still_answers_and_too_few_candles_is_an_error(self):
        _, d = self.make(FakeChannels(present=False)).get("BTCUSDT")
        self.assertEqual((d["ok"], d["levels"]), (True, []))
        _, d = self.make(n=10).get("BTCUSDT")
        self.assertFalse(d["ok"])
        self.assertIn("Not enough", d["error"])


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        res = os.path.join(cls.tmp.name, "r.jsonl")
        open(res, "w").close()
        now = float(FLOOR + 20 * 86400)
        cv = cd.CandlesView(lambda u: klines(60, int(now) - 60 * 3600), now=lambda: now)
        cls.gex = FakeGex()
        rv = areach.ReachView(cv, FakeChannels(), cls.gex, now=lambda: now)
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "a.json")), candles=cv, reach=rv)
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

    def test_ok_and_whitelist(self):
        st, body = self.req("GET", "/api/reach?symbol=BTCUSDT")
        self.assertEqual((st, json.loads(body)["ok"]), (200, True))
        self.assertEqual(self.req("GET", "/api/reach?symbol=BTCUSDT&gex=1")[0], 200)
        for q in ("", "?gex=1", "?symbol=ETHUSDT", "?symbol=PAXGUSDT", "?symbol=BTCUSDT&gex=2", "?symbol=BTCUSDT&x=1", "?symbol=BTCUSDT&symbol=BTCUSDT", "?symbol=BTCUSDT&gex=1&gex=1"):
            self.assertEqual(self.req("GET", "/api/reach" + q)[0], 400, q)

    def test_get_only_and_gated(self):
        for m in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req(m, "/api/reach?symbol=BTCUSDT")[0], 405)
        self.assertIn(self.req("POST", "/api/reach")[0], (403, 404, 415))
        self.assertEqual(self.req("GET", "/api/reach?symbol=BTCUSDT", {"Host": "evil.example"})[0], 403)


class FrontEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = open(os.path.join(os.path.dirname(srv.__file__), "static", "app.js")).read()

    def test_table_is_labelled_model_untested_and_text_only(self):
        seg = self.js.split("// ---------- Chart tab")[1].split("// ---------- Journal tab")[0]
        self.assertIn("/api/reach?symbol=BTCUSDT", seg)
        self.assertIn("Model first-passage probability of touching", seg)          # the full label now sits in the section info icon (work order 8)
        self.assertIn("untested", seg.lower())
        self.assertIn("no edge claim", seg.lower())
        self.assertNotIn("innerHTML", seg)


if __name__ == "__main__":
    unittest.main()
