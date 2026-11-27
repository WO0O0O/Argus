"""Brief tab: the /api/brief endpoint (GET only, no parameter, gated like every route), the file validator, parity with the forward-log table code, and the front-end wiring."""
import calendar
import http.client
import json
import os
import re
import tempfile
import threading
import unittest

from app import brief as bv
from app import server as srv
from src.brief import forward, run as brief_run
from tests.app.test_server import FakeStore

NOW = calendar.timegm((2026, 11, 24, 10, 0, 0))
TODAY = "2026-11-24"


def write(path, obj):
    with open(path, "w") as fh:
        fh.write(obj if isinstance(obj, str) else json.dumps(obj))


def comp(mapped=1):
    return {"value": 0.5, "mapped": mapped, "available": True, "as_of": "2026-11-23", "detail": "d", "rule": "r"}


def make_day(base, day=TODAY, items=None, narrative=None, label="BULLISH"):
    d = os.path.join(base, day)
    os.makedirs(d, exist_ok=True)
    write(os.path.join(d, "score.json"), {"version": "v1", "total": 3, "max_abs": 7, "label": label, "confidence": "MEDIUM", "available": 7, "components": {k: comp() for k in bv.ORDER},
                                          "disclaimer": "Not a forecast"})
    write(os.path.join(d, "metrics.json"), {"asof_utc": day + "T08:00:00Z", "prices": {"BTC": {"ok": True, "price": 60000.0, "prev_close": 61000.0, "change_vs_prev_close": -0.016, "note": ""}},
                                            "events": {"covered": True, "today": [{"label": "CPI", "release_utc": day + "T12:30:00Z"}], "tomorrow": []}, "funding": {"avg9": 0.00005},
                                            "levels": {"BTC": {"ok": True, "price": 60000.0, "stale": False, "above": [{"tf": "1W", "tier": "STRONG", "top": 62000, "bottom": 61000, "distance_pct": 2.5}], "below": [], "inside": []}}})
    write(os.path.join(d, "items.json"), {"items": items if items is not None else [
        {"title": "Bitcoin falls", "source": "Reuters", "url": "https://news.google.com/rss/articles/A", "published_utc": day + "T07:00:00Z", "age_h": 1.0, "tags": ["btc"], "rank": 3, "trusted_source": True},
        {"title": "evil", "source": "x", "url": "javascript:alert(1)", "published_utc": day, "tags": [], "rank": 9},
        {"title": "http only", "source": "x", "url": "http://insecure.example/a", "published_utc": day, "tags": [], "rank": 9}]})
    if narrative is not None:
        write(os.path.join(d, "brief.md"), narrative)
    write(os.path.join(d, "summary.md"), "# summary")
    return d


