# Phase 2 results: own 1-minute backtester

Author: the quant agent. Mode 1 build, research code only (no MT5, no orders, no `src/risk/`, no credentials). Reviewer requested: the reviewer (first review: PASS WITH GAPS; this file was updated in Job J to close those gaps).
Pre-registration: `docs/phase2/design.md`, sha256 `435c23389ce362cbbf7c70a5d5f2e92f13f338ae117e06e0946705b83c80be45`, recorded 2026-10-14T08:15:40Z in `docs/phase2/design.sha256.txt`, BEFORE any engine code. Everything done after the freeze that differs from the design is listed in `docs/phase2/design.addendum.md` (sha256 `e545f818c45b4f971915b6f8acc5051c10f6ff7a42446a8cdee25c3112926fe0`, recorded 2026-10-14T19:31:04Z in `design.addendum.sha256.txt`, self-recorded).

## Verdict against the pre-registered gate

Acceptance tests A to I: all pass. Suite: 105 tests, 0 failures (the original 70 plus 35 added in Job J: 29 in `test_j_hardening.py`, 6 in `test_k_reconcile.py`). J is informational and reported below. Data deliverables of section 13 exist. design.md hash unchanged after the build (re-checked at the end). Caveat: several of my own tests failed on first run and were corrected; see "Disclosures" for every change made after seeing a failure.

## Commands and proof (from the repo root)

```
python3 -I -m unittest discover        ->  Ran 229 tests in ~13 s   OK   (after Job N; was 216 after Job L)
python3 -I -m unittest discover -v     (run twice; outputs diffed after removing the timing line)  ->  IDENTICAL
shasum -a 256 docs/phase2/design.md    ->  435c2338...be45 (equals design.sha256.txt)
python3 -I scripts/phase1_log_tests.py | shasum -a 256   ->  1161d86b...afb5cfbb2 (unchanged)
python3 -I scripts/ledger_anchor.py --check              ->  ok: chain valid, anchor matches (1 lines at anchor, 0 appended since)
```

Tests per file (all `ok`): `test_a_prefix` 4, `test_b_lookahead` 8, `test_c_closed_form` 3, `test_d_costs` 4, `test_e_margin` 8, `test_f_fills` 16, `test_g_ledger` 6, `test_h_holdout` 7, `test_i_determinism` 3, `test_support` 11 (original 70) plus `test_j_hardening` 29 and `test_k_reconcile` 6. Total 105.

What each acceptance test actually checks (details in the files under `tests/backtester/`):
- A: prefix invariance of submissions, rejections, fills, equity on a 3,000-bar random walk (hedging and netting, cuts 400/1234/2000/2999) and a 6,000-bar real Coinbase slice (cuts 1000/3333/5999). The checker also flags an introspecting cheat canary (reads `view._f[...][n]`).
- B: negative lag, over-long window, partial higher-timeframe bar all raise; the view and context reject attribute assignment; a market order submitted on closed bar t fills at open[t+1] plus half spread (data built so open[t+1] differs from close[t]); `market(..., price=...)` raises TypeError; every market fill in a 2,500-bar run is exactly one bar after its submission; delaying a decision by one bar moves the fill by exactly one bar.
- C: zero-cost buy-and-hold equals (last close - open[1]) x qty on every bar; round trip long and short equals price move x size.
- D: for scales 1, 1.5, 2: gross = -spread x qty, commission and funding each equal the hand formula to 1e-9, net equals their sum, and totals scale by exactly the factor.
- E: gap beyond equity stops out at the gap bar open less gap slippage; balance floors at zero and `nbp_adjustment` equals the shortfall (305 - 200); non-gap stop-out price equals the analytic solution to 1e-6 for long, short and with spread; over-leveraged order rejected with reason `margin`; exact margin boundary accepted.
- F: gap and touch stops (long and short), spread-aware triggers, limit through-by-tick vs touch, touch fraction 0.5 partial fill, no price improvement on limits, sell-limit mirror, SL beats TP, TP not eligible on a limit entry bar, stop-entry gap fill, nothing fills in its submission bar, expiry and cancel, wrong-side SL.
- G: one line per run, `trial_index` 1..n, hash chain verifies; edited line, deleted middle line fail `verify()`; tail truncation is caught only with the external anchor (`anchor()` count/head); cost scenarios count as 3 runs but 1 distinct trial.
- H: holdout raises before unlock, nothing is logged by the failed read; `search()` and fold ranges stay below the embargo; unlock writes one `holdout_unlock` line (reason, data hash, bounds), second unlock raises, holdout readable only afterwards; unlock needs a reason and a ledger; Dataset exposes no other public accessor.
- I: two identical runs give identical `result_hash`, metrics, `data_hash`, `config_hash`, equity; one changed price changes `data_hash` and `result_hash`.

