"""Channels tab: the /api/channels endpoint (GET only, gated like every other route), the state-file validator, and the front-end wiring."""
import http.client
import json
import os
import re
import tempfile
import threading
import unittest

from app import channels as ch
from app import server as srv
from app.data import Store
from tests.app.test_server import FakeStore

NOW = 1_800_000_000


def good_state(**over):
    st = {"version": 1, "updatedTs": NOW - 20, "updatedUtc": "2027-01-15 08:00:00Z", "symbol": "BTCUSDT", "price": 61000.5, "priceTs": NOW - 30, "feedOk": True, "feedMessage": "",
          "asia": {"startHour": 0, "endHour": 8, "mutedNow": False}, "debounceMinutes": 120, "contextText": "RSI(14) 1h 40 | 1d 45. Daily: below EMA50 (-2.0%), above EMA200 (+9.0%).",
          "channels": [
              {"id": "1W:60500.00:59800.00", "tf": "1W", "top": 60500.0, "bottom": 59800.0, "score": 9.5, "tier": "STRONG", "base": 9.0, "confluence": 0.5, "pivots": 3, "touches": 12, "strength": 72, "lastPivotTs": NOW - 86400 * 20, "calcTs": NOW - 86400},
              {"id": "1D:62000.00:62000.00", "tf": "1D", "top": 62000.0, "bottom": 62000.0, "score": 1.0, "tier": "WEAK", "base": 1.0, "confluence": 0.0, "pivots": 1, "touches": 2, "strength": 21, "lastPivotTs": NOW - 86400 * 3, "calcTs": NOW - 86400}],
          "candles": [[NOW - 900 * (5 - i), 61000.0 + i, 61010.0 + i, 60990.0 + i, 61005.0 + i] for i in range(5)], "candleSeconds": 900,
          "alerts": [{"utc": "2027-01-15 07:00:00Z", "bar_ts": NOW - 3600, "kind": "TOUCH", "tf": "1W", "tier": "STRONG", "score": 9.5, "top": 60500.0, "bottom": 59800.0, "direction": "long",
                      "edge": 60500.0, "price": 60510.0, "muted": True, "late": False, "text": "SR RADAR | <b>x</b>"}], "dailyThrough": NOW - 86400, "evidence": "INFORMATION"}
    st.update(over)
    return st


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.state_path = os.path.join(cls.tmp.name, "state.json")
        res = os.path.join(cls.tmp.name, "results.jsonl")
        open(res, "w").close()
        cls.view = ch.ChannelsView(cls.state_path, now=lambda: NOW)
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "analysis.json")), channels=cls.view)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def put(self, obj):
        with open(self.state_path, "w") as fh:
            fh.write(obj if isinstance(obj, str) else json.dumps(obj))

    def get(self, path="/api/channels", headers=None, host="default", method="GET", body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            c.putheader("Host", "127.0.0.1:%d" % self.port if host == "default" else host)
            for k, v in (headers or {}).items():
                c.putheader(k, v)
            c.putheader("Content-Length", str(len(body or b"")))
            c.endheaders(body)
            r = c.getresponse()
            raw = r.read()
            try:
                return r.status, json.loads(raw.decode() or "null")
            except ValueError:
                return r.status, raw
        finally:
            c.close()

    def test_missing_state_file_says_how_to_start_the_radar(self):
        if os.path.exists(self.state_path):
            os.remove(self.state_path)
        st, j = self.get()
        self.assertEqual(st, 200)
        self.assertFalse(j["present"])
        self.assertIn("scripts/sr_radar.py", j["message"])

    def test_good_state_is_served_validated_and_fresh(self):
        self.put(good_state())
        st, j = self.get()
        self.assertEqual(st, 200)
        self.assertTrue(j["present"])
        self.assertFalse(j["stale"])
        self.assertEqual(j["ageSeconds"], 20)
        self.assertEqual(j["price"], 61000.5)
        self.assertEqual([c["tf"] for c in j["channels"]], ["1W", "1D"])
        c = j["channels"][0]
        self.assertEqual((c["score"], c["tier"], c["pivots"], c["touches"], c["lastPivotTs"]), (9.5, "STRONG", 3, 12, NOW - 86400 * 20))
        self.assertEqual(len(j["candles"]), 5)
        self.assertEqual(j["alerts"][0]["muted"], True)
        self.assertEqual(j["evidence"], "INFORMATION")
        self.assertIn("Alert only", j["note"])

    def test_stale_when_the_radar_stopped(self):
        self.put(good_state(updatedTs=NOW - 600))
        j = self.get()[1]
        self.assertTrue(j["stale"])
        self.assertEqual(j["ageSeconds"], 600)

    def test_corrupt_wrong_version_and_oversize_files_are_handled(self):
        for body in ("{not json", "[]", json.dumps({"version": 2}), ""):
            self.put(body)
            st, j = self.get()
            self.assertEqual(st, 200, body)
            self.assertFalse(j["present"], body)
        self.put(" " * (ch.MAX_BYTES + 10))
        self.assertFalse(self.get()[1]["present"])

    def test_bad_fields_are_dropped_or_bounded_never_trusted(self):
        s = good_state()
        s["channels"] = [{"tf": "9Z", "top": 1, "bottom": 0, "score": 1}, {"tf": "1D", "top": 1.0, "bottom": 2.0, "score": 1}, {"tf": "1D", "top": "x", "bottom": 1, "score": 1},
                         {"tf": "1D", "top": 5.0, "bottom": 4.0, "score": 3.0, "tier": "<script>", "pivots": "7", "id": "x" * 500}] + s["channels"]
        s["candles"] = [[1, 2, 3], [1, 2, 3, 4, "x"], [1, 5, 4, 4, 4], [NOW, 10.0, 12.0, 9.0, 11.0]]
        s["alerts"][0]["text"] = "y" * 9000
        s["price"] = "NaN"
        self.put(s)
        j = self.get()[1]
        self.assertEqual(len(j["channels"]), 3)                                   # the three malformed ones are gone
        weird = [c for c in j["channels"] if c["top"] == 5.0][0]
        self.assertEqual((weird["tier"], weird["pivots"], len(weird["id"])), ("WEAK", 0, 60))
        self.assertEqual(j["candles"], [[float(NOW), 10.0, 12.0, 9.0, 11.0]])
        self.assertEqual(len(j["alerts"][0]["text"]), 2500)
        self.assertIsNone(j["price"])

    def test_nan_in_the_file_cannot_break_the_json_response(self):
        self.put('{"version":1,"updatedTs":%d,"price":NaN,"channels":[],"candles":[],"alerts":[]}' % NOW)
        st, j = self.get()
        self.assertEqual(st, 200)
        self.assertIsNone(j["price"])

    def test_get_only_no_parameters_and_the_usual_gates(self):
        self.put(good_state())
        self.assertEqual(self.get("/api/channels?x=1")[0], 400)
        self.assertEqual(self.get("/api/channels?")[0], 200)
        self.assertEqual(self.get("/api/channels/extra")[0], 404)
        for m in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            self.assertIn(self.get("/api/channels", method=m, body=b"{}")[0], (404, 405), m)
        self.assertEqual(self.get(host="evil.com")[0], 403)
        self.assertEqual(self.get(headers={"Origin": "http://evil.com"})[0], 403)
        self.assertEqual(self.get(headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.get(headers={"Sec-Fetch-Site": "same-origin"})[0], 200)

    def gold_path(self):
        d = os.path.join(self.tmp.name, "PAXGUSDT")
        os.makedirs(d, exist_ok=True)
        return os.path.join(d, "state.json")

    def put_gold(self, **over):
        st = good_state(symbol="PAXGUSDT", price=3611.19, unit="USDT per troy ounce (token)", decimals=2, **over)
        with open(self.gold_path(), "w") as fh:
            fh.write(json.dumps(st))

    def test_symbol_parameter_selects_the_gold_state_file(self):
        self.put(good_state())
        self.put_gold(marketNote="Spot gold is closed now")
        j = self.get("/api/channels?symbol=PAXGUSDT")[1]
        self.assertTrue(j["present"])
        self.assertEqual((j["symbol"], j["price"], j["decimals"], j["marketClosed"]), ("PAXGUSDT", 3611.19, 2, False))
        self.assertIn("Spot gold", j["marketNote"])
        self.assertEqual([x["id"] for x in j["symbols"]], ["BTCUSDT", "PAXGUSDT"])
        self.assertTrue(all(x["present"] for x in j["symbols"]))
        b = self.get("/api/channels?symbol=BTCUSDT")[1]
        self.assertEqual((b["symbol"], b["price"], b["decimals"]), ("BTCUSDT", 61000.5, 0))
        self.assertEqual(self.get("/api/channels")[1]["symbol"], "BTCUSDT")           # no parameter: BTC, as before

    def test_missing_gold_state_says_how_to_start_it_and_still_lists_the_symbols(self):
        self.put(good_state())
        if os.path.exists(self.gold_path()):
            os.remove(self.gold_path())
        j = self.get("/api/channels?symbol=PAXGUSDT")[1]
        self.assertFalse(j["present"])
        self.assertIn("--symbol gold", j["message"])
        self.assertEqual(len(j["symbols"]), 2)
        self.assertFalse([x for x in j["symbols"] if x["id"] == "PAXGUSDT"][0]["present"])

    def test_only_whitelisted_symbols_and_one_parameter_are_accepted_no_path_is_built_from_the_request(self):
        self.put(good_state())
        for bad in ("symbol=../../etc/passwd", "symbol=btcusdt", "symbol=", "symbol=PAXGUSDT&symbol=BTCUSDT", "symbol=PAXGUSDT&x=1", "x=1", "symbol", "symbol=NQ", "symbol=%2e%2e%2fstate"):
            self.assertEqual(self.get("/api/channels?" + bad)[0], 400, bad)

    def test_a_state_file_for_another_symbol_is_refused(self):
        self.put_gold()
        with open(self.gold_path(), "w") as fh:
            fh.write(json.dumps(good_state()))                                  # BTC content in the gold slot
        j = self.get("/api/channels?symbol=PAXGUSDT")[1]
        self.assertFalse(j["present"])
        self.assertIn("another symbol", j["message"])

    def test_market_closed_flag_is_passed_through_and_a_closed_market_is_not_stale_while_the_radar_runs(self):
        self.put(good_state(marketClosed=True, marketNote="Market closed; reopens 2027-01-18 06:00:00Z."))
        j = self.get()[1]
        self.assertTrue(j["marketClosed"])
        self.assertFalse(j["stale"])
        self.assertTrue(j["feedOk"])

    def test_price_age_is_shown_and_an_old_price_under_a_closed_flag_is_suspect(self):
        self.put(good_state(marketClosed=True, priceTs=NOW - 7200))
        j = self.get()[1]
        self.assertEqual(j["priceAgeSeconds"], 7200)
        self.assertFalse(j["closedPriceSuspect"])
        self.put(good_state(marketClosed=True, priceTs=NOW - 4 * 86400))
        self.assertTrue(self.get()[1]["closedPriceSuspect"])
        self.put(good_state(marketClosed=False, priceTs=NOW - 4 * 86400))
        self.assertFalse(self.get()[1]["closedPriceSuspect"])               # only a closed claim is judged this way
        self.put(good_state(marketClosed=True, closedOverride=True))
        self.assertTrue(self.get()[1]["closedOverride"])
        self.put(good_state(marketClosed=True, priceTs=None))
        j = self.get()[1]
        self.assertIsNone(j["priceAgeSeconds"])
        self.assertFalse(j["closedPriceSuspect"])

    def test_decimals_are_bounded(self):
        self.put(good_state(decimals=99))
        self.assertEqual(self.get()[1]["decimals"], 4)
        self.put(good_state(decimals=-3))
        self.assertEqual(self.get()[1]["decimals"], 0)

    def test_the_app_symbol_table_equals_the_radar_symbol_config(self):
        from src.radar import symbols as sy
        self.assertEqual(set(ch.SYMBOLS), set(sy.SYMBOLS))
        for sid, (label, sub) in ch.SYMBOLS.items():
            self.assertEqual(sub, sy.SYMBOLS[sid].subdir)
        self.assertEqual(ch.DEFAULT_SYMBOL, sy.DEFAULT)

    def test_default_view_gold_path_is_under_the_radar_folder(self):
        v = ch.ChannelsView()
        self.assertTrue(v.paths["PAXGUSDT"].endswith(os.path.join("data", "alerts", "radar", "PAXGUSDT", "state.json")))

    def test_serving_the_page_does_not_modify_the_state_file(self):
        self.put(good_state())
        before = os.stat(self.state_path)
        for _ in range(3):
            self.get()
        after = os.stat(self.state_path)
        self.assertEqual((before.st_mtime_ns, before.st_size), (after.st_mtime_ns, after.st_size))

    def test_default_view_points_at_the_radar_state_file_and_not_elsewhere(self):
        v = ch.ChannelsView()
        self.assertTrue(v.path.endswith(os.path.join("data", "alerts", "radar", "state.json")))


class FrontEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        static = os.path.join(os.path.dirname(srv.__file__), "static")
        with open(os.path.join(static, "app.js")) as fh:
            cls.js = fh.read()
        with open(os.path.join(static, "index.html")) as fh:
            cls.html = fh.read()
        with open(os.path.join(static, "app.css")) as fh:
            cls.css = fh.read()

    def test_tab_button_section_and_route_exist(self):
        self.assertIn('data-tab="channels"', self.html)
        self.assertIn('id="view-channels"', self.html)
        self.assertIn('"channels"', re.search(r"var TABS = \[[^\]]*\]", self.js).group(0))
        self.assertIn('api("/api/channels?symbol="', self.js)

    def test_toggles_for_every_timeframe_and_a_minimum_score_filter(self):
        self.assertIn('var CH_TFS = ["1D", "5D", "1W", "1M", "1Y"]', self.js)
        self.assertIn("Minimum score", self.js)
        self.assertIn("c.score >= CH.min", self.js)

    def test_clicking_a_channel_shows_timeframe_score_touches_and_age(self):
        body = self.js[self.js.index("function showChannelDetail"):self.js.index("function channelChart")]
        for need in ("metric(\"Timeframe\"", "metric(\"Score\"", "metric(\"Touches\"", "metric(\"Age\""):
            self.assertIn(need, body)
        self.assertIn('addEventListener("click"', self.js[self.js.index("function channelChart"):])

    def test_chart_is_svg_built_from_dom_calls_with_no_inline_style_or_markup_injection(self):
        chunk = self.js[self.js.index("// ---------- Channels tab"):self.js.index('// ---------- "what is proven"')]
        for bad in ("innerHTML", "setAttribute(\"style\"", "style=", "eval(", "document.write", "fetch(\"/api/run", "method: \"POST\""):
            self.assertNotIn(bad, chunk)
        self.assertIn('sv("svg"', chunk)
        self.assertIn("setInterval(function", chunk)
        self.assertIn("clearInterval", self.js)                                       # the refresh timer is stopped when the tab is left

    def test_symbol_selector_exists_and_matches_the_server_whitelist(self):
        self.assertIn('"aria-label": "Market"', self.js[self.js.index("// ---------- Channels tab"):])
        self.assertIn('var CH_SYMBOLS = [{ id: "BTCUSDT"', self.js)
        self.assertIn('{ id: "PAXGUSDT"', self.js)
        self.assertIn("encodeURIComponent(asked)", self.js)
        self.assertIn("MARKET CLOSED (not a stale feed)", self.js)
        self.assertIn("no strategy study exists for gold", self.js)

    def test_css_classes_used_by_the_chart_exist(self):
        for cls in ("chn", "tf1D", "tf5D", "tf1W", "tf1M", "tf1Y", "cbu", "cbd", "pl"):
            self.assertIn(cls, self.css)


if __name__ == "__main__":
    unittest.main()
