"""Trade journal (work order 6): storage rules, append-only corrections, statistics, the CLI, and the automatic context capture with FAKE views (no network, no real radar or brief file)."""
import datetime as dt
import importlib.util
import json
import os
import tempfile
import unittest

from src.journal import store

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_spec = importlib.util.spec_from_file_location("journal_cli", os.path.join(ROOT, "scripts", "journal.py"))
J = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(J)

NOW = dt.datetime(2026, 11, 24, 10, 0, 0, tzinfo=dt.timezone.utc)


class FakeChannels:
    def __init__(self, data):
        self.data, self.asked = data, []

    def get(self, sid=None):
        self.asked.append(sid)
        return self.data


class FakeBrief:
    def __init__(self, data):
        self.data = data

    def get(self):
        return self.data


def chans(stale=False, present=True):
    return {"present": present, "stale": stale, "ageSeconds": 20.0, "price": 82900.0, "marketClosed": False,
            "channels": [{"id": "a", "tf": "5D", "top": 82850.0, "bottom": 80600.0, "score": 8.5, "tier": "STRONG"},
                         {"id": "b", "tf": "1D", "top": 82900.0, "bottom": 82500.0, "score": 3.0, "tier": "WEAK"},
                         {"id": "c", "tf": "1W", "top": 90000.0, "bottom": 88000.0, "score": 9.0, "tier": "STRONG"}]}


def brief(day="2026-11-24", asof="2026-11-24T08:00:00Z", total=3):
    return {"present": True, "date": day, "label": "BULLISH", "total": total, "confidence": "MEDIUM", "version": "v1", "asof": asof}


class Run:
    def __init__(self, tc):
        self.tc = tc
        self.tmp = tempfile.TemporaryDirectory()
        tc.addCleanup(self.tmp.cleanup)
        self.path = os.path.join(self.tmp.name, "j", "journal.jsonl")
        self.out = []

    def __call__(self, *argv, now=NOW, ch=None, br=None):
        self.out = []
        rc = J.main(["--file", self.path] + list(argv), now=now, channels=ch, brief=br, out=self.out.append)
        return rc

    def text(self):
        return "\n".join(self.out)

    def raw(self):
        with open(self.path) as fh:
            return fh.read()


ADD = ["add", "--symbol", "BTCUSD", "--side", "long", "--entry", "82600", "--size", "0.25", "--stop", "81200", "--target", "84000",
       "--thesis", "No bad news behind the drop, dollar soft", "--tag", "fear-flush", "--tag", "support-touch"]