class View(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.base = self.t.name
        self.addCleanup(self.t.cleanup)

    def view(self):
        return bv.BriefView(self.base, now=lambda: NOW)

    def test_absent(self):
        r = self.view().get()
        self.assertFalse(r["present"])
        self.assertIn("python3 -I scripts/macro_brief.py", r["message"])

    def test_default_dir_matches_writer(self):
        self.assertEqual(bv.BRIEF_DIR, brief_run.BRIEF_DIR)

    def test_present_and_filters_urls(self):
        make_day(self.base)
        r = self.view().get()
        self.assertTrue(r["present"] and r["isToday"])
        self.assertEqual((r["label"], r["total"], r["confidence"], r["maxAbs"]), ("BULLISH", 3, "MEDIUM", 7))
        self.assertEqual([c["name"] for c in r["components"]], list(bv.ORDER))
        self.assertEqual([i["title"] for i in r["items"]], ["Bitcoin falls"])          # javascript: and http: links are dropped
        self.assertEqual(r["events"]["today"][0]["label"], "CPI")
        self.assertEqual(r["levels"]["BTC"]["above"][0]["tf"], "1W")
        self.assertIsNone(r["narrative"])
        self.assertEqual(r["summary"], "# summary")

    def test_newest_folder_wins_and_old_flagged(self):
        make_day(self.base, "2026-11-20")
        make_day(self.base, "2026-11-22", narrative="narrative text")
        os.makedirs(os.path.join(self.base, "not-a-date"))
        r = self.view().get()
        self.assertEqual((r["date"], r["isToday"], r["narrative"]), ("2026-11-22", False, "narrative text"))
        self.assertIsNone(r["summary"])

    def test_corrupt_score_and_bad_label(self):
        d = make_day(self.base)
        write(os.path.join(d, "score.json"), "{not json")
        self.assertFalse(self.view().get()["present"])
        write(os.path.join(d, "score.json"), {"label": "MOON", "total": 1})
        self.assertFalse(self.view().get()["present"])

    def test_narrative_is_capped(self):
        make_day(self.base, narrative="x" * 100_000)
        self.assertEqual(len(self.view().get()["narrative"]), bv.MAX_TEXT)

    def test_forward_parity_with_writer_code(self):
        make_day(self.base)
        log, out = os.path.join(self.base, "forward_log.jsonl"), os.path.join(self.base, "forward_outcomes.jsonl")
        for dte, lab in (("2026-11-21", "BULLISH"), ("2026-11-22", "BEARISH"), ("2026-11-23", "NEUTRAL"), ("2026-11-24", "BULLISH")):
            forward.append_entry(log, {"date": dte, "label": lab, "total": 1, "confidence": "LOW", "btc_price": 1.0, "gold_paxg_price": 2.0})
        with open(out, "w") as fh:
            fh.write(json.dumps({"date": "2026-11-21", "BTC": {"ret_cc": 0.01, "ret_from_brief": 0.01, "max_up": 0.02, "max_down": -0.01}, "GOLD_PAXG": {"ret_cc": -0.01, "ret_from_brief": -0.01, "max_up": 0.0, "max_down": -0.02}}) + "\n")
            fh.write(json.dumps({"date": "2026-11-22", "BTC": {"ret_cc": 0.01, "ret_from_brief": 0.01, "max_up": 0.02, "max_down": -0.01}, "GOLD_PAXG": {"ret_cc": -0.01, "ret_from_brief": -0.01, "max_up": 0.0, "max_down": -0.02}}) + "\n")
        mine, theirs = bv.forward_table(self.base), forward.table(log, out)
        self.assertEqual((mine["counts"], mine["logged"], mine["scored"]), (theirs["counts"], theirs["logged"], theirs["scored"]))
        self.assertEqual([(r["date"], r["label"], r["BTC"]["hit"], r["GOLD_PAXG"]["hit"]) for r in mine["rows"]], [(r["date"], r["label"], r["BTC"]["hit"], r["GOLD_PAXG"]["hit"]) for r in theirs["rows"]])
        self.assertEqual(mine["counts"]["BULLISH"]["BTC"], {"n": 1, "hits": 1})


    def test_counts_cover_more_than_the_displayed_rows(self):
        make_day(self.base)
        log, out = os.path.join(self.base, "forward_log.jsonl"), os.path.join(self.base, "forward_outcomes.jsonl")
        with open(log, "w") as lg, open(out, "w") as fh:
            for i in range(120):
                dte = "%04d-%02d-%02d" % (2024 + i // 360, 1 + (i % 360) // 30, 1 + i % 30)
                lg.write(json.dumps({"date": dte, "label": "BULLISH", "total": 3, "confidence": "LOW", "btc_price": 1.0, "gold_paxg_price": 2.0}) + "\n")
                fh.write(json.dumps({"date": dte, "BTC": {"ret_from_brief": 0.01, "ret_cc": -0.5}, "GOLD_PAXG": {"ret_from_brief": -0.01, "ret_cc": 0.5}}) + "\n")
        t = bv.forward_table(self.base)
        self.assertEqual((len(t["rows"]), t["logged"], t["scored"]), (bv.MAX_ROWS, 120, 120))
        self.assertEqual(t["counts"]["BULLISH"], {"BTC": {"n": 120, "hits": 120}, "GOLD_PAXG": {"n": 120, "hits": 0}})
        self.assertEqual(t["base"]["BTC"], {"n": 120, "up": 120})
        theirs = forward.table(log, out)
        self.assertEqual((theirs["counts"], theirs["base"]), (t["counts"], t["base"]))

    def test_hit_uses_brief_time_return(self):
        make_day(self.base)
        log, out = os.path.join(self.base, "forward_log.jsonl"), os.path.join(self.base, "forward_outcomes.jsonl")
        forward.append_entry(log, {"date": "2026-11-23", "label": "BULLISH", "total": 3, "confidence": "LOW", "btc_price": 1.0, "gold_paxg_price": 2.0})
        with open(out, "w") as fh:
            fh.write(json.dumps({"date": "2026-11-23", "BTC": {"ret_cc": 0.05, "ret_from_brief": -0.01}, "GOLD_PAXG": {"ret_cc": 0.05}}) + "\n")
        r = bv.forward_table(self.base)["rows"][0]
        self.assertEqual((r["BTC"]["hit"], r["GOLD_PAXG"]["hit"]), (False, None))

    def test_brief_time_and_late_flag_in_api_and_page(self):
        make_day(self.base)
        log = os.path.join(self.base, "forward_log.jsonl")
        for dte, ts in (("2026-11-21", "2026-11-21T08:00:00Z"), ("2026-11-22", "2026-11-22T12:00:00Z"), ("2026-11-23", "2026-11-23T15:30:00Z"), ("2026-11-24", "junk")):
            forward.append_entry(log, {"date": dte, "generated_utc": ts, "label": "BULLISH", "total": 3, "confidence": "LOW", "btc_price": 1.0, "gold_paxg_price": 2.0})
        rows = {r["date"]: r for r in bv.forward_table(self.base)["rows"]}
        self.assertEqual([rows[d]["late"] for d in ("2026-11-21", "2026-11-22", "2026-11-23", "2026-11-24")], [False, True, True, None])
        self.assertEqual(rows["2026-11-21"]["generated_utc"], "2026-11-21T08:00:00Z")
        theirs = {r["date"]: r for r in forward.table(log, os.path.join(self.base, "none.jsonl"))["rows"]}
        self.assertEqual({d: r["late"] for d, r in theirs.items()}, {d: r["late"] for d, r in rows.items()})
        self.assertEqual(bv.LATE_AFTER_UTC_HOUR, forward.LATE_AFTER_UTC_HOUR)
        js = open(os.path.join(os.path.dirname(bv.__file__), "static", "app.js")).read()
        self.assertIn('"Brief time (UTC)"', js)
        self.assertIn("r.generated_utc", js)
        self.assertIn("LATE", js)

    def test_a_late_brief_is_still_scored_from_its_own_brief_time_price(self):
        make_day(self.base)
        log, out = os.path.join(self.base, "forward_log.jsonl"), os.path.join(self.base, "forward_outcomes.jsonl")
        forward.append_entry(log, {"date": "2026-11-23", "generated_utc": "2026-11-23T15:30:00Z", "label": "BULLISH", "total": 3, "confidence": "LOW", "btc_price": 1.0, "gold_paxg_price": 2.0})
        with open(out, "w") as fh:
            fh.write(json.dumps({"date": "2026-11-23", "BTC": {"ret_cc": -0.05, "ret_from_brief": 0.01}, "GOLD_PAXG": {"ret_from_brief": -0.01}}) + "\n")
        t = bv.forward_table(self.base)
        r = t["rows"][0]
        self.assertTrue(r["late"])
        self.assertEqual((r["BTC"]["hit"], r["GOLD_PAXG"]["hit"]), (True, False))
        self.assertEqual(t["counts"]["BULLISH"]["BTC"], {"n": 1, "hits": 1})

    def test_forward_writer_refuses_a_symlinked_log(self):
        real = os.path.join(self.base, "real.jsonl")
        open(real, "w").close()
        link = os.path.join(self.base, "forward_log.jsonl")
        os.symlink(real, link)
        with self.assertRaises(OSError):
            forward.append_entry(link, {"date": "2026-11-23", "label": "NEUTRAL", "total": 0})
        self.assertEqual(os.path.getsize(real), 0)

    def test_symlinked_log_file_is_refused(self):
        make_day(self.base)
        real = os.path.join(self.base, "elsewhere.jsonl")
        forward.append_entry(real, {"date": "2026-11-20", "label": "BULLISH", "total": 1, "confidence": "LOW"})
        os.symlink(real, os.path.join(self.base, "forward_log.jsonl"))
        self.assertEqual(bv.forward_table(self.base)["logged"], 0)

    def test_symlinked_day_folder_and_files_are_ignored(self):
        real = os.path.join(self.base, "real")
        make_day(real, "2026-11-20")
        os.symlink(os.path.join(real, "2026-11-20"), os.path.join(self.base, "2026-11-24"))
        r = self.view().get()
        self.assertFalse(r["present"] and r["date"] == "2026-11-24")
        d = make_day(self.base, "2026-11-21")
        os.remove(os.path.join(d, "brief.md")) if os.path.exists(os.path.join(d, "brief.md")) else None
        write(os.path.join(real, "n.md"), "secret")
        os.symlink(os.path.join(real, "n.md"), os.path.join(d, "brief.md"))
        self.assertIsNone(self.view().get()["narrative"])


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        make_day(os.path.join(cls.tmp.name, "brief"))
        res = os.path.join(cls.tmp.name, "results.jsonl")
        open(res, "w").close()
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "analysis.json")), brief=bv.BriefView(os.path.join(cls.tmp.name, "brief"), now=lambda: NOW))
        cls.port = cls.server.server_address[1]
        cls.th = threading.Thread(target=cls.server.serve_forever, daemon=True)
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

    def test_get_ok_with_strict_csp(self):
        st, hd, body = self.req("GET", "/api/brief")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["label"], "BULLISH")
        csp = hd["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe", csp)
        self.assertEqual(hd["Cache-Control"], "no-store")

    def test_parameters_refused_and_no_write_methods(self):
        self.assertEqual(self.req("GET", "/api/brief?date=2026-01-01")[0], 400)
        self.assertEqual(self.req("GET", "/api/brief?../../x")[0], 400)
        self.assertEqual(self.req("GET", "/api/brief/../health")[0] in (200, 404), True)
        for m in ("PUT", "DELETE", "PATCH"):
            self.assertNotEqual(self.req(m, "/api/brief")[0], 200)

    def test_bad_host_and_cross_site_refused(self):
        self.assertNotEqual(self.req("GET", "/api/brief", {"Host": "evil.example"})[0], 200)
        self.assertNotEqual(self.req("GET", "/api/brief", {"Sec-Fetch-Site": "cross-site"})[0], 200)


class FrontEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = os.path.join(os.path.dirname(bv.__file__), "static")
        cls.js, cls.html = open(os.path.join(d, "app.js")).read(), open(os.path.join(d, "index.html")).read()

    def test_tab_wired(self):
        self.assertIn('data-tab="brief"', self.html)
        self.assertIn('id="view-brief"', self.html)
        self.assertIn('"brief"', self.js)
        self.assertIn("renderBrief()", self.js)
        self.assertIn('api("/api/brief")', self.js)

    def test_links_are_https_only_and_noopener(self):
        self.assertIn("safeHttps(it.url)", self.js)
        self.assertIn('rel: "noopener noreferrer"', self.js)
        seg = self.js.split("function renderBrief")[1].split("function drawBriefForward")[0]
        self.assertEqual(len(re.findall(r"href:", seg)), 1)
        self.assertEqual(len(re.findall(r"href: it\.url", seg)), 1)

    def test_no_prediction_claim_in_page_text(self):
        seg = self.js.split("function renderBrief")[1].split("// ---------- routing")[0]
        self.assertIn("not a forecast", seg)
        self.assertIn("No predictive value is claimed", seg)


if __name__ == "__main__":
    unittest.main()
