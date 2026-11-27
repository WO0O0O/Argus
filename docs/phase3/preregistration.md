# Phase 3 stage 1 pre-registration: v1a baseline and benchmark suite

Author: General Grievous. Mode 1, research code only. No live trading, no orders, nothing under `src/risk/`, no credentials.
Written BEFORE any strategy code. Its sha256 and UTC time are recorded in `docs/phase3/preregistration.sha256.txt` before
`src/strategies/` exists. No strategy has been run on real data. Anything in this file may be ADDED to later, but not
weakened; any difference between this file and the code is disclosed in `docs/phase3/phase3_build.md`.

## 0. Purpose and what a result means

Daniel's old method was discretionary: buy sharp overreaction drops after macro news, sell at the next resistance
(TradingView "Support Resistance Channels" by LonesomeTheBlue, defaults pivot 10, width 5%, strength 1, 6 channels,
loopback 290; chart timeframe UNKNOWN). Daniel says price alone is NOT the edge; his edge was macro judgement.
v1a is therefore a deliberately dumb price-only dip-buyer. Its gap to Daniel's real log estimates the value of macro
judgement (that comparison is NOT made in this job). The benchmark suite (section B) gives well-known, easy quantitative
strategies on the same engine, to show what price-only rules earn after costs. A null result (nothing certifies) is an
acceptable and the most likely outcome.

Confirmed by Daniel: the drop is instant, up to 15 minutes; 1% or more is a mild overreaction, 2% or more severe (heavily
event dependent, which price-only cannot capture).
UNKNOWN, still to be answered by Daniel (every use below is marked ASSUMPTION): number of adds and sizing; give-up rule;
Vantage spreads, swap and margin.

## 1. Data, holdout and engine

- Data: Binance spot BTCUSDT 1-minute, `data/raw/binance/BTCUSDT_1m_YYYY-MM.csv`. Not the Vantage feed (about 2.5 bps below
  Coinbase on average; see `docs/phase2/data_notes.md`). ASSUMPTION: usable as a proxy for the shape of BTC price action.
- Development view: months 2018-01 to 2025-09 ONLY. The runner never opens a file for 2025-10 or later. The holdout
  (`docs/phase2/holdout.json`, `binance_btcusdt_1m_last12m_v1`, start 2025-10-01T00:00:00Z) is never unlocked, never loaded.
  Daniel has accepted the holdout; the pin file still says PROPOSED (not edited here; `docs/phase2/` is out of scope).
- Embargo: the last 1,440 loaded rows (24 hours, the longest time stop) are dropped from the development view. The search
  region therefore ends about 2025-09-29T00:00:00Z (exact end timestamp recorded by the runner); the last full evaluated day
  is about 2025-09-28.
- The runner does NOT build a `Dataset` (a `Dataset` needs at least one holdout row in memory, and the safest guard is to
  never read those files). It slices the loaded development bars directly and asserts every timestamp is below the pin start.
- Engine: `src.backtester.run()` only (ledgered). `simulate()` is never called by strategy or runner code. Strategies see only
  `HistoryView` and `Context`; higher timeframes only through `view.resampled()` (complete bars only).
- Engine constants for every run: initial balance 10,000 USD, leverage 2, stop-out 50%, contract size 1, tick 0.01,
  limit_through_ticks 1, touch_fill_fraction 0.0, close_at_end True, cost_scale 1.0, hedging mode (each fill its own
  position) except family `voltarget` which uses netting (it must reduce a position partially).
- The BTCUSDT price range (about 3,000 to 120,000) makes a constant price-unit spread meaningless, so a round-trip cost of X bps
  is applied as a proportional commission of X/2 bps per side (`commission_rate`), with `CostModel.spread = 0.0`,
  `stop_slippage = gap_slippage = 0`. Gaps through a stop still fill at the open (engine rule). This is a modelling choice,
  disclosed again in the build note.

## A. v1a specification (baseline dumb dip-buyer, long only)

Trigger (evaluated on every closed 1-minute bar):
- `H15` = the maximum HIGH over the 15 most recent one-minute bars, defined by time: bars whose open time is within the last
  15 minutes of the latest closed bar, the latest bar included (a data hole shortens the window; it never reaches back further).
- `drop = (H15 - close) / H15` using the latest closed bar's close. Condition `C` is `drop >= T`, with
  `T` in {1.0%, 2.0%}.
