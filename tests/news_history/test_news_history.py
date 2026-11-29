"""D56 news history study: event schema, the sealed-year guard, the z-score maths, the aggregation, the live filter and the endpoint. No test touches the network."""
import calendar
import copy
import http.client
import json
import math
import os
import random
import tempfile
import threading
import unittest
from urllib.parse import parse_qs, urlsplit

from app import news_history as app_nh
from app import server as srv
from src.news_history import hourly, live_filter, schema, study
from src.replay import windows as W
from src.replay.store import ReplayStore

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
RAW_REAL = os.path.join(ROOT, "data", "raw", "binance")


def ts(y, m, d, h=0, mi=0):
    return calendar.timegm((y, m, d, h, mi, 0))


def iso(t):
    return "%04d-%02d-%02dT%02d:%02d:%02dZ" % tuple(__import__("time").gmtime(t)[:6])


def ev(t, cat="regulation", precision="hour", eid="x1"):
    return {"id": eid, "ts_utc": iso(t), "ts": t, "precision": precision, "headline": "h", "category": cat, "source_url": "https://example.org/x", "verified": False, "verification": "none", "note": "", "outcome_in_headline": False}


def write_month(raw, y, m, start, end, base=100.0, seed=1, poison=False, jump_at=None, jump_mult=1.0):
    """A synthetic 1m file for the part of month (y, m) between start and end (unix seconds)."""
    rnd = random.Random(seed)
    price = base
    with open(os.path.join(raw, "BTCUSDT_1m_%04d-%02d.csv" % (y, m)), "w") as fh:
        fh.write("ts_utc_epoch,open,high,low,close,volume\n")
        t = start
        while t < end:
            o = price
            price = 999999.0 if poison else max(1.0, price * math.exp(rnd.gauss(0, 0.0008)))
            if t == jump_at:
                price *= jump_mult
            fh.write("%d,%r,%r,%r,%r,1.0\n" % (t, o, max(o, price) + 0.01, min(o, price) - 0.01, price))
            t += 60


class Events(unittest.TestCase):
    def test_the_committed_events_load_and_are_clean(self):
        evs = schema.load_events()
        self.assertGreaterEqual(len(evs), 100)
        self.assertEqual(len({e["id"] for e in evs}), len(evs))
        self.assertTrue(all(not W.in_sealed(e["ts"]) and e["ts"] < W.SEAL_START for e in evs))      # nothing after Sep 2025 yet (Oct 2026 onward accrues later)
        self.assertEqual({e["category"] for e in evs}, set(schema.CATEGORIES))
        self.assertTrue(any(e["verified"] for e in evs) and any(not e["verified"] for e in evs))
        for e in evs:
            self.assertEqual(e["verified"], e["verification"] == "fetched")
            self.assertTrue(e["source_url"].startswith("https://"))

    def test_scheduled_events_are_the_complete_calendar_at_the_right_utc_minute(self):
        """Every CPI release and every scheduled FOMC decision 2020-01 to 2025-09, minute precision, 08:30 ET / 14:00 ET converted with real US daylight saving rules."""
        try:
            from zoneinfo import ZoneInfo
            ny = ZoneInfo("America/New_York")
        except Exception:
            self.skipTest("no zoneinfo database")
        import datetime
        evs = schema.load_events()
        cpi = [e for e in evs if e["category"] == "cpi_shock"]
        fomc = [e for e in evs if e["category"] == "fomc_decision"]
        self.assertEqual(len(cpi), 69)                                                  # 12 x 5 (2020-2024) + 9 (Jan-Sep 2025)
        self.assertEqual(len(fomc), 45)                                                 # 7 + 8 x 4 + 6, emergency meetings are fed_unscheduled
        self.assertEqual(len({(datetime.datetime.utcfromtimestamp(e["ts"]).year, datetime.datetime.utcfromtimestamp(e["ts"]).month) for e in cpi}), 69)       # one per month
        for group, hh, mm in ((cpi, 8, 30), (fomc, 14, 0)):
            for e in group:
                self.assertEqual(e["precision"], "minute", e["id"])
                self.assertFalse(e["outcome_in_headline"])
                self.assertEqual(e["verification"], "fetched")
                local = datetime.datetime.fromtimestamp(e["ts"], datetime.timezone.utc).astimezone(ny)
                self.assertEqual((local.hour, local.minute, local.second), (hh, mm, 0), e["id"])
        winter = [e for e in cpi if e["ts_utc"].endswith("13:30:00Z")]
        summer = [e for e in cpi if e["ts_utc"].endswith("12:30:00Z")]
        self.assertTrue(winter and summer and len(winter) + len(summer) == 69)
        self.assertEqual([e["ts_utc"] for e in cpi if e["id"] == "e20220310-cpi"], ["2022-03-10T13:30:00Z"])     # still EST: US DST began 2022-03-13
        self.assertEqual([e["ts_utc"] for e in cpi if e["id"] == "e20230314-cpi"], ["2023-03-14T12:30:00Z"])     # EDT: DST began 2023-03-12

    def test_review_fixes_in_the_committed_events(self):
        evs = {e["id"]: e for e in schema.load_events()}
        for i in ("e20241111-01", "e20250707-01"):                                      # day from memory: not verified
            self.assertFalse(evs[i]["verified"], i)
        self.assertEqual(evs["e20250515-01"]["category"], "exchange_collapse_hack")       # Coinbase data breach is not a quantum story
        import re
        bad = re.compile(r"BTC (drops|falls|crash|record|under|rall|surg|plung)|\bbitcoin (drops|falls|crash|record|plung)|record \d|under \d+k|Dow -|Nikkei -\d|-\d+(\.\d)?%", re.I)
        for e in evs.values():
            self.assertIsNone(bad.search(e["headline"]), e["headline"])                   # no price outcome left in any headline
        flagged = [e for e in evs.values() if e["outcome_in_headline"]]
        self.assertGreaterEqual(len(flagged), 5)
        for e in evs.values():
            if e["verified"]:
                self.assertEqual(e["verification"], "fetched")
        self.assertEqual({e["category"] for e in evs.values() if e["category"] in schema.SCHEDULED_CATEGORIES}, {"cpi_shock", "fomc_decision"})

    def test_sealed_dates_are_rejected_at_the_edges_and_inside(self):
        for t in (W.SEAL_START, W.SEAL_START + 3600, ts(2026, 3, 1), W.SEAL_END - 1):
            with self.assertRaises(schema.EventError):
                schema.validate_event(ev(t))
        for t in (W.SEAL_START - 1, W.SEAL_END):
            schema.validate_event(ev(t))

    def test_schema_is_strict(self):
        good = ev(ts(2024, 1, 10, 21))
        schema.validate_event(good)
        for k, v in (("category", "bogus"), ("source_url", "http://x.org"), ("verified", True), ("precision", "second"), ("outcome_in_headline", "no"), ("ts", good["ts"] + 1), ("ts_utc", "2024-01-10")):
            bad = copy.deepcopy(good)
            bad[k] = v
            with self.assertRaises(schema.EventError, msg=k):
                schema.validate_event(bad)
        bad = dict(good, extra=1)
        with self.assertRaises(schema.EventError):
            schema.validate_event(bad)
        with self.assertRaises(schema.EventError):
            schema.validate_event(ev(ts(2019, 12, 31)))

    def test_a_file_with_a_sealed_event_fails_to_load(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "events.json")
            json.dump({"events": [ev(ts(2024, 1, 1)), ev(ts(2026, 1, 5), eid="x2")]}, open(p, "w"))
            with self.assertRaises(schema.EventError):
                schema.load_events(p)


