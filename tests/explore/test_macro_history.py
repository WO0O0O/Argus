"""config/macro_history.csv (official BLS and Fed dates, 2019-01-01 to 2025-09-30) used by the Phase 5 macro windows."""
import csv
import datetime as dt
import importlib.util
import os
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PATH = os.path.join(ROOT, "config", "macro_history.csv")


def load():
    with open(PATH, newline="") as fh:
        return list(csv.DictReader(ln for ln in fh if not ln.startswith("#")))


def builder():
    spec = importlib.util.spec_from_file_location("bmh", os.path.join(ROOT, "scripts", "build_macro_history.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class TestFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.rows = load()

    def test_counts_by_kind_and_coverage_window(self):
        kinds = {}
        for r in self.rows:
            kinds[r["kind"]] = kinds.get(r["kind"], 0) + 1
        self.assertEqual(kinds, {"NFP": 81, "CPI": 81, "PPI": 81, "FOMC": 53})
        ds = [r["date_local"] for r in self.rows]
        self.assertGreaterEqual(min(ds), "2019-01-01")
        self.assertLessEqual(max(ds), "2025-09-30")                            # nothing from the sealed holdout period

    def test_every_release_is_a_weekday_with_the_right_utc_hour_for_the_season(self):
        b = builder()
        for r in self.rows:
            d = dt.date.fromisoformat(r["date_local"])
            self.assertLess(d.weekday(), 5, r)
            hh = int(r["release_utc"][11:13])
            mm = r["release_utc"][14:16]
            edt = b.utc_offset_hours(d) == 4
            if r["kind"] == "FOMC":
                self.assertEqual((hh, mm), (18 if edt else 19, "00"), r)
            else:
                self.assertEqual((hh, mm), (12 if edt else 13, "30"), r)

    def test_us_daylight_saving_edges(self):
        b = builder()
        self.assertEqual(b.utc_offset_hours(dt.date(2023, 3, 10)), 5)           # before the second Sunday of March (12 March 2023)
        self.assertEqual(b.utc_offset_hours(dt.date(2023, 3, 13)), 4)
        self.assertEqual(b.utc_offset_hours(dt.date(2023, 11, 3)), 4)           # first Sunday of November is 5 November 2023
        self.assertEqual(b.utc_offset_hours(dt.date(2023, 11, 6)), 5)

    def test_nfp_is_a_friday_except_two_holiday_weeks(self):
        thu = [r["date_local"] for r in self.rows if r["kind"] == "NFP" and dt.date.fromisoformat(r["date_local"]).weekday() != 4]
        self.assertEqual(sorted(thu), ["2020-07-02", "2025-07-03"])

    def test_consistent_with_the_verified_2025_events_and_the_live_calendar(self):
        mine = {(r["kind"], r["release_utc"]) for r in self.rows}
        with open(os.path.join(ROOT, "context", "macro_events_2025_jun_sep.csv"), newline="") as fh:
            for r in csv.DictReader(fh):
                if r["region"] != "US" or r["verified"] != "Y" or not r["time_utc"]:
                    continue
                kind = "CPI" if "CPI" in r["event"] else "PPI" if "PPI" in r["event"] else "NFP" if "Nonfarm" in r["event"] else "FOMC" if r["event"].startswith("FOMC decision") else None
                if kind:
                    self.assertIn((kind, "%sT%s:00Z" % (r["date_utc"], r["time_utc"])), mine, r["event"])

    def test_generator_reproduces_the_file(self):
        b = builder()
        gen = b.rows()
        self.assertEqual(len(gen), len(self.rows))
        self.assertEqual([(k, d, u) for k, d, u, _ in gen], [(r["kind"], r["date_local"], r["release_utc"]) for r in self.rows])


if __name__ == "__main__":
    unittest.main()
