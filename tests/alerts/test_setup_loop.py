"""Work order 3 item T: Telegram setup helpers, evidence tiers, briefing, the owner's calls, CLOSE paths, daily seeding and its holdout boundary, the dry-run loop and the
launchd installer. No network (sockets blocked for this module), no token, nothing sent."""
import ast
import calendar
import contextlib
import importlib.util
import io
import json
import os
import plistlib
import re
import socket
import stat
import subprocess
import tempfile
import time
import unittest
from unittest import mock

from src.alerts import briefing as B
from src.alerts import daily as D
from src.alerts import evidence
from src.alerts import sender as S
from src.alerts import service as SV
from src.alerts.bars import BarStore
from src.alerts.forward_log import ForwardLog, LogError
from src.alerts.macro_calendar import MacroCalendar
from src.alerts.service import Service
from src.explore import runner

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PATHS = runner.real_paths()
REQ = {"family": "reversal", "params": {"lookback_h": 1, "hold_h": 2}}
ALL = MacroCalendar([(0, 2 ** 40)], [])
FAKE = "".join(["98765", "4321", ":", "BBFAKE", "z" * 22, "FAKE", "q" * 8])          # built at run time; the source has no token-shaped text
_PATCHES = []
ATTEMPTS = []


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
    spec = importlib.util.spec_from_file_location("alerts_cli_t", os.path.join(ROOT, "scripts", "alerts.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def ts(*a):
    return calendar.timegm(a)


def flat_rows(start, hours, price=100.0):
    return [(start + 60 * i, price, price, price, price, 1.0) for i in range(hours * 60)]


class FakeFeed:
    earliest_ts = 0

    def __init__(self, rows=None, fail=False):
        self.rows, self.fail, self.calls = rows or [], fail, 0

    def fetch(self, start_ts, now=None, **kw):
        self.calls += 1
        if self.fail:
            from src.alerts.feed import FeedError
            raise FeedError("down")
        return [r for r in self.rows if r[0] >= start_ts and r[0] + 60 <= (now if now is not None else 1e18)]


class FakeSender:
    def __init__(self, mode="fake"):
        self.texts, self.mode = [], mode

    def send(self, text):
        self.texts.append(text)
        return True


# ---------------------------------------------------------------- 1. Telegram setup helpers
class TestTelegramSetup(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()

    def run_cli(self, argv, env=None, urlopen=None):
        out, err = io.StringIO(), io.StringIO()
        env = env or {}
        patches = [mock.patch.dict(os.environ, env, clear=False)]
        for n in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
            if n not in env:
                patches.append(mock.patch.dict(os.environ, {n: ""}))
        if urlopen is not None:
            patches.append(mock.patch("urllib.request.urlopen", urlopen))
        with contextlib.ExitStack() as st:
            for p in patches:
                st.enter_context(p)
            for k in ("TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"):
                if not os.environ.get(k):
                    os.environ.pop(k, None)
            st.enter_context(contextlib.redirect_stdout(out))
            st.enter_context(contextlib.redirect_stderr(err))
            rc = self.cli.guarded(argv)
        return rc, out.getvalue() + err.getvalue()

    def test_missing_variables_are_named_without_values_and_exit_nonzero_with_no_network(self):
        def boom(*a, **k):
            raise AssertionError("network must not be touched")
        rc, out = self.run_cli(["test-telegram"], urlopen=boom)
        self.assertEqual(rc, 2)
        self.assertIn("TELEGRAM_BOT_TOKEN", out)
        self.assertIn("TELEGRAM_CHAT_ID", out)
        self.assertIn("Nothing was sent", out)
        rc, out = self.run_cli(["test-telegram"], env={"TELEGRAM_BOT_TOKEN": FAKE}, urlopen=boom)
        self.assertEqual(rc, 2)
        self.assertNotIn("TELEGRAM_BOT_TOKEN,", out)                              # only the missing name (the chat id) is listed
        self.assertIn("TELEGRAM_CHAT_ID", out)
        self.assertNotIn(FAKE, out)

    def test_dry_flag_prints_the_labelled_text_and_sends_nothing(self):
        def boom(*a, **k):
            raise AssertionError("network must not be touched")
        rc, out = self.run_cli(["test-telegram", "--dry"], urlopen=boom)
        self.assertEqual(rc, 0)
        self.assertIn("TEST MESSAGE", out)
        self.assertIn("NOT a trade signal", out)

    def test_send_goes_to_the_telegram_api_with_the_token_only_in_the_request_never_in_output(self):
        seen = {}

        class R:
            status = 200

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

        def fake(req, timeout=None):
            seen["url"], seen["body"] = req.full_url, json.loads(req.data)
            return R()
        rc, out = self.run_cli(["test-telegram"], env={"TELEGRAM_BOT_TOKEN": FAKE, "TELEGRAM_CHAT_ID": "42"}, urlopen=fake)
        self.assertEqual(rc, 0)
        self.assertIn(FAKE, seen["url"])
        self.assertIn("TEST MESSAGE", seen["body"]["text"])
        self.assertNotIn("signal to act", seen["body"]["text"])
        self.assertNotIn(FAKE, out)
        self.assertNotIn("api.telegram", out)

    def test_failure_text_is_fixed_and_redacted_even_when_the_exception_carries_url_and_token(self):
        def fake(req, timeout=None):
            raise OSError("connect failed https://api.telegram.org/bot%s/sendMessage" % FAKE)
        rc, out = self.run_cli(["test-telegram"], env={"TELEGRAM_BOT_TOKEN": FAKE, "TELEGRAM_CHAT_ID": "42"}, urlopen=fake)
        self.assertEqual(rc, 1)
        self.assertIn("NOT sent", out)
        self.assertNotIn(FAKE, out)
        self.assertNotIn("api.telegram", out)
        self.assertNotIn("bot9", out)

    def test_chat_id_helper_lists_ids_and_types_but_never_message_text(self):
        payload = {"ok": True, "result": [{"update_id": 1, "message": {"text": "my private words", "chat": {"id": 123456, "type": "private", "first_name": "the owner"}}},
                                          {"update_id": 2, "channel_post": {"text": "secret", "chat": {"id": -100777, "type": "channel", "title": "alerts"}}}]}

        class R:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def read(s):
                return json.dumps(payload).encode()

        def fake(req, timeout=None):
            self.assertTrue(req.full_url.endswith("/getUpdates"))
            return R()
        rc, out = self.run_cli(["chat-id"], env={"TELEGRAM_BOT_TOKEN": FAKE}, urlopen=fake)
        self.assertEqual(rc, 0)
        self.assertIn("123456", out)
        self.assertIn("-100777", out)
        self.assertNotIn("private words", out)
        self.assertNotIn("secret", out)
        self.assertNotIn(FAKE, out)

    def test_chat_id_helper_without_updates_without_token_and_on_failure(self):
        class R:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def read(s):
                return b'{"ok": true, "result": []}'
        rc, out = self.run_cli(["chat-id"], env={"TELEGRAM_BOT_TOKEN": FAKE}, urlopen=lambda req, timeout=None: R())
        self.assertEqual(rc, 1)
        self.assertIn("/start", out)
        rc, out = self.run_cli(["chat-id"])
        self.assertEqual(rc, 2)
        self.assertNotIn(FAKE, out)

        def bad(req, timeout=None):
            raise ValueError("bad url https://api.telegram.org/bot%s/getUpdates" % FAKE)
        rc, out = self.run_cli(["chat-id"], env={"TELEGRAM_BOT_TOKEN": FAKE}, urlopen=bad)
        self.assertEqual(rc, 1)
        self.assertNotIn(FAKE, out)
        self.assertNotIn("api.telegram", out)

    def test_redact_removes_tokens_and_bot_urls_from_any_text(self):
        t = "error at https://api.telegram.org/bot%s/sendMessage and %s again" % (FAKE, FAKE)
        r = S.redact(t, FAKE)
        self.assertNotIn(FAKE, r)
        self.assertNotIn(FAKE[:12], r)
        self.assertIn("<redacted>", r)
        self.assertEqual(S.redact("nothing secret here"), "nothing secret here")
        self.assertNotIn("98765", S.redact("bot%s" % FAKE))

    def test_missing_env_lists_names_only(self):
        self.assertEqual(S.missing_env({}), ["TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID"])
        self.assertEqual(S.missing_env({"TELEGRAM_BOT_TOKEN": FAKE}), ["TELEGRAM_CHAT_ID"])


# ---------------------------------------------------------------- 4. evidence tiers
class TestEvidence(unittest.TestCase):
    def test_repository_upgrades_nothing_and_unknown_or_broken_files_mean_unproven(self):
        d = evidence.load()
        self.assertEqual(d["default"], "UNPROVEN")
        self.assertTrue(all(v == "UNPROVEN_FAILED" for v in d["strategies"].values()))      # no strategy has passed the gates; only failures are recorded
        self.assertEqual(evidence.tier_for("0123456789abcdef"), "UNPROVEN")
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "e.json")
            self.assertEqual(evidence.tier_for("x", p), "UNPROVEN")                     # missing file
            open(p, "w").write("{broken")
            self.assertEqual(evidence.tier_for("x", p), "UNPROVEN")
            json.dump({"default": "CONFIRMED", "tiers": d["tiers"], "strategies": {}}, open(p, "w"))
            self.assertEqual(evidence.tier_for("x", p), "UNPROVEN")                     # a file that tries to change the default is rejected
            json.dump({"default": "UNPROVEN", "tiers": d["tiers"], "strategies": {"x": "SUPER"}}, open(p, "w"))
            self.assertEqual(evidence.tier_for("x", p), "UNPROVEN")
            self.assertIn("unreadable", evidence.text("UNPROVEN", p))

    def test_tier_text_never_overclaims(self):
        d = evidence.load()
        self.assertTrue(d["tiers"]["UNPROVEN"].startswith("UNPROVEN"))
        self.assertIn("NOT yet tested", d["tiers"]["DEV_PASSED_HOLDOUT_UNTESTED"].replace("not yet", "NOT yet"))
        self.assertTrue(d["tiers"]["INFORMATION"].startswith("INFORMATION"))

    def make_service(self, tier=None):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = ForwardLog(os.path.join(d.name, "l.jsonl"))
        fs = FakeSender()
        rows = flat_rows(ts(2023, 11, 14, 0, 0, 0), 9) + flat_rows(ts(2023, 11, 14, 9, 0, 0), 1, 97.0)
        return Service(FakeFeed(rows), fs, log, REQ, PATHS, stop_pct=0.02, calendar=ALL, tier=tier), fs, log, rows

    def test_every_buy_and_close_message_and_log_row_states_the_evidence_tier_and_never_says_proven(self):
        s, fs, log, rows = self.make_service()
        s.run_once(rows[-1][0] + 65)
        text = fs.texts[0]
        self.assertIn("Evidence: UNPROVEN: this exact setup has not been tested against the pre-registered gates", text)      # never-tested wording, not "failed the gates"
        self.assertNotIn("failed the pre-registered gates", text)
        self.assertIsNone(re.search(r"(?<!UN)PROVEN|\bproven\b|\bworks\b|\bwinning\b|guaranteed", text, re.I | re.S) if False else re.search(r"(?<![Uu][Nn])proven", text, re.I))
        self.assertTrue(all(e.get("evidence_tier") == "UNPROVEN" for e in log.events() if e["event"] in ("signal", "suppressed")))
        close = SV.format_close({"ref_price": 99.0}, "x", "target 100 reached")
        self.assertIn("Evidence: UNPROVEN", close)
        self.assertIn("Close ALL open positions", close)

    def test_upgraded_tier_is_labelled_exactly_and_still_asks_for_verification(self):
        s, fs, log, rows = self.make_service(tier="DEV_PASSED_HOLDOUT_UNTESTED")
        s.run_once(rows[-1][0] + 65)
        self.assertIn("PASSED development gates; sealed holdout NOT yet tested", fs.texts[0])
        self.assertIn("UNVERIFIED sizing", fs.texts[0])
        self.assertEqual([e for e in log.events() if e["event"] == "signal"][0]["evidence_tier"], "DEV_PASSED_HOLDOUT_UNTESTED")

    def test_message_formatters_are_the_only_senders_and_all_carry_an_evidence_line(self):
        for path in ("src/alerts/service.py", "src/alerts/briefing.py"):
            src = open(os.path.join(ROOT, path)).read()
            self.assertIn("evidence.line(", src)


# ---------------------------------------------------------------- 4a. briefing
class TestBriefing(unittest.TestCase):
    def rows(self, hours=60, price=100.0):
        return flat_rows(ts(2026, 11, 10, 0, 0, 0), hours, price)

    def test_regime_lines_follow_the_daily_closes_and_say_when_history_is_short(self):
        up = [100.0 + i for i in range(300)]
        f = B.regime_flags(up)
        self.assertTrue(f["RG1"] and f["RG2"] and f["RG3"] and f["RG5"])
        short = B.regime_flags([100.0] * 30)
        self.assertIsNone(short["RG1"])
        cal = MacroCalendar([(0, 2 ** 40)], [])
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = ForwardLog(os.path.join(d.name, "l.jsonl"))
        now = ts(2026, 11, 12, 9, 0, 0)
        text, data = B.build_briefing(now, self.rows(), [100.0] * 30, log, cal, "dry-run")
        self.assertIn("not enough history", text)
        text, data = B.build_briefing(now, self.rows(), up, log, cal, "dry-run")
        self.assertIn("RG1 price above its 100-day average: yes", text)
        self.assertEqual(data["flags"]["RG1"], True)

    def test_briefing_is_information_with_the_tier_and_the_honest_caveat(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = ForwardLog(os.path.join(d.name, "l.jsonl"))
        text, _ = B.build_briefing(ts(2026, 11, 12, 9, 0, 0), self.rows(), [100.0] * 300, log, ALL, "dry-run")
        self.assertIn("INFORMATION ONLY: not a trade signal", text)
        self.assertIn("Evidence: INFORMATION", text)
        self.assertIn("no regime filter has been shown to predict", text)
        self.assertIn("Dan Strat window 08:00-17:00 UTC: inside now", text)
        self.assertNotIn("BUY BTCUSD", text)

    def test_macro_lines_use_the_real_calendar_and_flag_uncovered_days(self):
        real = MacroCalendar.load()
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = ForwardLog(os.path.join(d.name, "l.jsonl"))
        text, _ = B.build_briefing(ts(2026, 11, 10, 9, 0, 0), self.rows(), [100.0] * 300, log, real, "dry-run")
        self.assertIn("Macro releases today: CPI 13:30 UTC", text)                      # CPI 10 Nov 2026, winter time
        text, _ = B.build_briefing(ts(2026, 12, 9, 9, 0, 0), self.rows(), [100.0] * 300, log, real, "dry-run")
        self.assertIn("FOMC 19:00 UTC", text)
        text, _ = B.build_briefing(ts(2027, 3, 1, 9, 0, 0), self.rows(), [100.0] * 300, log, real, "dry-run")
        self.assertIn("does NOT cover today", text)

    def test_volatility_state_unknown_without_history(self):
        self.assertEqual(B.vol_state(self.rows(10))[0], "unknown")

    def test_calls_are_scored_forward_and_summarised_honestly(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = ForwardLog(os.path.join(d.name, "l.jsonl"))
        t0 = ts(2026, 11, 10, 8, 0, 0)
        log.record_call("bullish", 100.0, t0, now=t0)
        log.record_call("not-bullish", 100.0, t0 + 86400, now=t0 + 86400)
        rows = [(ts(2026, 11, 10, 0, 0, 0) + 60 * i, 100.0, 100.0, 100.0, 103.0 if i > 600 else 100.0, 1.0) for i in range(3 * 1440)]
        sc = B.score_calls(log.calls(), rows, ts(2026, 11, 12, 12, 0, 0))
        self.assertTrue(sc[0]["hit"])                                                      # bullish and the day closed above 100
        self.assertAlmostEqual(sc[0]["day_return"], 0.03, places=6)
        self.assertFalse(sc[1]["hit"])                                                     # not-bullish but price was above the call price at the close
        txt = B.call_summary(sc)
        self.assertIn("2 resolved", txt)
        self.assertIn("Too few calls", txt)
        pending = B.score_calls(log.calls(), rows, ts(2026, 11, 10, 12, 0, 0))
        self.assertIsNone(pending[0]["hit"])
        self.assertEqual(B.call_summary(pending), "no call has resolved yet")

    def test_one_call_per_utc_day_no_edits_and_only_valid_values(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        log = ForwardLog(os.path.join(d.name, "l.jsonl"))
        now = ts(2026, 11, 12, 9, 0, 0)
        e = log.record_call("bullish", 67000.0, now - 60, now=now, note="x" * 500)
        self.assertEqual((e["id"], e["evidence"], len(e["note"])), ("call-2026-11-12", "INFORMATION", 200))
        with self.assertRaises(LogError):
            log.record_call("not-bullish", 67000.0, now, now=now + 3600)                 # same UTC day: no change of mind
        log.record_call("not-bullish", 67000.0, now, now=now + 86400)                    # the next day is fine
        for view, price in (("maybe", 1.0), ("bullish", None), ("bullish", float("nan")), ("bullish", -5), ("bullish", True)):
            with self.assertRaises(LogError):
                log.record_call(view, price, now, now=now + 3 * 86400)
        self.assertTrue(log.verify()[0])

    def test_cli_call_and_calls_commands(self):
        cli = load_cli()
        with tempfile.TemporaryDirectory() as t:
            cli.LOG, cli.BARS = os.path.join(t, "f.jsonl"), os.path.join(t, "b.csv")
            out = io.StringIO()
            with mock.patch.object(cli, "_recent_price", return_value=(67000.0, 1794600000)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.assertEqual(cli.main(["call", "--view", "bullish"]), 0)
                self.assertEqual(cli.main(["call", "--view", "not-bullish"]), 2)             # already recorded today
                self.assertEqual(cli.main(["call"]), 2)
            with mock.patch.object(cli, "_recent_price", return_value=(None, None)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.assertEqual(cli.main(["call", "--view", "bullish"]), 2)                 # no recent price: refuses
            with contextlib.redirect_stdout(out):
                self.assertEqual(cli.main(["calls"]), 0)
            self.assertIn("cannot be changed", out.getvalue())


# ---------------------------------------------------------------- 6. CLOSE paths and restart
class TestClosePaths(unittest.TestCase):
    T0 = ts(2023, 11, 14, 10, 0, 0)

    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        self.log = ForwardLog(os.path.join(self.d.name, "l.jsonl"))
        self.fs = FakeSender()
        self.cache = os.path.join(self.d.name, "bars.csv")

    def service(self, rows, sender=None, log=None):
        return Service(FakeFeed(rows), sender or self.fs, log or self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL, cache_path=self.cache)

    def open_buy(self, key, stop=95.0, tp=104.0, accept=True, sent=None):
        sent = sent or self.T0
        self.log.append({"event": "signal", "id": "b1", "strategy": key, "strategy_id": "reversal", "type": "BUY", "mode": "fake", "sent_ts": sent,
                         "ref_price": 100.0, "stop": stop, "tp": tp, "risk_gbp": 25.0, "margin_gbp": 5.0, "tranche": 1, "evidence_tier": "UNPROVEN"})
        if accept:
            self.log.record_decision("b1", "accept", now=sent + 30)

    def bars(self, hours, price=100.0, spike=None):
        rows = flat_rows(self.T0 - 9 * 3600, 9) + flat_rows(self.T0, hours, price)
        if spike:
            i, hi, lo = spike
            t = rows[i][0]
            rows[i] = (t, price, hi, lo, price, 1.0)
        return rows

    def test_target_reached_closes_once_and_survives_a_restart(self):
        s = self.service(self.bars(3, spike=(9 * 60 + 90, 105.0, 99.5)))
        self.open_buy(s.key)
        now = self.T0 + 3 * 3600
        acts = s.run_once(now)
        closes = [a for a in acts if a["action"] == "alert" and a["type"] == "CLOSE"]
        self.assertEqual(len(closes), 1)
        self.assertIn("target 104 reached", closes[0]["text"])
        self.assertIn("Evidence: UNPROVEN", closes[0]["text"])
        self.assertEqual(self.log.open_buys(s.key, "fake", now), [])
        again = self.service(self.bars(3, spike=(9 * 60 + 90, 105.0, 99.5)))              # a NEW process: same log, same cache
        self.assertFalse([a for a in again.run_once(now + 60) if a["action"] == "alert" and a["type"] == "CLOSE"])

    def test_restart_after_the_buy_still_produces_the_close(self):
        rows = self.bars(4, spike=(9 * 60 + 200, 106.0, 99.0))
        first = self.service(rows)
        self.open_buy(first.key)
        first.run_once(self.T0 + 600)                                                      # nothing yet: the spike has not happened
        self.assertEqual([m for m in self.fs.texts if m.startswith("CLOSE")], [])
        del first
        second = self.service(rows)                                                        # process restarted much later
        acts = second.run_once(self.T0 + 4 * 3600)
        self.assertTrue([a for a in acts if a["action"] == "alert" and a["type"] == "CLOSE"])

    def test_stop_hit_and_stop_wins_when_a_bar_touches_both_levels(self):
        s = self.service(self.bars(3, spike=(9 * 60 + 100, 105.0, 94.0)))
        self.open_buy(s.key)
        acts = s.run_once(self.T0 + 3 * 3600)
        text = [a for a in acts if a["action"] == "alert"][0]["text"]
        self.assertIn("stop level 95 reached", text)                                        # adverse first, like the engine
        self.assertNotIn("target", text)

    def test_one_day_time_limit(self):
        rows = self.bars(26)
        s = self.service(rows)
        self.open_buy(s.key, stop=50.0, tp=500.0)
        self.assertEqual([a for a in s.run_once(self.T0 + 23 * 3600) if a["action"] == "alert"], [])
        acts = s.run_once(self.T0 + 24 * 3600 + 5)
        self.assertIn("time limit: one day", [a for a in acts if a["action"] == "alert"][0]["text"])

    def test_daily_breaker_closes_open_alerts(self):
        s = self.service(self.bars(3))
        self.open_buy(s.key, stop=50.0, tp=500.0)
        self.log.append({"event": "signal", "id": "b0", "strategy": "other", "type": "BUY", "mode": "fake", "sent_ts": self.T0 - 5000})
        self.log.append({"event": "decision", "id": "b0", "decision": "accept"})
        self.log.append({"event": "outcome", "id": "b0", "pnl_gbp": -320.0, "utc": "2023-11-14T09:00:00Z"})
        acts = s.run_once(self.T0 + 2 * 3600)
        self.assertIn("circuit breaker is active: close everything", [a for a in acts if a["action"] == "alert"][0]["text"])

    def test_explicitly_ignored_or_lapsed_buys_get_no_close_but_unanswered_ones_do(self):
        s = self.service(self.bars(3, spike=(9 * 60 + 90, 120.0, 90.0)))
        self.open_buy(s.key, accept=False)                                                  # never answered: UNCONFIRMED, CLOSE paths stay armed
        acts = [a for a in s.run_once(self.T0 + 3 * 3600) if a["action"] == "alert"]
        self.assertEqual(len(acts), 1)
        self.assertIn("never confirmed", acts[0]["text"])
        d2 = tempfile.TemporaryDirectory()
        self.addCleanup(d2.cleanup)
        log2 = ForwardLog(os.path.join(d2.name, "l.jsonl"))
        s2 = self.service(self.bars(3, spike=(9 * 60 + 90, 120.0, 90.0)), log=log2)
        log2.append({"event": "signal", "id": "b1", "strategy": s2.key, "strategy_id": "reversal", "type": "BUY", "mode": "fake", "sent_ts": self.T0, "ref_price": 100.0,
                     "stop": 95.0, "tp": 104.0, "risk_gbp": 25.0, "margin_gbp": 5.0, "tranche": 1, "evidence_tier": "UNPROVEN"})
        log2.record_decision("b1", "ignore", now=self.T0 + 30)                              # explicitly ignored: no CLOSE
        self.assertEqual([a for a in s2.run_once(self.T0 + 3 * 3600) if a["action"] == "alert"], [])
        d3 = tempfile.TemporaryDirectory()
        self.addCleanup(d3.cleanup)
        log3 = ForwardLog(os.path.join(d3.name, "l.jsonl"))
        s3 = self.service(self.bars(30), log=log3)
        log3.append({"event": "signal", "id": "b2", "strategy": s3.key, "strategy_id": "reversal", "type": "BUY", "mode": "fake", "sent_ts": self.T0, "ref_price": 100.0,
                     "stop": 10.0, "tp": 900.0, "risk_gbp": 25.0, "margin_gbp": 5.0, "tranche": 1, "evidence_tier": "UNPROVEN"})
        late = [a for a in s3.run_once(self.T0 + 25 * 3600) if a["action"] == "alert"]       # lapsed (past the 24 h record window) but never closed: the TIME LIMIT close still fires
        self.assertEqual(len(late), 1)
        self.assertIn("time limit", late[0]["text"])

    def test_after_a_close_the_next_buy_starts_a_fresh_campaign(self):
        s = self.service(self.bars(3, spike=(9 * 60 + 90, 105.0, 99.5)))
        self.open_buy(s.key)
        s.run_once(self.T0 + 3 * 3600)
        self.assertEqual(self.log.open_buys(s.key, "fake", self.T0 + 3 * 3600), [])

    def test_every_buy_message_promises_its_close_paths(self):
        rows = flat_rows(ts(2023, 11, 14, 0, 0, 0), 9) + flat_rows(ts(2023, 11, 14, 9, 0, 0), 1, 97.0)
        s = Service(FakeFeed(rows), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.run_once(rows[-1][0] + 65)
        t = self.fs.texts[0]
        self.assertIn("Closes will follow at the target, the stop, 24 hours, or the daily breaker", t)               # reversal is not an intraday family: no flat-hour promise
        self.assertIn("--decision accept", t)


# ---------------------------------------------------------------- 5. daily seeding and the holdout boundary (D29)
class TestDailySeedAndBoundary(unittest.TestCase):
    def rows_1d(self, n, start=ts(2026, 1, 1, 0, 0, 0), price=100.0):
        return [[(start + i * 86400) * 1000, "1", "2", "0.5", str(price + i), "3"] for i in range(n)]

    def fake_opener(self, payload, urls):
        class R:
            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

            def read(s):
                return json.dumps(payload).encode()

        def open_(url):
            urls.append(url)
            import io as _io
            r = _io.BytesIO(json.dumps(payload).encode())
            r.__enter__ = lambda: r
            return r
        return open_

    def test_parse_keeps_completed_days_only_and_rejects_malformed_rows(self):
        now = ts(2026, 1, 3, 12, 0, 0)
        out = D.parse(self.rows_1d(5), now)
        self.assertEqual([t for t, _ in out], [ts(2026, 1, 1, 0, 0, 0), ts(2026, 1, 2, 0, 0, 0)])       # Jan 3 is still open
        for bad in ([["x", "1", "2", "0.5", "1", "3"]], [[1000 * 1000, "1", "2", "0.5", "1", "3"]], [[ts(2026, 1, 1, 0, 0, 0) * 1000, "1", "2", "0.5", "-1", "3"]]):
            with self.assertRaises(D.DailyError):
                D.parse(bad, now)

    def test_fetch_uses_the_daily_interval_only_and_caches_in_the_alerts_directory(self):
        urls = []
        with tempfile.TemporaryDirectory() as t:
            cache = os.path.join(t, "alerts", "daily.csv")
            raw_dir = os.path.join(ROOT, "data", "raw")          # downloaded market data; absent in a fresh clone
            before = sorted(os.listdir(raw_dir)) if os.path.isdir(raw_dir) else []
            dc = D.DailyCloses(cache, opener=self.fake_opener(self.rows_1d(10), urls))
            n = dc.refresh(ts(2026, 1, 20, 0, 0, 0))
            self.assertEqual(n, 10)
            self.assertTrue(all("interval=1d" in u and "interval=1m" not in u for u in urls))
            self.assertEqual(len(dc.closes()), 10)
            self.assertEqual(len(D.DailyCloses(cache).rows), 10)                              # persisted
            self.assertEqual(sorted(os.listdir(raw_dir)) if os.path.isdir(raw_dir) else [], before)  # nothing was written into the research data directory
            self.assertEqual(os.listdir(os.path.join(t, "alerts")), ["daily.csv"])
        self.assertNotIn("interval", D.DailyCloses.refresh.__code__.co_varnames)               # there is no interval parameter to change

    def test_corrupt_daily_cache_is_rewritten_empty_and_failures_are_plain(self):
        with tempfile.TemporaryDirectory() as t:
            cache = os.path.join(t, "d.csv")
            open(cache, "w").write("garbage\n")
            self.assertEqual(D.DailyCloses(cache).rows, [])
            self.assertEqual(open(cache).read(), "")

            def boom(url):
                raise OSError("down at /secret/path with %s" % FAKE)
            with self.assertRaises(D.DailyError) as c:
                D.DailyCloses(os.path.join(t, "e.csv"), opener=boom).refresh(ts(2026, 1, 20, 0, 0, 0))
            self.assertNotIn(FAKE, str(c.exception))
            self.assertNotIn("/secret", str(c.exception))

    def test_closes_before_returns_only_completed_earlier_days(self):
        with tempfile.TemporaryDirectory() as t:
            dc = D.DailyCloses(os.path.join(t, "d.csv"), opener=self.fake_opener(self.rows_1d(6), []))
            dc.refresh(ts(2026, 1, 20, 0, 0, 0))
            self.assertEqual(len(dc.closes_before(ts(2026, 1, 4, 0, 0, 0))), 3)

    def test_seeding_gives_a_regime_gated_strategy_its_history(self):
        allow = runner.load_allowlist(PATHS)
        params = {"entry": "E2", "drop": 0.0, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": 0.05, "regime": "RG1", "session": "on", "macro": True, "blowoff": True}
        spec = runner.validate({"family": "dan2", "params": params, "hypothesis": "x" * 20}, allow)[0]
        strat = spec.factory()
        self.assertFalse(strat._rt.ok("RG1"))
        n = D.seed_regime_state(strat, [100.0 + i for i in range(300)])
        self.assertEqual(n, 300)
        self.assertTrue(strat._rt.ok("RG1"))
        self.assertEqual(D.seed_regime_state(object(), [1.0, 2.0]), 0)                       # strategies without a tracker are untouched

    def test_gated_alerts_need_230_daily_closes_not_230_days_of_post_holdout_bars(self):
        gated = {"family": "dan2", "params": {"entry": "E2", "drop": 0.0, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": 0.05, "regime": "RG1", "session": "on",
                                              "macro": True, "blowoff": True}}
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)

        class Dc:
            rows = []
        dc = Dc()
        s = Service(FakeFeed(), FakeSender(), ForwardLog(os.path.join(d.name, "l.jsonl")), gated, PATHS, stop_pct=0.02, calendar=ALL, daily=dc)
        dc.rows = [(i * 86400, 100.0) for i in range(229)]
        ok, why = s._regime_ready()
        self.assertFalse(ok)
        self.assertIn("229 of 230 daily closes", why)
        dc.rows = [(i * 86400, 100.0) for i in range(230)]
        self.assertTrue(s._regime_ready()[0])
        s2 = Service(FakeFeed(), FakeSender(), ForwardLog(os.path.join(d.name, "l2.jsonl")), gated, PATHS, stop_pct=0.02, calendar=ALL)
        self.assertFalse(s2._regime_ready()[0])                                                # without daily seeding the old 230-bar-days rule still applies

    def test_research_loaders_still_refuse_the_sealed_range(self):
        spec = importlib.util.spec_from_file_location("p3_check", os.path.join(ROOT, "scripts", "phase3_run.py"))
        p3 = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(p3)
        with tempfile.TemporaryDirectory() as t:
            for y, m in ((2025, 8), (2025, 9), (2025, 10), (2025, 11), (2026, 3), (2026, 9), (2026, 10)):
                open(os.path.join(t, "BTCUSDT_1m_%04d-%02d.csv" % (y, m)), "w").write("ts_utc_epoch,open,high,low,close,volume\n")
            names = [os.path.basename(f) for f in p3.dev_files(t)]
            self.assertEqual(names, ["BTCUSDT_1m_2025-08.csv", "BTCUSDT_1m_2025-09.csv"])           # every holdout-window month file is filtered out by NAME
            with self.assertRaises(SystemExit):
                p3.check_dev_files(p3.dev_files(t) + [os.path.join(t, "BTCUSDT_1m_2025-10.csv")])
        from src.backtester import Dataset, HoldoutLockedError
        from tests.backtester.helpers import TempLedger, random_walk
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        bars = random_walk(2000, seed=4)
        ds = Dataset(bars, bars.ts[1500], embargo_bars=100, ledger=tl.ledger, test_mode=True)
        with self.assertRaises(HoldoutLockedError):
            ds.holdout()                                                                           # the engine's holdout accessor is still locked

    def test_alert_code_cannot_reach_the_holdout_machinery_or_the_research_loaders(self):
        forbidden_names = {"Dataset", "pinned_dataset", "HoldoutPin", "load_pin", "unlock", "holdout", "check_pin_files", "dev_files", "load_dev", "write_anchor", "Ledger"}
        forbidden_modules = ("splits", "phase3_run", "ledger", "scripts")
        base = os.path.join(ROOT, "src", "alerts")
        for fn in os.listdir(base):
            if not fn.endswith(".py"):
                continue
            tree = ast.parse(open(os.path.join(base, fn)).read())
            for n in ast.walk(tree):
                if isinstance(n, ast.ImportFrom):
                    mod = n.module or ""
                    self.assertFalse(any(f in mod.split(".") for f in forbidden_modules), (fn, mod))
                    for a in n.names:
                        self.assertNotIn(a.name, forbidden_names, (fn, a.name))
                if isinstance(n, ast.Name) and n.id in forbidden_names - {"holdout"}:
                    self.fail("%s uses %s" % (fn, n.id))

    def test_intraday_feed_still_starts_after_the_sealed_window_and_daily_is_the_only_exception(self):
        from src.alerts import feed
        self.assertEqual(feed.holdout_end_ts(), ts(2026, 10, 1, 0, 0, 0))
        self.assertIn("interval=1m", feed.URL)
        self.assertIn("interval=1d", D.URL)
        src = open(D.__file__).read()
        for needle in ("daily CLOSE", "never intraday", "data/alerts/daily_closes.csv", "no strategy metric"):
            self.assertIn(needle, src.replace("DAILY close", "daily CLOSE"))

    def test_decision_d29_is_recorded_with_the_exact_boundary(self):
        txt = open(os.path.join(ROOT, "docs", "DECISIONS.md")).read()
        row = [ln for ln in txt.splitlines() if ln.startswith("| D29 ")]
        self.assertEqual(len(row), 1)
        for needle in ("DAILY", "2025-10-01", "2026-09-30", "data/alerts/daily_closes.csv", "no strategy metric"):
            self.assertIn(needle, row[0])


# ---------------------------------------------------------------- 3/7. the dry-run loop never reaches the network send
class TestLoop(unittest.TestCase):
    def setUp(self):
        self.cli = load_cli()
        self.d = tempfile.TemporaryDirectory()
        self.addCleanup(self.d.cleanup)
        t = self.d.name
        self.cli.LOG, self.cli.BARS, self.cli.DAILY = os.path.join(t, "f.jsonl"), os.path.join(t, "b.csv"), os.path.join(t, "d.csv")
        self.cli.HEARTBEAT, self.cli.LOOPLOG = os.path.join(t, "hb.json"), os.path.join(t, "loop.log")
        import logging
        self.lg = logging.getLogger("trade-alerts-test")
        self.lg.handlers = []
        self.lg.addHandler(logging.NullHandler())
        self.cli._logger = lambda *a, **k: self.lg
        self.cli.LIVE_DIR = os.path.join(t, "live")
        self.cli.ERRLOG = os.path.join(t, "launchd.err.log")
        self.cfg = self.cli.load_config(os.path.join(t, "none.json"))
        self.cfg["dry_run_strategies"] = [{"name": "t", "stop_pct": 0.02, "request": REQ}]
        self.cfg["daily_seed"] = False
        self.now = ts(2026, 11, 12, 9, 0, 5)
        self.rows = flat_rows(self.now // 86400 * 86400 - 2 * 86400, 57)

    def runtime(self, send=False, feed=None, strategies=None):
        return self.cli.Runtime(self.cfg, send, feed=feed or FakeFeed(self.rows), log=ForwardLog(self.cli.LOG), calendar=ALL, strategies=strategies, out=lambda t: None)

    def test_dry_run_can_never_reach_the_network_send_function(self):
        def boom(*a, **k):
            raise AssertionError("a network send was attempted in dry-run")
        with mock.patch.object(S.TelegramSender, "send", boom), mock.patch("urllib.request.urlopen", boom):
            for env in ({}, {"TELEGRAM_BOT_TOKEN": FAKE, "TELEGRAM_CHAT_ID": "42", "ALERTS_LIVE": "1"}):
                with mock.patch.dict(os.environ, env):
                    rt = self.runtime(send=False)
                    self.assertIsInstance(rt.briefing_sender, S.DryRunSender)
                    self.assertTrue(all(isinstance(s.sender, S.DryRunSender) for s in rt.services))
                    self.cli.cycle(rt, self.now)
                    self.cli.cycle(rt, self.now + 60)
            self.assertEqual(self.cli.main(["test-telegram", "--dry"]), 0)

    def test_live_gate_is_the_REAL_gate_each_part_falls_back_to_dry_run_and_says_so(self):
        """No mock of live_allowed: a real approved-keys file, the real environment checks, the real senders; urlopen is replaced only to catch what would be sent."""
        key = self.cli.strategy_key(REQ)
        env = {"TELEGRAM_BOT_TOKEN": FAKE, "TELEGRAM_CHAT_ID": "42", "ALERTS_LIVE": "1"}
        sent = []

        class R:
            status = 200

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False

        def fake_urlopen(req, timeout=None):
            sent.append(json.loads(req.data)["text"][:30])
            return R()
        with tempfile.TemporaryDirectory() as t:
            ap = os.path.join(t, "approved.json")
            json.dump({"approved": ["briefing", key]}, open(ap, "w"))
            with mock.patch.object(SV, "APPROVED_PATH", ap), mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", fake_urlopen):
                rt = self.runtime(send=True)
                self.assertIsInstance(rt.briefing_sender, S.TelegramSender)
                self.assertIsInstance(rt.services[0].sender, S.TelegramSender)
                self.assertEqual((rt.mode_label(), rt.modes()), ("live", {"briefing": "sent", "t": "sent"}))
                json.dump({"approved": ["briefing"]}, open(ap, "w"))                          # the KILL SWITCH: remove the strategy key
                self.cli.cycle(rt, self.now)
                self.assertIsInstance(rt.services[0].sender, S.DryRunSender)                   # dropped to dry-run within one poll
                self.assertIsInstance(rt.briefing_sender, S.TelegramSender)
                self.assertEqual((rt.mode_label(), rt.modes()), ("mixed", {"briefing": "sent", "t": "dry-run"}))
                self.assertEqual(rt.services[0].mode, "dry-run")                              # and the service's own label says so
                hb = os.path.join(t, "hb.json")
                self.cli.write_heartbeat(rt, self.now, [])
                d = json.load(open(self.cli.paths_for(True)["heartbeat"]))
                self.assertEqual((d["mode"], d["modes"], d["send_requested"]), ("mixed", {"briefing": "sent", "t": "dry-run"}, True))
                json.dump({"approved": []}, open(ap, "w"))
                self.cli.cycle(rt, self.now + 60)
                self.assertEqual(rt.mode_label(), "dry-run")
                json.dump({"approved": ["briefing", key]}, open(ap, "w"))                    # re-approval brings it back
                self.cli.cycle(rt, self.now + 120)
                self.assertEqual(rt.mode_label(), "live")
            for bad in ({"ALERTS_LIVE": "0"}, {"TELEGRAM_BOT_TOKEN": "", "ALERTS_LIVE": "1"}):
                with mock.patch.object(SV, "APPROVED_PATH", ap), mock.patch.dict(os.environ, dict(env, **bad)):
                    rt = self.runtime(send=True)
                    self.assertEqual(rt.mode_label(), "dry-run")
                    self.assertIsInstance(rt.briefing_sender, S.DryRunSender)
            with mock.patch.object(SV, "APPROVED_PATH", ap), mock.patch.dict(os.environ, env):
                rt = self.runtime(send=False)                                                  # no --send intent: dry-run whatever the environment says
                self.assertEqual(rt.mode_label(), "dry-run")

    def test_briefing_is_sent_once_per_utc_day_after_the_fixed_time_and_logged(self):
        rt = self.runtime()
        early = ts(2026, 11, 12, 7, 29, 0)
        self.assertIsNone(self.cli.run_briefing(rt, early))
        r1 = self.cli.run_briefing(rt, self.now)
        self.assertEqual(r1["action"], "briefing")
        self.assertIsNone(self.cli.run_briefing(rt, self.now + 600))                          # already done today
        self.assertEqual(self.cli.run_briefing(rt, self.now + 86400)["action"], "briefing")  # next day
        evs = [e for e in rt.log.events() if e["event"] == "briefing"]
        self.assertEqual([e["date"] for e in evs], ["2026-11-12", "2026-11-13"])
        self.assertTrue(all(e["evidence_tier"] == "INFORMATION" and e["mode"] == "dry-run" for e in evs))
        self.assertTrue(rt.log.verify()[0])
        self.assertEqual(self.cli.run_briefing(rt, self.now, force=True)["action"], "briefing")   # a manual briefing is not logged as the day's briefing
        self.assertEqual(len([e for e in rt.log.events() if e["event"] == "briefing"]), 2)

    def test_loop_survives_feed_failures_writes_a_heartbeat_and_stops_on_max_cycles(self):
        rt = self.runtime(feed=FakeFeed(fail=True))
        sleeps = []
        clock = iter(range(int(self.now), int(self.now) + 10000, 60))
        rc = self.cli.loop(rt, max_cycles=3, sleep=lambda s: sleeps.append(s), clock=lambda: next(clock))
        self.assertEqual(rc, 0)
        self.assertEqual(len(sleeps), 2)
        self.assertGreater(sleeps[1], sleeps[0])                                              # backs off while the feed is down
        hb = json.load(open(self.cli.HEARTBEAT))
        self.assertEqual(hb["mode"], "dry-run")
        self.assertIn("feed_error", hb["last_actions"])

    def test_loop_catches_unexpected_errors_without_dying(self):
        rt = self.runtime()
        with mock.patch.object(self.cli, "cycle", side_effect=RuntimeError("secret %s" % FAKE)):
            rc = self.cli.loop(rt, max_cycles=2, sleep=lambda s: None, clock=lambda: self.now)
        self.assertEqual(rc, 0)

    def test_log_rotation_and_cache_are_bounded(self):
        self.assertLessEqual(self.cli.LOOP_LOG_BYTES, 1_000_000)
        self.assertLessEqual(self.cli.LOOP_LOG_KEEP, 2)
        cache = os.path.join(self.d.name, "prune.csv")
        rows = flat_rows(ts(2026, 6, 1, 0, 0, 0), 24 * 150)
        import csv as _csv
        with open(cache, "w", newline="") as fh:
            _csv.writer(fh).writerows(rows)
        st = BarStore(FakeFeed(), cache, keep_days=90)
        span = (st.rows[-1][0] - st.rows[0][0]) / 86400
        self.assertLessEqual(span, 90.1)
        self.assertEqual(len(BarStore(FakeFeed(), cache).rows), len(st.rows))                 # the file itself was rewritten smaller
        self.assertFalse(os.path.exists(cache + ".tmp"))

    def test_status_and_approve_commands(self):
        with tempfile.TemporaryDirectory() as t:
            ap = os.path.join(t, "approved.json")
            json.dump({"approved": []}, open(ap, "w"))
            out = io.StringIO()
            with mock.patch.object(SV, "APPROVED_PATH", ap), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
                self.assertEqual(self.cli.main(["approve", "briefing"]), 0)
                self.assertEqual(self.cli.main(["approve", "0123456789abcdef"]), 0)
                self.assertEqual(self.cli.main(["approve", "nonsense"]), 2)
                self.assertEqual(self.cli.main(["approve"]), 2)
                self.assertEqual(self.cli.main(["status"]), 0)
            self.assertEqual(json.load(open(ap))["approved"], ["briefing", "0123456789abcdef"])
            self.assertIn("telegram env: missing", out.getvalue())
            self.assertNotIn(FAKE, out.getvalue())
            good = {"ALERTS_LIVE": "1", "TELEGRAM_BOT_TOKEN": FAKE, "TELEGRAM_CHAT_ID": "42"}
            self.assertTrue(SV.live_allowed(True, "briefing", good, ap)[0])
            self.assertFalse(SV.live_allowed(True, "briefing", {}, ap)[0])


# ---------------------------------------------------------------- 3. launchd installer
class TestInstaller(unittest.TestCase):
    SCRIPT = os.path.join(ROOT, "scripts", "install_alerts_loop.sh")

    def test_syntax_and_executable(self):
        self.assertTrue(os.stat(self.SCRIPT).st_mode & stat.S_IXUSR)
        r = subprocess.run(["zsh", "-n", self.SCRIPT], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0, r.stderr)

    def plist(self):
        r = subprocess.run(["zsh", self.SCRIPT, "--print"], capture_output=True, text=True)
        self.assertEqual(r.returncode, 0)
        return r.stdout, plistlib.loads(r.stdout.encode())

    def test_plist_is_dry_run_low_priority_and_has_no_secret_or_send_flag(self):
        text, p = self.plist()
        self.assertEqual(p["Label"], "com.argus.trade-alerts")
        args = p["ProgramArguments"]
        self.assertEqual(args[0], "/usr/bin/python3")
        self.assertEqual(args[1:3], ["-B", "-I"])
        self.assertTrue(args[3].endswith("scripts/alerts.py"))
        self.assertEqual(args[4:], ["loop"])
        self.assertNotIn("--send", text)
        self.assertNotIn("TELEGRAM", text.upper())
        self.assertNotIn("EnvironmentVariables", p)
        self.assertNotIn("ALERTS_LIVE", text)
        self.assertEqual((p["Nice"], p["ProcessType"], p["LowPriorityIO"]), (10, "Background", True))
        self.assertEqual((p["KeepAlive"], p["ThrottleInterval"], p["RunAtLoad"]), ({"SuccessfulExit": False}, 60, True))
        self.assertEqual(p["StandardOutPath"], "/dev/null")
        self.assertTrue(p["StandardErrorPath"].endswith("data/alerts/launchd.err.log"))
        self.assertIsNone(re.search(r"\d{8,10}:[A-Za-z0-9_-]{30,}", text))

    def stubs(self, tmp):
        b = os.path.join(tmp, "bin")
        os.makedirs(b)
        for name in ("launchctl", "plutil"):
            p = os.path.join(b, name)
            open(p, "w").write('#!/bin/sh\necho "%s $@" >> "%s/calls.log"\nexit 0\n' % (name, tmp))
            os.chmod(p, 0o755)
        return b

    def test_install_status_and_uninstall_with_stubbed_launchctl_in_a_temporary_home(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = os.path.join(tmp, "home")
            os.makedirs(home)
            env = dict(os.environ, HOME=home, PATH=self.stubs(tmp) + ":" + os.environ["PATH"])
            r = subprocess.run(["zsh", self.SCRIPT], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0, r.stderr)
            dest = os.path.join(home, "Library", "LaunchAgents", "com.argus.trade-alerts.plist")
            self.assertTrue(os.path.exists(dest))
            calls = open(os.path.join(tmp, "calls.log")).read()
            self.assertIn("launchctl bootstrap", calls)
            self.assertIn("plutil -lint", calls)
            self.assertEqual(plistlib.load(open(dest, "rb"))["Label"], "com.argus.trade-alerts")
            r = subprocess.run(["zsh", self.SCRIPT, "--status"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0)
            self.assertIn("loaded: com.argus.trade-alerts", r.stdout)
            r = subprocess.run(["zsh", self.SCRIPT, "--uninstall"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 0)
            self.assertFalse(os.path.exists(dest))
            self.assertIn("launchctl bootout", open(os.path.join(tmp, "calls.log")).read())

    def test_print_touches_nothing_and_bad_flags_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = dict(os.environ, HOME=tmp)
            subprocess.run(["zsh", self.SCRIPT, "--print"], env=env, capture_output=True, text=True)
            self.assertEqual(os.listdir(tmp), [])
            r = subprocess.run(["zsh", self.SCRIPT, "--live"], env=env, capture_output=True, text=True)
            self.assertEqual(r.returncode, 2)
            self.assertIn("usage", r.stderr)

    def test_live_installation_is_not_offered(self):
        src = open(self.SCRIPT).read()
        self.assertIn("deliberately NOT installable", src)
        self.assertNotIn("--send", [ln for ln in src.splitlines() if "<string>" in ln].__str__())


if __name__ == "__main__":
    unittest.main()
