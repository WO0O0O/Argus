# Phase 2 design addendum (post-freeze disclosures)

Author: General Grievous. Written AFTER the engine was built and AFTER `design.md` was frozen. `design.md` is unchanged
(sha256 `435c23389ce362cbbf7c70a5d5f2e92f13f338ae117e06e0946705b83c80be45`, recorded in `design.sha256.txt` before any engine
code). This addendum does not amend the pre-registration; it lists every difference between `design.md` and what the code
does, so a reader of the design is not misled. Its own sha256 and UTC time are in `design.addendum.sha256.txt`, recorded
after this text was final. The list comes from reading `design.md` against the code; it is not a proof of completeness
(an independent reviewer should repeat the comparison). Nothing here was chosen after looking at a Phase 3 result: no
strategy has been evaluated.

## 1. API deviations

| # | design.md says | Code does | Consequence |
|---|---|---|---|
| 1 | section 8: `dataset.holdout(token)` and `dataset.unlock(reason, ledger)`; the ledger is an `unlock` argument | `holdout()` takes no token; `unlock(reason)` takes only the reason; the ledger is given to the `Dataset` constructor (`Dataset(bars, start, embargo_bars, ledger=...)`) | A Dataset built without a ledger cannot unlock (raises `HoldoutLockedError`). There is no token to guard. The guard is the ledger line plus the rules in section 5 below. |
| 2 | section 8: `embargo_bars` and walk-forward `embargo`/`purge` | These are BAR COUNTS (array positions), not durations | Across a data gap an embargo of N bars covers more than N minutes (section 3). Test `test_embargo_is_a_bar_count_so_a_gap_widens_it_in_wall_time`. |
| 3 | sections 2 and 6: `SymbolSpec` with `SymbolSpec.spread` | `SymbolSpec` does not exist. The spread is `CostModel.spread` (price units, REQUIRED, no default); contract size is `AccountSpec.contract_size`; the symbol is `RunConfig.symbol` and `Bars.symbol`; tick size is `FillRules.tick_size` | No per-symbol object, so nothing ties a spread to a symbol except the caller. Phase 3 must set all of these per instrument explicitly. |
| 4 | section 5: rejected orders include "bad price side" | A wrong-side SL/TP is rejected AT SUBMISSION with reason `bad_sl_tp_side`, judged against the last closed price (market) or the order price (limit/stop); `submit()` returns `None` and the rejection is recorded with the submission bar index. The check is a static strategy-error test using information available at submission, not a fill-time test | A limit/stop whose SL/TP is on the wrong side of the ORDER price is rejected even if the market later moves. |
| 5 | not stated | A MARKET order whose SL is already breached by the gap at fill time is NOT rejected: the position opens at the next open and the stop executes under the gap rules in the same bar (`sl` fill with `gap_slippage`). Found on the real 2023 data (80-minute outage gap) | The loss is booked rather than hidden. Test `test_market_order_gapping_through...` in `test_f_fills.py`. |
| 6 | section 5: "Rejected orders (margin, zero qty, bad price side) are recorded ... they never raise inside the event loop" | `submit()` raises `ValueError` for non-positive or non-finite qty, non-positive or non-finite price/sl/tp, a missing price on limit/stop orders, and an invalid side; `close()` raises `ValueError` for an unknown position id; `Dataset.__init__` raises `ValueError` if the holdout start is at or before the first bar or after the last bar. These raise from inside the strategy callback, so they surface as exceptions in the strategy's `on_bar` (the event loop does not catch them). Only margin, `no_position` and `bad_sl_tp_side` are recorded as rejections | A strategy bug aborts the run with an exception and (for `run()`) writes NO ledger line. See the limitation on crashed runs in `phase2_results.md`; the Phase 3 harness must log crashes. |
| 7 | section 6: funding "Accrued each bar a position is held through the bar close: `notional_at_close * rate * 60/3600`" | Funding accrues on WALL TIME: each accrual charges `qty * contract_size * price * rate * dt / 3600` where `dt` is the time since the last accrual, so a position held across a data gap is charged for the gap (at the price of the first bar after the gap, or the exit price if it exits first) | More funding than a per-bar count whenever a position spans a hole. Test `test_funding_accrues_on_wall_time_including_the_gap`. |
| 8 | section 9: `event` is `run` or `holdout_unlock`; `trial_count()` is "the number of run lines" | A third event `prefix_check` exists (non-trial diagnostic line from `checks.ledgered_prefix_invariance`). `holdout_unlock` lines now also carry `holdout_id`, `test_mode`, `pin_sha256`, `pin_status`. `trial_count()`/`distinct_trials()` EXCLUDE informational runs by default (see section 5 item f) and take `include_informational=True` to count all. `trial_index` remains the raw run-line sequence number and is not a deflation count | Phase 3 must deflate with `trial_count()`/`distinct_trials()`, never with `trial_index`. |
| 9 | section 1.3: "one evaluation entry point (`run`)" | `simulate()` is also exported and is UNLEDGERED. It stays public because `run()`, the prefix checker and unit tests use it | Its docstring and the engine module docstring now say so in capitals; `checks.ledgered_prefix_invariance` adds a ledger trace for diagnostics. Using `simulate()` for a reported result would hide a trial; Phase 3 must use `run()`. This remains a convention that tests cannot enforce on arbitrary callers. |
| 10 | section 12 tests, the prefix checker | `prefix_invariance` calls `simulate()` (not `run()`) so its truncated replays are not trials | As in `phase2_results.md` disclosure 6. |

