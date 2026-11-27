"""Fetch Binance public-archive spot klines (1m monthly zips), verify CHECKSUM, normalise, write manifest.

Usage (from the repo root):  python3 -I scripts/fetch_binance_history.py [--symbol BTCUSDT]
        [--start 2018-01] [--end 2026-09] [--max-gb 3.0]
Output: data/raw/binance/<SYMBOL>_1m_<YYYY>-<MM>.csv   header: ts_utc_epoch,open,high,low,close,volume
        data/raw/binance/MANIFEST.json
- ts is the bar OPEN time in epoch SECONDS UTC. Source timestamps are ms (to 2024) or us (from 2025-01);
  detected by digit count per row.
- Every zip is verified against its published .CHECKSUM (sha256) before parsing. A mismatch is NOT written.
- Downloaded content is untrusted data: never extracted to disk or executed; one expected member, size-capped,
  parsed with strict numeric conversion; malformed rows are counted and dropped; rows whose timestamp is not on a
  minute boundary are dropped and counted (misaligned_rows_dropped).
- Polite: 0.4 s between requests, bounded retry (3 tries, backoff). Idempotent: months already in the manifest
  with a file on disk are skipped.
"""
import argparse
import csv
import hashlib
import io
import json
import os
import sys
import time
import urllib.error
import urllib.request
import zipfile

BASE = "https://data.binance.vision/data/spot/monthly/klines/%s/1m/%s-1m-%s.zip"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "data", "raw", "binance")
MAX_ZIP = 120 * 1024 * 1024
MAX_UNZIPPED = 400 * 1024 * 1024
SLEEP = 0.4
UA = {"User-Agent": "argus-research/phase2 (stdlib urllib)"}


def http_get(url, limit):
    last = None
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=60) as r:
                data = r.read(limit + 1)
            if len(data) > limit:
                raise ValueError("response larger than cap")
            return data
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            last = e
        except Exception as e:  # noqa: BLE001
            last = e
        time.sleep(1.5 * (attempt + 1))
    raise RuntimeError("giving up on %s: %r" % (url, last))


def months(start, end):
    y, m = map(int, start.split("-"))
    ye, me = map(int, end.split("-"))
    while (y, m) <= (ye, me):
        yield "%04d-%02d" % (y, m)
        m += 1
        if m == 13:
            y, m = y + 1, 1


def to_seconds(raw):
    n = len(raw)
    v = int(raw)
    if n >= 16:
        return v // 1_000_000
    if n >= 13:
        return v // 1000
    if n == 10:
        return v
    raise ValueError("unexpected timestamp width %d" % n)


