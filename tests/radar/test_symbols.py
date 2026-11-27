"""Multi-symbol radar (decision D43): symbol config, per-symbol cache folder, price formatting, per-symbol Asia and LATE handling, closed-market handling, the CLI option,
and the feed URL. LIVE INDICATOR ONLY: nothing here touches research code or a network (urlopen is patched to fail in Base)."""
import datetime
import io
import json
import os
import unittest
from unittest import mock

from src.radar import cache as ca
from src.radar import live, service
from src.radar import symbols as sy
from tests.radar.synth import DAY, daily_walk
from tests.radar.test_service import ROOT, Base, Clock, FakeFeed, H, bar


def epoch(y, m, d, hh=0, mm=0):
    return int(datetime.datetime(y, m, d, hh, mm, tzinfo=datetime.timezone.utc).timestamp())


class Config(unittest.TestCase):
    def test_resolve_ids_and_aliases_and_nothing_else(self):
        self.assertIs(sy.resolve("btc"), sy.BTC)
        self.assertIs(sy.resolve("BTCUSDT"), sy.BTC)
        self.assertIs(sy.resolve("gold"), sy.GOLD)
        self.assertIs(sy.resolve("GOLD"), sy.GOLD)
        self.assertIs(sy.resolve("paxgusdt"), sy.GOLD)
        for bad in ("nasdaq", "nq", "", "../x", "BTCUSDT&limit=1", "XAUUSD"):
            with self.assertRaises(KeyError):
                sy.resolve(bad)
        self.assertEqual(sy.DEFAULT, "BTCUSDT")

    def test_unsafe_feed_symbols_are_refused(self):
        with self.assertRaises(ValueError):
            sy.Symbol("X", "x", "X", "BTC&limit=1", None, "u", 0, 0)
        with self.assertRaises(ValueError):
            live.BinanceLive(symbol="btcusdt")
        with self.assertRaises(ValueError):
            live.BinanceLive(symbol="A/../B")

    def test_btc_keeps_the_original_folder_and_other_symbols_get_their_own_under_radar(self):
        self.assertEqual(ca.symbol_dir(sy.BTC), ca.RADAR_DIR)
        gold = ca.symbol_dir(sy.GOLD)
        self.assertEqual(os.path.dirname(gold), ca.RADAR_DIR)
        self.assertEqual(os.path.basename(gold), "PAXGUSDT")
        subs = [s.subdir for s in sy.SYMBOLS.values() if s.subdir]
        self.assertEqual(len(subs), len(set(subs)))
        for s in sy.SYMBOLS.values():
            self.assertTrue(s.subdir is None or ("/" not in s.subdir and ".." not in s.subdir))

    def test_gold_config(self):
        g = sy.GOLD
        self.assertEqual((g.feed_symbol, g.decimals, g.asia, g.earliest_daily_ts), ("PAXGUSDT", 2, (0, 8), 1598572800))
        self.assertEqual(g.earliest_daily_ts % DAY, 0)
        self.assertEqual(datetime.datetime.fromtimestamp(g.earliest_daily_ts, datetime.timezone.utc).date().isoformat(), "2020-08-28")
        self.assertEqual(g.feed_closed, ())                                   # the token trades 24/7: the feed is never "closed"

    def test_minute_of_week_matches_the_calendar(self):
        self.assertEqual(sy._minute_of_week(epoch(2026, 11, 23, 0, 0)), 0)                 # a Monday 00:00
        self.assertEqual(sy._minute_of_week(epoch(2026, 11, 24, 1, 30)), 1440 + 90)
        self.assertEqual(sy._minute_of_week(epoch(2026, 11, 29, 23, 59)), 7 * 1440 - 1)    # Sunday 23:59

    def test_weekly_windows_gold_reference_weekend(self):
        g = sy.GOLD
        self.assertFalse(sy.reference_closed(g, epoch(2026, 11, 20, 21, 59)))              # Friday before 22:00
        self.assertTrue(sy.reference_closed(g, epoch(2026, 11, 20, 22, 0)))
        self.assertTrue(sy.reference_closed(g, epoch(2026, 11, 21, 12, 0)))                # Saturday
        self.assertTrue(sy.reference_closed(g, epoch(2026, 11, 22, 22, 59)))
        self.assertFalse(sy.reference_closed(g, epoch(2026, 11, 22, 23, 0)))               # Sunday 23:00 reopened (end exclusive)
        self.assertFalse(sy.reference_closed(g, epoch(2026, 11, 25, 12, 0)))
        self.assertFalse(sy.feed_closed(g, epoch(2026, 11, 21, 12, 0)))                    # the feed itself keeps running

    def test_a_window_that_wraps_the_week_boundary_and_reopening_time(self):
        s = sy.Symbol("TESTUSDT", "t", "T", "TESTUSDT", "TESTUSDT", "u", 1, 0, feed_closed=(((6, 22, 0), (0, 6, 0)),))     # Sunday 22:00 to Monday 06:00
        self.assertTrue(sy.feed_closed(s, epoch(2026, 11, 22, 23, 0)))
        self.assertTrue(sy.feed_closed(s, epoch(2026, 11, 23, 5, 59)))
        self.assertFalse(sy.feed_closed(s, epoch(2026, 11, 23, 6, 0)))
        self.assertFalse(sy.feed_closed(s, epoch(2026, 11, 22, 21, 59)))
        self.assertEqual(sy.reopens_at(s, epoch(2026, 11, 22, 23, 0)), epoch(2026, 11, 23, 6, 0))
        self.assertEqual(sy.reopens_at(s, epoch(2026, 11, 24, 12, 0)), epoch(2026, 11, 24, 12, 0))     # open: "reopens" now
        always = sy.Symbol("ALWAYSUSDT", "t", "T", "ALWAYSUSDT", "ALWAYSUSDT", "u", 1, 0, feed_closed=(((0, 0, 0), (0, 0, 0)),))
        self.assertIsNone(sy.reopens_at(always, 0 + 3600 * 24 * 4))                         # a window start == end is the whole week: never reopens within the limit


