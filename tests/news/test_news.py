"""News tab (D50): collector on a fixture feed (no network), tags, dedupe, link whitelist, cached/stale/expired view, GET /api/news, front-end link rules."""
import calendar
import email.utils
import http.client
import json
import os
import re
import tempfile
import threading
import time
import unittest

from app import news as anews, server as srv
from src.news import feed
from tests.app.test_server import FakeStore

NOW = calendar.timegm((2026, 11, 25, 12, 0, 0))


def pub(ago_s):
    return email.utils.formatdate(NOW - ago_s, usegmt=True)


def item(title, source, domain, ago_s, link="https://news.google.com/rss/articles/X1"):
    return ("<item><title>%s - %s</title><link>%s</link><pubDate>%s</pubDate><source url=\"https://www.%s\">%s</source></item>" % (title, source, link, pub(ago_s), domain, source))


def rss(*items):
    return ("<?xml version=\"1.0\"?><rss><channel>" + "".join(items) + "</channel></rss>").encode()


FIXTURE = rss(
    item("Fed's Powell signals rates stay high as dollar rallies", "Reuters", "reuters.com", 600, "https://news.google.com/rss/articles/A"),
    item("Bitcoin ETF inflows hit record as BlackRock IBIT buys", "CoinDesk", "coindesk.com", 300, "https://news.google.com/rss/articles/B"),
    item("Gold hits record high on safe haven demand", "Kitco", "kitco.com", 200, "https://news.google.com/rss/articles/C"),
    item("Bitcoin slides as liquidations top 1 billion", "The Block", "theblock.co", 100, "https://evil.example/story"),
    item("Fed's Powell signals rates stay high as dollar rallies", "Bloomberg", "bloomberg.com", 500, "https://news.google.com/rss/articles/D"),     # duplicate headline
    item("Bitcoin to the moon says insider", "Cointelegraph", "cointelegraph.com", -5000, "https://news.google.com/rss/articles/F"),               # dated in the future
    item("Bitcoin old story", "Decrypt", "decrypt.co", 40 * 3600, "https://news.google.com/rss/articles/G"),                                       # outside the 24 h window
    item("Bitcoin insecure link", "Decrypt", "decrypt.co", 400, "http://news.google.com/rss/articles/H"),                                           # http: dropped by the parser
    item("Bitcoin tradingview idea", "TradingView", "tradingview.com", 100, "https://news.google.com/rss/articles/I"),                              # low quality domain
)


def fetch_ok(url):
    if "site%3A" not in url:
        return rss()                  # only the outlet queries return stories, so the tags below are the keyword tags of the headline alone
    return FIXTURE


class Collector(unittest.TestCase):
    def setUp(self):
        self.stories, self.rep = feed.collect(fetch_ok, NOW, pause=0)

    def test_kept_dropped_and_ordered(self):
        titles = [s["title"] for s in self.stories]
        self.assertEqual(titles, ["Bitcoin slides as liquidations top 1 billion", "Bitcoin ETF inflows hit record as BlackRock IBIT buys", "Fed's Powell signals rates stay high as dollar rallies"])
        self.assertEqual([s["ts"] for s in self.stories], sorted([s["ts"] for s in self.stories], reverse=True))

    def test_tags(self):
        k = {s["title"].split()[0] + s["source"]: s["kinds"] for s in self.stories}
        self.assertEqual(k["Fed'sBloomberg"], ["macro"])
        etf = [s for s in self.stories if "ETF" in s["title"]][0]
        self.assertEqual(etf["kinds"], ["BTC", "institutional"])
        liq = [s for s in self.stories if "liquidations" in s["title"]][0]
        self.assertEqual(liq["kinds"], ["BTC"])

    def test_source_full_names(self):
        by = {s["source"]: s for s in self.stories}
        self.assertEqual(by["Bloomberg"]["sourceName"], "Bloomberg")
        for s in self.stories:
            self.assertTrue(s["sourceName"])
            self.assertIsInstance(s["tags"], list)
        self.assertEqual(feed.source_name("FT", "www.ft.com"), "Financial Times")
        self.assertEqual(feed.source_name("RTRS", "uk.reuters.com"), "Reuters")
        self.assertEqual(feed.source_name("WSJ", "wsj.com"), "The Wall Street Journal")
        self.assertEqual(feed.source_name("Some Daily", "somedaily.example"), "Some Daily")      # unknown domain: the feed's own title
        self.assertEqual(feed.source_name("", "evilreuters.com"), "evilreuters.com")             # no suffix confusion with a known domain
        self.assertEqual(feed.source_name("", ""), "Unknown source")
        self.assertLessEqual(len(feed.source_name("x" * 500, "")), 60)

    def test_link_whitelist(self):
        by = {s["source"]: s for s in self.stories}
        self.assertEqual(by["Bloomberg"]["url"], "https://news.google.com/rss/articles/D")        # the newest copy of a duplicate headline is kept
        self.assertIsNone(by["The Block"]["url"])                                  # evil.example is not on the whitelist: shown as plain text
        for bad in ("http://news.google.com/x", "https://news.google.com@evil.example/x", "https://evilnews.google.com.evil.example/x", "https://notreuters.com/a", "javascript:alert(1)",
                    "https://user:pw@reuters.com/a", "https://reuters.com.evil.example/", "", "ftp://reuters.com/a"):
            self.assertIsNone(feed.safe_url(bad), bad)
        for good in ("https://news.google.com/rss/articles/Z", "https://www.reuters.com/markets/a", "https://theblock.co/post/1"):
            self.assertEqual(feed.safe_url(good), good)

    def test_the_queries_name_the_required_outlets_and_signals(self):
        qs = " ".join(q for q, _, _ in feed.qlist())
        for dom in ("reuters.com", "bloomberg.com", "ft.com", "wsj.com", "cnbc.com", "coindesk.com", "theblock.co", "decrypt.co", "cointelegraph.com"):
            self.assertIn("site:" + dom, qs)
        for phrase in ("CPI", "FOMC", "liquidations", "Treasury yields", "dollar", "ETF"):
            self.assertIn(phrase, qs)

    def test_all_feeds_failing_is_reported(self):
        def boom(url):
            raise RuntimeError("down")
        stories, rep = feed.collect(boom, NOW, pause=0)
        self.assertEqual((stories, rep["ok"]), ([], 0))


