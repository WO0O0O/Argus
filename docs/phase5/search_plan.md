# Phase 5 search plan (pre-registration, Tier 2): dip-buy and related entries inside declared conditions

Author: General Grievous, 2026-11-14 (work order 3, item P). Written BEFORE any Phase 5 run. Its sha256 is recorded in `search_plan.sha256.txt`; the run script refuses to start if this file, the configuration list, the cost-profile file or the macro-calendar file changes. Anything here may be ADDED to later, never weakened. No Phase 5 trial exists in the ledger when this plan is hashed.

configs_sha256: 61abf6a2540d0429a80cde109d7ceb24546405f0ea9f56801a8c36483297428a
cost_profiles_sha256: 3fa82ee3fa08e6865e309fbf0dc488cec3eb2f4c99fb7a77ad75a7e360b11dba
macro_history_sha256: 202b3295c82a2d730d7bb29906fb49d0877200fa86817df5642335e5fdbc29e8

**ADDENDUM A (section 14, dated 2026-11-14, after Droideka's Tier 2 review and BEFORE any run) supersedes the original text wherever it conflicts: the search is 126 configurations (not 99), the reserve is 174 (not 201), the first three pin values above replace the first-draft values (configs 43d11217..., cost profiles a906a780..., plan bf4326ca...), and Ctrl-C and `--new-output` behave as section 14 says. The original sections below are kept unchanged.**

(`configs_sha256` is the sha256 of the exact output of `python3 -I scripts/phase5_search.py plan` without its last line. The other two are the sha256 of `config/cost_profiles.json` and `config/macro_history.csv`. The run script recomputes all three and refuses on any difference.)

## 1. Question

Daniel asked for backtests of specific periods under specific conditions in the Dan Strat framework. Does a long-only dip-buy (or a short-horizon bounce), held at most one day on BTC, earn anything after the calibrated costs and after correcting for every trial counted, when it is allowed to trade ONLY inside one of 16 declared mechanical conditions (session, macro-release window, weekday, volatility state, after a large move)? The expected outcome, from Phase 3 and Phase 4 (every ungated dip-buy was Null, regime filters never rescued them), is an honest null. Daniel's news-based judgement is not testable from price data and is not tested.

## 2. Hard scope

- Data: Binance BTCUSDT 1-minute, development months 2018-01 to 2025-09 only, 1,440-row embargo. The sealed 12 months (from 2025-10-01) are never read, unlocked or touched. No strategy metric is computed on them. The macro calendar used ends 2025-09-30.
- Engine: `src.backtester.run()` through `scripts/phase3_run.py execute()` only (imported guards). Split `phase5_search`: a counted trial split, never informational.
- **Trial budget.** This search is exactly **99 configurations**, one cost case each: 99 new ledger trials. Work order 3 allows 300 new trials in total across everything (this search, page-started exploratory runs, any follow-up); the **reserve is therefore 201**. The run script refuses to start if the ledger's trial count minus the 333 trials that existed before work order 3, plus the configurations still to run, would exceed 300.
- Holding time: nothing is held more than one day: the dip buyer has a 24-hour time stop, the bounce a 4-hour hold, and every strategy is wrapped so that anything open for 24 hours is closed.
- Long only. BTC only. Margin settings as in Phase 3 (2.0). No orders, no credentials, nothing in `src/risk`.
- While the search runs it holds the exclusive ledger write lock (page runs are refused). Never run `phase3_run.py --execute` at the same time.

## 3. Costs

One cost case for every configuration: the calibrated-but-**UNVERIFIED** profile `vantage_btc_v1` in `config/cost_profiles.json` (round trip 3.0 bps, long funding 18.2% a year; both measured from Daniel's own 234 BTCUSD trades Jun-Sep 2025, see `docs/COSTS_VANTAGE.md`). It is **primary and only**. The old placeholder (10 bps, 5% funding) is NOT run as a sensitivity: every extra cost case is a counted trial and would double the count. Instead the report adds an **analytic first-order cost stress** at no trial cost: extra round-trip bps (the `vantage_btc_v1_stress` profile, 6 bps, minus 3) times the stored trade notional over equity at entry, summed, shown as percentage points of equity per configuration. It is approximate and is not a result. Any promising result would need a re-run under costs Daniel has confirmed from his account, as a new plan.

Cost-model limits, stated: funding accrues per hour held on every calendar day, whereas Vantage charges a lump sum at the 21:00 UTC rollover on five nights a week; the measured round-trip friction includes slippage but its reference feed is Coinbase; short swap is not observed (irrelevant, long only); weekend spreads can be wider than the average measured.

## 4. Base entries (3), declared before conditions

| Base | Rule | Family id |
|---|---|---|
| Dip buy at resistance | Buy when price is 1% below its 15-minute high; take profit at the nearest resistance of the 1-hour channels; 2% hard stop; 24-hour time stop (Dan Strat style: dip, support, exit at resistance) | `p5dip1sr` |
| Bigger dip, fixed target | Buy when price is 2% below its 15-minute high; fixed +2% target; 2% stop; 24-hour time stop | `p5dip2f2` |
| Hourly bounce | Buy after a fall of 1% or more over 2 hours (hourly closes); hold 4 hours | `p5bounce` |

Why not the SR-hierarchy family (Dan Strat 2.0 / v1c): its built-in intraday rule forbids entries on weekends and after 18:00 UTC, so the session, weekday and evening conditions could never be tested; one run takes about 19 minutes; and Phase 4 found all 24 variants lost money. The dip buyer with a resistance exit is the Dan Strat dip-buy framework in testable form. The dip buyers are run WITHOUT the v1a intraday flat-by-20:00 rule (hold up to 24 hours instead) so that every condition can apply.

## 5. Conditions (16), all mechanical, evaluated at the time an order would fill

A BUY is refused while the condition is closed (sells and closes always pass). Time-based conditions depend only on the fill time and the fixed calendar; state-based ones only on closed bars already seen. Nothing looks ahead; nothing is tuned.

| Id | Definition | Prior and evidence (R7, R8) |
|---|---|---|
| `S_asia` | fill hour 00:00-08:00 UTC | hour effects exist but are unstable (B, Baur et al.) |
| `S_london` | 08:00-12:00 UTC | Dan Strat window, first half |
| `S_overlap` | 12:00-17:00 UTC | Dan Strat window, second half, includes the US data releases |
| `S_evening` | 17:00-22:00 UTC | Daniel's journal shows most profit here (rule violation, small sample) |
| `M_pre` | 3 hours to 30 minutes before an NFP, CPI, PPI or scheduled FOMC release | abnormal volatility before FOMC (blog, C); mixed (B) |
| `M_post` | 30 minutes to 3 hours after a release | price adjusts in 15 to 30 minutes (tentative, B) |
| `M_later` | 3 to 12 hours after a release | signed abnormal returns for about six hours after FOMC (blog, C) |
| `D_mon`, `D_midweek` (Tue-Thu), `D_fri`, `D_weekend` (Sat-Sun) | UTC weekday of the fill | Monday effect varies by period (B, mixed) |
| `V_low`, `V_high` | range of the last 24 complete hours divided by the last close, at or below the 33rd or at or above the 67th percentile of the same statistic over the previous 90 days (strictly past values, needs 500 samples) | volatility-linked effects (C-B) |
| `L_fall4h` | the last closed bar is 3% or more below the close 4 hours earlier | overreaction and reversal at 1, 2 and 4 hours (LMU, B); counter-move not profitable after costs (Caporale and Plastun, B) |
| `L_rise4h` | 3% or more above the close 4 hours earlier | same studies (continuation side) |
| `L_fall24h` | 5% or more below the close 24 hours earlier | overreaction builds over 6 to 24 hours (B) |

Macro release calendar: `config/macro_history.csv` (official BLS and Fed pages, saved by `scripts/build_macro_history.py`): 81 NFP, 81 CPI, 81 PPI and 53 scheduled FOMC decisions, 2019-01-01 to 2025-09-30, with correct winter and summer times. Unscheduled meetings, GDP, retail sales, PCE and speeches are not in it. The calendar has no actual-versus-expected surprise, so the macro windows test TIMING only, never good versus bad news. All three macro windows leave out the 30 minutes either side of the release (the Dan Strat blackout) by construction.

## 6. Configurations (99) and the exposure-matched controls

For each of the 3 base entries: 1 unconditioned control (`@none`), 16 conditional configurations (`@<condition>`) and 16 **exposure-matched random controls** (`@rnd_<condition>`). Total 3 x 33 = 99.

The exposure-matched control uses the SAME entry but gates on a pseudo-random subset of UTC hours (a deterministic hash of the hour), open with probability `p` equal to the share of minutes from 2019-01-01 in which the real condition is open. `p` is measured by the run script from the bars and calendar before any run (it uses no strategy returns), is recorded in the ledger registration event, and a later measurement that differs refuses the run. If a conditional rule is merely "trading less", the matched random gate does as well; the conditional rule only counts if it beats it.

The exact list is generated by `build_specs()` in `scripts/phase5_search.py` and pinned by `configs_sha256`.

## 7. Hypotheses by family (stated before any result)

- `p5dip1sr` and `p5dip2f2`: dip-buying has no unconditional edge here (Phase 3 and 4: Null). It may have one only where the dip is an overreaction: after large falls (`L_fall4h`, `L_fall24h`), in high volatility (`V_high`), and where liquidity is deepest (`S_overlap`, `S_london`); it should do worst in `S_asia`, on `D_weekend`, and after rises (`L_rise4h`, where a dip is continuation of a trend break). The bigger-dip fixed-target version should do better than the 1% version after large falls.
- `p5bounce`: negative autocorrelation at 1, 2 and 4 hours (LMU) says the bounce should work after large moves and in high volatility, and not in low volatility.
- Event windows (`M_*`): no directional prior; the hypothesis is only that behaviour differs from the matched random gate. Pre-event drift and post-event adjustment are reported, not predicted.
- Day of week and session: weak, unstable priors; the expected result is no difference from the matched control.
- Overall: a null is the expected and a fully acceptable result. No hypothesis is added or changed after results.

## 8. Counting and deflation

The ledger gains one `search_plan_p5` registration event (plan hash, configuration hash, rule-code hash, cost-profile hash, calendar hash and the measured open shares, all before the first run) plus 99 run lines. Every one counts. The deflated Sharpe uses the TOTAL ledger trial count at analysis time (333 before this search plus these 99 plus any page runs = at least 432) and the variance of trial Sharpes across this search's 99 configurations. A CRASH is a counted trial with no result and is not retried unless `--retry-crashes` is given and it never reached the ledger. An ORPHAN (in the ledger, missing from the results file) is counted, recorded, never re-run. `--new-output` re-runs all 99 as NEW ledger trials (conservative for the deflation) and is refused anyway if the rule-code hash changed. Crashed, orphaned and never-started configurations are listed in the report.

## 9. Evaluation and decision rules (fixed now; enforced in code in `analyze`)

- **The four gates** are unchanged from `docs/HOW_WE_TEST.md` and the Phase 3 `label_config`: at least 5 of 7 years (2019-2025) positive; deflated Sharpe at least 0.95 at the TOTAL trial count; the 95% bootstrap interval of the mean daily return above zero; and positive mean return in all three, or exactly two, of the bull, bear and range market regimes of the Phase 3 classifier (label CANDIDATE, or CANDIDATE (regime-limited) for two).
- **Leave-one-year-out** minimum mean daily return above zero.
- **Power:** a configuration with fewer than **100 trades** over the development period is flagged UNDERPOWERED and can never be a candidate.
- **Controls (new):** a conditional configuration is a candidate only if, in addition, its daily returns beat BOTH the unconditioned control and its exposure-matched random control: the paired daily difference has a positive mean and a bootstrap 95% interval lower bound above zero against each. Beating the unconditioned control alone is not enough, because a rule that trades less automatically loses less when the base entry loses money.
- The `@none` controls and the `@rnd_` controls are never candidates themselves.
- A CANDIDATE means "needs confirmation under verified costs and a forward test", never "works". If one appears: stop, do not touch the holdout, write a recommendation for Daniel (a pre-registered confirmation plan and a dry-run alert forward test); the unlock is his decision.
- An honest null is reported as such. No second search is started to rescue a null; any further grid is a new pre-registration drawn from the 201-trial reserve.

## 10. How per-period results are reported (no extra trials)

For every configuration: return by calendar year 2019-2025 (all seven shown for the top configurations, all stored in `analysis.json`); first-half versus second-half mean daily return; mean daily return in bull, bear and range markets; leave-one-year-out minimum; trade count; and the comparison with its two controls. Per condition (across the three base entries): how many beat the matched control. Not available from this design, and stated: a split by macro event type (NFP versus CPI versus FOMC), because each macro window pools all four release kinds in one configuration; per-trade profit and loss (the engine's stored trade list has entry, exit and notional only).

## 11. Guards (script `scripts/phase5_search.py run --execute`)

Plan hash; configuration-list hash; cost-profile and calendar file hashes; exactly 99 unique ids; trial-cap check; pin CONFIRMED with matching hash; no holdout unlock line; ledger chain valid and anchor matching; only the 93 development files by name; embargo; results only via `execute()`; crash lines counted; registration pinning: a later start refuses if the ledger holds a `search_plan_p5` event for a DIFFERENT plan, or with a rule-code hash (every source file in `src/backtester`, `src/strategies`, `src/explore`, plus `scripts/phase3_run.py`, `sr_channels.py` and `phase5_search.py`) or open shares that differ; output under `data/phase5/`. Costs reach the engine through a shim on this script's private copy of the Phase 3 module; `src/strategies/registry.py` is untouched, and the placeholder scenarios of Phase 3 and 4 keep their meaning.

## 12. Running it (runtime guidance)

Expected about 1 to 2 hours (99 runs of about 20 to 45 seconds each plus a couple of minutes to measure the open shares); not measured yet for this exact code. Run under `caffeinate -i`: `caffeinate -i python3 -I scripts/phase5_search.py run --execute | tee data/phase5_run.log`. The start banner lists read-only monitor commands (results count against 99, CRASH/ORPHAN lines, the write-lock holder, memory). Ctrl-C stops after the current run; rerunning resumes. Afterwards `python3 -I scripts/phase5_search.py analyze` writes `docs/phase5/results.md` (generated) and `data/phase5/analysis.json`.

## 13. Known limitations

Calibrated costs are measured on one account over 14 weeks and remain UNVERIFIED; the reference price feed for the spread estimate was Coinbase; the engine accrues funding hourly instead of at the rollover; Binance spot is not the Vantage feed; the condition definitions are one reasonable choice among many and were not tuned; macro windows pool event types and carry no surprise information; evidence for every condition is B or weaker and mixed; 16 conditions on 3 entries is still a multiple-testing exercise, which is why the deflation uses the total count; 2018 is warm-up and results are measured from 2019-01-01.

## 14. Addendum A (2026-11-14, Grievous, after Droideka's Tier 2 review, before any run; adds to and supersedes sections above only where stated)

**A1. The real Dan Strat 2.0 is added as a fourth base (finding F4).** Daniel asked for the Dan Strat framework; the generic v1a dip buyer is not it. The three bases of section 4 are renamed honestly: `p5dip1sr` and `p5dip2f2` are **generic dip buyers, Dan-Strat-inspired (not Dan Strat 2.0)**, and `p5bounce` is the hourly bounce (ids unchanged). New base `p5dan2` is the actual `DanStrat2` class (`src/explore/dan_strat2.py`, built on the pre-registered v1c SR-hierarchy engine). It carries its own intraday rules: weekdays only, entries 08:00-17:00 UTC (Friday before 12:00), flat by 20:00 UTC, the macro-blackout proxy, the blow-off rule. Section 4's reasons for leaving it out are answered as follows: the conditions its rules make impossible are not run for it (`S_asia`, `S_evening`, `D_weekend` could never open), the 19-minute run time is accepted, and Phase 4's null (all 24 variants lost money) stands as the prior: **the expected result is a null.**
- **Parameter set, fixed now from the documented rules and NOT from any Phase 4 result:** entry E1 with a 1% drop (the smaller documented dip, and the 1% move in `overview.md` section 3), proximity 0.5% (the lower pre-registered value), abandon buffer 0.5% and reach 3% (the pre-registered v1c defaults), campaign loss limit 5% (the larger pre-registered value, closest to the documented 145 GBP campaign risk on a 2,000 GBP float), no regime gate, session window on (08:00-17:00 UTC), macro proxy on, blow-off on. These are the centre of the Phase 3 v1c grid, which was pre-registered before any v1c result. One set only: no grid.
- **Conditions run for it (13):** `S_london`, `S_overlap`, `M_pre`, `M_post`, `M_later`, `D_mon`, `D_midweek`, `D_fri` (Friday entries before 12:00 only), `V_low`, `V_high`, `L_fall4h`, `L_rise4h`, `L_fall24h`. Each has its conditional configuration and its exposure-matched random control, plus one unconditioned control `p5dan2@none`: 1 + 13 + 13 = **27 configurations**.
- **Exposure match for this base:** because the strategy can only enter in its own window, the random gate's open share `p` is measured as the share of the strategy's entry-eligible minutes (weekday, 08:00-17:00 UTC, Friday before 12:00) in which the condition is open, not of all minutes. It is measured from bars and calendar only, registered in the ledger event as `gate_fractions_dan2`, and a later difference refuses the run. Controls are **matched on hours, not on entries**.
- **Differences from the written spec, stated:** no GBP ladder or invariants (they live in `src/risk` and the alert layer), one campaign take-profit instead of the T1-T4 exits, the macro blackout is a proxy (it over- and under-blocks), leverage setting 4.0 with notional capped at 2.0 x equity as in Phases 3 and 4.
- **Trials:** taken from the 201 reserve. The search is now **126 configurations** (3 x 33 generic + 27). The reserve is therefore **174**. Ledger count after the search: 333 + 126 = **459** (plus any page runs). Expected runtime: **about 10 hours** (27 runs of about 19 minutes is about 8.5 hours, 99 runs of about 30 seconds is about 50 minutes, a few minutes to measure open shares). Run it overnight under `caffeinate -i`.

**A2. Funding recomputed at the exact rollover (finding F1), no extra trials.** Beside every configuration the analysis recomputes funding from the stored trades (entry, exit, notional) with exact 21:00 UTC rollover crossings (an entry or exit exactly at 21:00 is not charged). Rate: 0.070% of notional per charged night (`config/cost_profiles.json`, UNVERIFIED). A night belongs to the weekday of the UTC date of the rollover instant. Saturday and Sunday nights are not charged (observed, 9 trades). **Wednesday assumption:** Wednesday was never observed, so the headline variant charges it once (Mon-Fri, five nights); a **triple-Wednesday variant** (Wednesday three times, the usual FX-style convention) is shown next to it. The report also shows the engine's own hourly accrual and a corrected return (engine return with its hourly funding replaced by the exact charge; additive, approximate, percentage points of equity at entry). **Decided now: session-condition results (`S_*`) are judged on this corrected column.** A session-condition configuration can be a candidate only if its corrected return is above zero under BOTH variants (the worse one is used). This is an extra requirement added to section 9; it weakens nothing.

**A3. Spread limitation (finding F2).** Costs are flat (3.0 bps round trip) while real spreads widen in selloffs and high volatility. Any candidate in `V_high`, `L_fall4h` or `L_fall24h` needs **verified costs and a spread-versus-volatility check before it counts**; the report flags such a candidate.

**A4. Exposure beside the controls (finding F3).** The report lists trades and time in market (overlapping legs merged, 2019-01-01 to the last bar) next to every conditional configuration, its unconditioned control and its matched random control. **The matched control is matched on hours, not on entries**: it has the same share of open hours, not the same number or timing of entries, and a real condition's entries cluster. A descriptive **permutation null** is added from the STORED unconditioned control (no new trials): a conditional configuration active on k days is compared with 1,000 random draws of k active days of its unconditioned control (one-sided p, with the +1 correction; a day-level null, because stored trades carry no per-trade profit and loss). It is shown, not used in the candidate rule.

**A5. Run guards (finding F5).** `--new-output` is refused, and so is a missing results file, whenever any `phase5_search` run is already in the ledger (either would re-run everything as NEW counted trials). The remaining-run count used for the cap check is clamped at zero. This supersedes the `--new-output` sentence in section 8.

**A6. Interrupt behaviour (finding F6).** The first Ctrl-C finishes the current run, records it, then stops; rerunning resumes. A second Ctrl-C aborts at once. The order inside a run is: engine simulation (nearly all of the time), then ONE ledger append, then the results line. An abort during the simulation counts nothing and resume repeats that run; an abort in the few milliseconds between the ledger append and the results line leaves an ORPHAN (counted, listed, never re-run). This supersedes the Ctrl-C sentence in section 12.

**A7. Evidence added to the tests.** Prefix-invariance of `ConditionGated` with `V_high`, a move condition and the random gate (identical decisions on truncated data); a crash-then-resume test; a non-vacuous registry-untouched assertion; tests for A5 and A6.

**A8. Corrections.** The cost-profile file's commission note said 0.03 bps per side for the Raw ECN fee; 3 USD per lot per side at 1 BTC per lot and a price near 115,000 is about **0.26 bps per side** (0.52 round turn, about 18% of the measured friction). The calibrated profile `vantage_btc_v1` (spread-only account, 0 commission measured) is unchanged. Trade counts: the export holds 275 closed trades, **234 of them BTCUSD**; the script comments that said 235 are fixed. The R8 note's "A-" grade (off the A to D scale) is corrected to B. The cost-profile hash is re-pinned in the header.

**A9. Analysis integrity (findings F8 and F9).** `analyze` re-verifies the plan hash and every file it pins, checks the ledger's registration event against the plan and the code hash (refusing on any difference; `--skip-code-check` overrides only the code check and the report says so in bold), and cross-checks every results line against a ledger run line (refusing if one has none). Ledger lines with no results line are listed as ORPHANS. The report states that an underpowered configuration (fewer than 100 trades) is **UNTESTABLE, not "no edge"**.

**A10. Pins.** 126 configurations; reserve 174; configs hash, cost-profile hash and macro-calendar hash in the header; the plan hash is in `search_plan.sha256.txt`. The first-draft pins (plan bf4326ca..., configs 43d11217..., cost profiles a906a780...) are superseded. Section 8's "at least 432" is superseded by at least 459. Every other statement above stands.
