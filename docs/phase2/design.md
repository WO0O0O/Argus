# Phase 2 design: own 1-minute backtester (pre-registered)

Author: General Grievous. Mode 1 build, research code only. No live trading, no MT5 connection, no orders, nothing under `src/risk/`.
This file is written BEFORE any engine code. Its sha256 and UTC time are recorded in `docs/phase2/design.sha256.txt`. Acceptance tests below may be ADDED to later but never weakened or removed; any change after seeing a failure must be disclosed with a reason in `docs/phase2/phase2_results.md`.

## 1. Principles (from R2, R3, R4)

1. A strategy CANNOT see the future by construction: it receives only a bounded read-only history view up to the last CLOSED bar, and every order fills no earlier than the open of the next bar.
2. Typed tool surface: a strategy talks to the engine only through `HistoryView` (read) and `Context` (submit/cancel/close, read account). No raw arrays, no data path, no clock other than `ctx.now`.
3. One evaluation entry point (`run`) writes the trial ledger itself on every run, so the ledger is complete by construction.
4. A final holdout window exists that the search API cannot read until a one-time logged `unlock`.
5. Independent empirical guard: a prefix-invariance checker (Freqtrade lookahead-analysis idea) re-runs on truncated data and must reproduce identical signals and fills. This catches leaks that API restrictions miss (Python cannot stop a determined introspecting strategy; the checker is the second line of defence).

## 2. Architecture (stdlib only; numpy is not installed and nothing is pip-installed)

```
src/backtester/
  data.py     Bars (array-module columns), CSV loaders, data hash, HistoryView
  costs.py    SymbolSpec, CostModel, FillRules, AccountSpec (dataclasses, scaled by cost scenario)
  engine.py   Context, Order, Position, run() event loop, stop-out, results
  metrics.py  summary metrics (MAE/MFE, Sharpe, win rate, expectancy, drawdown, cost breakdown)
  ledger.py   Append-only hash-chained JSONL trial ledger
  splits.py   Dataset with holdout lock, walk-forward, purged/embargoed k-fold
  checks.py   prefix_invariance() leak detector
tests/backtester/   unittest suite (acceptance tests A to J)
scripts/fetch_binance_history.py   Step 2 long-history downloader
scripts/phase2_replay_check.py     Acceptance test J (informational)
```

## 3. Data layer

- `Bars`: columns `ts` (int64 epoch SECONDS UTC, bar OPEN time), `open`, `high`, `low`, `close`, `volume` (float64), held in `array.array`. Strictly increasing `ts`. Gaps (missing minutes) are NOT forward-filled; they remain absent and are counted by `Bars.gaps()`.
- Normalised CSV format on disk: header `ts_utc_epoch,open,high,low,close,volume`, ts in seconds. The loader also reads the Coinbase file in `data/raw/` (column order low,high,open,close) by header names.
- Binance timestamps are auto-detected by digit count at ingestion (13 digits = ms, 16 digits = us, 10 = s) and normalised to seconds. Never mixed after ingestion.
- `data_hash` = sha256 over the little-endian packed bytes of the window's columns (ts, open, high, low, close, volume) plus the row count. Identical data gives an identical hash regardless of file formatting.
- Prices are treated as MID prices. Bid/ask are derived from the spread model.

## 4. Bar semantics (the look-ahead contract)

- A bar is labelled by its OPEN time `ts[i]` and covers `[ts[i], ts[i]+60)`. Its OHLC is knowable only at `ts[i]+60`.
- After bar `i` closes the engine calls `strategy.on_bar(view, ctx)`. `view` exposes bars `0..i` only. `ctx.now = ts[i]+60`.
- Orders submitted during that call become active from bar `i+1`. A market order fills at the OPEN of the next available bar (bar `i+1`, or the first bar after a data gap). No order can fill in the bar in which it was submitted. Therefore a signal on closed bar `t` fills no earlier than the open of bar `t+1`.
- `HistoryView` API: `n`, `last_ts`, `close(k=0)` (k bars ago, k>=0), `field(name, k)`, `window(name, count)` (tuple copy of the last `count` values), `resampled(tf_minutes, count)` (only COMPLETE higher-timeframe bars whose end time <= `ctx.now`). Negative lags, absolute indexing and over-long lookbacks raise `LookAheadError`/`IndexError`. The view object forbids attribute assignment.
- The last bar's callback is made, but its orders can never fill (no bar `i+1`).

