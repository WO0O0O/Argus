"""Machine-readable macro calendar for the alert layer. FAILS CLOSED: a date the file does not cover is "uncovered" and no BUY alert may be produced.

config/macro_blackouts.csv (built by scripts/build_macro_blackouts.py from official pages) has COVERED ranges and BLACKOUT windows, all in UTC. It covers only
NFP, CPI, PPI and FOMC decisions. An unreadable or malformed file means nothing is covered.
"""
import calendar
import csv
import os
import time

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_PATH = os.path.join(ROOT, "config", "macro_blackouts.csv")


class CalendarError(Exception):
    pass


def _ts(text):
    try:
        return calendar.timegm(time.strptime(text, "%Y-%m-%dT%H:%M:%SZ"))
    except (ValueError, TypeError):
        raise CalendarError("bad timestamp in the macro calendar")


class MacroCalendar:
    def __init__(self, covered, blackouts):
        self.covered, self.blackouts = covered, blackouts

    @classmethod
    def load(cls, path=DEFAULT_PATH):
        covered, blackouts = [], []
        try:
            with open(path, newline="") as fh:
                lines = [ln for ln in fh if not ln.startswith("#")]
            rd = csv.DictReader(lines)
            if rd.fieldnames != ["kind", "start_utc", "end_utc", "label", "source"]:
                raise CalendarError("unexpected columns in the macro calendar")
            for r in rd:
                lo, hi = _ts(r["start_utc"]), _ts(r["end_utc"])
                if hi <= lo:
                    raise CalendarError("empty window in the macro calendar")
                if r["kind"] == "COVERED":
                    covered.append((lo, hi))
                elif r["kind"] == "BLACKOUT":
                    blackouts.append((lo, hi, r.get("label", "")))
                else:
                    raise CalendarError("unknown row kind")
        except (OSError, KeyError, csv.Error):
            raise CalendarError("the macro calendar is missing or unreadable")
        if not covered:
            raise CalendarError("the macro calendar declares no coverage")
        return cls(covered, blackouts)

    @classmethod
    def unavailable(cls):
        return cls([], [])

    def events_between(self, t0, t1):
        """[(label, release_ts)] for blackout windows whose release falls in [t0, t1). Every window starts 30 minutes before its release (see the builder)."""
        out = [(label, lo + 1800) for lo, hi, label in self.blackouts if t0 <= lo + 1800 < t1]
        return sorted(out, key=lambda x: x[1])

    def describe(self):
        """One plain line saying exactly which events and dates the calendar covers (and what it does not), for the BUY alert."""
        if not self.covered:
            return "Macro calendar: UNAVAILABLE (no event is checked)"
        ranges = ", ".join("%s to %s" % (time.strftime("%Y-%m-%d", time.gmtime(lo)), time.strftime("%Y-%m-%d", time.gmtime(hi - 1))) for lo, hi in sorted(self.covered))
        return ("Macro check: covers ONLY NFP, CPI, PPI and scheduled FOMC decisions (dates %s); blocked 30 min either side. It does NOT cover GDP, retail sales, PCE, "
                "jobless claims, Fed speeches or unscheduled meetings: check the news yourself." % ranges)

    def covers(self, t):
        return any(lo <= t < hi for lo, hi in self.covered)

    def status(self, now):
        """("uncovered", reason) | ("blocked", label) | ("clear", None)."""
        if not any(lo <= now < hi for lo, hi in self.covered):
            return "uncovered", "the macro calendar does not cover this date"
        for lo, hi, label in self.blackouts:
            if lo <= now < hi:
                return "blocked", label
        return "clear", None
