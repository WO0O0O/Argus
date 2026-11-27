#!/usr/bin/env python3
"""Fetch public no-key data: Coinbase BTC-USD 1m, ETH-USD daily, alternative.me F&G.
Usage: python3 scripts/fetch_public_data.py   (run from the repo root)"""
import csv, json, time, urllib.request, datetime as dt, os
OUT = "data/raw"
START = dt.datetime(2025, 6, 10, tzinfo=dt.timezone.utc)
END = dt.datetime(2025, 9, 25, 23, 59, tzinfo=dt.timezone.utc)

def get(url, tries=5):
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "argus-research/1.0"})
            with urllib.request.urlopen(req, timeout=30) as r:
                return json.load(r)
        except Exception as e:
            time.sleep(1.5 * (i + 1))
    raise RuntimeError("failed " + url)

def coinbase(product, gran, path):
    step = dt.timedelta(seconds=gran * 300)
    rows = {}
    t = START
    while t < END:
        e = min(t + step, END + dt.timedelta(seconds=gran))
        url = (f"https://api.exchange.coinbase.com/products/{product}/candles?granularity={gran}"
               f"&start={t.strftime('%Y-%m-%dT%H:%M:%SZ')}&end={e.strftime('%Y-%m-%dT%H:%M:%SZ')}")
        for c in get(url):
            rows[c[0]] = c
        t = e
        time.sleep(0.15)
    with open(path, "w", newline="") as f:
        w = csv.writer(f); w.writerow(["ts_utc_epoch", "low", "high", "open", "close", "volume"])
        for k in sorted(rows): w.writerow(rows[k])
    return len(rows)

n1 = coinbase("BTC-USD", 60, f"{OUT}/coinbase_btcusd_1m.csv")
n2 = coinbase("ETH-USD", 86400, f"{OUT}/coinbase_ethusd_1d.csv")
fg = get("https://api.alternative.me/fng/?limit=0&format=json")["data"]
lo, hi = int(START.timestamp()) - 86400, int(END.timestamp())
fg = sorted((int(d["timestamp"]), d["value"], d["value_classification"]) for d in fg if lo <= int(d["timestamp"]) <= hi)
with open(f"{OUT}/fear_greed_daily.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["ts_utc_epoch", "value", "classification"]); w.writerows(fg)
print(n1, n2, len(fg))
