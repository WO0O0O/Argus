"""The radar loop with a fake feed: alerts, Asia mute, debounce, late bars, outputs, no Telegram send, state file, restart."""
import ast
import json
import os
import tempfile
import unittest
from unittest import mock

from src.alerts.sender import DryRunSender
from src.radar import cache as ca
from src.radar import live, service
from src.radar import score as sc
from src.radar.live import FeedError
from tests.radar.synth import DAY, daily_walk

H = 3600
ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class Clock:
    def __init__(self, t):
        self.t = float(t)

    def __call__(self):
        return self.t


class FakeFeed:
    def __init__(self, daily):
        self.daily, self.m1, self.fail = daily, [], False
        self.calls = []

    def daily_from(self, start):
        self.calls.append(("daily", start))
        if self.fail:
            raise FeedError("down")
        return [r for r in self.daily if r[0] >= start]

    def klines(self, interval, limit):
        self.calls.append((interval, limit))
        if self.fail:
            raise FeedError("down")
        if interval == "1m":
            return self.m1[-limit:]
        price = self.m1[-1][4] if self.m1 else self.daily[-1][4]
        step = {"15m": 900, "1h": 3600}[interval]
        base = int(self.m1[-1][0]) // step * step if self.m1 else 0
        return [(base - (limit - 1 - i) * step, price, price * 1.001, price * 0.999, price, 1.0, True) for i in range(limit)]


class Spy:
    def __init__(self):
        self.sent = []

    def notify(self, title, body):
        self.sent.append((title, body))


def bar(ts, low, high, close=None, closed=True):
    c = (low + high) / 2.0 if close is None else close
    return (ts, c, high, low, c, 1.0, closed)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.daily = daily_walk(2600, seed=21, vol=0.035)
        self.day0 = self.daily[-1][0] + DAY                     # "today" 00:00 UTC
        self.lines = []
        self.net = mock.patch("urllib.request.urlopen", side_effect=AssertionError("the radar service must not touch the network itself"))
        self.net.start()
        self.addCleanup(self.net.stop)

    def make(self, hour=12, minute=0, **kw):
        self.clock = Clock(self.day0 + hour * H + minute * 60 + 30)
        self.feed = FakeFeed(self.daily)
        self.notifier = Spy()
        self.radar = service.Radar(self.feed, directory=self.tmp.name, notifier=self.notifier, clock=self.clock, out=self.lines.append,
                                   macro=kw.pop("macro", None), **kw)
        self.radar.start()
        return self.radar

    def pick_target(self):
        """A channel of tier MODERATE or better whose surroundings (+-3%) hold no other channel, so the scripted path touches only it."""
        for c in sorted(self.radar.scored, key=lambda x: -x.score):
            if sc.TIER_ORDER.index(c.tier) < 1:
                continue
            others = [o for o in self.radar.scored if o is not c and o.top >= c.bottom * 0.95 and o.bottom <= c.top * 1.05]
            if not others:
                return c
        self.fail("no isolated channel in the synthetic data; change the seed")

    def script_support_touch(self, c, ts_touch):
        above_lo, above_hi = c.top * 1.01, c.top * 1.02
        self.feed.m1 = [bar(ts_touch - 120, above_lo, above_hi), bar(ts_touch - 60, c.top * 0.998, above_hi), bar(ts_touch, c.top * 1.005, c.top * 1.006, closed=False)]


