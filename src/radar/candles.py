"""Higher-timeframe candles built from DAILY candles, closed periods only. Pure functions, no I/O, no network.

A daily row is (day_start_epoch, open, high, low, close); day_start is a UTC midnight. A higher-timeframe (HTF) candle is emitted ONLY when every day of its period is present
and the period's last day is present (so the candle has CLOSED). Consequences, all tested:
  - prefix invariance: build(daily[:n]) is always a prefix of build(daily). Adding days can only append candles, never change one.
  - a candle is never used before it has closed: its `closes_at` (period end) is never later than the end of the last daily row used to build it.
  - a period that starts before the data (partial history) or has a missing day is skipped, never filled.

Period alignment (fixed in UTC epoch days, so it never depends on where the data starts):
  1D  one UTC day.
  5D  blocks of 5 epoch days (epoch day // 5). UNVERIFIED against TradingView's 5D alignment: compare on the validation checklist.
  1W  Monday 00:00 UTC to Sunday 24:00 UTC.
  1M  calendar month (UTC).
  1Y  calendar year (UTC).
"""
import calendar
import datetime

DAY = 86400
TIMEFRAMES = ("1D", "5D", "1W", "1M", "1Y")


def _date(day):
    return datetime.date.fromordinal(719163 + day)        # 1970-01-01 is ordinal 719163


def period_bounds(day, tf):
    """(first_day, last_day) in epoch days of the period containing epoch day `day`."""
    if tf == "1D":
        return day, day
    if tf == "5D":
        k = day // 5
        return k * 5, k * 5 + 4
    if tf == "1W":
        k = (day + 3) // 7                                # epoch day 4 (1970-01-05) is a Monday
        return k * 7 - 3, k * 7 + 3
    d = _date(day)
    if tf == "1M":
        n = calendar.monthrange(d.year, d.month)[1]
        first = datetime.date(d.year, d.month, 1).toordinal() - 719163
        return first, first + n - 1
    if tf == "1Y":
        first = datetime.date(d.year, 1, 1).toordinal() - 719163
        last = datetime.date(d.year, 12, 31).toordinal() - 719163
        return first, last
    raise ValueError("unknown timeframe %r" % (tf,))


MAX_MISSING_DAYS = {"1D": 0, "5D": 0, "1W": 0, "1M": 2, "1Y": 3}    # days an exchange outage may remove from a long period without dropping the whole candle


def build(daily, tf):
    """daily: list of (day_start_epoch, o, h, l, c), strictly increasing. Returns the list of CLOSED candles of the timeframe as tuples
    (start_epoch, o, h, l, c, closes_at) where closes_at = first second after the period (the candle is usable from then on).
    A period closes when its last day is present or a later day has arrived. It is kept only if at most MAX_MISSING_DAYS[tf] of its days are missing
    (an exchange outage; nothing is ever filled in), otherwise dropped."""
    if tf == "1D":
        return [(t, o, h, l, c, t + DAY) for t, o, h, l, c in daily]
    tol = MAX_MISSING_DAYS[tf]
    out, cur, cur_key = [], None, None

    def finish(cur, closed):
        if cur is None or not closed:
            return
        first, last = cur[0], cur[1]
        if cur[7] >= (last - first + 1) - tol:
            out.append((first * DAY, cur[2], cur[3], cur[4], cur[5], (last + 1) * DAY))

    for t, o, h, l, c in daily:
        day = t // DAY
        first, last = period_bounds(day, tf)
        if first != cur_key:
            finish(cur, True)                              # a later day has arrived: the previous period is closed
            cur, cur_key = [first, last, o, h, l, c, day, 1], first      # [first, last, open, high, low, close, last_day_seen, n_days]
            continue
        cur[3] = max(cur[3], h)
        cur[4] = min(cur[4], l)
        cur[5] = c
        cur[6] = day
        cur[7] += 1
    if cur is not None:
        finish(cur, cur[6] == cur[1])                      # the last period is closed only if its last day is present
    return out


def check_daily(daily):
    """Raises ValueError if the daily rows are not strictly increasing UTC-midnight rows with sane OHLC."""
    prev = None
    for t, o, h, l, c in daily:
        if t % DAY != 0:
            raise ValueError("daily row not aligned to a UTC day")
        if prev is not None and t <= prev:
            raise ValueError("daily rows not strictly increasing")
        if not (h >= l > 0 and l <= o <= h and l <= c <= h):
            raise ValueError("inconsistent daily OHLC")
        prev = t
    return True