## 2. Corrected statement about walk-forward embargo

`phase2_results.md` (disclosure 6, before this job) said the walk-forward `embargo` is "effectively a no-op for forward
folds (training always precedes the test window)". That is FALSE. A rolling or anchored training range of a later fold
usually contains the earlier test windows, and the embargo removes the `embargo` bars that follow each earlier test window
from that training range. Example (`tests/backtester/test_j_hardening.py::TestWalkForwardEmbargoFold2`),
`walk_forward(1000, train=300, test=100, step=100, embargo=15)`:

| fold (index) | test | train with embargo=0 | train with embargo=15 |
|---|---|---|---|
| 0 | (300, 400) | (0, 300) | (0, 300) |
| 1 | (400, 500) | (100, 400) | (100, 400) (the embargo (400,415) lies beyond the training end) |
| 2 | (500, 600) | (200, 500) | (200, 400) and (415, 500): bars 400 to 414 are removed |

With `purge=20` as well, fold 2 trains on (200, 400) and (415, 480). The earlier test `test_walk_forward_purge_arithmetic`
used `embargo=15` but only asserted folds 0 and 1, where the embargo happens not to bite; that is why the false statement
survived. The new test asserts folds 2 and 3 and the anchored case.

## 3. Wall time versus bar count (what each rule actually uses)

Bars are rows; a data gap is a jump in `ts`. Tests: `TestGapSemantics` in `test_j_hardening.py`, using a series with an
80-minute hole.

| Rule | Unit | Across an 80-minute hole |
|---|---|---|
| `view.close(k)`, `view.open(k)`, `view.ts(k)`, any lag `k` | ROWS | lag 1 right after the hole is 81 minutes earlier |
| `view.window(name, count)` | ROWS | a 5-row window spans 84 minutes |
| `view.resampled(tf, count)` | WALL TIME (UTC-aligned buckets); a bucket is complete if its end time is not after the last closed bar's close time | A bucket with missing minutes is still returned, built from the rows that exist (volume is the sum of existing rows); a bucket entirely inside a hole does not appear |
| `ctx.now` | wall time = last closed bar's open + 60 s | not advanced by the hole until the next row |
| order `active_from` (earliest fill) | ROWS (next row) | first row after the hole |
| market order fill | next row's open | fills at the first open after the hole (documented gap risk) |
| `expire_bars` | ROWS: `expire_at = submission row + expire_bars`, order lives while `row <= expire_at` | an order with `expire_bars=3` survives an 80-minute hole and can fill 3 rows (over 80 minutes) later |
| SL/TP/stop evaluation | each row's OHLC | nothing is evaluated inside the hole; a stop breached in the hole fills at the first row after it under the gap rules |
| funding | WALL TIME (item 7 above) | the hole is charged |
| `Dataset` embargo, `walk_forward`/`purged_kfold` purge and embargo, `search_len` | ROWS (bar count) | N bars of embargo before a hole cover N plus the hole's minutes |
| `Dataset` holdout start | `Bars.index_at_or_after(start_ts)`: the first row at or after the timestamp | if the start falls inside a hole the holdout begins at the first row after it |
| daily metrics (`metrics._daily_returns`, Sharpe) | UTC calendar days of the row timestamps | days entirely inside a hole have no observation and are skipped |