class FeedUrl(unittest.TestCase):
    def test_the_gold_feed_asks_binance_for_paxgusdt_only_and_pages_from_its_first_day(self):
        urls = []

        def opener(url):
            urls.append(url)
            start = int(url.split("startTime=")[1]) // 1000 if "startTime=" in url else 0
            rows = [[(start + i * DAY) * 1000, "3000", "3010", "2990", "3005", "1"] for i in range(3)] if "startTime=" in url else [[start * 1000 + 1, "1", "2", "0.5", "1.5", "1"]]
            return io.BytesIO(json.dumps(rows).encode())
        now = sy.GOLD.earliest_daily_ts + 10 * DAY
        feed = live.BinanceLive(opener=opener, clock=lambda: now, symbol=sy.GOLD.feed_symbol, earliest=sy.GOLD.earliest_daily_ts)
        rows = feed.daily_from(0)
        self.assertEqual(rows[0][0], sy.GOLD.earliest_daily_ts)
        self.assertEqual(len(rows), 3)
        feed.klines("1m", 3)
        self.assertTrue(all("api.binance.com" in u and "symbol=PAXGUSDT" in u and "BTCUSDT" not in u for u in urls), urls)

    def test_default_feed_is_still_btc(self):
        urls = []

        def opener(url):
            urls.append(url)
            return io.BytesIO(b"[]")
        live.BinanceLive(opener=opener).klines("1h", 5)
        self.assertIn("symbol=BTCUSDT", urls[0])


class GoldBase(Base):
    n_days = 2601                                                 # day0 (the "today" of the clock) is a Friday

    def setUp(self):
        super().setUp()
        self.daily = daily_walk(self.n_days, seed=21, p0=3600.0, vol=0.035)
        self.day0 = self.daily[-1][0] + DAY
        self.assertEqual(datetime.datetime.fromtimestamp(self.day0, datetime.timezone.utc).weekday(), 4)