class Alerts(Base):
    def test_support_touch_produces_one_alert_and_all_outputs(self):
        self.make(hour=12)
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        out = self.radar.poll()
        mine = [a for a in out if a["tf"] == c.tf and a["top"] == c.top and a["bottom"] == c.bottom]
        self.assertEqual(len(mine), 1)
        a = mine[0]
        self.assertEqual((a["kind"], a["direction"], a["muted"], a["late"]), ("TOUCH", "long", False, False))
        for need in (c.tf, "tier " + c.tier, "long bias", "Context:", "Macro", "ALERT ONLY"):
            self.assertIn(need, a["text"])
        self.assertEqual(len(self.notifier.sent), 1)                                # desktop notification
        self.assertIn("SUPPORT", self.notifier.sent[0][0])
        self.assertTrue(any(a["text"] == t for t in self.radar.sender.sent))        # Telegram: dry-run only
        self.assertTrue(any("telegram DRY-RUN" in ln and "NOT sent" in ln for ln in self.lines))
        self.assertTrue(any("SUPPORT touched from above" in ln for ln in self.lines))   # terminal
        logged = ca.read_alerts_tail(ca.paths(self.tmp.name)["alerts"])
        self.assertEqual(len(logged), len(out))

    def test_asia_session_alert_is_muted_no_notification_no_telegram(self):
        self.make(hour=3)
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        out = self.radar.poll()
        mine = [a for a in out if a["top"] == c.top and a["tf"] == c.tf]
        self.assertEqual(len(mine), 1)
        self.assertTrue(mine[0]["muted"])
        self.assertTrue(mine[0]["text"].startswith("[MUTED: ASIA SESSION, INFO ONLY]"))
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual(self.radar.sender.sent, [])
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertTrue(st["asia"]["mutedNow"])
        self.assertTrue(any(a["muted"] for a in st["alerts"]))

    def test_asia_window_is_configurable(self):
        self.make(hour=3, asia=(10, 12))
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        out = self.radar.poll()
        self.assertTrue(any(not a["muted"] for a in out))
        self.assertNotEqual(self.notifier.sent, [])

    def test_the_same_touch_is_not_repeated_on_the_next_poll_and_debounce_holds(self):
        self.make(hour=12)
        c = self.pick_target()
        ts = int(self.clock.t) // 60 * 60
        self.script_support_touch(c, ts)
        first = self.radar.poll()
        self.clock.t += 60
        again = self.radar.poll()                                                   # same bars again, one more minute
        self.assertTrue(any(a["top"] == c.top for a in first))
        self.assertFalse(any(a["top"] == c.top for a in again))
        # leave and re-enter 10 minutes later: inside the 2 hour debounce
        self.clock.t += 600
        t2 = int(self.clock.t) // 60 * 60
        self.feed.m1 += [bar(t2 - 120, c.top * 1.01, c.top * 1.02), bar(t2 - 60, c.top * 0.998, c.top * 1.02), bar(t2, c.top * 1.005, c.top * 1.006, closed=False)]
        self.assertFalse(any(a["top"] == c.top for a in self.radar.poll()))
        # three hours later the same visit alerts again
        self.clock.t += 3 * H
        t3 = int(self.clock.t) // 60 * 60
        self.feed.m1 += [bar(t3 - 120, c.top * 1.01, c.top * 1.02), bar(t3 - 60, c.top * 0.998, c.top * 1.02), bar(t3, c.top * 1.005, c.top * 1.006, closed=False)]
        self.assertTrue(any(a["top"] == c.top for a in self.radar.poll()))

    def test_debounce_survives_a_restart_through_the_alert_log(self):
        self.make(hour=12)
        c = self.pick_target()
        ts = int(self.clock.t) // 60 * 60
        self.script_support_touch(c, ts)
        self.assertTrue(any(a["top"] == c.top for a in self.radar.poll()))
        again = service.Radar(self.feed, directory=self.tmp.name, notifier=Spy(), clock=self.clock, out=self.lines.append)
        again.start()
        self.clock.t += 600
        t2 = int(self.clock.t) // 60 * 60
        self.feed.m1 = [bar(t2 - 120, c.top * 1.01, c.top * 1.02), bar(t2 - 60, c.top * 0.998, c.top * 1.02), bar(t2, c.top * 1.005, c.top * 1.006, closed=False)]
        self.assertFalse(any(a["top"] == c.top for a in again.poll()))

    def test_price_already_inside_a_channel_is_reported_as_information_without_a_notification(self):
        self.make(hour=12)
        c = self.pick_target()
        mid = (c.top + c.bottom) / 2
        ts = int(self.clock.t) // 60 * 60
        self.feed.m1 = [bar(ts - 120, mid * 0.9999, mid * 1.0001), bar(ts - 60, mid * 0.9999, mid * 1.0001), bar(ts, mid * 0.9999, mid * 1.0001, closed=False)]
        out = self.radar.poll()
        inside = [a for a in out if a["kind"] == "INSIDE" and a["top"] == c.top]
        self.assertEqual(len(inside), 1)
        self.assertIn("ALREADY INSIDE", inside[0]["text"])
        self.assertEqual(self.notifier.sent, [])

    def test_a_late_event_after_sleep_is_logged_but_not_notified(self):
        self.make(hour=12)
        c = self.pick_target()
        ts = int(self.clock.t) // 60 * 60
        # the machine slept: the touch bar closed 40 minutes ago
        old = ts - 40 * 60
        self.feed.m1 = [bar(old - 60, c.top * 1.01, c.top * 1.02), bar(old, c.top * 0.998, c.top * 1.02), bar(ts, c.top * 1.005, c.top * 1.006, closed=False)]
        out = self.radar.poll()
        mine = [a for a in out if a["top"] == c.top]
        self.assertEqual(len(mine), 1)
        self.assertTrue(mine[0]["late"])
        self.assertTrue(mine[0]["text"].startswith("[LATE"))
        self.assertEqual(self.notifier.sent, [])

    def test_macro_blackout_is_a_warning_line_not_a_mute(self):
        class Blocked:
            def status(self, now):
                return "blocked", "CPI 2027-03-10"
        self.make(hour=12, macro=Blocked())
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        out = [a for a in self.radar.poll() if a["top"] == c.top]
        self.assertIn("MACRO WARNING: CPI 2027-03-10", out[0]["text"])
        self.assertFalse(out[0]["muted"])


