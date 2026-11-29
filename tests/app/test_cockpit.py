"""Cockpit phase 1 (work order 7, decision D46): /api/candles (GET, whitelists, bounds, cache, fake fetcher, no network), /api/strategies and its loader (whitelist, symlinks),
vendored chart library route, strict CSP unchanged, new navigation (4 tabs, research pages under Lab, none deleted), JS source checks."""
import http.client
import json
import os
import re
import tempfile
import threading
import unittest

from app import candles as cd, channels, server as srv, strategies as sv
from tests.app.test_server import FakeStore

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
STATIC = os.path.join(ROOT, "app", "static")


def klines(n=5, t0=1_700_000_000_000, step=60_000):
    return json.dumps([[t0 + i * step, "100.0", "101.0", "99.0", "100.5", "12.5", t0 + i * step + 59999, "0", 1, "0", "0", "0"] for i in range(n)]).encode()


class Fetch:
    def __init__(self, data=None, fail=False):
        self.calls, self.data, self.fail = [], data if data is not None else klines(), fail

    def __call__(self, url):
        self.calls.append(url)
        if self.fail:
            raise RuntimeError("down")
        return self.data


class CandlesView(unittest.TestCase):
    def test_parse_validates_rows(self):
        raw = json.dumps([[1000000, "1", "2", "0.5", "1.5", "3"], [2000000, "1", "0.9", "0.5", "1.5", "3"], [3000000, "x", "2", "1", "1", "1"], "junk", [4000000, "1", "2", "1", "1", "-1"]]).encode()
        self.assertEqual(cd.parse_klines(raw, "1m", 0), [[1000, 1.0, 2.0, 0.5, 1.5, 3.0]])
        with self.assertRaises(ValueError):
            cd.parse_klines(b"{}", "1m", 0)

    def test_cache_30_seconds_and_url_is_fixed_host(self):
        now = [1000.0]
        f = Fetch()
        v = cd.CandlesView(f, now=lambda: now[0])
        c1, b1 = v.get("BTCUSDT", "1m", 5)
        c2, b2 = v.get("BTCUSDT", "1m", 5)
        self.assertEqual((c1, c2, len(f.calls), b2["cached"]), (200, 200, 1, True))
        self.assertTrue(f.calls[0].startswith("https://api.binance.com/api/v3/klines?"))
        self.assertIn("symbol=BTCUSDT", f.calls[0])
        now[0] += 31
        v.get("BTCUSDT", "1m", 5)
        self.assertEqual(len(f.calls), 2)
        v.get("PAXGUSDT", "1m", 5)
        self.assertEqual(len(f.calls), 3)

    def test_failure_first_time_is_502_and_later_serves_flagged_stale(self):
        now = [1000.0]
        f = Fetch(fail=True)
        v = cd.CandlesView(f, now=lambda: now[0])
        code, body = v.get("BTCUSDT", "1h", 5)
        self.assertEqual((code, body["ok"]), (502, False))
        f.fail = False
        now[0] += 11                                   # past the 10 s negative cache
        v.get("BTCUSDT", "1h", 5)
        f.fail = True
        now[0] += 100
        code, body = v.get("BTCUSDT", "1h", 5)
        self.assertEqual((code, body["stale"], body["ok"]), (200, True, True))
        self.assertIn("failed", body["warning"])

    def test_failed_feed_is_not_retried_for_10_seconds(self):
        now = [1000.0]
        f = Fetch(fail=True)
        v = cd.CandlesView(f, now=lambda: now[0])
        for _ in range(5):
            self.assertEqual(v.get("BTCUSDT", "1m", 5)[0], 502)
        self.assertEqual(len(f.calls), 1)
        now[0] += 11
        v.get("BTCUSDT", "1m", 5)
        self.assertEqual(len(f.calls), 2)

    def test_eviction_keeps_the_newest_entries_and_their_stale_fallback(self):
        now = [1000.0]
        f = Fetch()
        v = cd.CandlesView(f, now=lambda: now[0])
        v.get("BTCUSDT", "1m", 1)                       # the oldest key
        for i in range(2, cd.MAX_KEYS + 2):
            now[0] += 1
            v.get("BTCUSDT", "1m", i)
        self.assertEqual(len(v._cache), cd.MAX_KEYS)
        self.assertNotIn(("BTCUSDT", "1m", 1, None), v._cache)
        self.assertIn(("BTCUSDT", "1m", cd.MAX_KEYS + 1, None), v._cache)
        f.fail = True
        now[0] += 100
        code, body = v.get("BTCUSDT", "1m", cd.MAX_KEYS + 1)      # newest key still has its stale fallback after eviction
        self.assertEqual((code, body["stale"]), (200, True))

    def test_whitelists(self):
        v = cd.CandlesView(Fetch())
        self.assertTrue(v.valid("BTCUSDT", "4h", 1000))
        for bad in (("ETHUSDT", "1m", 5), ("BTCUSDT", "3m", 5), ("BTCUSDT", "1m", 0), ("BTCUSDT", "1m", 1001), ("BTCUSDT&x=1", "1m", 5)):
            self.assertFalse(v.valid(*bad), bad)
        self.assertEqual(set(cd.SYMBOLS), set(channels.SYMBOLS))

    def test_module_uses_only_the_guarded_fetch_helper(self):
        src = open(cd.__file__).read()
        self.assertIn("from src.brief import net", src)
        self.assertNotIn("urlopen", src)
        self.assertNotIn("http://", src)
        self.assertEqual(len(re.findall(r"https://", src.replace("https://api.binance.com/api/v3/klines", ""))), 0)


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        res = os.path.join(cls.tmp.name, "results.jsonl")
        open(res, "w").close()
        cls.fetch = Fetch()
        cls.sdir = os.path.join(cls.tmp.name, "strategies")
        os.makedirs(cls.sdir)
        with open(os.path.join(cls.sdir, "alpha.md"), "w") as fh:
            fh.write("# Alpha\nStatus: UNTESTED\n\n## Entry rules\n- one **bold**\n")
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "a.json")), candles=cd.CandlesView(cls.fetch), strategies=sv.StrategiesView(cls.sdir))
        cls.port = cls.server.server_address[1]
        cls.th = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.th.start()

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
        return r.status, dict(r.getheaders()), body

    def test_candles_ok_and_csp_unchanged(self):
        st, hd, body = self.req("GET", "/api/candles?symbol=BTCUSDT&tf=1m&limit=3")
        d = json.loads(body)
        self.assertEqual((st, d["ok"], len(d["candles"]), d["candles"][0][0]), (200, True, 5, 1_700_000_000))
        csp = hd["Content-Security-Policy"]
        self.assertIn("script-src 'self'", csp)
        self.assertIn("connect-src 'self'", csp)
        self.assertNotIn("unsafe", csp)
        self.assertNotIn("http", csp)

    def test_candles_rejects_bad_queries(self):
        n = len(self.fetch.calls)
        for q in ("", "?symbol=BTCUSDT", "?tf=1m", "?symbol=ETHUSDT&tf=1m", "?symbol=BTCUSDT&tf=2m", "?symbol=BTCUSDT&tf=1m&limit=0", "?symbol=BTCUSDT&tf=1m&limit=1001",
                  "?symbol=BTCUSDT&tf=1m&limit=-1", "?symbol=BTCUSDT&tf=1m&limit=1e3", "?symbol=BTCUSDT&symbol=PAXGUSDT&tf=1m", "?symbol=BTCUSDT&tf=1m&x=1", "?symbol=BTCUSDT&tf=1m&limit=" + "9" * 30):
            self.assertEqual(self.req("GET", "/api/candles" + q)[0], 400, q)
        self.assertEqual(len(self.fetch.calls), n)               # nothing reached the network

    def test_candles_get_only_and_gated(self):
        for m in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req(m, "/api/candles?symbol=BTCUSDT&tf=1m")[0], 405)
        self.assertEqual(self.req("POST", "/api/candles")[0] in (403, 404, 415), True)
        self.assertEqual(self.req("GET", "/api/candles?symbol=BTCUSDT&tf=1m", {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.req("GET", "/api/candles?symbol=BTCUSDT&tf=1m", {"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_strategies_endpoint(self):
        st, _, body = self.req("GET", "/api/strategies")
        d = json.loads(body)
        self.assertEqual((st, d["present"], d["files"][0]["file"], d["files"][0]["labels"]), (200, True, "alpha.md", ["UNTESTED"]))
        self.assertEqual(self.req("GET", "/api/strategies?file=../../etc/passwd")[0], 400)
        self.assertEqual(self.req("POST", "/api/strategies")[0] in (403, 404, 415), True)

    def test_vendor_library_served_and_nothing_else_under_vendor(self):
        st, hd, body = self.req("GET", "/vendor/lightweight-charts.js")
        self.assertEqual(st, 200)
        self.assertIn("5.3.0", body.decode())
        self.assertIn("javascript", hd["Content-Type"])
        st2, hd2, body2 = self.req("GET", "/vendor/lightweight-charts-drawing.js")
        self.assertEqual((st2, len(body2)), (200, 226723))
        self.assertIn("javascript", hd2["Content-Type"])
        for p in ("/vendor/", "/vendor/VENDOR.md","/vendor/lightweight-charts.LICENSE", "/vendor/../app.py", "/app/static/vendor/lightweight-charts.standalone.production.js"):
            self.assertEqual(self.req("GET", p)[0], 404, p)


class StrategiesLoader(unittest.TestCase):
    def test_real_strategy_files_exist_and_carry_status_and_gaps(self):
        d = sv.StrategiesView().get()
        names = [f["file"] for f in d["files"]]
        self.assertEqual(names, ["breakout_retest.md", "channel_dip_buy.md"])
        for f in d["files"]:
            self.assertTrue(f["status"])
            self.assertIn("Owner to fill", f["text"])
        self.assertIn("TESTED-FAILED", d["files"][1]["labels"])
        self.assertEqual(d["files"][0]["labels"], ["UNTESTED"])

    def test_whitelist_symlink_size_and_missing_dir(self):
        with tempfile.TemporaryDirectory() as t:
            ok = os.path.join(t, "good_one.md")
            open(ok, "w").write("# Good\nStatus: UNTESTED\n")
            open(os.path.join(t, "Bad Name.md"), "w").write("# x")
            open(os.path.join(t, "..hidden.md"), "w").write("# x")
            open(os.path.join(t, "note.txt"), "w").write("# x")
            open(os.path.join(t, "big.md"), "w").write("x" * (sv.MAX_BYTES + 1))
            outside = os.path.join(t, "outside_target")
            open(outside, "w").write("secret")
            os.symlink(outside, os.path.join(t, "link.md"))
            os.makedirs(os.path.join(t, "dir.md"))
            self.assertEqual([f["file"] for f in sv.StrategiesView(t).get()["files"]], ["good_one.md"])
        self.assertFalse(sv.StrategiesView("/nonexistent/zz").get()["present"])


class FrontEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = open(os.path.join(STATIC, "app.js")).read()
        cls.html = open(os.path.join(STATIC, "index.html")).read()

    def test_news_front_page_wiring(self):
        seg = self.js.split("// ---------- News front page")[1].split("function loadNews")[0]
        for needle in ("TOP STORIES", "LATEST", "Math.pow(0.5, ageH / 3)", "1.15", "720", "1440", "ALL STORIES", "FRONT PAGE", "sourceName", "Escape", "Macro & rates", "Bitcoin", "Institutional & ETFs", "Geopolitics", "Hacks & security", "Regulation", "More ("):
            self.assertIn(needle, seg, needle)
        for bad in ("innerHTML", "insertAdjacentHTML", "href", "eval(", "fetch("):
            self.assertNotIn(bad, seg, bad)
        self.assertIn('NW.view === "table"', seg)                                  # the dense table stays as an option, and the keyboard keys only act there
        css = open(os.path.join(STATIC, "app.css")).read()
        for needle in ("#0b0b0c", "nfdrawer", "repeat(3, minmax(0,1fr))", "max-width:1399px", "max-width:899px"):
            self.assertIn(needle, css, needle)

    def test_four_top_tabs_in_order_and_chart_is_default(self):
        nav = self.html.split('<nav id="tabs">')[1].split("</nav>")[0]
        self.assertEqual(re.findall(r'data-tab="(\w+)"', nav), ["chart", "news", "strategies", "lab"])
        self.assertIn('tab = "chart";', self.js)

    def test_every_research_page_is_still_reachable_under_lab(self):
        lab = self.html.split('<nav id="labnav"')[1].split("</nav>")[0]
        subs = re.findall(r'data-tab="(\w+)"', lab)
        old = ["overview", "runs", "periods", "conditions", "compare", "costs", "alerts", "channels", "brief", "journal", "method"]
        self.assertEqual(sorted(subs), sorted(old + ["forward", "replay", "quant"]))              # the 11 old pages (3 of them folded under the hidden ARCHIVE group) plus the two new Lab sections
        arch = lab.split('id="labarch"')[1]
        self.assertEqual(sorted(re.findall(r'data-tab="(\w+)"', arch)), ["alerts", "brief", "channels"])       # folded, never deleted
        for g in ("JOURNAL", "FORWARD LOGS", "RESEARCH", "QUANT", "COSTS", "METHOD", "REPLAY", "ARCHIVE"):
            self.assertIn(g, lab)
        for s in subs:
            self.assertIn('id="view-%s"' % s, self.html)
            self.assertIn('"%s"' % s, re.search(r"var LAB_TABS = \[[^\]]*\]", self.js).group(0))
        self.assertIn("Bench strategies", lab)
        self.assertNotIn(">Strategies<", lab)                      # no name clash with the new Strategies tab

    def test_scripts_are_local_and_the_page_has_no_external_url(self):
        self.assertEqual(re.findall(r'<script src="([^"]+)"', self.html), ["/vendor/lightweight-charts.js", "/vendor/lightweight-charts-drawing.js", "/replay.js", "/quant.js", "/app.js"])
        self.assertNotIn("http://", self.html)
        self.assertNotIn("https://", self.html)
        self.assertNotIn("cdn", (self.html + self.js).lower())

    def test_chart_code_is_text_only_get_only_and_has_the_overlay_hook(self):
        seg = self.js.split("// ---------- Chart tab")[1].split("// ---------- Journal tab")[0]            # chart, news and strategies code
        for bad in ("innerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "XMLHttpRequest", "WebSocket", "EventSource", "sendBeacon", "method:", "POST", "href"):
            self.assertNotIn(bad, seg, bad)
        self.assertIn("window.TradeChart = { setOverlay: setOverlay }", seg)
        self.assertEqual(len(re.findall(r"fetch\(", seg)), 1)          # the candles call (a GET); everything else goes through the shared api() helper
        self.assertIn('fetch("/api/candles?symbol="', seg)

    def test_drawing_tools_wired_saved_per_symbol_and_wrapped(self):
        seg = self.js.split("// ---------- Chart tab")[1].split("// ---------- Journal tab")[0]
        for kind in ("horizontal-line", '"ray"', "trend-line", '"rectangle"', "fib-retracement", '"text"'):
            self.assertIn(kind, seg)
        self.assertIn('"trade.drawings." + sym', seg)
        for call in ("localStorage.setItem", "localStorage.getItem", "new LD.DrawingManager"):
            i = seg.index(call)
            self.assertIn("try {", seg[max(0, i - 200):i], call)           # every storage and manager call sits in a try block
        calls = [m.start() for m in re.finditer(r"window\.localStorage\.", seg)]
        self.assertEqual(len(calls), 7)                                          # drawings (get, set), the panel open state (get, set) and the layout prefs (get, set, remove); nothing else is stored
        for i in calls:
            self.assertIn("try {", seg[max(0, i - 260):i], seg[i:i + 60])           # every call sits in a try block
        self.assertEqual(sorted(set(re.findall(r"localStorage\.(?:get|set)Item\(([^,)]*)", seg))), ['"trade.panel." + key', '"trade.pref." + k', "ctStoreKey(CT.sym"])
        self.assertEqual(re.findall(r"CT_SYMS = CT_SYMS_ALL\.slice\(0, 1\)", seg), ["CT_SYMS = CT_SYMS_ALL.slice(0, 1)"])     # BTC only in the UI for now

    def test_resizable_panel_grip_limits_reset_and_collapse(self):
        seg = self.js.split("// ---------- Chart tab")[1].split("// ---------- Journal tab")[0]
        for needle in ('"pointerdown"', '"pointermove"', '"pointerup"', '"dblclick"', "setPointerCapture", "CT_PANEL_MIN = 260", "window.innerWidth * 0.5",
                       'ctPrefSet("panelw"', 'ctPrefSet("paneloff"', "CT.chart.resize(", 'class: "ctgrip"', "Hide panel"):
            self.assertIn(needle, seg, needle)
        css = open(os.path.join(STATIC, "app.css")).read()
        self.assertIn("var(--panelw)", css)
        self.assertIn(".ctwrap.nopanel", css)

    def test_panel_width_clamp_and_prefs_run_under_node(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        a = self.js.index("  var CT_PANEL_DEF")
        b = self.js.index("  function ctApplyLayout")
        prog = ("var window = { innerWidth: 1600, localStorage: { getItem: function () { throw new Error('denied'); }, setItem: function () { throw new Error('denied'); } } };\n" + self.js[a:b] +
                "\nconsole.log(JSON.stringify([ctClampPanel(100), ctClampPanel(5000), ctClampPanel(500), ctPrefGet('x'), ctPrefSet('x', 1) === undefined]));")
        r = subprocess.run([node, "-e", prog], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout), [260, 800, 500, None, True])

    def test_vendored_chart_library_is_pinned(self):
        import hashlib
        raw = open(os.path.join(STATIC, "vendor", "lightweight-charts.standalone.production.js"), "rb").read()
        self.assertEqual(len(raw), 198600)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), "338a625ece52c5b85fb026e222dad5d0f365f745060afbfae96bda91636142e9")

    def test_vendored_drawing_library_is_pinned_and_clean(self):
        import hashlib
        d = os.path.join(STATIC, "vendor")
        raw = open(os.path.join(d, "lightweight-charts-drawing-0.9.0.umd.js"), "rb").read()
        self.assertEqual(len(raw), 226723)
        self.assertEqual(hashlib.sha256(raw).hexdigest(), "292dd5bfd709d6c1ecb48c32a91962458f1192442a15f3745ae44ec66a55473e")
        txt = raw.decode("utf-8")
        for bad in ("eval(", "new Function", "innerHTML", "fetch(", "XMLHttpRequest", "import(", "localStorage", "document.write", "WebSocket"):
            self.assertNotIn(bad, txt, bad)
        self.assertTrue(os.path.exists(os.path.join(d, "lightweight-charts-drawing.LICENSE")))
        self.assertIn("292dd5bf", open(os.path.join(d, "VENDOR.md")).read())

    def test_feed_and_radar_failures_are_visible_not_blank(self):
        self.assertIn("CANDLE FEED PROBLEM", self.js)
        self.assertIn("CANDLE FEED STALE", self.js)
        self.assertIn("Radar not running", self.js)
        self.assertIn("decision D42", self.js)
        self.assertIn("did not load", self.js)

    def test_terse_labels_keep_the_full_disclaimers_in_the_dom(self):
        seg = self.js.split("// ---------- Chart tab")[1].split("// ---------- Journal tab")[0]
        # compact visible text
        for short in ('s: "Radar stale"', '"Macro"', '" · next: "', '"Px"', '"Δ%"', '"1h/4h/24h"', 'text: "ⓘ"', "ctChip("):
            self.assertIn(short, seg, short)
        # the long wording (honesty labels, sign assumption, sources, not-research) is still there, as hover text and click-open text
        for long in ("Radar STALE: no update for", "Is scripts/sr_radar.py running?", "Context, untested.", "The dealer sign is an assumption", "not research output", "Untested, no edge claim",
                     "Rule-based macro brief (not a forecast)", "Unvalidated port", "Live display from Binance spot (not Vantage prices)"):
            self.assertIn(long.lower(), seg.lower(), long)
        self.assertIn("title: text", seg)                                   # the info icon carries the text as a tooltip
        self.assertIn('class: "infopop hidden", text: info', seg)           # and as DOM text that a click reveals
        self.assertNotIn("Radar STALE: no update for\" +", seg.split("s: \"Radar stale\"")[0])

    def test_strategies_render_has_no_links_or_html(self):
        seg = self.js.split("function mdLine")[1].split("function renderStrategies")[0]
        self.assertNotIn("href", seg)
        self.assertNotIn("innerHTML", seg)

    def test_auto_zones_by_span_boundaries_and_manual_override(self):
        import shutil
        import subprocess
        seg = self.js.split("// ---------- Chart tab")[1].split("// ---------- Journal tab")[0]
        self.assertIn("subscribeVisibleTimeRangeChange", seg)
        self.assertIn("setTimeout(function () { ctApplyAuto(range); }, 250)", seg)             # debounced
        self.assertIn("auto: true", seg)                                                         # on by default
        self.assertIn("CT.auto = false; CT.tfs[tf] = e.target.checked", seg)                    # a manual checkbox switches Auto off
        self.assertIn("CT.auto = true; ctAutoUi()", seg)                                          # one click back to Auto
        self.assertIn("TIER_RANK[c.tier] >= CT.minTier", seg)                                    # the min-tier filter is kept
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        fn = self.js[self.js.index("  function autoTfs"):self.js.index("  function ctAutoUi")]
        day = 86400
        cases = {3 * day: ["1D"], 3 * day + 1: ["1D", "5D"], 21 * day: ["1D", "5D"], 22 * day: ["5D", "1W"], 122 * day: ["5D", "1W"], 123 * day: ["1W", "1M"], 730 * day: ["1W", "1M"], 731 * day: ["1M", "1Y"]}
        prog = fn + "\nvar c = %s; var out = {}; Object.keys(c).forEach(function (k) { out[k] = autoTfs(Number(k)); }); console.log(JSON.stringify(out));" % json.dumps({str(k): 0 for k in cases})
        r = subprocess.run([node, "-e", prog], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)
        got = json.loads(r.stdout)
        for k, want in cases.items():
            self.assertEqual(got[str(k)], want, k)

    def test_news_markers_default_and_aggregation(self):
        self.assertIn("ni: { data: null, on: true, min: 0 }", self.js)          # D56a: the default is "Big only" (min 0 = only stories flagged big)
        self.assertIn("nm >= 1 && nm <= 3 ? nm : 0;", self.js)
        self.assertIn('["big", "Big only (default)"], ["1", "≥ 1"], ["2", "≥ 2"], ["3", "≥ 3"]', self.js)  # the magnitude selector is still there
        seg = self.js.split("function ctNiMarkers")[1].split("function ctNiDraw")[0]
        for needle in ('k = t + ":" + s.direction', "niMarkSize(w)", "a.rows[0].id", "a.rows.slice(0, 3)", '" more"'):
            self.assertIn(needle, seg)
        self.assertEqual(seg.count("list.push("), 1)  # one push per aggregated bar/direction, not per story

    def test_news_front_gutter_css(self):
        css = open(os.path.join(STATIC, "app.css")).read()
        self.assertIn("#view-news.active .nffront { padding:8px 28px 18px;", css)
        self.assertIn("max-width:35%", css)
        self.assertIn("@media (max-width:640px) { #view-news.active .nffront { padding:8px 16px", css)

    def test_node_syntax(self):
        import shutil
        import subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node not installed")
        r = subprocess.run([node, "--check", os.path.join(STATIC, "app.js")], capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr)


if __name__ == "__main__":
    unittest.main()