## 5. Order types and conservative fill rules

Notation per bar `j`: mid O,H,L,C; half-spread `h = spread/2` (after cost scaling); ask = mid + h, bid = mid - h; `tick` = symbol tick size.

Types: `market`, `limit`, `stop`, each with optional attached `sl` and `tp` (absolute prices), optional `expire_bars`. `close(position_id)` and `cancel(order_id)`.

Within-bar processing order (adverse-first, fixed): (1) market orders fill at open of bar j; (2) protective stops (SL) of existing positions and of positions opened by (1); (3) pending stop/limit orders in creation order; positions opened here are exposed to this bar's adverse extreme for SL purposes (assume entry came first) but their TP is not eligible until bar j+1; (4) TPs of positions that existed before step (3); (5) stop-out check; (6) funding accrual and mark-to-market at close. If a position's SL and TP are both reachable in bar j, SL wins.

- Market buy fills at ask(open), sell at bid(open). If the previous bar is missing (gap), the fill is still the next available open (documented gap risk).
- Limit buy at price P: fills only if `ask_low = L + h <= P - limit_through_ticks*tick` (price trades THROUGH by a pre-set number of ticks; default 1). Fill price is P (no price improvement, even if the bar gaps better). If `P - through*tick < ask_low <= P` (touch zone) then `touch_fill_fraction` (default 0.0) of the remaining quantity fills at P and the remainder stays working. Limit sell mirrors on bid (`H - h`).
- Stop (buy-stop, or protective stop of a short) triggers when `ask_high = H + h >= P`. Fill = the WORSE of P and the bar's ask open (if the bar gaps through, fill at the open, plus `gap_slippage`); otherwise P + `stop_slippage`. Sell-stop / protective stop of a long mirrors with bid (`L - h <= P`; fill = min(P, bid open) - slippage).
- TP is a limit order on the closing side and uses the limit rule (through-ticks, no improvement).
- Rejected orders (margin, zero qty, bad price side) are recorded with a reason and counted; they never raise inside the event loop.

## 6. Costs

- Spread: per-symbol parameter in price units (`SymbolSpec.spread`), applied as half on each side (buy at ask, sell at bid). Round-trip spread cost = spread x qty exactly.
- Commission: `commission_rate` (fraction of notional per side) plus `commission_per_unit` (per unit of quantity per side). Charged to balance at each fill.
- Funding/swap: `funding_long_per_hour` and `funding_short_per_hour` (fraction of notional per hour held; positive = pays). Accrued each bar a position is held through the bar close: `notional_at_close * rate * 60/3600`, debited from balance. A position filled at the open of bar a and closed at the open of bar b pays for bars a..b-1.
- Slippage: `stop_slippage`, `gap_slippage` (price units).
- Scenarios: `cost_scale` in {1, 1.5, 2} multiplies spread, commission (both parts), funding and both slippages. `cost_scale` is stored in the config and the ledger.

## 7. Account model

