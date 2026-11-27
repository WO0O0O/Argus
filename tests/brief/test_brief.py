"""Macro brief: collector, score, forward log, CLI and the no-network / no-look-ahead guarantees. Every fetch is a fake."""
import calendar
import copy
import json
import os
import tempfile
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

from scripts import macro_brief as cli
from src.alerts.sender import DryRunSender
from src.brief import forward, market, net, news, render, run, score
from tests.brief.fakes import DAY, NOW, World, d, fred_csv, klines_json, rss

CAL_TEXT = ("kind,start_utc,end_utc,label,source\nCOVERED,2026-01-01T00:00:00Z,2027-01-01T00:00:00Z,2026,x\n"
            "BLACKOUT,2026-11-24T12:00:00Z,2026-11-24T13:00:00Z,CPI 2026-11-24,x\n")


def time_str(i):
    return time.strftime("%Y-%m-%d", time.gmtime(1_700_000_000 + i * DAY))


def tmp():
    t = tempfile.TemporaryDirectory()
    return t, t.name


def calfile(text=CAL_TEXT):
    t, p = tmp()
    path = os.path.join(p, "cal.csv")
    with open(path, "w") as fh:
        fh.write(text)
    return t, path


def metrics_for(world=None, now=NOW, calendar_text=CAL_TEXT, **kw):
    t, cpath = calfile(calendar_text)
    t2, p2 = tmp()
    try:
        m = market.collect_market(world or World(now=now), now, sleep=lambda s: None, pause=0, calendar_path=cpath, fng_path=os.path.join(p2, "none.csv"),
                                  radar_dir={"BTC": p2, "GOLD_PAXG": p2}, **kw)
    finally:
        t.cleanup()
        t2.cleanup()
    return m


class NoNetwork(unittest.TestCase):
    def setUp(self):
        for target in (mock.patch.object(urllib.request, "urlopen", side_effect=AssertionError("network used in a test")),
                       mock.patch.object(net._OPENER, "open", side_effect=AssertionError("network used in a test"))):
            target.start()
            self.addCleanup(target.stop)


