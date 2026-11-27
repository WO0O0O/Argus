"""the reviewer's second review of the alert layer: kill switch vs open positions, unconfirmed alerts in the budget, evidence floor, CLOSE detail, time exits on stale data,
level-scan start, and the low items. No network (sockets blocked here), no token, nothing sent."""
import contextlib
import io
import json
import logging
import os
import socket
import tempfile
import unittest
from unittest import mock

from src.alerts import constants as C
from src.alerts import evidence
from src.alerts import sender as S
from src.alerts import service as SV
from src.alerts.bars import BarStore
from src.alerts.feed import HARD_FLOOR_TS
from src.alerts.forward_log import ForwardLog
from src.alerts.service import Service
from src.alerts.signals import strategy_key
from tests.alerts.test_review_fixes import ALL, DAN2, ENV, FAKE, PATHS, REQ, T0, FakeFeed, FakeSender, flat, load_cli

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PATCHES, ATTEMPTS = [], []


def setUpModule():
    def blocked(*a, **k):
        ATTEMPTS.append(1)
        raise OSError("network disabled in these tests")
    for target, name in ((socket.socket, "connect"), (socket.socket, "connect_ex"), (socket, "create_connection"), (socket, "getaddrinfo")):
        p = mock.patch.object(target, name, blocked)
        p.start()
        _PATCHES.append(p)


def tearDownModule():
    while _PATCHES:
        _PATCHES.pop().stop()
    if ATTEMPTS:
        raise AssertionError("these tests attempted %d network operations" % len(ATTEMPTS))


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.log = ForwardLog(os.path.join(self.d.name, "log.jsonl"))
        self.fs = FakeSender()

    def seed(self, key, sid="b1", sent=None, stop=95.0, tp=104.0, mode="fake", decision="accept", bar_ts=None, ref=100.0, risk=25.0, margin=5.0, family="reversal"):
        sent = T0 + 10 * 3600 if sent is None else sent
        ev = {"event": "signal", "id": sid, "strategy": key, "strategy_id": family, "type": "BUY", "mode": mode, "sent_ts": sent, "ref_price": ref, "stop": stop, "tp": tp,
              "risk_gbp": risk, "margin_gbp": margin, "tranche": 1, "evidence_tier": "UNPROVEN"}
        if bar_ts is not None:
            ev["bar_ts"] = bar_ts
        self.log.append(ev)
        if decision:
            self.log.record_decision(sid, decision, now=sent + 30)