- Quote currency = account currency (USD for BTCUSD/BTCUSDT). GBP conversion is a post-processing step outside this engine.
- `balance` (realised cash after costs), `equity = balance + unrealised`, unrealised marked at the liquidation side (longs at bid close, shorts at ask close). Equity is recorded every bar.
- `leverage` L: margin used = sum(notional_at_mark)/L. `margin_level = equity / margin_used * 100` (infinite when flat). A fill that would leave free margin (`equity - margin_used`) negative is rejected, except fills that only reduce exposure.
- Stop-out: `stop_out_level` (percent, default 50, configurable). Each bar the engine evaluates the margin level at the opening price and then at the bar's adverse extreme (long: bid low; short: ask high). If breached, positions are closed worst-loss-first until the level is restored. The close price is the price at which the level crosses the stop-out threshold (found by bisection) if that price lies inside the bar, or the bar open if the level is already breached at the open (a gap), then with `gap_slippage`. Balance is floored at zero (`negative_balance_protection`, default True); the amount forgiven is recorded as `nbp_adjustment`.
- `netting` flag: False (default) = hedging, each fill is its own position with its own SL/TP. True = one net position per symbol, fills average in or reduce or flip; the latest fill's sl/tp (if given) replaces the net position's. The broker's real mode is unconfirmed; both are supported.
- Single symbol per run in Phase 2. `SymbolSpec` and `Bars.symbol` make a multi-symbol loop a later extension; not built.

## 8. Splits, holdout and walk-forward

- `Dataset(bars, holdout_start_ts, embargo_bars)`: the search region is `ts < holdout_start_ts - embargo_bars*60`. `dataset.search()` and walk-forward folds are the only data the search API hands out. `dataset.holdout(token)` raises `HoldoutLockedError` unless `dataset.unlock(reason, ledger)` has been called; `unlock` writes an `holdout_unlock` ledger line (ts, reason, data hash, holdout bounds) and may be called once only (a second call raises).
- `walk_forward(n, train, test, step, purge, embargo, anchored)` yields folds of bar-index ranges inside the search region. The last `purge` bars of each training range before the test start are dropped, and the embargo is applied after each test window. `purged_kfold(n, k, purge, embargo)` is provided for CPCV-style work.
- Boundary: the lock is a process guard against accidents and typed-tool agents, not security against code with filesystem access.

## 9. Trial ledger

- `Ledger(path)`: JSONL, one object per line: `idx` (global line index), `trial_index` (count of run lines so far, 1-based, on run lines), `ts` (UTC ISO, wall clock), `event` (`run` or `holdout_unlock`), `strategy_id`, `family`, `config_hash`, `trial_key` (hash of strategy id + params + run config EXCLUDING `cost_scale`), `data_hash`, `split`, `metrics`, `result_hash`, `prev_hash`, `hash` (sha256 over the canonical JSON of the line without `hash`, which includes `prev_hash`).
- Opened in append mode only; every `run()` call appends exactly one line before returning. `verify()` re-walks the chain and reports the first break. `trial_count(family=None)` returns the number of run lines; `distinct_trials()` counts distinct `trial_key` (cost scenarios of one configuration are one trial for deflated-Sharpe purposes; both numbers are reported, the larger is the conservative N).
- Runs on raw `Bars` outside a `Dataset` are recorded with `split="adhoc"` and still counted.

## 10. Metrics

net PnL, return, trade count, win rate, expectancy, profit factor, max drawdown (per-bar equity), annualised Sharpe from daily equity changes (sqrt(365)), per-trade MAE and MFE (using bar adverse/favourable extremes, in quote currency), cost breakdown (spread, commission, funding, slippage), stop-out count, rejected-order count, max leverage used.

## 11. Performance target

A 1-year, 1-minute run (about 525,600 bars) with a trivial strategy completes in well under 60 s (target under 15 s) on this machine, measured and reported.

## 12. PRE-REGISTERED ACCEPTANCE TESTS

Run with: `cd 04_day_trading_quant && python3 -I -m unittest discover`. Phase 2 is DONE only if all of A to I pass (pass/fail), the data deliverables in section 13 exist, and J is reported. Tolerance for closed-form numeric checks: absolute error <= 1e-6 in quote currency.