class SealedGuard(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.raw = os.path.join(self.tmp.name, "raw")
        self.cache = os.path.join(self.tmp.name, "cache")
        os.makedirs(self.raw)
        write_month(self.raw, 2025, 7, ts(2025, 7, 1), ts(2025, 8, 1), seed=1)
        write_month(self.raw, 2025, 8, ts(2025, 8, 1), ts(2025, 9, 1), base=100, seed=2)
        write_month(self.raw, 2025, 9, ts(2025, 9, 1), ts(2025, 10, 1), base=100, seed=3)
        write_month(self.raw, 2025, 10, ts(2025, 10, 1), ts(2025, 11, 1), seed=4, poison=True)          # a SEALED month with absurd prices: must never be read
        self.sealed_path = os.path.join(self.raw, "BTCUSDT_1m_2025-10.csv")

    def tearDown(self):
        self.tmp.cleanup()

    def store(self, **kw):
        return ReplayStore(raw_dir=self.raw, cache_dir=self.cache, **kw)

    def test_hourly_refuses_any_range_touching_the_seal_and_never_opens_the_sealed_month(self):
        st = self.store()
        for a, b in ((W.SEAL_START - 3600, W.SEAL_START + 3600), (W.SEAL_START, W.SEAL_START + 3600), (ts(2026, 1, 1), ts(2026, 2, 1)), (W.SEAL_END - 3600, W.SEAL_END + 3600)):
            with self.assertRaises(W.RangeError):
                hourly.load_hourly(st, a, b)
        bars = hourly.load_hourly(st, ts(2025, 9, 25), W.SEAL_START)
        self.assertTrue(bars)
        self.assertTrue(all(t < W.SEAL_START for t in bars))
        self.assertTrue(all(c < 1e6 for (_, c) in bars.values()))                       # no poison price
        self.assertNotIn(self.sealed_path, st.opened)
        self.assertFalse([p for p in st.opened if "2025-10" in p])

    def test_unaligned_ranges_are_refused(self):
        with self.assertRaises(W.RangeError):
            hourly.load_hourly(self.store(), ts(2025, 9, 1, 0, 30), ts(2025, 9, 2))                  # offsets differ
        with self.assertRaises(W.RangeError):
            hourly.load_hourly(self.store(), ts(2025, 9, 1, 0, 30), ts(2025, 10, 1, 0, 30))          # same offset but overlaps the seal

    def test_offset_bars_start_at_the_event_minute(self):
        st = self.store()
        bars = hourly.load_hourly(st, ts(2025, 9, 2, 0, 30), ts(2025, 9, 3, 0, 30))
        self.assertEqual(len(bars), 24)
        self.assertTrue(all(t % 3600 == 1800 for t in bars))
        raw = {r[0]: r for r in st.minutes(ts(2025, 9, 2), ts(2025, 9, 3, 2))}
        t = ts(2025, 9, 2, 12, 30)
        self.assertEqual(bars[t], (raw[t][1], raw[t + 3540][4]))                                     # open of 12:30, close of 13:29

    def test_a_move_at_1231_is_captured_for_a_1230_minute_event_and_missed_by_hour_rounding(self):
        write_month(self.raw, 2025, 9, ts(2025, 9, 1), ts(2025, 10, 1), base=100, seed=3, jump_at=ts(2025, 9, 10, 12, 31), jump_mult=1.05)
        st = self.store()
        e_min = ev(ts(2025, 9, 10, 12, 30), precision="minute", eid="m")
        e_hr = ev(ts(2025, 9, 10, 12, 30), precision="hour", eid="h")                                 # same instant, old method: enters at 13:00, after the move
        res = study.run([e_min, e_hr], st, now=ts(2026, 11, 27))
        by = {r["id"]: r for r in res["events"]}
        self.assertEqual(by["m"]["method"], "minute_open")
        self.assertEqual(by["h"]["method"], "hour_open")
        self.assertEqual(by["m"]["entry_ts"], ts(2025, 9, 10, 12, 30))
        self.assertEqual(by["h"]["entry_ts"], ts(2025, 9, 10, 13, 0))
        self.assertGreater(by["m"]["h"]["1h"]["ret_pct"], 4.0)                                       # the +5% at 12:31 is inside the minute event's first hour
        self.assertGreater(by["m"]["h"]["1h"]["z"], 4.0)
        self.assertTrue(by["m"]["h"]["1h"]["hit"])
        self.assertLess(abs(by["h"]["h"]["1h"]["ret_pct"]), 2.0)                                     # the hour-rounded event missed it
        self.assertFalse(by["h"]["h"]["1h"]["hit"])
        self.assertIsNotNone(by["m"]["h"]["24h"]["z"])                                               # (24h return is noise-dominated in this synthetic walk, so only its existence is asserted)
        self.assertEqual(res["sealed"]["grids_offset_min"], [0, 30])
        self.assertEqual(res["sealed"]["rows_read_from_sealed"], 0)

    def test_minute_baseline_has_no_look_ahead_and_uses_the_same_minute_of_hour(self):
        write_month(self.raw, 2025, 9, ts(2025, 9, 1), ts(2025, 10, 1), base=100, seed=3)
        st = self.store()
        e = ev(ts(2025, 9, 10, 12, 30), precision="minute", eid="m")
        a = study.run([e], st, now=ts(2026, 11, 27))["events"][0]
        write_month(self.raw, 2025, 9, ts(2025, 9, 1), ts(2025, 10, 1), base=100, seed=3, jump_at=ts(2025, 9, 10, 12, 31), jump_mult=3.0)    # a huge move AT the event: must not change the baseline
        b = study.run([e], self.store(), now=ts(2026, 11, 27))["events"][0]
        for k in ("1h", "4h", "24h"):
            self.assertEqual(a["h"][k]["n_base"], b["h"][k]["n_base"])
            self.assertGreater(a["h"][k]["n_base"], 360)
        pre = study.pre_series(self.store(), 1800)
        self.assertEqual(pre.t0 % 3600, 1800)
        self.assertLessEqual(pre.t1, W.SEAL_START)                                                   # the last 12:30-grid bar ends at or before the seal

    def test_the_sealed_row_counter_counts_rows_it_sees(self):
        class Leaky:
            opened = []

            def minutes(self, a, b):
                return [[a, 1.0, 1.0, 1.0, 1.0, 1.0], [W.SEAL_START + 60, 9.0, 9.0, 9.0, 9.0, 1.0]]            # a store that wrongly returns a sealed row
        c = hourly.new_counter()
        bars = hourly.load_hourly(Leaky(), ts(2025, 9, 1), ts(2025, 9, 1, 1), c)
        self.assertEqual(c["rows_read_from_sealed"], 1)
        self.assertEqual(c["rows_loaded"], 2)
        self.assertTrue(all(t < W.SEAL_START for t in bars))                                         # and the sealed row never reaches a bar
        c2 = hourly.new_counter()
        hourly.load_hourly(self.store(), ts(2025, 9, 1), ts(2025, 9, 2), c2)
        self.assertEqual(c2["rows_read_from_sealed"], 0)
        self.assertGreater(c2["rows_loaded"], 1000)

    def test_the_whole_study_reads_no_sealed_row_and_gives_no_value_that_would_need_one(self):
        st = self.store()
        e_ok = ev(ts(2025, 9, 20, 12), eid="a")
        e_edge = ev(ts(2025, 9, 30, 21), eid="b")                                       # the 4h window (21:00-01:00) and the 24h window would end after the seal
        e_late = ev(ts(2026, 10, 5, 12), eid="c")                                       # after the seal but within 30 days of it: no baseline, no read, no fetch
        res = study.run([e_ok, e_edge, e_late], st, now=ts(2026, 11, 27))
        by = {r["id"]: r for r in res["events"]}
        self.assertIsNotNone(by["a"]["h"]["24h"]["z"])
        self.assertIsNotNone(by["b"]["h"]["1h"]["z"])
        self.assertIsNone(by["b"]["h"]["24h"]["z"])                                      # would need sealed candles
        self.assertGreater(by["b"]["entry_ts"] + 4 * 3600, W.SEAL_START)                # the 4h window crosses the seal ...
        self.assertIsNone(by["b"]["h"]["4h"]["z"])                                       # ... so it gets no return, no z, no hit
        self.assertIsNone(by["b"]["h"]["4h"]["ret_pct"])
        self.assertIsNone(by["b"]["h"]["4h"]["hit"])
        self.assertEqual(res["sealed"]["rows_read_from_sealed"], 0)                      # a measured count (see test_the_sealed_row_counter_counts)
        self.assertEqual(res["sealed"]["sealed_files_opened"], 0)
        self.assertGreater(res["sealed"]["rows_loaded"], 0)
        row = res["by_category"]["regulation"]
        self.assertEqual(row["h"]["1h"]["n"], 2)                                         # a and b have a 1h value (c has none: no baseline after the seal)
        self.assertEqual(row["h"]["4h"]["n"], 1)                                         # the seal-crossing event b is excluded from the 4h statistics
        self.assertEqual(row["h"]["24h"]["n"], 1)
        self.assertTrue(all(v["z"] is None for v in by["c"]["h"].values()))
        self.assertNotIn(self.sealed_path, st.opened)
        self.assertFalse([p for p in st.opened if "2025-10" in p])
        self.assertEqual(st.fetch_urls, [])
        for r in res["events"]:
            for v in r["h"].values():
                self.assertTrue(v["ret_pct"] is None or abs(v["ret_pct"]) < 50)           # the 999999 poison price would give a huge return

    def test_a_late_event_fetches_only_from_the_floor_on(self):
        urls = []

        def fetcher(url):
            urls.append(url)
            q = parse_qs(urlsplit(url).query)
            a, b = int(q["startTime"][0]) // 1000, (int(q["endTime"][0]) + 1) // 1000
            rows, t = [], a
            while t < b and len(rows) < 1000:
                px = 100 + (t // 60 * 7919 % 13) / 100.0
                rows.append([t * 1000, str(px), str(px + 1), str(px - 1), str(px + 0.1), "1.0", 0, 0, 0, "0.5", 0, 0])
                t += 60
            return json.dumps(rows).encode()
        now = ts(2026, 11, 27)
        st = self.store(fetcher=fetcher, now=lambda: now)
        res = study.run([ev(ts(2026, 11, 10, 12), eid="late")], st, now=now)
        self.assertTrue(urls)
        for u in urls:
            self.assertGreaterEqual(int(parse_qs(urlsplit(u).query)["startTime"][0]) // 1000, W.SEAL_END)
        self.assertEqual(res["events"][0]["h"]["1h"]["n_base"] > 0, True)                # a full 30-day baseline existed from the floor on
        self.assertNotIn(self.sealed_path, st.opened)


class Maths(unittest.TestCase):
    def test_z_matches_a_hand_computation(self):
        t0 = ts(2025, 1, 1)
        n = 800
        rnd = random.Random(5)
        bars, price = {}, 100.0
        for k in range(n):
            r = rnd.gauss(0, 0.01)
            if k == 750:
                r = 0.06
            o, c = price, price * math.exp(r)
            bars[t0 + k * 3600] = (o, c)
            price = c
        s = study.Series(bars, t0, t0 + n * 3600)

        def lr(j, h):
            return math.log(bars[t0 + (j + h - 1) * 3600][1] / bars[t0 + j * 3600][0])
        for h in (1, 4, 24):
            base = [lr(j, h) for j in range(750 - 720, 750 - h + 1)]                  # starts whose window ended before bar 750
            mean = sum(base) / len(base)
            sd = math.sqrt(sum((v - mean) ** 2 for v in base) / (len(base) - 1))
            simple, z, nb = s.z_at(750, h)
            self.assertEqual(nb, len(base))
            self.assertAlmostEqual(z, (lr(750, h) - mean) / sd, places=6)
            self.assertAlmostEqual(simple, math.exp(lr(750, h)) - 1, places=9)
        self.assertGreater(s.z_at(750, 1)[1], 4)

    def test_baseline_never_includes_the_event_window_or_anything_after(self):
        t0 = ts(2025, 1, 1)
        n = 800
        bars = {}
        price = 100.0
        for k in range(n):
            r = 0.001 if k % 2 == 0 else -0.001
            o, c = price, price * math.exp(r)
            bars[t0 + k * 3600] = (o, c)
            price = c
        a = study.Series(dict(bars), t0, t0 + n * 3600)
        bars2 = dict(bars)
        for k in range(750, 800):                                                        # change only bars at and after the event
            o, c = bars[t0 + k * 3600]
            bars2[t0 + k * 3600] = (o * 3, c * 5)
        b = study.Series(bars2, t0, t0 + n * 3600)
        for h in (1, 4, 24):
            self.assertEqual(a.baseline(750, h), b.baseline(750, h))

    def test_missing_candles_and_short_baselines_give_no_z(self):
        t0 = ts(2025, 1, 1)
        bars = {t0 + k * 3600: (100.0, 100.0 * (1 + 0.001 * (k % 3))) for k in range(800) if not (200 <= k < 650)}
        s = study.Series(bars, t0, t0 + 800 * 3600)
        self.assertIsNone(s.z_at(750, 1)[1])                                             # fewer than 360 valid baseline starts
        self.assertIsNone(s.z_at(10, 1)[1])                                              # baseline would start before the data
        self.assertEqual(s.z_at(-1, 1), (None, None, 0))
        self.assertEqual(s.z_at(5000, 1), (None, None, 0))

    def test_entry_hour_rounds_up(self):
        self.assertEqual(study.entry_hour(ts(2024, 1, 1, 14, 0)), ts(2024, 1, 1, 14))
        self.assertEqual(study.entry_hour(ts(2024, 1, 1, 14, 1)), ts(2024, 1, 1, 15))

    def test_binom_tail(self):
        self.assertAlmostEqual(study.binom_tail(10, 0, 0.3), 1.0)
        self.assertAlmostEqual(study.binom_tail(1, 1, 0.3), 0.3)
        self.assertAlmostEqual(study.binom_tail(3, 2, 0.5), 0.5)

    def _base(self, plain=0.05, hour=0.05):
        return {0: {k: {"share": plain, "share_by_utc_hour": [hour] * 24} for k in ("1h", "4h", "24h")}}

    def _res(self, i, cat, zs, entry=0, outcome=False, precision="day"):
        return {"id": str(i), "category": cat, "group": schema.group_of(cat), "precision": precision, "offset_min": 0, "outcome_in_headline": outcome, "entry_ts": entry,
                "h": {"1h": {"z": zs[0]}, "4h": {"z": zs[1]}, "24h": {"z": zs[2]}}}

    def test_aggregate_flags_thin_and_applies_the_ratio_rule_to_scheduled_categories_only(self):
        # cpi_shock is SCHEDULED, regulation is CURATED; identical numbers
        rs = []
        for cat, off in (("cpi_shock", 0), ("regulation", 1000)):
            rs += [self._res(off + i, cat, (2.5 if i < 3 else 0.1, 0.0, 0.0), entry=(off + i) * 7 * 86400) for i in range(10)]
        rs += [self._res(5000 + i, "fomc_decision", (3.0, 3.0, 3.0), entry=(5000 + i) * 7 * 86400) for i in range(3)] + [self._res(6000, "macro_shock", (None, None, None), entry=6000 * 86400)]
        study.mark_clusters(rs)
        out = study.aggregate(rs, self._base(), ["cpi_shock", "regulation", "fomc_decision", "macro_shock"])
        a = out["cpi_shock"]
        self.assertFalse(a["thin"])
        self.assertTrue(out["fomc_decision"]["thin"])
        self.assertEqual(a["h"]["1h"]["n_hit"], 3)
        self.assertEqual(a["h"]["1h"]["n_up"], 3)
        self.assertTrue(a["h"]["1h"]["meets_ratio_rule"])
        self.assertTrue(a["h"]["1h"]["qualifies"])                                       # 30% >= 1.5 x 5%, n = 10, scheduled
        self.assertFalse(a["h"]["4h"]["qualifies"])
        self.assertTrue(out["regulation"]["h"]["1h"]["meets_ratio_rule"])                # same numbers: the pattern is shown ...
        self.assertFalse(out["regulation"]["h"]["1h"]["qualifies"])                      # ... but a curated category never qualifies
        self.assertFalse(out["regulation"]["qualifies"])
        self.assertFalse(out["fomc_decision"]["qualifies"])                              # thin: n < 8 never qualifies
        self.assertEqual(out["macro_shock"]["h"]["1h"]["n"], 0)
        self.assertEqual(out["ALL"]["n_events"], 24)
        self.assertFalse(out["ALL"]["qualifies"])

    def test_the_ratio_rule_uses_the_same_utc_hour_base_rate(self):
        # 3 hits in 10 (30%): plain base 5% would qualify, but the same-UTC-hour base 25% (1.5 x 25% = 37.5%) does not
        rs = [self._res(i, "cpi_shock", (2.5 if i < 3 else 0.1, 0.0, 0.0), entry=i * 7 * 86400) for i in range(10)]
        study.mark_clusters(rs)
        row = study.aggregate(rs, self._base(plain=0.05, hour=0.25), ["cpi_shock"])["cpi_shock"]
        v = row["h"]["1h"]
        self.assertEqual((v["base_rate"], v["base_rate_same_utc_hour"]), (0.05, 0.25))
        self.assertEqual(v["ratio"], 6.0)
        self.assertEqual(v["ratio_same_utc_hour"], 1.2)
        self.assertFalse(v["qualifies"])
        self.assertFalse(row["qualifies"])
        row2 = study.aggregate(rs, self._base(plain=0.05, hour=0.2), ["cpi_shock"])["cpi_shock"]                          # exactly 1.5 x 20% = 30%
        self.assertTrue(row2["h"]["1h"]["qualifies"])

    def test_clusters_collapse_same_category_events_whose_24h_windows_overlap_and_outcome_events_never_count(self):
        d = 86400
        rs = [self._res("a", "etf", (3.0, 0, 0), entry=100 * d), self._res("b", "etf", (3.0, 0, 0), entry=100 * d + 23 * 3600),              # inside a's 24h window -> collapsed
              self._res("c", "etf", (3.0, 0, 0), entry=100 * d + 24 * 3600),                                                               # exactly 24h later: windows touch but do not overlap -> kept
              self._res("d", "regulation", (3.0, 0, 0), entry=100 * d + 3600),                                                             # other category: kept
              self._res("e", "etf", (3.0, 0, 0), entry=200 * d, outcome=True),                                                             # outcome in headline: excluded, and does not head a cluster
              self._res("f", "etf", (3.0, 0, 0), entry=200 * d + 3600)]
        study.mark_clusters(rs)
        got = {r["id"]: (r["in_stats"], r["excluded"], r["cluster_head"]) for r in rs}
        self.assertEqual(got["a"], (True, None, None))
        self.assertEqual(got["b"], (False, "cluster", "a"))
        self.assertEqual(got["c"], (True, None, None))
        self.assertEqual(got["d"], (True, None, None))
        self.assertEqual(got["e"], (False, "outcome_in_headline", None))
        self.assertEqual(got["f"], (True, None, None))
        row = study.aggregate(rs, self._base(), ["etf", "regulation"])["etf"]
        self.assertEqual((row["n_events_raw"], row["n_events"], row["n_cluster_collapsed"], row["n_excluded_outcome"]), (5, 3, 1, 1))
        self.assertEqual((row["h"]["1h"]["n_raw"], row["h"]["1h"]["n"]), (5, 3))               # raw n beside the cluster-adjusted n
        self.assertEqual(row["h"]["1h"]["n_hit"], 3)

    def test_entry_of_uses_the_event_minute_only_for_minute_precision(self):
        t = ts(2024, 1, 11, 13, 30)
        self.assertEqual(study.entry_of(ev(t, precision="minute")), (t, 1800, "minute_open"))
        self.assertEqual(study.entry_of(ev(t, precision="hour")), (ts(2024, 1, 11, 14), 0, "hour_open"))
        self.assertEqual(study.entry_of(ev(t, precision="day")), (ts(2024, 1, 11, 14), 0, "hour_open"))
        with self.assertRaises(schema.EventError):                                                                                       # a minute event must sit on a whole minute
            schema.validate_event(dict(ev(t + 5, precision="minute")))
        with self.assertRaises(schema.EventError):                                                                                       # a scheduled event must be minute-precise
            schema.validate_event(ev(t, cat="cpi_shock", precision="hour"))

    @unittest.skipUnless(os.path.isdir(RAW_REAL), "local 1m data not present")
    def test_the_committed_study_matches_its_events_and_never_counts_sealed_data(self):
        d = json.load(open(os.path.join(ROOT, "data", "news_history", "study.json")))
        self.assertEqual(d["sealed"]["rows_read_from_sealed"], 0)
        self.assertEqual(d["sealed"]["data_range"][1], W.SEAL_START)
        evs = {e["id"]: e for e in schema.load_events()}
        self.assertEqual({r["id"] for r in d["events"]}, set(evs))
        for r in d["events"]:
            for key, v in r["h"].items():
                if v["z"] is not None:
                    self.assertLessEqual(r["entry_ts"] + int(key[:-1]) * 3600, W.SEAL_START)
        for h, b in d["base_rate"].items():
            self.assertTrue(0.01 < b["share"] < 0.2, (h, b["share"]))
        for off, rates in d["base_rate_by_offset_min"].items():
            for h, b in rates.items():
                self.assertTrue(0.01 < b["share"] < 0.2, (off, h, b["share"]))
        for cat, row in d["by_category"].items():
            self.assertEqual(row["thin"], row["n_events"] < 8)
            self.assertLessEqual(row["n_events"], row["n_events_raw"])
            if cat != "ALL":
                self.assertEqual(row["group"], schema.group_of(cat))
                for v in row["h"].values():
                    self.assertLessEqual(v["n"], v["n_raw"])
                    self.assertTrue(not v["qualifies"] or row["group"] == "scheduled")
        self.assertEqual(d["by_group"]["scheduled"]["n_events_raw"], 114)
        self.assertEqual(d["by_group"]["scheduled"]["n_cluster_collapsed"], 0)
        self.assertEqual(d["sealed"]["sealed_files_opened"], 0)
        self.assertGreater(d["sealed"]["rows_loaded"], 1000000)
        for r in d["events"]:
            self.assertEqual(r["method"], "minute_open" if r["precision"] == "minute" else "hour_open")
            self.assertEqual(r["in_stats"], r["excluded"] is None)
            self.assertEqual(r["excluded"] == "outcome_in_headline", evs[r["id"]]["outcome_in_headline"])
            if r["precision"] == "minute":
                self.assertEqual(r["entry_ts"], r["ts"])                                   # measured from the open of the event minute
        # recompute a day-precision event and a :30 minute-precision event end to end through the store
        st = ReplayStore()
        mid = "e20220310-cpi"
        self.assertEqual(evs[mid]["ts_utc"], "2022-03-10T13:30:00Z")
        pre = {0: study.pre_series(st, 0), 1800: study.pre_series(st, 1800)}
        pre_30 = {0: pre[0]}
        first = d["events"][0]
        self.assertEqual(study.event_result(evs[first["id"]], pre_30, st, 0)["h"], first["h"])
        winter = [r for r in d["events"] if r["id"] == "e20220310-cpi"][0]
        self.assertEqual(winter["offset_min"], 30)
        self.assertEqual(study.event_result(evs[mid], {0: pre[0], 1800: pre[1800]}, st, 0)["h"], winter["h"])
        self.assertFalse([p for p in st.opened if any(("2025-%02d" % m) in p for m in (10, 11, 12)) or "2026-" in p])


T0 = 1790000000                                                       # an arbitrary release time (after the seal, so no sealed date is involved)
REL = [(T0, "CPI")]


def cpi_story(dt=600, title="US CPI rises 0.3% in September, in line with forecasts", cat="macro-rates", mag=1):
    return {"magnitude": mag, "category": cat, "ts": T0 + dt, "title": title}


class LiveFilter(unittest.TestCase):
    def setUp(self):
        self.cfg = live_filter.load_mapping()

    def row(self, n, share, base=0.05, hour=None):
        return {"n": n, "share_hit": share, "base_rate": base, "base_rate_same_utc_hour": base if hour is None else hour}

    def test_mapping_keys_are_the_news_impact_categories_and_values_are_history_categories(self):
        from src.news_impact import schema as ni
        self.assertEqual(set(self.cfg["map"]), set(ni.CATEGORIES))
        self.assertEqual(live_filter.NEWS_CATEGORIES, ni.CATEGORIES)
        self.assertEqual(self.cfg["big_magnitude"], 3)
        self.assertIn("2026-11-28", self.cfg["pinned"])

    def test_magnitude_three_is_always_big(self):
        self.assertTrue(live_filter.is_big({"magnitude": 3, "category": "other"}, {}, self.cfg)[0])
        self.assertFalse(live_filter.is_big({"magnitude": 2, "category": "other"}, {}, self.cfg)[0])
        self.assertFalse(live_filter.is_big({"magnitude": True, "category": "other"}, {}, self.cfg)[0])

    def test_category_rule_needs_a_scheduled_category_n_at_least_8_and_1_5x_the_same_hour_base_rate(self):
        by = {"cpi_shock": {"h": {"1h": self.row(12, 0.075), "4h": self.row(12, 0.01), "24h": self.row(12, 0.0)}},                  # exactly 1.5x -> qualifies (macro-rates)
              "fomc_decision": {"h": {"1h": self.row(7, 0.9), "4h": self.row(7, 0.9), "24h": self.row(7, 0.9)}},                  # thin
              "regulation": {"h": {"1h": self.row(40, 0.9), "4h": self.row(40, 0.9), "24h": self.row(40, 0.9)}},                  # curated: huge numbers, still never qualifies
              "war_geopolitics": {"h": {"1h": self.row(40, 0.5), "4h": self.row(40, 0.5), "24h": self.row(40, 0.5)}}}
        self.assertTrue(live_filter.is_big(cpi_story(), by, self.cfg, REL)[0])                 # the release itself: big
        self.assertFalse(live_filter.is_big({"magnitude": 1, "category": "macro-rates"}, by, self.cfg)[0])      # no calendar given: nothing qualifies by category alone
        self.assertFalse(live_filter.is_big({"magnitude": 1, "category": "regulation"}, by, self.cfg)[0])
        self.assertFalse(live_filter.is_big({"magnitude": 1, "category": "geopolitics"}, by, self.cfg)[0])
        self.assertFalse(live_filter.is_big({"magnitude": 1, "category": "other"}, by, self.cfg)[0])
        self.assertFalse(live_filter.is_big({"magnitude": 1, "category": "tech/security"}, by, self.cfg)[0])
        self.assertEqual(set(live_filter.qualifying_history_categories(by, self.cfg)), {"cpi_shock"})
        thin = {"fomc_decision": {"h": {"1h": self.row(7, 0.9)}}}
        self.assertFalse(live_filter.is_big({"magnitude": 1, "category": "macro-rates"}, thin, self.cfg)[0])

    def test_the_filter_uses_the_same_utc_hour_base_rate_not_the_plain_one(self):
        by = {"cpi_shock": {"h": {"1h": self.row(20, 0.2, base=0.05, hour=0.2)}}}                                                 # 4x the plain rate, only 1x the same-hour rate
        self.assertFalse(live_filter.is_big({"magnitude": 1, "category": "macro-rates"}, by, self.cfg)[0])
        by = {"cpi_shock": {"h": {"1h": self.row(20, 0.2, base=0.2, hour=0.05)}}}
        self.assertTrue(live_filter.is_big(cpi_story(), by, self.cfg, REL)[0])
        by = {"cpi_shock": {"h": {"1h": {"n": 20, "share_hit": 0.9, "base_rate": 0.05}}}}                                         # no same-hour rate in the data: not big
        self.assertFalse(live_filter.is_big({"magnitude": 1, "category": "macro-rates"}, by, self.cfg)[0])

    def test_a_macro_rates_story_is_big_only_when_it_is_the_scheduled_release_itself(self):
        by = {"cpi_shock": {"h": {"1h": self.row(20, 0.5), "4h": self.row(20, 0.5), "24h": self.row(20, 0.5)}}, "fomc_decision": {"h": {"1h": self.row(20, 0.5)}}}
        ok = lambda st, rel=REL: live_filter.is_big(st, by, self.cfg, rel)                                       # noqa: E731
        self.assertEqual(ok(cpi_story()), (True, "scheduled CPI release"))
        self.assertEqual(ok(cpi_story(dt=-600))[0], True)                                                        # exactly 10 minutes before: still the release
        self.assertEqual(ok(cpi_story(dt=7200))[0], True)                                                        # exactly 2 hours after
        self.assertFalse(ok(cpi_story(dt=7201))[0])                                                              # one second beyond the window
        self.assertFalse(ok(cpi_story(dt=-601))[0])                                                              # D56b: 10 min + 1 s early is a preview
        self.assertFalse(ok(cpi_story(dt=-7200))[0])                                                             # a "CPI preview" two hours before is NOT the release
        self.assertFalse(ok(cpi_story(dt=2 * 86400))[0])                                                         # a preview two days later or earlier is not the release
        self.assertFalse(ok(cpi_story(title="The Fed enters its blackout period this weekend with a December outlook"))[0])
        self.assertFalse(ok(cpi_story(title="Treasury yields climb as traders wait"))[0])                        # near the time but not about the release
        self.assertFalse(ok(cpi_story(), [(T0, "FOMC")])[0])                                                     # a CPI headline next to an FOMC time is not an FOMC release
        self.assertTrue(ok(cpi_story(title="FOMC holds rates steady"), [(T0, "FOMC")])[0])
        self.assertTrue(ok(cpi_story(title="Fed cuts rates by 25 basis points"), [(T0, "FOMC")])[0])
        self.assertFalse(ok(cpi_story(), [])[0])
        self.assertFalse(ok(cpi_story(), None)[0])
        self.assertTrue(ok(cpi_story(mag=3, title="Markets shrug", dt=5 * 86400), [])[0])                        # magnitude 3 is big whatever the calendar says
        self.assertEqual(ok(cpi_story(mag=3, title="Markets shrug"))[1], "magnitude 3")
        for bad_ts in (None, True, "x"):
            st = cpi_story()
            st["ts"] = bad_ts
            self.assertFalse(ok(st)[0])

    def test_the_mapping_sends_no_tech_security_story_to_quantum(self):
        self.assertEqual(self.cfg["map"]["tech/security"], [])
        self.assertEqual(self.cfg["version"], 2)

    def test_the_committed_study_flags_agree_with_the_recomputed_rule(self):
        d = json.load(open(os.path.join(ROOT, "data", "news_history", "study.json")))
        q = live_filter.qualifying_history_categories(d["by_category"], self.cfg)
        self.assertEqual({c for c, r in d["by_category"].items() if c != "ALL" and r["qualifies"]}, set(q))
        self.assertTrue(set(q) <= set(schema.SCHEDULED_CATEGORIES))


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.server = srv.AppServer(0, _FakeStore())
        cls.port = cls.server.server_address[1]
        cls.th = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def req(self, method, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        hd = {"Host": "127.0.0.1:%d" % self.port}
        hd.update(headers or {})
        c.request(method, path, headers=hd)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body

    def test_summary_and_events(self):
        st, body = self.req("GET", "/api/news-history")
        d = json.loads(body)
        self.assertEqual(st, 200)
        self.assertTrue(d["ok"])
        self.assertIn("NOT A TESTED SIGNAL", d["label"])
        self.assertEqual({r["category"] for r in d["summary"]}, set(schema.CATEGORIES) | {"ALL"})
        self.assertEqual(d["n_events"], len(d["events"]))
        self.assertEqual(d["events"][0]["ts"], max(e["ts"] for e in d["events"]))
        self.assertIn("news_categories_big", d["big_filter"])
        self.assertIn("2026-11-28", d["big_filter"]["mapping_pinned"])

    def test_category_and_limit_filters(self):
        d = json.loads(self.req("GET", "/api/news-history?category=fomc_decision&limit=5")[1])
        self.assertEqual(len(d["events"]), 5)
        self.assertTrue(all(e["category"] == "fomc_decision" for e in d["events"]))
        self.assertEqual(d["filter"], {"category": "fomc_decision", "limit": 5})

    def test_bad_queries_are_400(self):
        for q in ("?x=1", "?category=bogus", "?category=fomc_decision&category=etf", "?limit=0", "?limit=501", "?limit=1e2", "?limit=-1", "?limit=%C2%B2", "?limit=", "?category=", "?limit=5&y=2", "?category=etf&limit=1&z=1&w=2&v=3"):
            self.assertEqual(self.req("GET", "/api/news-history" + q)[0], 400, q)

    def test_get_only_and_gated(self):
        for m in ("PUT", "DELETE", "PATCH"):
            self.assertEqual(self.req(m, "/api/news-history")[0], 405)
        self.assertIn(self.req("POST", "/api/news-history")[0], (403, 404, 415))
        self.assertEqual(self.req("GET", "/api/news-history", {"Host": "evil.example"})[0], 403)
        self.assertEqual(self.req("GET", "/api/news-history", {"Sec-Fetch-Site": "cross-site"})[0], 403)

    def test_missing_study_is_a_clear_message_not_a_crash(self):
        v = app_nh.NewsHistoryView(study_path="/nonexistent/study.json")
        code, body = v.get("")
        self.assertEqual((code, body["ok"]), (200, False))
        self.assertIn("scripts/news_history_study.py", body["message"])

    def test_the_view_names_no_network_or_sealed_data(self):
        src = open(app_nh.__file__).read()
        for bad in ("urlopen", "http://", "https://", "data/raw", "ReplayStore", "src.brief"):
            self.assertNotIn(bad, src)


class _FakeStore:
    """Enough of app.data.Store for AppServer construction; the news-history route never touches it."""
    def __getattr__(self, name):
        raise AttributeError(name)


if __name__ == "__main__":
    unittest.main()
