# Phase 2 design addendum 2 (post-freeze disclosures, Job L)

Author: General Grievous, 2026-10-15. Written after Droideka's second review. `design.md` (sha256 `435c2338...80be45`,
`design.sha256.txt`) and `design.addendum.md` (sha256 in `design.addendum.sha256.txt`) are unchanged and frozen; this file
adds to them. Its own sha256 and UTC time are in `design.addendum2.sha256.txt`. Like addendum 1 it is a comparison of
`design.md` against the code, not a proof of completeness. No strategy has been evaluated and the holdout was not unlocked.

## 1. Four divergences from design.md that addendum 1 did not list

(a) Funding on intrabar entries. `design.md` section 6: a position "filled at the open of bar a ... pays for bars a..b-1".
For a limit or stop order that fills INSIDE bar `j`, `engine.py` `_open` sets `pos.fund_t = ts[j] + 60` (the close of bar `j`),
so no funding is charged for the entry bar. Market entries (filled at the open) are charged from `ts[j]` as designed.
Effect: intrabar entries are under-charged by at most one bar of funding (notional x rate x 60 s / 3600 s); not material at
the placeholder rates used, but it biases funding costs down for limit/stop strategies. Not changed (changing it alters
every limit/stop run's `result_hash`).

(b) `close_at_end=True` is the default (`RunConfig`). At the last bar any open position is force-closed at the last close
minus (long) or plus (short) the half spread, with reason `end_of_data`, no slippage, and the commission of that fill. The
design does not describe this. The Phase 1 replay (`phase2_replay_check.py`) sets `close_at_end=False`. Any other run books
an exit that did not happen in the market on its last bar; Phase 3 must set the flag deliberately and report trades with
reason `end_of_data` separately.

(c) Stop-out ordering and the Stage B slippage.
 - Order: `design.md` section 5 puts the stop-out check LAST (step 5, after take-profits). The code runs a Stage A check
   (`_stop_out_gap`, margin level already at or below the stop-out level at the bar OPEN) right after the protective stops
   and BEFORE resting stop/limit orders and take-profits; Stage B (`_stop_out`, crossing inside the bar) runs last. Effect:
   a position that would have been closed by a take-profit in the same bar is liquidated first if the account was already
   below the stop-out level at the open. Stage A is priced at the open with `gap_slippage`, which is the design's gap rule.
 - Slippage: `design.md` section 7 says the close price is the crossing price, or the bar open if the level is already
   breached at the open, "then with `gap_slippage`". Stage B (`engine.py` `_stop_out`) prices EVERY liquidation, including
   the case where `pstar = open` (breach at the open after intrabar fills), with `stop_slippage`. NOT FIXED in Job L: the
   existing test `test_L2_intrabar_stop_out_is_never_better_than_the_open` (post-freeze L2) asserts a liquidation price of
   exactly the open with `stop_slip=0`; that test cannot be changed without weakening it, and the L2 change is itself
   already post-freeze. Effect: when `gap_slippage > stop_slippage` (usual) the intrabar open-breach liquidation is
   cheaper than the design says. The current behaviour is pinned by `TestDocumentedDivergences.test_stage_b_open_breach_uses_stop_slippage_not_gap_slippage`
   (`test_l_hardening2.py`) so a later change is deliberate. Whether to switch it (and update the L2 test and the
   hashes of any run that hits it) is a decision for the Phase 3 design review.

(d) Intrabar-fill margin check. `_open` computes free margin as `equity_at(self.mark) - margin_at(self.mark)` where
`self.mark` is the bar OPEN (`_process_bar` sets it). A limit/stop fill later in the bar is therefore tested against the
margin at the open, not at the fill price or the bar's adverse extreme; a fill that looks affordable at the open can
immediately breach the level (Stage B then liquidates it). Already listed as a limitation in `phase2_results.md`; recorded
here as a design divergence (design.md section 7 does not say which mark).

## 2. Holdout data loaded by the Phase 2 OHLC validation

The all-data OHLC validation (addendum 1 section 4 item 1) loaded every Binance file including the holdout months 2025-10
to 2026-09 (525,600 rows). Only the pass/fail result and row counts were looked at (all 4,591,534 Binance rows pass; no
price statistics were computed). The holdout was not unlocked and no holdout result exists.

## 3. Metrics (`metrics.py`) against design.md section 10

Section 10 lists: net PnL, return, trade count, win rate, expectancy, profit factor, max drawdown (per-bar equity),
annualised Sharpe from daily equity changes (sqrt 365), per-trade MAE/MFE with bar extremes in quote currency, cost
breakdown, stop-out count, rejected-order count, max leverage used. All are present. Divergences and interpretations:

 1. MAE/MFE EXCLUDE THE EXIT BAR (real divergence). MAE/MFE are updated in `_close_bar`, which runs after `_process_bar`; a
    position closed in bar `j` is gone by then, so the range of its own exit bar is never recorded. A one-bar stop-out has
    MAE 0 and MFE 0 although it lost money (pinned by `test_mae_mfe_exclude_the_exit_bar`: SL fill 95, net -5, mae 0.0).
    Consequence: `mae_mean` and `mae_worst` UNDERSTATE adverse excursion, most for stopped trades, and the stop exit bar is
    the worst one. Design intent ("bar adverse/favourable extremes") would include it. Not fixed: it changes `trades` and
    therefore every `result_hash` (including the J replay and timing hashes). Phase 3 must not use MAE/MFE for stop
    placement until this is fixed in a reviewed change that re-records those hashes.
 2. Sharpe: computed from percentage changes of the LAST equity of each UTC calendar day (day-over-day ratio), not absolute
    daily changes; days with no rows are skipped; the first return is relative to the first day's close, not the initial
    balance; needs more than 2 returns; `None` if the standard deviation is 0. Annualisation sqrt(365) as designed.
    "Daily equity changes" in the design is ambiguous between percentage and absolute; the percentage reading was used.
 3. Max drawdown: peak starts at the initial balance; `max_drawdown` is the largest absolute peak-to-trough fall on per-bar
    equity; `max_drawdown_pct` is the percentage at the moment of that largest ABSOLUTE drawdown, which is not necessarily
    the largest percentage drawdown.
 4. Trades are closed fragments: a partial take-profit, a netting reduction or a stop-out of one position is one trade row
    each, so `n_trades`, `win_rate` and `expectancy` are per fragment. A trade's `net` is gross minus commissions minus
    funding; spread and slippage are embedded in the fill prices and shown in the cost breakdown, not subtracted again.
    `win_rate` counts `net > 0` as a win, so a zero result is a loss. `profit_factor` is `None` when there are no losses.
 5. `stop_outs` counts liquidation episodes (one `_liquidate` call), not positions closed.
 6. `max_leverage_used` is notional / equity sampled at bar closes only.
 7. `net_pnl` is final equity minus the initial balance, so with `close_at_end=False` it includes unrealised PnL.

## 4. Job L hardening (new code and its limits)

 - `Dataset.unlock()` in `test_mode` now also refuses (i) bars with more than 2,000 rows at/after the pinned start epoch
   (any symbol label; the real holdout has 525,600), (ii) a ledger that is the project ledger by identity (`samefile`), by
   whole-file sha256, or by chain origin (first line hash equal), and (iii) an invalid ledger chain. The data check reads
   no data file. RESIDUAL: a slice of at most 2,000 real rows passes; the caller must already hold those rows.
 - Pin hash record: `docs/phase2/holdout_pin.sha256.txt` holds the sha256 of `holdout.json` taken when its status became
   CONFIRMED (2026-10-15, "confirmed by Daniel in chat", relayed by the calling agent). A non-test unlock requires the pin
   object's hash AND the current file's hash to equal the record. The record is a file the producer wrote; its independent
   value begins when Daniel commits it.
 - Non-test unlock order: pin CONFIRMED, pin-hash record, `check_anchor` (file exists, chain valid, anchored line matches),
   Ledger object not stale versus disk, no earlier unlock for the id; then the unlock line is appended and the anchor is
   rewritten immediately (`recorded_by  src/backtester/splits.py Dataset.unlock()`).
 - `Ledger(path, create=None, anchor_path=None)`: a missing file is not recreated if an anchor says it should exist
   (`LedgerMissingError`, even with `create=True`); the project ledger's first creation needs `create=True`; `create=False`
   never creates. Other paths keep the legacy auto-create so temp ledgers work.
 - `run()` raises `InformationalNotAllowedError` for `informational=True` or a split in `INFORMATIONAL_SPLITS` unless the
   direct caller file is `scripts/phase2_replay_check.py`, `scripts/phase2_replay_reconcile.py` or under `tests/backtester/`
   (checked from the call frame). It is an accident guard, not security: any code can still `Ledger.append` a hand-made
   line or wrap a call from an allowed file. `Ledger.counts()` reports trials and informational lines separately. The
   existing J replay line (split `replay_informational`) is untouched.
 - Test edits: `test_j_hardening.py::test_second_unlock_refused_from_a_new_dataset_and_a_new_ledger_object` now builds its
   stand-in project ledger with `helpers.project_standin` (which also patches the anchor, pin-hash record and pin paths to
   temp files) instead of patching only `PROJECT_LEDGER_PATH`; the `pin(...)` line became the helper's yielded pin. No assertion
   changed. New tests are in `tests/backtester/test_l_hardening2.py`.

## 5. Trade-count hypothesis (7,675 vs 7,676 and 34,079 vs 34,085)

Tested in Job L with a scratch script that patched `_Sim._open` to reject an order whose SL or TP is on the wrong side of
the FILL price (the pre-change "market order through its own SL is rejected" rule) on the timing strategy and settings of
`scripts/phase2_timing.py`: 2023 gives 7,675 trades with 1 rejection versus 7,676 with the current rule; 2021 gives 34,079
with 6 rejections versus 34,085. Both first-run counts are reproduced exactly, and the difference equals the number of
rejections. The explanation is therefore supported for these two runs: the first-run figures are what the pre-change rule produces.
That the first timing run actually used that rule is an inference (the original code state was not archived); it is
consistent with disclosure 5 in `phase2_results.md` (the "open then stop" refinement came after the real-2023 gap was found).
