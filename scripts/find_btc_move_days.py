#!/usr/bin/env python3
"""Find largest BTC daily (UTC) and hourly moves, 2025-06-10..2025-09-25 (stdlib only).
Usage: python3 scripts/find_btc_move_days.py
Input: data/raw/coinbase_btcusd_1m.csv  Output: context/btc_big_moves_2025.csv
"""
import csv, os, datetime as dt
from collections import OrderedDict
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SRC = os.path.join(ROOT, "data/raw/coinbase_btcusd_1m.csv")
OUT = os.path.join(ROOT, "context/btc_big_moves_2025.csv")
START = int(dt.datetime(2025,6,10,tzinfo=dt.timezone.utc).timestamp())
END = int(dt.datetime(2025,9,26,tzinfo=dt.timezone.utc).timestamp())
N_DAY, N_HOUR = 15, 40

def agg(bucket):
    d = OrderedDict()
    with open(SRC) as f:
        for r in csv.DictReader(f):
            t = int(r["ts_utc_epoch"])
            if not (START <= t < END): continue
            k = t - t % bucket
            lo, hi, o, c = float(r["low"]), float(r["high"]), float(r["open"]), float(r["close"])
            if k not in d: d[k] = [o, hi, lo, c, 0]
            x = d[k]; x[1] = max(x[1], hi); x[2] = min(x[2], lo); x[3] = c; x[4] += 1
    return d

def rows(d, kind, n, bucket):
    keys = list(d); out = []
    for i, k in enumerate(keys):
        o, h, l, c, cnt = d[k]
        # daily: close-to-close vs previous bucket close; hourly: open-to-close
        base = d[keys[i-1]][3] if (kind == "daily" and i > 0) else o
        mv = (c - base) / base * 100
        rng = (h - l) / l * 100
        out.append((kind, dt.datetime.fromtimestamp(k, dt.timezone.utc).strftime("%Y-%m-%d %H:%M"),
                    round(base,2), round(c,2), round(h,2), round(l,2), round(mv,2), round(rng,2), cnt))
    out.sort(key=lambda r: abs(r[6]) if kind == "daily" else r[7], reverse=True)
    return out[:n]

res = rows(agg(86400), "daily", N_DAY, 86400)
hr = rows(agg(3600), "hourly", N_HOUR, 3600)
with open(OUT, "w", newline="") as f:
    w = csv.writer(f)
    w.writerow(["kind","start_utc","base_price","close","high","low","move_pct","range_pct","minutes_in_bucket"])
    w.writerows(res + hr)
print("wrote", OUT, len(res), "daily", len(hr), "hourly")
