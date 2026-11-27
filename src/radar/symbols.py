"""Symbol configuration for the SR radar (decision D43). LIVE side: only the runner and the radar service may use it. Pure data and pure functions: no network, no files.

LIVE INDICATOR ONLY. No strategy study, backtest or research runs on any symbol here except BTC's existing development-data study (D42). No sealed holdout exists for the other markets
(work item M is not started), so their data must never reach research code.

A symbol says: which Binance public-kline symbol feeds it, where its cache lives (a sub-folder of data/alerts/radar/; BTC keeps the original folder so nothing moves), how prices are
printed, its default Asia mute window, how late a bar may be before an alert is LATE, and its weekly closed windows.

Closed windows are UTC and weekly, written as (weekday, hour, minute) pairs with Monday = 0. `feed_closed` windows mean the FEED has no new data (poll nothing, say "market closed", not "stale").
`reference_closed` windows mean the market the symbol TRACKS is shut while the feed keeps printing (a gold token trades at weekends while spot gold does not): the radar keeps polling and
adds a note. Weekly windows ignore public holidays (UNVERIFIED for any real exchange calendar).
"""
import re

MINUTES_WEEK = 7 * 24 * 60
SAFE = re.compile(r"^[A-Z0-9]{3,20}$")


class Symbol:
    __slots__ = ("id", "label", "short", "feed_symbol", "subdir", "unit", "decimals", "earliest_daily_ts", "asia", "late_s", "feed_closed", "reference_closed", "reference_note")

    def __init__(self, id, label, short, feed_symbol, subdir, unit, decimals, earliest_daily_ts, asia=(0, 8), late_s=300, feed_closed=(), reference_closed=(), reference_note=""):
        if not SAFE.match(feed_symbol):
            raise ValueError("unsafe feed symbol")
        self.id, self.label, self.short, self.feed_symbol, self.subdir = id, label, short, feed_symbol, subdir
        self.unit, self.decimals, self.earliest_daily_ts, self.asia, self.late_s = unit, decimals, earliest_daily_ts, tuple(asia), late_s
        self.feed_closed, self.reference_closed, self.reference_note = tuple(feed_closed), tuple(reference_closed), reference_note


def _minute_of_week(ts):
    """Minutes since Monday 00:00 UTC (epoch day 4 is a Monday)."""
    t = int(ts)
    return ((t // 86400 + 3) % 7) * 1440 + (t % 86400) // 60


def _in_windows(ts, windows):
    m = _minute_of_week(ts)
    for (d1, h1, n1), (d2, h2, n2) in windows:
        a, b = d1 * 1440 + h1 * 60 + n1, d2 * 1440 + h2 * 60 + n2
        if (a <= m < b) if a < b else (m >= a or m < b):
            return True
    return False


def feed_closed(sym, ts):
    return _in_windows(ts, sym.feed_closed)


def reference_closed(sym, ts):
    return _in_windows(ts, sym.reference_closed)


def max_closure_s(sym):
    """Length in seconds of the longest feed-closed window (a window with start == end is the whole week). 0 if the feed never closes."""
    best = 0
    for (d1, h1, n1), (d2, h2, n2) in sym.feed_closed:
        a, b = d1 * 1440 + h1 * 60 + n1, d2 * 1440 + h2 * 60 + n2
        best = max(best, ((b - a) % MINUTES_WEEK or MINUTES_WEEK) * 60)
    return best


CLOSED_MARGIN_S = 3600           # slack beyond the longest closure before a "closed" claim is distrusted (a late last bar, a short holiday overlap)


def reopens_at(sym, ts, step=60, limit=8 * 86400):
    """First minute at or after ts when the feed is open again (None if never within `limit`). Linear scan in minutes: only used for a message."""
    t = (int(ts) // 60) * 60
    end = t + limit
    while t < end:
        if not feed_closed(sym, t):
            return t
        t += step
    return None


BTC = Symbol("BTCUSDT", "Bitcoin (Binance BTC/USDT)", "BTC", "BTCUSDT", None, "USDT", 0, 1502928000)           # 2017-08-17, first daily candle; folder = data/alerts/radar/ itself
GOLD = Symbol("PAXGUSDT", "Gold (Binance PAXG/USDT, a gold-backed token)", "GOLD", "PAXGUSDT", "PAXGUSDT", "USDT per troy ounce (token)", 2, 1598572800,   # 2020-08-28
              reference_closed=(((4, 22, 0), (6, 23, 0)),),                                                          # Fri 22:00 to Sun 23:00 UTC, approximate spot-gold weekend
              reference_note="Spot gold is closed now (approximate weekend, holidays not modelled): this is the PAXG token price, thin and able to gap away from spot when the market reopens.")

SYMBOLS = {s.id: s for s in (BTC, GOLD)}
DEFAULT = BTC.id
ALIASES = {"btc": BTC.id, "bitcoin": BTC.id, "gold": GOLD.id, "paxg": GOLD.id, "xau": GOLD.id}


def resolve(name):
    """Symbol for an id or alias (case-insensitive). Raises KeyError for anything else (nothing is ever built from user text)."""
    key = str(name).strip()
    sid = SYMBOLS[key.upper()].id if key.upper() in SYMBOLS else ALIASES[key.lower()]
    return SYMBOLS[sid]
