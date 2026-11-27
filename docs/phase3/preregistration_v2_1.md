# Phase 3 pre-registration v2.1: amendment of v2 (anchor, tier-3 abandon, informativeness gate)

Author: General Grievous. Mode 1, research code only. Written and hashed BEFORE any code change for v2.1
(hash and UTC time in `docs/phase3/preregistration_v2_1.sha256.txt`). `preregistration.md` (v1) and `preregistration_v2.md` (v2) stay
frozen as history. v2.1 is the LIVE pre-registration. Everything in v2 not changed below stands unchanged (data, holdout, engine, tiers
and availability, support definition, entry, sizing, adds, loss limit, no-support rule, intraday rule, scenarios, decision criteria D1-D4,
PBO, risk reports). No Phase 3 run has happened; the project ledger holds only the Phase 2 replay line.

## 0. Motivation
v2 took the abandon reference from the channel of the LATEST LEG. That conflicts with Daniel's method: he abandoned when price fell
through the channel he was relying on, the deepest/strongest in sight, not the first one. A smoke run on 2024-07..09 (temp ledger,
structure only, no performance read) showed that only 3 of 21 v1c configurations added at all, because a fall through the first channel
ended the campaign before a deeper channel could be used. v2.1 fixes the reference and adds a gate so a scaling-vs-control comparison
with almost no scaling is not read as evidence.

## 1. Changes
1. ANCHOR (replaces v2 C6.3's reference). At entry and after each add, the anchor is the highest-tier support channel (ties: greatest
   strength, then lowest bottom) among ALL available tiers with `tier >= the entry-leg tier`, `bottom < close` and `top >= close x (1 - D)`,
   where close is the signal close. If none exists, the anchor is the leg's own channel (as in v2). The anchor (tier, bottom) is a snapshot.
   Abandon (v2 C6.3): close all if a closed bar of the relevant timeframe, closed after the latest leg's signal, closed below
   `anchor.bottom x (1 - b)`. An add recomputes the anchor by the same rule at the add (falling back to the new leg's channel). The v2 add rule
   is unchanged. D is reused on purpose: D now also sets how deep the anchor may sit, so the D sensitivity (1.5%, 6%) moves both the
   no-support exit and the anchor; this interaction is intentional and is reported, not separated.
2. TIER-3 ABANDON. Under the intraday rule no daily bar closes inside a campaign, so a daily-close check for a weekly anchor could never fire.
   Relevant timeframe by anchor tier: tier 1 -> the 1-minute close; tier 2 -> the last complete 1-hour close; tier 3 -> the last complete
   1-hour close (changed from the 1-day close of v2).
3. INFORMATIVENESS GATE. For every v1c scaling configuration the analysis reports the total number of adds, the number of campaigns and
   the share of campaigns with at least one add. If that share is below 10%, its scaling-vs-control comparison is labelled
   `NOT INFORMATIVE ON SCALING` (no evidence either way about scaling) and it cannot support a claim about scaling. The label is part of
   the decision criteria and of the `analyze` output.
4. CODE FIXES (no change of rules): (a) the PBO group `benchmarks` is the 23 benchmarks only (v1a baseline and v1c excluded); (b) a take-profit
   that fills in the entry bar is a normal campaign with exit reason `tp`, not a rejected entry (decided by a balance change as in v1a);
   (c) the risk report states the loss-limit overshoot explicitly (campaign net P&L share minus -L, for campaigns that exited by loss limit).
5. RUNNER. The runner verifies the v1, v2 and v2.1 hashes and runs under v2.1.

## 2. Trial count (unchanged)
Configurations: 23 (benchmarks) + 2 (v1a baseline) + 21 (v1c) = 46. Ledgered runs: 23 x 6 + 2 x 3 + 21 x 3 = 138 + 6 + 63 = 207.
The grid is the v2 grid, unchanged:
| Block | Definition | Configs |
|---|---|---|
| core | entry {E1T1.0, E1T2.0, E2} x X {0.5%, 1.5%} x L {3%, 5%}, scaling | 12 |
| sensitivity (one at a time around E1T1.0, X0.5%, L5%) | b {0.25%, 1.0%}; D {1.5%, 6%}; tp `ge`; flat 19 | 6 |
| control | no-scaling control for E1T1.0, E1T2.0, E2 at X 0.5%, L 5% | 3 |
| total v1c | | 21 |
Strategy ids are unchanged. v2.1 replaces v2; no v2 run exists, so the DSR's N is the ledger total (expected 207 plus crashes).

## 3. Decision criteria
As v2 section E (D1-D4 at each configuration's primary scenario; labels; PBO; risk reports; scaling-vs-control with a paired bootstrap)
plus the informativeness gate (change 3). A null is acceptable. Macro judgement is not tested.

## 4. Assumptions awaiting Daniel
N1 (rollover/swap day and the intraday cutoffs), N3 (longer history for monthly channels; only 1h, 1d, 1w are used, weekly only from late 2023),
N4 (steepness of "exponential" sizing: multipliers 1, 2, 4), N5 (loss limit 3% or 5% of campaign-start equity). Also unconfirmed: X, b, D,
add thresholds, the 60-minute cooldown, the Binance proxy feed, and the unvalidated SR port.
