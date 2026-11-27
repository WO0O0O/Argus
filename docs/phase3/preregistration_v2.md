# Phase 3 pre-registration v2: SR-hierarchy family (v1c), trimmed v1a baseline, benchmark suite

Author: General Grievous. Mode 1, research code only. No live trading, no orders, nothing under `src/risk/`, no credentials.
Written BEFORE any v1c code. Its sha256 and UTC time are recorded in `docs/phase3/preregistration_v2.sha256.txt` before
`src/strategies/v1c.py` exists. No Phase 3 result has been computed on real data (the project ledger holds only the Phase 2
replay line, which is informational). Anything here may be ADDED to later, never weakened; every difference between this file
and the code is disclosed in `docs/phase3/phase3_build.md`.

## 0. What this supersedes and why

`docs/phase3/preregistration.md` (v1, sha256 38f2c3b2...445a, 57 configurations, 342 runs) stays on disk, frozen, as history.
It modelled only a simple price-only dip-buyer. Daniel has since described his real method (docs/OPEN_QUESTIONS.md, A1-A4, B1):
a HIERARCHY of support/resistance channels across chart timeframes. He kept adding while price fell until a strong channel
appeared and put his largest size there; the longer the chart timeframe showing the channel the more confident; sometimes he
entered already at a strong channel. Exits: take profit at the next resistance; abandon when price falls through the channel;
give up when no support is visible or reachable; a loss limit. He never held overnight. Because no v1 run exists, replacing the
pre-registration is legitimate. FOR TRIAL COUNTING v2 ALONE COUNTS: v1 contributed no trial. The DSR uses the ledger's total
trial count, which is the v2 count (section D) plus any logged crashes.

A null result (nothing certifies) is acceptable and the most likely outcome. Daniel's macro judgement ("if the macro was backing
it up") is NOT codable and is NOT tested here; it stays a forward test through the alert flow. The old method's edge, if any,
may live in exactly the part this study excludes.

## 1. Data, holdout, engine (unchanged from v1 section 1, restated in short)

Binance spot BTCUSDT 1-minute, development months 2018-01 to 2025-09 only (93 files chosen by file name; the holdout from
2025-10-01 is never opened or unlocked); the last 1,440 rows are dropped as an embargo; engine `src.backtester.run()` only;
strategies see only `HistoryView` and `Context`; higher timeframes only from complete bars via `view.resampled()`.
Engine constants: initial balance 10,000 USD, stop-out 50%, contract size 1, tick 0.01, limit_through_ticks 1,
touch_fill_fraction 0, close_at_end True, hedging mode (each fill its own position) except `voltarget` (netting).
Margin leverage setting (a margin setting only, NOT a sizing choice): 2 for benchmarks and the v1a baseline, 4 for v1c
(its notional cap is 2.0 x equity, which would otherwise consume all margin). Costs are a proportional commission of X/2 bps per
side with `spread = 0`, no slippage; a gap through a stop fills at the open (engine rule).

## A. Benchmark suite (23 configurations, UNCHANGED from v1 section B)

Definitions, parameters and strategy ids are exactly those of v1 section B (buyhold 1, sma 3, donchian 2, voltarget 2, rsi2 4,
bollinger 2, reversal 9 = 23). They hold positions overnight, so all six v1 cost scenarios apply to them (section D).

## B. v1a baseline "dumb dip-buyer" (trimmed, intraday-flat): 2 configurations

Rules exactly as v1 section A (H15 window by time, rising edge, drop `>= T`, entry at next open at reference R = signal close,
SR-1h take-profit = lower edge of the nearest 1h resistance channel at or above R x 1.001, no trade if none, hard stop, 24 h time
stop [moot], 60-minute cooldown after a stop-out, notional 1.0 x equity, no ladder, session `all`), PLUS the intraday rule (section C7).
Grid: `T` in {1.0%, 2.0%} x exit `sr1h` x stop 2% = 2 configurations. Ids: `v1a@T1.0_sr1h_sl2_all_intraday`,
`v1a@T2.0_sr1h_sl2_all_intraday`. Purpose: the dumb baseline; v1c is judged against it and against its own no-scaling control.
The 34 v1 v1a configurations are NOT run.

## C. v1c: multi-timeframe SR hierarchy (21 configurations)

