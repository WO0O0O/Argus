#!/usr/bin/env python3
"""Fetch FRED daily series (no key) into data/raw/. stdlib only. Prints rows, gaps."""
import urllib.request, csv, io, os
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERIES = {"DCOILBRENTEU":"fred_brent_daily.csv","DCOILWTICO":"fred_wti_daily.csv","VIXCLS":"fred_vix_daily.csv","DGS10":"fred_us10y_daily.csv"}
for sid, fn in SERIES.items():
    url = f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={sid}&cosd=2025-05-01&coed=2025-10-10"
    try:
        txt = urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent":"Mozilla/5.0"}), timeout=60).read().decode()
    except Exception as e:
        print(sid, "FAILED", e); continue
    rows = list(csv.reader(io.StringIO(txt)))
    data = rows[1:]
    blanks = [r[0] for r in data if len(r) < 2 or r[1] in ("", ".")]
    open(os.path.join(ROOT, "data/raw", fn), "w").write(txt)
    print(sid, fn, "rows", len(data), "blank", len(blanks), "first", data[0][0], "last", data[-1][0], "blank_dates", blanks[:12])
