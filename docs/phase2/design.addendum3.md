# Phase 2 design addendum 3 (post-freeze engine fixes, Job N)

Author: General Grievous, 2026-10-16. Written after Droideka's third review. `design.md`, `design.addendum.md` and
`design.addendum2.md` are unchanged and frozen (hashes in their `.sha256.txt` files); this file adds to them. Its own
sha256 and UTC time are in `design.addendum3.sha256.txt`. These fixes were made BEFORE any Phase 3 result exists, so no
strategy result has been computed on the old behaviour. No strategy was evaluated, no holdout data was loaded, the
holdout was not unlocked, nothing under `src/risk/` was touched, and the project ledger was not appended to.

## 1. What changed in the engine (and what it does to addendum 2)

1. Stage B open-breach liquidation uses `gap_slippage` (addendum 2 section 1(c) item "Slippage" is now FIXED).
   `engine.py` `_stop_out` now passes `gap_slippage` when the margin level is already at or below the stop-out level at the
   bar open (`pstar = open`, for example after intrabar fills) and `stop_slippage` when the crossing is found inside the bar
   (bisection). This follows `design.md` section 7 ("the bar open if the level is already breached at the open ... then
   with `gap_slippage`"). The design sentence can also be read as applying `gap_slippage` to inside-bar crossings; I chose
   the narrower reading (only the open-breach case) because Droideka's finding and the design's "(a gap)" wording are about
   the open. If Daniel wants the wide reading it is a one-line change plus a re-recording of hashes.
   The Stage A ordering divergence STAYS DISCLOSED and unchanged (addendum 2 section 1(c) "Order"): Stage A (breach at the
   open) still runs right after protective stops and before resting orders and take-profits, whereas design section 5 puts
   the stop-out check last. Stage A already used `gap_slippage`.
2. MAE/MFE include the exit bar (addendum 2 section 3 item 1 is now FIXED). `_excursion()` is applied (a) every bar to
   positions that survive it, as before, and (b) at every exit that happens after the bar open (SL, TP, stop-out, resting
   reduce-only fills), using the bar's adverse/favourable extremes AND the exit fill price, so MAE is never smaller in
   magnitude than the realised stop loss (a gap fill can be worse than the bar low). An exit by market order AT THE OPEN does
   not take that bar's range (the position was not exposed to it). Caveats that remain: a stopped trade's MAE can exceed its
   realised loss (the low after the stop fill is counted), and its MFE can include a high the adverse-first rule says came
   after the stop; a position opened intrabar is credited the whole bar's range, as before. Treat MAE/MFE as bar-extreme
   bounds, not path measurements.
3. Funding on intrabar entries (addendum 2 section 1(a) is now FIXED). `_open` sets `pos.fund_t = ts[j]` (the bar OPEN)
   for every new position, so a limit/stop fill inside bar `j` that is still held at the close of bar `j` pays that whole bar
   (notional at close x rate x 60 s / 3600 s). Choice and why: design section 6 says a position held through a bar's close
   pays for that bar; the fill minute is not known inside a 1m bar (all intrabar fills are stamped at the bar open), so
   charging from the bar open is both design-consistent and conservative (it can over-charge by under one bar, never
   under-charge). A position filled and closed inside the same bar pays nothing (not held through the close).
4. Intrabar-fill margin check (addendum 2 section 1(d)) is KEPT AS DISCLOSED, not changed. `_open` still tests free margin
   at the bar-open mark. CAVEAT: do not rely on margin outcomes (rejections, margin-driven stop-outs) for same-bar fills.
   A limit or stop fill that is affordable at the open can breach the level at the adverse extreme in the same bar, and the
   next stop-out stage then liquidates it; the reverse (a fill rejected at the open mark that would have been affordable
   at the fill price) can also occur. A conservative adverse-mark check would need a policy for mixed hedged books and was
   not built; it should be decided in the Phase 3 design review if any strategy leans on leverage limits.

## 2. Ledger anchor (tail-deletion hole)

`Ledger.append` now re-writes the anchor atomically (temp file in the same directory, fsync, `os.replace`) after every
append, for the PROJECT ledger (`data/ledger/trials.jsonl` -> `docs/phase2/ledger_anchor.txt`). Before appending it checks
that the on-disk ledger still matches its anchor and refuses (`AnchorError`) if the anchor is missing or inconsistent, so
an append cannot launder a prior deletion or rewrite. Deleting trailing lines after any append is now detected by
`check_anchor` / `scripts/ledger_anchor.py --check`. Temp ledgers are unchanged (no anchor) unless `auto_anchor=<path>` is
passed (used by tests). `write_anchor` is also atomic now. Limits that remain: the anchor is still self-recorded by the
producer, so someone who can edit the ledger and the anchor together can still rewrite both; it becomes independent only
once Daniel commits or otherwise pins it. Two concurrent writers are still unsupported. A deletion done while NO process
is appending is caught at the next append or check, not prevented.

## 3. Holdout pin wording

`holdout.json` `status_note` no longer says "confirmed by Daniel"; it now says: accepted by Daniel in chat on 2026-10-15
(relayed by the main session; not independently verified; Daniel to commit this file). The status field is still
CONFIRMED (the pin logic needs it). The new sha256 is in `holdout_pin.sha256.txt`; old value `a9bb0871...3130ae`, new value
`bec9931f...241187`. The file was not unlocked and no holdout data was loaded.

## 4. Effect on stored hashes (informational runs, temp ledgers)

| Run | old result_hash | new result_hash | why |
|---|---|---|---|
| J replay (Phase 1 log, Coinbase, zero cost) | `1a8a01963afb8bae1c4d4c4dd3380974a1f7b9f1eaebf0792354de79683c6179` | SAME | see below |
| timing 2023 (Binance, SMA breakout, SL/TP) | `4eb53eb092733c5e51b528bf293c770556b835ee703097e11897948478818550` | `be652c39e400593e0ebd37d2df2606e79e1df252ac982ff66a89e38466333b29` | item 2 only |
| timing 2021 | `045a42d7995290ac3c0a4a5820afc3be0298412ae43d2f1438ecc89fc8b1a639` | `b8e7e94945205c1d7d043b7c8cbfc62a7b8d65dbf97a5140085310a314aed673` | item 2 only |

The J replay hash did not change, which is expected: the replay uses only market entries and market closes at bar opens,
zero costs (no funding), `close_at_end=False`, effectively unlimited margin (no stop-outs) and no SL/TP, so items 1, 3 and
4 never trigger, and item 2 only adds a bar range for exits after the open, which the replay never has. All printed replay
statistics are identical to the old run (diffed). The two timing hashes changed, with trades, net PnL, stop-outs and
rejections identical (7,676 / -14,565.4 and 34,085 / -97,619.4): the strategy uses market entries (no intrabar fill, so no
funding change) and has no stop-outs, so only item 2 applies (SL/TP exits now carry the exit-bar MAE/MFE). Attribution
proof: with ONLY the exit-bar hook disabled (scratch script, not shipped) the new code reproduces the OLD hashes
`4eb53eb0...8550` and `045a42d7...a639` exactly, so items 1, 3, 4 and the ledger changes did not alter these runs.
`design.addendum.md` (frozen) quotes the old J replay hash and the old timing hashes; the replay quote stays valid, the
timing quotes are superseded by the table above. `phase2_results.md` carries the new values.

## 5. Test amendments (every one disclosed)

| Test | Before | After | Why |
|---|---|---|---|
| `test_j_hardening.py` `test_L2_intrabar_stop_out_is_never_better_than_the_open` | liquidation price 100.0 (gap_slip 5, stop_slip 0), final balance 52.5 | price 95.0, final balance 5.0 (`100 - 9.5*(105-95)`) | item 1: design says gap_slippage. The asserted property (`<= open`, no favourable crossing credited) is still asserted. |
| `test_l_hardening2.py` `test_stage_b_open_breach_uses_stop_slippage_not_gap_slippage` | pinned 98.0 (= 100 - stop_slip 2) | RENAMED `..._uses_gap_slippage_per_design_section_7`, pins 95.0 (= 100 - gap_slip 5) | item 1 |
| `test_l_hardening2.py` `test_mae_mfe_exclude_the_exit_bar` | `(mae, mfe) == (0.0, 0.0)` | RENAMED `test_mae_mfe_include_the_exit_bar`, `(-10.0, 1.0)` | item 2 |

New tests (no existing assertion weakened): `test_stage_b_crossing_inside_the_bar_still_uses_stop_slippage`,
`test_mae_is_never_smaller_in_magnitude_than_the_realised_stop_loss`, `test_short_exit_bar_mae_mfe`,
`test_exit_at_the_open_by_market_order_does_not_take_the_exit_bar_range`,
`test_intrabar_entry_pays_funding_for_its_entry_bar`, `test_intrabar_entry_closed_inside_its_own_bar_pays_no_funding`, and the
`TestAutoAnchor` class (7 tests, including append two lines / delete the last / `check_anchor` fails). Suite: 216 -> 229
tests. No other test changed.

## 6. Scripts

`scripts/phase2_timing.py` gained one line that prints the run's `result_hash` (so the hash is recorded by the script
itself); nothing else changed. `scripts/phase2_replay_check.py` is unchanged (its hash is read from the temp ledger line).