Sensitivity of the suite (scratch copy in the session scratchpad, not the repo): 7 deliberate engine mutations were each caught: fill at the signal-bar close (5 failures), negative lag allowed (1), hash chain ignored (3), TP eligible on the limit entry bar (1), holdout unlocked by default (1 failure, 2 errors), funding doubled (2), balance floor removed (1).

What the Job J tests check (`test_j_hardening.py`, 29): pinned holdout (shipped pin loads, 2025-10-01 UTC, start/symbol mismatch refused, Dataset needs a pin or `test_mode`, a PROPOSED pin cannot unlock, a temp ledger is refused unless `test_mode`, `test_mode` is refused on the project ledger, a second unlock is refused from a new Dataset, a new Ledger object and a new process); ledger anchor (write/check, appended lines allowed, tail truncation, edited line, rebuilt ledger, no silent re-anchor, the real ledger matches its anchor); informational trials (field and split rule, the real J line excluded, counts with and without); `simulate()` unledgered and the ledgered prefix check; walk-forward embargo on folds 2 and 3; gap semantics (lags, windows, `expire_bars`, funding, embargo, resampling across an 80-minute hole); the three engine/data fixes. `test_k_reconcile.py` (6): decomposition identity with signs, same-minute and out-of-range handling, a planted 1 to 3 minute close-time error and a planted one-hour offset on only the close column are both found by the detectors, implied FX, and a full report run that is deterministic, leaves the project ledger byte-identical and reproduces the engine total (15056.40) from a temp-ledger engine run.

Sensitivity of the new tests (scratch copy, not the repo): each of these mutations was caught by at least one new test: old balance floor, old intrabar stop-out, no OHLC containment, unlock without the ledger check, without the project-ledger rule, without the CONFIRMED rule, without the start match, Dataset without a pin, `test_mode` allowed on the project ledger, informational lines counted as trials (10 of 10; the three engine/data mutations failed 1, 1 and 2 tests).

## J. Replay of the Phase 1 log (informational, not pass/fail)

Command: `python3 -I scripts/phase2_replay_check.py` (appends one line to `data/ledger/trials.jsonl`, strategy id `replay_phase1_log@v1`, split `replay_informational`). 234 BTCUSD trades fall inside the Coinbase window (10 Jun to 26 Sep 2025); entries/exits are market orders at the open of the 1m bar containing the logged time (log time minus 3 h), zero cost, 1 lot = 1 BTC, USD to GBP at the inferred 0.757.

```
log BTC trades in Coinbase window: 234 | matched in engine: 234 | rejections: 0
total engine gross GBP-eq 15056.40 | total log gross PnL 8677.36 | ratio 1.735
per-trade correlation 0.8694 | sign agreement 96.2%
abs error GBP per trade: mean 38.74 median 13.19 p90 71.65 max 996.12
entry price diff engine-log USD: mean 8.00 mean|.| 56.15 ; exit: mean 55.85 mean|.| 89.31
same-minute trades (closed at next bar open): 4
direction-adjusted mean USD per trade: engine entry worse-than-log 0.56 ; engine exit worse-than-log -56.25
implied (engine - log) GBP per lot: 60.11
engine max drawdown on zero-cost replay, GBP-eq: 2789.9
```

Reading (revised in Job J; the first version of this paragraph over-stated what the replay shows): the directional pattern is reproduced (correlation 0.87, 96% sign agreement, all 234 trades matched). The engine's zero-cost PnL is 1.74x the log's gross PnL. The earlier text said entries agree (0.56 USD) and the logged exits account for the gap. That compared UNWEIGHTED per-trade means; the GBP gap is LOT-weighted, and lot-weighted the entry side is 25% of it (see below). The earlier statement that the replay "implies about 60 GBP per lot of cost" is withdrawn: the number is a replay-rule residual, not a measured cost.

