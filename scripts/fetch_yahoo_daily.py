"""Fetch DAILY OHLCV for a few public tickers from Yahoo's public chart endpoint into data/raw/ (no credentials, no API key).

    python3 -I scripts/fetch_yahoo_daily.py            (SPY, GLD, GC=F, ^GSPC)

Writes data/raw/<name>_1d.csv with columns ts_utc_epoch,open,high,low,close,adj_close,volume. Research data only: unofficial
endpoint, may change or rate-limit; always check the printed range and row count. Writes nothing but those CSV files.
"""
import csv
import json
import os
import sys
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "raw")
TICKERS = {"spy": "SPY", "gld": "GLD", "gcf": "GC=F", "gspc": "^GSPC"}
URL = "https://query1.finance.yahoo.com/v8/finance/chart/%s?period1=0&period2=%d&interval=1d&events=div%%2Csplit"


def fetch(symbol):
    req = urllib.request.Request(URL % (urllib.request.quote(symbol, safe=""), int(time.time())), headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=30) as r:
        res = json.load(r)["chart"]["result"][0]
    q = res["indicators"]["quote"][0]
    adj = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose")
    rows = []
    for i, ts in enumerate(res["timestamp"]):
        vals = [q[k][i] for k in ("open", "high", "low", "close", "volume")]
        if any(v is None for v in vals[:4]):
            continue
        rows.append([ts] + vals[:4] + [adj[i] if adj and adj[i] is not None else "", vals[4] if vals[4] is not None else 0])
    return res["meta"].get("dataGranularity"), rows


def main():
    os.makedirs(OUT, exist_ok=True)
    for name, sym in TICKERS.items():
        gran, rows = fetch(sym)
        path = os.path.join(OUT, "%s_1d.csv" % name)
        with open(path, "w", newline="") as fh:
            w = csv.writer(fh)
            w.writerow(["ts_utc_epoch", "open", "high", "low", "close", "adj_close", "volume"])
            w.writerows(rows)
        d = lambda t: time.strftime("%Y-%m-%d", time.gmtime(t))
        print("%-5s %-6s granularity=%s rows=%d %s .. %s -> %s" % (name, sym, gran, len(rows), d(rows[0][0]), d(rows[-1][0]), path))
        time.sleep(1)
    return 0


if __name__ == "__main__":
    sys.exit(main())
