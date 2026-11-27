# R7: Regime-conditioned short-horizon BTC strategies (research note)

Written 2026-11-11 (work order 2, item R). Web research, done before any testing. Search snippets and two fetched pages only; full PDFs were not read unless marked FETCHED. Every claim carries a grade.

Grades: **A** peer-reviewed, out-of-sample and multiple-testing control. **B** peer-reviewed or working paper, in-sample or one exchange or unclear costs. **C** practitioner or vendor material, no verifiable method. **D** claim I could not trace to a source.

## 1. What the evidence says

| Topic | Finding | Grade | Source |
|---|---|---|---|
| Daily trend / moving-average rules | Large-scale test of 75,360 simple rules in 6 classes with data-mining corrections: simple rules beat buy-and-hold out of sample on BTC, mostly risk-adjusted. | A- (abstract only) | [Deprez and Fromme 2024, Int. Rev. Econ. Finance](https://econpapers.repec.org/RePEc:eee:reveco:v:93:y:2024:i:pb:p:858-874) |
| Same topic, opposite result | About 15,000 rules: for BTC no out-of-sample predictability, other coins yes. | A- | [Hudson and Urquhart 2019, Ann. Oper. Res.](https://link.springer.com/article/10.1007/s10479-019-03357-1) |
| Same topic | Of many technical and fundamental signals only a short-term log moving-average ratio and hashrate showed genuine in- and out-of-sample profit. | B | [Kyriakou et al., IJFE](https://www.citedrive.com/en/discovery/cryptocurrencies-and-lucky-factors-the-value-of-technical-and-fundamental-analysis/) |
| Intraday momentum and reversal | Both exist in BTC at intraday horizons (unlike equities); momentum strategies on half-hourly data stayed positive after fees for leveraged traders. | B | [Intraday return predictability in crypto](https://www.researchgate.net/publication/361202793_Intraday_return_predictability_in_the_cryptocurrency_markets_momentum_reversal_or_both) |
| Regime-gated mean reversion | Mean reversion weakens in persistent trends; conditioning entries on higher-timeframe momentum helps. FX, not BTC. | B (weak transfer) | [SSRN 6087107](https://papers.ssrn.com/sol3/papers.cfm?abstract_id=6087107) |
| Warning: filters fail out of sample | A reversal strategy with a regression filter had significant in-sample beta but failed out of sample (MNQ futures). | B | [arXiv 2605.11423](https://arxiv.org/pdf/2605.11423) |
| 15-minute candle effect | Returns concentrate at minutes 0, 15, 30, 45; seven exchanges, 1-minute data to 2021; effect smaller out of sample (Jan-Aug 2022); fees make small accounts unprofitable. FETCHED. | B | [Turn-of-the-candle, PMC10015199](https://pmc.ncbi.nlm.nih.gov/articles/PMC10015199/) |
| Hour-of-day | Strongest 22:00-23:00 UTC, weakest 03:00-04:00 (Gemini hourly, 2015-2022). No out-of-sample test, no costs. FETCHED. | C-B | [Quantpedia summary](https://quantpedia.com/are-there-seasonal-intraday-or-overnight-anomalies-in-bitcoin/) |
| Hour-of-day, contrary | 15M observations, seven exchanges: time-specific anomalies exist but do not persist across time. | B | [Baur et al. 2019, Finance Research Letters](https://econpapers.repec.org/RePEc:eee:finlet:v:31:y:2019:i:c:p:78-92) |
| Volatility and liquidity periodicity | Strong day-of-week and hour-of-day patterns in volatility and liquidity (BTC, ETH). Describes risk, not direction. | B | [arXiv 2109.12142](https://arxiv.org/pdf/2109.12142v2.pdf) |
| Fear and Greed | Sentiment moves with returns contemporaneously (monthly ARDL). Not a contrarian edge. | B | [Corporate Ownership and Control](https://virtusinterpress.org/IMG/pdf/cocv21i2art10.pdf) |
| Fear and Greed filter | Buying only when the index is above 50 underperformed plain weekly buying. | C | [bGeometrics](https://bgeometrics.com/blog/2022-11-dca-fear-greed-bitcoin-strategy) |
| Fear and Greed, funding rate "83% accuracy" and "68% at 72 hours" | Could not trace to Glassnode or Kaiko originals. | D | [TheLedgerMind](https://theledgermind.com/market-sentiment-indicators-crypto/) |
| ADX filter lifts Sharpe 1.2 to 1.8 | Blog claim, no method. | C | blog results from the search |
| Volatility-managed crypto momentum | Volatility controls improve return stability in crypto momentum models (secondary summary). | C-B | search summary, original not read |

## 2. Honest reading

- Nothing found proves a regime-gated 1-day BTC strategy works after costs. The best-supported idea (B-/A-) is trend rules on daily closes, and even that is contested (Hudson/Urquhart null vs Deprez/Fromme positive). Our Phase 3 already tested SMA 50/100/200 and Donchian: INCONCLUSIVE, best deflated Sharpe under 1% at 207 trials.
- The mean-reversion-in-uptrends idea has support only as a design pattern from FX (B, weak transfer).
- Calendar effects (hour, candle turn) are real in places but unstable across time and eaten by costs at small size. Treat as weak prior.
- Sentiment and funding-rate regimes: not enough credible evidence to justify the testing budget. The repo's Fear and Greed file covers only 2025 (109 rows), so it cannot cover 2018-2025 anyway. Funding-rate history is not in the repo. Both are DROPPED for now, recorded here so the omission is visible.
- Expectation set in advance: an honest null is the most likely outcome. Evidence quality is low-to-moderate; no source reports costs at Vantage spreads.

## 3. Mechanical regime shortlist (declared BEFORE testing; max 6)

All use only closed bars known at the decision time (daily rules use the PREVIOUS completed UTC day). Parameters are fixed here and are not tuned.

| ID | Regime rule | Why |
|---|---|---|
| RG1 | Trend up: prior daily close above its 100-day simple average | MA rules 5-100d have the best (still mixed) evidence. |
| RG2 | EMA stack: 20-day EMA above 50-day EMA | The owner's EMA proxy; separate from RG1 timing. |
| RG3 | MACD(12,26,9) on daily closes, histogram above zero | The owner's MACD proxy. |
| RG4 | Calm volatility: 30-day realised volatility below its own trailing 365-day median | Vol regimes: risk-managed crypto momentum (weak evidence); mean reversion likes calm. |
| RG5 | Existing bull/bear/range classifier (`stats.regime_by_day`: 90-day return above +20% bull, below -20% bear, else range), rule "bull or range" | Already used in Phase 3 per-regime reporting, so no new definition. |
| RG6 | Session: entries only 08:00-17:00 UTC (Dan Strat window) | The owner's own rule; hour effects are unstable, so this is a filter, not an alpha claim. |

Excluded: ADX (evidence C, near-duplicate of trend rules), Fear and Greed, funding rate (no data/evidence above).

## 4. Candidate rule families (entry/exit shapes, all flat within 24h)

| ID | Rule | Prior |
|---|---|---|
| EF1 | Dip buy: fall of T% inside a 15-minute window, exit at next resistance or fixed hours (existing v1a shape) | The owner's method; Phase 3 baseline was NULL ungated. |
| EF2 | Hourly RSI(2) oversold, time stop (existing) | Phase 3 NULL ungated. |
| EF3 | Short reversal after a 1% hourly fall (existing) | Phase 3 NULL ungated. |
| EF4 | Intraday momentum: continuation of the first-hours return (new) | Best intraday evidence is for momentum (B). |
| EF5 | Fixed 21:00-23:00 UTC long (new; weakest evidence, included only as a calendar control) | C-B. |

Regime-gated search = {RG1..RG6 and none} x {EF1..EF4} x small fixed exit/parameter grid, capped in the search plan (item P). The "none" regime is the control: a regime only counts if it beats the same entry without it, deflated at the total trial count.

## 5. Decision rules fixed in advance

- Judge on deflated Sharpe at the TOTAL ledger trial count, per-year signs, per-regime split and leave-years-out results. Not on the best raw backtest.
- An honest null is a valid, expected result.
- Costs are placeholders (10 bps round trip) and uncalibrated: any survivor is "needs cost calibration", not "works".
