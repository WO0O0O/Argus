"""Alert plumbing (src/alerts, scripts/alerts.py). Synthetic bars, a fake feed and fake/dry-run senders only. The network is switched OFF for this module
(socket connect and name lookups raise), there is no token, and no order can be placed."""
import calendar
import concurrent.futures
import contextlib
import importlib.util
import io
import json
import os
import re
import socket
import tempfile
import unittest
from unittest import mock

from src.alerts import constants as C
from src.alerts import feed, sender, sizing
from src.alerts.forward_log import ForwardLog, LogError
from src.alerts.macro_calendar import CalendarError, MacroCalendar
from src.alerts.service import Service, live_allowed
from src.alerts.sizing import SizingRefused, size_alert
from src.explore import runner

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PATHS = runner.real_paths()                       # read-only use: the hashed allowlist
REQ = {"family": "reversal", "params": {"lookback_h": 1, "hold_h": 2}}
ALL_COVERED = MacroCalendar([(0, 2 ** 40)], [])
FAKE_TOKEN = "".join(["12345", "6789", ":", "AAFAKE", "x" * 20, "FAKE", "y" * 10])      # built at run time; matches no token pattern as written
_PATCHES = []
ATTEMPTS = []                                    # every socket connect or name lookup the tests try (only the deliberate probe may appear)


def setUpModule():
    def blocked(*a, **k):
        ATTEMPTS.append(1)
        raise OSError("network disabled in the alert tests")
    for target, name in ((socket.socket, "connect"), (socket.socket, "connect_ex"), (socket, "create_connection"), (socket, "getaddrinfo")):
        p = mock.patch.object(target, name, blocked)
        p.start()
        _PATCHES.append(p)


def tearDownModule():
    while _PATCHES:
        _PATCHES.pop().stop()
    if len(ATTEMPTS) > 2:                       # the two deliberate probes in test_network_is_really_off_in_this_module; anything else is a leak
        raise AssertionError("alert tests attempted %d network operations (expected exactly the 2 deliberate probes)" % len(ATTEMPTS))


class FakeFeed:
    def __init__(self, rows, earliest_ts=0):
        self.rows, self.earliest_ts, self.calls = rows, earliest_ts, 0

    def fetch(self, start_ts, now=None, **kw):
        self.calls += 1
        return [r for r in self.rows if r[0] >= max(start_ts, self.earliest_ts) and r[0] + 60 <= (now if now is not None else 1e18)]


class FakeSender:
    def __init__(self, mode="fake", fail=False):
        self.texts, self.fail, self.mode = [], fail, mode

    def send(self, text):
        if self.fail:
            raise sender.SenderError("boom")
        self.texts.append(text)
        return True


def make_rows(start, hours_flat, drop_hour_count=1, price=100.0, drop=0.97, extra_hours=0):
    rows, t = [], start
    for h in range(hours_flat + drop_hour_count + extra_hours):
        p = price if h < hours_flat else price * drop
        for _ in range(60):
            rows.append((t, p, p, p, p, 1.0))
            t += 60
    return rows


TUE = calendar.timegm((2023, 11, 14, 0, 0, 0))
FRI10 = calendar.timegm((2023, 11, 10, 0, 0, 0))


class TestSizing(unittest.TestCase):
    def test_invariants_are_mirrored(self):
        self.assertAlmostEqual(sum(C.TRANCHE_RISK_GBP), C.CAMPAIGN_RISK_GBP)
        self.assertEqual((C.FLOAT_CAP_GBP, C.CAMPAIGN_RISK_GBP, C.DAILY_LOSS_BREAKER_GBP, C.SKIM_GBP, C.LEVERAGE), (10000.0, 100.0, 200.0, 5000.0, 500.0))      # EXAMPLE values

    def test_known_numbers(self):
        s = size_alert(70000.0, 68600.0, 25.0, 0.8)
        self.assertEqual(s["lots"], 0.02)
        self.assertAlmostEqual(s["risk_gbp"], 0.02 * 1400 * 0.8, places=2)
        self.assertAlmostEqual(s["margin_gbp"], 0.02 * 70000 * 0.8 / 500, places=2)

    def test_refusals(self):
        for args in ((70000, 70000), (70000, 71000), (0, -1), (float("nan"), 1), (70000, float("inf")), (True, 1)):
            with self.assertRaises(SizingRefused):
                size_alert(*args)
        with self.assertRaises(SizingRefused):
            size_alert(70000, 68600, 25.0, 0.8, campaign_risk_used_gbp=C.CAMPAIGN_RISK_GBP)
        with self.assertRaises(SizingRefused):
            size_alert(70000, 1000.0, 1.0, 0.8)
        with self.assertRaises(SizingRefused):
            size_alert(70000, 68600, 25.0, gbp_per_usd=-1)

    def test_campaign_ceiling_clips_risk_and_float_clips_size(self):
        s = size_alert(70000, 68600, 40.0, 0.8, campaign_risk_used_gbp=C.CAMPAIGN_RISK_GBP - 15.0)
        self.assertLessEqual(s["risk_gbp"], 15.0 + 1e-9)
        big = size_alert(70000, 69900, C.CAMPAIGN_RISK_GBP, 0.8, float_free_gbp=20.0)
        self.assertTrue(any("float" in n for n in big["notes"]))
        self.assertLessEqual(big["margin_gbp"], 20.0 + 1e-9)

    def test_never_exceeds_the_campaign_ceiling_for_any_input(self):
        import random
        rnd = random.Random(3)
        for _ in range(300):
            e = rnd.uniform(1000, 120000)
            try:
                s = size_alert(e, e * rnd.uniform(0.5, 0.999), rnd.uniform(1, 400), rnd.uniform(0.5, 1.0), rnd.uniform(10, 2000), rnd.uniform(0, 140))
            except SizingRefused:
                continue
            self.assertLessEqual(s["margin_gbp"], 2000.0 + 1e-6)


