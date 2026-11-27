"""BTC GEX (D49): hand-checkable gamma numbers, flip, walls, top strikes, row validation, Pine text, the cached/stale view and the GET endpoint. No network (fake fetcher)."""
import calendar
import http.client
import json
import math
import os
import tempfile
import threading
import unittest

from app import gex as agex, server as srv
from src.gex import deribit, model
from tests.app.test_server import FakeStore

NOW = calendar.timegm((2026, 11, 25, 12, 0, 0))


def row(strike, typ, oi, iv=0.2, T=1.0):
    return {"strike": float(strike), "type": typ, "oi": float(oi), "iv": iv, "T": T, "days": T * 365.0}


class Gamma(unittest.TestCase):
    def test_atm_gamma_by_hand(self):
        # S = K = 100, sigma 0.2, T 1: d1 = 0.1, phi(0.1) = 0.39695255, gamma = phi / (100 * 0.2) = 0.019847628
        self.assertAlmostEqual(model.bs_gamma(100, 100, 0.2, 1.0), 0.019847628, places=8)

    def test_gex_per_one_percent_by_hand(self):
        # call, OI 10: 0.019847628 * 10 * 100^2 * 0.01 = 19.84763 ; the same put is the negative
        self.assertAlmostEqual(model.row_gex(row(100, "C", 10), 100), 19.84763, places=3)
        self.assertAlmostEqual(model.row_gex(row(100, "P", 10), 100), -19.84763, places=3)

    def test_otm_put_by_hand(self):
        # K 90, S 100: d1 = (ln(100/90) + 0.02) / 0.2 = 0.62680, phi = 0.327793, gamma = 0.0163897, GEX = -0.0163861 * 30 * 100 = -49.169
        self.assertAlmostEqual(model.row_gex(row(90, "P", 30), 100), -49.169, places=2)

    def test_degenerate_inputs_are_zero(self):
        for a in ((0, 100, .2, 1), (100, 0, .2, 1), (100, 100, 0, 1), (100, 100, .2, 0), (100, 100, .2, -1)):
            self.assertEqual(model.bs_gamma(*a), 0.0)


class Chain(unittest.TestCase):
    def setUp(self):
        self.rows = [row(100, "C", 10), row(90, "P", 30)]

    def test_net_at_spot_by_hand(self):
        self.assertAlmostEqual(model.net_gex(self.rows, 100), 19.84763 - 49.169, places=2)       # -29.32

    def test_flip_is_where_the_sum_changes_sign(self):
        # call 110 (OI 40) against put 90 (OI 40): at S=100 the call has the larger gamma (0.01859 vs 0.01639 by hand), at S=90 the put does (0.02205 vs 0.01478): the sum crosses zero between
        self.rows = [row(110, "C", 40), row(90, "P", 40)]
        self.assertGreater(model.net_gex(self.rows, 100.0), 0)
        self.assertLess(model.net_gex(self.rows, 90.0), 0)
        c = model.compute(self.rows, 100.0)
        flip = c["gammaFlip"]
        self.assertIsNotNone(flip)
        self.assertTrue(90 < flip < 100)
        self.assertLess(abs(model.net_gex(self.rows, flip)), 0.3)                                 # near zero, linear interpolation on a 0.5% grid
        below, above = model.net_gex(self.rows, flip * 0.97), model.net_gex(self.rows, flip * 1.03)
        self.assertTrue((below < 0) != (above < 0))
        self.assertLess(abs(flip - 100) / 100, 0.2)

    def test_walls_and_top_strikes(self):
        rows = [row(100, "C", 10), row(110, "C", 50), row(120, "C", 5), row(90, "P", 30), row(80, "P", 5), row(100, "P", 2)]
        c = model.compute(rows, 100.0, top_n=3)
        self.assertEqual(c["callWall"]["strike"], 110.0)
        self.assertEqual(c["putWall"]["strike"], 90.0)
        self.assertEqual(len(c["top"]), 3)
        nets = [abs(t["net"]) for t in c["top"]]
        self.assertEqual(nets, sorted(nets, reverse=True))
        s100 = [t for t in model.compute(rows, 100.0, top_n=10)["top"] if t["strike"] == 100.0][0]
        self.assertAlmostEqual(s100["net"], model.row_gex(rows[0], 100) + model.row_gex(rows[5], 100), places=9)       # calls and puts of one strike are summed
        self.assertAlmostEqual(s100["call"] + s100["put"], s100["net"], places=9)

    def test_all_calls_has_no_put_wall_and_no_flip(self):
        c = model.compute([row(100, "C", 10), row(110, "C", 4)], 100.0)
        self.assertIsNone(c["putWall"])
        self.assertIsNone(c["gammaFlip"])
        self.assertEqual(c["callWall"]["strike"], 100.0)

    def test_expiry_filter(self):
        rows = [row(100, "C", 10, T=10 / 365.0), row(110, "C", 50, T=100 / 365.0)]
        self.assertEqual(model.compute(rows, 100.0, max_days=30)["n"], 1)
        self.assertEqual(model.compute(rows, 100.0)["n"], 2)
        self.assertFalse(model.compute(rows, 100.0, max_days=1)["ok"])

    def test_the_assumption_and_unit_are_in_the_result(self):
        c = model.compute(self.rows, 100.0)
        self.assertIn("ASSUMED", c["assumption"])
        self.assertIn("calls positive, puts negative", c["assumption"])
        self.assertIn("untested", c["assumption"])


