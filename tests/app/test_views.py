"""New app views (per-trade, equity zoom, periods, Phase 5 conditions, costs, alerts, proven strip). Scratch data only: no real ledger, no real results needed."""
import http.client
import json
import os
import tempfile
import threading
import time
import unittest

from app import server as srv
from app.data import Store
from app.views import Views, derive_trade_pnl, iso_to_day, regime_by_day, window_stats

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
D0 = 17800


class FakeStore(Store):
    def ledger_status(self):
        return {"state": "OK", "ledger": {"lineCount": 1, "anchorMatch": True}, "holdout": {"id": "h", "status": "CONFIRMED", "unlocked": False, "pinHashMatches": True},
                "trials": {"count": 7, "distinct": 7, "informational": 0}, "costs": {"calibrated": False, "banner": "x"}, "holdoutSealed": True}


def run_line(sid, scn, trades, mult=1.001, jump_day=None, n_trades=None):
    days = list(range(D0, D0 + 300))
    eq, v = [], 10000.0
    for d in days:
        v *= mult
        if jump_day is not None and d == jump_day:
            v *= 1.02
        eq.append(v)
    return {"type": "run", "strategy_id": sid, "scenario": scn, "params": {}, "n_trades": len(trades) if n_trades is None else n_trades, "days": days, "equity": eq, "trades": trades}


def day_ts(d, hour):
    return d * 86400 + hour * 3600


