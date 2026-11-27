"""the reviewer's Tier 2 review of the alert layer (item T): one test per finding. No network (sockets blocked for this module), no token, nothing sent."""
import calendar
import contextlib
import importlib.util
import io
import json
import os
import random
import re
import socket
import stat
import subprocess
import tempfile
import time
import unittest
from collections import deque
from types import SimpleNamespace
from unittest import mock

from src.alerts import briefing as B
from src.alerts import constants as C
from src.alerts import daily as D
from src.alerts import evidence, feed
from src.alerts import sender as S
from src.alerts import service as SV
from src.alerts.bars import BarStore
from src.alerts.feed import FeedError
from src.alerts.forward_log import ForwardLog, LogError
from src.alerts.macro_calendar import MacroCalendar
from src.alerts.service import Service
from src.alerts.signals import evaluate, strategy_key
from src.explore import runner

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PATHS = runner.real_paths()
REQ = {"family": "reversal", "params": {"lookback_h": 1, "hold_h": 2}}
DAN2 = {"family": "dan2", "params": {"entry": "E1", "drop": 0.01, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": 0.05, "regime": "none", "session": "on",
                                     "macro": True, "blowoff": True}}
ALL = MacroCalendar([(0, 2 ** 40)], [])
FAKE = "".join(["98765", "4321", ":", "BBFAKE", "z" * 22, "FAKE", "q" * 8])
ENV = {"TELEGRAM_BOT_TOKEN": FAKE, "TELEGRAM_CHAT_ID": "42", "ALERTS_LIVE": "1"}
T0 = calendar.timegm((2023, 11, 14, 0, 0, 0))                     # a Tuesday 00:00 UTC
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


