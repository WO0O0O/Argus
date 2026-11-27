"""the reviewer's third review (alerts): armed-before-send, CLOSE retries, evidence fallback text, notice-sender visibility and allowlist, briefing backoff, dry-run book ownership,
shell tracing, stale documents. No network (sockets blocked here), no token, nothing sent."""
import calendar
import contextlib
import io
import json
import os
import socket
import tempfile
import unittest
from unittest import mock

from src.alerts import briefing as B
from src.alerts import evidence
from src.alerts import sender as S
from src.alerts.feed import HARD_FLOOR_TS, BinanceKlines
from src.alerts.forward_log import ForwardLog
from src.alerts.service import Service
from src.alerts.signals import strategy_key
from tests.alerts.test_review2 import Base
from tests.alerts.test_review_fixes import ALL, DAN2, ENV, PATHS, REQ, T0, FakeFeed, FakeSender, flat, load_cli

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


class FlakySender(FakeSender):
    def __init__(self, fails, exc=S.LiveBlocked, mode="sent"):
        super().__init__(mode=mode)
        self.fails, self.exc = fails, exc

    def send(self, text):
        if self.fails > 0:
            self.fails -= 1
            raise self.exc("blocked in test")
        return super().send(text)


class TestShellAndDocs(unittest.TestCase):
    def test_the_live_wrapper_turns_tracing_off_before_it_reads_the_token(self):
        src = open(os.path.join(ROOT, "scripts", "run_alerts_live.sh")).read()
        self.assertIn("set +x", src)
        self.assertIn("unsetopt xtrace", src)
        self.assertLess(src.index("unsetopt xtrace"), src.index('TELEGRAM_BOT_TOKEN="$(security find-generic-password'))
        self.assertLess(src.index("set +x"), src.index("security add-generic-password"))

    def test_no_stale_dates_provisional_wording_or_old_accounting_text(self):
        d29 = [ln for ln in open(os.path.join(ROOT, "docs", "DECISIONS.md")).read().splitlines() if ln.startswith("| D29 ")][0]
        self.assertNotIn("PROVISIONAL", d29)
        self.assertNotIn("provisionally", d29)
        self.assertIn("APPROVED by the owner", d29)
        guide = open(os.path.join(ROOT, "docs", "ALERTS_SETUP.md")).read()
        self.assertNotIn("explicit yes or no", guide)
        self.assertIn("UNPROVEN_FAILED", guide)
        fl = open(os.path.join(ROOT, "src", "alerts", "forward_log.py")).read()
        self.assertNotIn("stops counting against the tranche/risk budget after", fl)
        self.assertIn("stays ARMED", fl)
        d35 = [ln for ln in open(os.path.join(ROOT, "docs", "DECISIONS.md")).read().splitlines() if ln.startswith("| D35 ")][0]
        self.assertIn("AMENDED by D39", d35)


