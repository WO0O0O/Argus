"""review round 5 (send path): REPEAT wording, one backoff per (strategy, mode), notice retries, Telegram's own rejection codes, allowlist strictness, briefing retry across a
restart. No network (sockets blocked here), no token, nothing sent."""
import calendar
import os
import re
import socket
import unittest
import urllib.error
from unittest import mock

from src.alerts import briefing as B
from src.alerts import sender as S
from src.alerts.forward_log import ForwardLog
from src.alerts.service import Service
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


class OK:
    status = 200

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


class Flaky(FakeSender):
    """Fails the first `fails` sends. deliver=True records the text first (delivered, then the error: the ambiguous case)."""

    def __init__(self, fails, deliver=False, mode="sent", exc=S.SenderError):
        super().__init__(mode=mode)
        self.fails, self.deliver, self.exc = fails, deliver, exc

    def send(self, text):
        if self.fails > 0:
            self.fails -= 1
            if self.deliver:
                self.texts.append(text)
            raise self.exc("simulated failure")
        return super().send(text)


class TestRepeatAndPairBackoff(Base):
    def setUp(self):
        super().setUp()
        self.rows = flat(T0, 12 * 60)
        i = 10 * 60 + 20
        self.rows[i] = (self.rows[i][0], 100.0, 110.0, 100.0, 100.0, 1.0)

    def test_a_retried_close_says_it_may_be_a_repeat_and_keeps_an_exact_header_on_line_one(self):
        snd = Flaky(fails=1, deliver=True, exc=S.AmbiguousSendError)
        s = Service(FakeFeed(self.rows), snd, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = list(self.rows)
        self.seed(s.key, sid="b1", mode="sent")
        now = T0 + 12 * 3600 + 5
        s.run_once(now, refreshed=True)                                              # delivered, then the error: attempt 1 is logged as failed
        s.run_once(now + 60, refreshed=True)                                         # the retry
        first, second = snd.texts[0], snd.texts[1]
        self.assertNotIn("REPEAT", first)
        lines = second.split("\n")
        self.assertIn(lines[0], S.NOTICE_HEADERS)                                    # line 1 is still the exact header
        self.assertEqual(lines[1], "REPEAT: an earlier CLOSE may already have reached you (attempt 2)")
        notice = S.TelegramSender(env=dict(ENV), opener=lambda req: OK(), send_flag=True, notice=True)
        notice.send(second)                                                          # and the notice allowlist still accepts it

    def test_a_changed_reason_or_a_strategy_exit_close_cannot_bypass_the_backoff(self):
        snd = Flaky(fails=1)
        s = Service(FakeFeed(self.rows), snd, self.log, DAN2, PATHS, stop_pct=0.02, calendar=ALL, flat_hour=20)
        rows = flat(T0, 20 * 60)
        s.rows = list(rows)
        self.seed(s.key, sid="d1", mode="sent", sent=T0 + 10 * 3600, stop=10.0, tp=900.0, family="dan2")
        t = T0 + 20 * 3600 + 5
        a1 = [a["action"] for a in s.run_once(t, refreshed=True)]
        self.assertIn("send_failed", a1)                                             # the flat CLOSE failed
        rows[-1] = (rows[-1][0], 100.0, 100.0, 5.0, 100.0, 1.0)                      # now a stop is also hit: a DIFFERENT reason and id
        s.rows = list(rows)
        a2 = [a["action"] for a in s.run_once(t + 10, refreshed=True)]
        self.assertIn("retrying", a2)                                                # still inside the 60 s backoff
        self.assertEqual(len(snd.texts), 0)
        r = s._deliver("strategy-exit", {"type": "CLOSE", "bar_ts": 5, "ref_price": 100.0}, "CLOSE BTCUSD  (ALERT ONLY: no order placed)\nx", "x", {}, t + 20)
        self.assertEqual(r["action"], "retrying")                                    # a strategy-exit CLOSE is held by the same pair backoff
        a3 = [a["action"] for a in s.run_once(t + 61, refreshed=True)]
        self.assertIn("alert", a3)
        self.assertIn("stop level", snd.texts[-1])                                   # sent after the backoff, with the newer reason

    def test_the_backoff_is_per_strategy_and_mode_not_global(self):
        snd = Flaky(fails=1)
        s = Service(FakeFeed(self.rows), snd, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = list(self.rows)
        self.seed(s.key, sid="b1", mode="sent")
        s.run_once(T0 + 12 * 3600 + 5, refreshed=True)
        self.assertEqual(self.log.retry_state(s.key, "sent", "close")[0], 1)
        self.assertEqual(self.log.retry_state(s.key, "dry-run", "close"), (0, None))
        self.assertEqual(self.log.retry_state("other", "sent", "close"), (0, None))


class TestNoticeRetry(Base):
    def test_data_stale_failures_are_logged_with_backoff_and_a_repeat_note_not_resent_every_poll(self):
        snd = Flaky(fails=1, deliver=True, exc=S.AmbiguousSendError)
        s = Service(FakeFeed([]), FakeSender(mode="dry-run"), self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL, close_sender=snd)
        s.rows = flat(T0, 10 * 60)                                                    # stale from 10:00 on
        self.seed(s.key, sid="n1", mode="sent", stop=10.0, tp=900.0)
        t = T0 + 11 * 3600
        s.run_once(t, refreshed=True)                                                 # delivered but reported as failed
        fail = [e for e in self.log.events() if e["event"] == "send_failed" and e.get("channel") == "notice"]
        self.assertEqual((len(fail), fail[0]["attempt"], fail[0]["next_ts"] - t), (1, 1, 60))
        s.run_once(t + 30, refreshed=True)
        self.assertEqual(len(snd.texts), 1)                                           # NOT resent on the next poll
        s.run_once(t + 61, refreshed=True)
        self.assertEqual(len(snd.texts), 2)
        self.assertIn("REPEAT: an earlier notice may already have reached you (attempt 2)", snd.texts[1])
        self.assertTrue([e for e in self.log.events() if e["event"] == "data_stale"])
        self.assertEqual(self.log.retry_state(s.key, "sent", "notice"), (0, None))    # success resets it

    def test_alerts_back_failures_use_the_same_logic(self):
        snd = Flaky(fails=2)
        s = Service(FakeFeed([]), FakeSender(mode="dry-run"), self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL, close_sender=snd)
        s.rows = flat(T0, 10 * 60)
        self.seed(s.key, sid="n2", mode="sent", stop=10.0, tp=900.0)
        self.log.append({"event": "data_stale", "strategy": s.key, "mode": "sent"})
        s.rows = flat(T0, 11 * 60 + 58)
        t = T0 + 12 * 3600
        s.run_once(t, refreshed=True)
        s.run_once(t + 10, refreshed=True)
        self.assertEqual(snd.texts, [])
        s.run_once(t + 61, refreshed=True)                                            # second failure (delay 120)
        s.run_once(t + 100, refreshed=True)
        self.assertEqual(snd.texts, [])
        s.run_once(t + 200, refreshed=True)
        self.assertTrue(snd.texts[0].startswith("ALERTS BACK"))
        self.assertTrue([e for e in self.log.events() if e["event"] == "data_back"])


class TestSenderStrictness(unittest.TestCase):
    def send(self, exc):
        def op(req):
            raise exc
        return S.TelegramSender(env=dict(ENV), opener=op, deliberate=True).send("x")

    def test_only_telegrams_own_refusals_are_rejected_any_other_4xx_is_ambiguous(self):
        for code in (400, 401, 403, 404, 429):
            with self.assertRaises(S.SenderError) as c:
                self.send(urllib.error.HTTPError("u", code, "m", {}, None))
            self.assertNotIsInstance(c.exception, S.AmbiguousSendError, code)
        for code in (407, 408, 409, 418, 500, 502, 504):
            with self.assertRaises(S.AmbiguousSendError, msg=str(code)):
                self.send(urllib.error.HTTPError("u", code, "m", {}, None))

    def test_allowlist_is_case_insensitive_and_needs_the_full_emitted_patterns(self):
        sent = []
        n = S.TelegramSender(env=dict(ENV), opener=lambda req: (sent.append(1), OK())[1], send_flag=True, notice=True)
        good = ("CLOSE BTCUSD  (ALERT ONLY: no order placed)\nStrategy: x", "DATA STALE: manage your positions manually  (ALERT ONLY: no order placed)\nx",
                "ALERTS BACK: price data is flowing again for the owner. Exit checks resumed; any level hit meanwhile is reported in a CLOSE alert.")
        for t in good:
            n.send(t)
        bad = ("ALERTS BACK: price data is flowing again for x.", "ALERTS BACK: price data is flowing again", "DATA STALE: manage your positions manually", "DATA STALE: manage",
               "CLOSE BTCUSD  (ALERT ONLY: no order placed)\nbuy btcusd now", "CLOSE BTCUSD  (ALERT ONLY: no order placed)\nBuY   BtCuSd", "CLOSE BTCUSD  (ALERT ONLY: no order placed)\nALERT ID: abc",
               "CLOSE BTCUSD  (ALERT ONLY: no order placed)\nalert  id : abc")
        for t in bad:
            with self.assertRaises(S.LiveBlocked, msg=t):
                n.send(t)
        self.assertEqual(len(sent), 3)

    def test_no_dead_written_variable(self):
        src = open(os.path.join(ROOT, "src", "alerts", "sender.py")).read()
        self.assertNotIn("written", src.replace("before the request was written", "").replace("request was written", ""))


class TestBriefingRetryAcrossRestart(Base):
    def runtime(self, snd):
        cli = load_cli()
        cli.LOG, cli.LIVE_DIR = os.path.join(self.d.name, "f.jsonl"), os.path.join(self.d.name, "live")
        cli.BARS, cli.DAILY = os.path.join(self.d.name, "alerts", "b.csv"), os.path.join(self.d.name, "alerts", "d.csv")
        cli.HEARTBEAT, cli.LOOPLOG = os.path.join(self.d.name, "alerts", "hb.json"), os.path.join(self.d.name, "alerts", "l.log")
        cfg = cli.load_config(os.path.join(self.d.name, "none.json"))
        cfg["daily_seed"] = False
        now = calendar.timegm((2026, 11, 12, 9, 0, 5))
        rows = flat(now // 86400 * 86400 - 2 * 86400, 57 * 60)
        rt = cli.Runtime(cfg, False, feed=FakeFeed(rows), log=ForwardLog(cli.LOG), calendar=ALL, out=lambda t: None)
        rt.briefing_sender = snd
        return cli, rt, now

    def test_a_restart_cannot_repeat_a_briefing_that_was_delivered_but_reported_as_failed(self):
        snd = Flaky(fails=99, deliver=True, mode="dry-run", exc=S.AmbiguousSendError)
        cli, rt, now = self.runtime(snd)
        self.assertEqual(cli.run_briefing(rt, now)["action"], "briefing_send_failed")
        self.assertEqual(len(snd.texts), 1)
        snd2 = Flaky(fails=99, deliver=True, mode="dry-run", exc=S.AmbiguousSendError)
        cli2, rt2, _ = self.runtime(snd2)                                              # RESTART: a new Runtime on the same log
        rt2.log = ForwardLog(cli.LOG)
        self.assertIsNone(cli2.run_briefing(rt2, now + 60))                            # inside the backoff: nothing sent
        self.assertEqual(snd2.texts, [])
        self.assertEqual(cli2.run_briefing(rt2, now + 400)["action"], "briefing_send_failed")
        self.assertEqual(cli2.run_briefing(rt2, now + 400 + 2000)["action"], "briefing_send_failed")
        self.assertEqual(cli2.run_briefing(rt2, now + 400 + 2000 + 4000)["action"], "briefing_gave_up")       # three attempts in total, counted across the restart
        self.assertEqual(len(snd.texts) + len(snd2.texts), 3)

    def test_the_briefing_can_never_contain_buy_shaped_text_or_an_alert_id(self):
        key = "k" * 16
        self.seed(key, sid="deadbeefdeadbeef", mode="dry-run", sent=T0 + 8 * 3600, decision=None)
        self.log.append({"event": "send_ambiguous", "id": "deadbeefdeadbeef", "strategy": key, "mode": "dry-run"})
        text, data = B.build_briefing(T0 + 10 * 3600, flat(T0, 10 * 60), [100.0] * 300, self.log, ALL, "dry-run", liveness="Alerts loop alive: x")
        self.assertIsNone(S.BUY_SHAPE_RE.search(text))
        self.assertNotIn("deadbeefdeadbeef", text)
        self.assertIsNone(re.search(r"\b[0-9a-f]{16}\b", text))
        self.assertIn("Open alerts (dry-run): 1", text)


class TestGuideAndDocs(unittest.TestCase):
    def test_guide_says_a_pre_send_failure_loses_that_buy_signal(self):
        guide = open(os.path.join(ROOT, "docs", "ALERTS_SETUP.md")).read()
        self.assertIn("loses that BUY", guide)
        self.assertIn("REPEAT", guide)


if __name__ == "__main__":
    unittest.main()