class Table(Base):
    def test_channel_table_lists_every_timeframe_for_the_tradingview_comparison(self):
        from src.radar import channels as chn
        self.make(hour=12)
        txt = self.radar.channel_table(self.clock.t)
        for tf in ("1D", "5D", "1W", "1M", "1Y"):
            self.assertIn("\n" + tf, txt)
        self.assertIn("radar per-timeframe table", txt)
        tv = self.radar.channel_table(self.clock.t, chn.TV_DEFAULTS)
        self.assertIn("indicator defaults 10/300/290", tv)
        self.assertNotEqual(txt, tv)


class RunnerArguments(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location("sr_radar_script", os.path.join(ROOT, "scripts", "sr_radar.py"))
        cls.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.m)

    def test_defaults_are_foreground_every_minute_asia_0_to_8_two_hour_debounce(self):
        o = self.m.parse([])
        self.assertEqual((o["once"], o["interval"], o["asia"], o["debounce"], o["notify"], o["tier"]), (False, 60, (0, 8), 7200, True, "MODERATE"))

    def test_options(self):
        o = self.m.parse(["--once", "--interval", "5", "--asia", "22-6", "--debounce-min", "30", "--no-notify", "--notify-tier", "strong", "--channels", "--tv-defaults"])
        self.assertEqual((o["once"], o["interval"], o["asia"], o["debounce"], o["notify"], o["tier"], o["channels"], o["tv"]), (True, 20, (22, 6), 1800, False, "STRONG", True, True))
        self.assertEqual(self.m.parse(["--asia", "0-0"])["asia"], (0, 0))

    def test_bad_options_exit(self):
        for bad in (["--asia", "9"], ["--asia", "x-y"], ["--asia", "0-30"], ["--notify-tier", "huge"], ["--interval"], ["--send"], ["--token", "x"], ["--interval", "abc"]):
            with self.assertRaises(SystemExit):
                self.m.parse(bad)


