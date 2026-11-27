# Phase 2 data notes

Author: the quant agent. Source of numbers: `python3 -I scripts/phase2_data_report.py` run from the repo root (reads `data/raw/binance/MANIFEST.json` and `data/raw/coinbase_btcusd_1m.csv`). Downloaded content treated as untrusted data.

## Source and method

- Binance public archive, spot BTCUSDT, 1m, monthly zips: `https://data.binance.vision/data/spot/monthly/klines/BTCUSDT/1m/BTCUSDT-1m-YYYY-MM.zip`, 2018-01 through 2026-09 (105 months). 2026-10 (the current month) has no monthly file yet and is not included.
- Every zip was verified against its published `.CHECKSUM` (sha256) before parsing. Result: 105 of 105 months `ok`, 0 checksum mismatches, 0 HTTP 404.
- Timestamps normalised to epoch SECONDS UTC, bar OPEN time, detected per row by digit count (ms to 2024, microseconds from 2025-01). Sanity: first 2025-01 bar is 1735689600 (2025-01-01 00:00:00 UTC), as expected.
- Stored as `data/raw/binance/BTCUSDT_1m_YYYY-MM.csv` (header `ts_utc_epoch,open,high,low,close,volume`; original decimal strings kept). `data/raw/` is gitignored (`git check-ignore -v data/raw/binance/MANIFEST.json` matches `.gitignore:33`).
- Disk: 376,786,285 bytes (about 377 MB, `du` reports 360M) in total; far below the 3 GB stop limit.
- Manifest `data/raw/binance/MANIFEST.json`: per month status, rows, first/last ts, missing minutes, up to 50 gaps, zip sha256 and csv sha256. `manifest_hash_of_file_hashes` (sha256 of the concatenated csv hashes in month order) = `46c5bdb86237993a74d1a9ccd06022bafce77a1470debe89bd57595f8da5b5af`.

## Coverage

| Year | Months | Rows | Missing minutes | Gaps | Longest gap (min) |
|---|---|---|---|---|---|
| 2018 | 12 | 520,423 | 5,177 | 8 | 3,226 |
| 2019 | 12 | 523,836 | 1,764 | 7 | 600 |
| 2020 | 12 | 525,788 | 1,252 | 8 | 354 |
| 2021 | 12 | 524,607 | 993 | 6 | 284 |
| 2022 | 12 | 525,600 | 0 | 0 | 0 |
| 2023 | 12 | 525,520 | 80 | 1 | 80 |
| 2024 | 12 | 527,040 | 0 | 0 | 0 |
| 2025 | 12 | 525,600 | 0 | 0 | 0 |
| 2026 (Jan-Sep) | 9 | 393,120 | 0 | 0 | 0 |
| Total | 105 | 4,591,534 | 9,266 | 30 | |

Rows with unparseable values or duplicates: 0. Gaps are NOT forward-filled; the engine sees them as absent bars and fills the next order at the next available open.

### Data-quality finding: misaligned timestamps in 2018-02

1,201 rows in `BTCUSDT-1m-2018-02` (2018-02-09 09:59:14 to about 2018-02-10 06:00 UTC) are stamped at :14 seconds, i.e. not on a minute boundary (spacing is still 60 s). These were DROPPED and counted (`misaligned_rows_dropped`), not relabelled, because relabelling would invent a time alignment and the engine's resampling assumes UTC-aligned minutes. This enlarges the 2018 gap to 3,226 minutes (about 2.2 days) after the early-February 2018 outage. The first download of that month kept those rows; the script was changed and the month was re-downloaded and re-verified (checksum ok).

Other long gaps (minutes): 600 (2018-06), 600 (2019-05), 480 (2019-08), 457 (2018-07), 420 (2018-11), 360 (2019-03), 354 (2020-02). 2022, 2024, 2025 and 2026 are complete.

## Basis: Binance BTCUSDT vs Coinbase BTC-USD, 2025 overlap

Overlap: 155,521 matched minutes, 2025-06-10 00:00 to 2025-09-26 00:00 UTC (every Coinbase row had a Binance row at the same open time). Comparison on 1m CLOSE. Positive signed value = Binance above Coinbase.

| Measure | mean | p50 | p90 | p95 | p99 | max |
|---|---|---|---|---|---|---|
| abs close diff, USD | 35.20 | 32.57 | 68.24 | 78.00 | 96.76 | 171.74 |
| abs close diff, bps | 3.11 | 2.92 | 6.01 | 6.86 | 8.32 | 14.71 |
| signed close diff, USD | -28.26 | -29.23 | 11.80 | 26.73 | 50.99 | 106.19 |
| signed close diff, bps | -2.50 | -2.63 | 1.03 | 2.33 | 4.45 | 9.14 |
| abs diff of bar range (high-low), USD | 11.55 | 9.86 | 22.77 | 27.63 | 42.12 | 2060.07 |

Reading: BTCUSDT trades about 2.5 bps (about 28 USD at 110k) BELOW Coinbase BTC-USD on average, consistent with USDT trading at a small discount to USD in this window (this explanation is not verified here). The typical absolute gap (about 3 bps) is the same order as plausible CFD spread, so strategy edges thinner than a few bps are not resolvable on this feed. Level-based features (S/R channels, round numbers) shift by about 30 USD between feeds; return-based features are far less affected. Neither feed is the Vantage CFD feed; broker spread, swap and basis still need calibrating from the owner's MT5 export.

## Not done / caveats

- No tick data, no spread history, no funding or swap history. Spread and swap are model parameters.
- Binance spot volume is not CFD volume.
- The Coinbase file's bar-label convention (open time) is inferred from Phase 1 use and matches Binance at all 155,521 timestamps.
- Binance spot was not checked against a second independent source (for example Coinbase) for the years before 2025.