class Fred(NoNetwork):
    def test_parse_skips_dots_and_checks_header(self):
        self.assertEqual(market.parse_fred_csv(b"observation_date,X\n2026-01-02,1.5\n2026-01-01,.\n2026-01-03,2\n", "X"), [("2026-01-02", 1.5), ("2026-01-03", 2.0)])
        with self.assertRaises(net.FetchError):
            market.parse_fred_csv(b"observation_date,Y\n2026-01-02,1.5\n", "X")

    def test_rows_dated_after_today_never_used(self):
        a = metrics_for(World(future_rows=0))
        b = metrics_for(World(future_rows=3))
        self.assertEqual(a["fred"], b["fred"])                 # prefix property: extra future rows change nothing
        self.assertEqual(score.compute(a), score.compute(b))

    def test_unclosed_candle_dropped(self):
        w = World()
        m = metrics_for(w)
        self.assertEqual(m["prices"]["BTC"]["prev_close_date"], d(-1))      # today's candle is still forming

    def test_prev_close_from_radar_cache_when_fresh(self):
        t, p = tmp()
        day0 = (NOW // DAY) * DAY
        with open(os.path.join(p, "daily_ohlc.csv"), "w") as fh:
            fh.write("%d,1,2,0.5,1.5\n%d,1,2,0.5,1.7\n" % (day0 - 2 * DAY, day0 - DAY))
        b = market.price_block(World(), "BTC", NOW, radar_dir={"BTC": p})
        t.cleanup()
        self.assertEqual((b["prev_close"], b["close_source"]), (1.7, "radar cache daily_ohlc.csv"))

    def test_stale_cache_falls_back_to_klines(self):
        t, p = tmp()
        with open(os.path.join(p, "daily_ohlc.csv"), "w") as fh:
            fh.write("%d,1,2,0.5,1.5\n" % ((NOW // DAY) * DAY - 5 * DAY))
        b = market.price_block(World(), "BTC", NOW, radar_dir={"BTC": p})
        t.cleanup()
        self.assertEqual(b["close_source"], "binance spot 1d klines")

    def test_failed_source_is_reported_not_guessed(self):
        w = World()
        w.fail = ["id=VIXCLS", "fundingRate"]
        m = metrics_for(w)
        self.assertFalse(m["fred"]["VIXCLS"]["ok"])
        self.assertFalse(m["funding"]["ok"])
        sc = score.compute(m)
        self.assertFalse(sc["components"]["vix"]["available"])
        self.assertEqual(sc["components"]["vix"]["mapped"], 0)
        self.assertEqual(sc["available"], 5)

    def test_net_liquidity_age_is_the_oldest_of_the_three(self):
        w = World()
        w.routes["id=RRPONTSYD"] = fred_csv("RRPONTSYD", [1.0] * 40, last_offset=-30)      # reverse repo 30 days old, the other two fresh
        m = metrics_for(w)
        self.assertEqual(m["net_liquidity"]["stale_days"], 30)
        self.assertFalse(score.compute(m)["components"]["liquidity"]["available"])

    def test_brief_writes_nothing_under_the_radar_folder(self):
        t, p = tmp()
        t2, cpath = calfile()
        with open(os.path.join(p, "state.json"), "w") as fh:
            fh.write("{}")
        snap = lambda: sorted((n, os.path.getmtime(os.path.join(p, n)), os.path.getsize(os.path.join(p, n))) for n in os.listdir(p))
        before = snap()
        base = os.path.join(p, "..", "brief-out-%d" % os.getpid())
        run.main_collect(base, World(), NOW, do_log=True, out=lambda s: None, sleep=lambda s: None, pause=0, calendar_path=cpath, fng_path="/nonexistent", radar_dir={"BTC": p, "GOLD_PAXG": p})
        self.assertEqual(snap(), before)
        import shutil
        shutil.rmtree(base)
        t.cleanup()
        t2.cleanup()

    def test_net_liquidity_needs_all_three(self):
        w = World()
        w.fail = ["id=WTREGEN"]
        self.assertFalse(metrics_for(w)["net_liquidity"]["ok"])

    def test_fear_greed_falls_back_to_local_file(self):
        w = World()
        w.fail = ["api.alternative.me"]
        t, p = tmp()
        path = os.path.join(p, "fg.csv")
        with open(path, "w") as fh:
            fh.write("ts_utc_epoch,value,classification\n%d,80,Extreme Greed\n%d,70,Greed\n" % ((NOW // DAY) * DAY, NOW + 5 * DAY))
        g = market.fear_greed(w, NOW, path)
        t.cleanup()
        self.assertEqual((g["value"], g["source"].endswith("(fallback)")), (80, True))        # the row dated in the future is ignored

    def test_events_today_and_uncovered(self):
        m = metrics_for()
        self.assertEqual([e["label"] for e in m["events"]["today"]], ["CPI 2026-11-24"])
        self.assertEqual(m["events"]["today"][0]["release_utc"], "2026-11-24T12:30:00Z")
        m2 = metrics_for(calendar_text="kind,start_utc,end_utc,label,source\nCOVERED,2025-01-01T00:00:00Z,2025-02-01T00:00:00Z,old,x\n")
        self.assertFalse(m2["events"]["covered"])
        self.assertFalse(score.compute(m2)["components"]["event_risk"]["available"])

    def test_radar_levels_nearest(self):
        t, p = tmp()
        st = {"price": 100.0, "updatedTs": NOW - 30, "channels": [{"tf": "1W", "tier": "STRONG", "score": 9, "top": 90.0, "bottom": 88.0}, {"tf": "1D", "tier": "WEAK", "score": 2, "top": 80.0, "bottom": 79.0},
                                                               {"tf": "1M", "tier": "MODERATE", "score": 5, "top": 111.0, "bottom": 109.0}, {"tf": "1D", "tier": "WEAK", "score": 2, "top": 101.0, "bottom": 99.0}]}
        with open(os.path.join(p, "state.json"), "w") as fh:
            json.dump(st, fh)
        r = market.radar_levels("BTC", NOW, radar_dir={"BTC": p})
        t.cleanup()
        self.assertEqual([x["tf"] for x in r["below"]], ["1W", "1D"])
        self.assertEqual([x["tf"] for x in r["above"]], ["1M"])
        self.assertEqual(len(r["inside"]), 1)
        self.assertFalse(r["stale"])
        self.assertFalse(market.radar_levels("BTC", NOW, radar_dir={"BTC": "/nonexistent-dir-x"})["ok"])


class Score(NoNetwork):
    def test_thresholds_pinned_declared_before_outcomes(self):
        self.assertEqual(score.T, {"dollar_change_5obs": 0.003, "real_yield_change_5obs": 0.10, "vix_calm": 16.0, "vix_stress": 25.0, "liquidity_change_4w_bn": 50.0,
                                   "funding_crowded_long": 0.0003, "fng_fear": 25, "fng_greed": 75, "label_bull": 2, "label_bear": -2, "conf_high_abs": 4, "conf_min_available": 5})
        self.assertEqual((score.VERSION, score.DECLARED), ("v1", "2026-11-24"))
        self.assertEqual(score.ORDER, ["dollar", "real_yield", "vix", "liquidity", "funding", "event_risk", "fear_greed"])

    def test_full_world_total_and_label(self):
        sc = score.compute(metrics_for())
        got = {k: v["mapped"] for k, v in sc["components"].items()}
        self.assertEqual(got, {"dollar": 1, "real_yield": 1, "vix": -1, "liquidity": 1, "funding": 0, "event_risk": -1, "fear_greed": 1})
        self.assertEqual((sc["total"], sc["label"], sc["confidence"], sc["available"]), (2, "BULLISH", "MEDIUM", 7))

    def test_no_event_day(self):
        m = metrics_for(calendar_text=CAL_TEXT.replace("2026-11-24T12", "2026-11-25T12").replace("2026-11-24T13", "2026-11-25T13"))
        sc = score.compute(m)
        self.assertEqual(sc["components"]["event_risk"]["mapped"], 0)
        self.assertEqual(sc["total"], 3)

    def test_boundaries(self):
        def one(key, val):
            m = {"fred": {}, "events": {}, "date": "x"}
            if key == "vix":
                m["fred"]["VIXCLS"] = {"ok": True, "stale_days": 1, "last": val, "last_date": "x", "obs": [["x", 1]] * 6}
            if key == "funding":
                m["funding"] = {"ok": True, "avg9": val, "last_utc": "x"}
            if key == "fng":
                m["fear_greed"] = {"ok": True, "value": val, "date": "x"}
            c = score.compute(m)["components"]
            return c["vix"]["mapped"] if key == "vix" else (c["funding"]["mapped"] if key == "funding" else c["fear_greed"]["mapped"])
        self.assertEqual([one("vix", v) for v in (15.99, 16, 16.01, 24.99, 25)], [1, 1, 0, 0, -1])
        self.assertEqual([one("funding", v) for v in (-0.0001, 0.0, 0.00001, 0.00029, 0.0003)], [1, 1, 0, 0, -1])
        self.assertEqual([one("fng", v) for v in (24, 25, 26, 74, 75)], [1, 1, 0, 0, -1])

    def test_dollar_and_real_yield_boundaries(self):
        def run_(sid, last, first):
            obs = [["d%d" % i, first] for i in range(5)] + [["d5", last]]
            m = {"fred": {sid: {"ok": True, "stale_days": 1, "last": last, "last_date": "d5", "obs": obs}}, "events": {}}
            c = score.compute(m)["components"]
            return c["dollar" if sid == "DTWEXBGS" else "real_yield"]["mapped"]
        self.assertEqual([run_("DTWEXBGS", 100 * (1 + x), 100) for x in (-0.0031, -0.002, 0.002, 0.0031)], [1, 0, 0, -1])
        self.assertEqual([run_("DFII10", 2.0 + x, 2.0) for x in (-0.11, -0.05, 0.05, 0.11)], [1, 0, 0, -1])

    def test_stale_series_is_unavailable(self):
        m = {"fred": {"VIXCLS": {"ok": True, "stale_days": 11, "last": 40, "last_date": "x", "obs": [["x", 1]] * 6}}, "events": {}}
        self.assertFalse(score.compute(m)["components"]["vix"]["available"])

    def test_confidence_and_labels(self):
        sc = score.compute({"fred": {}, "events": {}})
        self.assertEqual((sc["total"], sc["label"], sc["confidence"], sc["available"]), (0, "NEUTRAL", "LOW", 0))

    def test_deterministic_and_ignores_news(self):
        m = metrics_for()
        self.assertEqual(score.compute(m), score.compute(copy.deepcopy(m)))
        import inspect
        self.assertNotIn("items", inspect.getsource(score.compute))

    def test_disclaimer_no_predictive_claim(self):
        sc = score.compute(metrics_for())
        self.assertIn("Not a forecast", sc["disclaimer"])


class News(NoNetwork):
    def test_collect_dedupe_tags_window_and_future(self):
        w = World(news_items=[
            ("Fed's Waller says rate cut odds should rise", "Reuters", "reuters.com", NOW - 3 * 3600),
            ("Fed's Waller says rate cut odds should rise", "Other", "other.com", NOW - 4 * 3600),
            ("Bitcoin ETF outflows hit record as dollar climbs", "CoinDesk", "coindesk.com", NOW - 5 * 3600),
            ("Cat video goes viral", "Buzz", "buzz.com", NOW - 2 * 3600),
            ("Bitcoin old story from last week", "CoinDesk", "coindesk.com", NOW - 100 * 3600),
            ("Bitcoin story dated in the future", "CoinDesk", "coindesk.com", NOW + 5 * 3600),
        ])
        items, rep = news.collect(w, NOW, sleep=lambda s: None, pause=0, qlist=news.queries()[:2])
        titles = [i["title"] for i in items]
        self.assertEqual(titles, ["Fed's Waller says rate cut odds should rise", "Bitcoin ETF outflows hit record as dollar climbs"])      # newest first, one copy each
        self.assertNotIn("Cat video goes viral", titles)                                       # untagged: dropped
        self.assertEqual(rep["dropped"]["outside_window"], 4)                                  # 2 stories x 2 queries
        self.assertTrue(all(i["ts"] <= NOW + news.FUTURE_SLACK_S for i in items))
        first = items[0]
        self.assertIn("fed_speakers", first["tags"])
        self.assertEqual((first["source"], first["source_domain"], first["preferred_source"]), ("Reuters", "reuters.com", True))
        self.assertTrue(first["url"].startswith("https://"))
        self.assertIn("published_utc", first)

    def test_near_duplicate_headlines_merge(self):
        w = World(news_items=[("Bitcoin falls as Fed rate cut hopes fade sharply", "A", "a.com", NOW - 3600), ("Bitcoin falls as Fed rate cut hopes fade", "B", "b.com", NOW - 7200)])
        items, _ = news.collect(w, NOW, sleep=lambda s: None, pause=0, qlist=news.queries()[:1])
        self.assertEqual(len(items), 1)

    def test_one_failing_feed_does_not_break_the_rest(self):
        w = World()
        calls = {"n": 0}

        def flaky(url):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("x")
            return w(url)
        items, rep = news.collect(flaky, NOW, sleep=lambda s: None, pause=0, qlist=news.queries()[:3])
        self.assertEqual((rep["ok"], len(rep["failed"])), (2, 1))
        self.assertTrue(items)

    def test_doctype_and_garbage_refused(self):
        for bad in (b"<?xml version='1.0'?><!DOCTYPE x [<!ENTITY a 'b'>]><rss/>", b"not xml"):
            with self.assertRaises(net.FetchError):
                news.parse_feed(bad)

    def test_low_quality_dropped_and_trusted_ranked(self):
        w = World(news_items=[("Bitcoin price idea long now", "TradingView", "tradingview.com", NOW - 3600), ("Bitcoin slides as Fed rate cut hopes fade", "Reuters", "reuters.com", NOW - 7200)])
        items, rep = news.collect(w, NOW, sleep=lambda s: None, pause=0, qlist=news.queries()[:1])
        self.assertEqual([i["source_domain"] for i in items], ["reuters.com"])
        self.assertTrue(items[0]["trusted_source"])
        self.assertEqual(items[0]["rank"], items[0]["n_tags"] + news.RANK_TRUSTED_BONUS)
        self.assertEqual(rep["dropped"]["low_quality"], 1)

    def test_keyword_tags_whole_words(self):
        self.assertEqual(news.keyword_tags("Oil prices rebound as shipping risks persist"), [])
        self.assertNotIn("real_yields", news.keyword_tags("Ethereum treasury firm sells ETH"))
        self.assertIn("data_surprise", news.keyword_tags("US PPI hotter than expected"))
        self.assertIn("etf_flows", news.keyword_tags("Bitcoin ETFs see outflows"))
        self.assertIn("real_yields", news.keyword_tags("Treasury yields jump"))
        self.assertIn("btc", news.keyword_tags("Bitcoins rally"))

    def test_non_https_link_dropped(self):
        xml = b"<rss><channel><item><title>Bitcoin x - S</title><link>http://x.com/a</link><pubDate>Tue, 24 Nov 2026 08:00:00 GMT</pubDate></item></channel></rss>"
        self.assertEqual(news.parse_feed(xml), [])

    def test_queries_cover_named_outlets_and_drivers(self):
        qs = " ".join(q for q, _, _ in news.queries())
        for site in ("ft.com", "reuters.com", "bloomberg.com", "coindesk.com", "theblock.co", "blockworks.co"):
            self.assertIn("site:" + site, qs)
        tags = {t for _, _, t in news.queries() if t}
        for need in ("rate_cut_odds", "fed_speakers", "data_surprise", "dollar", "real_yields", "liquidity", "etf_flows", "stablecoin", "liquidations", "tariffs", "geopolitics", "regulation", "central_bank_gold"):
            self.assertIn(need, tags)
        self.assertIn("when%3A2d", news.feed_url("x"))

    def test_news_does_not_change_score(self):
        a = score.compute(metrics_for())
        self.assertEqual(a, score.compute(metrics_for()))


class Forward(NoNetwork):
    def setUp(self):
        super().setUp()
        self.t, self.dir = tmp()
        self.addCleanup(self.t.cleanup)
        self.log, self.out = os.path.join(self.dir, "forward_log.jsonl"), os.path.join(self.dir, "forward_outcomes.jsonl")

    def entry(self, date="2026-11-23", label="BULLISH", btc=60000.0, gold=3600.0):
        return {"date": date, "label": label, "total": 3, "confidence": "MEDIUM", "btc_price": btc, "gold_paxg_price": gold, "components": {}}

    def kl(self, date="2026-11-23", btc=(60000, 61000, 59000, 60600), gold=(3600, 3650, 3580, 3590)):
        day0 = calendar.timegm(__import__("time").strptime(date, "%Y-%m-%d"))
        mk = lambda c: [(day0 - DAY, 0, 0, 0, c[0]), (day0, 0, c[1], c[2], c[3])]       # c = (prior close, high, low, close)
        return mk(btc), mk(gold)

    def test_append_once_per_day_and_never_edits(self):
        e = self.entry()
        self.assertTrue(forward.append_entry(self.log, e))
        before = open(self.log).read()
        self.assertFalse(forward.append_entry(self.log, dict(e, label="BEARISH")))
        self.assertEqual(open(self.log).read(), before)
        self.assertTrue(forward.append_entry(self.log, self.entry(date="2026-11-24")))
        self.assertEqual(len(forward.read_jsonl(self.log)), 2)

    def test_build_entry_fields(self):
        m = metrics_for()
        sc = score.compute(m)
        e = forward.build_entry(m, sc, NOW)
        self.assertEqual((e["date"], e["label"], e["total"], e["btc_price"], e["gold_paxg_price"]), ("2026-11-24", "BULLISH", 2, 60000.5, 3600.25))
        self.assertEqual(set(e["components"]), set(score.ORDER))
        self.assertIn("no predictive value", e["evidence"])

    def test_outcome_math(self):
        btc, gold = self.kl()
        now = calendar.timegm((2026, 11, 24, 9, 0, 0))
        o = forward.outcome_for("2026-11-23", {"BTC": btc, "GOLD_PAXG": gold}, {"BTC": 60000.0, "GOLD_PAXG": 3600.0}, now)
        self.assertAlmostEqual(o["BTC"]["ret_cc"], 0.01)
        self.assertAlmostEqual(o["BTC"]["max_up"], 1000 / 60000.0)
        self.assertAlmostEqual(o["BTC"]["max_down"], -1000 / 60000.0)
        self.assertAlmostEqual(o["BTC"]["ret_from_brief"], 0.01)
        self.assertAlmostEqual(o["GOLD_PAXG"]["ret_cc"], 3590 / 3600.0 - 1)

    def test_unfinished_day_not_scored(self):
        btc, gold = self.kl("2026-11-24")
        self.assertIsNone(forward.outcome_for("2026-11-24", {"BTC": btc, "GOLD_PAXG": gold}, {}, NOW))

    def test_score_pending_fills_only_finished_days_once(self):
        forward.append_entry(self.log, self.entry("2026-11-23"))
        forward.append_entry(self.log, self.entry("2026-11-24"))
        btc, gold = self.kl("2026-11-23")

        def fetch(url):
            return klines_json(btc if "BTCUSDT" in url else gold)
        w, sk = forward.score_pending(self.log, self.out, fetch, NOW)
        self.assertEqual((w, sk), (["2026-11-23"], [("2026-11-24", "day not finished")]))
        self.assertEqual(forward.score_pending(self.log, self.out, fetch, NOW)[0], [])          # idempotent
        self.assertEqual(len(forward.read_jsonl(self.out)), 1)
        self.assertEqual(len(forward.read_jsonl(self.log)), 2)                                  # score lines untouched

    def test_score_pending_survives_fetch_failure(self):
        forward.append_entry(self.log, self.entry("2026-11-23"))

        def bad(url):
            raise OSError("x")
        w, sk = forward.score_pending(self.log, self.out, bad, NOW)
        self.assertEqual((w, sk), ([], [("2026-11-23", "klines could not be fetched or the date is malformed")]))

    def test_hit_is_scored_from_brief_time_not_from_the_prior_close(self):
        forward.append_entry(self.log, self.entry("2026-11-22", "BULLISH"))
        with open(self.out, "w") as fh:     # the day rose 3% close to close, but FELL 0.5% after the brief was made
            fh.write(json.dumps({"date": "2026-11-22", "BTC": {"ret_cc": 0.03, "ret_from_brief": -0.005, "max_up": 0.04, "max_down": 0.0},
                                 "GOLD_PAXG": {"ret_cc": 0.01, "ret_from_brief": None, "max_up": 0.0, "max_down": 0.0}}) + "\n")
        t = forward.table(self.log, self.out)
        self.assertIs(t["rows"][0]["BTC"]["hit"], False)
        self.assertIsNone(t["rows"][0]["GOLD_PAXG"]["hit"])          # no brief-time price: no hit
        self.assertEqual(t["base"], {"BTC": {"n": 1, "up": 0}})

    def test_counts_cover_all_rows_not_just_the_displayed_ones(self):
        with open(self.out, "w") as fh, open(self.log, "w") as lg:
            for i in range(130):
                dte = time_str(i)
                lg.write(json.dumps(self.entry(dte, "BULLISH")) + "\n")
                fh.write(json.dumps({"date": dte, "BTC": {"ret_from_brief": 0.01, "ret_cc": 0.01}, "GOLD_PAXG": {"ret_from_brief": -0.01, "ret_cc": -0.01}}) + "\n")
        t = forward.table(self.log, self.out, display=20)
        self.assertEqual((len(t["rows"]), t["logged"], t["scored"]), (20, 130, 130))
        self.assertEqual(t["counts"]["BULLISH"], {"BTC": {"n": 130, "hits": 130}, "GOLD_PAXG": {"n": 130, "hits": 0}})
        self.assertEqual(t["base"]["BTC"], {"n": 130, "up": 130})

    def test_malformed_logged_date_is_skipped_not_fatal(self):
        with open(self.log, "w") as fh:
            fh.write(json.dumps(self.entry("not-a-date")) + "\n")
        self.assertEqual(forward.score_pending(self.log, self.out, lambda u: b"[]", NOW), ([], [("not-a-date", "malformed date")]))

    def test_hit_rules_and_table(self):
        self.assertEqual([forward.hit("BULLISH", 0.01), forward.hit("BULLISH", -0.01), forward.hit("BEARISH", -0.01), forward.hit("NEUTRAL", 0.5), forward.hit("BULLISH", None)], [True, False, True, None, None])
        forward.append_entry(self.log, self.entry("2026-11-22", "BULLISH"))
        forward.append_entry(self.log, self.entry("2026-11-23", "NEUTRAL"))
        with open(self.out, "w") as fh:
            fh.write(json.dumps({"date": "2026-11-22", "BTC": {"ret_cc": 0.02, "ret_from_brief": 0.02, "max_up": 0.03, "max_down": -0.01}, "GOLD_PAXG": {"ret_cc": -0.01, "ret_from_brief": -0.01, "max_up": 0.0, "max_down": -0.02}}) + "\n")
        t = forward.table(self.log, self.out)
        self.assertEqual([r["date"] for r in t["rows"]], ["2026-11-23", "2026-11-22"])
        self.assertEqual((t["logged"], t["scored"]), (2, 1))
        self.assertEqual(t["counts"], {"BULLISH": {"BTC": {"n": 1, "hits": 1}, "GOLD_PAXG": {"n": 1, "hits": 0}}})
        self.assertTrue(t["rows"][1]["BTC"]["hit"])

    def test_corrupt_lines_skipped(self):
        with open(self.log, "w") as fh:
            fh.write("garbage\n" + json.dumps(self.entry()) + "\n[1]\n")
        self.assertEqual(len(forward.read_jsonl(self.log)), 1)


class Runner(NoNetwork):
    def test_main_collect_writes_files_log_telegram_notify(self):
        t, base = tmp()
        t2, cpath = calfile()
        lines, notes = [], []
        sender = DryRunSender(out=lines.append)
        notifier = run.Notifier(True, run=lambda *a, **k: notes.append(a[0]), platform="darwin")
        w = World()
        dd, sc = run.main_collect(base, w, NOW, do_log=True, notify=True, telegram_dry=True, out=lines.append, sleep=lambda s: None, pause=0, notifier=notifier, sender=sender,
                                  calendar_path=cpath, fng_path=os.path.join(base, "none.csv"), radar_dir={"BTC": base, "GOLD_PAXG": base})
        for f in ("items.json", "metrics.json", "score.json", "summary.md"):
            self.assertTrue(os.path.exists(os.path.join(dd, f)), f)
        items = json.load(open(os.path.join(dd, "items.json")))
        self.assertTrue(items["items"] and all(i["url"].startswith("https://") for i in items["items"]))
        self.assertEqual(json.load(open(os.path.join(dd, "score.json")))["total"], sc["total"])
        self.assertEqual(len(forward.read_jsonl(os.path.join(base, "forward_log.jsonl"))), 1)
        self.assertEqual(len(sender.sent), 1)
        self.assertEqual(sender.mode, "dry-run")
        self.assertIn("information only", sender.sent[0])
        self.assertEqual(notes[0][0], "osascript")
        md = open(os.path.join(dd, "summary.md")).read()
        self.assertIn("BULLISH", md)
        self.assertIn("UNVERIFIED", md)
        # second run the same day: no second log line
        run.main_collect(base, w, NOW, do_log=True, out=lambda s: None, sleep=lambda s: None, pause=0, calendar_path=cpath, fng_path="/nonexistent", radar_dir={"BTC": base, "GOLD_PAXG": base})
        self.assertEqual(len(forward.read_jsonl(os.path.join(base, "forward_log.jsonl"))), 1)
        t.cleanup()
        t2.cleanup()

    def test_no_news_flag_and_no_secret_reads(self):
        t, base = tmp()
        t2, cpath = calfile()
        w = World()
        run.main_collect(base, w, NOW, with_news=False, out=lambda s: None, sleep=lambda s: None, pause=0, calendar_path=cpath, fng_path="/nonexistent", radar_dir={"BTC": base, "GOLD_PAXG": base})
        self.assertFalse(any("news.google.com" in u for u in w.calls))
        self.assertTrue(all(u.startswith("https://") for u in w.calls))
        hosts = {u.split("/")[2] for u in w.calls}
        self.assertTrue(hosts <= {"fred.stlouisfed.org", "fapi.binance.com", "api.binance.com", "api.alternative.me"}, hosts)
        t.cleanup()
        t2.cleanup()

    def test_notifier_disabled_off_mac_and_escapes(self):
        n = run.Notifier(True, run=lambda *a, **k: None, platform="linux")
        self.assertFalse(n.notify("t", "b"))
        got = []
        n2 = run.Notifier(True, run=lambda *a, **k: got.append(a[0]), platform="darwin")
        n2.notify("t", 'a"b\\c')
        self.assertIn('a\\"b\\\\c', got[0][2])
        self.assertEqual(got[0][:2], ["osascript", "-e"])

    def test_score_yesterday_cli_path(self):
        t, base = tmp()
        forward.append_entry(os.path.join(base, "forward_log.jsonl"), {"date": "2026-11-23", "label": "BEARISH", "btc_price": 100.0, "gold_paxg_price": 10.0})
        day0 = calendar.timegm((2026, 11, 23, 0, 0, 0))
        k = klines_json([(day0 - DAY, 0, 0, 0, 100.0), (day0, 0, 101.0, 97.0, 98.0)])
        lines = []
        w, sk = run.main_score_yesterday(base, lambda u: k, NOW, out=lines.append)
        self.assertEqual(w, ["2026-11-23"])
        self.assertTrue(any("FORWARD ONLY" in x for x in lines))
        t.cleanup()

    def test_cli_rejects_unknown_flag(self):
        with mock.patch("builtins.print"):
            self.assertEqual(cli.main(["--bogus"]), 2)

    def test_render_helpers(self):
        self.assertEqual(render.esc("a [b]\nc"), "a (b) c")
        its = [{"title": "t%d" % i, "n_tags": i % 3, "rank": i % 3, "ts": i} for i in range(20)]
        self.assertEqual(len(render.top_items(its)), render.TOP_N)
        self.assertEqual(render.top_items(its)[0]["n_tags"], 2)


class Net(unittest.TestCase):
    def test_rejects_http_and_retries(self):
        with self.assertRaises(net.FetchError):
            net.default_fetch("http://x.com/")
        calls = []

        def boom(*a, **k):
            calls.append(1)
            raise OSError("x")
        class Op:
            def open(self, *a, **k):
                return boom()
        with self.assertRaises(net.FetchError) as cm:
            net.default_fetch("https://example.com/secret?token=abc", sleep=lambda s: None, opener=Op())
        self.assertEqual(len(calls), 2)
        self.assertNotIn("abc", str(cm.exception))

    def test_redirects_must_stay_https_and_on_host(self):
        h = net.SameHostHttpsRedirect()
        req = urllib.request.Request("https://news.google.com/rss/search?q=x")
        for bad in ("http://news.google.com/x", "https://evil.example/x", "ftp://news.google.com/x", "https://news.google.com:8443/x", "https://news.google.com:bad/x"):
            with self.assertRaises(urllib.error.URLError):
                h.redirect_request(req, None, 302, "Found", {}, bad)
        ok = h.redirect_request(req, None, 302, "Found", {}, "https://news.google.com/other")
        self.assertEqual(ok.full_url, "https://news.google.com/other")

    def test_total_budget_stops_new_requests_and_caps_each_socket_operation(self):
        t = [0.0]
        calls = []

        class Op:
            def open(self, *a, **k):
                calls.append(k.get("timeout"))
                t[0] += 100
                raise OSError("slow")
        f = net.make_fetch(total_s=150, clock=lambda: t[0], sleep=lambda s: None, opener=Op())
        with self.assertRaises(net.FetchError):
            f("https://a.example/1")
        with self.assertRaises(net.FetchError) as cm:
            f("https://a.example/2")
        self.assertIn("budget", str(cm.exception))
        self.assertTrue(all(x <= 12 for x in calls))
        t2 = [0.0]
        seen = []

        class Op2:
            def open(self, *a, **k):
                seen.append(k["timeout"])
                raise OSError("x")
        with self.assertRaises(net.FetchError):
            net.make_fetch(total_s=0.4, clock=lambda: t2[0], sleep=lambda s: None, opener=Op2())("https://a.example/1")
        self.assertTrue(seen and all(x <= 0.4 for x in seen), seen)       # no 1-second floor: every socket timeout is capped at the time left (a per-operation cap, not a total wall-clock limit)

    def test_feed_must_start_with_ascii_lt(self):
        for bad in (b"\xef\xbb\xbf<rss/>", b" <rss/>", "<rss/>".encode("utf-16"), b"junk<rss/>"):
            with self.assertRaises(net.FetchError):
                news.parse_feed(bad)
        self.assertEqual(news.parse_feed(b"<rss><channel></channel></rss>"), [])

    def test_fred_gets_no_custom_user_agent_others_do(self):
        self.assertEqual(net.headers_for("https://fred.stlouisfed.org/graph/fredgraph.csv?id=X"), {})
        self.assertIn("User-Agent", net.headers_for("https://news.google.com/rss/search?q=x"))

    def test_news_stops_after_a_failure_streak(self):
        calls = []

        def dead(url):
            calls.append(1)
            raise OSError("x")
        items, rep = news.collect(dead, NOW, sleep=lambda s: None, pause=0)
        self.assertEqual((items, len(calls)), ([], news.MAX_FAIL_STREAK))
        self.assertTrue(rep["failed"][-1].endswith("(skipped)"))


if __name__ == "__main__":
    unittest.main()