class Resilience(Base):
    def test_feed_failure_never_raises_and_is_shown(self):
        self.make(hour=12)
        self.feed.fail = True
        self.feed.m1 = [bar(int(self.clock.t) // 60 * 60, 100, 101)]
        self.assertEqual(self.radar.poll(), [])
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertFalse(st["feedOk"])
        self.assertTrue(any("data problem" in ln for ln in self.lines))
        self.feed.fail = False
        self.radar.poll()
        self.assertTrue(ca.read_state(ca.paths(self.tmp.name)["state"])["feedOk"])

    def test_start_with_the_feed_down_and_no_cache_does_not_crash_and_recovers(self):
        feed = FakeFeed(self.daily)
        feed.fail = True
        clock = Clock(self.day0 + 12 * H)
        r = service.Radar(feed, directory=self.tmp.name, notifier=Spy(), clock=clock, out=self.lines.append)
        r.start()                                                       # must not raise
        self.assertEqual(r.scored, [])
        self.assertTrue(any("could not refresh" in ln for ln in self.lines))
        self.assertEqual(r.poll(), [])
        feed.fail = False
        feed.m1 = [bar(int(clock.t) // 60 * 60 - 60, 100, 101), bar(int(clock.t) // 60 * 60, 100, 101, closed=False)]
        r.poll()
        self.assertTrue(r.scored)                                       # the next cycle fetched the history and built the channels

    def test_daily_cache_is_written_and_reused_without_refetching(self):
        self.make(hour=12)
        self.assertEqual(len(ca.load_daily(ca.paths(self.tmp.name)["daily"])), len(self.daily))
        n_before = len([c for c in self.feed.calls if c[0] == "daily"])
        again = service.Radar(self.feed, directory=self.tmp.name, notifier=Spy(), clock=self.clock, out=self.lines.append)
        again.start()
        self.assertEqual(len([c for c in self.feed.calls if c[0] == "daily"]), n_before)    # nothing missing: no daily fetch

    def test_a_new_day_fetches_only_the_missing_candle_and_recomputes(self):
        self.make(hour=12)
        newest = daily_walk(2601, seed=21, vol=0.035)[-1]
        self.feed.daily = self.daily + [newest]
        self.clock.t += DAY
        self.feed.m1 = [bar(int(self.clock.t) // 60 * 60 - 60, 100, 101)]
        self.radar.poll()
        self.assertEqual(self.radar.daily[-1][0], newest[0])
        self.assertEqual([c for c in self.feed.calls if c[0] == "daily"][-1], ("daily", self.daily[-1][0] + DAY))      # only the missing day was requested

    def test_corrupt_daily_cache_is_ignored_and_rebuilt(self):
        p = ca.paths(self.tmp.name)["daily"]
        with open(p, "w") as fh:
            fh.write("1,2,3\nnot,a,row\n")
        self.make(hour=12)
        self.assertEqual(len(ca.load_daily(p)), len(self.daily))


class State(Base):
    def test_state_file_has_what_the_app_needs_and_is_valid_json(self):
        self.make(hour=12)
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        self.radar.poll()
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        for k in ("version", "updatedTs", "price", "channels", "candles", "alerts", "asia", "contextText", "feedOk", "debounceMinutes", "dailyThrough"):
            self.assertIn(k, st)
        self.assertEqual(st["version"], 1)
        self.assertTrue(all(set(("id", "tf", "top", "bottom", "score", "tier", "pivots", "touches", "lastPivotTs")) <= set(x) for x in st["channels"]))
        self.assertEqual(len(st["channels"]), len(self.radar.scored))
        json.dumps(st, allow_nan=False)


class NoTelegramAndNoLiveSend(unittest.TestCase):
    def test_service_only_ever_builds_the_dry_run_sender(self):
        for name in ("service.py", "touch.py", "live.py", "cache.py"):
            with open(os.path.join(ROOT, "src", "radar", name)) as fh:
                src = fh.read()
            tree = ast.parse(src)
            names = {n.id for n in ast.walk(tree) if isinstance(n, ast.Name)} | {n.attr for n in ast.walk(tree) if isinstance(n, ast.Attribute)}
            names |= {a.name for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) for a in n.names}
            for forbidden in ("TelegramSender", "TOKEN_ENV", "CHAT_ENV", "live_allowed", "LIVE_ENV", "environ", "getenv"):
                self.assertNotIn(forbidden, names, (name, forbidden))
        with open(os.path.join(ROOT, "src", "radar", "service.py")) as fh:
            self.assertNotIn("api.telegram.org", fh.read())

    def test_runner_script_never_references_telegram_or_credentials(self):
        with open(os.path.join(ROOT, "scripts", "sr_radar.py")) as fh:
            src = fh.read()
        for bad in ("TelegramSender", "TELEGRAM_BOT_TOKEN", "ALERTS_LIVE", "os.environ", "getenv", "--send"):
            self.assertNotIn(bad, src)

    def test_radar_sender_is_dry_run_even_with_telegram_variables_present(self):
        env = {"TELEGRAM_BOT_TOKEN": "123456:" + "A" * 30, "TELEGRAM_CHAT_ID": "42", "ALERTS_LIVE": "1"}
        with mock.patch.dict(os.environ, env), mock.patch("urllib.request.urlopen", side_effect=AssertionError("no network")):
            r = service.Radar(FakeFeed(daily_walk(10)), directory=tempfile.mkdtemp(), out=lambda s: None)
            self.assertIsInstance(r.sender, DryRunSender)
            r.sender.send("hello")
            self.assertEqual(r.sender.sent, ["hello"])


class NotifierTests(unittest.TestCase):
    def test_osascript_is_called_with_an_argument_list_and_escaped_text(self):
        calls = []
        n = service.Notifier(True, run=lambda *a, **k: calls.append((a, k)), platform="darwin")
        self.assertTrue(n.notify('SR "Radar"', 'BTC "x" \\ end\nline'))
        args = calls[0][0][0]
        self.assertEqual(args[:2], ["osascript", "-e"])
        self.assertEqual(len(args), 3)
        self.assertNotIn('"x"', args[2])
        self.assertNotIn("shell", calls[0][1])

    def test_disabled_or_non_mac_does_nothing(self):
        calls = []
        self.assertFalse(service.Notifier(False, run=lambda *a, **k: calls.append(1), platform="darwin").notify("a", "b"))
        self.assertFalse(service.Notifier(True, run=lambda *a, **k: calls.append(1), platform="linux").notify("a", "b"))
        self.assertEqual(calls, [])


class LiveParsing(unittest.TestCase):
    def test_parse_rows_marks_the_forming_candle_and_rejects_bad_rows(self):
        rows = [[0, "1", "2", "0.5", "1.5", "3"], [60000, "1.5", "2", "1", "1.7", "3"]]
        out = live.parse_rows(rows, "1m", now=90)
        self.assertEqual([r[6] for r in out], [True, False])
        with self.assertRaises(FeedError):
            live.parse_rows([[0, "1", "0.5", "2", "1", "3"]], "1m", 100)
        with self.assertRaises(FeedError):
            live.parse_rows([[0, "x", "2", "1", "1", "3"]], "1m", 100)
        with self.assertRaises(FeedError):
            live.parse_rows([[1000, "1", "2", "0.5", "1.5", "3"], [1000, "1", "2", "0.5", "1.5", "3"]], "1m", 100)
        with self.assertRaises(FeedError):
            live.parse_rows([[5000, "1", "2", "0.5", "1.5", "3"]], "1d", 10 ** 9)               # not aligned to a UTC day

    def test_daily_paging_and_completed_days_only(self):
        import io
        pages = []

        def opener(url):
            pages.append(url)
            start = int(url.split("startTime=")[1]) // 1000
            n = 1000 if len(pages) == 1 else 5
            rows = [[(start + i * DAY) * 1000, "10", "12", "9", "11", "1"] for i in range(n)]
            return io.BytesIO(json.dumps(rows).encode())
        now = live.EARLIEST_DAILY_TS + 1004 * DAY + 3600           # the last row of page two is the forming day
        feed = live.BinanceLive(opener=opener, clock=lambda: now)
        rows = feed.daily_from(0)
        self.assertEqual(len(pages), 2)
        self.assertTrue(all("api.binance.com" in p and "symbol=BTCUSDT" in p for p in pages))
        self.assertEqual(rows[0][0], live.EARLIEST_DAILY_TS)
        self.assertEqual(len(rows), 1004)                           # 1005 rows returned, the forming day dropped
        self.assertEqual(rows[-1][0], live.EARLIEST_DAILY_TS + 1003 * DAY)

    def test_unreachable_feed_raises_a_fixed_message(self):
        def opener(url):
            raise OSError("secret-host-123")
        with self.assertRaises(FeedError) as cm:
            live.BinanceLive(opener=opener).klines("1m", 3)
        self.assertNotIn("secret", str(cm.exception))


if __name__ == "__main__":
    unittest.main()