class TestArmedBeforeSend(Base):
    def rows(self):
        return flat(T0, 9 * 60) + flat(T0 + 9 * 3600, 60, 97.0)

    def test_a_buy_that_went_out_but_was_never_confirmed_is_armed_and_gets_its_close(self):
        class DiesAfterSend(FakeSender):
            def send(self, text):
                super().send(text)
                raise KeyboardInterrupt()
        rows = self.rows()
        s = Service(FakeFeed(rows), DiesAfterSend(), self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        with self.assertRaises(KeyboardInterrupt):
            s.run_once(rows[-1][0] + 65)
        self.assertEqual([e["event"] for e in self.log.events()], ["signal"])
        self.assertTrue(self.log.events()[0]["unsent"])
        # restart much later: the target level was hit meanwhile; the unsent-marked record fails TOWARDS arming and the CLOSE goes out
        later = rows + flat(T0 + 10 * 3600, 60)
        i = len(rows) + 20
        later[i] = (later[i][0], 100.0, 101.0, 90.0, 100.0, 1.0)
        fs = FakeSender()
        s2 = Service(FakeFeed(later), fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        acts = s2.run_once(T0 + 11 * 3600 + 5)
        self.assertTrue([a for a in acts if a["action"] == "alert" and a["type"] == "CLOSE"], acts)

    def test_a_logged_failure_voids_the_buy_but_a_confirmed_one_stays(self):
        rows = self.rows()
        s = Service(FakeFeed(rows), FakeSender(), self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.run_once(rows[-1][0] + 65)
        evs = [e["event"] for e in self.log.events()]
        self.assertEqual(evs, ["signal", "sent_ok"])
        self.assertEqual(len(self.log.armed_buys(s.key, "fake", rows[-1][0] + 70)), 1)


class TestBlockedCloseIsRetried(Base):
    def setUp(self):
        super().setUp()
        self.rows = flat(T0, 12 * 60)
        i = (10 * 3600 + 20 * 60) // 60
        self.rows[i] = (self.rows[i][0], 100.0, 110.0, 100.0, 100.0, 1.0)

    def test_blocked_close_is_retried_with_backoff_1_2_5_then_15_minutes_and_a_restart_keeps_it(self):
        snd = FlakySender(fails=3)
        s = Service(FakeFeed(self.rows), snd, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = list(self.rows)
        self.seed(s.key, sid="b1", mode="sent")
        now = T0 + 12 * 3600 + 5
        act = lambda svc, t: [a["action"] for a in svc.run_once(t, refreshed=True)]
        self.assertIn("send_failed", act(s, now))                                    # failure 1: next try in 60 s
        self.assertIn("retrying", act(s, now + 30))
        self.assertIn("send_failed", act(s, now + 60))                               # failure 2: next try in 120 s
        self.assertIn("retrying", act(s, now + 120))
        s2 = Service(FakeFeed(self.rows), snd, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)      # a RESTART: the backoff is derived from the log, not reset
        s2.rows = list(self.rows)
        self.assertIn("retrying", act(s2, now + 150))
        self.assertIn("send_failed", act(s2, now + 180))                             # failure 3: next try in 300 s
        self.assertIn("retrying", act(s2, now + 400))
        self.assertIn("alert", act(s2, now + 480))                                   # the gate opens: the CLOSE is finally sent
        self.assertTrue(snd.texts[-1].startswith("CLOSE"))
        self.assertEqual([e["attempt"] for e in self.log.events() if e["event"] == "send_failed"], [1, 2, 3])
        self.assertEqual(self.log.armed_buys(s.key, "sent", now + 500), [])
        self.assertEqual(Service.RETRY_DELAYS, (60, 120, 300))

    def test_after_three_failures_the_retry_interval_is_15_minutes_with_no_cap_on_tries(self):
        snd = FlakySender(fails=99)
        s = Service(FakeFeed(self.rows), snd, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = list(self.rows)
        self.seed(s.key, sid="b1", mode="sent")
        t = T0 + 12 * 3600 + 5
        times = []
        for _ in range(8):
            self.assertIn("send_failed", [x["action"] for x in s.run_once(t, refreshed=True)])
            fails = [e for e in self.log.events() if e["event"] == "send_failed"]
            nxt = fails[-1]["next_ts"]
            times.append(nxt - t)
            t = nxt
        self.assertEqual(times, [60, 120, 300, 900, 900, 900, 900, 900])

    def test_a_blocked_notice_is_retried_and_a_blocked_buy_is_terminal(self):
        snd = FlakySender(fails=1)
        s = Service(FakeFeed(flat(T0, 10 * 60)), snd, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = flat(T0, 10 * 60)
        self.seed(s.key, sid="n1", mode="sent", stop=10.0, tp=900.0)
        a = s.run_once(T0 + 11 * 3600, refreshed=True)
        self.assertIn("notice_failed", [x["action"] for x in a])
        self.assertFalse([e for e in self.log.events() if e["event"] == "data_stale"])
        b = s.run_once(T0 + 11 * 3600 + 60, refreshed=True)
        self.assertIn("data_stale", [x["action"] for x in b])                       # retried and delivered
        blocked_buy = FlakySender(fails=5)
        s2 = Service(FakeFeed([]), blocked_buy, ForwardLog(os.path.join(self.d.name, "x.jsonl")), REQ, PATHS, calendar=ALL)
        r = s2._deliver("sidB", {"type": "BUY", "bar_ts": 1, "ref_price": 100.0}, "BUY text", "x", {}, T0)
        self.assertEqual(r["action"], "send_failed")
        self.assertEqual(s2.log.armed_buys(s2.key, "sent", T0), [])
        self.assertTrue(s2.log.has_signal("sidB"))                                  # and not retried


class TestEvidenceWithTheFileMissing(Base):
    def test_a_floored_family_still_reads_as_tested_and_failed_without_the_evidence_file(self):
        with mock.patch.object(evidence, "load", side_effect=evidence.EvidenceError("gone")):
            s = Service(FakeFeed([]), self.fs, self.log, DAN2, PATHS, stop_pct=0.02, calendar=ALL)
            self.assertEqual(s.tier, "UNPROVEN_FAILED")
            s.rows = flat(T0, 10 * 60)
            s.bars.latest_gap = lambda *a, **k: None
            s._buy("x", {"type": "BUY", "bar_ts": T0 + 36000, "ref_price": 100.0, "sl": None, "tp": 104.0}, "dan2", T0 + 10 * 3600)
        self.assertIn("failed", self.fs.texts[-1].lower())
        self.assertIn("FAILED", self.fs.texts[-1])
        for tier in evidence.TIERS:
            self.assertIn(tier, evidence.FALLBACK_TEXT)
        self.assertNotIn("CONFIRMED:", " ".join(evidence.FALLBACK_TEXT.values()))


class TestNoticeVisibilityAndAllowlist(Base):
    def make(self, notice=True):
        cli = load_cli()
        cli.LOG, cli.LIVE_DIR = os.path.join(self.d.name, "f.jsonl"), os.path.join(self.d.name, "live")
        cli.BARS, cli.DAILY = os.path.join(self.d.name, "b.csv"), os.path.join(self.d.name, "d.csv")
        cli.HEARTBEAT, cli.LOOPLOG = os.path.join(self.d.name, "hb.json"), os.path.join(self.d.name, "l.log")
        cfg = cli.load_config(os.path.join(self.d.name, "none.json"))
        cfg["daily_seed"] = False
        now = calendar.timegm((2026, 11, 12, 9, 0, 5))
        rows = flat(now // 86400 * 86400 - 2 * 86400, 57 * 60)
        send = notice
        env = dict(ENV) if notice else {}
        return cli, cfg, rows, now, send, env

    def test_heartbeat_status_and_label_show_the_notice_sender_and_armed_live_alerts(self):
        cli, cfg, rows, now, send, env = self.make(True)
        ap = os.path.join(self.d.name, "ap.json")
        json.dump({"approved": []}, open(ap, "w"))
        from src.alerts import service as SV
        with mock.patch.object(SV, "APPROVED_PATH", ap), mock.patch.dict(os.environ, env):
            rt = cli.Runtime(cfg, True, feed=FakeFeed(rows), log=ForwardLog(cli.LOG), calendar=ALL, strategies=[{"name": "t", "stop_pct": 0.02, "request": REQ}], out=lambda t: None)
            self.assertEqual(rt.mode_label(now), "dry-run")                              # nothing armed: plain dry-run
            self.assertTrue(rt.notice_senders()["t"])
            self.log = rt.log
            self.seed(rt.services[0].key, sid="lv", mode="sent", sent=now - 600, decision="accept", stop=10.0, tp=900.0)
            self.assertIn("live notices ON for 1 armed live alert", rt.mode_label(now))
            cli.write_heartbeat(rt, now, [])
            hb = json.load(open(cli.paths_for(True)["heartbeat"]))
            self.assertEqual((hb["armed_live"], hb["notice_sender"]), (1, {"t": True}))
            self.assertIn("live notices ON", hb["mode"])
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                cli.main(["status"])
            self.assertIn("notice sender", out.getvalue())
            self.assertIn("armed live alerts 1", out.getvalue())
        with mock.patch.dict(os.environ, {}, clear=False):
            for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "ALERTS_LIVE"):
                os.environ.pop(k, None)
            rt2 = cli.Runtime(cfg, True, feed=FakeFeed(rows), log=rt.log, calendar=ALL, strategies=[{"name": "t", "stop_pct": 0.02, "request": REQ}], out=lambda t: None)
            self.assertFalse(rt2.notice_senders()["t"])
            self.assertIn("NO live sender", rt2.mode_label(now))

    def test_the_notice_sender_can_only_carry_close_data_stale_and_alerts_back(self):
        sent = []

        class R:
            status = 200

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False
        snd = S.TelegramSender(env=dict(ENV), opener=lambda req: (sent.append(1), R())[1], send_flag=True, notice=True)
        for ok in ("CLOSE BTCUSD  (ALERT ONLY: no order placed)\nStrategy: x", "DATA STALE: manage your positions manually  (ALERT ONLY: no order placed)\nx", "ALERTS BACK: price data is flowing again for x. Exit checks resumed; any level hit meanwhile is reported in a CLOSE alert."):
            self.assertTrue(snd.send(ok))
        for bad in ("BUY BTCUSD  (ALERT ONLY...", "DAILY BRIEFING 2026", "TEST MESSAGE", "", "CLOSED the door", "ALERTS BACKUP: x", "CLOSE\nBUY BTCUSD  (ALERT ONLY: no order placed)\nAlert id: x",
                    "CLOSE BTCUSD  (ALERT ONLY: no order placed)\nBUY BTCUSD  (ALERT ONLY: no order placed)"):
            with self.assertRaises(S.LiveBlocked):
                snd.send(bad)
        self.assertEqual(len(sent), 3)

    def test_with_no_armed_live_alert_no_notice_can_be_sent(self):
        notice = FakeSender(mode="sent")
        s = Service(FakeFeed([]), FakeSender(mode="dry-run"), self.log, DAN2, PATHS, stop_pct=0.02, calendar=ALL, flat_hour=20, close_sender=notice)
        s.rows = flat(T0, 10 * 60)                                                   # stale data, flat time passed, 24 h passed: every notice condition is true ...
        for now in (T0 + 11 * 3600, T0 + 20 * 3600 + 5, T0 + 40 * 3600):
            s.run_once(now, refreshed=True)
        self.assertEqual(notice.texts, [])                                           # ... but nothing live is armed, so the notice sender stays silent
        self.seed(s.key, sid="d1", mode="dry-run", sent=T0 + 9 * 3600)                # a DRY-RUN armed alert does not wake the live notice sender either
        s.run_once(T0 + 41 * 3600, refreshed=True)
        self.assertEqual(notice.texts, [])


class TestBriefingBackoffAndFloorAndBook(Base):
    def runtime(self, send_ok=True):
        cli = load_cli()
        cli.LOG, cli.LIVE_DIR = os.path.join(self.d.name, "f.jsonl"), os.path.join(self.d.name, "live")
        cli.BARS, cli.DAILY = os.path.join(self.d.name, "alerts", "b.csv"), os.path.join(self.d.name, "alerts", "d.csv")
        cli.HEARTBEAT, cli.LOOPLOG = os.path.join(self.d.name, "alerts", "hb.json"), os.path.join(self.d.name, "alerts", "l.log")
        cfg = cli.load_config(os.path.join(self.d.name, "none.json"))
        cfg["daily_seed"] = False
        now = calendar.timegm((2026, 11, 12, 9, 0, 5))
        rows = flat(now // 86400 * 86400 - 2 * 86400, 57 * 60)
        return cli, cli.Runtime(cfg, False, feed=FakeFeed(rows), log=ForwardLog(cli.LOG), calendar=ALL, out=lambda t: None), now

    def test_a_failing_briefing_backs_off_caps_and_gives_up_instead_of_repeating_every_minute(self):
        cli, rt, now = self.runtime()
        snd = FlakySender(fails=99, exc=S.SenderError, mode="dry-run")
        rt.briefing_sender = snd
        r1 = cli.run_briefing(rt, now)
        self.assertEqual(r1["action"], "briefing_send_failed")
        self.assertIsNone(cli.run_briefing(rt, now + 60))                            # one minute later: NO new attempt (it could have been delivered despite the error)
        self.assertEqual(snd.fails, 98)
        r2 = cli.run_briefing(rt, now + 400)
        self.assertEqual(r2["action"], "briefing_send_failed")
        r3 = cli.run_briefing(rt, now + 400 + 2000)
        self.assertEqual(r3["action"], "briefing_send_failed")
        r4 = cli.run_briefing(rt, now + 400 + 2000 + 4000)
        self.assertEqual(r4["action"], "briefing_gave_up")
        self.assertEqual(snd.fails, 96)                                              # exactly three attempts
        self.assertTrue([e for e in rt.log.events() if e["event"] == "briefing" and e.get("send") == "gave_up"])
        self.assertIsNone(cli.run_briefing(rt, now + 20000))                         # done for the day

    def test_briefing_open_alerts_count_uses_armed_alerts(self):
        key = strategy_key(REQ)
        self.seed(key, sid="u", mode="dry-run", sent=T0 + 8 * 3600, decision=None)     # unanswered and past the 5 minute entry window
        text, data = B.build_briefing(T0 + 10 * 3600, flat(T0, 10 * 60), [100.0] * 300, self.log, ALL, "dry-run")
        self.assertEqual(data["open_alerts"], 1)
        self.assertIn("Open alerts (dry-run): 1", text)

    def test_the_service_bar_store_is_floored_when_it_is_fed_by_the_real_feed(self):
        real = Service(BinanceKlines(opener=lambda url: None), self.fs, self.log, REQ, PATHS, calendar=ALL)
        self.assertEqual(real.bars.floor, HARD_FLOOR_TS)
        fake = Service(FakeFeed([]), self.fs, self.log, REQ, PATHS, calendar=ALL)
        self.assertEqual(fake.bars.floor, 0)

    def test_a_live_loop_leaves_the_dry_run_book_to_the_dry_run_loop(self):
        cli, rt, now = self.runtime()
        rt.paths = cli.paths_for(True)
        rows = flat(now // 86400 * 86400, 9 * 60) + flat(now // 86400 * 86400 + 9 * 3600, 60, 97.0)
        rt.bars.rows = rows
        rt.feed.rows = rows
        held = cli.acquire_lock(cli.paths_for(False)["lock"])                         # the always-on dry-run loop is running
        self.assertIsNotNone(held)
        self.addCleanup(held.close)
        self.assertTrue(rt.dry_loop_running())
        rt.services = [Service(rt.feed, S.DryRunSender(out=lambda t: None), rt.log, REQ, PATHS, stop_pct=0.02, calendar=ALL, bars=rt.bars, eval_days=30)]
        acts = cli.cycle(rt, now + 5 * 60 + 5 - 5)
        self.assertEqual([e for e in rt.log.events() if e["event"] in ("signal", "suppressed", "pending")], [])      # the live loop wrote no dry-run signal
        self.assertTrue(rt.services[0].skip_dry)
        held.close()
        self.assertFalse(rt.dry_loop_running())
        cli.cycle(rt, now + 5 * 60)                                                   # nobody else owns it: this loop processes the book
        self.assertFalse(rt.services[0].skip_dry)




class TestPhase5Reading(unittest.TestCase):
    def test_the_reading_states_the_bounce_and_v_high_boundedly_and_drops_the_post_hoc_follow_up(self):
        txt = open(os.path.join(ROOT, "docs", "phase5", "results.md")).read()
        reading = txt[txt.index("## Reading (hand-written"):]
        for needle in ("Three of the four pre-registered gates pass", "1.8% at 459 trials", "87.7 percentage points", "UNVERIFIED", "run once", "development-data observation, not a result",
                       "FAILS BOTH control tests", "-2.04", "-0.09", "61 x 0.001", "descriptive and post hoc", "Note for the owner", "12 of the 27 Dan Strat configurations"):
            self.assertIn(needle, reading)
        for gone in ("concentrates in high volatility", "most interesting cell", "adds something descriptively"):
            self.assertNotIn(gone, reading)
        a = json.load(open(os.path.join(ROOT, "data", "phase5", "analysis.json")))
        self.assertEqual(sum(1 for k, v in a["configs"].items() if k.startswith("p5dan2") and v["underpowered"]), 12)
        self.assertAlmostEqual(a["configs"]["p5bounce@none"]["cost_stress_drag_pp"], 87.7, places=1)


if __name__ == "__main__":
    unittest.main()
