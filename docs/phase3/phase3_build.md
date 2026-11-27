# Phase 3 stage 1 build note: v1a baseline and benchmark suite

Author: the quant agent. Mode 1, research code. No live trading, no orders, nothing under `src/risk/` or `config/credentials.env`.
Pre-registration: `docs/phase3/preregistration.md`, sha256 `38f2c3b2b4c3c5349ed49759a02b663ba95c2630aa81f79fbae0cdda5ce1445a`,
recorded 2026-10-15T21:40:01Z in `docs/phase3/preregistration.sha256.txt`, BEFORE `src/strategies/`, `tests/strategies/` or
`scripts/phase3_run.py` existed. The file is unchanged since (re-hashed at the end of the job; the runner and a test re-check it).
NO STRATEGY HAS BEEN RUN ON THE FULL DEVELOPMENT VIEW. The tests are synthetic; the only real-data use is the 3-month smoke test described
in 'Job M review fixes' below (2024-07..2024-09, temp ledger, outputs discarded, no results interpreted). The project ledger still has 1 line (the Phase 2 informational replay); `ledger_anchor.py --check` ok.

## What was built

| Path | Purpose |
|---|---|
| `src/strategies/series.py` | `ClosedBars`: incremental COMPLETE higher-timeframe bars, built only from `HistoryView.resampled()`; a new bar is available on the bar that closes it |
| `src/strategies/sr.py` | Adapter to `scripts/sr_channels.py` (imported by path, unmodified): windowed latest-channel state (800 bars), memoised by a digest of the window; `nearest_resistance` |
| `src/strategies/v1a.py` | `DipBuyer` (trigger, SR/fixed exits, hard stop, time stop, session, cooldown, ladder) |
| `src/strategies/benchmarks.py` | `BuyAndHold`, `TrendSma`, `DonchianBreakout`, `VolTarget`, `Rsi2Reversion`, `BollingerReversion`, `ShortReversal`, `rsi()` |
| `src/strategies/registry.py` | The pre-registered 57-configuration list, the 6 cost scenarios, `run_config()` |
| `src/strategies/stats.py` | Daily returns, PSR/DSR, stationary bootstrap, CSCV PBO (all 12,870 splits), regimes, yearly folds, exposure, labels |
| `scripts/phase3_run.py` | Runner: `plan`, `run --execute`, `analyze` |
| `tests/strategies/` | 101 tests on synthetic data (85 before Job M) |

## Commands and proof (from the repo root)

```
python3 -I -m unittest discover -s tests/strategies -t . -v   ->  Ran 101 tests, OK   (Job M final; originally 85, run twice, outputs diffed after dropping the timing line: IDENTICAL)
python3 -I -m unittest discover                                ->  Ran 190 tests in ~22 s, OK   (105 existing + 85 new)
python3 -I scripts/phase3_run.py plan                          ->  configurations: 57 (v1a 34, benchmarks 23); scenarios: 6; ledgered runs: 342
python3 -I scripts/phase3_run.py run                           ->  "refusing: pass --execute ..." exit 2 (no data read)
python3 -I scripts/ledger_anchor.py --check                    ->  ok: chain valid, anchor matches (1 lines at anchor, 0 appended since)
shasum -a 256 docs/phase3/preregistration.md                   ->  38f2c3b2...1445a (equals the recorded value)
```