### J reconciliation (`python3 -I scripts/phase2_replay_reconcile.py`, read-only on data, temp ledger, about 1 s, 95 lines; excerpt)

```
== 0. ENGINE CROSS-CHECK == engine run (temp ledger) GBP-eq 15056.40 | analytic replay 15056.40 | difference 0.000000
== 1. LOT-WEIGHTED DECOMPOSITION ==
engine 15056.40 | log gross 8677.36 | gap 6379.04 GBP-eq = 60.11 GBP/lot
  entry-price offset      1604.08 GBP   15.12 GBP/lot   25.1% of gap
  exit-price offset       4621.34 GBP   43.55 GBP/lot   72.4% of gap
  fx/rounding              153.61 GBP    1.45 GBP/lot    2.4% of gap
  UNWEIGHTED per-trade means (USD, + = engine better than log): entry -0.56 (se 4.96), exit 56.25 (se 6.98)
  LOT-WEIGHTED per-lot means (USD):                             entry 19.97, exit 57.53
  implied GBP/USD per trade (n 180): min 0.7322 median 0.7433 max 0.7574 (F used 0.757)
== 2. PER-TRADE DISTRIBUTION ==
gap per lot per trade (GBP/lot): p10 -36.4 median 38.7 p90 137.5 | engine > log in 178 of 234 trades
top 10 trades by |gap| = 56.3% of the net gap
  log winners n 127: gap/lot 15.39 | log losers n 107: gap/lot 111.05 (86.4% of the gap)
  lots>=1 n 37: gap/lot 92.73, 66.9% of the gap | 60s<=hold<1h n 98: 95.75/lot, 75.7% of the gap
  same-minute trades forced to the next bar: 4, gap -186.5 GBP (-2.9%)
== 3. TIME-OFFSET TESTS (share of logged prices inside Coinbase [low-50, high+50] of the mapped minute) ==
export UTC+h:      -1      0      1      2      3      4      5      6
open  price:   0.094  0.115  0.124  0.184  0.944  0.120  0.098  0.068
close price:   0.085  0.081  0.115  0.124  0.876  0.085  0.064  0.094
minute shift (tol 0): open peaks at 0 (0.551; -1: 0.419, +1: 0.385); close peaks at 0 (0.564; -1: 0.256, +1: 0.363)
== 4. REPLAY GAP UNDER SHIFTED TIMES / OTHER REFERENCES (GBP/lot, engine - log; abs/lot = sum |per-trade gap| / lots)
  base (open, open)                      60.11   entry 15.12  exit 43.55  abs/lot 85.42
  close time shift +1 min                29.82   entry 15.12  exit 13.25  abs/lot 60.95
  close time shift +2 / +3 min           41.49 / 46.53
  close time shift -1 / -2 / -3 min      51.95 / 59.51 / 50.32
  open time shift -1 / +1 min            37.70 / 54.10
  exit at close of close minute          30.42   entry 15.12  exit 13.85  abs/lot 60.83
  entry+exit at close of own minute      26.61   entry 11.31  exit 13.85  abs/lot 61.11
  entry interp + exit interp             37.69   abs/lot 48.29 (smallest abs/lot of 23 variants, IN-SAMPLE choice)
== 5. LOGGED PRICES VS THE COINBASE MINUTE (USD, adverse = log worse than the reference) ==
  winners n 127: entry adverse vs open 7.6 | exit adverse vs open 2.8 | Coinbase open->close move in the exit minute +28.6
  losers  n 107: entry adverse vs open -10.3 | exit adverse vs open 128.5 | Coinbase open->close move in the exit minute -99.8 (mean range 181.3)
```