### C1. Tiers and channel availability
SR channels come from the unmodified port `scripts/sr_channels.py` (UNVALIDATED against TradingView; defaults pivot 10, width 5%,
strength minimum 1, 6 channels, loopback 290; the last 800 complete bars of the timeframe are used, as in v1). Channels use COMPLETE
bars only. Tiers: 1 = 1-hour bars, 2 = 1-day bars (UTC), 3 = 1-week bars (Monday 00:00 UTC aligned, built from 7 complete daily
bars; a week with a missing day is dropped). The indicator needs 300 bars plus a pivot event at or after the 300th, so a tier is
UNAVAILABLE before then and is NOT forward-filled or substituted: its channel list is empty and it takes no part in tiering.
Expected availability in the 2018-01-01 start data: tier 1 from about 2018-01-14; tier 2 from about 2018-10-28 (300 days) plus the
next pivot event; tier 3 only from about 2023-10-30 (300 weeks) plus the next pivot event, i.e. the weekly tier exists for only
the last ~1.9 years of the 7.7-year sample. The runner records the first availability time of each tier (strategy stats).
1-month, 3-month, 1-year and 5-year channels cannot be computed (see N3) and are not used.

### C2. Support and tier
For price p (the latest closed 1-minute close) and proximity X: a channel with `bottom <= p <= top x (1 + X)` is a support
channel (price inside it, or above its top by at most X; a channel whose bottom is above p, i.e. price has fallen through, is not
support). The ENTRY TIER is the highest available tier having a support channel; the reference channel is the one with the
greatest strength in that tier (ties: higher bottom).

### C3. Entry (flat, no pending order, cooldown over, intraday rule C7 allows)
A signal is the RISING EDGE of a condition evaluated on each closed 1-minute bar.
- E1 (overreaction at a channel): `drop >= T` (v1a definition, T in {1%, 2%}) AND a support channel exists (tier >= 1).
- E2 (channel proximity only): a support channel exists.
Market buy at the next open. Reference price R = signal close. Take-profit (campaign-wide, fixed at the signal) = the lowest lower
edge >= R x 1.001 among resistance candidates; `tp_rule` `any`: channels of all available tiers (PRIMARY); `ge_tier`: only tiers >= the
entry tier. No candidate: no trade, counted. Cooldown 60 minutes after an exit by loss limit, abandon or no-support (ASSUMPTION).

### C4. Sizing (ASSUMPTION N4) and leverage cap
E0 = equity at the campaign's first signal. Unit = 0.25 x E0. A leg's notional = unit x m(tier), m = {tier 1: 1, tier 2: 2, tier 3: 4},
i.e. 0.25, 0.5 or 1.0 x E0. Leverage cap: total notional (sum of qty x latest close) after a leg must not exceed 2.0 x CURRENT equity;
a leg is clipped to the headroom, skipped (counted) if headroom <= 0. No stop is attached to any leg (see C6); all legs carry the campaign TP.
NO-SCALING CONTROL (`ctl`): the same entry, exits and limits, one leg of fixed notional 0.5 x E0 (the tier-2 multiplier), no adds.

### C5. Adds (scaling configurations only)
Up to 3 adds. On a closed bar, with no pending order, an add is bought at the next open when ALL hold: the intraday entry rule allows;
close <= (price of the latest leg) x 0.998; close < TP; a support channel S* exists at the close; and S* is deeper or stronger than
the channel of the latest leg: `S*.bottom < latest.bottom x 0.999` OR `S*.tier > latest.tier`. Leg size by the tier of S* (C4).
The channel of the latest leg (tier and bottom, snapshot at its signal) becomes the abandon reference.