- A signal fires only on the RISING EDGE of `C` (C true now, false on the previous closed bar).
- A signal is acted on only if: no position, no pending order, the cooldown is over, and the session rule passes.
- Session variants: `all` hours, or `0817` = the entry bar's open time (ctx.now) is in [08:00, 17:00) UTC. The session
  restricts ENTRIES only; exits are never session-gated. (ASSUMPTION: this mirrors the Dan Strat 2.0 window; Daniel's old
  method had no stated session.)
- Entry: market buy filled at the open of the next bar (engine rule). Reference price `R` = the signal bar's close
  (the fill price is not known at signal time). Levels below are anchored on `R`.

Exits (a position leaves at the first of): take-profit, hard stop, time stop.
- Take-profit, three variants:
  1. `sr1h`: the next SR resistance channel ABOVE `R`: among the channels from the LonesomeTheBlue port
     (`scripts/sr_channels.py`, used by import, unmodified) computed on COMPLETE 1-HOUR bars up to the signal, take the channel
     whose lower edge is the smallest value that is at least `R * 1.001`; the take-profit is that lower edge (conservative: first
     touch of the channel). If no such channel exists (or channels are not valid yet), NO trade is taken and the skipped signal
     is counted. The 1-hour choice is an ASSUMPTION: Daniel's chart timeframe is UNKNOWN. The port is UNVALIDATED against
     TradingView (`docs/old_method/old_method_analysis_2025.md`). The channel state uses the last 800 complete 1h bars
     (a windowed recomputation; a test compares it with the full-history state).
  2. `fix1`: take-profit at `R * 1.01`.
  3. `fix2`: take-profit at `R * 1.02`.
- Hard stop: `R * (1 - S)` with `S` in {2%, 3%}. Stop and take-profit are engine-attached SL/TP orders (engine rule: if both are
  reachable in one bar the stop wins).
- Time stop: 24 hours after the entry bar's open (ASSUMPTION: the give-up rule is unknown; this is a placeholder).
  Implemented as a market close submitted at the first bar close on or after that time (fills at the next open).
- Cooldown after a stop-out: 60 minutes (ASSUMPTION). A stop is inferred when a position disappears without the strategy having
  closed it and the latest bar's low is at or below the stop level.

Sizing (ASSUMPTION; Daniel has not given number of adds or sizing):
- Base: one position at a time, no averaging down, notional = 1.0 x current equity at the signal (ctx.equity / R).
- Ladder variant (ASSUMPTION, additional trials): the campaign has up to 3 equal legs; a further leg is bought at the next open
  when the latest close is at least 1% below the PRIOR leg's fill price (max 2 adds); each leg is equity/3 / R_signal at its
  signal (equity taken at the FIRST signal for all legs), so the whole ladder is at most 1.0 x equity. All legs share the first
  leg's stop and take-profit. The time stop and cooldown apply to the campaign (all legs close together). Ladder runs use
  stop 3% only (with a 2% stop the second add would sit on the stop), session `all`.

v1a trial grid (exact):
| Block | Definition | Trials |
|---|---|---|
| base | T {1.0%, 2.0%} x exit {sr1h, fix1, fix2} x stop {2%, 3%} x session {all, 0817} | 24 |
| ladder (ASSUMPTION) | T {1.0%, 2.0%} x exit {sr1h, fix1, fix2} x stop 3% x session all x ladder | 6 |
| sr15 sensitivity | T {1.0%, 2.0%} x exit sr15 (same rule on COMPLETE 15-minute bars) x stop {2%, 3%} x session all | 4 |
| total v1a | | 34 |

Strategy ids: `v1a@T{1.0|2.0}_{sr1h|sr15|fix1|fix2}_sl{2|3}_{all|0817}[_ladder]`.

## B. Benchmark suite (long-only or flat, single BTCUSDT series, closed resampled bars only)

All entries are market orders filled at the next open after a bar closes; notional = 1.0 x equity at entry, not rebalanced
(except `voltarget`). Decision points are the moments a daily (1440-minute) or hourly (60-minute) UTC bucket completes.
Where an exit rule says "time stop H hours", the position closes at the decision point whose time is at least the entry fill time + H hours.