class GoldRadar(GoldBase):
    def test_gold_alert_uses_two_decimals_the_gold_symbol_and_its_own_notification_label(self):
        self.make(hour=12, symbol=sy.GOLD)
        self.assertEqual(self.radar.asia, (0, 8))
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        out = self.radar.poll()
        mine = [a for a in out if a["tf"] == c.tf and a["top"] == c.top]
        self.assertEqual(len(mine), 1)
        txt = mine[0]["text"]
        self.assertIn("PAXGUSDT", txt)
        self.assertNotIn("BTCUSDT", txt)
        self.assertIn("{:,.2f}".format(c.top), txt)                       # the channel edge to the cent
        self.assertEqual(len(self.notifier.sent), 1)
        title, body = self.notifier.sent[0]
        self.assertTrue(body.startswith("GOLD "), body)
        self.assertIn("{:,.2f}".format(c.bottom), body)
        self.assertTrue(any("PAXGUSDT" in ln and "support:" in ln for ln in self.lines))
        self.assertTrue(any("LIVE INDICATOR ONLY" in ln for ln in self.lines))

    def test_state_carries_symbol_unit_decimals_and_market_flags(self):
        self.make(hour=12, symbol=sy.GOLD)
        self.feed.m1 = [bar(int(self.clock.t) // 60 * 60 - 60, 3000.0, 3001.0)]
        self.radar.poll()
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertEqual((st["symbol"], st["decimals"], st["marketClosed"], st["marketNote"]), ("PAXGUSDT", 2, False, ""))
        self.assertIn("troy ounce", st["unit"])
        self.assertTrue(st["feedOk"])

    def test_default_symbol_is_btc_and_its_state_is_unchanged_in_shape(self):
        self.make(hour=12)
        self.radar.poll()
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertEqual((st["symbol"], st["decimals"], st["marketClosed"]), ("BTCUSDT", 0, False))
        self.assertEqual(self.radar.sym, sy.BTC)

    def test_each_symbol_writes_only_inside_its_own_folder(self):
        with mock.patch.object(ca, "RADAR_DIR", self.tmp.name):
            r_gold = service.Radar(FakeFeed(self.daily), symbol=sy.GOLD, notifier=self.notifier_spy(), clock=lambda: self.day0 + 12 * H, out=lambda s: None)
            r_btc = service.Radar(FakeFeed(self.daily), symbol=sy.BTC, notifier=self.notifier_spy(), clock=lambda: self.day0 + 12 * H, out=lambda s: None)
            self.assertEqual(r_gold.paths["dir"], os.path.join(self.tmp.name, "PAXGUSDT"))
            self.assertEqual(r_btc.paths["dir"], self.tmp.name)
            for r in (r_gold, r_btc):
                r.feed.m1 = [bar(self.day0 + 12 * H - 60, 3000.0, 3001.0)]
                r.start()
                r.poll()
            self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "PAXGUSDT", "state.json")))
            self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "PAXGUSDT", "daily_ohlc.csv")))
            self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "state.json")))
            self.assertEqual(ca.read_state(os.path.join(self.tmp.name, "PAXGUSDT", "state.json"))["symbol"], "PAXGUSDT")
            self.assertEqual(ca.read_state(os.path.join(self.tmp.name, "state.json"))["symbol"], "BTCUSDT")

    def notifier_spy(self):
        from tests.radar.test_service import Spy
        return Spy()

    def test_the_alert_log_of_a_symbol_lives_in_its_folder_and_restores_its_debounce(self):
        with mock.patch.object(ca, "RADAR_DIR", self.tmp.name):
            def fresh():
                r = service.Radar(self.feed, symbol=sy.GOLD, notifier=self.notifier_spy(), clock=self.clock, out=self.lines.append)
                r.start()
                return r
            self.feed = FakeFeed(self.daily)
            self.clock = Clock(self.day0 + 12 * H + 30)
            r1 = fresh()
            self.radar = r1
            c = self.pick_target()
            self.script_support_touch(c, int(self.clock.t) // 60 * 60)
            self.assertTrue([a for a in r1.poll() if a["top"] == c.top])
            self.assertTrue(os.path.exists(os.path.join(self.tmp.name, "PAXGUSDT", "alerts.jsonl")))
            self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "alerts.jsonl")))
            r2 = fresh()                                                      # a restart: the debounce comes back from the gold folder
            self.feed.m1 = list(self.feed.m1)
            self.assertFalse([a for a in r2.poll() if a["top"] == c.top and a["kind"] == "TOUCH"])


class WeekendNote(GoldBase):
    def test_a_weekend_alert_for_gold_says_spot_is_closed_and_the_state_note_is_set(self):
        self.make(hour=24 + 12, symbol=sy.GOLD)                          # Saturday 12:00 UTC
        self.assertTrue(sy.reference_closed(sy.GOLD, self.clock.t))
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        out = self.radar.poll()
        mine = [a for a in out if a["tf"] == c.tf and a["top"] == c.top]
        self.assertEqual(len(mine), 1)
        self.assertIn("Spot gold is closed now", mine[0]["text"])
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertIn("Spot gold is closed", st["marketNote"])
        self.assertFalse(st["marketClosed"])                              # the FEED is open: not a closed-market state
        self.assertTrue(st["feedOk"])

    def test_a_weekday_alert_has_no_weekend_note(self):
        self.make(hour=12, symbol=sy.GOLD)
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        mine = [a for a in self.radar.poll() if a["top"] == c.top]
        self.assertEqual(len(mine), 1)
        self.assertNotIn("Spot gold is closed", mine[0]["text"])


