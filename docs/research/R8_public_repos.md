# R8: What public day-trading repositories teach us (concepts only)

Written 2026-11-14 (work order 3, item R). Concepts only: no code was read into this project and none is copied. Repository pages and official docs were read through summaries of their README or documentation pages (strategy source files were NOT read), so a concept listed here is "what the project says it does", not a verified behaviour. Evidence grades use the R7 scale: **A** peer-reviewed with out-of-sample and multiple-testing control, **B** peer-reviewed or working paper (in-sample, one exchange, or unclear costs), **C** practitioner or vendor material, **D** no source found, **E** an engineering idea (it improves the testing process; it makes no return claim).

## 1. Scope and sources

Surveyed: [freqtrade](https://www.freqtrade.io/en/stable/) and its strategy repos ([freqtrade-strategies](https://github.com/freqtrade/freqtrade-strategies), [NostalgiaForInfinity](https://github.com/iterativv/NostalgiaForInfinity)), [Jesse](https://github.com/jesse-ai/jesse), [backtrader](https://www.backtrader.com/home/features/), [vectorbt](https://github.com/polakowo/vectorbt), [hummingbot](https://github.com/hummingbot/hummingbot), [intelligent-trading-bot](https://github.com/asavinov/intelligent-trading-bot). Strategy-repo READMEs say little about logic (the NFI README gives only operating settings: 5-minute timeframe, 6 to 12 open trades, 40 to 80 pairs; the freqtrade-strategies README says its strategies are educational, results "depend heavily on pairs, timeframe and timerange" and "some may only work in specific market conditions"). Not found: any public repository that publishes an independently audited, cost-realistic, out-of-sample BTC intraday result. The freqtrade Edge page returned 404 and is not summarised.

Honest framing: public strategy repos are overwhelmingly C or D evidence for returns. Their value to us is the testing discipline (section 3) and a vocabulary of conditions to test, each of which we grade below by the academic evidence we could find.

## 2. Concept catalogue

"Testable" means our 1-minute engine can run it (long/short market, limit and stop orders, bars with volume, hourly and daily resampling, no order book, no funding data, no news). "Dan Strat fit" means it can be expressed as a long-only dip-buy or related intraday entry, held at most one day, inside the Dan Strat rules (08:00-17:00 UTC window, macro blackout, loss limits, no stop widening).

| Concept | What it is (source) | Evidence | Testable here | Dan Strat fit |
|---|---|---|---|---|
| Bollinger / RSI dip buy with a volume spike | Short-horizon dip entries confirmed by volume; the common freqtrade-community pattern (freqtrade-strategies, NFI as a family; logic not read) | D for crypto (no independent test found) | Yes (engine has volume) | Strong: it is a dip-buy filter |
| Higher-timeframe trend filter on lower-timeframe entries | `@informative` pairs in freqtrade, multi-timeframe in Jesse | B- (R7: trend rules on BTC contested: Hudson and Urquhart null, Deprez and Fromme positive) | Yes (`view.resampled`) | Strong: matches the SR hierarchy and RG1-RG3 |
| Time-decaying ROI exit table | Take-profit target that shrinks as the trade ages (freqtrade `minimal_roi`) | D | Yes | Good: an asymmetric exit that guarantees a one-day cap |
| Trailing and custom stop-loss | Stop that only tightens as price moves in favour (freqtrade, backtrader) | C | Yes | Fits if it only tightens: Dan Strat forbids widening a stop |
| Protections: StoplossGuard, MaxDrawdown, CooldownPeriod, LowProfitPairs | Pause trading after N stop-outs in a window, after a drawdown, or after any exit (freqtrade plugins page; disabled in backtests unless enabled) | E (risk control, no return claim) | Yes (cooldown exists; a stop-out guard is easy) | Strong: it is the daily circuit breaker idea in strategy form |
| Anti-lookahead indexing | Index 0 is "now"; positive indices are future and break (backtrader); Jesse and freqtrade advertise no-look-ahead engines | E | Already built: closed-bar views, next-bar fills, prefix-invariance check | n/a |
| DCA / rebuy / grid ladders | Adding to losers in stages; grid of layered orders (hummingbot DCA and grid executors; NFI "rebuy" style modes, not verified) | D; our Phase 1 found scaling into losers inflates win rate and hides tail risk | Yes (v1c scales) | Partial: the owner's inverted ladder is a bounded version; unhedged martingale is forbidden |
| Triple-barrier exits | Take-profit, stop-loss and a time limit on every position (hummingbot position executor; origin in financial machine-learning literature, not verified here) | E | Yes (TP, SL and a 24-hour cap) | Strong: it is exactly "TP, hard stop, max one day" |
| Opening-range breakout | Trade a break of the first N minutes' range (Zarattini, Barbon and Aziz, [Concretum](https://concretumgroup.com/a-profitable-day-trading-strategy-for-the-u-s-equity-market/)) | B for US equities (a published study; not verified in detail); C for BTC (no independent crypto study found) | Yes, with a "session open" defined (08:00 or 13:30 UTC) | Weak: it is a breakout, not a dip-buy |
| Machine-learning signal with rolling retraining | Features, forward-looking labels, a -1 to +1 "intelligent indicator", periodic retrain with walk-forward splits (intelligent-trading-bot; authors warn good hyperparameters do not guarantee trading performance) | R2: no durable LLM/ML alpha in honest tests (B) | Poorly: no numerical libraries installed; labels use future data by design | Poor: the owner's edge is discretionary macro judgement |
| Market making, cross-exchange and arbitrage | Quoting both sides or exploiting venue price gaps (hummingbot) | n/a | No (needs order book, latency, two venues) | None |
| Vectorised parameter grids and random-signal benchmarks | Test thousands of parameter combinations at once; `from_random_signals` gives a random baseline (vectorbt) | E (but a grid is a multiple-testing machine) | Slow here (pure Python) | n/a |
| Monte Carlo trade shuffling | Shuffle trade order to separate skill from luck (Jesse) | E | Yes, from stored trades | n/a |
| VWAP or anchored-VWAP reversion | Fade deviations from volume-weighted price | D: I found no crypto evidence in the searches run | Yes | Moderate |

## 3. Engineering ideas worth taking

1. **Walk-forward as a first-class split.** The intelligent-trading-bot README describes rolling train/predict walk-forward; vectorbt mentions splitters (cross-validation detail only in its paid tier); freqtrade's hyperopt page says nothing about walk-forward. Our fixed pre-registered grid has no fitting, so walk-forward reduces to "declare the rule, then judge by year and leave-one-year-out", which we already do. It would matter if a parameter were ever fitted.
2. **Look-ahead and recursive-bias checks.** freqtrade's `lookahead-analysis` re-runs each entry/exit signal separately and compares indicator values and trade times with the full run; its stated limits: it checks only signals that trigger, and stacking can distort it. Our equivalent is `prefix_invariance` (truncate the data and require identical decisions). `recursive-analysis` re-computes recursive indicators (EMA, RSI) with different warm-up lengths and reports the variance. **Gap to close:** our regime EMAs and MACD start from the first close and are never tested for start-up sensitivity; a test that recomputes RG2 and RG3 with 100, 200 and 400 days of history would show it.
3. **Protections.** Stop-loss guard, max-drawdown pause, cooldown, low-profit lock, switched on explicitly for backtests (freqtrade disables them by default in backtests, which silently flatters results if forgotten). Adopt: model the stop-out guard in strategy form and report it separately, because the live circuit breaker will exist anyway.
4. **Hyperopt loss design.** freqtrade ships Sharpe, Sortino, Calmar, drawdown and multi-metric losses, and warns that more epochs flatten after roughly 500-1000 and that more than 3 decimals of precision "usually result in overfitted results". Lessons: optimise a risk-adjusted metric, never raw profit; cap parameter precision; penalise low trade counts (its MultiMetric loss does). We do not optimise: we pre-register a capped grid and count every trial. That is stricter than any hyperopt loss.
5. **Monte Carlo on trades** (Jesse): compare the real trade order with shuffled orders to see how much of the result is sequence luck. Possible from stored trade lists once per-trade P&L is stored (work order 3, item A).
6. **Random baseline** (vectorbt `from_random_signals`): a strategy should beat random entries with the same count and holding time. This is the same idea as our exposure-matched control, made explicit.
7. **Hold-out discipline.** Public repos mostly lack a sealed holdout and a trial ledger; the NautilusTrader survey (R5) found the same. Ours is the differentiator; nothing to import.

## 4. Condition evidence that feeds Phase 5

Searches run 2026-11-14 for the conditions the owner asked to test. Grades are for the evidence that the condition matters, not that a dip-buy works inside it.

| Condition | Evidence found | Grade | Source |
|---|---|---|---|
| Macro releases (CPI, jobs, FOMC) | NY Fed staff report: BTC orthogonal to macro news in its early sample except CPI; newer intraday work reports systematic reaction since 2020-2021, prices adjusting in 15 to 30 minutes (attribution tentative); blog evidence of abnormal volatility in the hour before and during FOMC statements and signed abnormal returns for about six hours after | B (mixed, period-dependent) | [NY Fed SR1052](https://www.newyorkfed.org/medialibrary/media/research/staff_reports/sr1052.pdf), [Interdax FOMC post](https://medium.com/interdax/how-do-fomc-announcements-affect-bitcoin-9f975de87cb3) (C) |
| After large moves | LMU Munich intraday study: negative first-order autocorrelation at 1, 2 and 4 hours, stronger reversals after larger moves; Miralles-Quiros and Miralles-Quiros 2022: overreaction after negative shocks building over 6 to 24 hours; Caporale and Plastun 2018: counter-movement strategy not profitable after costs | B (reversal exists, profitability contested) | [LMU](https://epub.ub.uni-muenchen.de/97651/), [CESifo WP 6861 (Caporale, Plastun)](https://econpapers.repec.org/RePEc:ces:ceswps:_6861) |
| Day of week | Monday return effect in some samples; Ma and Tanizaki: the Monday premium follows higher volatility and varies by period; Yaya and Ogbonna: no significant effect in returns; Baur et al.: efficient, lower weekend volume, higher Monday return | B, mixed and unstable | [Ma and Tanizaki 2019](https://econpapers.repec.org/RePEc:eee:riibaf:v:49:y:2019:i:c:p:127-136), [Santiment backtest](https://insights.santiment.net/read/1139) (C) |
| Time of day and session | See R7 (hour effects exist in places but do not persist: Baur et al. 2019); arXiv 2109.12142: strong hour-of-day periodicity in volatility and liquidity | B | R7 |
| Volatility state | Risk-managed crypto momentum improves stability (secondary); the Monday premium is volatility-linked (Ma and Tanizaki) | C-B | R7, above |
| Opening-range breakout on BTC | No independent crypto study found | D | n/a |

## 5. What this means for the design (used by `docs/phase5/search_plan.md`)

- Keep the entry families small and declared; the research supports **testing reversal after large short-horizon moves** (B) and **condition filters** (volatility, macro windows, time of day, weekday: B but unstable), not a new indicator zoo.
- Every conditional test needs a control that has the same entry without the condition, and an **exposure-matched** comparison (same number of days in the market), so "it only trades in uptrends" is not mistaken for edge.
- Overfitting guard from the repos: no optimisation, capped grid, precision capped (round parameters), count every trial.
- Do not test: ORB (no crypto evidence, not a dip-buy), ML signals (poor fit, no libraries), market making, VWAP reversion (no evidence found; leave for a later plan if budget remains).
- Missing data to flag: historical macro dates exist (official BLS and Fed pages, saved by `scripts/build_macro_history.py`), but no point-in-time surprise (actual versus consensus) is available, so event windows test timing only, not "good versus bad news".

## 6. Honest limits of this note

Concepts were taken from README and documentation summaries; no strategy source was read, so "what NFI really does" is unverified. Several searches returned snippets only. Academic claims for 2020-2025 intraday macro reaction rest on one secondary attribution and should be treated as tentative. No source supports a particular dip-buy configuration; the plan therefore tests conditions with controls and expects a null.