| # | Family id | Rule | Grid | Trials |
|---|---|---|---|---|
| 1 | `buyhold` | Buy at the first bar, hold to the end of the development view. | none | 1 |
| 2 | `sma` | Daily bars. Long while the latest complete daily close > SMA of the last N daily closes (that close included); flat otherwise. | N {50, 100, 200} | 3 |
| 3 | `donchian` | Daily bars. Enter when a daily close exceeds the highest HIGH of the previous N complete daily bars; exit when a daily close is below the lowest LOW of the previous M complete daily bars. | (N,M) {(20,10), (55,20)} | 2 |
| 4 | `voltarget` | Daily bars (netting). realised vol = sample stdev of the last 30 daily simple close-to-close returns x sqrt(365); target weight = min(1, target / realised vol), flat if fewer than 31 daily closes. At each daily decision point rebalance to weight x equity / close if the notional change exceeds 10% of equity (and always go flat when the weight is 0). | target vol {30%, 50%} | 2 |
| 5 | `rsi2` | Hourly bars. RSI(2), Wilder smoothing, over the last 60 hourly closes. Enter when RSI < E; exit when RSI > 60 or time stop. | E {5, 10} x time stop {24h, 72h} | 4 |
| 6 | `bollinger` | Hourly bars. Bands = SMA(20) of closes +/- 2 population stdev. Enter when the close is below the lower band; exit when the close is at or above the SMA(20) (the mean) or time stop. | time stop {24h, 72h} | 2 |
| 7 | `reversal` | Hourly bars (academic short-term reversal, De Nicola 2021 style, simplified to a rule). Enter when the return over the last L hourly closes (close / close L bars ago - 1) <= -1%; hold exactly H hours then close. One position at a time. | L {1, 2, 4} x H {1, 2, 4} | 9 |
| | | | total | 23 |

Strategy ids: `buyhold@base`, `sma@N{50|100|200}`, `donchian@N{20|55}_M{10|20}`, `voltarget@vol{30|50}`,
`rsi2@E{5|10}_ts{24|72}`, `bollinger@ts{24|72}`, `reversal@L{1|2|4}_H{1|2|4}`.

## C. Protocol

Trial count (exact): 34 (v1a) + 23 (benchmarks) = 57 configurations. Each is run under 6 cost scenarios (below), each run is
one ledger line, so the ledger gains 342 non-informational `run` lines. Crashed runs are logged by the runner as `run` lines
with `crashed: true` and are also counted. The ledger's own `distinct_trials()` counts one per distinct config including cost
parameters (342); the number of distinct (strategy id, params) pairs is 57.

Cost scenarios (PLACEHOLDERS, UNCALIBRATED; no broker fill data exists; the 11% funding is UNVERIFIED). One-at-a-time design
around the primary scenario (full 3 x 4 factorial is not run, to limit compute; pre-registered here):
| Label | Round-trip cost | Funding on notional while held |
|---|---|---|
| S10F5 (PRIMARY) | 10 bps | 5% / year |
| S5F5 | 5 bps | 5% / year |
| S20F5 | 20 bps | 5% / year |
| S10F0 | 10 bps | 0% |
| S10F11 | 10 bps | 11% / year |
| S10F20 | 10 bps | 20% / year |
Funding per hour = annual / 8760, charged on notional while held (engine `funding_long_per_hour`). All results are net of costs.

Periods and folds:
- Development period: 2018-01-01 to the end of the search region (about 2025-09-28 after the 24-hour embargo).
- One continuous engine run per configuration and scenario. 2018 is the warm-up and the training-only fold.
- Yearly expanding-window walk-forward folds, test years 2019, 2020, 2021, 2022, 2023, 2024, 2025 (7 evaluated folds; fold k tests
  calendar year k, training = all data before 1 January of k). The 2025 fold is partial (1 January to about 28 September) and is
  counted as one fully evaluated fold. Fold boundaries are UTC calendar-year boundaries.
- NO parameter selection is done, so no parameter is chosen on training data. Every configuration of every grid is evaluated on
  every fold and reported; the fold return of a configuration is its compounded daily return over that calendar year taken from
  the single continuous run (positions open across 31 December are carried). Multiple-testing is handled by deflation with the full
  trial count, not by selection.
- Evaluation period for all statistics: 2019-01-01 to the end of the search region. Daily returns = change in the equity recorded at
  the last bar of each UTC day.

Regime split: by BTC trailing 90-day return known at the start of each UTC day, `close(d-1) / close(d-91) - 1` using daily last-bar
closes: bull > +20%, bear < -20%, else range; and by calendar year. Reported: mean daily return and day count per regime.

Leverage-neutral accounting: returns on equity with notional 1.0 x equity at entry (leverage 2 is only the margin setting, used to
avoid margin rejections). Reported: net return, annualised Sharpe (sqrt 365 on daily returns), max drawdown (daily equity), exposure
time (share of the evaluation period with a position open), average gross exposure (notional / equity), trade count.

## D. Decision criteria (fixed before any result)