def load_cli():
    spec = importlib.util.spec_from_file_location("alerts_cli_r", os.path.join(ROOT, "scripts", "alerts.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def flat(start, minutes, price=100.0):
    return [(start + 60 * i, price, price, price, price, 1.0) for i in range(minutes)]


class FakeFeed:
    earliest_ts = 0

    def __init__(self, rows, fail=False):
        self.rows, self.fail = rows, fail

    def fetch(self, start_ts, now=None, **kw):
        if self.fail:
            raise FeedError("feed down")
        return [r for r in self.rows if r[0] >= start_ts and r[0] + 60 <= (now if now is not None else 1e18)]


class FakeSender:
    def __init__(self, mode="fake"):
        self.texts, self.mode = [], mode

    def send(self, text):
        self.texts.append(text)
        return True


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.log = ForwardLog(os.path.join(self.d.name, "log.jsonl"))
        self.fs = FakeSender()

    def seed_buy(self, key, sid="b1", sent=None, stop=95.0, tp=104.0, mode="fake", decision="accept", family="reversal"):
        sent = T0 + 10 * 3600 if sent is None else sent
        self.log.append({"event": "signal", "id": sid, "strategy": key, "strategy_id": family, "type": "BUY", "mode": mode, "sent_ts": sent, "ref_price": 100.0,
                         "stop": stop, "tp": tp, "risk_gbp": 25.0, "margin_gbp": 5.0, "tranche": 1, "evidence_tier": "UNPROVEN"})
        if decision:
            self.log.record_decision(sid, decision, now=sent + 30)


# ---------------------------------------------------------------- 1. the BUY text, and a practical accept window
class TestBuyTextAndAccept(Base):
    def buy_text(self, req=REQ, **kw):
        rows = flat(T0, 9 * 60) + flat(T0 + 9 * 3600, 60, 97.0)
        s = Service(FakeFeed(rows), self.fs, self.log, req, PATHS, stop_pct=0.02, calendar=ALL, **kw)
        s.run_once(rows[-1][0] + 65)
        return s, self.fs.texts[0], [e for e in self.log.events() if e["event"] == "signal"][0]

    def test_text_carries_the_alert_id_the_exact_commands_and_the_new_close_rule_in_plain_words(self):
        s, text, ev = self.buy_text()
        self.assertIn("Alert id: %s" % ev["id"], text)
        self.assertIn("record --id %s --decision accept" % ev["id"], text)
        self.assertIn("record --id %s --decision ignore" % ev["id"], text)
        self.assertIn("(a desk is fine, any time within 24 hours)", text)
        self.assertIn("CLOSE alerts follow for this BUY whether or not you record it", text)
        self.assertIn("COUNTS toward the tranche", text)
        self.assertNotIn("No reply = ignored", text)                       # the old promise (no accept, no CLOSE) is gone

    def test_an_accept_recorded_hours_later_from_a_desk_still_arms_the_close_paths(self):
        rows = flat(T0, 9 * 60) + flat(T0 + 9 * 3600, 60, 97.0) + flat(T0 + 10 * 3600, 240, 97.0)
        s = Service(FakeFeed(rows), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.run_once(T0 + 10 * 3600 + 5)
        sid = [e["id"] for e in self.log.events() if e["event"] == "signal"][0]
        later = T0 + 13 * 3600
        self.assertEqual(self.log.open_buys(s.key, "fake", later), [])                    # not counted in the budget while unconfirmed
        self.log.record_decision(sid, "accept", now=later)                                 # recorded 3 hours later: allowed
        self.assertEqual(self.log.open_buys(s.key, "fake", later + 1), [sid])
        self.assertEqual(self.log.armed_buys(s.key, "fake", later + 1), [sid])

    def test_the_unanswered_alert_is_still_closed_and_a_late_accept_after_the_close_is_refused_with_a_plain_reason(self):
        sid_key = strategy_key(REQ)
        self.seed_buy(sid_key, decision=None, sent=T0 + 10 * 3600)
        rows = flat(T0, 10 * 60 + 1) + [(T0 + 10 * 3600 + 60 * i, 100.0, 106.0 if i == 30 else 100.0, 100.0, 100.0, 1.0) for i in range(1, 181)]
        s = Service(FakeFeed(rows), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        acts = s.run_once(T0 + 13 * 3600 + 5)
        close = [a for a in acts if a["action"] == "alert"][0]
        self.assertIn("never confirmed", close["text"])
        with self.assertRaises(LogError) as c:
            self.log.record_decision("b1", "accept", now=T0 + 13 * 3600 + 30)
        self.assertIn("CLOSE alert was already sent", str(c.exception))


# ---------------------------------------------------------------- 2. flat by 20:00 UTC
class TestFlatByTwenty(Base):
    def test_the_simulated_strategy_does_emit_a_20_00_close_when_a_position_is_open(self):
        """The strategy object itself: at 20:00 UTC with a position open, DanStrat2 submits a close (the engine turns it into the SELL the alert layer sees)."""
        from src.explore.dan_strat2 import DanStrat2
        st = DanStrat2("E1", 0.01, 0.005, 0.005, 0.03, 0.05, "none", "on", True, True)
        day = T0 // 86400

        def ctx_at(sod):
            closes = []
            return SimpleNamespace(now=T0 + sod, equity=10000.0, close=lambda *a, **k: closes.append(1)), closes
        view = SimpleNamespace(low=lambda i: 100.0, ts=lambda i: T0, last_ts=T0)
        pos = [SimpleNamespace(qty=1.0, entry_price=100.0)]
        for attr, val in (("_e0", 10000.0), ("_entry_day", day), ("_peak", 0.0), ("_mae", 0.0), ("_adds", 3), ("_ref_tier", 1), ("_ref_now", T0), ("_ref_bottom", 1.0),
                          ("_win30", deque([(T0, 100.0)]))):
            setattr(st, attr, val)
        ctx, closes = ctx_at(19 * 3600 + 59 * 60)
        st._manage(view, ctx, pos, 100.0)
        self.assertEqual(closes, [])                                                        # 19:59: still holding
        ctx, closes = ctx_at(20 * 3600)
        st._manage(view, ctx, pos, 100.0)
        self.assertEqual(closes, [1])                                                       # 20:00: the strategy closes
        self.assertEqual(st._reason, "flat")

    def service(self, family_req=DAN2, **kw):
        rows = flat(T0, 20 * 60)                                                            # bars to 19:59
        return Service(FakeFeed(rows), self.fs, self.log, family_req, PATHS, stop_pct=0.02, calendar=ALL, **kw)

    def test_the_alert_layer_closes_dan_strat_at_20_00_itself_and_the_buy_text_promises_exactly_that(self):
        s = self.service()
        self.assertEqual(s.flat_hour, 20)
        self.seed_buy(s.key, stop=10.0, tp=900.0, family="dan2")
        s.run_once(T0 + 19 * 3600 + 30 * 60)
        self.assertEqual(self.fs.texts, [])                                                 # 19:30: nothing
        acts = s.run_once(T0 + 20 * 3600 + 5)
        close = [a for a in acts if a["action"] == "alert"]
        self.assertEqual(len(close), 1)
        self.assertIn("flat by 20:00 UTC", close[0]["text"])
        self.assertIn("never held overnight", close[0]["text"])
        self.assertEqual(self.log.open_buys(s.key, "fake", T0 + 20 * 3600 + 10), [])
        txt = SV.format_buy({"tp": 104.0, "ref_price": 100.0}, {"lots": 0.1, "risk_gbp": 25.0, "margin_gbp": 5.0, "notes": []}, 98.0, 0, 0.0, T0, "dan2", 0.76, alert_id="x", flat_hour=20)
        self.assertIn("flat time 20:00 UTC (intraday: never held overnight)", txt)
        self.assertNotIn("Closes will follow at the target, the stop, 24 hours", txt)
        self.assertIn("24 hours", SV.format_buy({"tp": 104.0, "ref_price": 100.0}, {"lots": 0.1, "risk_gbp": 25.0, "margin_gbp": 5.0, "notes": []}, 98.0, 0, 0.0, T0, "r", 0.76, alert_id="x"))

    def test_an_alert_sent_after_the_flat_hour_is_closed_at_the_NEXT_flat_time(self):
        s = self.service()
        self.assertEqual(s._flat_ts(T0 + 21 * 3600), T0 + 86400 + 20 * 3600)
        self.assertEqual(s._flat_ts(T0 + 10 * 3600), T0 + 20 * 3600)
        self.assertEqual(s._flat_ts(T0 + 20 * 3600), T0 + 86400 + 20 * 3600)

    def test_a_non_intraday_family_has_no_flat_close(self):
        s = self.service(REQ)
        self.assertIsNone(s.flat_hour)


# ---------------------------------------------------------------- 3. the live gate at the send function
class TestGateAtTheSendFunction(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.ap = os.path.join(self.d.name, "approved.json")
        json.dump({"approved": ["abc"]}, open(self.ap, "w"))
        self.sent = []

        class R:
            status = 200

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False
        self.opener = lambda req: (self.sent.append(1), R())[1]

    def sender(self, env=None, send_flag=True, **kw):
        return S.TelegramSender(env=dict(ENV) if env is None else env, opener=self.opener, key="abc", send_flag=send_flag, approved_path=self.ap, **kw)

    def test_a_fully_allowed_send_goes_out(self):
        self.assertTrue(self.sender().send("hello"))
        self.assertEqual(len(self.sent), 1)

    def test_every_condition_is_rechecked_at_send_time_and_nothing_is_sent_when_one_fails(self):
        env = dict(ENV)
        s = self.sender(env)
        s.send("one")
        json.dump({"approved": []}, open(self.ap, "w"))                                      # KILL SWITCH: removing the key stops the very next send
        with self.assertRaises(S.LiveBlocked) as c:
            s.send("two")
        self.assertIn("blocked at the send function", str(c.exception))
        self.assertNotIn(FAKE, str(c.exception))
        json.dump({"approved": ["abc"]}, open(self.ap, "w"))
        s.send("three")                                                                      # approving again re-enables it
        env["ALERTS_LIVE"] = "0"
        with self.assertRaises(S.LiveBlocked):
            s.send("four")
        env["ALERTS_LIVE"] = "1"
        env["TELEGRAM_BOT_TOKEN"] = "broken"
        with self.assertRaises(S.LiveBlocked):
            s.send("five")
        env["TELEGRAM_BOT_TOKEN"] = FAKE
        del env["TELEGRAM_CHAT_ID"]
        with self.assertRaises(S.LiveBlocked):
            s.send("six")
        self.assertEqual(len(self.sent), 2)                                                  # only "one" and "three" were ever sent
        os.remove(self.ap)                                                                   # an unreadable approved file means NOT approved
        env["TELEGRAM_CHAT_ID"] = "42"
        with self.assertRaises(S.LiveBlocked):
            s.send("seven")
        self.assertEqual(len(self.sent), 2)

    def test_without_the_send_intent_the_sender_cannot_send_at_all(self):
        with self.assertRaises(S.LiveBlocked):
            self.sender(send_flag=False).send("x")
        self.assertEqual(self.sent, [])

    def test_a_sender_with_no_key_cannot_send(self):
        with self.assertRaises(S.LiveBlocked):
            S.TelegramSender(env=dict(ENV), opener=self.opener, send_flag=True, approved_path=self.ap).send("x")
        self.assertEqual(self.sent, [])

    def test_the_test_telegram_command_is_the_one_labelled_exception(self):
        self.assertTrue(S.TelegramSender(env=dict(ENV), opener=self.opener, deliberate=True).send("test"))
        cli = load_cli()
        out = io.StringIO()
        seen = {}
        with mock.patch.dict(os.environ, ENV), mock.patch.object(S.TelegramSender, "send", lambda self_, text: seen.setdefault("deliberate", self_._deliberate)), \
                contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["test-telegram"]), 0)
        self.assertTrue(seen["deliberate"])
        self.assertIn("DELIBERATE TEST", out.getvalue())
        self.assertNotIn(FAKE, out.getvalue())

    def test_a_blocked_send_is_logged_once_and_never_retried(self):
        log = ForwardLog(os.path.join(self.d.name, "l.jsonl"))
        s = Service(FakeFeed([]), self.sender(), log, REQ, PATHS, calendar=ALL)
        json.dump({"approved": []}, open(self.ap, "w"))
        r1 = s._deliver("sid1", {"type": "BUY", "bar_ts": 1, "ref_price": 100.0}, "text", "x", {}, T0)
        self.assertEqual(r1["action"], "send_failed")
        self.assertTrue(log.has_signal("sid1"))                                              # terminal: no retry storm
        self.assertTrue([e for e in log.events() if e["event"] == "send_failed" and e.get("blocked")])
        self.assertEqual(self.sent, [])


# ---------------------------------------------------------------- 4 and 9. outages, failures that must not be silent, and isolation
class TestOutage(Base):
    def setUp(self):
        super().setUp()
        self.rows = flat(T0, 14 * 60)                                                       # bars to 13:59, flat 100: no signals, no level hits
        self.feed = FakeFeed(self.rows)
        self.s = Service(self.feed, self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        self.s.run_once(T0 + 10 * 3600 + 5)
        self.seed_buy(self.s.key, sent=T0 + 10 * 3600)

    def test_data_stale_is_sent_once_per_outage_and_alerts_back_once_on_recovery(self):
        self.feed.fail = True
        a1 = self.s.run_once(T0 + 10 * 3600 + 25 * 60)                                       # bars (to 09:59) are 26 minutes old: stale
        self.assertIn("data_stale", [a["action"] for a in a1])
        self.assertIn("error", [a["action"] for a in a1])
        self.assertIn("DATA STALE: manage your positions manually", self.fs.texts[-1])
        n = len(self.fs.texts)
        a2 = self.s.run_once(T0 + 10 * 3600 + 30 * 60)
        self.assertNotIn("data_stale", [a["action"] for a in a2])
        self.assertEqual(len(self.fs.texts), n)                                              # once per outage, not every poll
        self.feed.fail = False
        a3 = self.s.run_once(T0 + 11 * 3600 + 30)
        self.assertIn("data_back", [a["action"] for a in a3])
        self.assertIn("ALERTS BACK", self.fs.texts[-1])
        n = len(self.fs.texts)
        self.s.run_once(T0 + 11 * 3600 + 90)
        self.assertEqual(len(self.fs.texts), n)
        evs = [e["event"] for e in self.log.events() if e["event"] in ("data_stale", "data_back")]
        self.assertEqual(evs, ["data_stale", "data_back"])                                   # logged, so a restart does not repeat it

    def test_a_second_outage_is_announced_again(self):
        self.feed.fail = True
        self.s.run_once(T0 + 10 * 3600 + 25 * 60)
        self.feed.fail = False
        self.s.run_once(T0 + 11 * 3600 + 30)
        self.feed.fail = True
        self.feed.rows = []
        s2 = self.s
        s2.rows = s2.rows[:600]                                                              # data stops again, long before 'now'
        a = s2.run_once(T0 + 13 * 3600)
        self.assertIn("data_stale", [x["action"] for x in a])

    def test_dry_run_logs_the_notice_in_its_own_mode(self):
        sink = []
        self.s.sender = S.DryRunSender(out=sink.append)
        self.seed_buy(self.s.key, sid="d1", mode="dry-run", sent=T0 + 10 * 3600)
        self.feed.fail = True
        self.s.run_once(T0 + 10 * 3600 + 25 * 60)
        self.assertTrue(any("DATA STALE" in t for t in sink))
        self.assertTrue([e for e in self.log.events() if e["event"] == "data_stale" and e["mode"] == "dry-run"])

    def test_no_notice_when_nothing_is_open(self):
        log2 = ForwardLog(os.path.join(self.d.name, "other.jsonl"))
        s = Service(FakeFeed([], fail=True), FakeSender(), log2, REQ, PATHS, calendar=ALL)
        self.assertEqual([a["action"] for a in s.run_once(T0 + 10 * 3600)], ["error"])

    def test_a_failed_refresh_does_not_skip_the_exit_checks_when_the_stored_bars_are_fresh(self):
        rows = flat(T0, 10 * 60 + 1) + [(T0 + 10 * 3600 + 60 * i, 100.0, 106.0 if i == 2 else 100.0, 100.0, 100.0, 1.0) for i in range(1, 4)]
        f = FakeFeed(rows, fail=True)                                                        # the feed is DOWN, but the stored bars already contain the target hit
        log = ForwardLog(os.path.join(self.d.name, "x.jsonl"))
        fs = FakeSender()
        s = Service(f, fs, log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = list(rows)
        self.log = log
        self.seed_buy(s.key, sid="z1", sent=T0 + 10 * 3600, decision=None)
        acts = s.run_once(T0 + 10 * 3600 + 4 * 60 + 5)
        self.assertIn("error", [a["action"] for a in acts])                                  # the refresh failure is reported ...
        self.assertEqual(len([e for e in log.events() if e.get("event") == "signal" and e.get("type") == "CLOSE"]), 1)      # ... AND the exit check still ran and sent the CLOSE
        self.assertIn("target 104 reached", fs.texts[-1])

    def test_cycle_keeps_running_services_when_the_feed_fails_and_one_bad_strategy_cannot_kill_the_cycle_or_the_briefing(self):
        cli = load_cli()
        cli.LOG = os.path.join(self.d.name, "f.jsonl")
        cli.LIVE_DIR = os.path.join(self.d.name, "live")
        cli.BARS, cli.DAILY = os.path.join(self.d.name, "b.csv"), os.path.join(self.d.name, "d.csv")
        cli.HEARTBEAT, cli.LOOPLOG = os.path.join(self.d.name, "hb.json"), os.path.join(self.d.name, "loop.log")
        cfg = cli.load_config(os.path.join(self.d.name, "none.json"))
        cfg["daily_seed"] = False
        now = calendar.timegm((2026, 11, 12, 9, 0, 5))
        strategies = [{"name": "bad", "stop_pct": 0.02, "request": {"family": "evil", "params": {}}}, {"name": "good", "stop_pct": 0.02, "request": REQ}]
        rt = cli.Runtime(cfg, False, feed=FakeFeed(flat(now // 86400 * 86400 - 2 * 86400, 57 * 60)), log=ForwardLog(cli.LOG), calendar=ALL, strategies=strategies,
                         out=lambda t: None)
        acts = cli.cycle(rt, now)
        names = [a["action"] for a in acts]
        self.assertIn("briefing", names)                                                     # the briefing still went out
        self.assertIn("error", names)                                                        # the refused strategy is an error action, not an exception
        with mock.patch.object(rt.services[1], "run_once", side_effect=RuntimeError("boom " + FAKE)):
            acts = cli.cycle(rt, now + 60)
        self.assertIn("service_error", [a["action"] for a in acts])
        self.assertNotIn(FAKE, json.dumps(acts))                                             # only the exception TYPE is reported
        rt.bars.feed = FakeFeed([], fail=True)
        self.log = rt.log
        self.seed_buy(rt.services[1].key, sid="o1", mode="dry-run", sent=now - 5 * 3600, decision="accept")
        rt.bars.rows = rt.bars.rows[:100]
        acts = cli.cycle(rt, now + 120)
        self.assertEqual(acts[0]["action"], "feed_error")
        self.assertIn("data_stale", [a["action"] for a in acts])                             # a FeedError no longer returns early: the outage notice still goes out


# ---------------------------------------------------------------- 5. late CLOSE: first level hit in time order
class TestLateClose(Base):
    def rows(self, spikes):
        out = flat(T0, 12 * 60)
        for i, (hi, lo) in spikes.items():
            t = T0 + 10 * 3600 + 60 * i
            out[(t - T0) // 60] = (t, 100.0, hi, lo, 100.0, 1.0)
        return out

    def close_text(self, spikes, now=T0 + 12 * 3600 + 5):
        s = Service(FakeFeed(self.rows(spikes)), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        self.seed_buy(s.key)
        acts = s.run_once(now)
        return [a for a in acts if a["action"] == "alert"][0]["text"]

    def test_the_first_level_hit_in_time_order_wins_not_the_stop_by_default(self):
        text = self.close_text({20: (105.0, 100.0), 60: (100.0, 90.0)})                            # target at 10:20, a later stop at 11:00
        self.assertIn("target 104 reached", text)
        self.assertNotIn("stop level", text)
        self.assertIn("Level hit at 10:20 UTC", text)
        self.assertIn("price now about 100", text)

    def test_an_earlier_stop_beats_a_later_target_and_one_bar_touching_both_is_the_stop(self):
        first = self.close_text({20: (100.0, 90.0), 60: (106.0, 100.0)})
        self.assertIn("stop level 95 reached", first)
        self.assertIn("Level hit at 10:20 UTC", first)
        d2 = tempfile.TemporaryDirectory()
        self.addCleanup(d2.cleanup)
        self.log = ForwardLog(os.path.join(d2.name, "l.jsonl"))
        self.fs = FakeSender()
        text = self.close_text({20: (106.0, 90.0)})
        self.assertIn("stop level 95 reached", text)
        self.assertNotIn("target 104 reached", text)


# ---------------------------------------------------------------- 6 and 7. the Keychain wrapper, separate files, locks, mode labels
class TestWrapperAndLoopHygiene(unittest.TestCase):
    SCRIPT = os.path.join(ROOT, "scripts", "run_alerts_live.sh")

    def test_wrapper_syntax_executable_and_no_secret_or_literal_token(self):
        self.assertTrue(os.stat(self.SCRIPT).st_mode & stat.S_IXUSR)
        self.assertEqual(subprocess.run(["zsh", "-n", self.SCRIPT], capture_output=True, text=True).returncode, 0)
        src = open(self.SCRIPT).read()
        self.assertIsNone(re.search(r"\d{8,10}:[A-Za-z0-9_-]{30,}", src))
        self.assertIn("find-generic-password", src)
        self.assertIn("security add-generic-password -U -a \"$USER\" -s \"$TOKEN_SERVICE\" -w\n", src)         # -w LAST: Keychain prompts, the token is not on the command line
        self.assertNotIn("echo \"$TELEGRAM", src)
        self.assertFalse([ln for ln in src.splitlines() if ".zshrc" in ln and not ln.lstrip().startswith("#")])
        self.assertIn("exec caffeinate -i", src)

    def stub_env(self, tmp):
        b = os.path.join(tmp, "bin")
        os.makedirs(b)
        sec = os.path.join(b, "security")
        open(sec, "w").write('#!/bin/sh\ncase "$*" in *trade-alerts-telegram-token*) printf "%s" "' + FAKE + '";; *trade-alerts-telegram-chat*) printf "42";; esac\n')
        caf = os.path.join(b, "caffeinate")
        open(caf, "w").write('#!/bin/sh\necho "ARGS: $*" > "' + tmp + '/caf.txt"\necho "LIVE=$ALERTS_LIVE TOKLEN=${#TELEGRAM_BOT_TOKEN} CHAT=$TELEGRAM_CHAT_ID" >> "' + tmp + '/caf.txt"\n')
        for p in (sec, caf):
            os.chmod(p, 0o755)
        return dict(os.environ, PATH=b + ":" + os.environ["PATH"], USER="tester")

    def test_live_start_reads_the_secrets_into_the_child_environment_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = self.stub_env(tmp)
            r = subprocess.run(["zsh", self.SCRIPT, "--live"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            got = open(os.path.join(tmp, "caf.txt")).read()
            self.assertIn("loop --send", got.splitlines()[0])
            self.assertNotIn(FAKE, got.splitlines()[0])                                      # never in argv
            self.assertIn("TOKLEN=%d" % len(FAKE), got)                                      # but it is in the environment
            self.assertIn("LIVE=1", got)
            self.assertNotIn(FAKE, r.stdout + r.stderr)

    def test_bad_flags_and_a_missing_keychain_item_are_refused(self):
        r = subprocess.run(["zsh", self.SCRIPT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 2)
        with tempfile.TemporaryDirectory() as tmp:
            b = os.path.join(tmp, "bin")
            os.makedirs(b)
            open(os.path.join(b, "security"), "w").write("#!/bin/sh\nexit 44\n")
            os.chmod(os.path.join(b, "security"), 0o755)
            r = subprocess.run(["zsh", self.SCRIPT, "--live"], env=dict(os.environ, PATH=b + ":" + os.environ["PATH"]), capture_output=True, text=True)
            self.assertEqual(r.returncode, 1)
            self.assertIn("--store", r.stderr)

    def setUp(self):
        self.cli = load_cli()
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        t = self.d.name
        self.cli.LIVE_DIR = os.path.join(t, "live")
        self.cli.BARS, self.cli.DAILY = os.path.join(t, "alerts", "bars_1m.csv"), os.path.join(t, "alerts", "daily_closes.csv")
        self.cli.HEARTBEAT, self.cli.LOOPLOG = os.path.join(t, "alerts", "heartbeat.json"), os.path.join(t, "alerts", "loop.log")
        self.cli.LOG = os.path.join(t, "alerts", "forward_log.jsonl")
        self.cli.ERRLOG = os.path.join(t, "alerts", "launchd.err.log")

    def test_live_and_dry_run_loops_use_separate_files_and_locks(self):
        a, b = self.cli.paths_for(False), self.cli.paths_for(True)
        for k in ("bars", "daily", "heartbeat", "looplog", "lock"):
            self.assertNotEqual(a[k], b[k], k)
            self.assertTrue(b[k].startswith(self.cli.LIVE_DIR), k)
        self.assertEqual((a["kind"], b["kind"]), ("dry-run", "live"))

    def test_a_second_loop_of_the_same_kind_refuses_to_start_but_the_other_kind_may_run(self):
        p = self.cli.paths_for(False)
        held = self.cli.acquire_lock(p["lock"])
        self.assertIsNotNone(held)
        self.addCleanup(held.close)
        self.assertIsNone(self.cli.acquire_lock(p["lock"]))
        err = io.StringIO()
        with mock.patch.object(self.cli, "Runtime", side_effect=AssertionError("must not build a runtime")), contextlib.redirect_stderr(err):
            self.assertEqual(self.cli.main(["loop", "--max-cycles", "1"]), 0)                # exits CLEANLY (launchd does not restart a successful exit)
        self.assertIn("another dry-run loop is already running", err.getvalue())
        live = self.cli.acquire_lock(self.cli.paths_for(True)["lock"])
        self.assertIsNotNone(live)
        live.close()

    def test_a_config_error_exits_cleanly_with_a_logged_reason(self):
        bad = os.path.join(self.d.name, "cfg.json")
        for body in ("{not json", json.dumps({"poll_seconds": "fast"}), json.dumps({"eval_days": 5}), json.dumps({"dry_run_strategies": [1]}), json.dumps({"briefing_utc": "25:99"})):
            open(bad, "w").write(body)
            self.cli.CONFIG = bad
            err = io.StringIO()
            with mock.patch.object(self.cli, "Runtime", side_effect=AssertionError("must not start")), contextlib.redirect_stderr(err):
                self.assertEqual(self.cli.main(["loop"]), 0)
            self.assertIn("NOT starting", err.getvalue())
        self.assertIn("NOT starting", open(self.cli.LOOPLOG).read())
        os.remove(bad)
        with self.assertRaises(self.cli.ConfigError):
            self.cli.load_config(bad, strict=True)
        self.assertEqual(self.cli.load_config(bad)["eval_days"], 30)                          # the non-strict path still falls back to defaults (status, briefing)

    def test_the_shipped_config_is_valid_in_strict_mode(self):
        cfg = self.cli.load_config(os.path.join(ROOT, "config", "alerts_config.json"), strict=True)
        self.assertGreaterEqual(cfg["eval_days"], self.cli.MIN_EVAL_DAYS)

    def test_launchd_error_log_is_bounded(self):
        p = self.cli.ERRLOG
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, "wb").write(b"x" * 300_000)
        self.assertTrue(self.cli.bound_file(p, self.cli.ERRLOG_MAX_BYTES))
        self.assertLessEqual(os.path.getsize(p), self.cli.ERRLOG_MAX_BYTES)
        self.assertFalse(self.cli.bound_file(p, self.cli.ERRLOG_MAX_BYTES))
        self.assertFalse(self.cli.bound_file(os.path.join(self.d.name, "missing"), 10))

    def test_status_prints_the_real_per_sender_modes_from_the_heartbeat(self):
        os.makedirs(os.path.dirname(self.cli.HEARTBEAT), exist_ok=True)
        json.dump({"utc": "2026-11-12T09:00:00Z", "modes": {"briefing": "sent", "t": "dry-run"}, "mode": "mixed", "last_bar_ts": 5}, open(self.cli.HEARTBEAT, "w"))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(self.cli.main(["status"]), 0)
        self.assertIn('REAL sender modes {"briefing": "sent", "t": "dry-run"}', out.getvalue())
        self.assertIn("live loop (terminal) heartbeat: none", out.getvalue())


# ---------------------------------------------------------------- 10. gitignore
class TestGitignore(unittest.TestCase):
    def test_runtime_state_is_ignored(self):
        txt = open(os.path.join(ROOT, ".gitignore")).read()
        self.assertIn("data/alerts/", txt.splitlines())


# ---------------------------------------------------------------- 11. holdout boundary hardening (D29)
class TestHoldoutBoundary(unittest.TestCase):
    def test_hard_floor_is_2026_10_01_and_cannot_be_lowered_by_argument_or_pin_file(self):
        self.assertEqual(feed.HARD_FLOOR_TS, calendar.timegm((2026, 10, 1, 0, 0, 0)))
        self.assertEqual(feed.HARD_FLOOR_TS, 1790812800)
        for arg in (0, 1, feed.HARD_FLOOR_TS - 1, 1700000000):
            self.assertEqual(feed.BinanceKlines(earliest_ts=arg).earliest_ts, feed.HARD_FLOOR_TS)
        self.assertEqual(feed.BinanceKlines(earliest_ts=feed.HARD_FLOOR_TS + 99).earliest_ts, feed.HARD_FLOOR_TS + 99)      # a LATER start is fine
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "holdout.json")
            json.dump({"holdout_start_epoch": 1500000000, "rows_in_current_data": 100}, open(p, "w"))                      # a pin that claims an early end
            self.assertEqual(feed.holdout_end_ts(p), feed.HARD_FLOOR_TS)
            json.dump({"holdout_start_epoch": feed.HARD_FLOOR_TS + 10 ** 6, "rows_in_current_data": 5}, open(p, "w"))
            self.assertEqual(feed.holdout_end_ts(p), feed.HARD_FLOOR_TS + 10 ** 6 + 300)

    def test_fetch_never_asks_for_a_start_before_the_floor(self):
        urls = []

        def opener(url):
            urls.append(url)
            r = io.BytesIO(b"[]")
            r.__enter__ = lambda: r
            return r
        k = feed.BinanceKlines(earliest_ts=0, opener=opener)
        k.fetch(0, now=10 ** 10)
        k.fetch(1000, now=10 ** 10)
        k.fetch(feed.HARD_FLOOR_TS - 86400, now=10 ** 10)
        for u in urls:
            self.assertGreaterEqual(int(re.search(r"startTime=(\d+)", u).group(1)), feed.HARD_FLOOR_TS * 1000)

    def test_bars_below_the_floor_are_dropped_even_if_the_feed_returns_them(self):
        rows = [[(feed.HARD_FLOOR_TS - 120) * 1000, "1", "2", "0.5", "1.5", "3"], [(feed.HARD_FLOOR_TS - 60) * 1000, "1", "2", "0.5", "1.5", "3"],
                [feed.HARD_FLOOR_TS * 1000, "1", "2", "0.5", "1.5", "3"]]

        def opener(url):
            r = io.BytesIO(json.dumps(rows).encode())
            r.__enter__ = lambda: r
            return r
        got = feed.BinanceKlines(earliest_ts=0, opener=opener).fetch(0, now=feed.HARD_FLOOR_TS + 3600)
        self.assertEqual([b[0] for b in got], [feed.HARD_FLOOR_TS])

    def test_daily_lookback_is_about_230_plus_a_margin_not_400(self):
        self.assertGreaterEqual(D.LOOKBACK_DAYS, C.REGIME_WARMUP_DAYS)
        self.assertLessEqual(D.LOOKBACK_DAYS, C.REGIME_WARMUP_DAYS + 40)
        urls = []
        now = calendar.timegm((2026, 11, 14, 12, 0, 0))

        def opener(url):
            urls.append(url)
            r = io.BytesIO(b"[]")
            r.__enter__ = lambda: r
            return r
        with tempfile.TemporaryDirectory() as d:
            D.DailyCloses(os.path.join(d, "d.csv"), opener=opener).refresh(now)
        start = int(re.search(r"startTime=(\d+)", urls[0]).group(1)) // 1000
        self.assertLessEqual((now - start) / 86400.0, D.LOOKBACK_DAYS + 1)

    def test_an_older_longer_daily_cache_is_trimmed_to_the_lookback_on_load(self):
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "d.csv")
            t = T0
            with open(cache, "w") as fh:
                for i in range(400):
                    fh.write("%d,%.1f\n" % (t + i * 86400, 100.0 + i))
            dc = D.DailyCloses(cache)
            self.assertEqual(len(dc.rows), D.LOOKBACK_DAYS + 1)
            self.assertEqual(dc.rows[-1][0], t + 399 * 86400)
            self.assertEqual(len(open(cache).read().splitlines()), D.LOOKBACK_DAYS + 1)      # the file itself was rewritten smaller
            self.assertEqual(len(D.DailyCloses(cache).rows), D.LOOKBACK_DAYS + 1)

    def test_daily_seed_false_deletes_the_cached_sealed_closes(self):
        cli = load_cli()
        with tempfile.TemporaryDirectory() as d:
            cli.LIVE_DIR = os.path.join(d, "live")
            cli.DAILY, cli.BARS, cli.LOG = os.path.join(d, "daily.csv"), os.path.join(d, "bars.csv"), os.path.join(d, "f.jsonl")
            for p in (cli.DAILY, cli.paths_for(True)["daily"]):
                os.makedirs(os.path.dirname(p), exist_ok=True)
                open(p, "w").write("1,2\n")
            cfg = cli.load_config(os.path.join(d, "none.json"))
            cfg["daily_seed"] = False
            rt = cli.Runtime(cfg, False, feed=FakeFeed([]), log=ForwardLog(cli.LOG), calendar=ALL, out=lambda t: None)
            self.assertIsNone(rt.daily)
            self.assertFalse(os.path.exists(cli.DAILY))
            self.assertFalse(os.path.exists(cli.paths_for(True)["daily"]))

    def test_decision_d29_states_the_honest_facts_and_asks_for_an_explicit_yes_or_no(self):
        row = [ln for ln in open(os.path.join(ROOT, "docs", "DECISIONS.md")).read().splitlines() if ln.startswith("| D29 ")][0]
        for needle in ("RG5 is a 90-day return", "RG1 to RG4", "sealed-period prices", "src.explore.runner", "approved by the owner", "1790812800", "260", "daily_seed"):
            self.assertIn(needle, row)
        self.assertIn("approved this on 2026-11-14", open(D.__file__).read())

    def test_gaps_fail_closed_in_one_minute_and_daily_bars(self):
        rows = flat(T0, 100)
        st = BarStore(FakeFeed([]), None)
        st.rows = rows
        self.assertIsNone(st.latest_gap(2))
        st.rows = rows[:50] + rows[51:]                                                     # one missing minute
        self.assertEqual(st.latest_gap(2), (rows[49][0], rows[51][0]))
        st.rows = rows[:10] + rows[11:] + flat(T0 + 3 * 86400, 5)                           # an OLD gap outside the 2-day check span is not an alarm
        self.assertEqual(st.latest_gap(2), (rows[-1][0], T0 + 3 * 86400))
        s = Service(FakeFeed([]), FakeSender(), ForwardLog(os.path.join(tempfile.mkdtemp(), "l.jsonl")), REQ, PATHS, calendar=ALL)
        s.rows = rows[:50] + rows[51:]
        r = s._buy("x", {"type": "BUY", "bar_ts": T0, "ref_price": 100.0, "sl": None, "tp": None}, "r", T0 + 10 * 3600)
        self.assertEqual(r["action"], "suppressed")
        self.assertIn("gap in the 1-minute bars", r["reason"])
        day = lambda n: [[(T0 + i * 86400) * 1000, "1", "2", "0.5", "1.5", "3"] for i in range(n)]
        with self.assertRaises(D.DailyError):
            D.parse(day(3)[:1] + day(3)[2:], T0 + 10 * 86400)                              # a missing day inside a fetch
        with tempfile.TemporaryDirectory() as d:
            cache = os.path.join(d, "d.csv")
            open(cache, "w").write("%d,1.0\n%d,1.0\n" % (T0, T0 + 3 * 86400))              # a gap in the cache: treated as corrupt, rewritten empty
            self.assertEqual(D.DailyCloses(cache).rows, [])
            self.assertEqual(open(cache).read(), "")
            ok = D.DailyCloses(os.path.join(d, "e.csv"), opener=lambda url: _json_ctx(day(3)))
            ok.refresh(T0 + 10 * 86400)
            self.assertEqual(len(ok.rows), 3)
            ok._open = lambda url: _json_ctx(day(8)[5:])
            with self.assertRaises(D.DailyError):
                ok.refresh(T0 + 20 * 86400)                                                 # fetched rows do not join the cached tail: fail closed


def _json_ctx(obj):
    r = io.BytesIO(json.dumps(obj).encode())
    r.__enter__ = lambda: r
    return r


# ---------------------------------------------------------------- 12. constants against the authority
class TestConstantsAgainstTheRules(unittest.TestCase):
    """DRIFT GUARD ONLY: it compares the alert constants with the numbers WRITTEN in the spec and overview, and it fails if src/risk ever gains code. It does not prove the
    risk rules are enforced; src/risk is empty today and the alert layer is alert-only."""

    def test_alert_constants_equal_the_invariants_written_in_the_spec_and_overview(self):
        spec = open(os.path.join(ROOT, "context", "dan_strat_spec.md")).read()
        # overview.md (tranche table) is private and not part of the public copy: its checks run only when the file is present.
        over_path = os.path.join(ROOT, "overview.md")
        over = open(over_path).read() if os.path.exists(over_path) else None
        num = lambda pat, txt: float(re.search(pat, txt).group(1).replace(",", ""))
        self.assertEqual(C.FLOAT_CAP_GBP, num(r"Float cap:\*\* The active trading float is capped at `£([\d,]+)`", spec))
        self.assertEqual(C.CAMPAIGN_RISK_GBP, num(r"Campaign risk:\*\* The maximum total risk across one inverted ladder campaign is `£([\d,]+)`", spec))
        self.assertEqual(C.DAILY_LOSS_BREAKER_GBP, num(r"realized net loss reaches `£([\d,]+)`", spec))
        self.assertEqual(C.SKIM_GBP, num(r"cumulative realized profit reaches `£([\d,]+)`", spec))
        if over is not None:
            risks = [float(x) for x in re.findall(r"\*\*T[1-4] \((?:Probe|Add|Size|Snipe)\)\*\*\s*\|[^|]*\|[^|]*\|[^|]*\|\s*~£(\d+)", over)]
            self.assertEqual(tuple(risks), C.TRANCHE_RISK_GBP)
        self.assertEqual(sum(C.TRANCHE_RISK_GBP), C.CAMPAIGN_RISK_GBP)
        self.assertEqual((C.WINDOW_START_H, C.WINDOW_END_H), (8, 17))
        if over is not None:
            self.assertIn("08:00 to 17:00 UTC", over)
        self.assertEqual(C.FLAT_UTC_HOUR_DAN2, __import__("src.strategies.intraday", fromlist=["FLAT_H"]).FLAT_H)

    def test_if_src_risk_ever_holds_constants_they_must_match_the_alert_layer(self):
        """src/risk is EMPTY today (no risk_manager.py exists), so there is nothing to import; this test fails loudly the day a module appears so that the comparison
        gets written, instead of the alert constants silently drifting from it. Read-only: nothing under src/risk is touched."""
        risk_dir = os.path.join(ROOT, "src", "risk")
        files = [f for f in os.listdir(risk_dir) if f.endswith(".py")] if os.path.isdir(risk_dir) else []
        self.assertEqual(files, [], "src/risk now has code: compare its constants with src/alerts/constants.py here, then update this test")


# ---------------------------------------------------------------- 13. wording, staleness, macro coverage
class TestWordingAndWarnings(unittest.TestCase):
    def test_unproven_means_not_tested_and_a_separate_tier_means_tested_and_failed(self):
        d = evidence.load()
        self.assertIn("has not been tested", d["tiers"]["UNPROVEN"])
        self.assertNotIn("failed", d["tiers"]["UNPROVEN"])
        self.assertIn("tested and failed", d["tiers"]["UNPROVEN_FAILED"])
        self.assertEqual(evidence.tier_for("0123456789abcdef"), "UNPROVEN")
        self.assertTrue(all(v == "UNPROVEN_FAILED" for v in d["strategies"].values()))      # nothing is ever upgraded; only failures are recorded
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "e.json")
            d2 = dict(d, strategies={"k": "UNPROVEN_FAILED"})
            json.dump(d2, open(p, "w"))
            self.assertEqual(evidence.tier_for("k", p), "UNPROVEN_FAILED")

    def briefing(self, rows, **kw):
        log = ForwardLog(os.path.join(tempfile.mkdtemp(), "l.jsonl"))
        return B.build_briefing(calendar.timegm((2026, 11, 12, 9, 0, 0)), rows, [100.0] * 300, log, ALL, "dry-run", **kw)[0]

    def test_briefing_warns_when_data_is_stale_or_missing_and_carries_the_liveness_line(self):
        now = calendar.timegm((2026, 11, 12, 9, 0, 0))
        fresh = flat(now - 3600, 59)
        self.assertNotIn("WARNING: STALE DATA", self.briefing(fresh))
        old = flat(now - 7200, 60)
        t = self.briefing(old)
        self.assertIn("WARNING: STALE DATA", t)
        self.assertIn("minutes old", t)
        self.assertIn("WARNING: STALE DATA (no price data at all)", self.briefing([]))
        t = self.briefing(fresh, daily_last_ts=now - 10 * 86400)
        self.assertIn("newest daily close is 10 days old", t)
        t = self.briefing(fresh, liveness="Alerts loop alive: test")
        self.assertIn("Alerts loop alive: test", t)

    def test_briefing_text_from_the_loop_includes_the_liveness_line_with_the_real_modes(self):
        cli = load_cli()
        with tempfile.TemporaryDirectory() as d:
            cli.LIVE_DIR, cli.LOG = os.path.join(d, "live"), os.path.join(d, "f.jsonl")
            cli.BARS, cli.DAILY, cli.LOOPLOG = os.path.join(d, "b.csv"), os.path.join(d, "d.csv"), os.path.join(d, "l.log")
            cfg = cli.load_config(os.path.join(d, "none.json"))
            cfg["daily_seed"] = False
            now = calendar.timegm((2026, 11, 12, 9, 0, 5))
            rt = cli.Runtime(cfg, False, feed=FakeFeed(flat(now - 3 * 86400, 70 * 60 * 24 // 24)), log=ForwardLog(cli.LOG), calendar=ALL, out=lambda t: None)
            sink = []
            rt.briefing_sender = S.DryRunSender(out=sink.append)
            res = cli.run_briefing(rt, now, force=True)
            self.assertIn("Alerts loop alive", res["text"])
            self.assertIn("briefing=dry-run", res["text"])

    def test_buy_text_says_which_macro_events_the_calendar_covers_and_what_it_does_not(self):
        text = MacroCalendar.load().describe()
        for needle in ("covers ONLY NFP, CPI, PPI and scheduled FOMC", "2026-01-01 to 2026-12-31", "does NOT cover GDP", "unscheduled meetings"):
            self.assertIn(needle, text)
        self.assertIn("UNAVAILABLE", MacroCalendar.unavailable().describe())


# ---------------------------------------------------------------- 14. window stability
class TestWindowStability(unittest.TestCase):
    def synthetic(self, days=45, seed=3):
        rng = random.Random(seed)
        out, p, t = [], 100.0, T0
        for i in range(days * 1440):
            drift = rng.gauss(0, 0.0006)
            if (i // 90) % 7 == 0:
                drift -= 0.0004                                                             # periodic selloffs so a reversal strategy trades
            q = p * (1 + drift)
            hi, lo = max(p, q) * 1.0002, min(p, q) * 0.9998
            out.append((t, p, hi, lo, q, 1.0))
            p, t = q, t + 60
        return out

    def signal_times(self, rows, start):
        from src.alerts.signals import build_bars
        from src.backtester import BUY, SELL, simulate
        from src.strategies import registry
        allow = runner.load_allowlist(PATHS)
        spec, scn, _h, _p = runner.validate(dict(REQ, hypothesis="window stability check, no run recorded"), allow)
        sub = [r for r in rows if r[0] >= start]
        bars = build_bars(sub)
        res = simulate(bars, spec.factory(), registry.run_config(spec, scn))
        out = {}
        for s in res.submissions:
            bar, _oid, kind, side, _q, _p2, _sl, _tp, ro = s
            if kind == "market":
                out[bars.ts[bar]] = "BUY" if (side == BUY and not ro) else ("CLOSE" if side == SELL else "?")
        return out

    def test_signals_do_not_depend_on_where_the_window_starts_once_it_is_long_enough(self):
        rows = self.synthetic()
        end = rows[-1][0]
        cut = end - 8 * 86400
        base = None
        for back in (35, 30, 25):
            start = -(-(end - back * 86400) // 86400) * 86400
            sig = {t: k for t, k in self.signal_times(rows, start).items() if t >= cut}
            if base is None:
                base = sig
                self.assertGreater(len(base), 3, "the synthetic series must produce signals or this test proves nothing")
            self.assertEqual(sig, base, "window starting %d days back differs" % back)
        for off in (3 * 3600 + 17 * 60, 17 * 3600 + 41 * 60):                              # and neither does the time of day of the start
            start = -(-(end - 30 * 86400) // 86400) * 86400 + off
            self.assertEqual({t: k for t, k in self.signal_times(rows, start).items() if t >= cut}, base)

    def test_the_service_window_is_aligned_to_a_utc_midnight_so_all_polls_in_a_day_share_one_start(self):
        rows = flat(T0, 5 * 1440)
        st = BarStore(FakeFeed(rows), None)
        st.rows = rows
        starts = set()
        for k in range(1, 1440, 37):
            st.rows = rows[:3 * 1440 + k + 1]
            w = st.window(2, align=True)
            self.assertEqual(w[0][0] % 86400, 0)
            starts.add(w[0][0])
        self.assertEqual(len(starts), 1)                                                    # 37-minute-spaced polls on one UTC day: one start
        st.rows = rows[:4 * 1440 + 5]
        self.assertNotIn(st.window(2, align=True)[0][0], starts)                           # the next day moves it by one day

    def test_the_shipped_config_uses_a_window_long_enough_for_dan_strat(self):
        cfg = json.load(open(os.path.join(ROOT, "config", "alerts_config.json")))
        self.assertGreaterEqual(cfg["eval_days"], 20)


if __name__ == "__main__":
    unittest.main()