| ID | Test | Pass condition |
|---|---|---|
| A | Prefix invariance | For a deterministic test strategy on a synthetic random-walk series and on a real slice of `data/raw/coinbase_btcusd_1m.csv`, runs on data truncated at several times T reproduce the full run's order submissions, fills and equity for all bars up to T exactly. The `prefix_invariance` checker also FLAGS an introspecting cheat canary. |
| B | One-bar shift and peeking | A canary that reads bar t+1 (negative lag, absolute index, over-long window, partial resampled bar) raises `LookAheadError`/`IndexError`. A strategy that signals on close[t] and submits a market order fills at open[t+1] (+/- half spread), never at close[t]; passing a price to `market()` is rejected (TypeError). Shifting the data one bar changes a known-profitable lookahead-free rule's result consistently with a one-bar delay (fills move by exactly one bar). |
| C | Closed form | Buy-and-hold with zero costs: final equity = initial + (exit open - entry open) x qty. Zero-cost round trip equals price move x size, long and short. |
| D | Cost accounting | On a flat synthetic series, net PnL of a round trip equals exactly `-(spread x qty + 2 x commission + funding)` for stated parameters, with each component matching its closed-form amount separately; scenarios 1x, 1.5x, 2x scale the costs by exactly those factors. |
| E | Margin and stop-out | A synthetic gap larger than equity triggers stop-out at the open price of the gap bar, balance floors at zero with `nbp_adjustment` equal to the shortfall; a non-gap decline triggers stop-out at the price where margin level equals the configured level (within 1e-6 of the analytic value); a rejected over-leveraged order is recorded. |
| F | Fill rules | Synthetic bars verify: gap through a stop fills at the open with gap slippage; touch-only stop fills at stop plus slippage; limit through by the tick count fills at the limit; limit that only touches does not fill with fraction 0 and partially fills with fraction 0.5; SL beats TP in the same bar; TP not eligible on the entry bar of a limit fill; order never fills in its submission bar. |
| G | Ledger | Every `run()` appends exactly one line; line count grows by one per run; tampering with an earlier line or deleting a line makes `verify()` fail; `trial_index` increments; `distinct_trials` treats cost scenarios of one configuration as one trial. |
| H | Holdout lock | `holdout()` before `unlock` raises; walk-forward folds and `search()` never contain holdout or embargo bars; `unlock` writes a ledger line; second `unlock` raises; holdout readable after unlock. |
| I | Determinism | Two identical runs give identical `result_hash`, metrics and `data_hash`; changing one price changes `data_hash` and `result_hash`. |
| J | Replay (INFORMATIONAL, not pass/fail) | Engine replays the Phase 1 log's entries (market orders at their actual UTC times and lots, closed at the actual close times; open times in the log are UTC+3, converted) on Coinbase prices. Report correlation, mean/median absolute error and total versus the log's price-based PnL. Feed differs, so no threshold. |

Additional supporting tests (also required to pass): data hash/loader unit tests (ms/us/s detection, gap counting, header-order independence), splits helpers (purge/embargo arithmetic, disjoint test windows), resampling completeness, hedging vs netting position bookkeeping.

## 13. Data deliverables (Step 2)

`scripts/fetch_binance_history.py` downloads Binance spot BTCUSDT 1m monthly zips from 2018 onward, verifies each against its published `.CHECKSUM` (sha256), normalises timestamps to seconds, writes `data/raw/binance/BTCUSDT_1m_YYYY-MM.csv` and `data/raw/binance/MANIFEST.json` (per-file sha256, rows, first/last ts, gaps). Stops and reports if total size would exceed 3 GB. `docs/phase2/data_notes.md` records the BTCUSDT versus Coinbase BTC-USD basis over the 2025 overlap (mean and percentiles of absolute gap). Downloaded content is untrusted data: parsed defensively, never executed.

## 14. Known limitations declared in advance

Mid-price data with a modelled constant spread (no real spread history); no intrabar path (adverse-first assumption); no partial-fill depth modelling beyond the touch fraction; single symbol; GBP conversion and the Dan Strat risk invariants are NOT applied here (they live in `src/risk/` and Phase 3+); Binance spot USDT is not the broker feed; Python introspection can defeat the view (guarded by test A).
