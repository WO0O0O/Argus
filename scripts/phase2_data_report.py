"""Summarise data/raw/binance/MANIFEST.json and measure the BTCUSDT-vs-Coinbase BTC-USD basis (stdlib).
Usage: python3 -I scripts/phase2_data_report.py"""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.backtester import load_csv  # noqa: E402

D = os.path.join(ROOT, "data", "raw", "binance")
man = json.load(open(os.path.join(D, "MANIFEST.json")))
files = man["files"]
status = {}
for k, v in files.items():
    status.setdefault(v["status"], []).append(k)
print("months:", {s: len(v) for s, v in status.items()}, "range", min(files), "to", max(files))
print("non-ok:", {s: v for s, v in status.items() if s != "ok"})
print("total_bytes", man["total_bytes"], "= %.1f MB" % (man["total_bytes"] / 1e6), "| manifest_hash_of_file_hashes", man["manifest_hash_of_file_hashes"])
yr = {}
for k, v in sorted(files.items()):
    if v["status"] != "ok":
        continue
    y = k[:4]
    r = yr.setdefault(y, dict(mis=0, rows=0, miss=0, gaps=0, bad=0, dup=0, months=0, longest=0))
    r["rows"] += v["rows"]; r["miss"] += v["missing_minutes"]; r["gaps"] += v["n_gaps"]
    r["bad"] += v["bad_rows"]; r["mis"] += v.get("misaligned_rows_dropped", 0); r["dup"] += v["dup_rows"]; r["months"] += 1
    r["longest"] = max([r["longest"]] + [g[2] for g in v["gaps"]])
print("year  months      rows  missing_min  n_gaps  longest_gap_min  bad  dup  misaligned_dropped")
for y, r in sorted(yr.items()):
    print("%s  %6d %9d %12d %7d %16d %4d %4d %10d" % (y, r["months"], r["rows"], r["miss"], r["gaps"], r["longest"], r["bad"], r["dup"], r["mis"]))
print("TOTAL rows", sum(r["rows"] for r in yr.values()), "missing", sum(r["miss"] for r in yr.values()))
# first microsecond-era month sanity: 2025-01 first ts must be a plausible epoch in seconds
f25 = files.get("2025-01", {})
print("2025-01 first_ts", f25.get("first_ts"), "(seconds; expected 1735689600)")
# largest individual gaps
allg = []
for k, v in files.items():
    for g in v.get("gaps", []):
        allg.append((g[2], k, g[0], g[1]))
allg.sort(reverse=True)
print("largest gaps (minutes, month, from_ts, to_ts):", allg[:8])

# basis vs Coinbase over the 2025 overlap
cb = load_csv(os.path.join(ROOT, "data", "raw", "coinbase_btcusd_1m.csv"), "BTCUSD")
cbi = {cb.ts[i]: i for i in range(len(cb))}
diffs, bps, sdiffs, sbps, ohl = [], [], [], [], []
months = ["2025-%02d" % m for m in range(6, 10)]
n_bn = 0
for ym in months:
    p = os.path.join(D, "BTCUSDT_1m_%s.csv" % ym)
    if not os.path.exists(p):
        continue
    b = load_csv(p, "BTCUSDT")
    for i in range(len(b)):
        j = cbi.get(b.ts[i])
        if j is None:
            continue
        n_bn += 1
        d = b.close[i] - cb.close[j]
        sdiffs.append(d); sbps.append(d / cb.close[j] * 1e4)
        diffs.append(abs(d)); bps.append(abs(d) / cb.close[j] * 1e4)
        ohl.append(abs((b.high[i] - b.low[i]) - (cb.high[j] - cb.low[j])))
def pct(a, p):
    a = sorted(a); return a[int(p * (len(a) - 1))]
def line(name, a):
    print("%-26s mean %9.4f  p50 %9.4f  p90 %9.4f  p95 %9.4f  p99 %9.4f  max %10.4f" % (
        name, sum(a) / len(a), pct(a, .5), pct(a, .9), pct(a, .95), pct(a, .99), max(a)))
print("overlap minutes matched:", n_bn, "(Coinbase file has %d rows)" % len(cb))
line("|close diff| USD", diffs)
line("|close diff| bps", bps)
line("signed close diff USD", sdiffs)
line("signed close diff bps", sbps)
line("|range diff| USD", ohl)