# ---------------------------------------------------------------- a. kill switch must not hide an open live position
class TestNoticeSender(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.ap = os.path.join(self.d.name, "approved.json")
        json.dump({"approved": []}, open(self.ap, "w"))                               # NOTHING is approved
        self.sent = []

        class R:
            status = 200

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False
        self.opener = lambda req: (self.sent.append(1), R())[1]

    def notice(self, env=None, send_flag=True):
        return S.TelegramSender(env=dict(ENV) if env is None else env, opener=self.opener, key=None, send_flag=send_flag, approved_path=self.ap, notice=True)

    def test_a_notice_sender_sends_with_no_approved_key_but_still_needs_intent_alerts_live_and_credentials(self):
        self.assertTrue(self.notice().send("CLOSE BTCUSD  (ALERT ONLY: no order placed)\nx"))
        self.assertEqual(len(self.sent), 1)
        with self.assertRaises(S.LiveBlocked):
            self.notice(send_flag=False).send("x")                                      # no --send intent
        with self.assertRaises(S.LiveBlocked):
            self.notice(dict(ENV, ALERTS_LIVE="0")).send("x")
        env = dict(ENV)
        s = self.notice(env)
        env["TELEGRAM_BOT_TOKEN"] = "broken"
        with self.assertRaises(S.LiveBlocked):
            s.send("x")
        self.assertEqual(len(self.sent), 1)

    def test_a_normal_sender_still_needs_the_key(self):
        with self.assertRaises(S.LiveBlocked):
            S.TelegramSender(env=dict(ENV), opener=self.opener, key="abc", send_flag=True, approved_path=self.ap).send("x")
        self.assertEqual(self.sent, [])
        self.assertTrue(S.live_allowed(True, None, dict(ENV), self.ap, check_key=False)[0])
        self.assertFalse(S.live_allowed(True, None, dict(ENV), self.ap)[0])


class TestKillSwitchKeepsOpenPositionsVisible(Base):
    def make_runtime(self, cli, ap, now):
        cli.LOG, cli.LIVE_DIR = os.path.join(self.d.name, "f.jsonl"), os.path.join(self.d.name, "live")
        cli.BARS, cli.DAILY = os.path.join(self.d.name, "b.csv"), os.path.join(self.d.name, "d.csv")
        cli.HEARTBEAT, cli.LOOPLOG = os.path.join(self.d.name, "hb.json"), os.path.join(self.d.name, "l.log")
        cfg = cli.load_config(os.path.join(self.d.name, "none.json"))
        cfg["daily_seed"] = False
        cfg["eval_days"] = 20
        rows = flat(now // 86400 * 86400 - 3 * 86400, 60 * 24 * 3 + 12 * 60)
        strategies = [{"name": "t", "stop_pct": 0.02, "request": REQ}]
        return cli.Runtime(cfg, True, feed=FakeFeed(rows), log=ForwardLog(cli.LOG), calendar=ALL, strategies=strategies, out=lambda t: None), rows

    def test_removing_the_key_stops_new_buys_but_the_close_for_an_already_sent_live_buy_still_goes_out_and_a_warning_is_logged(self):
        cli = load_cli()
        now = 1_800_000_000 // 86400 * 86400 + 9 * 3600 + 5                              # a UTC morning
        key = strategy_key(REQ)
        ap = os.path.join(self.d.name, "approved.json")
        json.dump({"approved": ["briefing", key]}, open(ap, "w"))
        sent, texts = [], []

        class R:
            status = 200

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

        def fake_urlopen(req, timeout=None):
            texts.append(json.loads(req.data)["text"])
            return R()
        stream = io.StringIO()
        lg = logging.getLogger("kill-test")
        lg.handlers = [logging.StreamHandler(stream)]
        lg.setLevel(logging.INFO)
        lg.propagate = False
        cli._logger = lambda *a, **k: lg
        with mock.patch.object(SV, "APPROVED_PATH", ap), mock.patch.dict(os.environ, ENV), mock.patch("urllib.request.urlopen", fake_urlopen):
            rt, rows = self.make_runtime(cli, ap, now)
            svc = rt.services[0]
            self.assertEqual(svc.mode, "sent")
            self.log = rt.log
            # a LIVE buy that the owner acted on, sent 2 hours ago, whose target the stored bars have already touched
            hit_ts = now - 3600
            rows[(hit_ts - rows[0][0]) // 60] = (hit_ts, 100.0, 106.0, 100.0, 100.0, 1.0)
            rt.feed.rows = rows
            self.seed(svc.key, sid="live1", mode="sent", sent=now - 7200, bar_ts=now - 7260, decision="accept")
            json.dump({"approved": ["briefing"]}, open(ap, "w"))                          # the KILL SWITCH for the strategy
            acts = cli.cycle(rt, now)
            self.assertEqual(rt.services[0].mode, "dry-run")                             # NEW buys now go to dry-run
            closes = [t for t in texts if t.startswith("CLOSE")]
            self.assertEqual(len(closes), 1, texts)                                      # ... but the CLOSE for the live buy was SENT, with no approved key
            self.assertIn("alert live1", closes[0])
            self.assertTrue([e for e in rt.log.events() if e.get("event") == "signal" and e.get("type") == "CLOSE" and e.get("mode") == "sent"])
            self.assertIn("WARNING: the approved key", stream.getvalue())
            self.assertIn("CLOSE, flat and DATA STALE notices", stream.getvalue())
        self.assertEqual(sent, [])

    def test_data_stale_and_flat_notices_for_a_live_alert_keep_working_after_the_key_is_removed(self):
        s = Service(FakeFeed(flat(T0, 12 * 60)), FakeSender(mode="dry-run"), self.log, DAN2, PATHS, stop_pct=0.02, calendar=ALL, flat_hour=20,
                    close_sender=FakeSender(mode="sent"), dry_sender=FakeSender(mode="dry-run"))
        s.rows = flat(T0, 12 * 60)
        self.seed(s.key, sid="L1", mode="sent", sent=T0 + 10 * 3600, stop=10.0, tp=900.0, bar_ts=T0 + 10 * 3600 - 60)
        acts = s.run_once(T0 + 11 * 3600, refreshed=True)                                # bars end 11:59: fresh-ish? 1 minute old is fine; make them stale instead
        s.rows = flat(T0, 10 * 60)                                                        # data stops at 09:59
        acts = s.run_once(T0 + 11 * 3600, refreshed=True)
        self.assertIn("data_stale", [a["action"] for a in acts])
        self.assertTrue(any("DATA STALE" in t for t in s.close_sender.texts))             # sent through the NOTICE sender, mode sent
        self.assertEqual(s.sender.texts, [])
        self.assertTrue([e for e in self.log.events() if e["event"] == "data_stale" and e["mode"] == "sent"])
        s.rows = flat(T0, 20 * 60)
        acts = s.run_once(T0 + 20 * 3600 + 5, refreshed=True)
        self.assertTrue(any("flat by 20:00 UTC" in t for t in s.close_sender.texts))

    def test_a_new_buy_never_uses_the_notice_sender(self):
        rows = flat(T0, 9 * 60) + flat(T0 + 9 * 3600, 60, 97.0)
        notice = FakeSender(mode="sent")
        s = Service(FakeFeed(rows), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL, close_sender=notice)
        s.run_once(rows[-1][0] + 65)
        self.assertEqual(len(self.fs.texts), 1)
        self.assertEqual(notice.texts, [])

    def test_live_alert_armed_but_no_live_sender_is_warned_once(self):
        s = Service(FakeFeed(flat(T0, 12 * 60)), FakeSender(mode="dry-run"), self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = flat(T0, 12 * 60)
        self.seed(s.key, sid="L2", mode="sent", sent=T0 + 10 * 3600, stop=10.0, tp=900.0)
        first = s.run_once(T0 + 12 * 3600, refreshed=True)
        self.assertIn("warning", [a["action"] for a in first])
        self.assertIn("manage them in MT5", [a for a in first if a["action"] == "warning"][0]["reason"])
        self.assertNotIn("warning", [a["action"] for a in s.run_once(T0 + 12 * 3600 + 60, refreshed=True)])


# ---------------------------------------------------------------- b. unconfirmed alerts count in the budget
class TestUnconfirmedCountsInTheBudget(Base):
    def sig(self):
        return {"type": "BUY", "bar_ts": T0 + 10 * 3600, "ref_price": 100.0, "sl": None, "tp": 104.0}

    def test_an_unanswered_alert_counts_toward_tranche_risk_and_margin_and_is_listed(self):
        s = Service(FakeFeed([]), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = flat(T0, 10 * 60)
        self.seed(s.key, sid="u1", sent=T0 + 9 * 3600, decision=None, risk=25.0, margin=30.0)       # sent an hour ago, never answered
        now = T0 + 10 * 3600
        self.assertEqual(self.log.open_buys(s.key, "fake", now), [])                       # the old accounting would have ignored it
        r = s._buy("new1", self.sig(), "r", now)
        self.assertEqual(r["action"], "alert")
        text = self.fs.texts[-1]
        self.assertIn("Tranche T2", text)                                                  # tranche 2: the unanswered one is tranche 1
        self.assertIn("EARLIER alerts still unanswered", text)
        self.assertIn("u1", text)
        self.assertIn("Campaign risk after this: GBP", text)
        ev = [e for e in self.log.events() if e.get("id") == "new1" and e["event"] == "signal"][0]
        self.assertEqual(ev["tranche"], 2)
        self.assertLessEqual(25.0 + ev["risk_gbp"], C.CAMPAIGN_RISK_GBP)

    def test_four_unanswered_alerts_block_the_fifth(self):
        s = Service(FakeFeed([]), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = flat(T0, 10 * 60)
        for i in range(4):
            self.seed(s.key, sid="u%d" % i, sent=T0 + 8 * 3600 + i * 60, decision=None)
        r = s._buy("new", self.sig(), "r", T0 + 10 * 3600)
        self.assertEqual(r["action"], "suppressed")
        self.assertIn("all four tranches already open", r["reason"])
        self.assertIn("unanswered", r["reason"])

    def test_an_explicit_ignore_frees_the_budget(self):
        s = Service(FakeFeed([]), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = flat(T0, 10 * 60)
        self.seed(s.key, sid="u1", sent=T0 + 9 * 3600, decision="ignore")
        self.assertEqual(s._buy("n", self.sig(), "r", T0 + 10 * 3600)["action"], "alert")
        self.assertIn("Tranche T1", self.fs.texts[-1])
        self.assertNotIn("EARLIER alerts", self.fs.texts[-1])


# ---------------------------------------------------------------- c. evidence floor
class TestEvidenceFloor(unittest.TestCase):
    def test_the_shipped_dan_strat_alert_strategy_is_unproven_failed_with_a_reason(self):
        cfg = json.load(open(os.path.join(ROOT, "config", "alerts_config.json")))
        d = evidence.load()
        for s in cfg["dry_run_strategies"]:
            key = strategy_key(s["request"])
            tier = evidence.tier_for(key, family=s["request"]["family"])
            if s["request"]["family"] == "dan2":
                self.assertEqual(tier, "UNPROVEN_FAILED", s["name"])
                self.assertEqual(d["strategies"].get(key), "UNPROVEN_FAILED")             # also written in the file, with the reason
                self.assertIn("Phase 5", d["reasons"][key])
            self.assertNotEqual(tier, "UNPROVEN" if s["request"]["family"] in evidence.FAILED_FAMILIES else "x")

    def test_a_known_failed_family_can_never_resolve_to_plain_unproven(self):
        with tempfile.TemporaryDirectory() as t:
            missing, broken = os.path.join(t, "none.json"), os.path.join(t, "bad.json")
            open(broken, "w").write("{broken")
            for path in (missing, broken, evidence.PATH):
                for fam in evidence.FAILED_FAMILIES:
                    self.assertEqual(evidence.tier_for("ffffffffffffffff", path, family=fam), "UNPROVEN_FAILED", (path, fam))
            self.assertEqual(evidence.tier_for("ffffffffffffffff", missing, family="reversal"), "UNPROVEN")      # an untested family is merely unproven
        self.assertIn("dan2", evidence.FAILED_FAMILIES)
        s = Service(FakeFeed([]), FakeSender(), ForwardLog(os.path.join(tempfile.mkdtemp(), "l.jsonl")), DAN2, PATHS, calendar=ALL)
        self.assertEqual(s.tier, "UNPROVEN_FAILED")
        self.assertIn("tested and failed", s.tier_line())

    def test_the_decision_log_marks_d33_superseded_and_d31_updated(self):
        txt = open(os.path.join(ROOT, "docs", "DECISIONS.md")).read()
        d31 = [ln for ln in txt.splitlines() if ln.startswith("| D31 ")][0]
        d33 = [ln for ln in txt.splitlines() if ln.startswith("| D33 ")][0]
        self.assertIn("UNPROVEN_FAILED", d31)
        self.assertIn("superseded by D35", d33)


# ---------------------------------------------------------------- d, e, f, g: CLOSE detail, time limit, stale time exits, level start
class TestCloseDetailAndTimeExits(Base):
    def test_close_reason_names_the_alert_id_and_entry(self):
        rows = flat(T0, 12 * 60)
        i = (T0 + 10 * 3600 + 20 * 60 - T0) // 60
        rows[i] = (rows[i][0], 100.0, 106.0, 100.0, 100.0, 1.0)
        s = Service(FakeFeed(rows), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        self.seed(s.key, sid="abc123", ref=101.0, bar_ts=T0 + 10 * 3600 - 60)
        acts = s.run_once(T0 + 12 * 3600 + 5)
        text = [a for a in acts if a["action"] == "alert"][0]["text"]
        self.assertIn("target 104 reached on alert abc123 (entry about 101)", text)

    def test_the_24_hour_time_limit_fires_for_an_unconfirmed_alert_even_if_the_loop_was_down(self):
        rows = flat(T0, 60 * 60)
        s = Service(FakeFeed(rows), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        self.seed(s.key, sid="u", sent=T0 + 10 * 3600, stop=10.0, tp=900.0, decision=None)
        self.assertEqual([a for a in s.run_once(T0 + 33 * 3600, refreshed=True) if a["action"] == "alert"], [])   # 23 h in: nothing yet
        late = [a for a in s.run_once(T0 + 36 * 3600 + 30, refreshed=True) if a["action"] == "alert"]               # 26 h in (loop was asleep): still fires
        self.assertEqual(len(late), 1)
        self.assertIn("time limit", late[0]["text"])
        self.assertIn("never confirmed", late[0]["text"])
        self.assertEqual([a for a in s.run_once(T0 + 36 * 3600 + 90, refreshed=True) if a["action"] == "alert"], [])      # and only once

    def test_time_based_exits_run_even_when_bars_are_stale_and_show_the_price_as_unknown(self):
        s = Service(FakeFeed([]), self.fs, self.log, DAN2, PATHS, stop_pct=0.02, calendar=ALL, flat_hour=20)
        s.rows = flat(T0, 15 * 60)                                                         # data stopped at 14:59
        self.seed(s.key, sid="d1", sent=T0 + 10 * 3600, stop=10.0, tp=900.0, family="dan2")
        acts = s.run_once(T0 + 20 * 3600 + 5, refreshed=True)
        closes = [a for a in acts if a["action"] == "alert"]
        self.assertEqual(len(closes), 1)
        self.assertIn("flat by 20:00 UTC", closes[0]["text"])
        self.assertIn("UNKNOWN", closes[0]["text"])
        self.assertNotIn("Price about", closes[0]["text"])

    def test_24h_limit_with_stale_data(self):
        s = Service(FakeFeed([]), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = flat(T0, 12 * 60)
        self.seed(s.key, sid="t1", sent=T0 + 10 * 3600, stop=10.0, tp=900.0)
        acts = s.run_once(T0 + 35 * 3600, refreshed=True)
        self.assertEqual(len([a for a in acts if a["action"] == "alert"]), 1)
        self.assertIn("UNKNOWN", self.fs.texts[-1])

    def test_the_level_scan_starts_after_the_signal_bar_not_at_it(self):
        sig_bar = T0 + 10 * 3600
        rows = flat(T0, 12 * 60)
        i = (sig_bar - T0) // 60
        rows[i] = (sig_bar, 100.0, 120.0, 90.0, 100.0, 1.0)                                # the SIGNAL bar itself spikes through both levels, before the entry
        s = Service(FakeFeed(rows), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        self.seed(s.key, sid="g1", sent=sig_bar + 60, bar_ts=sig_bar)                      # sent exactly on the minute after the signal bar closed
        self.assertEqual([a for a in s.run_once(sig_bar + 3600, refreshed=True) if a["action"] == "alert"], [])
        j = i + 2
        rows[j] = (rows[j][0], 100.0, 105.0, 100.0, 100.0, 1.0)                            # a real hit two bars later
        s2 = Service(FakeFeed(rows), FakeSender(), ForwardLog(os.path.join(self.d.name, "l2.jsonl")), REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s2.rows = rows
        self.log = s2.log
        self.seed(s2.key, sid="g1", sent=sig_bar + 60, bar_ts=sig_bar)
        acts = s2.run_once(sig_bar + 3600, refreshed=True)
        self.assertIn("Level hit at 10:02 UTC", [a for a in acts if a["action"] == "alert"][0]["text"])


# ---------------------------------------------------------------- h. low items
class TestLowItems(unittest.TestCase):
    def test_scripts_are_executable(self):
        for n in ("run_alerts_live.sh", "install_alerts_loop.sh"):
            self.assertTrue(os.stat(os.path.join(ROOT, "scripts", n)).st_mode & 0o100, n)

    def test_barstore_floor_drops_cached_rows_below_it_and_never_asks_for_earlier_bars(self):
        with tempfile.TemporaryDirectory() as t:
            cache = os.path.join(t, "b.csv")
            old = flat(HARD_FLOOR_TS - 3600, 90)
            open(cache, "w").write("".join("%d,%s,%s,%s,%s,%s\n" % r for r in old))
            st = BarStore(None, cache, floor=HARD_FLOOR_TS)
            self.assertTrue(all(r[0] >= HARD_FLOOR_TS for r in st.rows))
            self.assertEqual(len(st.rows), 30)
            calls = []

            class F:
                earliest_ts = 0

                def fetch(self, start, now=None, **kw):
                    calls.append(start)
                    return []
            st2 = BarStore(F(), os.path.join(t, "empty.csv"), floor=HARD_FLOOR_TS, from_earliest=True)
            st2.refresh(HARD_FLOOR_TS + 10 ** 6)
            self.assertGreaterEqual(calls[0], HARD_FLOOR_TS)

    def test_calls_command_and_recent_price_use_the_floor(self):
        src = open(os.path.join(ROOT, "scripts", "alerts.py")).read()
        self.assertGreaterEqual(src.count("floor=HARD_FLOOR_TS"), 3)                       # Runtime, calls and _recent_price

    def test_once_send_respects_the_live_lock_and_the_live_cache(self):
        cli = load_cli()
        with tempfile.TemporaryDirectory() as t:
            cli.LIVE_DIR, cli.LOG = os.path.join(t, "live"), os.path.join(t, "f.jsonl")
            cli.BARS, cli.LOOPLOG = os.path.join(t, "alerts", "b.csv"), os.path.join(t, "alerts", "l.log")
            ap = os.path.join(t, "approved.json")
            key = strategy_key(REQ)
            json.dump({"approved": [key]}, open(ap, "w"))
            held = cli.acquire_lock(cli.paths_for(True)["lock"])
            self.assertIsNotNone(held)
            self.addCleanup(held.close)
            err, out = io.StringIO(), io.StringIO()
            with mock.patch.object(SV, "APPROVED_PATH", ap), mock.patch.dict(os.environ, ENV), mock.patch.object(cli, "BinanceKlines", side_effect=AssertionError("no feed")), \
                    contextlib.redirect_stderr(err), contextlib.redirect_stdout(out):
                rc = cli.main(["once", "--strategy", json.dumps(REQ), "--stop-pct", "0.02", "--send"])
            self.assertEqual(rc, 2)
            self.assertIn("a live loop is already running", err.getvalue())

    def test_once_dry_run_works_in_memory_when_the_dry_run_loop_holds_its_lock(self):
        cli = load_cli()
        with tempfile.TemporaryDirectory() as t:
            cli.LIVE_DIR, cli.LOG = os.path.join(t, "live"), os.path.join(t, "f.jsonl")
            cli.BARS, cli.LOOPLOG = os.path.join(t, "alerts", "b.csv"), os.path.join(t, "alerts", "l.log")
            held = cli.acquire_lock(cli.paths_for(False)["lock"])
            self.addCleanup(held.close)
            with mock.patch.object(cli, "BinanceKlines", lambda *a, **k: FakeFeed([])), contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["once", "--strategy", json.dumps(REQ), "--stop-pct", "0.02"]), 0)
            self.assertFalse(os.path.exists(cli.BARS))                                     # no cache written under the dry-run loop's feet

    def test_the_constants_test_says_it_is_only_a_drift_guard(self):
        src = open(os.path.join(ROOT, "tests", "alerts", "test_review_fixes.py")).read()
        self.assertIn("DRIFT GUARD ONLY", src)
        self.assertIn("drift guard", open(os.path.join(ROOT, "docs", "ALERTS_SETUP.md")).read().lower())


if __name__ == "__main__":
    unittest.main()