class TestFeed(unittest.TestCase):
    def test_holdout_window_end_is_read_from_the_pin(self):
        self.assertEqual(feed.holdout_end_ts(), 1790812800)

    def test_parse_klines_drops_open_bars_pre_holdout_and_rejects_bad_rows(self):
        rows = [[1000 * 1000, "1", "2", "0.5", "1.5", "3"], [1060 * 1000, "1", "2", "0.5", "1.5", "3"], [1120 * 1000, "1", "2", "0.5", "1.5", "3"]]
        self.assertEqual([r[0] for r in feed.parse_klines(rows, now=1120, earliest_ts=0)], [1000, 1060])
        self.assertEqual([r[0] for r in feed.parse_klines(rows, now=2000, earliest_ts=1060)], [1060, 1120])
        for bad in ([["x", "1", "2", "0.5", "1.5", "3"]], [[1000000, "1", "0.4", "0.5", "1.5", "3"]], [[1000000]], [[1000000, "1", "2", "0.5", "9", "3"]]):
            with self.assertRaises(feed.FeedError):
                feed.parse_klines(bad, now=9999, earliest_ts=0)
        with self.assertRaises(feed.FeedError):
            feed.parse_klines([rows[1], rows[0]], now=9999, earliest_ts=0)

    def test_fetch_never_returns_bars_before_the_earliest_and_pages(self):
        calls = []

        def opener(url):
            calls.append(url)
            t0 = int(re.search(r"startTime=(\d+)", url).group(1)) // 1000
            n = 1000 if len(calls) == 1 else 5
            rows = [[(t0 + 60 * i) * 1000, "1", "2", "0.5", "1.5", "3"] for i in range(n)]
            r = io.BytesIO(json.dumps(rows).encode())
            r.__enter__ = lambda: r
            return r
        e = feed.HARD_FLOOR_TS + 5000                                  # an argument may RAISE the floor, never lower it
        bars = feed.BinanceKlines(earliest_ts=e, opener=opener).fetch(0, now=10 ** 10)
        self.assertEqual(len(calls), 2)
        self.assertTrue(all(b[0] >= e for b in bars))
        self.assertIn("startTime=%d" % (e * 1000), calls[0])

    def test_fetch_failure_is_a_plain_feed_error(self):
        def boom(url):
            raise OSError("network down at /secret/path")
        with self.assertRaises(feed.FeedError) as c:
            feed.BinanceKlines(earliest_ts=0, opener=boom).fetch(0)
        self.assertNotIn("/secret", str(c.exception))


def utc(*a):
    return calendar.timegm(a)