Tests per file: `test_series` 4, `test_v1a` 23, `test_benchmarks` 23, `test_stats` 21, `test_registry_runner` 30 (total 101).
What they check (all synthetic):
- Trigger math: threshold exactly at 1.0% fires, 0.99% does not; the window is exactly 15 one-minute bars by time (spike 14 bars back counts, 15 back does not); highs not closes; rising-edge fires once.
- Entry at the NEXT bar open (fill price is the next open, not the signal close); SL/TP anchored on the signal close; size 1.0 x equity / close.
- TP, SL, 24-hour time stop (exit exactly 1,440 bars after the entry open, not counted as a stop), cooldown skips a signal inside 60 minutes after a stop and allows a later one, session boundaries (entry bar 07:59 to 08:00 in, 16:59 to 17:00 out).
- Ladder: adds at a further 1% below the prior leg, at most 2 adds, shared SL/TP, equal-notional legs summing to 1.0 x equity, campaign leaves together.
- Costs: closed-form commission and funding on a v1a round trip; benchmark buy-and-hold on a flat series loses exactly commission plus funding; higher cost scenario gives lower equity.
- SR exit: the windowed channel state equals the full-history state at 25 cut points; the exit target equals an independent recomputation from COMPLETE hourly bars up to the signal bar only; nearest-resistance rule (0.1% minimum gap); no channel means no trade, counted.
- No look-ahead: `prefix_invariance` (the engine's helper) on v1a with every exit kind (fix1, sr1h, sr15) with and without the ladder, and on every benchmark (small parameters so they trade), with costs on; plus a daily-SMA test where a mid-day spike that reverses before the day closes is not seen; `ClosedBars` equals `view.resampled` on every bar and across an 80-minute hole.
- Benchmarks: SMA, Donchian, vol target (weight formula, 10% band, cap at 1, never short), RSI(2) Wilder hand values, RSI entry/exit and time stop, Bollinger (population stdev; a borderline close decides the entry), reversal (hold exactly H hours, -0.9% not enough, signals during a hold ignored).
- Statistics: PSR closed form, SR0 formula, DSR falls with more trials, noise fails and planted skill passes the DSR gate, bootstrap deterministic and straddles zero for noise, block bootstrap is wider on autocorrelated data, CSCV enumerates C(8,4)=70 and C(16,8)=12,870 splits, planted skill gives PBO < 0.1 and noise about one half, regimes use only earlier closes, labels follow the pre-registered rules.
- Runner: hash guard (changed prereg or bad hash file raises), dev-file filter never names a holdout month (fake directory and the real directory listing: 93 files, 2018-01 to 2025-09), an end-to-end synthetic run writes exactly one ledger line per run with `split=dev_view`, re-running is skipped (resumable), a crash is logged as a counted run line and the loop continues, analysis arithmetic on hand-made series, and an AST scan that no strategy or runner code calls `simulate`, `unlock`, `holdout`, `Dataset` or `pinned_dataset` and that the strategy package has no file or network access.

Sensitivity of the suite (scratch copy in the session scratchpad, not the repo): 16 deliberate mutations; the first pass caught 14 (window 15 vs 14 minutes, close instead of high, no rising edge, no cooldown, session end inclusive, `>=` in the SMA rule, Donchian channel including the current bar, ClosedBars one minute early (13 failures), RSI smoothing, 23-hour time stop, ladder step 0.5%, stop anchored wrongly, regime peeking at its own close, DSR trial count). Two SURVIVED the first pass: MIN_GAP=0 for the SR rule (my test channel had the wrong edge) and sample-vs-population stdev in Bollinger (no test depended on the difference). I fixed both tests (not the code) and re-ran: both mutations are now caught. This is a disclosed change made after seeing a failure of my own test suite.

## Exact trial count

34 v1a (24 base + 6 ladder ASSUMPTION + 4 sr15 sensitivity) + 23 benchmarks (1 + 3 + 2 + 2 + 4 + 2 + 9) = 57 configurations. 6 cost scenarios (one-at-a-time around S10F5) = **342 ledgered runs**. The ledger's `trial_count()` will read 342 plus any logged crashes (informational lines excluded); `distinct_trials()` will read 342 as well (cost parameters are inside the engine's trial key); distinct (strategy id, params) pairs are 57. The DSR gate uses `trial_count()`; N = 57 is reported as a sensitivity only.

## Holdout: can any code path touch it?