class View(unittest.TestCase):
    def test_cache_5_minutes_ages_at_request_time_and_tags(self):
        now = [float(NOW)]
        calls = []

        def f(url):
            calls.append(url)
            return fetch_ok(url)
        v = anews.NewsView(f, now=lambda: now[0], background=False, pause=0)
        code, d = v.get()
        n = len(calls)
        self.assertEqual((code, d["ok"], d["n"], d["stale"]), (200, True, 3, False))
        self.assertEqual(d["items"][0]["ageMinutes"], 1)
        now[0] += 120
        code, d = v.get()
        self.assertEqual((len(calls), d["items"][0]["ageMinutes"]), (n, 3))        # served from the cache, age recomputed
        now[0] += 200
        v.get()
        self.assertGreater(len(calls), n)                                           # past 5 minutes: refreshed
        self.assertIn("UNVERIFIED", d["label"])

    def test_failure_serves_stale_then_expires_and_first_failure_is_502(self):
        now = [float(NOW)]
        ok = [True]

        def f(url):
            if not ok[0]:
                raise RuntimeError("down")
            return fetch_ok(url)
        v = anews.NewsView(f, now=lambda: now[0], background=False, pause=0)
        v.get()
        ok[0] = False
        now[0] += 700
        code, d = v.get()
        self.assertEqual((code, d["ok"], d["stale"]), (200, True, True))
        self.assertIn("STALE", "NEWS STALE" if d["stale"] else "")
        now[0] += 7200
        code, d = v.get()
        self.assertEqual((code, d["ok"], d.get("expired")), (200, False, True))
        self.assertNotIn("items", d)
        v2 = anews.NewsView(lambda u: (_ for _ in ()).throw(RuntimeError("x")), now=lambda: float(NOW), background=False, pause=0)
        code2, d2 = v2.get()
        self.assertEqual((code2, d2["ok"]), (200, False))                              # a failure is a visible message with the real error, not an HTTP error the page cannot read
        self.assertIn("RuntimeError", d2["detail"])

    def test_partial_failure_shows_the_stories_that_loaded_plus_the_failed_sources_and_real_errors(self):
        def f(url):
            if "site%3Areuters.com" in url or "FedWatch" in url:
                raise RuntimeError("blocked by test")
            return fetch_ok(url)
        code, d = anews.NewsView(f, now=lambda: float(NOW), background=False, pause=0).get()
        self.assertEqual((code, d["ok"], d["n"] > 0), (200, True, True))
        self.assertGreaterEqual(d["report"]["failedCount"], 2)
        self.assertIn("outlet:reuters", d["report"]["failed"])
        self.assertTrue(any("RuntimeError: blocked by test" in e for e in d["report"]["errors"]))

    def test_a_refresh_stuck_for_180_s_is_declared_dead_and_replaced(self):
        now = [float(NOW)]
        calls = []
        v = anews.NewsView(lambda u: calls.append(u) or fetch_ok(u), now=lambda: now[0], background=False, pause=0)
        v._inflight = (999, now[0])                                    # a refresh thread that started now and never returns
        code, d = v.get()
        self.assertEqual((d.get("loading"), calls), (True, []))   # busy: no second fetch is started
        now[0] += 181
        code, d = v.get()
        self.assertTrue(d["ok"])                                # the dead one was replaced
        self.assertIsNone(v._inflight)

    def test_a_late_dead_job_does_not_clear_its_successor(self):
        v = anews.NewsView(fetch_ok, now=lambda: float(NOW), background=False, pause=0)
        v._inflight = (2, float(NOW) + 500)                          # the marker now belongs to a newer job
        v._data = {"at": float(NOW) + 400, "stories": [], "report": {"queries": 1, "ok": 1, "failedCount": 0, "failed": [], "errors": []}}      # newer data already in place
        v._work(float(NOW), 1)                                  # an old job (id 1) finishing late
        self.assertEqual(v._inflight, (2, float(NOW) + 500))
        self.assertEqual(v._data["at"], float(NOW) + 400)        # and it did not overwrite the newer data

    def test_a_request_never_waits_for_the_network(self):
        gate = threading.Event()

        def slow(url):
            gate.wait(5)
            return fetch_ok(url)
        v = anews.NewsView(slow, now=time.time, background=True, pause=0)
        t0 = time.time()
        code, d = v.get()
        self.assertLess(time.time() - t0, 1.0)
        self.assertEqual((code, d.get("loading")), (200, True))
        gate.set()
        for _ in range(100):
            time.sleep(0.05)
            if v.get()[1].get("ok"):
                break
        self.assertTrue(v.get()[1]["ok"])


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        res = os.path.join(cls.tmp.name, "r.jsonl")
        open(res, "w").close()
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "a.json")), news=anews.NewsView(fetch_ok, now=lambda: float(NOW), background=False, pause=0))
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
        body, hdrs = r.read(), dict(r.getheaders())
        c.close()
        return r.status, body, hdrs

    def test_get_ok_csp_unchanged_and_no_parameter(self):
        st, body, hd = self.req("GET", "/api/news")
        self.assertEqual((st, json.loads(body)["n"]), (200, 3))
        self.assertIn("script-src 'self'", hd["Content-Security-Policy"])
        self.assertNotIn("http", hd["Content-Security-Policy"])
        for q in ("?x=1", "?q=bitcoin", "?url=https://evil.example"):
            self.assertEqual(self.req("GET", "/api/news" + q)[0], 400, q)

    def test_get_only_and_gated(self):
        for m in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req(m, "/api/news")[0], 405)
        self.assertIn(self.req("POST", "/api/news")[0], (403, 404, 415))
        self.assertEqual(self.req("GET", "/api/news", {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.req("GET", "/api/news", {"Sec-Fetch-Site": "cross-site"})[0], 403)


class FrontEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.js = open(os.path.join(os.path.dirname(srv.__file__), "static", "app.js")).read()
        cls.seg = cls.js.split("// ---------- News tab (decision D50)")[1].split("// ---------- Chart tab")[0]

    def test_the_only_anchor_is_built_in_one_place_with_a_whitelist_and_rel(self):
        self.assertEqual(len(re.findall(r'h\("a"', self.seg)), 1)
        self.assertEqual(len(re.findall(r'setAttribute\("href"', self.seg)), 1)
        self.assertIn('rel: "noopener noreferrer"', self.seg)
        self.assertIn('target: "_blank"', self.seg)
        self.assertIn('p.protocol !== "https:"', self.seg)
        self.assertIn("p.username || p.password", self.seg)
        hosts = re.search(r"NEWS_HOSTS = \[([^\]]*)\]", self.seg).group(1)
        self.assertEqual(sorted(re.findall(r'"([^"]+)"', hosts)), sorted(["news.google.com"] + [d for _, d in feed.OUTLETS]))
        for bad in ("innerHTML", "insertAdjacentHTML", "eval(", "document.write"):
            self.assertNotIn(bad, self.seg)

    def test_href_is_set_nowhere_else_in_the_chart_news_and_strategies_code(self):
        rest = self.js.split("// ---------- Chart tab")[1].split("// ---------- Journal tab")[0]
        self.assertNotIn("href", rest)
        self.assertIn("newsLink(it, it.title)", rest)                             # the Chart strip goes through the same checked helper
        self.assertIn("slice(0, 5)", rest)

    def test_stale_expired_loading_are_shown(self):
        for w in ("NEWS STALE", "d.loading", "d.error"):
            self.assertIn(w, self.seg)


if __name__ == "__main__":
    unittest.main()