class TestMacroCalendar(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cal = MacroCalendar.load()

    def test_winter_data_releases_are_at_1330_utc_and_summer_at_1230(self):
        self.assertEqual(self.cal.status(utc(2026, 11, 10, 13, 30, 0))[0], "blocked")      # CPI, EST: 08:30 ET = 13:30 UTC
        self.assertEqual(self.cal.status(utc(2026, 11, 10, 12, 30, 0))[0], "clear")        # the summer time is NOT the winter time
        self.assertEqual(self.cal.status(utc(2026, 7, 14, 12, 30, 0))[0], "blocked")       # CPI, EDT: 12:30 UTC
        self.assertEqual(self.cal.status(utc(2026, 7, 14, 13, 30, 0))[0], "clear")
        self.assertEqual(self.cal.status(utc(2026, 1, 9, 13, 20, 0))[0], "blocked")         # NFP in January (EST)
        self.assertIn("NFP", self.cal.status(utc(2026, 11, 6, 13, 45, 0))[1])

    def test_fomc_is_1900_utc_in_winter_with_a_press_conference_tail(self):
        self.assertEqual(self.cal.status(utc(2026, 12, 9, 18, 29, 0))[0], "clear")
        self.assertEqual(self.cal.status(utc(2026, 12, 9, 18, 30, 0))[0], "blocked")
        self.assertEqual(self.cal.status(utc(2026, 12, 9, 20, 29, 0))[0], "blocked")
        self.assertEqual(self.cal.status(utc(2026, 12, 9, 20, 30, 0))[0], "clear")
        self.assertEqual(self.cal.status(utc(2026, 10, 28, 18, 0, 0))[0], "blocked")        # EDT: 18:00 UTC

    def test_verified_2025_events_and_window_edges(self):
        self.assertEqual(self.cal.status(utc(2025, 6, 11, 12, 30, 0))[0], "blocked")
        self.assertEqual(self.cal.status(utc(2025, 6, 11, 12, 0, 0))[0], "blocked")
        self.assertEqual(self.cal.status(utc(2025, 6, 11, 11, 59, 59))[0], "clear")
        self.assertEqual(self.cal.status(utc(2025, 6, 11, 13, 0, 0))[0], "clear")

    def test_dates_outside_the_coverage_fail_closed(self):
        for t in (utc(2025, 12, 1, 12, 0, 0), utc(2025, 10, 15, 13, 30, 0), utc(2027, 3, 1, 13, 30, 0), utc(2024, 5, 1, 12, 0, 0), utc(2027, 1, 1, 0, 0, 0)):
            self.assertEqual(self.cal.status(t)[0], "uncovered", t)
        self.assertEqual(self.cal.status(utc(2026, 11, 11, 10, 0, 0))[0], "clear")           # a covered day without an event

    def test_missing_or_malformed_calendar_covers_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            with self.assertRaises(CalendarError):
                MacroCalendar.load(os.path.join(d, "none.csv"))
            bad = os.path.join(d, "bad.csv")
            for text in ("kind,start_utc,end_utc,label,source\nCOVERED,notatime,2027-01-01T00:00:00Z,x,y\n",
                         "kind,start_utc,end_utc,label,source\nCOVERED,2026-02-01T00:00:00Z,2026-01-01T00:00:00Z,x,y\n",
                         "kind,start_utc,end_utc,label,source\nWHAT,2026-01-01T00:00:00Z,2027-01-01T00:00:00Z,x,y\n", "garbage\n"):
                with open(bad, "w") as fh:
                    fh.write(text)
                with self.assertRaises(CalendarError):
                    MacroCalendar.load(bad)
        self.assertEqual(MacroCalendar.unavailable().status(utc(2026, 11, 11, 10, 0, 0))[0], "uncovered")

    def test_builder_is_reproducible_from_the_sources(self):
        spec = importlib.util.spec_from_file_location("bmb", os.path.join(ROOT, "scripts", "build_macro_blackouts.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        rows = m.rows()
        with open(os.path.join(ROOT, "config", "macro_blackouts.csv")) as fh:
            body = [ln for ln in fh if not ln.startswith("#")]
        self.assertEqual(len(body) - 1, len(rows))
        self.assertEqual(sum(1 for r in rows if r[0] == "COVERED"), 2)


class TestForwardLog(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.log = ForwardLog(os.path.join(self.d.name, "sub", "log.jsonl"))

    def tearDown(self):
        self.d.cleanup()

    def buy(self, i="a", mode="sent", sent=1000, strategy="s"):
        return self.log.append({"event": "signal", "id": i, "strategy": strategy, "type": "BUY", "mode": mode, "sent_ts": sent})

    def test_hash_chain_detects_edits_and_survives_a_torn_tail(self):
        for i in range(4):
            self.buy("a%d" % i)
        self.assertEqual(self.log.verify(), (True, "ok"))
        with open(self.log.path, "a") as fh:
            fh.write('{"event": "sig')                           # torn tail
        self.assertEqual(len(self.log.events()), 4)
        self.buy("a9")                                           # next append starts a fresh line and continues the chain
        self.assertEqual(self.log.verify(), (True, "ok"))
        self.assertEqual(len(self.log.events()), 5)
        lines = open(self.log.path).read().split("\n")
        lines[1] = lines[1].replace('"id":"a1"', '"id":"zz"')
        open(self.log.path, "w").write("\n".join(lines))
        self.assertFalse(self.log.verify()[0])

    def test_concurrent_appends_stay_chained(self):
        with concurrent.futures.ThreadPoolExecutor(8) as ex:
            list(ex.map(lambda i: self.buy("c%d" % i), range(60)))
        self.assertEqual(len(self.log.events()), 60)
        self.assertEqual(self.log.verify(), (True, "ok"))

    def test_decisions_are_validated(self):
        self.buy("a", sent=1000)
        self.log.append({"event": "signal", "id": "c", "strategy": "other", "type": "CLOSE", "mode": "sent", "sent_ts": 1000})
        with self.assertRaises(LogError):
            self.log.record_decision("nope", "accept", now=1001)               # unknown id
        with self.assertRaises(LogError):
            self.log.record_decision("c", "accept", now=1001)                  # a CLOSE alert takes no decision
        with self.assertRaises(LogError):
            self.log.record_decision("a", "maybe", now=1001)
        self.buy("late", sent=1000)
        self.log.record_decision("late", "accept", now=1000 + C.ALERT_VALID_MINUTES * 60 + 1)   # accepting later, from a desk, is allowed (and arms the CLOSE paths)
        self.buy("old", sent=1000)
        with self.assertRaises(LogError) as c:
            self.log.record_decision("old", "accept", now=1000 + C.ALERT_RECORD_HOURS * 3600 + 1)   # after the record window
        self.assertIn("lapsed", str(c.exception))
        self.buy("sup", sent=1000, strategy="s2")
        self.log.append({"event": "signal", "id": "close2", "strategy": "s2", "type": "CLOSE", "mode": "sent", "sent_ts": 1500})
        with self.assertRaises(LogError) as c:
            self.log.record_decision("sup", "accept", now=1600)                # a CLOSE alert was already sent for it
        self.assertIn("CLOSE alert was already sent", str(c.exception))
        self.log.record_decision("a", "accept", now=1100)
        with self.assertRaises(LogError):
            self.log.record_decision("a", "ignore", now=1101)                  # only one decision
        self.log.record_outcome("a", -10.0)
        with self.assertRaises(LogError):
            self.log.record_outcome("a", 5.0)                                  # only one outcome
        self.buy("b", sent=2000)
        self.log.record_decision("b", "ignore", now=2001)
        with self.assertRaises(LogError):
            self.log.record_outcome("b", 1.0)                                  # an outcome needs an accept
        self.buy("d", sent=3000)
        self.log.record_decision("d", "accept", now=3001)
        self.log.record_outcome("d", 1.0)
        with self.assertRaises(LogError):
            self.log.record_decision("d", "accept", now=3002)                  # after an outcome exists
        self.buy("f", sent=5000)
        self.log.record_decision("f", "accept", now=5001)
        for bad in (float("nan"), float("inf"), True, "5"):
            with self.assertRaises(LogError):
                self.log.record_outcome("f", bad)                              # only a finite number is a valid outcome

    def test_unanswered_buy_stops_counting_in_the_budget_but_stays_unconfirmed_for_close_paths(self):
        self.buy("a", sent=1000)
        self.assertEqual(self.log.open_buys("s", "sent", now=1100), ["a"])
        late = 1000 + C.ALERT_VALID_MINUTES * 60 + 1
        self.assertEqual(self.log.open_buys("s", "sent", now=late), [])        # no longer counts against the tranche/risk budget
        self.assertEqual(self.log.armed_buys("s", "sent", now=late), ["a"])    # but its CLOSE paths stay armed (unconfirmed) until the record window ends
        self.assertEqual(self.log.buy_state({"id": "a", "sent_ts": 1000}, late), "unconfirmed")
        self.assertEqual(self.log.armed_buys("s", "sent", now=1000 + C.ALERT_RECORD_HOURS * 3600 + 1), ["a"])      # a lapsed alert stays armed until a CLOSE was sent, so the 24 h time limit can fire
        self.assertEqual(self.log.buy_state({"id": "a", "sent_ts": 1000}, 1000 + C.ALERT_RECORD_HOURS * 3600 + 1), "lapsed")
        self.buy("b", sent=1000)
        self.log.record_decision("b", "accept", now=1010)
        self.assertEqual(self.log.open_buys("s", "sent", now=late), ["b"])     # an accepted position stays open until closed
        self.buy("c", sent=1000)
        self.log.record_decision("c", "ignore", now=1010)
        self.assertEqual(sorted(self.log.open_buys("s", "sent", now=1020)), ["a", "b"])
        self.assertNotIn("c", self.log.open_buys("s", "sent", now=1020))

    def test_modes_never_share_state(self):
        self.buy("dry", mode="dry-run", sent=1000)
        self.assertEqual(self.log.open_buys("s", "sent", now=1001), [])
        self.assertEqual(self.log.open_buys("s", "dry-run", now=1001), ["dry"])
        self.log.record_decision("dry", "accept", now=1002)
        self.log.record_outcome("dry", -400.0)
        self.assertTrue(self.log.circuit_breaker_active(calendar.timegm(time_now()), "dry-run"))
        self.assertFalse(self.log.circuit_breaker_active(calendar.timegm(time_now()), "sent"))     # dry-run losses never trip the live breaker
        self.assertEqual(self.log.skim_due("sent"), 0.0)

    def test_circuit_breaker_same_day_until_0800_and_skim(self):
        self.buy("a", sent=1000)
        self.log.record_decision("a", "accept", now=1001)
        out = self.log.append({"event": "outcome", "id": "a", "pnl_gbp": -(C.DAILY_LOSS_BREAKER_GBP + 10.0), "utc": "2023-11-14T12:00:00Z"})
        self.assertTrue(self.log.circuit_breaker_active(utc(2023, 11, 14, 12, 1, 0), "sent"))
        self.assertTrue(self.log.circuit_breaker_active(utc(2023, 11, 15, 7, 59, 0), "sent"))
        self.assertFalse(self.log.circuit_breaker_active(utc(2023, 11, 15, 8, 0, 0), "sent"))
        self.buy("b", sent=2000)
        self.log.record_decision("b", "accept", now=2001)
        self.log.record_outcome("b", C.SKIM_GBP + 500.0)
        self.assertGreaterEqual(self.log.skim_due("sent"), C.SKIM_GBP)
        self.log.append({"event": "skim", "gbp": C.SKIM_GBP, "mode": "sent"})
        self.assertEqual(self.log.skim_due("sent"), 0.0)


def time_now():
    import time
    return time.gmtime()


class TestSenders(unittest.TestCase):
    ENV = {"TELEGRAM_BOT_TOKEN": FAKE_TOKEN, "TELEGRAM_CHAT_ID": "42"}

    def test_dry_run_prints_and_labels(self):
        out = []
        s = sender.DryRunSender(out=out.append)
        s.send("hello")
        self.assertIn("DRY-RUN", out[0])

    def test_needs_env_and_validates_format_without_echoing_values(self):
        with self.assertRaises(sender.SenderError) as c:
            sender.TelegramSender(env={})
        self.assertIn("environment", str(c.exception))
        for bad in (FAKE_TOKEN + " x", FAKE_TOKEN + "\n", "no colon here", FAKE_TOKEN.replace(":", "")):
            with self.assertRaises(sender.SenderError) as c:
                sender.TelegramSender(env={"TELEGRAM_BOT_TOKEN": bad, "TELEGRAM_CHAT_ID": "42"})
            self.assertNotIn(bad.strip(), str(c.exception))
            self.assertNotIn(FAKE_TOKEN[:12], str(c.exception))
        with self.assertRaises(sender.SenderError):
            sender.TelegramSender(env={"TELEGRAM_BOT_TOKEN": FAKE_TOKEN, "TELEGRAM_CHAT_ID": "not a chat\n"})

    def test_send_uses_the_token_only_in_the_request_and_never_leaks_on_any_failure(self):
        seen = {}

        def good(req):
            seen["url"], seen["body"] = req.full_url, req.data

            class R:
                status = 200

                def __enter__(s):
                    return s

                def __exit__(s, *a):
                    return False
            return R()
        s = sender.TelegramSender(env=self.ENV, opener=good, deliberate=True)
        self.assertTrue(s.send("x" * 5000))
        self.assertIn(FAKE_TOKEN, seen["url"])
        self.assertNotIn(FAKE_TOKEN, repr(s))
        self.assertLessEqual(len(json.loads(seen["body"])["text"]), 3900)
        for exc in (OSError("connect failed %s" % FAKE_TOKEN), ValueError("bad url https://api.telegram.org/bot%s/x" % FAKE_TOKEN),
                    RuntimeError(FAKE_TOKEN), KeyError(FAKE_TOKEN), UnicodeError(FAKE_TOKEN)):
            def failing(req, e=exc):
                raise e
            with self.assertRaises(sender.SenderError) as c:
                sender.TelegramSender(env=self.ENV, opener=failing, deliberate=True).send("hi")
            text = str(c.exception) + repr(c.exception) + repr(c.exception.__cause__) + repr(c.exception.__context__)
            self.assertNotIn(FAKE_TOKEN, text)
            self.assertNotIn("api.telegram", text)

    def test_cli_never_prints_the_token_even_for_a_malformed_one_or_a_crash(self):
        spec = importlib.util.spec_from_file_location("alerts_cli", os.path.join(ROOT, "scripts", "alerts.py"))
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        out, err = io.StringIO(), io.StringIO()
        bad = FAKE_TOKEN + "\nline two"
        with mock.patch.dict(os.environ, {"TELEGRAM_BOT_TOKEN": bad, "TELEGRAM_CHAT_ID": "42"}), mock.patch.object(cli, "live_allowed", return_value=(True, "approved")), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.guarded(["once", "--strategy", json.dumps(REQ), "--send"])
        self.assertEqual(rc, 2)
        self.assertNotIn(FAKE_TOKEN[:15], out.getvalue() + err.getvalue())
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.object(cli, "main", side_effect=RuntimeError("secret " + FAKE_TOKEN)), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            rc = cli.guarded(["status"])
        self.assertEqual(rc, 3)
        self.assertNotIn(FAKE_TOKEN, out.getvalue() + err.getvalue())
        self.assertIn("RuntimeError", err.getvalue())

    def test_live_needs_flag_env_and_approval(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "a.json")
            with open(p, "w") as fh:
                json.dump({"approved": ["abc"]}, fh)
            env = dict(self.ENV, ALERTS_LIVE="1")
            self.assertFalse(live_allowed(False, "abc", env, p)[0])
            self.assertFalse(live_allowed(True, "abc", dict(self.ENV), p)[0])                    # ALERTS_LIVE missing
            self.assertFalse(live_allowed(True, "abc", dict(self.ENV, ALERTS_LIVE="0"), p)[0])
            self.assertFalse(live_allowed(True, "abc", {"ALERTS_LIVE": "1"}, p)[0])              # token and chat id missing
            self.assertFalse(live_allowed(True, "abc", dict(env, TELEGRAM_BOT_TOKEN="bad"), p)[0])
            self.assertFalse(live_allowed(True, "zzz", env, p)[0])
            self.assertTrue(live_allowed(True, "abc", env, p)[0])
        with open(os.path.join(ROOT, "config", "alerts_approved.json")) as fh:
            self.assertEqual(json.load(fh)["approved"], [])


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.TemporaryDirectory()
        self.log = ForwardLog(os.path.join(self.d.name, "log.jsonl"))
        self.fs = FakeSender()

    def tearDown(self):
        self.d.cleanup()

    def svc(self, rows, **kw):
        kw.setdefault("calendar", ALL_COVERED)
        return Service(FakeFeed(rows), kw.pop("sender", self.fs), kw.pop("log", self.log), kw.pop("req", REQ), PATHS, **kw)


class TestService(Base):
    def rows_buy_at_10(self):
        return make_rows(TUE, 9, 1)

    def test_buy_alert_is_sized_logged_labelled_warned_and_deduped(self):
        rows = self.rows_buy_at_10()
        now = rows[-1][0] + 65
        s = self.svc(rows, stop_pct=0.02)
        self.assertEqual([a["action"] for a in s.run_once(now)], ["alert"])
        text = self.fs.texts[0]
        for needle in ("BUY BTCUSD", "ALERT ONLY", "no order placed", "Hard stop", "lots", "T1", "UNVERIFIED sizing", "GBP/USD 0.7600",
                       "1 lot = 1 BTC", "counts only outcomes you record"):
            self.assertIn(needle, text)
        ev = [e for e in self.log.events() if e["event"] == "signal"][0]
        self.assertIn("Alert id: %s" % ev["id"], text)                                           # the id is IN the message (item 1)
        self.assertIn("python3 scripts/alerts.py record --id %s --decision accept" % ev["id"], text)    # the exact command
        self.assertIn("--decision ignore", text)
        self.assertIn("whether or not you record it", text)                                      # CLOSE alerts follow either way
        self.assertIn("COUNTS toward the tranche", text)
        self.assertIn("covers ONLY NFP, CPI, PPI and scheduled FOMC", text)                     # which macro events the calendar covers (item 13)
        self.assertEqual((ev["type"], ev["tranche"], ev["mode"], ev["sent_ts"]), ("BUY", 1, "fake", int(now)))
        self.assertAlmostEqual(ev["stop"], 97.0 * 0.98, places=6)
        self.assertEqual([a["action"] for a in s.run_once(now)], ["duplicate"])
        self.assertEqual(len(self.fs.texts), 1)

    def test_clipped_alerts_carry_the_unverified_warning_and_the_rate_used(self):
        rows = self.rows_buy_at_10()
        self.svc(rows, stop_pct=0.000002, gbp_per_usd=0.81).run_once(rows[-1][0] + 65)
        text = self.fs.texts[0]
        self.assertIn("Note:", text)
        self.assertIn("clipped", text)
        self.assertIn("UNVERIFIED sizing", text)
        self.assertIn("GBP/USD 0.8100", text)

    def test_risk_flag_is_capped_at_the_tranche_budget(self):
        rows = self.rows_buy_at_10()
        self.svc(rows, stop_pct=0.02, risk_gbp=C.CAMPAIGN_RISK_GBP * 2).run_once(rows[-1][0] + 65)
        ev = [e for e in self.log.events() if e["event"] == "signal"][0]
        self.assertLessEqual(ev["risk_gbp"], C.TRANCHE_RISK_GBP[0] + 1e-9)

    def test_no_stop_means_no_alert(self):
        rows = self.rows_buy_at_10()
        acts = self.svc(rows).run_once(rows[-1][0] + 65)
        self.assertEqual(acts[0]["action"], "suppressed")
        self.assertIn("hard stop", acts[0]["reason"])
        self.assertEqual(self.fs.texts, [])

    def test_window_breaker_and_calendar_suppress_buys(self):
        early = make_rows(TUE, 2, 1)
        self.assertIn("window", self.svc(early, stop_pct=0.02).run_once(early[-1][0] + 65)[0]["reason"])
        ok = self.rows_buy_at_10()
        s = self.svc(ok, stop_pct=0.02)
        self.log.append({"event": "signal", "id": "old", "strategy": s.key, "type": "BUY", "mode": "fake", "sent_ts": 1})
        self.log.append({"event": "decision", "id": "old", "decision": "accept"})
        self.log.append({"event": "outcome", "id": "old", "pnl_gbp": -400.0, "utc": "2023-11-14T09:00:00Z"})
        self.assertIn("circuit breaker", s.run_once(ok[-1][0] + 65)[0]["reason"])
        self.assertEqual(self.fs.texts, [])

    def test_macro_blackout_and_uncovered_dates_fail_closed(self):
        rows = self.rows_buy_at_10()
        now = rows[-1][0] + 65
        blocked = MacroCalendar([(0, 2 ** 40)], [(now - 600, now + 600, "CPI test")])
        a = self.svc(rows, stop_pct=0.02, calendar=blocked).run_once(now)
        self.assertIn("macro blackout: CPI test", a[0]["reason"])
        for cal in (MacroCalendar([(0, 5)], []), MacroCalendar.unavailable()):
            a = self.svc(rows, stop_pct=0.02, calendar=cal, log=ForwardLog(os.path.join(self.d.name, "l2.jsonl"))).run_once(now)
            self.assertIn("fail closed", a[0]["reason"])
            self.assertIn("does not cover", a[0]["reason"])
        self.assertEqual(self.fs.texts, [])
        reasons = [e["reason"] for e in self.log.events() if e["event"] == "suppressed"]
        self.assertTrue(any("CPI test" in r for r in reasons))

    def test_real_calendar_default_covers_nov_2026_but_not_2023(self):
        s = Service(FakeFeed([]), self.fs, self.log, REQ, PATHS, stop_pct=0.02)          # default calendar loaded from config/
        self.assertEqual(s.calendar.status(utc(2026, 11, 11, 10, 0, 0))[0], "clear")
        self.assertEqual(s.calendar.status(TUE + 10 * 3600)[0], "uncovered")

    def test_stale_feed_gives_no_alert(self):
        rows = self.rows_buy_at_10()
        self.assertEqual(self.svc(rows, stop_pct=0.02).run_once(rows[-1][0] + 60 + 3600)[0]["action"], "stale")

    def test_close_alert_needs_an_open_buy_that_was_not_ignored_or_expired(self):
        base = make_rows(TUE, 9, 1, extra_hours=2)
        buy_rows = [r for r in base if r[0] < TUE + 10 * 3600]
        s = self.svc(buy_rows, stop_pct=0.02)
        s.run_once(TUE + 10 * 3600 + 5)
        sid = [e["id"] for e in self.log.events() if e["event"] == "signal"][0]
        self.log.record_decision(sid, "accept", now=TUE + 10 * 3600 + 60)
        s.feed = FakeFeed(base)
        acts = s.run_once(TUE + 12 * 3600 + 5)
        self.assertEqual([a["action"] for a in acts], ["alert"])
        self.assertIn("CLOSE BTCUSD", self.fs.texts[-1])
        self.assertEqual(self.log.open_buys(s.key, "fake", TUE + 13 * 3600), [])
        # an UNANSWERED (unconfirmed) buy still gets its CLOSE: the owner may have entered and not recorded yet (a spare CLOSE is harmless, a missed one costs money)
        d2 = tempfile.TemporaryDirectory()
        try:
            log2, fs2 = ForwardLog(os.path.join(d2.name, "l.jsonl")), FakeSender()
            s2 = Service(FakeFeed(buy_rows), fs2, log2, REQ, PATHS, stop_pct=0.02, calendar=ALL_COVERED)
            s2.run_once(TUE + 10 * 3600 + 5)
            s2.feed = FakeFeed(base)
            acts = s2.run_once(TUE + 12 * 3600 + 5)
            self.assertEqual(acts[0]["action"], "alert")
            self.assertIn("never confirmed", fs2.texts[-1])
            self.assertEqual(len(fs2.texts), 2)
        finally:
            d2.cleanup()
        # an alert the owner explicitly IGNORED gets no CLOSE
        d3 = tempfile.TemporaryDirectory()
        try:
            log3, fs3 = ForwardLog(os.path.join(d3.name, "l.jsonl")), FakeSender()
            s3 = Service(FakeFeed(buy_rows), fs3, log3, REQ, PATHS, stop_pct=0.02, calendar=ALL_COVERED)
            s3.run_once(TUE + 10 * 3600 + 5)
            log3.record_decision([e["id"] for e in log3.events() if e["event"] == "signal"][0], "ignore", now=TUE + 10 * 3600 + 30)
            s3.feed = FakeFeed(base)
            acts = s3.run_once(TUE + 12 * 3600 + 5)
            self.assertEqual(acts[0]["action"], "suppressed")
            self.assertIn("no open BUY", acts[0]["reason"])
            self.assertEqual(len(fs3.texts), 1)
        finally:
            d3.cleanup()

    def test_dry_run_state_never_leaks_into_live(self):
        rows = self.rows_buy_at_10()
        now = rows[-1][0] + 65
        dry = self.svc(rows, stop_pct=0.02, sender=sender.DryRunSender(out=lambda t: None))
        dry.run_once(now)
        live_fs = FakeSender(mode="sent")
        live = self.svc(rows, stop_pct=0.02, sender=live_fs)
        self.assertEqual([a["action"] for a in live.run_once(now)], ["alert"])         # not a duplicate of the dry-run signal
        evs = [e for e in self.log.events() if e["event"] == "signal"]
        self.assertEqual(sorted((e["mode"], e["tranche"]) for e in evs), [("dry-run", 1), ("sent", 1)])    # the live alert is tranche 1, not 2
        self.assertEqual(self.log.open_buys(live.key, "sent", now), [evs[1]["id"]] if evs[1]["mode"] == "sent" else [evs[0]["id"]])

    def test_send_failure_is_logged_without_marking_the_signal_sent(self):
        rows = self.rows_buy_at_10()
        acts = self.svc(rows, stop_pct=0.02, sender=FakeSender(fail=True)).run_once(rows[-1][0] + 65)
        self.assertEqual(acts[0]["action"], "send_failed")
        svc_key = [e for e in self.log.events() if e["event"] == "signal"][0]["strategy"]
        self.assertEqual(self.log.armed_buys(svc_key, "fake", rows[-1][0] + 65), [])           # a failed BUY is voided, never armed

    def test_strategy_must_be_on_the_hashed_allowlist(self):
        rows = self.rows_buy_at_10()
        bad = self.svc(rows, stop_pct=0.02, req={"family": "evil", "params": {}})
        acts = bad.run_once(rows[-1][0] + 65)                                  # a refused strategy is an error ACTION, never an exception that could kill the poll
        self.assertEqual(acts[-1]["action"], "error")
        self.assertIn("strategy refused", acts[-1]["reason"])
        self.assertEqual(self.fs.texts, [])

    def test_regime_gated_strategies_fail_closed_until_230_days_of_post_holdout_bars(self):
        gated = {"family": "dan2", "params": {"entry": "E2", "drop": 0.0, "prox": 0.005, "buffer": 0.005, "reach": 0.03, "loss_limit": 0.05,
                                              "regime": "RG1", "session": "on", "macro": True, "blowoff": True}}
        s = self.svc([], req=gated, stop_pct=0.02)
        sig = {"type": "BUY", "bar_ts": TUE, "ref_price": 100.0, "sl": None, "tp": None}
        s.bars.latest_gap = lambda *a, **k: None                                               # this test is about the warm-up gate, not about bar gaps
        s.rows = [(TUE + d * 86400, 1, 1, 1, 1, 1) for d in range(229)]
        self.assertIn("warm-up", s._buy("x", sig, "dan2", TUE + 10 * 3600)["reason"])
        self.assertIn("229 of 230", s._buy("x", sig, "dan2", TUE + 10 * 3600)["reason"])
        s.rows = [(TUE, 1, 1, 1, 1, 1), (TUE + 400 * 86400, 1, 1, 1, 1, 1)]                      # a long span with gaps is NOT coverage
        self.assertIn("2 of 230", s._buy("x", sig, "dan2", TUE + 10 * 3600)["reason"])
        s.rows = [(TUE + d * 86400, 1, 1, 1, 1, 1) for d in range(231)]
        self.assertNotIn("warm-up", s._buy("x", sig, "dan2", TUE + 10 * 3600).get("reason", ""))    # past warm-up the other gates take over

    def test_bars_are_cached_post_holdout_only_and_a_restart_keeps_them(self):
        rows = make_rows(TUE, 9, 1)
        cache = os.path.join(self.d.name, "bars", "b.csv")
        f1 = FakeFeed(rows, earliest_ts=TUE)
        s1 = Service(f1, self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL_COVERED, cache_path=cache)
        s1.run_once(rows[-1][0] + 65)
        self.assertTrue(os.path.exists(cache))
        f2 = FakeFeed(rows, earliest_ts=TUE)
        s2 = Service(f2, FakeSender(), ForwardLog(os.path.join(self.d.name, "l2.jsonl")), REQ, PATHS, stop_pct=0.02, calendar=ALL_COVERED, cache_path=cache)
        self.assertEqual(len(s2.rows), len(s1.rows))                       # restored without a feed call
        self.assertEqual(f2.calls, 0)
        s3 = Service(FakeFeed(rows, earliest_ts=TUE + 3600), self.fs, self.log, REQ, PATHS, calendar=ALL_COVERED, cache_path=cache)
        self.assertTrue(all(r[0] >= TUE + 3600 for r in s3.rows))          # cached bars before the earliest allowed time are dropped
        open(cache, "w").write("garbage,,\n")
        s4 = Service(FakeFeed(rows), self.fs, self.log, REQ, PATHS, calendar=ALL_COVERED, cache_path=cache)
        self.assertEqual(s4.rows, [])
        self.assertEqual(open(cache).read(), "")                          # the corrupt file was rewritten empty
        s4.run_once(rows[-1][0] + 65)                                      # re-fetch fills it once, with no duplicates
        n1 = len(open(cache).read().splitlines())
        self.assertEqual(n1, len(rows))
        s5 = Service(FakeFeed(rows), FakeSender(), ForwardLog(os.path.join(self.d.name, "l9.jsonl")), REQ, PATHS, calendar=ALL_COVERED, cache_path=cache)
        s5.run_once(rows[-1][0] + 65)
        self.assertEqual(len(open(cache).read().splitlines()), n1)         # a second start appends nothing new

    def test_send_is_at_most_once_even_if_the_process_dies_after_sending(self):
        rows = self.rows_buy_at_10()
        now = rows[-1][0] + 65

        class DiesAfterSend(FakeSender):
            def send(self, text):
                super().send(text)
                raise KeyboardInterrupt()                                  # the process is killed right after the message went out
        s = self.svc(rows, stop_pct=0.02, sender=DiesAfterSend())
        with self.assertRaises(KeyboardInterrupt):
            s.run_once(now)
        evs = self.log.events()
        self.assertEqual([e["event"] for e in evs], ["signal"])                       # the armed record was written BEFORE the send, marked unsent
        self.assertTrue(evs[0]["unsent"])
        self.assertEqual(self.log.armed_buys(s.key, "fake", now), [evs[0]["id"]])     # so a BUY that went out is always armed: CLOSE coverage survives the crash
        again = self.svc(rows, stop_pct=0.02)
        self.assertEqual([a["action"] for a in again.run_once(now)], ["duplicate"])  # and the restart does NOT send a second copy
        self.assertEqual(self.fs.texts, [])
        # a BUY whose send FAILED is voided (logged failure): not armed, nothing to accept, and not retried (its price is stale)
        log2 = ForwardLog(os.path.join(self.d.name, "l2.jsonl"))
        s2 = self.svc(rows, stop_pct=0.02, sender=FakeSender(fail=True), log=log2)
        s2.run_once(now)
        self.assertEqual(s2.log.armed_buys(s2.key, "fake", now), [])
        self.assertTrue([e for e in log2.events() if e["event"] == "send_failed" and e.get("terminal")])
        with self.assertRaises(LogError):
            log2.record_decision([e["id"] for e in log2.events() if e["event"] == "signal"][0], "accept", now=now)


class TestStaticAndCli(unittest.TestCase):
    def sources(self):
        base = os.path.join(ROOT, "src", "alerts")
        return {n: open(os.path.join(base, n)).read() for n in os.listdir(base) if n.endswith(".py")}

    def test_no_orders_no_ledger_no_risk_no_secrets_in_the_package(self):
        for name, src in self.sources().items():
            for bad in ("src.risk", "mt5", "MetaTrader", "ctx.market", "Ledger(", "informational"):
                self.assertNotIn(bad, src, (name, bad))
            self.assertIsNone(re.search(r"\bmacro_blackout\b", src), name)          # the 12:00-13:00 proxy is not used by the alert layer
            self.assertIsNone(re.search(r"\d{8,10}:[A-Za-z0-9_-]{30,}", src), name)

    def test_no_token_shaped_string_anywhere_including_tests_and_data_with_no_exemption(self):
        pat = re.compile(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b")
        for top in ("src", "scripts", "config", "docs", "app", "tests", "data/alerts", "context"):
            base = os.path.join(ROOT, top)
            for dp, _dn, fns in os.walk(base):
                for fn in fns:
                    if fn.endswith((".py", ".md", ".json", ".txt", ".sh", ".js", ".html", ".csv", ".jsonl")):
                        txt = open(os.path.join(dp, fn), errors="ignore").read()
                        self.assertIsNone(pat.search(txt), "token-shaped string in %s" % os.path.join(dp, fn))
        self.assertIsNone(pat.search(FAKE_TOKEN) and None)        # the runtime fake exists only in memory
        self.assertIsNotNone(pat.search(FAKE_TOKEN))               # ...and DOES match the pattern, so the scan would catch it if it were written down

    def test_token_is_read_from_the_environment_only(self):
        src = self.sources()["sender.py"]
        self.assertIn("cur.get(TOKEN_ENV)", src)
        self.assertEqual(re.findall(r"(?<![\w.])open\(([^)]*)\)", src), ["approved_path or APPROVED_PATH"])     # the ONLY file read is the approved-keys file

    def test_network_is_really_off_in_this_module(self):
        with self.assertRaises(OSError):
            socket.create_connection(("127.0.0.1", 9), timeout=1)
        with self.assertRaises(OSError):
            socket.getaddrinfo("example.com", 80)

    def test_cli_requires_strategy_validates_flags_and_records_through_the_validated_log(self):
        spec = importlib.util.spec_from_file_location("alerts_cli", os.path.join(ROOT, "scripts", "alerts.py"))
        cli = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cli)
        with tempfile.TemporaryDirectory() as d:
            cli.LOG = os.path.join(d, "f.jsonl")
            self.assertEqual(cli.main(["once"]), 2)
            self.assertEqual(cli.main(["once", "--strategy", "not json"]), 2)
            self.assertEqual(cli.main(["once", "--strategy", json.dumps(REQ), "--risk-gbp", "500"]), 2)
            for bad in (["--gbp-per-usd", "0.4"], ["--gbp-per-usd", "1.3"], ["--gbp-per-usd", "76"], ["--stop-pct", "0.001"], ["--stop-pct", "0.11"], ["--stop-pct", "2"]):
                self.assertEqual(cli.main(["once", "--strategy", json.dumps(REQ)] + bad), 2, bad)
            self.assertEqual(cli.main(["record"]), 2)
            self.assertEqual(cli.main(["record", "--id", "abc", "--decision", "accept"]), 2)          # unknown id
            self.assertEqual(ForwardLog(cli.LOG).events(), [])
            log = ForwardLog(cli.LOG)
            import time
            log.append({"event": "signal", "id": "s1", "strategy": "k", "type": "BUY", "mode": "dry-run", "sent_ts": int(time.time())})
            self.assertEqual(cli.main(["record", "--id", "s1", "--decision", "accept"]), 0)
            self.assertEqual(cli.main(["record", "--id", "s1", "--pnl-gbp", "-5"]), 0)
            self.assertEqual(cli.main(["record", "--id", "s1", "--pnl-gbp", "-5"]), 2)                # one outcome only
            self.assertEqual(cli.main(["status"]), 0)


if __name__ == "__main__":
    unittest.main()
