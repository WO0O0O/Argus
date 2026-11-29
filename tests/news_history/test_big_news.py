"""The big-news layer (D56a): which live stories are BIG and why, the release calendar, the routes. Local files only; no network."""
import ast
import calendar
import http.client
import json
import os
import tempfile
import threading
import unittest

from app import news_history as nh
from app import news_impact as ani
from app import server as srv
from src.news_impact import store
from src.replay import windows as W
from tests.app.test_server import FakeStore

NOON = calendar.timegm((2026, 11, 26, 12, 0, 0))
CPI_2025_09 = calendar.timegm((2025, 9, 11, 12, 30, 0))
FOMC_2026_10 = calendar.timegm((2026, 10, 28, 18, 0, 0))


def story(title, cat="macro-rates", mag=1, ts=NOON, direction=0):
    return {"id": "a" * 12, "ts": ts, "title": title, "category": cat, "magnitude": mag, "direction": direction}


class Calendar(unittest.TestCase):
    def test_history_and_forward_calendar_are_merged_and_the_sealed_year_is_absent(self):
        c = nh.calendar(now=NOON)
        self.assertTrue(c["ok"])
        ts = [r["ts"] for r in c["releases"]]
        self.assertEqual(ts, sorted(ts))
        self.assertIn(CPI_2025_09, ts)                                                    # a past CPI from events.json
        self.assertIn(FOMC_2026_10, ts)                                                   # a 2026-10 FOMC from config/macro_blackouts.csv (release = blackout start + 30 min)
        self.assertFalse([t for t in ts if W.in_sealed(t)], "no release inside the sealed year may be listed")
        self.assertEqual(len(ts), len(set(ts)))
        self.assertEqual({r["kind"] for r in c["releases"]}, {"CPI", "FOMC"})
        self.assertEqual({r["source"] for r in c["releases"]}, {"history", "calendar"})

    def test_next_is_the_first_release_after_now(self):
        c = nh.calendar(now=FOMC_2026_10 - 3600)
        self.assertEqual(c["next"]["ts"], FOMC_2026_10)
        self.assertEqual(c["next"]["kind"], "FOMC")
        c = nh.calendar(now=calendar.timegm((2030, 1, 1, 0, 0, 0)))
        self.assertIsNone(c["next"])

    def test_the_reason_text_names_the_historical_multiple_from_the_study(self):
        c = nh.calendar(now=NOON)
        self.assertIn("scheduled CPI/FOMC release", c["reason"])
        self.assertIn("5–6×", c["reason"])                                         # CPI 5.0x and FOMC 6.2x on the 1h same-hour base rate in the committed study
        self.assertIn("direction unclear", c["reason"])


class Marking(unittest.TestCase):
    def ctx_at(self, release_ts, kind="CPI"):
        ctx = dict(nh._BIG.get())
        ctx["releases"] = [(release_ts, kind, "x", "history")]
        return ctx

    def test_the_scheduled_release_itself_is_big_with_the_historical_reason(self):
        s = [story("US CPI rises 0.3% in October", ts=NOON + 300)]
        self.assertTrue(nh.mark_big(s, self.ctx_at(NOON)))
        self.assertTrue(s[0]["big"])
        self.assertIn("scheduled CPI release: historically 5–6× the normal chance of a 2σ move in the next hour; direction unclear", s[0]["bigReason"])
        self.assertEqual(s[0]["bigNote"], "")

    def test_a_macro_rates_story_away_from_a_release_is_not_big_and_magnitude_three_still_is(self):
        far = [story("Fed officials debate the path of rates"), story("Fed officials debate the path of rates", mag=3)]
        nh.mark_big(far, self.ctx_at(NOON + 5 * 86400))
        self.assertFalse(far[0]["big"])
        self.assertEqual(far[0]["bigReason"], "")
        self.assertTrue(far[1]["big"])
        self.assertTrue(far[1]["bigReason"].startswith("magnitude 3"))

    def test_a_big_hack_story_carries_the_anecdotal_bearish_note_and_others_do_not(self):
        s = [story("Exchange hacked, 400 million stolen", cat="hack/exploit", mag=3, direction=-1), story("Regulator sues exchange", cat="regulation", mag=3, direction=-1),
             story("Small exploit on a minor chain", cat="hack/exploit", mag=1, direction=-1)]
        nh.mark_big(s, self.ctx_at(NOON + 9 * 86400))
        self.assertTrue(s[0]["big"])
        self.assertIn("leaned bearish (anecdotal", s[0]["bigNote"])
        self.assertTrue(s[1]["big"])
        self.assertEqual(s[1]["bigNote"], "")
        self.assertFalse(s[2]["big"])
        self.assertEqual(s[2]["bigNote"], "")

    def test_without_the_history_files_only_magnitude_three_is_big_and_nothing_raises(self):
        bad = nh.BigContext(study_path="/nonexistent/study.json")
        self.assertIsNone(bad.get())
        s2 = [story("US CPI rises 0.3%"), story("anything", mag=3)]
        orig = nh._BIG
        nh._BIG = bad
        try:
            self.assertFalse(nh.mark_big(s2))
            c = nh.calendar(now=NOON)
        finally:
            nh._BIG = orig
        self.assertEqual([x["big"] for x in s2], [False, True])
        self.assertFalse(c["ok"])
        self.assertEqual(c["releases"], [])