class Storage(unittest.TestCase):
    def test_add_close_and_append_only(self):
        r = Run(self)
        self.assertEqual(r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief())), 0)
        first = r.raw()
        self.assertEqual(len(first.splitlines()), 1)
        self.assertEqual(r("close", "--id", "T0001", "--price", "83900", "--reason", "target", "--time", "2026-11-24T11:00:00Z", now=NOW + dt.timedelta(hours=2)), 0)
        after = r.raw()
        self.assertTrue(after.startswith(first), "history must never be rewritten")
        self.assertEqual(len(after.splitlines()), 2)
        t = store.fold(store.read_lines(r.path))[0]
        self.assertTrue(t["closed"])
        self.assertAlmostEqual(store.signed_return(t), (83900 - 82600) / 82600)
        self.assertAlmostEqual(store.r_multiple(t), 1300 / 1400)
        self.assertAlmostEqual(store.points_pnl(t), 1300 * 0.25)

    def test_second_close_refused_and_corrections_are_new_lines(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        r("close", "--id", "T0001", "--price", "83900", "--reason", "target", "--time", "2026-11-24T10:30:00Z", now=NOW + dt.timedelta(hours=1))
        before = r.raw()
        self.assertEqual(r("close", "--id", "T0001", "--price", "80000", "--reason", "stop"), 2)
        self.assertEqual(r.raw(), before)
        self.assertEqual(r("correct", "--id", "T0001", "--set", "exit_price=83800", "--reason", "typo"), 0)
        self.assertTrue(r.raw().startswith(before))
        lines = r.raw().splitlines()
        self.assertEqual(len(lines), 3)
        self.assertEqual(json.loads(lines[2])["kind"], "correction")
        t = store.fold(store.read_lines(r.path))[0]
        self.assertEqual(t["exit_price"], 83800.0)
        self.assertEqual(t["corrections"], 1)
        # a correction that would break a rule writes nothing
        before = r.raw()
        self.assertEqual(r("correct", "--id", "T0001", "--set", "stop=90000", "--reason", "bad"), 2)
        self.assertEqual(r.raw(), before)
        # void hides it from the statistics, the line stays
        self.assertEqual(r("correct", "--id", "T0001", "--set", "voided=true", "--reason", "demo trade"), 0)
        t = store.fold(store.read_lines(r.path))[0]
        self.assertTrue(t["voided"])
        self.assertEqual(store.stats([t])["n"], 0)

    def test_rules(self):
        r = Run(self)
        bad = [["--tag", "astrology"], ["--thesis", "two\nlines"], ["--stop", "83000"], ["--target", "80000"], ["--size", "0"], ["--entry", "-5"]]
        for extra in bad:
            argv = list(ADD)
            key = extra[0]
            i = argv.index(key)
            argv[i + 1] = extra[1]
            self.assertEqual(r(*argv, ch=FakeChannels(chans()), br=FakeBrief(brief())), 2, extra)
        self.assertFalse(os.path.exists(r.path))
        self.assertEqual(r(*ADD, "--time", "2026-11-25T10:00:00Z"), 2)                # the future
        self.assertEqual(r(*ADD, "--time", "2026-11-24 10:00"), 2)                     # no local time guessing
        long_thesis = list(ADD)
        long_thesis[long_thesis.index("--thesis") + 1] = "x" * 201
        self.assertEqual(r(*long_thesis), 2)
        self.assertEqual(r("close", "--id", "T9999", "--price", "1", "--reason", "target"), 2)

    def test_exit_before_entry_refused(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        self.assertEqual(r("close", "--id", "T0001", "--price", "83900", "--reason", "target", "--time", "2026-11-24T09:00:00Z"), 2)

    def test_garbage_lines_and_symlink_are_survived(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        with open(r.path, "a") as fh:
            fh.write("not json\n{\"kind\":\"close\",\"id\":\"T0001\",\"exit_price\":-1}\n[1,2]\n")
        ts = store.fold(store.read_lines(r.path))
        self.assertEqual(len(ts), 1)
        self.assertFalse(ts[0]["closed"])
        link = os.path.join(r.tmp.name, "link.jsonl")
        os.symlink(r.path, link)
        self.assertEqual(store.read_lines(link), [])
        with self.assertRaises(store.JournalError):
            store.append_line({"x": 1}, link)

    def test_ids_increase(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        self.assertEqual([t["id"] for t in store.fold(store.read_lines(r.path))], ["T0001", "T0002"])


class Capture(unittest.TestCase):
    def test_auto_tier_and_score(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        t = store.fold(store.read_lines(r.path))[0]
        self.assertEqual(t["radar_tier"], "STRONG")                              # highest tier among channels holding 82,600 (a WEAK and a STRONG both do)
        self.assertEqual(t["brief_score"], 3)
        c = t["context"]
        self.assertEqual(c["radar_at_entry"]["tf"], "5D")
        self.assertEqual(c["radar_at_entry"]["n_channels_holding_price"], 2)
        self.assertEqual(c["radar_tier_source"], "auto")
        self.assertEqual(c["brief_score_source"], "auto")

    def test_the_symbol_asked_is_the_radar_symbol(self):
        ch = FakeChannels(chans())
        Run(self)(*ADD, ch=ch, br=FakeBrief(brief()))
        self.assertEqual(ch.asked, ["BTCUSDT"])
        ch2 = FakeChannels(chans())
        a = ["add", "--symbol", "XAUUSD", "--side", "long", "--entry", "82600", "--size", "1", "--thesis", "t", "--tag", "news"]
        Run(self)(*a, ch=ch2, br=FakeBrief(brief()))
        self.assertEqual(ch2.asked, ["PAXGUSDT"])
        ch3 = FakeChannels(chans())
        a[2] = "NAS100"
        r = Run(self)
        r(*a, ch=ch3, br=FakeBrief(brief()))
        self.assertEqual(ch3.asked, [])
        self.assertEqual(store.fold(store.read_lines(r.path))[0]["context"]["radar_at_entry"]["state"], "no-radar-for-symbol")

    def test_stale_absent_and_late_entries_get_no_tier(self):
        for ch, state in ((chans(stale=True), "radar-stale"), ({"present": False}, "radar-not-running")):
            r = Run(self)
            r(*ADD, ch=FakeChannels(ch), br=FakeBrief(brief()))
            t = store.fold(store.read_lines(r.path))[0]
            self.assertIsNone(t["radar_tier"])
            self.assertEqual(t["context"]["radar_at_entry"]["state"], state)
        r = Run(self)                                                                # entry logged an hour after the fact: current levels are not the levels of that moment
        r(*ADD, "--time", "2026-11-24T09:00:00Z", ch=FakeChannels(chans()), br=FakeBrief(brief()))
        t = store.fold(store.read_lines(r.path))[0]
        self.assertIsNone(t["radar_tier"])
        self.assertEqual(t["context"]["radar_at_entry"]["state"], "not-captured-entry-time-not-now")

    def test_outside_every_channel_band_records_no_tier(self):
        r = Run(self)
        a = list(ADD)
        a[a.index("--entry") + 1] = "85000"
        a[a.index("--target") + 1] = "86000"
        r(*a, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        t = store.fold(store.read_lines(r.path))[0]
        self.assertIsNone(t["radar_tier"])
        self.assertEqual(t["context"]["radar_at_entry"]["n_channels_holding_price"], 0)

    def test_brief_of_another_day_or_generated_after_entry_is_not_used(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief(day="2026-11-23")))
        t = store.fold(store.read_lines(r.path))[0]
        self.assertIsNone(t["brief_score"])
        self.assertEqual(t["context"]["brief_at_entry"]["state"], "brief-is-for-another-day")
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief(asof="2026-11-24T10:30:00Z")))
        t = store.fold(store.read_lines(r.path))[0]
        self.assertIsNone(t["brief_score"])
        self.assertTrue(t["context"]["brief_at_entry"]["brief_after_entry"])

    def test_manual_override_and_no_capture(self):
        r = Run(self)
        r(*ADD, "--radar-tier", "MAJOR", "--brief-score", "-2", ch=FakeChannels(chans()), br=FakeBrief(brief()))
        t = store.fold(store.read_lines(r.path))[0]
        self.assertEqual((t["radar_tier"], t["brief_score"]), ("MAJOR", -2))
        self.assertEqual((t["context"]["radar_tier_source"], t["context"]["brief_score_source"]), ("manual", "manual"))
        ch = FakeChannels(chans())
        r = Run(self)
        r(*ADD, "--no-capture", ch=ch, br=FakeBrief(brief()))
        self.assertEqual(ch.asked, [])
        self.assertIsNone(store.fold(store.read_lines(r.path))[0]["radar_tier"])


class Hardening(unittest.TestCase):
    def test_missing_or_garbage_brief_asof_is_not_used(self):
        for asof in (None, "garbage", ""):
            r = Run(self)
            b = brief()
            b["asof"] = asof
            r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(b))
            t = store.fold(store.read_lines(r.path))[0]
            self.assertIsNone(t["brief_score"], asof)
            self.assertIsNone(t["context"]["brief_at_entry"]["brief_after_entry"])
            self.assertNotIn("brief_score_source", t["context"])

    def test_torn_last_line_is_closed_and_ids_come_from_the_file(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        with open(r.path, "a") as fh:
            fh.write('{"kind":"entry","id":"T00')                                   # a torn write, no newline
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        raw = r.raw().splitlines()
        self.assertEqual(len(raw), 3)
        self.assertEqual(json.loads(raw[2])["kind"], "entry")
        self.assertEqual(store.count_unreadable(r.path), 1)
        # id allocation uses the lines on disk, not a stale read made before another writer appended
        stale = store.read_lines(r.path)
        store.append_line({"kind": "entry", "id": "X"}, r.path, assign_id=True)
        again = store.append_line({"kind": "entry"}, r.path, assign_id=True)
        self.assertEqual(again["id"], "T%04d" % (sum(1 for x in store.read_lines(r.path) if x.get("kind") == "entry")))
        self.assertGreater(len(store.read_lines(r.path)), len(stale))

    def test_id_is_allocated_inside_the_lock_from_the_file_not_from_an_earlier_read(self):
        """A second writer appends AFTER this process read the file and BEFORE it takes the lock (simulated inside the radar accessor, which build_entry calls in between).
        Allocating the id from the earlier snapshot (the stale-read mutation) would give both entries T0002; the lock-time allocation gives T0003."""
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))

        class Racer(FakeChannels):
            def get(inner, sid=None):
                store.append_line({"kind": "entry", "v": 1, "symbol": "BTCUSD", "side": "long", "entry_price": 1.0, "entry_time": "2026-11-24T09:00:00Z", "size": 1.0,
                                   "thesis": "other terminal", "tags": ["news"]}, r.path, assign_id=True)
                return super().get(sid)
        r(*ADD, ch=Racer(chans()), br=FakeBrief(brief()))
        ids = [x["id"] for x in store.read_lines(r.path) if x.get("kind") == "entry"]
        self.assertEqual(ids, ["T0001", "T0002", "T0003"])
        self.assertEqual(len(set(ids)), 3)

    def test_show_stats_reports_unreadable_and_ignored_lines(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        with open(r.path, "a") as fh:
            fh.write("not json\n" + json.dumps({"kind": "close", "id": "T0001", "exit_price": -1}) + "\n")
        r("show-stats")
        self.assertIn("WARNING: 1 line(s)", r.text())
        self.assertIn("1 broke a rule", r.text())

    def test_correcting_tier_or_score_marks_the_source_corrected(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        r("correct", "--id", "T0001", "--set", "brief_score=-1", "--set", "radar_tier=MAJOR", "--reason", "my read")
        t = store.fold(store.read_lines(r.path))[0]
        self.assertEqual((t["brief_score"], t["radar_tier"]), (-1, "MAJOR"))
        self.assertEqual((t["context"]["brief_score_source"], t["context"]["radar_tier_source"]), ("corrected", "corrected"))


class Stats(unittest.TestCase):
    def mk(self, entry, exit_, tags=("news",), side="long", stop=None, tier=None, score=None):
        return {"id": "x", "side": side, "entry_price": entry, "exit_price": exit_, "size": 1.0, "stop": stop, "tags": list(tags), "closed": True, "voided": False, "radar_tier": tier, "brief_score": score}

    def test_numbers(self):
        ts = [self.mk(100, 102, stop=99), self.mk(100, 99, stop=99), self.mk(100, 101, stop=99), self.mk(100, 98, stop=99), self.mk(100, 103, stop=99)]
        s = store.stats(ts)
        self.assertEqual((s["n"], s["wins"], s["losses"]), (5, 3, 2))
        self.assertAlmostEqual(s["profit_factor"], 6 / 3)
        self.assertAlmostEqual(s["mean_r"], (2 - 1 + 1 - 2 + 3) / 5)
        self.assertTrue(s["underpowered"])
        self.assertIsNotNone(s["mean_return_ci95"])
        self.assertEqual(store.stats(ts[:3])["mean_return_ci95"], None)
        lo, hi = s["win_rate_ci95"]
        self.assertTrue(0 <= lo < 0.6 < hi <= 1)

    def test_short_side_sign(self):
        self.assertAlmostEqual(store.signed_return(self.mk(100, 98, side="short")), 0.02)
        self.assertAlmostEqual(store.points_pnl(self.mk(100, 98, side="short")), 2.0)

    def test_groups_overlap_and_unknown(self):
        ts = [self.mk(100, 101, tags=("news", "fear-flush"), tier="STRONG", score=3), self.mk(100, 99, tags=("news",), score=-3), self.mk(100, 101, tags=("fear-flush",), score=0)]
        g = store.tag_stats(ts)
        self.assertEqual((g["news"]["n"], g["fear-flush"]["n"]), (2, 2))
        self.assertEqual(set(store.tier_stats(ts)), {"STRONG", "unknown"})
        self.assertEqual(set(store.brief_stats(ts)), {"bullish (+2 or more)", "bearish (-2 or less)", "neutral (-1 to +1)"})

    def test_empty_and_open_trades_do_not_count(self):
        self.assertEqual(store.stats([])["n"], 0)
        t = self.mk(100, 101)
        t["closed"] = False
        self.assertEqual(store.stats([t])["n"], 0)

    def test_show_stats_and_list_run_and_say_underpowered(self):
        r = Run(self)
        r(*ADD, ch=FakeChannels(chans()), br=FakeBrief(brief()))
        r("close", "--id", "T0001", "--price", "81000", "--reason", "stop", "--time", "2026-11-24T10:30:00Z", now=NOW + dt.timedelta(hours=1))
        self.assertEqual(r("show-stats"), 0)
        txt = r.text()
        self.assertIn("UNDERPOWERED", txt)
        self.assertIn("fear-flush", txt)
        self.assertIn("DESCRIPTIVE ONLY", txt)
        r("list", "--all")
        self.assertIn("T0001", r.text())
        r("list")
        self.assertIn("no open", r.text())


class Hygiene(unittest.TestCase):
    def test_no_network_or_credentials_in_the_journal_code(self):
        for rel in ("scripts/journal.py", "src/journal/store.py", "app/journal.py"):
            src = open(os.path.join(ROOT, rel)).read()
            for bad in ("urllib", "socket", "requests", "http.client", "subprocess", "os.system", "token", "api_key", "password", "TelegramSender", "mt5", "MetaTrader"):
                self.assertFalse(bad in src, "%s mentions %s" % (rel, bad))


if __name__ == "__main__":
    unittest.main()