class Fixture(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        t = cls.tmp.name
        cls.p5 = os.path.join(t, "p5.jsonl")
        cls.an = os.path.join(t, "an.json")
        cls.ledger = os.path.join(t, "ledger.jsonl")
        cls.costs = os.path.join(t, "costs.json")
        cls.alerts = os.path.join(t, "alerts")
        os.makedirs(os.path.join(cls.alerts, "live"))
        closes = [100.0 * 1.005 ** i for i in range(400)]                          # a steady rise: every day with history is "bull"
        trades = [[day_ts(D0 + 150, 12), day_ts(D0 + 150, 16), 5000.0], [day_ts(D0 + 160, 10), day_ts(D0 + 160, 14), 5000.0], [day_ts(D0 + 160, 12), day_ts(D0 + 160, 15), 4000.0]]
        with open(cls.p5, "w") as fh:
            fh.write(json.dumps({"type": "meta", "btc_days": list(range(D0 - 100, D0 + 300)), "btc_closes": closes[:400]}) + "\n")
            fh.write(json.dumps(run_line("p5bounce@none", "vantage_btc_v1", trades, jump_day=D0 + 150)) + "\n")
            fh.write(json.dumps(run_line("p5bounce@S_london", "vantage_btc_v1", trades[:1])) + "\n")
            fh.write(json.dumps(run_line("p5bounce@rnd_S_london", "vantage_btc_v1", trades[:2])) + "\n")
        with open(cls.ledger, "w") as fh:
            fh.write(json.dumps({"event": "run"}) + "\n" + json.dumps({"event": "search_plan_p5", "cap": 126}) + "\n")
        with open(cls.costs, "w") as fh:
            json.dump({"retrieved": "2026-11-14", "status_note": "UNVERIFIED all", "profiles": {"vantage_btc_v1": {"label": "L", "status": "UNVERIFIED", "round_trip_bps": 3.0,
                      "funding_long_annual_pct": 18.2, "note": "n", "derivation": {"round_trip_bps": "measured"}}},
                      "figures": [{"name": "Spread", "value": None, "kind": "not_found", "status": "UNVERIFIED", "source_url": "https://example.test", "note": "n"}]}, fh)
        now = time.gmtime()
        cls.hb = {"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", now), "last_bar_ts": 5, "last_price": 100.0, "bars": 9, "mode": "dry-run", "modes": {"briefing": "dry-run"}, "armed_live": 0, "notice_sender": {}}
        json.dump(cls.hb, open(os.path.join(cls.alerts, "heartbeat.json"), "w"))
        with open(os.path.join(cls.alerts, "forward_log.jsonl"), "w") as fh:
            fh.write(json.dumps({"event": "briefing", "date": "2026-11-14", "mode": "dry-run", "evidence_tier": "INFORMATION", "vol": "high", "flags": {"RG1": True, "RG2": None}, "utc": "2026-11-14T07:30:00Z"}) + "\n")
            fh.write(json.dumps({"event": "signal", "type": "BUY", "mode": "dry-run", "evidence_tier": "UNPROVEN", "utc": "2026-11-14T10:00:00Z", "hash": "x"}) + "\n")
        cls.approved = os.path.join(t, "approved.json")
        json.dump({"approved": []}, open(cls.approved, "w"))
        cls.store = FakeStore(os.path.join(t, "none3.jsonl"), os.path.join(t, "none3.json"), phase4_path=os.path.join(t, "n4"), phase4_analysis_path=os.path.join(t, "n4a"),
                              archive_path=os.path.join(t, "arch"), exploratory_path=os.path.join(t, "expl"))
        cls.views = Views(cls.store, p5_results=cls.p5, p5_analysis=cls.an, p3_results=os.path.join(t, "none3.jsonl"), ledger=cls.ledger, costs=cls.costs, alerts_dir=cls.alerts,
                          approved=cls.approved)
        cls.server = srv.AppServer(0, cls.store, views=cls.views)
        cls.port = cls.server.server_address[1]
        threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def get(self, path, host=None, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        h = {"Host": host or "127.0.0.1:%d" % self.port}
        h.update(headers or {})
        try:
            c.request("GET", path, headers=h)
            r = c.getresponse()
            body = r.read()
            return r.status, (json.loads(body) if body[:1] in (b"{", b"[") else body)
        finally:
            c.close()


class Maths(unittest.TestCase):
    def test_trade_pnl_only_for_sole_trades_and_equals_the_equity_change(self):
        days = list(range(100, 110))
        eq = [100.0, 100.0, 102.0, 102.0, 105.0, 105.0, 106.0, 106.0, 106.0, 106.0]
        sole = [day_ts(102, 5), day_ts(102, 9), 50.0]
        a, b = [day_ts(104, 1), day_ts(104, 4), 10.0], [day_ts(104, 2), day_ts(104, 5), 10.0]
        out = derive_trade_pnl(days, eq, [sole, a, b])
        self.assertAlmostEqual(out[0][0], 2.0)
        self.assertAlmostEqual(out[0][1], 0.02)
        self.assertEqual(out[1], (None, None))                  # two trades share day 104: the result cannot be split honestly
        self.assertEqual(out[2], (None, None))
        self.assertEqual(derive_trade_pnl(days, eq, [[day_ts(99, 1), day_ts(99, 2), 1.0]]), [(None, None)])      # outside the stored days
        multi = derive_trade_pnl(days, eq, [[day_ts(102, 20), day_ts(104, 3), 1.0]])                              # spans three days, alone on all
        self.assertAlmostEqual(multi[0][0], 105.0 - 100.0)

    def test_window_stats_and_regimes_and_dates(self):
        days = list(range(17900, 17960))
        eq = [100.0 * 1.01 ** i for i in range(60)]
        s = window_stats(days, eq, lambda d: True)
        self.assertAlmostEqual(s["ret"], 1.01 ** 59 - 1.0, places=9)
        self.assertEqual(s["maxDrawdown"], 0.0)
        self.assertEqual(window_stats(days, eq, lambda d: False)["ret"], None)
        reg = regime_by_day(list(range(300)), [100.0 * 1.01 ** i for i in range(300)])
        self.assertIsNone(reg[10])
        self.assertEqual(reg[200], "bull")
        self.assertEqual(iso_to_day("1970-01-02"), 1)
        for bad in ("2023-13-01", "x", "2023-1-1", None, "2023-01-01T00"):
            self.assertIsNone(iso_to_day(bad))


class Endpoints(Fixture):
    RID = "p5bounce@none~vantage_btc_v1"

    def test_trades_view_derives_only_what_is_honest_and_says_so(self):
        st, j = self.get("/api/trades?id=" + self.RID.replace("@", "%40"))
        self.assertEqual(st, 200)
        self.assertEqual((j["tradesTotal"], j["derivable"]), (3, 1))
        self.assertTrue(j["hasTrades"])
        row = [r for r in j["table"] if r["pnlPct"] is not None][0]
        self.assertAlmostEqual(row["pnlPct"], 1.001 * 1.02 - 1.0, places=6)
        self.assertEqual(len([r for r in j["table"] if r["pnlPct"] is None]), 2)
        self.assertIn("DERIVED and APPROXIMATE", j["note"])
        self.assertIn("rather than invented", j["note"])
        self.assertEqual(j["medianHours"], 4.0)                                  # holds are 4 h, 4 h and 3 h: the median is 4
        self.assertLessEqual(len(j["table"]), 500)

    def test_run_without_trades_says_so(self):
        with open(self.p5, "a") as fh:
            fh.write(json.dumps(run_line("p5bounce@V_low", "vantage_btc_v1", [])) + "\n")
        st, j = self.get("/api/trades?id=p5bounce%40V_low~vantage_btc_v1")
        self.assertEqual(st, 200)
        self.assertFalse(j["hasTrades"])
        self.assertIn("No trades are stored", j["note"])

    def test_equity_zoom_rebases_and_states_it_is_daily(self):
        st, j = self.get("/api/equity?id=%s&from=%s&to=%s" % (self.RID.replace("@", "%40"), "2019-01-01" if False else "2019-03-01", "2019-04-01"))
        self.assertEqual(st, 200)
        if j["empty"]:                                                          # fixture days are in 2018: ask for them explicitly
            from app.data import day_to_iso
            st, j = self.get("/api/equity?id=%s&from=%s&to=%s" % (self.RID.replace("@", "%40"), day_to_iso(D0 + 10), day_to_iso(D0 + 40)))
        self.assertFalse(j["empty"])
        self.assertAlmostEqual(j["equity"][0], 100.0)
        self.assertEqual(len(j["days"]), len(j["drawdown"]))
        self.assertIn("Daily closing equity only", j["note"])
        self.assertAlmostEqual(j["stats"]["ret"], j["equity"][-1] / 100.0 - 1.0, places=6)

    def test_periods_year_regime_and_range(self):
        from app.data import day_to_iso
        y = int(day_to_iso(D0 + 150)[:4])
        st, j = self.get("/api/periods?group=phase5&kind=year&value=%d" % y)
        self.assertEqual(st, 200)
        self.assertEqual(len(j["rows"]), 3)
        self.assertIn("not a test", j["note"])
        self.assertIn("no trial was added", j["note"])
        st, j = self.get("/api/periods?group=phase5&kind=regime&value=bull")
        self.assertEqual(st, 200)
        self.assertTrue(all(r["nDays"] > 0 for r in j["rows"]))
        st, j = self.get("/api/periods?group=phase5&kind=regime&value=bear")
        self.assertEqual(st, 200)
        self.assertTrue(all(r["nDays"] == 0 and r["ret"] is None for r in j["rows"]))
        st, j = self.get("/api/periods?group=phase5&kind=range&from=%s&to=%s" % (day_to_iso(D0 + 100), day_to_iso(D0 + 200)))
        self.assertEqual(st, 200)
        none = [r for r in j["rows"] if r["strategyId"] == "p5bounce@none"][0]
        self.assertEqual(none["nTrades"], 3)
        st, j = self.get("/api/periods?group=phase3&kind=year&value=2021")
        self.assertEqual((st, j["rows"]), (200, []))                              # no Phase 3 file in the fixture: an empty list, not an error

    def test_refusals(self):
        for p in ("/api/trades", "/api/trades?id=", "/api/trades?id=a&id=b", "/api/trades?id=a&x=1", "/api/equity?id=a&from=2023-1-1", "/api/equity?id=a&from=2023-02-01&to=2023-01-01",
                  "/api/periods", "/api/periods?kind=year&value=1999", "/api/periods?kind=year&value=20x1", "/api/periods?kind=regime&value=sideways", "/api/periods?kind=range&from=2022-02-01",
                  "/api/periods?kind=range&from=2022-02-01&to=2022-01-01", "/api/periods?group=evil&kind=year&value=2021", "/api/trades?id=" + "a" * 400):
            self.assertEqual(self.get(p)[0], 400, p)
        for p in ("/api/trades?id=nope", "/api/equity?id=nope~x", "/api/trades?id=../../etc/passwd~x"):
            self.assertEqual(self.get(p)[0], 404, p)
        self.assertEqual(self.get("/api/trades?id=a", host="evil.com")[0], 403)
        self.assertEqual(self.get("/api/conditions", headers={"Origin": "http://evil.com"})[0], 403)
        self.assertEqual(self.get("/api/alerts", headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/conditions", body="{}", headers={"Host": "127.0.0.1:%d" % self.port, "Origin": "http://127.0.0.1:%d" % self.port, "Content-Type": "application/json",
                                                                 "X-Requested-With": "trade-app"})
        self.assertEqual(c.getresponse().status, 404)                              # no new write route
        c.close()


class Conditions(Fixture):
    def test_partial_state_counts_runs_against_the_registered_total(self):
        st, j = self.get("/api/conditions")
        self.assertEqual(st, 200)
        self.assertEqual((j["state"], j["recorded"], j["expected"]), ("partial", 3, 126))
        self.assertIn("Search in progress: 3 of 126", j["message"])
        base = [b for b in j["bases"] if b["base"] == "p5bounce"][0]
        row = [r for r in base["rows"] if r["condition"] == "S_london"][0]
        self.assertTrue(row["cond"]["preliminary"])
        self.assertTrue(row["cond"]["underpowered"])                                # 1 trade is far under 100
        self.assertTrue(row["matched"]["present"])

    def test_missing_results_give_a_plain_state(self):
        v = Views(self.store, p5_results=os.path.join(self.tmp.name, "no.jsonl"), p5_analysis=os.path.join(self.tmp.name, "no.json"), ledger=self.ledger, costs=self.costs,
                  alerts_dir=self.alerts, approved=self.approved)
        j = v.conditions()
        self.assertEqual((j["state"], j["bases"]), ("none", []))

    def test_complete_state_reads_the_analysis_and_flags_untestable(self):
        t = self.tmp.name
        p5 = os.path.join(t, "p5full.jsonl")
        lines = open(self.p5).read().splitlines()
        open(p5, "w").write("\n".join(lines) + "\n")
        an = os.path.join(t, "anfull.json")
        cell = lambda tr, ret, up: {"n_trades": tr, "time_in_market": 0.1, "total_return": ret, "funding_corrected_pp": {"single_wed": 1.0, "triple_wed": 0.5}, "cost_stress_drag_pp": 2.0,
                                    "label": "NULL", "underpowered": up, "dsr": {"dsr": 0.01}, "candidate": False, "perm_p_vs_none": 0.4}
        json.dump({"n_total_trials": 459, "candidates": [], "integrity": {"warnings": ["CODE HASH DIFFERS"]}, "configs": {"p5bounce@none": cell(900, 1.0, False), "p5bounce@S_london": cell(40, 0.2, True),
                  "p5bounce@rnd_S_london": cell(60, 0.1, True)}, "controls": [{"config": "p5bounce@S_london", "beats_none": False, "beats_matched": True, "ci_lo_vs_none": -0.0001, "ci_lo_vs_matched": 0.0002}]}, open(an, "w"))
        v = Views(self.store, p5_results=p5, p5_analysis=an, ledger=os.path.join(t, "no-ledger"), costs=self.costs, alerts_dir=self.alerts, approved=self.approved)
        j = v.conditions()
        self.assertEqual(j["state"], "complete")
        self.assertEqual(j["totalTrials"], 459)
        self.assertEqual(j["integrity"], ["CODE HASH DIFFERS"])
        row = [r for b in j["bases"] for r in b["rows"] if r["condition"] == "S_london"][0]
        self.assertTrue(row["cond"]["underpowered"])
        self.assertTrue(row["beatsMatched"])
        self.assertFalse(row["beatsNone"])
        self.assertAlmostEqual(row["ciLoVsMatchedBps"], 2.0)
        self.assertIn("UNTESTABLE", " ".join(j["notes"]))

    def test_analysis_older_than_the_results_is_not_trusted(self):
        t = self.tmp.name
        an = os.path.join(t, "anold.json")
        json.dump({"configs": {"p5bounce@none": {"n_trades": 1, "total_return": 0.0}}, "controls": [], "candidates": ["x"]}, open(an, "w"))
        v = Views(self.store, p5_results=self.p5, p5_analysis=an, ledger=os.path.join(t, "no-ledger"), costs=self.costs, alerts_dir=self.alerts, approved=self.approved)
        j = v.conditions()
        self.assertEqual(j["state"], "unanalysed")
        self.assertIsNone(j["nCandidates"])
        self.assertEqual(j["candidates"], [])


class Panels(Fixture):
    def test_costs_panel_shows_status_and_sources_read_only(self):
        st, j = self.get("/api/costs")
        self.assertEqual(st, 200)
        self.assertTrue(j["present"])
        self.assertEqual((j["active"], j["activeStatus"], j["verified"]), ("vantage_btc_v1", "UNVERIFIED", False))
        self.assertEqual(j["figures"][0]["source"], "https://example.test")
        self.assertEqual(j["figures"][0]["value"], "")
        before = open(self.costs).read()
        self.get("/api/costs")
        self.assertEqual(open(self.costs).read(), before)
        v = Views(self.store, costs=os.path.join(self.tmp.name, "missing.json"))
        self.assertFalse(v.costs()["present"])

    def test_alerts_panel_reports_modes_and_never_claims_live_for_dry_run(self):
        st, j = self.get("/api/alerts")
        self.assertEqual(st, 200)
        self.assertTrue(j["dryRun"]["fresh"])
        self.assertEqual(j["dryRun"]["modes"], {"briefing": "dry-run"})
        self.assertIsNone(j["live"])
        self.assertFalse(j["sendingLive"])
        self.assertEqual(j["lastBriefing"]["vol"], "high")
        self.assertEqual([r["tier"] for r in j["recent"]], ["UNPROVEN", "INFORMATION"])
        self.assertNotIn("hash", json.dumps(j["recent"]))
        self.assertIn("Nothing on this page can", j["note"])

    def test_alerts_panel_live_only_when_a_fresh_heartbeat_says_sent(self):
        hb = dict(self.hb, modes={"briefing": "sent", "x": "dry-run"}, mode="mixed")
        live = os.path.join(self.alerts, "live", "heartbeat.json")
        json.dump(hb, open(live, "w"))
        try:
            self.assertTrue(self.get("/api/alerts")[1]["sendingLive"])
            json.dump(dict(hb, utc="2020-01-01T00:00:00Z"), open(live, "w"))                 # a stale heartbeat proves nothing
            j = self.get("/api/alerts")[1]
            self.assertFalse(j["sendingLive"])
            self.assertFalse(j["live"]["fresh"])
        finally:
            os.unlink(live)

    def test_proven_strip_one_line_each_from_data(self):
        st, j = self.get("/api/proven")
        self.assertEqual(st, 200)
        self.assertEqual([x["k"] for x in j["lines"]], ["trials", "candidates", "holdout", "costs", "alerts"])
        text = {x["k"]: x["text"] for x in j["lines"]}
        self.assertIn("7 backtests", text["trials"])
        self.assertIn("Candidate count unavailable", text["candidates"])           # Phase 3 and 4 data are absent in this fixture: never read as "none"
        self.assertIn("sealed", text["holdout"])
        self.assertIn("UNVERIFIED", text["costs"])
        self.assertIn("placeholder", text["costs"])
        self.assertIn("practice mode", text["alerts"])
        for x in j["lines"]:
            self.assertNotIn("\n", x["text"])

    def test_proven_strip_does_not_claim_sealed_or_live_without_evidence(self):
        v = Views(self.store, costs=self.costs, alerts_dir=os.path.join(self.tmp.name, "nothing"), approved=self.approved, p5_results=os.path.join(self.tmp.name, "x"),
                  p5_analysis=os.path.join(self.tmp.name, "y"))
        j = v.proven({"holdoutSealed": False, "trials": {"count": 3}}, {"nCandidates": 1})
        text = {x["k"]: x["text"] for x in j["lines"]}
        self.assertIn("CHECK", text["holdout"])
        self.assertIn("Candidate count unavailable", text["candidates"])           # fail closed: an unreadable source is never "no candidates"
        self.assertIn("could not be loaded", text["candidates"])
        self.assertIsNone(j["candidates"])
        self.assertIn("no loop is running", text["alerts"])


class StripCandidates(Fixture):
    def full_store(self, cand3=False, cand4=False, cand5=()):
        from tests.app.test_phase4_view import synth
        t = self.tmp.name
        d3 = tempfile.mkdtemp(dir=t)
        runs, an4 = synth(d3, with_candidate=cand4)
        r3, a3 = os.path.join(d3, "r3.jsonl"), os.path.join(d3, "a3.json")
        open(r3, "w").close()
        json.dump({"n_trials_ledger": 5, "configs": {"x@a": {"label": "CANDIDATE" if cand3 else "NULL", "dsr": {"dsr": 0.5}}}}, open(a3, "w"))
        store = FakeStore(r3, a3, phase4_path=runs, phase4_analysis_path=an4, archive_path=os.path.join(t, "arch"), exploratory_path=os.path.join(t, "expl"))
        a5 = os.path.join(d3, "a5.json")
        json.dump({"configs": {}, "candidates": list(cand5), "controls": []}, open(a5, "w"))
        return store, Views(store, p5_results=os.path.join(d3, "none"), p5_analysis=a5, costs=self.costs, alerts_dir=self.alerts, approved=self.approved)

    def strip(self, store, views):
        return {x["k"]: x["text"] for x in views.proven(store.ledger_status(), store.phase4())["lines"]}, views.proven(store.ledger_status(), store.phase4())

    def test_all_sources_present_and_empty_says_none_passed(self):
        store, v = self.full_store()
        text, j = self.strip(store, v)
        self.assertIn("No strategy has passed every test", text["candidates"])
        self.assertEqual(j["candidates"], 0)
        self.assertEqual(j["candidatesMissing"], [])

    def test_candidates_are_counted_once_across_phases_and_any_missing_source_makes_the_count_unavailable(self):
        store, v = self.full_store(cand3=True, cand4=True, cand5=("p5x@y",))
        text, j = self.strip(store, v)
        self.assertEqual(j["candidates"], 3)                                          # one per phase, none counted twice
        self.assertIn("3 strategy setting", text["candidates"])
        store, v = self.full_store(cand5=("same", "same"))
        self.assertEqual(self.strip(store, v)[1]["candidates"], 1)                    # the same id listed twice is one candidate
        broken = Views(store, p5_results=os.path.join(self.tmp.name, "none"), p5_analysis=os.path.join(self.tmp.name, "missing.json"), costs=self.costs, alerts_dir=self.alerts,
                       approved=self.approved)
        t2, j2 = self.strip(store, broken)
        self.assertIn("the Phase 5 analysis", t2["candidates"])
        self.assertIsNone(j2["candidates"])

    def test_status_failure_makes_the_count_unavailable(self):
        store, v = self.full_store()
        j = v.proven({"state": "FAILED"}, store.phase4())
        self.assertIn("the ledger status", j["lines"][1]["text"])

    def _hb(self, name, **kw):
        path = os.path.join(self.alerts, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        json.dump(dict(self.hb, **kw), open(path, "w"))
        return path

    def test_armed_live_alerts_and_the_notice_sender_come_only_from_fresh_heartbeats(self):
        store, v = self.full_store()
        line = lambda: {x["k"]: x["text"] for x in v.proven(store.ledger_status(), store.phase4())["lines"]}["alerts"]
        live = self._hb(os.path.join("live", "heartbeat.json"), modes={"briefing": "dry-run", "t": "dry-run"}, armed_live=2, notice_sender={"t": True}, mode="dry-run (live notices ON)")
        try:
            j = self.get("/api/alerts")[1]
            self.assertEqual((j["armedLive"], j["noticeSender"], j["sendingLive"]), (2, True, False))
            self.assertIn("2 live alert(s) are still open and CLOSE notices can go out live", line())
            # armed live alerts but the FRESH heartbeat has NO notice sender: tell him to manage them in MT5
            self._hb(os.path.join("live", "heartbeat.json"), modes={"t": "dry-run"}, armed_live=2, notice_sender={"t": False})
            self.assertIn("NO live notice sender is running: manage them in MT5", line())
            # a notice sender claimed only by a STALE heartbeat counts for nothing
            self._hb(os.path.join("live", "heartbeat.json"), utc="2020-01-01T00:00:00Z", modes={"t": "dry-run"}, armed_live=2, notice_sender={"t": True})
            j = self.get("/api/alerts")[1]
            self.assertEqual((j["armedLive"], j["armedLiveStale"], j["noticeSender"]), (0, 2, False))
            self.assertIn("stale", line())
            self.assertIn("manage them in MT5", line())
        finally:
            os.unlink(live)

    def test_a_dry_run_heartbeat_never_supplies_a_notice_sender_in_the_fixture_or_the_panel(self):
        j = self.get("/api/alerts")[1]
        self.assertFalse(j["noticeSender"])
        self.assertEqual(j["armedLive"], 0)
        self.assertFalse(any(self.hb.get("notice_sender", {}).values()))

    def test_recent_rows_show_delivery_states(self):
        log = os.path.join(self.alerts, "forward_log.jsonl")
        before = open(log).read()
        with open(log, "a") as fh:
            for sid, extra in (("c1", {"event": "sent_ok"}), ("v1", {"event": "send_failed", "terminal": True}), ("a1", {"event": "send_ambiguous"}), ("u1", None)):
                fh.write(json.dumps({"event": "signal", "type": "BUY", "id": sid, "mode": "sent", "evidence_tier": "UNPROVEN_FAILED", "utc": "2026-11-14T10:00:00Z", "unsent": True}) + "\n")
                if extra:
                    fh.write(json.dumps(dict(extra, id=sid)) + "\n")
        try:
            rows = {r["delivery"] for r in self.get("/api/alerts")[1]["recent"] if r["delivery"]}
            self.assertEqual(rows, {"confirmed", "void (not armed)", "ambiguous (armed)", "unconfirmed (armed)"})
        finally:
            open(log, "w").write(before)

    def test_a_missing_candidates_key_in_the_phase5_analysis_is_unavailable_not_zero(self):
        store, v = self.full_store()
        an = os.path.join(self.tmp.name, "an_nokey.json")
        json.dump({"configs": {}, "controls": []}, open(an, "w"))
        v2 = Views(store, p5_results=os.path.join(self.tmp.name, "none"), p5_analysis=an, costs=self.costs, alerts_dir=self.alerts, approved=self.approved)
        j = v2.proven(store.ledger_status(), store.phase4())
        self.assertIsNone(j["candidates"])
        self.assertIn("Phase 5 candidate list", j["lines"][1]["text"])

    def test_panel_javascript_guards_and_names_what_is_live(self):
        js = open(os.path.join(ROOT, "app", "static", "app.js")).read()
        self.assertIn("if (my !== PER_SEQ) return; clear(out)", js)                       # the failure path obeys the sequence token too
        self.assertIn("Only the BRIEFING is live", js)
        self.assertIn("LIVE TRADE ALERTS are on", js)
        doc = open(os.path.join(ROOT, "app", "server.py")).read().split('"""')[1]
        self.assertIn("/api/run-preview", doc)
        self.assertIn("/api/run-start", doc)

    def test_costs_panel_distinguishes_the_phases(self):
        j = self.get("/api/costs")[1]
        p = [x for x in j["profiles"] if x["id"] == "vantage_btc_v1"][0]
        self.assertIn("Phase 5", p["usedBy"])
        self.assertIn("UNVERIFIED", p["usedBy"])


class Hardening(Fixture):
    def test_non_ascii_digits_in_the_year_are_a_400_not_a_crash(self):
        for v in ("%D9%A2%D9%A0%D9%A2%D9%A1", "%EF%BC%92%EF%BC%90%EF%BC%92%EF%BC%91", "%C2%B2%C2%B2%C2%B2%C2%B2"):
            self.assertEqual(self.get("/api/periods?kind=year&value=" + v)[0], 400, v)

    def test_trades_note_says_the_win_share_is_selection_biased(self):
        j = self.get("/api/trades?id=p5bounce%40none~vantage_btc_v1")[1]
        self.assertIn("selection-biased", j["note"])

    def test_front_end_guards_against_races_and_does_not_rank_periods_by_winner(self):
        js = open(os.path.join(ROOT, "app", "static", "app.js")).read()
        self.assertIn("STRIP_SEQ", js)
        self.assertIn("PER_SEQ", js)
        self.assertIn("a.strategyId < b.strategyId", js)                              # periods are listed by name, not by best return
        self.assertNotIn("b.ret === null ? -9", js)
        self.assertIn('j.group === "phase5"', js)                                     # a Phase 5 row opens an inline detail instead of a 404
        v = open(os.path.join(ROOT, "app", "views.py")).read()
        self.assertIn("_p5lock", v)

    def test_phase5_rows_have_working_trade_and_equity_endpoints(self):
        rid = "p5bounce%40none~vantage_btc_v1"
        self.assertEqual(self.get("/api/trades?id=" + rid)[0], 200)
        self.assertEqual(self.get("/api/equity?id=" + rid)[0], 200)

    def test_concurrent_loads_of_the_phase5_data_are_safe(self):
        errs = []

        def work():
            try:
                for _ in range(20):
                    self.views.conditions()
            except Exception as e:
                errs.append(e)
        ts = [threading.Thread(target=work) for _ in range(6)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(errs, [])

    def test_holdout_wording_claims_only_what_the_evidence_supports(self):
        store, v = StripCandidates.full_store(self)
        text = {x["k"]: x["text"] for x in v.proven(store.ledger_status(), store.phase4())["lines"]}
        self.assertNotIn("untouched", text["holdout"])
        self.assertIn("no unlock", text["holdout"])


class Round5(StripCandidates):
    def _hb(self, name, **kw):
        path = os.path.join(self.alerts, name)
        os.makedirs(os.path.dirname(path), exist_ok=True)
        json.dump(dict(self.hb, **kw), open(path, "w"))
        return path

    def test_a_fresh_heartbeat_without_a_valid_armed_live_reads_as_unknown_not_zero(self):
        store, v = self.full_store()
        line = lambda: {x["k"]: x["text"] for x in v.proven(store.ledger_status(), store.phase4())["lines"]}["alerts"]
        path = os.path.join(self.alerts, "heartbeat.json")
        saved = open(path).read()
        try:
            for bad in ({}, {"armed_live": "2"}, {"armed_live": None}, {"armed_live": True}, {"armed_live": 1.5}):
                data = dict(self.hb)
                data.pop("armed_live", None)
                data.update(bad)
                json.dump(data, open(path, "w"))
                j = self.get("/api/alerts")[1]
                self.assertTrue(j["armedLiveUnknown"], bad)
                self.assertEqual(j["armedLive"], 0)
                self.assertIn("unknown, not zero", line())
                self.assertNotIn("no live alert is open", line())
            json.dump(dict(self.hb, armed_live=0, notice_sender={}), open(path, "w"))
            j = self.get("/api/alerts")[1]
            self.assertFalse(j["armedLiveUnknown"])
            self.assertIn("no live alert is open", line())                              # a reported zero is zero
        finally:
            open(path, "w").write(saved)

    def test_live_sender_names_in_the_front_end_come_from_fresh_heartbeats_only(self):
        js = open(os.path.join(ROOT, "app", "static", "app.js")).read()
        self.assertIn("function liveNames(hb) { return hb && hb.fresh ?", js)
        self.assertIn("UNKNOWN (not reported)", js)

    def test_delivery_state_is_read_over_the_whole_log_not_only_the_tail(self):
        log = os.path.join(self.alerts, "forward_log.jsonl")
        before = open(log).read()
        with open(log, "a") as fh:
            fh.write(json.dumps({"event": "signal", "type": "BUY", "id": "old1", "mode": "sent", "evidence_tier": "UNPROVEN_FAILED", "utc": "2026-11-14T09:00:00Z"}) + "\n")
            fh.write(json.dumps({"event": "send_failed", "id": "old1", "terminal": True}) + "\n")
            for i in range(30):                                                          # push the failure line out of any 25-row window
                fh.write(json.dumps({"event": "briefing", "date": "2026-11-1%d" % (i % 10), "mode": "dry-run", "evidence_tier": "INFORMATION", "utc": "2026-11-14T10:00:00Z"}) + "\n")
            fh.write(json.dumps({"event": "signal", "type": "BUY", "id": "new1", "mode": "sent", "evidence_tier": "UNPROVEN_FAILED", "utc": "2026-11-14T11:00:00Z"}) + "\n")
            fh.write(json.dumps({"event": "sent_ok", "id": "new1"}) + "\n")
        try:
            rows = self.get("/api/alerts")[1]["recent"]
            self.assertEqual([r["delivery"] for r in rows if r["delivery"]], ["confirmed"])         # only the newest BUY is within the last 25 rows
            self.assertGreater(len(rows), 0)
        finally:
            open(log, "w").write(before)
        src = open(os.path.join(ROOT, "app", "views.py")).read()
        self.assertIn("delivery_state(", src)
        self.assertIn("MAX_LOG_WHOLE", src)                                              # the whole-log read is bounded


class Static(unittest.TestCase):
    def test_front_end_has_no_new_write_path_and_every_new_tab_exists(self):
        js = open(os.path.join(ROOT, "app", "static", "app.js")).read()
        html = open(os.path.join(ROOT, "app", "static", "index.html")).read()
        self.assertEqual(js.count('method: "POST"'), 1)                            # only the existing gated run POST
        for tab in ("periods", "conditions", "costs", "alerts"):
            self.assertIn('data-tab="%s"' % tab, html)
            self.assertIn('id="view-%s"' % tab, html)
        for needle in ("/api/trades", "/api/equity", "/api/periods", "/api/conditions", "/api/costs", "/api/alerts", "/api/proven"):
            self.assertIn(needle, js)
        self.assertNotIn("<script>", html)
        css = open(os.path.join(ROOT, "app", "static", "app.css")).read()
        self.assertIn("prefers-color-scheme: dark", css)                            # both themes
        self.assertIn("var(--good)", css)                                           # new chart colours come from theme variables, not fixed values

    def test_views_module_never_writes(self):
        src = open(os.path.join(ROOT, "app", "views.py")).read()
        for bad in ("open(self.p5_results, \"w\"", "\"w\")", "'w')", "subprocess", "os.system"):
            self.assertNotIn(bad, src)


if __name__ == "__main__":
    unittest.main()