## 4. Small engine and data fixes made after the freeze (optional item, each with a test)

All three are post-freeze behaviour changes. They are recorded here because they change what the code does relative to
the build that `phase2_results.md` first described. The Droideka labels "L1" and "L2" were not in my task text beyond the
short descriptions; my reading of each is stated so a reviewer can disagree.

1. `Bars` validates that `open` and `close` lie inside `[low, high]` (raises `ValueError` otherwise). Checked first on the
   real data: all 4,591,534 Binance rows (105 files) and the 155,521 Coinbase rows pass, so no existing result depends on
   it. Three existing test FIXTURES violated the rule and were corrected (not assertions): `test_b_lookahead` (a high
   below the close), `test_f_fills` (an open above the high in an unused final row), `test_i_determinism` (a close
   perturbed outside the bar). Tests: `test_bars_reject_open_or_close_outside_high_low`, `test_loader_rejects_a_csv_row_with_close_above_high`.
2. L1, balance floor in hedging mode (my reading: realised balance was floored at zero after any bar in which it was
   negative, even while another open position carried unrealised profit, which created money and booked it in
   `nbp_adjustment`). Now the floor applies only when no position is open. The `balance` array may therefore be negative
   while a winner is open; equity is balance plus unrealised. Tests: `test_L1_hedged_loss_does_not_get_forgiven_while_a_winner_is_open`
   (old code: balance 0, nbp_adjustment 20, equity 100; new: balance -20, nbp 0, equity 80) and `test_L1_floor_still_applies_once_flat`.
3. L2, intrabar stop-out price (my reading: when the margin level was already at or below the stop-out level at the bar
   OPEN after intrabar fills, the bisection range ran up to the high (long) or down to the low (short), so the liquidation
   could print at a price BETTER than the open). Now it liquidates at the open. The ordinary case (level above the
   threshold at the open, crossing inside the bar) is unchanged. Test: `test_L2_intrabar_stop_out_is_never_better_than_the_open`
   (a gapping buy-stop; old behaviour liquidates near 100.5, new at the open, 100.0).

Effect on results: the J replay (zero cost, huge balance) has an identical `result_hash` before and after
(`1a8a0196...c6179`); the 2021 and 2023 timing runs have identical `result_hash` between the committed engine and the
working tree (see `phase2_results.md`). No stored result changed.

## 5. Holdout and ledger hardening (new, post-freeze)

(a) Pinned holdout: `docs/phase2/holdout.json`, status PROPOSED, `holdout_id` `binance_btcusdt_1m_last12m_v1`, start
`2025-10-01T00:00:00Z` (epoch 1759276800), the most recent 12 complete months of the Binance data (2025-10 to 2026-09,
525,600 rows, 0 missing minutes per the manifest). It needs Daniel's confirmation and was never unlocked. `Dataset` now
requires `pin=load_pin()` (start and symbol must match, else `HoldoutPinError`) or an explicit `test_mode=True`;
`pinned_dataset()` is the production constructor.
(b) `unlock()` reads the ledger file on disk and refuses if the `holdout_id` already has a `holdout_unlock` line, from a
new `Dataset`, a new `Ledger` object or a new process.
(c) `unlock()` accepts only the project ledger `data/ledger/trials.jsonl` and only when the pin status is CONFIRMED.
`test_mode=True` permits a temp ledger but is refused on the project ledger.
(d) `scripts/ledger_anchor.py --write/--check` and `docs/phase2/ledger_anchor.txt` (count, head hash) detect tail
truncation and a rebuilt ledger. The anchor is self-recorded by the producer; its independent value needs it committed or
pinned by someone else.
(e) `simulate()` documented as unledgered (item 9 above) plus `ledgered_prefix_invariance`.
(f) Informational runs: the J replay line (`split` `replay_informational`) stays in the append-only ledger unedited and is
excluded from trial counting by a field/split rule (`ledger.is_informational`); new informational runs use
`run(..., informational=True)`.

Residual weaknesses (stated, not fixed): the holdout lock and the ledger rules are process guards, not security (code with
file access can bypass them or edit `holdout.json`); two processes appending to one ledger at the same time are not
supported (`Ledger` caches the head hash in memory); the check-then-append in `unlock()` is not atomic across processes.