Per configuration, at the PRIMARY scenario S10F5, evaluation period 2019 onward:
1. Folds: out-of-fold (calendar-year) return > 0 in at least 5 of the 7 yearly folds.
2. Deflated Sharpe ratio (Bailey and Lopez de Prado 2014) >= 0.95. Daily Sharpe `SR`, `T` = number of daily observations, skew
   `g3` and (non-excess) kurtosis `g4` of the strategy's daily returns. `SR0 = sqrt(V) * ((1-g) * Phi^-1(1 - 1/N) + g * Phi^-1(1 - 1/(N e)))`
   with `g` = 0.5772156649, `V` = sample variance (ddof 1) of the daily Sharpe ratios of all 57 primary-scenario configurations,
   and `N` = the ledger's TOTAL trial count = `Ledger.trial_count()` at analysis time (informational lines excluded; expected 342
   plus logged crashes). `DSR = Phi( (SR - SR0) * sqrt(T-1) / sqrt(1 - g3*SR + (g4-1)/4 * SR^2) )`. Reported also with N = 57 as a
   sensitivity (not the gate), and PSR(0).
3. Stationary bootstrap (Politis and Romano), mean block length 10 days, 2,000 resamples, seed 20261015, percentile 95% interval for
   the mean daily return: lower bound > 0.
4. Regime: mean daily return > 0 in bull, range AND bear sub-samples -> passes. Positive in exactly two regimes -> passes only as a
   "regime-limited" candidate and the report must name the regimes. Positive in one or none -> fails (relies on a single regime).
   A regime with fewer than 30 days cannot be assessed and counts as failing.
Labels:
- CANDIDATE: passes 1 to 4 (including the regime-limited form, labelled as such). A candidate is a hypothesis for the holdout, not a
  proven edge.
- NULL: not a candidate and (mean daily net return <= 0 or at most 3 of 7 folds positive).
- INCONCLUSIVE: everything else (positive point estimate, fails at least one gate; the sample cannot separate it from luck).
- Family-level: if no configuration in a family is a CANDIDATE, the family is reported NULL/INCONCLUSIVE by its best-ranked members
  (no selection claim). A null across the suite is an acceptable outcome and will be reported as such.
Also reported for every configuration (no gate): return, Sharpe and drawdown versus buy-and-hold (`buyhold@base` at the same
scenario) and versus EXPOSURE-MATCHED buy-and-hold (daily returns of buy-and-hold x the configuration's average gross exposure;
paired stationary-bootstrap interval of the daily-return difference, same settings); the scenario sensitivity (S5F5, S20F5, S10F0,
S10F11, S10F20); results by calendar year.

PBO: combinatorially symmetric cross-validation (Bailey, Borwein, Lopez de Prado, Zhu 2017), implemented in stdlib. The daily returns
of the evaluation period are cut into S = 16 contiguous equal blocks (leading remainder days dropped), ALL C(16,8) = 12,870 splits are
enumerated (not sampled); the in-sample metric is daily Sharpe; PBO = share of splits where the in-sample best configuration ranks
at or below the out-of-sample median (logit <= 0). Primary scenario. Computed for the groups: `v1a` (34), `reversal` (9),
`rsi2` (4), all benchmarks pooled (23), all 57. Families with fewer than 4 configurations (sma 3, donchian 2, voltarget 2,
bollinger 2, buyhold 1) are not meaningful for PBO and are not computed. PBO is informational, not a gate.

## E. Phase 3b design paragraph (NOT to be run now)

An agent-driven strategy search could be added once stage 1 has reported. The agent would have NO free code execution: it may call
only typed registry tools (for example `list_strategy_families`, `propose_config(family, params)` validated against a schema and a
bounded parameter range, `evaluate(config_id, cost_scenario)` which wraps `run()` on the development view, `read_summary`). Every
`evaluate` call appends exactly one ledger line before returning (crashes logged too), the deflated Sharpe and PBO are recomputed
from the live ledger count after every call and returned to the agent with the result, and a hard budget on total evaluations is
fixed in advance. The holdout is never visible to the search process: the data loader that the tools use cannot open holdout files,
the Dataset lock stays shut, and a single unlock happens only after the search is frozen, by a separate human-approved step with the
configuration list pinned and hashed. The agent proposes; the registry validates; code computes; Droideka audits the ledger. This
paragraph is a design intention only; nothing here is built or authorised.

## F. Questions this job cannot answer (for Daniel)

Number of adds and sizing in the old method; the give-up rule; Vantage spread, swap and margin; the chart timeframe for the SR
channels; whether the session filter applied to the old method; whether the old trades used a hard stop.