What this supports, in order of strength:
1. Time handling is NOT the cause. Both the open and the close columns map best at UTC+3 (94.4% and 87.6% of logged prices inside the Coinbase high/low band widened by 50 USD; every other whole-hour offset is at 6 to 18%), and both peak at a shift of 0 minutes (the detectors were checked on planted errors in `test_k_reconcile.py`). A different offset on the close column is not indicated. All trades fall in June to September, so there is no daylight-saving change inside the window. Shifting only the close time by +1 minute lowers the gap to 29.82 GBP/lot, but that is the fill-timing effect below, not a corrected offset (the best-aligned shift is 0).
2. The 0.56 vs 56 USD asymmetry is mostly a weighting and selection effect, partly unexplained. Unweighted, entries agree (-0.56 USD) and exits differ by 56.25. Lot-weighted, entries differ by 19.97 USD per lot, driven by trades of 1 lot or more (44 GBP/lot on the entry side for those 37 trades). The exit gap sits in the LOSING trades (100 GBP/lot on the exit side for losers vs -6 for winners): the log's losing exits are about 128 USD below the Coinbase open of their minute, in minutes where Coinbase itself fell about 100 USD (mean range 181). The engine fills at that minute's OPEN, before the move that triggered the exit; the log fills inside the minute. This is CONSISTENT with within-minute timing plus selection (exits are triggered BY the move), but OHLC cannot show the path inside a minute, so it is not proven. The winner/loser split conditions on the outcome, so it locates the gap and does not prove cause.
3. Fully explained arithmetic: 1.45 GBP/lot (2.4%) is the log's own GBP cell vs its own prices at the inferred 0.757 (the per-trade implied factor is 0.732 to 0.757, median 0.743, so 0.757 is about 2% high). Using each trade's own factor the gap is 57.64 GBP/lot.
4. The 60 and PH1's 27.9 are not two cost estimates: with BOTH legs priced at the Coinbase minute CLOSE, the same decomposition gives 26.61 GBP/lot, close to PH1's 27.89 (PH1's pricing convention was not re-derived here; a residual of about 1.3 GBP/lot between the two is not reconciled). The difference between 60 and about 27 is the fill-timing convention (minute open vs minute close), which says the number depends on an unobservable intra-minute timing assumption.
5. Bid/ask side cannot be tested: the Coinbase file has OHLC only. Among winners (where the timing effect is small) the round-trip adverse offset versus the minute open is 7.6 + 2.8 = 10.4 USD (about 7.9 GBP/lot at 0.757): the size a spread of roughly 1 bp plus basis would give, but this does not isolate a spread.

Unreconciled share of the 60.11 GBP/lot: arithmetic (fx) 1.45 (2.4%) is reconciled. Under the base replay rule the rest, 58.66 (97.6%), is unreconciled. If the exit is filled at the close of the logged exit minute (a tested fill-timing assumption, NOT a measured fact), 29.69 GBP/lot (49.4%) disappears and 30.42 GBP/lot (50.6% of 60.11) stays unreconciled (entry side 15.12, exit side 13.85, fx 1.45). Even the best of 23 tested variants leaves an absolute per-trade error of 48.29 GBP/lot (abs/lot), i.e. individual fills cannot be reproduced from 1-minute OHLC. Not tested because no data exists: broker bid/ask and spread widening in fast minutes, slippage on stop and market exits, Vantage-vs-Coinbase basis, partial fills.

Conclusion for Phase 3 (softened): J does not measure a cost and must not be used to set one. It shows that (i) a zero-cost bar-open fill model on Coinbase 1m prices overstates this log's gross PnL by 60 GBP/lot, (ii) at most about half of that is accounted for by a fill-timing assumption inside the minute, and (iii) the remainder (about 30 GBP/lot, 51%) mixes spread, slippage, basis and path effects that OHLC cannot separate. Cost calibration needs data that records the broker's fills (tick or bid/ask history from the MT5 export) before any Phase 3 result is read.

## Timing (target: 1-year 1m run well under 60 s)

`python3 -I scripts/phase2_timing.py 2023` (525,520 bars, one 80-minute gap, a 60-bar SMA breakout with SL/TP, 7,675 trades, full costs): load and concat 1.36 s, data hash + simulation + metrics + ledger write 3.14 s (about 6 us per bar). Year 2021 (524,607 bars, 34,079 trades): 1.34 s load, 3.61 s run. Machine: this Mac, CPython 3.14.3. The target is met by more than an order of magnitude, so the stdlib `array` design is sufficient and nothing needs numpy. numpy 2.4.4 IS installed (`python3 -I -c 'import numpy'` succeeds); pandas is not. numpy was deliberately not used (instruction: stdlib only; not needed).

Re-run in Job J after the engine/data fixes (same command, temp ledger): 2023 load+concat 1.55 s, hash+run+metrics+ledger 3.26 s (6.2 us per bar); 2021 1.56 s and 3.73 s (7.1 us per bar). DISCREPANCY: the trade counts printed now are 7,676 (2023) and 34,085 (2021), not the 7,675 and 34,079 quoted above from the first run. The committed engine (git HEAD, extracted into the scratch area) prints the same 7,676 and 34,085 and the `result_hash` of both runs is IDENTICAL between the committed engine and the working tree (2023 `4eb53eb0...8550`, 2021 `045a42d7...1639`), so the Job J fixes did not change these runs. Why the first-run counts differed is not determined (timing was probably run before a later engine refinement; I cannot prove it). The original figures are left above as written.

Job L finding (EXPLAINED, reproduced): with the pre-change rule (a market order whose SL or TP is on the wrong side of the FILL price is rejected, instead of opening and being stopped) the same two runs print exactly the first-run counts: 2023 gives 7,675 trades with 1 rejection (current rule 7,676), 2021 gives 34,079 with 6 rejections (current 34,085). The count differences equal the numbers of rejections, and the current-rule `result_hash` values are unchanged (2023 `4eb53eb0...`, 2021 `045a42d7...`; the old-rule runs hash differently, `48bbc5ed...` and `88c00166...`). That the first run really used the old rule is an inference (the old code was not archived); detail in `design.addendum2.md` section 5. Scratch script, not shipped: it patched `_Sim._open` in memory.

Job N (review review 3) re-recorded these hashes after reviewed engine fixes (`design.addendum3.md`): 2023 `4eb53eb0...8550` -> `be652c39e400593e0ebd37d2df2606e79e1df252ac982ff66a89e38466333b29`, 2021 `045a42d7...a639` -> `b8e7e94945205c1d7d043b7c8cbfc62a7b8d65dbf97a5140085310a314aed673` (trades, net PnL, stop-outs, rejections unchanged; only the MAE/MFE exit-bar fix applies, proven by reproducing the old hashes with that one hook disabled). The J replay `result_hash` `1a8a0196...c6179` is UNCHANGED (the replay never triggers the changed paths). `phase2_timing.py` now prints the `result_hash`. Timing after the change: 2023 3.32 s (6.3 us per bar), 2021 3.68 s (7.0 us per bar).

## Data coverage

Binance spot BTCUSDT 1m, 2018-01 to 2026-09: 105 months, 4,591,534 rows, 9,266 missing minutes (30 gaps), 377 MB, every zip checksum verified, manifest at `data/raw/binance/MANIFEST.json`. Basis versus Coinbase over 155,521 overlapping 2025 minutes: mean absolute gap 35.20 USD (3.11 bps), p95 78.00 USD, p99 96.76 USD; Binance averages 28 USD (2.5 bps) lower. Full tables, the 2018-02 misaligned-timestamp finding and caveats: `docs/phase2/data_notes.md`.

## What was built

`src/backtester/`: `data.py` (Bars, loaders, hash, HistoryView), `costs.py`, `engine.py` (run, simulate, Context), `metrics.py`, `ledger.py`, `splits.py`, `checks.py`. Added in Job J: `scripts/phase2_replay_reconcile.py`, `scripts/ledger_anchor.py`, `docs/phase2/holdout.json` (PROPOSED pin), `docs/phase2/ledger_anchor.txt`, `docs/phase2/design.addendum.md` (+ `.sha256.txt`), `tests/backtester/test_j_hardening.py`, `tests/backtester/test_k_reconcile.py`. Scripts: `scripts/fetch_binance_history.py`, `phase2_data_report.py`, `phase2_replay_check.py`, `phase2_timing.py`. Tests: `tests/backtester/`. Ledger of real trials: `data/ledger/trials.jsonl` (currently 1 line, the J replay).

## Disclosures: changes made after seeing failures or after the design was frozen

design.md was not edited. No acceptance assertion was weakened. Changes after a failure, each with its reason:
1. `test_b`: the check that the entry price differs from close[t] was vacuous on a continuous random walk (open[t+1] equals close[t] there). The data was changed to bars where open[t+1] differs from close[t]. Engine unchanged. Test construction error.
2. `test_f`: four wrong expectations of mine: three bar-index slips (expected 4, correct 3 given the helper's two leading bars), and the partial-fill case where the second bar fills the whole remaining quantity (2.0), not half of it. Engine behaviour matched the design rule in all four; I corrected the tests.
3. `test_support`: the loader hash test used 2-digit timestamps that cannot be unit-detected; fixture changed to realistic epochs. Fetch-parser test updated for the new 3-value return (misaligned rows).
4. `test_h`: my walk-forward test contained meaningless assertions; replaced with exact arithmetic. The rewrite exposed a real bug in `splits._subtract` (a zero-width embargo split a training range in two); fixed in code.
5. Engine refinement not in design.md section 5: SL/TP side is validated at SUBMISSION against the last close (market) or the order price (limit/stop), recording a `bad_sl_tp_side` rejection and returning None. A market order that gaps through its own SL at fill is NOT rejected; it opens and is stopped under the gap rules, because rejecting would hide the loss (found on the real 2023 data: an 80-minute outage gap). Test added (`test_market_order_gapping_through...`).
6. Other deviations from design.md text: `submit()` raises ValueError for non-positive or non-finite qty/price (programming error) instead of recording a rejection; the prefix-invariance checker calls `simulate()` and not `run()`, so its diagnostic replays are not ledgered (callers should ledger the underlying configuration via `run()`); [CORRECTED in Job J: the earlier sentence here said `walk_forward(embargo=...)` is a no-op for forward folds. That is FALSE. A later fold's training range contains earlier test windows and the embargo removes the bars that follow each of them. Example: `walk_forward(1000, train=300, test=100, step=100, embargo=15)`, third fold (index 2): test (500, 600), train (200, 400) and (415, 500) instead of (200, 500); with `purge=20` also: (200, 400) and (415, 480). The old test only asserted folds 0 and 1, where the embargo does not bite. New test `TestWalkForwardEmbargoFold2` asserts folds 2 and 3 and the anchored case.]
7. Ledger hygiene: during development the replay script was run once and `data/ledger/` was deleted and recreated when its output formatting was changed. That earlier line was a development run with identical configuration, not a strategy trial. The ledger now holds one line from the final script; from here it is append-only by convention and verified by hash chain.
8. Data: after the first download, the 2018-02 month was found to contain misaligned timestamps. Its manifest entry and CSV were removed, the script patched, and the month re-fetched and re-verified.

9. Job J, after the freeze, each with a test and each listed in `design.addendum.md`: the API/semantic differences from `design.md` (holdout()/unlock(reason) with the ledger on the Dataset; embargo and purge are bar counts; no `SymbolSpec`; `bad_sl_tp_side` at submission; market-through-own-SL opens then stops; `ValueError` on invalid submit; funding on wall time; the exact row-versus-wall-time rule for lags, windows, `expire_bars`, resampling, funding and embargo across a data gap).
10. Job J engine/data changes (small, optional, covered by new tests): `Bars` rejects open/close outside [low, high]; L1 balance floor only when flat (hedging mode); L2 intrabar stop-out never better than the open. My reading of the L1 and L2 labels is stated in the addendum. They changed no stored result (J replay `result_hash` and the 2021/2023 timing `result_hash` are identical before and after).
11. Changes made after seeing a failure in Job J: (a) after adding the OHLC check, 3 existing tests errored because their FIXTURES had a close above the high, an open above the high in an unused row, and a perturbed close outside the bar; the fixtures were corrected (`test_b_lookahead` high 101+i to 102+i; `test_f_fills` last row open 99.2 to 99.0; `test_i_determinism` perturbed bar's high/low widened). No assertion changed. (b) `test_h_holdout` setUp and one inline Dataset gained `test_mode=True` because `Dataset` now requires a pin or the explicit flag; assertions unchanged. (c) `test_k_reconcile`: my first planted-shift test used bar opens as prices, which lie in two adjacent bars of a continuous series, so the peak was a tie; I changed the planted prices to the bar mid and relaxed `cont[0] < 0.6` to `cont[0] < cont[-planted] - 0.1` because adjacent minutes overlap (79% at the wrong minute). (d) In the reconcile script my first "best variant" choice used the smallest net gap, which picked a variant that cancels errors (open shifted -3 min); I replaced it with the sum of absolute per-trade gaps. (e) The all-data OHLC validation LOADED every Binance file including the holdout months 2025-10 to 2026-09; only pass/fail and row counts were looked at, no price statistics were computed.
12. Phase 1 text (`docs/phase1/phase1_results.md`): item-10 caveats added inline at the plain-language lines (84% after 1 Aug; 2.4% / "already negative"; the 2,487 giveback), and item 8 rewritten (the exclusion overstates the 1 Aug fragility while still understating exposure and drawdown on other dates). No number and no script changed.

13. Job L (review 2), details in `design.addendum2.md` (sha256 in `design.addendum2.sha256.txt`): test_mode refuses real-shaped bars and copies of the project ledger; `holdout.json` set to CONFIRMED ("confirmed by the owner on 2026-10-15 in chat", relayed to me by the calling agent) with its sha256 recorded in `holdout_pin.sha256.txt` and checked by `unlock()`; `unlock()` verifies the chain and anchor first and re-anchors after the unlock line; `Ledger` will not silently recreate an anchored file; `run()` refuses `informational` from non-allow-listed callers; four more divergences from `design.md` disclosed (intrabar funding, `close_at_end`, stop-out order and Stage B slippage, intrabar margin mark); metrics divergences disclosed, including that MAE/MFE exclude the exit bar. The Stage B `gap_slippage` divergence and the MAE/MFE exit-bar divergence are NOT fixed (each would change stored result hashes or an existing assertion). One existing test's SETUP changed (`test_second_unlock_refused_from_a_new_dataset_and_a_new_ledger_object` now uses `helpers.project_standin`); no assertion was edited. The holdout was not unlocked and no holdout data was loaded by new tests.
14. Job N (review review 3), details in `design.addendum3.md` (sha256 in `design.addendum3.sha256.txt`), done before any Phase 3 result: Stage B open-breach liquidation uses `gap_slippage`; MAE/MFE include the exit bar; intrabar entries pay funding for their entry bar (from the bar open); intrabar margin mark kept with a caveat; project-ledger auto-re-anchor after every append (atomic) with a refusal on mismatch; `holdout.json` `status_note` reworded (new sha256 `bec9931f...241187` recorded in `holdout_pin.sha256.txt`; not unlocked). THREE existing tests were amended and are tabled with before/after values in addendum 3 section 5 (`test_L2_intrabar_stop_out_is_never_better_than_the_open`, and two renamed in `TestDocumentedDivergences`); 13 tests added. J replay hash unchanged; timing hashes re-recorded.
15. Job O (review review of Job N, PASS WITH GAPS), details in `design.addendum4.md` (sha256 in `design.addendum4.sha256.txt`): an append to an EMPTY auto-anchored ledger is refused unless the anchor says count 0 (closes the truncate-to-zero-bytes hole; addendum3's delete-all claim corrected there); directory fsync added to the atomic anchor write and stray temp files removed on failure; Stage A open-price liquidation MAE/MFE now use the open only (no bar range); required caller behaviour after `AnchorError('line appended but re-anchoring failed')` documented (never retry the append). No stored hash changed (timing `result_hash` values and the phase1 log-tests output hash identical). Duplicate anchor constants (`splits.py`) disclosed, not unified. 10 tests added in `tests/backtester/test_o_anchor_empty.py` plus 1 in `test_e_margin.py`; no existing assertion edited.

## Known limitations

- Python cannot stop a determined introspecting strategy (`ctx._e`, `view._f`). The API blocks accidental and typed-tool leakage; test A's prefix check is the second line, and it caught the canary. It cannot catch leakage that is invariant to truncation (for example a model whose training data includes the test period).
- The holdout lock is a process guard: code with filesystem access or the full Bars can bypass `Dataset`. Crashed runs write no ledger line, so a strategy that crashes on seeing bad results would not be counted; the harness around `run()` must log crashes in Phase 3.
- Mid-price data with a constant modelled spread; no spread widening in volatile bars unless the caller scales it. No intrabar path: adverse-first ordering only. Partial-fill depth is a single touch fraction.
- Margin check for intrabar fills uses the bar-open mark. Stop-out ordering is worst-loss-first with a single net-direction bisection; mixed hedged books are approximate. Netting mode replaces SL/TP with the latest fill's values. Do not rely on margin outcomes for same-bar fills (`design.addendum3.md` section 1 item 4: kept as disclosed).
- MAE/MFE use bar extremes and include the whole bar of an intrabar entry (slightly pessimistic and optimistic respectively).
- Funding is a flat fraction of notional per hour; real swap schedules (triple-swap days, rollover time) are not modelled.
- Single symbol per run; account currency is the quote currency; GBP conversion, the Dan Strat invariants (float cap, campaign risk, daily breaker, skim) and the macro blackout filter are NOT applied here.
- Binance USDT feed is about 2.5 bps below Coinbase on average and is not the broker feed. No data before 2018, none for 2026-10.
- MAE/MFE now include the exit bar (Job N, `design.addendum3.md` section 1 item 2) but are bar-extreme bounds, not path measurements: a stopped trade's MAE can exceed its realised loss and its MFE can include a high that came after the stop under the adverse-first rule. The Stage B open-breach liquidation now uses `gap_slippage` (inside-bar crossings keep `stop_slippage`); the Stage A ordering divergence (addendum 2 section 1(c)) remains.
- Ledger: two writers appending at once are not supported (the head hash is cached in memory), `unlock()`'s check-then-append is not atomic across processes, and the anchor in `docs/phase2/ledger_anchor.txt` is re-written atomically after every project-ledger append (Job N, so tail deletion is detected; an append is refused if ledger and anchor disagree) but is still self-recorded by the producer (its value is independent only once someone else commits or pins it). The pinned holdout file can be edited by anything with file access; the CONFIRMED rule is a guard against accidents, not security.
- `simulate()` remains public and unledgered (documented); nothing but convention stops a Phase 3 script from calling it.
- `DEFAULT` cost values are deliberately absent (`CostModel.spread` is required), but any cost numbers used in tests and timing runs are placeholders, not calibrated.

## What Phase 3 needs

1. The owner's decisions: the Algo v1 rule spec to pre-register; the holdout in `docs/phase2/holdout.json` is now CONFIRMED (Job L, 2026-10-15, per the owner in chat; most recent 12 months of Binance data, start 2025-10-01T00:00:00Z, 525,600 rows; nothing has been unlocked; its sha256 is recorded in `holdout_pin.sha256.txt`, so any later edit blocks unlock); still to choose: the embargo in bars; hedging vs netting and the broker's stop-out and margin rules; leverage actually available.
2. Cost calibration from the MT5 export: spread by hour and volatility, swap schedule, commission, broker fill times to the second, and the entry/exit offsets seen in test J (about half of the 60 GBP/lot replay gap is unreconciled, see the J reconciliation). Then re-run J and `scripts/phase2_replay_reconcile.py` with those costs and compare against the log.
3. A thin Phase 3 harness that wraps `run()` and never calls `simulate()` (builds the Dataset with `pinned_dataset()`, logs crashes as trials, forces the `Dataset` path, computes PSR/DSR from `Ledger.trial_count()` and `distinct_trials()`, applies purged walk-forward).
4. A strategy-side risk wrapper that mirrors the Dan Strat invariants without touching `src/risk/` (or the explicit approval route if it must), a GBP conversion, the macro blackout and session-window filters, and an adapter from `HistoryView.resampled()` to `scripts/sr_channels.py` (the S/R port is still unvalidated against TradingView).
5. A decision on the Binance basis (use as-is for regime and long-history tests, calibrate level-sensitive features on the Coinbase/MT5 overlap) and on pulling the MT5 history export to extend the overlap.
6. Independent review (the reviewer): re-run the commands above, re-check the prefix check on a strategy that uses `resampled()`, and probe the view/ledger for bypasses.