class Views(unittest.TestCase):
    def test_the_news_impact_view_marks_every_story_and_offers_the_next_release(self):
        with tempfile.TemporaryDirectory() as d:
            for i, (title, cat, mag) in enumerate([("Exchange hacked, funds stolen", "hack/exploit", 3), ("Quiet day for bitcoin", "other", 1)]):
                store.append_jsonl("scores.jsonl", {"id": ("%012x" % (i + 1)), "direction": -1, "magnitude": mag, "horizon": "4h", "category": cat, "confidence": 0.8, "reason": "r", "ts": NOON - 600 * (i + 1),
                                                    "title": title, "url": None, "scorer": "claude", "source": "S"}, d)
            v = ani.NewsImpactView(base=d, now=lambda: NOON)._build(NOON)
            by = dict((s["title"], s) for s in v["stories"])
            self.assertTrue(by["Exchange hacked, funds stolen"]["big"])
            self.assertIn("anecdotal", by["Exchange hacked, funds stolen"]["bigNote"])
            self.assertFalse(by["Quiet day for bitcoin"]["big"])
            self.assertTrue(v["bigNext"]["ts"] > NOON and v["bigNext"]["ts"] <= nh.calendar(now=NOON)["releases"][-1]["ts"])
            self.assertIn(v["bigNext"]["kind"], ("CPI", "FOMC"))
            self.assertGreater(v["bigNext"]["ts"], NOON)


class Route(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        res = os.path.join(cls.tmp.name, "r.jsonl")
        open(res, "w").close()
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "a.json")))
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path, host=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        try:
            c.putrequest("GET", path, skip_host=True, skip_accept_encoding=True)
            c.putheader("Host", host or "127.0.0.1:%d" % self.port)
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

    def test_calendar_route_is_get_only_parameterless_and_gated(self):
        code, j = self.get("/api/news-calendar")
        self.assertEqual(code, 200)
        self.assertTrue(j["ok"])
        self.assertGreater(len(j["releases"]), 100)
        self.assertEqual(self.get("/api/news-calendar?x=1")[0], 400)
        self.assertEqual(self.get("/api/news-calendar", host="evil.example")[0], 403)
        self.assertEqual(self.get("/api/news-calendar", headers={"Origin": "http://evil.example"})[0], 403)
        self.assertFalse([r for r in j["releases"] if W.in_sealed(r["ts"])])


class Robustness(unittest.TestCase):
    """Q2 review fixes: the history layer can fail without taking the news feed down, and the history/calendar dedupe has its own tolerance."""

    @staticmethod
    def add_story(d, n):
        store.append_jsonl("scores.jsonl", {"id": "%012x" % n, "direction": -1, "magnitude": 3, "horizon": "4h", "category": "hack/exploit", "confidence": 0.8, "reason": "r", "ts": NOON - 600,
                                            "title": "Exchange hacked", "url": None, "scorer": "claude", "source": "S"}, d)

    def test_a_calendar_row_near_a_history_row_is_deduped_and_one_far_away_is_kept(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "cal.csv")
            with open(p, "w") as fh:
                fh.write("kind,start_utc,end_utc,label,source\n")
                fh.write("BLACKOUT,2025-09-11T12:30:00Z,2025-09-11T13:30:00Z,CPI near the history row,x\n")      # release 13:00, 30 minutes from the 12:30 history CPI
                fh.write("BLACKOUT,2026-12-10T13:00:00Z,2026-12-10T14:00:00Z,CPI far away,x\n")
            ctx = nh.BigContext(calendar_path=p).get()
            self.assertIsNotNone(ctx)
            near = [r for r in ctx["releases"] if abs(r[0] - CPI_2025_09) <= 3600 and r[1] == "CPI"]
            self.assertEqual([r[3] for r in near], ["history"])
            far = [r for r in ctx["releases"] if r[3] == "calendar"]
            self.assertEqual([r[2] for r in far], ["CPI far away"])
            self.assertEqual(nh.DEDUPE_TOLERANCE_S, 7200)

    def test_a_failing_context_cannot_take_the_news_feed_down(self):
        real = nh.BigContext.get

        def boom(self):
            raise AttributeError("simulated")
        nh.BigContext.get = boom
        try:
            nh.mark_big([story("US CPI rises 0.3%")])                       # does not raise
            with tempfile.TemporaryDirectory() as d:
                self.add_story(d, 1)
                v = ani.NewsImpactView(base=d, now=lambda: NOON)._build(NOON)
                self.assertTrue(v["ok"])
                self.assertTrue(v["stories"])
        finally:
            nh.BigContext.get = real

    def test_the_view_survives_mark_big_and_calendar_raising(self):
        real_m, real_c = nh.mark_big, nh.calendar

        def bad(*a, **k):
            raise AttributeError("simulated")
        nh.mark_big, nh.calendar = bad, bad
        try:
            with tempfile.TemporaryDirectory() as d:
                self.add_story(d, 2)
                v = ani.NewsImpactView(base=d, now=lambda: NOON)._build(NOON)
                self.assertTrue(v["ok"])
                self.assertTrue(v["stories"] and all(r["big"] is False for r in v["stories"]))
                self.assertIsNone(v["bigNext"])
        finally:
            nh.mark_big, nh.calendar = real_m, real_c

    def test_every_live_filter_attribute_used_under_app_exists(self):
        from src.news_history import live_filter
        root = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))), "app")
        seen = set()
        for fn in sorted(os.listdir(root)):
            if not fn.endswith(".py"):
                continue
            tree = ast.parse(open(os.path.join(root, fn)).read())
            for n in ast.walk(tree):
                if isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name) and n.value.id == "live_filter":
                    seen.add(n.attr)
        self.assertTrue(seen)
        for a in seen:
            self.assertTrue(hasattr(live_filter, a), "live_filter.%s is used under app/ but does not exist" % a)


if __name__ == "__main__":
    unittest.main()
