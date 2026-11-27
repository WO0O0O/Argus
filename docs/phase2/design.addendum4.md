# Phase 2 design addendum 4 (Job O: Droideka review of Job N, PASS WITH GAPS)

Post-hoc disclosure of reviewed fixes. Written before any Phase 3 result. design.md, addendum, addendum2 and addendum3 are unchanged.

## 1. Empty-ledger anchor hole (MEDIUM, fixed)

Finding: `Ledger.append` consulted the anchor only when the ledger already held lines (`_n > 0`). If a project (or `auto_anchor`) ledger was truncated to a zero-byte file while the anchor said count N, the first append skipped the check and re-anchored at count 1, hiding a full deletion.

Fix (`src/backtester/ledger.py`, `Ledger.append`): when an auto-anchored ledger is empty and an anchor file exists, the anchor must be readable and say `count 0`; otherwise `AnchorError` is raised BEFORE anything is written and the anchor is left untouched. The check is on append, not on construction, because read-only constructions (`check_anchor`, `verify`) must still be able to report the mismatch. Unchanged: first creation with no file and no anchor (`create=True`) works; an empty file with no anchor works; an empty file with a count-0 anchor works. The missing-anchor-on-non-empty-ledger case was already refused (existing test) and is kept. Tests: `tests/backtester/test_o_anchor_empty.py` (Droideka's probe, stale instance, project stand-in, unreadable anchor, three allowed cases).

Correction to addendum3 section 2 (not edited there): its claim that deletion is detected "after every append" over-claimed for the delete-ALL case. Between addendum3 and this fix, deleting the whole ledger (to a zero-byte file) followed by an append was NOT refused. Deleting the file entirely (no file) was already refused by `LedgerMissingError`. Now both forms are refused. Residual: a deleter who also rewrites the anchor to count 0 (or removes the anchor from an empty ledger) is not detectable by the code; the anchor is still self-recorded (see phase2_results.md).

## 2. Directory fsync (item 3, fixed) and temp-file hygiene

`_atomic_write` now fsyncs the containing directory after `os.replace` (best effort; an OSError from the directory fsync is ignored). Before this, after power loss the anchor could lag the ledger; that state is safe because ledger-ahead-of-anchor is allowed by `check_anchor`. A failed write now removes its `.<name>.tmp<pid>` file (previously a stray temp file could remain) and re-raises. Tests cover the two fsyncs, the ignored directory-fsync failure, and cleanup after a failed `os.replace`.

## 3. Required caller behaviour for `AnchorError('line appended but re-anchoring failed')`

This error means the ledger line is DURABLE and the anchor is stale. The caller (the Phase 3 runner) MUST NOT retry the append (that would duplicate the trial line). It must treat the state as "line present, anchor stale", and call only `write_anchor(ledger_path, anchor_path)` (which verifies the chain first), then continue. Any other `AnchorError` (raised before writing: mismatch, missing/unreadable anchor, empty-ledger mismatch) means nothing was written; stop and investigate, do not re-anchor over it.

## 4. MAE/MFE at a Stage A open-price liquidation (fixed, no stored hash changed)

Finding: `bar_range` is set before Stage A (`_stop_out_gap`), so a margin liquidation at the bar open took the whole bar high/low into MAE/MFE, contradicting the addendum3 rule that open-price exits take no bar range.

Fix (`engine.py`, `_stop_out_gap`): during the Stage A liquidation `bar_range` is `(open, open)`, so MAE/MFE see only the open price and the exit price (MAE is never smaller than the realised exit excursion). Note: a plain `bar_range=None` was tried first and gave MAE 0 on a -305 realised loss, so it was not used. Stage B open-breach liquidations (after intrabar fills) keep the whole bar range, because those positions were exposed to the bar. Test: `test_stage_a_open_liquidation_mae_uses_open_only_not_the_bar_range` (gap test: MAE -305, was -310 with the bar low 69).

Hash effect: none stored. Timing runs (2023, 2021) have 0 stop-outs and re-printed the same `result_hash` values as recorded in Job N (`be652c39...3b29`, `b8e7e949...d673`). The scripts/phase1_log_tests.py output hash is `1161d86b...` as before. The J replay line is untouched (the replay never reaches Stage A liquidations; test_k_reconcile passes).

## 5. Disclosed, not fixed

- Two anchor path constants remain: `ledger.PROJECT_ANCHOR` and `splits.PROJECT_ANCHOR_PATH`. Both point to `docs/phase2/ledger_anchor.txt`. They were NOT unified because `splits.py` was outside this job's editable list and tests patch the two names independently. Risk: a future change to one without the other. Recommended: `splits.py` should import the ledger constant (one-line change, needs its own test pass).
- `fsync` of the directory does not protect against all filesystems (some return EINVAL); that case is ignored by design.
- Two writers appending at once remain unsupported.