def inst(name, oi=10.0, iv=60.0, spot=60000.0):
    return {"instrument_name": name, "open_interest": oi, "mark_iv": iv, "estimated_delivery_price": spot, "creation_timestamp": NOW * 1000}


CHAIN = [inst("BTC-25DEC26-60000-C"), inst("BTC-25DEC26-55000-P", oi=40.0), inst("BTC-26MAR27-70000-C", oi=100.0), inst("BTC-26MAR27-50000-P", oi=20.0)]


class Rows(unittest.TestCase):
    def test_name_parsing(self):
        self.assertEqual(model.parse_name("BTC-26MAR27-40000-C"), (calendar.timegm((2027, 3, 26, 8, 0, 0)), 40000.0, "C"))
        for bad in ("ETH-26MAR27-40000-C", "BTC-31FEB27-1-C", "BTC-26XXX27-1-C", "BTC-26MAR27-40000-X", "BTC-26MAR27-C", "", None, 5):
            self.assertIsNone(model.parse_name(bad), bad)

    def test_validation_drops_bad_rows(self):
        bad = [inst("BTC-25DEC26-60000-C", oi=0), inst("BTC-25DEC26-61000-C", iv=1.0), inst("BTC-25DEC26-62000-C", iv=900.0), inst("BTC-25NOV26-60000-C"),
               {"instrument_name": "BTC-25DEC26-63000-C", "open_interest": "x", "mark_iv": 60, "estimated_delivery_price": 60000}, "junk", inst("BTC-25DEC26-64000-C", spot=-1)]
        spot, asof, rows = model.rows_from_summary(bad + [CHAIN[0]], NOW)
        self.assertEqual([r["strike"] for r in rows], [60000.0])
        self.assertEqual((spot, asof), (60000.0, float(NOW)))
        self.assertAlmostEqual(rows[0]["days"], (calendar.timegm((2026, 12, 25, 8, 0, 0)) - NOW) / 86400.0, places=6)
        self.assertAlmostEqual(rows[0]["iv"], 0.6)

    def test_pine_text(self):
        spot, _, rows = model.rows_from_summary(CHAIN, NOW)
        c = model.compute(rows, spot)
        p = model.pine(c, "asof test")
        self.assertTrue(p.startswith("//@version=5"))
        self.assertIn("untested", p)
        self.assertIn('hline(%d, "Call wall"' % round(c["callWall"]["strike"]), p)
        self.assertEqual(p.count("GEX strike"), len(c["top"]))
        self.assertEqual(model.pine({"ok": False}), "")


class Fetcher:
    def __init__(self, fail=False):
        self.calls, self.fail = [], fail

    def __call__(self, url):
        self.calls.append(url)
        if self.fail:
            raise RuntimeError("down")
        return json.dumps({"result": CHAIN}).encode()