### C6. Exits (checked on each closed bar in this priority; a close order fills at the next open)
1. Intraday flat (C7).
2. Campaign loss limit L in {3%, 5%} of E0: close all if the sum over open legs of qty x (entry price - the bar's LOW) >= L x E0
   (intrabar-worst mark; the fill at the next open can overshoot the limit; the overshoot is reported).
3. Abandon: close all if a closed bar of the relevant timeframe closed after the latest leg's signal and its close < reference bottom x (1 - b).
   Relevant timeframe by reference tier: tier 1 -> the 1-minute close; tier 2 -> the 1-hour close; tier 3 -> the 1-day close. Buffer b.
4. No reachable support (only while the campaign is under water, i.e. close < the quantity-weighted average entry): close all if no channel of any
   available tier has `bottom <= close` and `top >= close x (1 - D)`. D is the reach distance.
5. Take-profit: engine-attached TP at the campaign TP.
There is no attached stop; the loss limit and abandon rules are the stops.

### C7. Intraday rule (ASSUMPTION B1/N1; applies to the v1a baseline too)
Using ctx.now (the time the next order would fill): no entry or add at or after 18:00 UTC; no entry or add on Saturday or Sunday
(reading "nothing over the weekend" literally); on Friday none at or after 12:00 UTC; all positions are closed with an order submitted at the
first bar close with ctx.now >= flat time (default 20:00 UTC, so a position open at 19:59 is closed at the 20:00 open), or earlier if the
UTC date has changed since entry (data hole). Sensitivity: flat 19:00. Nothing is held overnight or over a weekend.

### C8. Grid (exact; strategy ids `v1c@E{1|2}[T{1.0|2.0}]_X{x}_B{b}_D{d}_L{l}_tp{any|ge}_f{20|19}[_ctl]`)
Defaults: b 0.5%, D 3%, tp `any`, flat 20.
| Block | Definition | Configs |
|---|---|---|
| core | entry {E1T1.0, E1T2.0, E2} x X {0.5%, 1.5%} x L {3%, 5%}, scaling | 12 |
| sensitivity (one at a time around E1T1.0, X0.5%, L5%) | b {0.25%, 1.0%}; D {1.5%, 6%}; tp `ge`; flat 19 | 6 |
| control | no-scaling control for E1T1.0, E1T2.0, E2 at X 0.5%, L 5% | 3 |
| total v1c | | 21 |

## D. Trial count and cost scenarios

Configurations: 23 (benchmarks) + 2 (v1a baseline) + 21 (v1c) = 46. Cost scenarios are PLACEHOLDERS (no broker fill data; the 11% funding is
UNVERIFIED): benchmarks (overnight holders): the six v1 scenarios S10F5 (PRIMARY), S5F5, S20F5, S10F0, S10F11, S10F20 (round-trip bps, annual
funding). v1a baseline and v1c are intraday-flat, so funding is irrelevant and set to 0: three spread scenarios S5F0, S10F0 (PRIMARY), S20F0.
Ledgered runs: 23 x 6 + 2 x 3 + 21 x 3 = 138 + 6 + 63 = 207. Crashed runs are logged as counted `run` lines. The DSR's N is the ledger's
TOTAL trial count at analysis (informational lines excluded): expected 207 plus crashes.

## E. Protocol and decision criteria

Periods, yearly expanding-window folds (test years 2019 to 2025, 7 folds), NO parameter selection, evaluation from 2019-01-01, regime split,
daily-return accounting: exactly as v1 section C. Decision criteria D1-D4 exactly as v1 section D, at each configuration's PRIMARY scenario
(S10F5 benchmarks, S10F0 intraday): (1) at least 5 of 7 yearly folds positive; (2) deflated Sharpe >= 0.95 with N = the ledger's TOTAL trial count
and V = the sample variance of the daily Sharpe ratios of all 46 primary-scenario configurations (also reported with N = 46 and PSR(0));
(3) stationary-bootstrap 95% interval for the mean daily return above 0 (block 10, 2,000 resamples, seed 20261015); (4) regime consistency
(positive in bull, range and bear; exactly two = "regime-limited" candidate; fewer fails; a regime under 30 days fails). Labels CANDIDATE / NULL /
INCONCLUSIVE as in v1. PBO (CSCV, S = 16, informational) for groups with at least 4 configs: v1c (21), reversal (9), rsi2 (4), benchmarks (23), all (46).
Also reported (no gate): versus buy-and-hold and exposure-matched buy-and-hold; scenario sensitivity; results by year.
Risk reports for every v1c configuration (campaign records kept by the strategy): campaigns, max adverse excursion per campaign (worst intrabar loss as a
share of E0), worst campaign (net P&L share of E0), worst day (daily return), peak leverage (notional / equity), number of campaigns that hit the loss
limit, and exits by reason. SCALING VS CONTROL: for each of the three matched pairs, the difference of daily returns (scaling minus control) with a
paired bootstrap interval, plus the total return and max-drawdown difference. A family-level null is acceptable and will be reported as such.
Exposure and drawdown notes are those of the v1 analysis (approximate exposure; drawdown on daily closes).

## F. Assumptions awaiting Daniel
- N1: rollover time and the triple-swap day (here: no entry after 18:00 UTC, flat 20:00 with a 19:00 sensitivity, nothing Friday after 12:00, no weekend entries).
- N3: longer history for monthly (and longer) channels (here only 1h, 1d, 1w; weekly exists only from late 2023).
- N4: how steep "exponential" sizing is (here multipliers 1, 2, 4; unit 0.25 x equity; control 0.5 x equity).
- N5: the loss limit (here 3% or 5% of campaign-start equity).
- Also unconfirmed: the chart feed (Binance proxy), proximity X, abandon buffer b, reach distance D, the add thresholds (0.2% below the latest leg, 0.1% deeper),
  the 60-minute cooldown, and that Vantage costs resemble the placeholders. The port is unvalidated. Macro backing is not modelled.