- The runner opens only files chosen by NAME: `BTCUSDT_1m_YYYY-MM.csv` with 2018-01 <= month <= 2025-09 (93 files). Files for 2025-10 onward are never opened. The tests list the real directory but read nothing.
- After loading it asserts the last timestamp is below the pinned holdout start (1759276800), drops the last 1,440 rows (embargo), and checks the pin file still says the pre-registered start and symbol. It refuses if the ledger already has a `holdout_unlock` line.
- It does NOT build a `Dataset`: a `Dataset` must hold at least one holdout row in memory, which would mean reading a holdout file. The `Dataset` lock and `unlock()` are therefore not exercised or relied on. The static scan above checks that neither `unlock` nor `holdout` nor `Dataset` is called or imported.
- Residual exposure I can see: (a) a file named as a development month but containing later timestamps would be loaded before the timestamp assertion fires (it then aborts); (b) the runner is only as safe as the file names; (c) the Phase 2 OHLC validation did load all Binance files including the holdout months (disclosed in `phase2_results.md`, pass/fail and row counts only); (d) `docs/phase2/holdout.json` now says CONFIRMED (Job N reworded the note: accepted in chat 2026-10-15, relayed by the main session, not independently verified; the owner to commit the file) and the runner checks status and its recorded hash; (e) `holdout_id` unlock refusal and the CONFIRMED rule are process guards, not security.

## Deviations from the pre-registration

None of substance in the rules. Things I decided that the prereg left open or said loosely (each is also visible in the code):
1. Leverage 2 as the margin setting (the prereg said the margin setting is only to avoid rejections).
2. The runner records engine-failure crashes as ledger `run` lines with `crashed: true` (prereg said so) and a `scenario` field; the results file gets a separate `crash` line.
3. The strategies expose a `stats` dict (signals, entries, skip counts, stops, adds) that the runner stores next to each result; it is not in the ledger.
4. `analyze` reads the saved daily equity, not the ledger metrics, for Sharpe/DSR; the ledger is read only for `trial_count()`.
5. The 2025 fold ends about 2025-09-28 because of the 24-hour embargo (prereg said so).
6. The analysis code was exercised only on hand-made synthetic series; it has never seen a real result.
7. COOLDOWN / REJECTED-ENTRY CLARIFICATION (Job M, finding 9). The prereg says a cooldown follows a stop-out. The first build also started the
   cooldown when an entry order was accepted at submission but rejected by the engine at fill (margin) and the bar's low was at or below the
   stop. Now: an entry is treated as rejected when the account balance at the next bar equals the balance recorded at submission; it is counted in
   `skip_rejected` (and removed from `entries`, which would otherwise be inflated by it) and starts no cooldown. This applies ONLY to rejected
   entries and relies on commission being greater than zero in every scenario (a real fill always changes the balance); all 6 scenarios have
   commission of at least 2.5 bps per side, so it holds. With the primary 2x leverage and 1.0 x equity sizing a margin rejection should be rare
   (0 in the 3-month smoke test). Behaviour for real stop-outs is unchanged and tested.

## ASSUMPTIONS for the owner to correct (all marked ASSUMPTION in the prereg)

1. Sizing: one position at a time, notional 1.0 x current equity, no averaging down (base).
2. Ladder: 3 equal-notional legs summing to 1.0 x equity, add on a further 1% drop from the prior leg, max 2 adds, shared stop and target, stop 3% only.
3. Give-up rule: 24-hour time stop plus a hard stop of 2% or 3% below the signal close (his real give-up rule is unknown).
4. Cooldown: 60 minutes after a stop-out.
5. SR timeframe: 1 hour (15 minutes as a sensitivity); target = lower edge of the nearest channel at least 0.1% above the signal close; no channel above means no trade.
6. Session: the 08:00-17:00 UTC variant restricts entries only and is a guess; his old method had no stated session.
7. Costs: round-trip 5/10/20 bps and funding 0/5/11/20% per year are PLACEHOLDERS; the 11% is unverified; costs are applied as proportional per-side commission, no extra stop slippage, no spread widening. Vantage spread, swap and margin are unknown.
8. Binance spot BTCUSDT is used as a proxy for the Vantage feed (about 2.5 bps below Coinbase on average).
9. Benchmarks are not rebalanced after entry (except `voltarget`), so exposure drifts slightly from 1.0 x equity.

## Known limitations

