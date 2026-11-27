"""Build config/macro_history.csv: US NFP, CPI, PPI and scheduled FOMC decision times, 2019-01-01 to 2025-09-30, for BACKTEST event-window conditions.

    python3 -I scripts/build_macro_history.py

Sources (retrieved 2026-11-14), official pages only:
  - BLS release calendars https://www.bls.gov/schedule/<year>/home.htm for 2019..2025 (Employment Situation, CPI, PPI; all 8:30 ET; no release flagged as rescheduled
    on those pages; the 2025 page shows post-shutdown changes for Oct-Dec, which are outside the development data and not used);
  - Fed FOMC calendars https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm (2021-2025) and fomchistorical2019.htm / fomchistorical2020.htm.
FOMC rows are SCHEDULED decision days only (statement 14:00 ET); unscheduled meetings and notation votes (2019-10-04, 2020-03-02, 2020-03-15 and others) and the
2025-08-22 notation vote are NOT included. Other events (GDP, retail sales, PCE, claims, speeches, geopolitics) are NOT included.
ET to UTC uses US daylight saving (EDT UTC-4 from the second Sunday of March to the first Sunday of November, otherwise EST UTC-5).
This file is only for the backtest conditions; the live alert calendar is config/macro_blackouts.csv.
"""
import csv
import datetime as dt
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "config", "macro_history.csv")
COVER_FROM, COVER_TO = "2019-01-01", "2025-09-30"

BLS = {
    2019: {"NFP": "01-04 02-01 03-08 04-05 05-03 06-07 07-05 08-02 09-06 10-04 11-01 12-06",
           "CPI": "01-11 02-13 03-12 04-10 05-10 06-12 07-11 08-13 09-12 10-10 11-13 12-11",
           "PPI": "01-15 02-14 03-13 04-11 05-09 06-11 07-12 08-09 09-11 10-08 11-14 12-12"},
    2020: {"NFP": "01-10 02-07 03-06 04-03 05-08 06-05 07-02 08-07 09-04 10-02 11-06 12-04",
           "CPI": "01-14 02-13 03-11 04-10 05-12 06-10 07-14 08-12 09-11 10-13 11-12 12-10",
           "PPI": "01-15 02-19 03-12 04-09 05-13 06-11 07-10 08-11 09-10 10-14 11-13 12-11"},
    2021: {"NFP": "01-08 02-05 03-05 04-02 05-07 06-04 07-02 08-06 09-03 10-08 11-05 12-03",
           "CPI": "01-13 02-10 03-10 04-13 05-12 06-10 07-13 08-11 09-14 10-13 11-10 12-10",
           "PPI": "01-15 02-17 03-12 04-09 05-13 06-15 07-14 08-12 09-10 10-14 11-09 12-14"},
    2022: {"NFP": "01-07 02-04 03-04 04-01 05-06 06-03 07-08 08-05 09-02 10-07 11-04 12-02",
           "CPI": "01-12 02-10 03-10 04-12 05-11 06-10 07-13 08-10 09-13 10-13 11-10 12-13",
           "PPI": "01-13 02-15 03-15 04-13 05-12 06-14 07-14 08-11 09-14 10-12 11-15 12-09"},
    2023: {"NFP": "01-06 02-03 03-10 04-07 05-05 06-02 07-07 08-04 09-01 10-06 11-03 12-08",
           "CPI": "01-12 02-14 03-14 04-12 05-10 06-13 07-12 08-10 09-13 10-12 11-14 12-12",
           "PPI": "01-18 02-16 03-15 04-13 05-11 06-14 07-13 08-11 09-14 10-11 11-15 12-13"},
    2024: {"NFP": "01-05 02-02 03-08 04-05 05-03 06-07 07-05 08-02 09-06 10-04 11-01 12-06",
           "CPI": "01-11 02-13 03-12 04-10 05-15 06-12 07-11 08-14 09-11 10-10 11-13 12-11",
           "PPI": "01-12 02-16 03-14 04-11 05-14 06-13 07-12 08-13 09-12 10-11 11-14 12-12"},
    2025: {"NFP": "01-10 02-07 03-07 04-04 05-02 06-06 07-03 08-01 09-05",
           "CPI": "01-15 02-12 03-12 04-10 05-13 06-11 07-15 08-12 09-11",
           "PPI": "01-14 02-13 03-13 04-11 05-15 06-12 07-16 08-14 09-10"},
}
FOMC = {2019: "01-30 03-20 05-01 06-19 07-31 09-18 10-30 12-11", 2020: "01-29 04-29 06-10 07-29 09-16 11-05 12-16",
        2021: "01-27 03-17 04-28 06-16 07-28 09-22 11-03 12-15", 2022: "01-26 03-16 05-04 06-15 07-27 09-21 11-02 12-14",
        2023: "02-01 03-22 05-03 06-14 07-26 09-20 11-01 12-13", 2024: "01-31 03-20 05-01 06-12 07-31 09-18 11-07 12-18",
        2025: "01-29 03-19 05-07 06-18 07-30 09-17"}


def _nth_sunday(year, month, n):
    d = dt.date(year, month, 1)
    d += dt.timedelta(days=(6 - d.weekday()) % 7)
    return d + dt.timedelta(days=7 * (n - 1))


def utc_offset_hours(d):
    """Hours to ADD to US Eastern clock time to get UTC on local date d."""
    return 4 if _nth_sunday(d.year, 3, 2) <= d < _nth_sunday(d.year, 11, 1) else 5


def release_utc(date, hh, mm):
    return dt.datetime(date.year, date.month, date.day, hh, mm, tzinfo=dt.timezone.utc) + dt.timedelta(hours=utc_offset_hours(date))


def rows():
    out = []
    for year, kinds in BLS.items():
        for kind, text in kinds.items():
            for md in text.split():
                d = dt.date(year, int(md[:2]), int(md[3:]))
                out.append((kind, d.isoformat(), release_utc(d, 8, 30).strftime("%Y-%m-%dT%H:%M:%SZ"),
                            "https://www.bls.gov/schedule/%d/home.htm" % year))
    for year, text in FOMC.items():
        for md in text.split():
            d = dt.date(year, int(md[:2]), int(md[3:]))
            src = ("https://www.federalreserve.gov/monetarypolicy/fomchistorical%d.htm" % year) if year <= 2020 else "https://www.federalreserve.gov/monetarypolicy/fomccalendars.htm"
            out.append(("FOMC", d.isoformat(), release_utc(d, 14, 0).strftime("%Y-%m-%dT%H:%M:%SZ"), src))
    out.sort(key=lambda r: (r[2], r[0]))
    return out


def main():
    data = rows()
    with open(OUT, "w", newline="") as fh:
        fh.write("# Generated by scripts/build_macro_history.py. NFP, CPI, PPI (08:30 ET) and SCHEDULED FOMC decisions (14:00 ET), %s to %s, official pages, retrieved 2026-11-14.\n" % (COVER_FROM, COVER_TO))
        w = csv.writer(fh)
        w.writerow(["kind", "date_local", "release_utc", "source"])
        w.writerows(data)
    print("wrote %s: %d rows" % (OUT, len(data)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