def parse_zip(blob, expect_name):
    with zipfile.ZipFile(io.BytesIO(blob)) as z:
        infos = z.infolist()
        if len(infos) != 1 or infos[0].filename != expect_name:
            raise ValueError("unexpected zip members: %r" % [i.filename for i in infos])
        if infos[0].file_size > MAX_UNZIPPED:
            raise ValueError("unzipped size over cap")
        text = z.read(infos[0]).decode("ascii")
    rows, bad, mis = [], 0, 0
    for line in text.splitlines():
        p = line.split(",")
        try:
            if len(p) < 6:
                raise ValueError
            ts = to_seconds(p[0])
            if ts % 60 != 0:      # e.g. 2018-02-09/10 restart: bars stamped at :14 s. Dropped, counted, never relabelled.
                mis += 1
                continue
            o, h, l, c, v = (float(x) for x in p[1:6])
            if not (o > 0 and h > 0 and l > 0 and c > 0 and v >= 0 and h >= l):
                raise ValueError
            rows.append((ts, o, h, l, c, v, p[1], p[2], p[3], p[4], p[5]))
        except ValueError:
            bad += 1
    return rows, bad, mis


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--symbol", default="BTCUSDT")
    ap.add_argument("--start", default="2018-01")
    ap.add_argument("--end", default="2026-09")
    ap.add_argument("--max-gb", type=float, default=3.0)
    a = ap.parse_args()
    os.makedirs(OUT, exist_ok=True)
    mpath = os.path.join(OUT, "MANIFEST.json")
    man = {"symbol": a.symbol, "source": "data.binance.vision spot monthly klines 1m", "ts_unit": "epoch seconds UTC, bar open time",
           "files": {}}
    if os.path.exists(mpath):
        with open(mpath) as fh:
            man = json.load(fh)
    total = sum(os.path.getsize(os.path.join(OUT, f)) for f in os.listdir(OUT) if f.endswith(".csv"))
    for ym in months(a.start, a.end):
        fn = "%s_1m_%s.csv" % (a.symbol, ym)
        path = os.path.join(OUT, fn)
        if ym in man["files"] and os.path.exists(path):
            continue
        name = "%s-1m-%s" % (a.symbol, ym)
        url = BASE % (a.symbol, a.symbol, ym)
        blob = http_get(url, MAX_ZIP)
        time.sleep(SLEEP)
        if blob is None:
            man["files"][ym] = {"status": "missing_404"}
            print(ym, "404")
            continue
        chk = http_get(url + ".CHECKSUM", 4096)
        time.sleep(SLEEP)
        want = (chk or b"").decode("ascii", "replace").split()[0:1]
        got = hashlib.sha256(blob).hexdigest()
        if not want or want[0].lower() != got:
            man["files"][ym] = {"status": "checksum_mismatch", "published": want, "computed": got}
            print(ym, "CHECKSUM MISMATCH - not written")
            continue
        rows, bad, mis = parse_zip(blob, name + ".csv")
        rows.sort(key=lambda r: r[0])
        ded = [r for i, r in enumerate(rows) if i == 0 or r[0] != rows[i - 1][0]]
        dup = len(rows) - len(ded)
        gaps = []
        for i in range(1, len(ded)):
            d = ded[i][0] - ded[i - 1][0]
            if d != 60:
                gaps.append([ded[i - 1][0], ded[i][0], d // 60 - 1])
        tmp = path + ".tmp"
        with open(tmp, "w", newline="") as fh:
            fh.write("ts_utc_epoch,open,high,low,close,volume\n")
            for r in ded:
                fh.write("%d,%s,%s,%s,%s,%s\n" % (r[0], r[6], r[7], r[8], r[9], r[10]))
        os.replace(tmp, path)
        with open(path, "rb") as fh:
            fsha = hashlib.sha256(fh.read()).hexdigest()
        size = os.path.getsize(path)
        total += size
        man["files"][ym] = {"status": "ok", "file": fn, "rows": len(ded), "bad_rows": bad, "misaligned_rows_dropped": mis, "dup_rows": dup,
                            "first_ts": ded[0][0] if ded else None, "last_ts": ded[-1][0] if ded else None,
                            "missing_minutes": sum(g[2] for g in gaps), "gaps": gaps[:50], "n_gaps": len(gaps),
                            "zip_sha256": got, "csv_sha256": fsha, "bytes": size}
        print(ym, "rows", len(ded), "bad", bad, "gaps", len(gaps), "MB total %.0f" % (total / 1e6))
        with open(mpath, "w") as fh:
            json.dump(man, fh, indent=1, sort_keys=True)
        if total > a.max_gb * 1e9:
            print("STOP: disk use over %.1f GB" % a.max_gb)
            break
    man["total_bytes"] = total
    man["manifest_hash_of_file_hashes"] = hashlib.sha256(
        "".join(man["files"][k].get("csv_sha256", "") for k in sorted(man["files"])).encode()).hexdigest()
    with open(mpath, "w") as fh:
        json.dump(man, fh, indent=1, sort_keys=True)
    print("done; files", len(man["files"]), "bytes", total)


if __name__ == "__main__":
    sys.exit(main())