- The SR port is UNVALIDATED against TradingView; the 800-bar windowed recomputation equals the full-history state in tests on one random walk, not on real data.
- SR is not valid until 300 hourly bars exist, so early-2018 signals are skipped (counted, in `skip_no_sr`).
- Fixed per-side costs ignore volatility-dependent spread and stop slippage; a drop-buying strategy trades exactly in the minutes when spreads widen, so the cost placeholders probably flatter v1a.
- A price-only trigger cannot distinguish event-driven drops from noise (the owner's own point); v1a is a baseline, not the old method.
- Hourly benchmarks decide only on UTC hour boundaries; the reversal rule is a simplified rule, not the paper's exact method.
- Throughput estimate from SYNTHETIC data (not real): one 525,600-bar year takes about 1.1 to 4.1 s per run across the strategies, so a 7.75-year run is roughly 10 to 30 s; 342 runs plus SR recomputation is an estimated 1.5 to 3 hours. SUPERSEDED by the measured full-view numbers below (about 3.5 hours, range 3-4.5 h; the sr15 configs were not measured).
- Another session's commit (`361797e`) swept my new files into git while I worked; I made no commit. Later edits to two test files show as modified.

## Job M review fixes (the reviewer Phase 3 review) and smoke test

Engine under test: `src/backtester` after Job N (design.addendum3.md sha256 `62c44d7b61ea...`) AND Job O (design.addendum4.md sha256
`5f86246ac672f3be86bd44f380a46276cfb55112974c97650317c3c47d3d73e8`: empty-ledger anchor check, directory fsync, Stage A open-price
liquidation). Runner code hash computed after those edits (sha256 over sorted `src/backtester/*.py`, `src/strategies/*.py`,
`scripts/sr_channels.py`, `scripts/phase3_run.py`, each as relative path plus file hash): `1fc2af8bb9debfe2000351799818b8b31467bfb24e9097a812a9c03c7a400399` (Job M final; earlier values 57e14d11... and e5345af2... are superseded).
THIS HASH CHANGES whenever any of those files changes (including later engine edits), so the real run must re-record it: it is
written to the results meta line at the start of the run, and a resume under different code is refused (`--new-output PATH`).
Prereg sha256 unchanged (`38f2c3b2...445a`). Holdout pin hash recorded `bec9931f...241187`, status CONFIRMED.

1. Code/pin tie. Meta line: `code_hash`, `pin_status`, `holdout_pin_sha256`, `data_hash`, `loaded_last_ts` (last timestamp before the
   1,440-row embargo), `started_utc`. A final `end` line carries `ended_utc` (meta is written first and the file is append-only, so the real
   end time lives in the `end` line, not in meta; a killed run has no `end` line). Resume with a different code hash or data hash raises
   GuardError. `--new-output` must name a file that does not exist.
2. Crash/resume. Post-processing is inside the same try as `run()`. Records: `crash` lines (strategy, scenario, `config_key` = the engine's
   config hash, error, `ledger_hash`, `ledgered`). Engine failure (nothing ledgered by `run()`): a counted crash line is appended to the
   ledger, as the prereg says. Failure after the engine ledgered the run: crash with `ledgered=true`, never re-run (even with
   `--retry-crashes`, which only re-runs crashes that never reached the ledger and so adds one more counted crash/run line). A ledgered run
   missing from the results file (killed between the two writes) is recorded as an orphan crash on resume, not re-run (orphan check applies to
   resumes only, not to a `--new-output` file). `AnchorError` 'line appended but re-anchoring failed': never retry the append; the runner calls
   only `write_anchor`, records the pair as a ledgered crash in results.jsonl, then STOPS the run with a GuardError for the owner to decide; any
   other AnchorError also stops the run. The kill/resume test is a LOGICAL simulation (SystemExit raised in post-processing after the first
   ledger append), not a test of durability, fsync or a real SIGKILL. `analyze` reports
   expected/completed/crashed/missing counts and pairs against the 342, and cross-checks each results line's `ledger_hash`/`result_hash`
   against the ledger line with that hash (mismatches listed).
3. Hidden trials. `execute()` raises if `split` is in the engine's `INFORMATIONAL_SPLITS` and never passes the informational argument; the AST
   scan now forbids that identifier and the split-name string in `src/strategies` and `scripts/phase3_run.py` (the engine constant is imported
   under another name).
4. Runner asserts exactly 93 contiguous development files (names only) and `holdout.json` status CONFIRMED with its sha256 equal to
   `holdout_pin.sha256.txt` (pin check only, no data). Timestamp and embargo guards kept.
5. `analysis.json` carries the banner `UNCALIBRATED COSTS (placeholder spread/funding; v1a assumptions unconfirmed; SR timeframe unknown)`
   (also printed by `run` and `analyze`). Exposure fields were renamed `avg_gross_exposure_approx` and `time_in_market_approx` with an
   explanatory note in the file.
6. Disclosures.
   - Ladder extra guard: an add is only sent if `sl < close < tp` (not in the prereg text; it prevents the engine rejecting an add whose levels
     are on the wrong side of the price). Cannot normally bind (add needs a 1% further drop, stop is 2-3% below the first close); tested directly.
   - Spurious cooldown after a rejected entry (finding 9): fixed; the full disclosure is Deviations/clarifications item 7 above (not repeated).
   - Exposure statistics are approximate (see the note above): entry notional over the calendar-day overlap divided by the prior day's close
     equity; no mark-to-market drift. They feed `vs_exposure_matched_daily_diff`, so that is approximate too.
   - `max_drawdown` is on the compounded DAILY-close curve from 2019-01-01, starting at the first daily return (the initial 1.0 is not a peak),
     not intraday and not from the 10,000 initial balance.
   - MAE/MFE (addendum 2 section 3, partly changed by addendum 3 item 2): bar-extreme bounds, not path measurements; the strategies and
     analysis do not use MAE/MFE at all.
7. Smoke test (temp ledger and temp results file inside the session scratchpad, deleted afterwards; the project ledger was not opened for
   writing). Data: `BTCUSDT_1m_2024-07/08/09.csv` only (132,480 rows, no concatenation gaps), 57 configurations at S10F5 only, through
   `execute()`; the exact scratch script is not in the repo. Run on the final engine twice with the identical outcome below.
   - Throughput: 27.6 s for all 57 configs (about 0.48 s per config average; per config min 0.2 s, median 0.4 s, max 2.3 s for
     `v1a@T1.0_sr15_sl2_all`; sr1h 1.4 s). Scaling by 93/3 = 31 gives roughly 15-70 s per config on 93 months, so the 342 runs are
     estimated at about 1.5-2 hours. SUPERSEDED: the full-view measurement below gives about 3.5 hours (range 3-4.5 h; sr15 configs not measured), because run time scaled 60-100x, not 31x. Peak RSS about 49 MB on 3 months (the full run is about 31x the bars;
     the daily series are small).
   - Crashes on real data: 0 of 57. Ledger lines in the temp ledger: 57, chain verified.
   - Trades: 3,022 across the 57 configs. By family (three months): buyhold 1, sma N50/N100/N200 3/0/0, donchian 3/0, voltarget 2/2, bollinger
     39/38, rsi2 68-108, reversal 59-162, v1a T1.0 fixed/SR 37-183 (ladder variants 134-183 fills), v1a T2.0 2-26. Per-config counts and
     `stats` dicts are not reproduced here (scratch output).
   - Sanity: every fill price lay inside the data's overall range; every fill price lay within 5 bps of its own bar's range except the first
     entry of `voltarget@vol30` and `voltarget@vol50` (bar index 44640), whose recorded entry price is the netting AVERAGE entry price of an
     add-to position (netting mode), which explains it. SUPERSEDED by the fill trace below: every voltarget fill lies inside its bar, so the flag was the average-price field, not a bad fill. Exit never before entry. SR exit with no
     channel: counted as `skip_no_sr` and no order sent (sr1h 47 and 6 skips at T1.0/T2.0 sl-all, sr15 7 and 3); the first 300 hourly bars
     (about 12.5 days) of a fresh series have no SR by design, so part of those counts is the warm-up of this 3-month slice, not real data gaps.
     `skip_rejected` was 0 in every v1a config.
   - No performance numbers were interpreted or are reported here.

## Known limitations of the runner (Job M follow-up)

(a) A SIGKILL or power loss DURING a results-line write can leave a truncated last line. Resume then fails closed (JSON error). DO NOT hand-edit
    the results file: ask first. `--new-output` would re-run all 342 and inflate the trial count N (the ledger keeps both sets).
(b) If a crash line is appended to the LEDGER and the process is then killed (or an AnchorError occurs) before the results crash line is
    written, a resume re-runs that pair, giving a second counted ledger line. Conservative for the deflation count.
(c) The AnchorError recovery path ("line appended but re-anchoring failed") loses that pair's result: the run is in the ledger, the results
    file has a ledgered crash line, and the runner re-anchors (write_anchor only) and then STOPS with a GuardError. NEVER re-run that pair
    (`--retry-crashes` will not, by design). `analyze` would show 341 of 342 completed. If the lost pair is a primary-scenario (S10F5) run,
    that configuration drops out of the DSR/PBO analysis, and the owner decides how to treat it; if it is another scenario it only loses a
    sensitivity row. Resuming the other pairs afterwards is also the owner's decision.
(d) The Python version is not part of the code hash. Run with the same interpreter throughout and note `python3 --version` in the log.
(e) Meta is flushed and fsynced before the first ledgered run; each results line is flushed but not fsynced.

## Full development view: memory and throughput (temp ledger and outputs, nothing written to the project ledger)

Loader = the runner's `load_dev()` (93 files, 4,064,494 rows after the embargo): 14 s, 675 MB resident after load.
Single runs (S10F5), one process each: buyhold 19.6 s, peak 714 MB; `v1a@T1.0_sr1h_sl2_all` 85.5 s, peak 683 MB (3,326 trades);
`voltarget@vol30` 21.3 s, peak 713 MB. In one process, 11 consecutive runs of 6 different configs (buyhold, rsi2, reversal, v1a fixed
exit, voltarget, sma): peak rose 719 -> 782 MB and then stayed flat, so there is no per-run leak; the 0.9-1.5 GB estimate was not
reproduced (about 0.8 GB observed). Results file: 0.12-0.27 MB per run, so about 60-90 MB for 342 runs: not a risk.
Typical non-SR runs take 7-21 s. Extrapolated total: roughly 20 fixed-exit v1a x 20 s, 10 sr1h x 85 s, 4 sr15 x ~150 s (NOT measured; the
3-month ratio sr15/sr1h was 1.6), 23 benchmarks x ~13 s, about 36 minutes per cost scenario, so about 3.5 hours for 342 runs (range 3-4.5 h).
No mitigation is needed for memory. Voltarget trace on 2024-07..09 (temp ledger): every fill in `res.fills` of both voltarget configs lies
inside its bar's low/high (4 fills each, 0 outside, worst deviation 0.0), so the earlier smoke flag came from reading the trade record's
average (netting) entry price, not from a bad fill.

## How to run, watch and stop (for the owner; the real run is NOT authorised yet)

Before the run: record `python3 --version` (the interpreter version is NOT in the code hash; use the same interpreter for the whole run and any resume).
Run (only after the reviewer authorises it):
`caffeinate -i python3 -I scripts/phase3_run.py run --execute`
First lines to expect, in order: `ledger check: ok: chain valid, anchor matches (1 lines at anchor, 0 appended since)`; about 15 s later
`development view: 4064494 rows, last ts ..., data_hash ...`; the banner `UNCALIBRATED COSTS ...`; then one line per finished run:
`<strategy_id> <scenario> trades=N net=R Ts`. Any `GuardError`/`SystemExit` message means a guard refused: stop and ask.
Watch (other window): count `"type": "run"` lines in `data/phase3/results.jsonl` (R) and lines in `data/ledger/trials.jsonl` (L). Rule:
L = R + 1 (the 1 is the Phase 2 replay line) while no crash exists; `wc -l` of the results file is R + 1 too (the meta line), so the two
`wc -l` numbers are equal. Any other difference: stop and ask.
Stop and ask on ANY `CRASH`, `ORPHAN` or `ANCHOR RECOVERY` log line (the last one stops the run by itself). Never pass `--new-output` or `--retry-crashes` without discussion. To stop
cleanly press Ctrl-C between runs (a run in progress can be lost; resume handles it as an orphan and does not double-ledger). Resume = run the same
command again with unchanged code.
After the run: `python3 -I scripts/phase3_run.py analyze` must show `completed 342 / 342, crashed 0, missing 0`, ledger cross-check mismatches 0.

## Phase 3b

Design paragraph only, in the prereg section E. Nothing built, nothing authorised.

## Questions for the owner

1. How many adds did you use in the old method, and how were they sized relative to the first entry?
2. What was your give-up rule (a time limit, a price stop, or neither)? Did you use a hard stop at all?
3. Which timeframe was the SR chart on, and did you sell at the bottom, middle or top of the channel?
4. Vantage BTCUSD spread by time of day, overnight swap (long) and margin/leverage actually available?
5. Did you trade only inside a time window, or at any hour?
6. Please confirm the holdout pin (`docs/phase2/holdout.json`, already CONFIRMED) and commit it with `holdout_pin.sha256.txt`; nothing described here is committed by me.

## v2 changes (pre-registration v2 supersedes v1 for trial counting)

What changed vs v1
- `docs/phase3/preregistration_v2.md` (sha256 a7021843cdecdbc8ea44043fad588e0398e19ff3c71223fe32f6255ececa87cf, recorded 2026-10-16T10:55:08Z before any v1c code) is the live pre-registration. The v1 file and its hash (38f2c3b2...445a) are untouched; the runner checks both.
- Trials: 46 configurations (23 benchmarks, 2 trimmed v1a intraday baselines, 21 v1c) and 207 ledgered runs (benchmarks 6 scenarios, intraday families 3: S5F0, S10F0 primary, S20F0). DSR N = ledger total (expected 207 plus crashes).
- New code: `src/strategies/v1c.py` (SR hierarchy), `mtf.py` (1h/1d/Monday-aligned 1w tiers, no forward-fill), `intraday.py` (entry cutoff 18:00, Friday 12:00, no weekend entries, flat 20:00 or 19:00), `DipBuyer(intraday=True)`, registry v2 builders (v1 builders kept; `all_trials()` is v2), runner: v2 prereg check, per-family scenarios and primary, `campaigns` stored per run, risk report and scaling-vs-control in `analyze`.
- Disclosed code choices: weekly bars are built from complete daily bars (Monday aligned; the engine buckets are Thursday aligned); v1c margin leverage 4 (notional cap 2.0 x equity is in the strategy); no stop orders, loss limit and abandon are closed-bar market exits (loss limit marked at the bar low, overshoot possible); an exit with no strategy close order is labelled `tp` (an engine margin stop-out would be mislabelled; not expected at leverage 4).
- Design observation for review: a fall through the entry channel triggers abandon at bottom x (1 - b), so adds only happen when the next channel is adjacent (within b) or of a stronger tier. Smoke: adds occurred in 3 of 21 configs (4, 11 and 15 adds; none with the control). The family may therefore behave close to its control. Not changed (prereg is as the owner specified).
- Assumptions awaiting the owner: N1, N3, N4, N5 (prereg section F).

Proof
- Code hash (sys.path.insert(0,'.')): 3f8b63c25044161c223cec6da2917e3858727b12722ad83b36e5c9659ba483d3. Do not edit hashed files after this.
- Tests: full suite 299 OK (twice); tests/strategies 147; test_v1c 43. Mutation sanity on 20 mutants in a scratch copy: 17 killed; 3 survivors: adds-unlimited (fixed by `test_at_most_three_adds`, now killed), a 1h-from-1d fallback (equivalent: daily needs 300 days so never available before hourly), and a ClosedBars end-bucket tweak (equivalent: the view filters incomplete buckets).
- Smoke (temp ledger and temp results, 2024-07..09, 132,480 bars, primary scenario, 46 runs): 0 crashes, 46 temp ledger lines, project ledger unchanged (1 line, same md5). 7 s for 23 benchmark runs, 38 s for 23 intraday runs (includes first-time SR computation). Trades: v1a baseline 44 and 5; v1c E1T1.0 16 to 31, E1T2.0 0 to 1, E2 93 to 128, controls 16, 0, 118. Only the 1h tier exists in 3 months, so 1d/1w paths were exercised by tests, not by the smoke. No performance read.

Run, watch, stop
- Run (the owner, after review and go-ahead): `python3 -I scripts/phase3_run.py plan` (expect 46 configurations, 207 runs), then `python3 -I scripts/phase3_run.py run --execute`; analysis: `python3 -I scripts/phase3_run.py analyze`.
- Watch: `tail -n 5 data/phase3/results.jsonl` (one line per finished run; a `crash` line is a counted trial); ledger line count grows by one per run.
- Stop: Ctrl-C is safe; rerun the same command to resume. Changed code refuses resume (code hash). `--retry-crashes` only with the owner's approval.
- Expected duration (extrapolating 31x the smoke length): benchmarks about 4 min per scenario (about 25 min for 6), intraday families about 20 min per scenario but the SR cache is shared, so roughly 1.5 to 2.5 hours in total on an idle machine; longer under load.

## v2.1 changes (amendment; `preregistration_v2_1.md` is now the live pre-registration)

- Hashes (all verified by the runner): v1 38f2c3b2b4c3c5349ed49759a02b663ba95c2630aa81f79fbae0cdda5ce1445a, v2 a7021843cdecdbc8ea44043fad588e0398e19ff3c71223fe32f6255ececa87cf (both frozen), v2.1 b4e8ed4085bb8f7ce5e10842478630294db41c269d5ecd0f292a2083c95e5e77 (recorded 2026-10-16T15:55:40Z before any code change).
- Rules: (1) abandon reference is an ANCHOR, the highest-tier support channel (ties: strength, then lowest bottom) with tier >= entry-leg tier, bottom < close, top >= close x (1 - D), else the leg's own channel; recomputed at entry and each add; the add rule still compares with the latest leg's own channel. D now also sets the anchor depth (intentional D interaction). (2) Tier-3 anchors use the last complete 1h close (a daily close never occurs inside an intraday campaign). (3) Informativeness gate: under 10% of campaigns with an add = `NOT INFORMATIVE ON SCALING` (in `analyze`: `risk.scaling_label`, `scaling_vs_control.label`, plus `adds_total`, `with_adds_share`). (4) Fixes: PBO `benchmarks` = the 23 benchmarks; a take-profit filled in the entry bar is a `tp` campaign (balance-change check), not a rejection; loss-limit overshoot reported (`loss_limit_overshoot_max`).
- Trials unchanged: 46 configurations, 207 ledgered runs.
- Corrected claim: the v2 note that adds were structurally rare was a v2 property (first-channel abandon). Under v2.1 smoke (2024-07..09, temp ledger, structure only), adds per config: E2 X0.5 22 (L3 and L5 identical), E2 X1.5 11, E1T1.0 X1.5 4, E1T1.0 X0.5 B1.0 2, all other v1c configs 0 (E1T2.0 has 0 to 1 trades; controls 0 by design). 7 of 18 scaling configs added at least once; the E1T1.0 X0.5 primary cell had 0 adds in 16 campaigns, so it would be labelled NOT INFORMATIVE in this window. Only the 1h tier exists in 3 months. No performance was read.
- Proof: full suite 306 tests OK (run twice); tests/strategies 154 tests; test_v1c 49. Mutation check of the new rules (scratch copy): anchor ignored, tier-3 daily bar, fast-TP-as-rejection, gate threshold, PBO group all killed; dropping the anchor tier floor survives (equivalent: the entry channel always qualifies and the highest tier wins first). Smoke: 46 runs, 0 crashes, 46 temp-ledger lines; project ledger unchanged (1 line, md5 7f9976c0..., anchor ok). Code hash (sys.path.insert(0,'.')): 73b15dafe691154530dbfd313b37eb683ca8887a28844a02bed79dabccb222ad.
- Process note: code from the earlier v2 job reached the repository through commits made by other windows, so the working tree and the commit history may show it before this review. Run/watch/stop steps and the expected duration (about 1.5 to 2.5 hours) are as in the v2 section; the smoke timing was unchanged (7 s benchmarks, 38 s intraday for 3 months).