class ClosedMarket(GoldBase):
    """A symbol whose FEED closes (for example a futures-style market). No such symbol is configured today; the machinery is tested with a made-up one."""

    def closed_symbol(self, **kw):
        return sy.Symbol("TESTUSDT", "Test market", "TEST", "TESTUSDT", "TESTUSDT", "pts", 1, 0, feed_closed=(((4, 0, 0), (5, 0, 0)),), **kw)     # all of Friday

    def test_closed_market_is_not_a_stale_feed_and_polls_nothing(self):
        self.make(hour=12, symbol=self.closed_symbol())                    # Friday 12:00: closed
        before = len(self.feed.calls)
        self.feed.m1 = [bar(int(self.clock.t) // 60 * 60, 3000.0, 3001.0)]
        out = self.radar.poll()
        self.assertEqual(out, [])
        self.assertEqual([c for c in self.feed.calls[before:] if c[0] in ("1m", "15m", "1h")], [])       # no minute data requested while closed
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertTrue(st["marketClosed"])
        self.assertTrue(st["feedOk"])
        self.assertEqual(st["feedMessage"], "")
        self.assertIn("reopens", st["marketNote"])
        self.assertTrue(any("Market closed" in ln for ln in self.lines))
        self.assertFalse(any("data problem" in ln for ln in self.lines))

    def test_reopening_resumes_polling_and_clears_the_flag(self):
        self.make(hour=12, symbol=self.closed_symbol())
        self.radar.poll()
        self.clock.t = self.day0 + DAY + 3 * H + 30                          # Saturday 03:00: open again
        self.feed.m1 = [bar(int(self.clock.t) // 60 * 60 - 60, 3000.0, 3001.0)]
        self.radar.poll()
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertFalse(st["marketClosed"])
        self.assertEqual(st["marketNote"], "")
        self.assertTrue(any(c[0] == "1m" for c in self.feed.calls))

    def test_a_closed_claim_with_a_recent_price_is_trusted_and_shows_the_price_age(self):
        self.make(hour=12, symbol=self.closed_symbol())
        self.radar.price_ts = self.clock.t - 2 * H
        self.radar.poll()
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertTrue(st["marketClosed"])
        self.assertFalse(st["closedOverride"])
        self.assertIn("Last price 2.0 h old", st["marketNote"])

    def test_a_closed_claim_with_a_price_older_than_any_closure_is_distrusted_and_polling_resumes(self):
        self.make(hour=12, symbol=self.closed_symbol())                       # longest closure 24 h
        self.assertEqual(sy.max_closure_s(self.radar.sym), DAY)
        self.radar.price_ts = self.clock.t - 30 * H                            # older than 24 h + 1 h margin
        self.feed.m1 = [bar(int(self.clock.t) // 60 * 60 - 60, 3000.0, 3001.0)]
        self.radar.poll()
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertFalse(st["marketClosed"])
        self.assertTrue(st["closedOverride"])
        self.assertIn("WARNING", st["marketNote"])
        self.assertTrue(any(c[0] == "1m" for c in self.feed.calls))           # it really polled
        self.radar.poll()                                                       # fresh data now, but the window is still wrong: keep polling, do not fall silent again
        self.assertFalse(ca.read_state(ca.paths(self.tmp.name)["state"])["marketClosed"])

    def test_distrusted_closed_with_a_dead_feed_shows_a_feed_problem(self):
        self.make(hour=12, symbol=self.closed_symbol())
        self.radar.price_ts = self.clock.t - 30 * H
        self.feed.fail = True
        self.radar.poll()
        st = ca.read_state(ca.paths(self.tmp.name)["state"])
        self.assertFalse(st["feedOk"])
        self.assertFalse(st["marketClosed"])

    def test_the_override_clears_when_the_scheduled_window_ends(self):
        self.make(hour=12, symbol=self.closed_symbol())
        self.radar.price_ts = self.clock.t - 30 * H
        self.feed.m1 = [bar(int(self.clock.t) // 60 * 60 - 60, 3000.0, 3001.0)]
        self.radar.poll()
        self.assertTrue(self.radar.closed_override)
        self.clock.t = self.day0 + DAY + 3 * H
        self.feed.m1 = [bar(int(self.clock.t) // 60 * 60 - 60, 3000.0, 3001.0)]
        self.radar.poll()
        self.assertFalse(self.radar.closed_override)

    def test_a_symbol_that_never_closes_has_no_closure_length(self):
        self.assertEqual(sy.max_closure_s(sy.GOLD), 0)
        self.assertEqual(sy.max_closure_s(sy.BTC), 0)

    def test_the_reopening_time_is_reported(self):
        self.make(hour=12, symbol=self.closed_symbol())
        self.radar.poll()
        self.assertEqual(self.radar.reopen_ts, self.day0 + DAY)


class PerSymbolLate(GoldBase):
    def test_the_late_limit_comes_from_the_symbol(self):
        slow = sy.Symbol("SLOWUSDT", "Slow feed", "SLOW", "SLOWUSDT", "SLOWUSDT", "u", 2, 0, late_s=1800)
        self.make(hour=12, symbol=slow)
        c = self.pick_target()
        ts = int(self.clock.t) // 60 * 60
        old = ts - 20 * 60                                                   # 20 minutes old: LATE for the default 5 minutes, fine for a 30 minute limit
        self.feed.m1 = [bar(old - 60, c.top * 1.01, c.top * 1.02), bar(old, c.top * 0.998, c.top * 1.02), bar(ts, c.top * 1.005, c.top * 1.006, closed=False)]
        mine = [a for a in self.radar.poll() if a["top"] == c.top]
        self.assertEqual(len(mine), 1)
        self.assertFalse(mine[0]["late"])

    def test_default_late_limit_is_five_minutes(self):
        self.assertEqual(sy.BTC.late_s, 300)
        self.assertEqual(sy.GOLD.late_s, 300)


class PerSymbolAsia(GoldBase):
    def test_a_symbol_can_carry_its_own_asia_window_and_the_flag_still_overrides(self):
        own = sy.Symbol("OWNUSDT", "own", "OWN", "OWNUSDT", "OWNUSDT", "u", 2, 0, asia=(22, 6))
        self.make(hour=12, symbol=own)
        self.assertEqual(self.radar.asia, (22, 6))
        self.make(hour=12, symbol=own, asia=(0, 8))
        self.assertEqual(self.radar.asia, (0, 8))

    def test_gold_asia_alert_is_muted_like_btc(self):
        self.make(hour=3, symbol=sy.GOLD)
        c = self.pick_target()
        self.script_support_touch(c, int(self.clock.t) // 60 * 60)
        mine = [a for a in self.radar.poll() if a["top"] == c.top]
        self.assertEqual(len(mine), 1)
        self.assertTrue(mine[0]["muted"])
        self.assertEqual(self.notifier.sent, [])
        self.assertEqual(self.radar.sender.sent, [])


class Cli(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import importlib.util
        spec = importlib.util.spec_from_file_location("sr_radar_script2", os.path.join(ROOT, "scripts", "sr_radar.py"))
        cls.m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.m)

    def test_default_symbol_is_btc_and_gold_is_selectable(self):
        self.assertIs(self.m.parse([])["symbol"], sy.BTC)
        self.assertIs(self.m.parse(["--symbol", "gold"])["symbol"], sy.GOLD)
        self.assertIs(self.m.parse(["--symbol", "BTC"])["symbol"], sy.BTC)

    def test_unknown_symbols_exit(self):
        for bad in (["--symbol", "nasdaq"], ["--symbol", "NQ"], ["--symbol"], ["--symbol", "../x"]):
            with self.assertRaises(SystemExit):
                self.m.parse(bad)

    def test_asia_flag_only_overrides_when_given(self):
        self.assertFalse(self.m.parse([])["asia_set"])
        self.assertTrue(self.m.parse(["--asia", "0-0"])["asia_set"])

    def test_main_builds_a_radar_for_the_chosen_symbol_without_a_network(self):
        captured = {}

        class Dummy:
            def __init__(self, feed, **kw):
                captured["feed"], captured["kw"] = feed, kw

            def run(self, **kw):
                captured["ran"] = kw
        with mock.patch.object(self.m.service, "Radar", Dummy):
            self.assertEqual(self.m.main(["--symbol", "gold", "--once", "--no-notify"]), 0)
        self.assertEqual(captured["feed"].symbol, "PAXGUSDT")
        self.assertEqual(captured["feed"].earliest, sy.GOLD.earliest_daily_ts)
        self.assertIs(captured["kw"]["symbol"], sy.GOLD)
        self.assertIsNone(captured["kw"]["asia"])                          # None = the symbol's own default


if __name__ == "__main__":
    unittest.main()
