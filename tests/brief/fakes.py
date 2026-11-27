"""Fake fetchers for the brief tests: no network is ever opened."""
import calendar
import json
import time

NOW = calendar.timegm((2026, 11, 24, 9, 0, 0))     # a Tuesday, 09:00 UTC
DAY = 86400


def d(offset_days):
    return time.strftime("%Y-%m-%d", time.gmtime(NOW + offset_days * DAY))


def fred_csv(sid, values, last_offset=-1, step=1, extra_future=0):
    """values ascending; the last one is dated `last_offset` days from today, earlier ones every `step` days. extra_future adds rows dated after today (look-ahead bait)."""
    n = len(values)
    rows = ["observation_date,%s" % sid]
    for i, v in enumerate(values):
        rows.append("%s,%s" % (d(last_offset - (n - 1 - i) * step), v))
    rows.insert(2, "2020-01-01,.")
    for k in range(extra_future):
        rows.append("%s,%s" % (d(1 + k), 999))
    return ("\n".join(rows) + "\n").encode()


def rss(items):
    """items: [(title, source, source_domain, pubdate_epoch)]"""
    body = ""
    for i, (t, s, dom, ts) in enumerate(items):
        pub = time.strftime("%a, %d %b %Y %H:%M:%S GMT", time.gmtime(ts))
        body += "<item><title>%s - %s</title><link>https://news.google.com/rss/articles/X%d</link><pubDate>%s</pubDate><source url=\"https://www.%s\">%s</source></item>" % (t, s, i, pub, dom, s)
    return ("<?xml version=\"1.0\"?><rss version=\"2.0\"><channel><title>x</title>%s</channel></rss>" % body).encode()


def klines_json(candles):
    return json.dumps([[c[0] * 1000, str(c[1]), str(c[2]), str(c[3]), str(c[4]), "1", c[0] * 1000 + 86399999] for c in candles]).encode()


def day_candles(n, base, now=NOW, include_today=True):
    day0 = (now // DAY) * DAY
    out = []
    for i in range(n, -1 if include_today else 0, -1):
        ts = day0 - i * DAY
        px = base + (n - i)
        out.append((ts, px, px + 5, px - 5, px + 1))
    return out


class World:
    """URL-substring router. Override `self.routes` entries or `self.fail` (substrings that raise) in a test."""

    def __init__(self, now=NOW, news_items=None, future_rows=0):
        self.now, self.calls, self.fail = now, [], []
        up = [100.0, 100.1, 100.0, 99.9, 100.0, 99.5]                  # dollar -0.5% over 5 obs -> +1
        self.routes = {
            "id=DTWEXBGS": fred_csv("DTWEXBGS", up, last_offset=-4, extra_future=future_rows),
            "id=DGS10": fred_csv("DGS10", [4.4, 4.5, 4.5, 4.4, 4.4, 4.3], extra_future=future_rows),
            "id=DFII10": fred_csv("DFII10", [2.0, 2.0, 2.0, 1.95, 1.9, 1.85], last_offset=-4, extra_future=future_rows),      # -0.15pp -> +1
            "id=VIXCLS": fred_csv("VIXCLS", [20, 21, 22, 23, 24, 30.0], extra_future=future_rows),                             # >= 25 -> -1
            "id=WALCL": fred_csv("WALCL", [6700000, 6710000, 6720000, 6730000, 6740000, 6760000], last_offset=-6, step=7),    # +60bn over 4 weeks
            "id=RRPONTSYD": fred_csv("RRPONTSYD", [1.0] * 40, last_offset=-1),
            "id=WTREGEN": fred_csv("WTREGEN", [900000, 900000, 900000, 900000, 900000, 900000], last_offset=-6, step=7),
            "fundingRate": json.dumps([{"fundingTime": (self.now - (12 - i) * 28800) * 1000, "fundingRate": "0.00005"} for i in range(12)]).encode(),
            "futures/data/openInterestHist": json.dumps([{"timestamp": ((self.now // DAY) * DAY - (4 - i) * DAY) * 1000, "sumOpenInterest": "90000"} for i in range(4)]).encode(),
            "fapi/v1/openInterest": b'{"openInterest": "91000"}',
            "api.alternative.me": json.dumps({"data": [{"value": "20", "value_classification": "Extreme Fear", "timestamp": str((self.now // DAY) * DAY)}]}).encode(),
            "ticker/price?symbol=BTCUSDT": b'{"price": "60000.5"}',
            "ticker/price?symbol=PAXGUSDT": b'{"price": "3600.25"}',
            "klines?symbol=BTCUSDT": klines_json(day_candles(8, 59000, self.now)),
            "klines?symbol=PAXGUSDT": klines_json(day_candles(8, 3500, self.now)),
        }
        self.news_items = news_items if news_items is not None else [
            ("Fed's Waller says rate cut odds should rise", "Reuters", "reuters.com", self.now - 3 * 3600),
            ("Bitcoin ETF outflows hit record as dollar climbs", "CoinDesk", "coindesk.com", self.now - 5 * 3600),
            ("Cat video goes viral", "Buzz", "buzz.com", self.now - 2 * 3600),
        ]

    def __call__(self, url):
        self.calls.append(url)
        if not url.startswith("https://"):
            raise ValueError("not https")
        if any(f in url for f in self.fail):
            raise OSError("boom")
        if "news.google.com/rss/search" in url:
            return rss(self.news_items)
        for k, v in self.routes.items():
            if k in url:
                return v
        raise OSError("no route for " + url[:60])