class View(unittest.TestCase):
    def test_cache_5_minutes_stale_flag_and_filters_share_one_fetch(self):
        now = [float(NOW)]
        f = Fetcher()
        v = agex.GexView(f, now=lambda: now[0])
        c, a = v.get("BTC", "all")
        c2, b = v.get("BTC", "30")
        self.assertEqual((c, c2, len(f.calls), a["n"], b["n"], a["stale"]), (200, 200, 1, 4, 2, False))
        self.assertTrue(f.calls[0].startswith("https://www.deribit.com/api/v2/public/get_book_summary_by_currency?"))
        now[0] += 299
        v.get("BTC", "all")
        self.assertEqual(len(f.calls), 1)
        now[0] += 2
        v.get("BTC", "all")
        self.assertEqual(len(f.calls), 2)
        f.fail = True
        now[0] += 400
        code, d = v.get("BTC", "all")
        self.assertEqual((code, d["stale"], d["ok"]), (200, True, True))
        self.assertIn("failed", d["warning"])
        v.get("BTC", "all")
        self.assertEqual(len(f.calls), 3)                          # 10 s negative cache: a dead feed is not retried on every request

    def test_data_older_than_60_minutes_is_expired_and_has_no_levels(self):
        now = [float(NOW)]
        f = Fetcher()
        v = agex.GexView(f, now=lambda: now[0])
        v.get("BTC", "all")
        f.fail = True
        now[0] += 3500
        code, d = v.get("BTC", "all")
        self.assertEqual((code, d["ok"], d["stale"]), (200, True, True))
        now[0] += 200                                              # 3700 s old
        code, d = v.get("BTC", "all")
        self.assertEqual((code, d["ok"], d.get("expired")), (200, False, True))
        self.assertNotIn("top", d)
        self.assertNotIn("gammaFlip", d)
        self.assertIn("EXPIRED", d["error"])

    def test_the_lock_is_not_held_during_the_fetch_single_flight(self):
        inner = []

        class Reentrant(Fetcher):
            def __call__(s, url):
                inner.append(v.get("BTC", "all"))                  # would deadlock if the lock were held; must not start a second fetch
                return Fetcher.__call__(s, url)
        f = Reentrant()
        v = agex.GexView(f, now=lambda: float(NOW))
        code, d = v.get("BTC", "all")
        self.assertEqual((code, d["ok"], len(f.calls), inner[0][0]), (200, True, 1, 502))

    def test_forward_fallbacks_are_counted_and_reported(self):
        good = dict(inst("BTC-25DEC26-60000-C"), underlying_price=60300.0)
        missing = inst("BTC-25DEC26-61000-C")                                   # no underlying_price at all
        absurd = dict(inst("BTC-25DEC26-62000-C"), underlying_price=1.0)
        spot, _, rows = model.rows_from_summary([good, missing, absurd], NOW)
        self.assertEqual([r["fb"] for r in rows], [False, True, True])
        c = model.compute(rows, spot)
        self.assertEqual((c["forwardFallbacks"], c["n"]), (2, 3))
        self.assertEqual(model.compute(rows, spot, max_days=1)["ok"], False)

    def test_forward_ratio_is_used_for_gamma(self):
        _, _, rows = model.rows_from_summary([dict(inst("BTC-26MAR27-70000-C"), underlying_price=61800.0)], NOW)
        self.assertAlmostEqual(rows[0]["fr"], 1.03, places=6)
        r = row(70000, "C", 10)
        r2 = dict(r, fr=1.03)
        self.assertAlmostEqual(model.row_gex(r2, 60000.0), model.bs_gamma(61800.0, 70000, 0.2, 1.0) * 10 * 60000.0 ** 2 * 0.01, places=6)
        _, _, rows2 = model.rows_from_summary([dict(inst("BTC-26MAR27-70000-C"), underlying_price=1.0)], NOW)
        self.assertEqual(rows2[0]["fr"], 1.0)                      # an absurd forward falls back to no adjustment

    def test_a_refresh_stuck_for_180_s_is_declared_dead_and_replaced(self):
        now = [float(NOW)]
        f = Fetcher()
        v = agex.GexView(f, now=lambda: now[0])
        v._inflight = (999, now[0])                                    # a fetch that started now and never returns
        code, d = v.get("BTC", "all")
        self.assertEqual((code, f.calls), (502, []))            # busy and nothing cached: no second fetch
        now[0] += 181
        code, d = v.get("BTC", "all")
        self.assertEqual((code, d["ok"], len(f.calls)), (200, True, 1))
        self.assertIsNone(v._inflight)

    def test_a_replaced_job_finishing_late_neither_clears_the_marker_nor_overwrites_the_cache(self):
        now = float(NOW)
        holder = {}

        def fetch(url):
            # while this (old) job runs, the watchdog replaced it: a newer job owns the marker and has already cached newer data
            holder["v"]._inflight = (77, now + 500)
            holder["v"]._raw = {"at": now + 400, "spot": 1.0, "asof": None, "rows": [], "marker": "newer"}
            return json.dumps({"result": CHAIN}).encode()
        v = agex.GexView(fetch, now=lambda: now)
        holder["v"] = v
        v.get("BTC", "all")
        self.assertEqual(v._inflight, (77, now + 500))
        self.assertEqual(v._raw["marker"], "newer")

    def test_first_failure_is_502(self):
        v = agex.GexView(Fetcher(fail=True), now=lambda: float(NOW))
        self.assertEqual(v.get("BTC", "all")[0], 502)

    def test_label_and_assumption_present(self):
        _, d = agex.GexView(Fetcher(), now=lambda: float(NOW)).get("BTC", "all")
        self.assertIn("CONTEXT, UNTESTED", d["label"])
        self.assertIn("ASSUMED", d["assumption"])
        self.assertIn("hline(", d["pine"])

    def test_deribit_url_is_fixed_and_rejects_bad_shapes(self):
        self.assertTrue(deribit.URL.startswith("https://www.deribit.com/api/v2/public/"))
        for raw in (b"[]", b"{}", b'{"result": []}', b'{"result": 5}'):
            with self.assertRaises(ValueError):
                deribit.fetch_summary(lambda url, r=raw: r)


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        res = os.path.join(cls.tmp.name, "r.jsonl")
        open(res, "w").close()
        cls.f = Fetcher()
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "a.json")), gex=agex.GexView(cls.f, now=lambda: float(NOW)))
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

    def test_ok_and_whitelists(self):
        st, body = self.req("GET", "/api/gex?symbol=BTC")
        d = json.loads(body)
        self.assertEqual((st, d["ok"], d["days"]), (200, True, "all"))
        self.assertEqual(json.loads(self.req("GET", "/api/gex?symbol=BTC&days=30")[1])["n"], 2)
        n = len(self.f.calls)
        for q in ("", "?days=30", "?symbol=ETH", "?symbol=BTC&days=7", "?symbol=BTC&days=all&x=1", "?symbol=BTC&symbol=BTC", "?symbol=BTC&days=30&days=30", "?symbol=../../x"):
            self.assertEqual(self.req("GET", "/api/gex" + q)[0], 400, q)
        self.assertEqual(len(self.f.calls), n)

    def test_get_only_and_gated(self):
        for m in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req(m, "/api/gex?symbol=BTC")[0], 405)
        self.assertIn(self.req("POST", "/api/gex")[0], (403, 404, 415))
        self.assertEqual(self.req("GET", "/api/gex?symbol=BTC", {"Host": "evil.example"})[0], 403)


class FrontEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = open(os.path.join(os.path.dirname(srv.__file__), "static", "app.js")).read()

    def test_overlay_toggle_pine_box_and_label(self):
        seg = self.js.split("// ---------- Chart tab")[1].split("// ---------- Journal tab")[0]
        self.assertIn('createPriceLine({ price: l.price', seg)
        self.assertIn('function gexLines', seg)
        self.assertIn('days: "30"', seg)
        self.assertIn("/api/gex?symbol=BTC", seg)
        self.assertIn('h("textarea"', seg)
        self.assertIn("readonly", seg)
        self.assertIn("context, untested", seg.lower())
        self.assertNotIn("innerHTML", seg)


class LineMerge(unittest.TestCase):
    def run_js(self, g):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        js = open(os.path.join(os.path.dirname(srv.__file__), "static", "app.js")).read()
        fn = js[js.index("  function fmtK(p)"):js.index("  function ctGexApply")]
        prog = "function isNum(x){return typeof x==='number'&&isFinite(x);}\n" + fn + "\nconsole.log(JSON.stringify(gexLines(%s)));" % json.dumps(g)
        out = subprocess.run([node, "-e", prog], capture_output=True, text=True, timeout=30)
        self.assertEqual(out.returncode, 0, out.stderr)
        return json.loads(out.stdout)

    def test_levels_on_the_same_strike_become_one_line_and_there_are_at_most_three(self):
        lines = self.run_js({"ok": True, "gammaFlip": 67071.65, "callWall": {"strike": 60000}, "putWall": {"strike": 60000}, "top": [{"strike": 58000}] * 5})
        self.assertEqual([l["title"] for l in lines], ["GEX 67.1k flip", "GEX 60k: call+put wall"])
        three = self.run_js({"ok": True, "gammaFlip": 63000, "callWall": {"strike": 65000}, "putWall": {"strike": 55000}, "top": []})
        self.assertEqual([l["title"] for l in three], ["GEX 63k flip", "GEX 65k call wall", "GEX 55k put wall"])
        self.assertEqual(self.run_js({"ok": False}), [])


if __name__ == "__main__":
    unittest.main()
