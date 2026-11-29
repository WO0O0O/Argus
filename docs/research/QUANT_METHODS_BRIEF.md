# Quant Methods Brief for the BTC Cockpit

Date: 2026-11-28. Scope: research only. No code, no trading advice.

## How to read this

- Every claim has a URL. "Weak" means blog, vendor, news or one small sample.
- Search tools gave summaries. I did not read most papers in full. Check numbers in the source before you build on them.
- Items marked (own judgment) are engineering opinion with no source.
- Big caveat. The past bench tested 459 simple configs and nothing survived deflated Sharpe. Most ideas below will also fail. The value is often in risk control and context, not in new entry signals.

## 1. Regime detection

**What the evidence says**

- Markov-switching models fit BTC returns. Chappell compares 2 to 7 regime models and finds volatility clustering, jumps and asymmetric transitions ([MPRA 90682](https://mpra.ub.uni-muenchen.de/90682/1/MPRA_paper_90682.pdf)).
- Koki et al. find a 4-state Bayesian HMM forecasts best for BTC, ETH and XRP. BTC states read as bear, bull and calm ([arXiv 2011.03741](https://arxiv.org/pdf/2011.03741.pdf)). This is a forecasting result, not a trading result.
- A Malta thesis reports 4-state hidden semi-Markov models beat buy-and-hold on BTC ([UM thesis](https://www.um.edu.mt/library/oar/bitstream/123456789/98539/1/Analysis%20and%20comparison%20of%20Bitcoin%20and%20S%20and%20P%20500%20market%20features%20using%20HMMs%20and%20HSMMs.pdf)). Weak: a student thesis, probably daily data, costs unclear.
- A 2026 preprint applies Markov and HMM Viterbi states to BTC ([Preprints.org](https://www.preprints.org/manuscript/202603.0831)). Weak: not peer reviewed.

**Can it run in pure Python? Yes.** (own judgment)

- A discrete Markov chain is just counting. Label each bar or 15-minute block with a state. Count transitions. Divide rows by totals. No libraries needed.
- A 2 to 4 state Gaussian HMM on one feature (log return or realised volatility) is a few dozen lines. Use the forward algorithm and Baum-Welch in log space with `math.log` and `math.exp`. Use the Viterbi algorithm for the state path.
- Speed is fine for a few thousand bars. Run it on 5-minute or hourly features, not raw 1-minute bars.
- Pitfalls: random starts land in local optima, so run several starts and keep the best. States relabel between fits, so sort them by variance. Refits on rolling windows make states drift.

**Simple discretised states (the safer option)**

- Use rules, not a fitted model. Example: trend-up if price is above the 50 EMA and the 50 EMA slope is up. High-vol if ATR is above its own 80th percentile. Range if neither.
- Rules are transparent and have no fitted parameters. For a manual trader this is the better first step.

**How traders use regime**

- Switch the playbook: trend rules in trends, mean reversion in ranges, stand aside in high-vol chop.
- Evidence for regime-gated trading specifically is mostly practitioner talk. Weak.
- Volatility clustering is the most reliable fact. Vol today predicts vol tomorrow far better than direction predicts direction. So regime for sizing and stops is the safest use.

## 2. Monte Carlo for traders

**Methods**

- Trade shuffle (reorder the same trades). Shows drawdown path risk. Does not change the final total.
- Trade bootstrap (draw trades with replacement). Shows spread in outcomes.
- Block bootstrap (draw runs of trades). Keeps streaks. Practitioners say shuffling understates risk when wins and losses cluster ([MQL5 article](https://www.mql5.com/en/articles/22291)).
- Report: median max drawdown, 95th percentile drawdown, probability of hitting a ruin level ([HackerNoon](https://hackernoon.com/your-backtests-max-drawdown-is-a-single-sample-not-a-risk-estimate)).

**Common mistakes (all from practitioner sources, so weak but consistent)**

- Resampling cannot fix a biased input. Optimistic trades give optimistic fans with tight-looking bands ([MQL5 forum](https://www.mql5.com/en/forum/509305)).
- Fewer than about 200 trades: do not trust the tails ([NexusFi](https://nexusfi.com/a/risk-management/monte-carlo-simulation)).
- Monte Carlo does not detect overfitting. Only out-of-sample tests do.
- Risk of ruin is very non-linear in size. One guide shows doubling size more than quadrupling ruin risk ([QuantumAlgo](https://www.quantum-algo.com/blog/guides/monte-carlo-simulation-trading/)). One illustrative example, not a law.
- Re-run with several seeds. Tail numbers are noisy.
- Academic grounding for bootstrapping trading rules: [Hambuckers and Heuchenne 2016](https://uni-goettingen.de/de/document/download/031f5c21d912aa5cf652b9f4d4c80c1a.pdf/Estimating%20the%20out-of-sample%20predictive%20ability%20of%20trading%20rules%20-%20a%20robust%20bootstrap%20approach%20-%20J.%20Hambuckers%20and%20C.%20Heuchenne%20(2016).pdf).

**Fit to this trader.** Strong fit. It uses only his own trade log, needs `random` only, and answers "how big a losing streak should I expect at this size?" Use his logged MT5 trades, not backtest trades, once he has 100+.

## 3. Intraday BTC effects

| Effect | Evidence | Strength |
|---|---|---|
| Volatility peaks in first UTC hour and after 16:00 UTC; weekday vol rises, weekend vol falls | [Aleti and Mizrach, arXiv 2109.12142](https://arxiv.org/pdf/2109.12142) | Medium. Volatility patterns are robust. Sample and exchange specific. |
| Volatility highest at stock-market opens | [Eross et al. 2019](https://eprints.soton.ac.uk/429352/) | Medium |
| Return anomalies by hour, day, month exist but are not persistent over time | [Baur et al. 2019](https://research-repository.uwa.edu.au/en/publications/bitcoin-time-of-day-day-of-week-and-month-of-year-effects-in-retu/) | Medium. Warns against trading hour-of-day returns. |
| First half-hour predicts last half-hour (in-sample and out-of-sample) | [Shen, Urquhart and Wang 2022](https://research.birmingham.ac.uk/en/publications/bitcoin-intraday-time-series-momentum/); equity origin: [Alpha Architect](https://alphaarchitect.com/2014/08/attention-prop-traders-the-first-half-hour-of-trading-predicts-the-last-half-hour/) | Medium. Peer reviewed, but "first half-hour" needs a defined session open for 24/7 BTC, and costs matter. |
| Weekend effect, and gains outside US hours | [Quantpedia summary](https://quantpedia.com/how-to-profitably-trade-bitcoins-overnight-sessions/); [Bloomberg](https://www.bloomberg.com/news/articles/2022-06-12/why-bitcoin-sees-most-of-its-gains-while-us-traders-are-asleep) | Weak. Press and vendor. Pattern reportedly shifted as BTC matured. |
| Funding-time (00/08/16 UTC) price effects | I found no study of price effects at settlement. Funding mechanics: [BitMEX](https://www.bitmex.com/blog/2025q3-derivatives-report) | None. Treat as untested. |
| Reversal after liquidation cascades | Only commentary ([CryptoSlate](https://cryptoslate.com/new-bitcoin-study-shows-the-strongest-recurring-liquidation-warning-signs-cannot-warn-of-an-individual-crash/)). A 7-event preprint found no metric warned of all cascades. | Anecdotal |

**Implication for this trader.** His no-Asia rule already removes the quiet hours. The best-supported fact is that vol is highest near 00 to 01 UTC, the US open, and after 16:00 UTC. That supports session-aware sizing and stops, not directional hour-of-day trades.

**Testable on his own data.** Funding-time and cascade ideas can be tested for free with the 1-minute data he already holds plus Binance funding/OI history. Treat results as exploratory.

## 4. Strategies beyond the basics

Each: mechanism, evidence, testability on 1-minute OHLCV plus funding/OI.

1. **Volatility breakout (opening range, Keltner, ATR).**
   - Mechanism: a break beyond recent range in ATR units signals a new move.
   - Evidence: trading-range-breakout rules beat buy-and-hold on BTC with small Sharpe (~0.08 per summary) and unresolved costs ([TradingView summary of Gerritsen et al.](https://my.tradingview.com/chart/BTCUSD/tK5t6vU6-The-profitability-of-TA-trading-rules-in-the-Bitcoin-market)). A blog on 546 Binance perps reports best Sharpe 0.93 with -36.8% drawdown and no trial count ([arXiv 2602.10785](https://arxiv.org/html/2602.10785v1), which I did not open; treat as weak). Another blog claims Sharpe 44.8, which is not credible ([MQL5 blog](https://www.mql5.com/en/blogs/post/770303)).
   - Testable: yes, fully. Define the range as 08:00 to 09:00 UTC (his session start).
2. **Z-score mean reversion in regime-filtered ranges.**
   - Mechanism: in a range, stretched price snaps back.
   - Evidence: one study finds intraday mean reversion in 1-minute BTC data, 2015 to 2018 ([De Nicola](https://ledger.pitt.edu/ojs/ledger/article/download/213/212/1232)). Old sample. Also see the 459-config result: simple bounce failed.
   - Testable: yes. The regime filter is the new part.
3. **VWAP deviation bands.**
   - Mechanism: VWAP is the day's volume-weighted fair price. Large deviations revert in ranges.
   - Evidence: I found no rigorous BTC study. Only TradingView claims that note price can stay far from VWAP in strong trends ([TradingView](https://www.tradingview.com/chart/ES1!/Nor75pZD-Where-the-Edge-Actually-Lives/)). Weak.
   - Testable: yes. Anchor VWAP at 08:00 UTC to match his session.
4. **Volatility targeting.**
   - Mechanism: size inversely to recent vol so risk per trade is steady.
   - Evidence: strong in equity factors ([Moreira and Muir, NBER 22208](https://www.nber.org/papers/22208)). Replications are mixed ([Lehigh WP](https://www.lehigh.edu/~xuy219/research/COWY.pdf)). In crypto it reduces momentum crashes ([Springer 2025](https://link.springer.com/article/10.1007/s11408-025-00474-9)).
   - Testable: yes, and low overfitting risk. It sizes trades. It does not pick them.
5. **Intraday time-series momentum.**
   - Mechanism: first-period return predicts later-period return, via liquidity provision ([Shen et al.](https://research.birmingham.ac.uk/en/publications/bitcoin-intraday-time-series-momentum/)).
   - Testable: yes. Needs a fixed "first window" and "last window" inside his hours, for example 08:00 to 08:30 predicting 20:30 to 21:00.
6. **Order-flow imbalance.**
   - Mechanism: net aggressive buying pushes price.
   - Evidence: OFI has a largely monotone effect on short-horizon returns in tick data, with weaker predictability when spreads are wide ([arXiv 2602.00776](https://arxiv.org/html/2602.00776)). Older work shows strong contemporaneous but unclear forward power ([arXiv 2108.09750](https://arxiv.org/pdf/2108.09750)).
   - Testable: only partly. True OFI needs order-book data. A trade-based proxy (CVD, which the app has) is what 1-minute data allows.
7. **Basis and funding signals.**
   - Mechanism: extreme funding means crowded leverage, which can precede squeezes.
   - Evidence: theory only ([arXiv 2212.06888](https://arxiv.org/pdf/2212.06888v5)). Predictive claims are anecdotal ([KuCoin](https://www.kucoin.com/news/flash/bitcoin-perpetuals-funding-rate-analysis-the-0-01-benchmark-and-its-impact)). Weak.
   - Testable: yes. Funding history is free. Use it as a context flag, not a trigger.
8. **Zone/channel confluence with volume profile (HVN/LVN).**
   - Mechanism: price stalls at high-volume nodes and moves fast through low-volume nodes.
   - Evidence: none rigorous. TradingView commentary only. Weak.
   - Testable: yes, with 1-minute volume. His SR channels plus a profile is a natural "confluence score".

## 5. Pairs and multi-market

- **BTC to ETH spread.** Cointegration-based crypto pairs papers exist. One earlier profitable result ignored costs and had selection bias ([arXiv 2109.10662](https://arxiv.org/pdf/2109.10662v1)). A copula method reports better results ([Financial Innovation 2024](https://link.springer.com/article/10.1186/s40854-024-00702-7)). Weak for tradability. He trades BTC only, so use the ratio as context ("ETH is leading or lagging"), not as a pairs trade.
- **BTC to gold and BTC to Nasdaq lead-lag.** I found no peer-reviewed intraday lead-lag test. Evidence is press about US-hours liquidity ([Bloomberg, Feb 2026](https://www.bloomberg.com/news/articles/2026-02-11/bitcoin-s-24-7-trading-risk-spikes-while-wall-street-sleeps)). Weak. Treat as a hypothesis to test.
- **Free data**
  - Crypto (BTC, ETH, funding): Binance public files and API, free with no key ([binance-public-data](https://github.com/binance/binance-public-data/); funding endpoint in [Binance docs](https://developers.binance.com/docs/derivatives/usds-margined-futures/market-data/rest-api/Get-Funding-Rate-History)).
  - Nasdaq and gold: Yahoo Finance (NQ=F, GC=F) is free but, from my memory and not verified, gives only about 7 days of 1-minute history. Longer history is hourly or daily. Other free options (Stooq, FRED for daily) are also from memory, unverified.
  - MT5 itself can export Nasdaq and gold CFD bars from his own broker. That is likely the best intraday source. (own judgment)

## 6. How to show each idea simply

| Idea | Visual | One-line reading |
|---|---|---|
| Regime | Coloured ribbon under the price chart (green trend-up, red trend-down, grey range, orange high-vol) | "What mode is the market in now?" |
| Transition matrix | 4x4 heatmap, rows = now, columns = next | "If we are in range, how likely is a breakout next?" Dark cell means likely. |
| Regime duration | Small bar of average time in each state | "How long do trends usually last?" |
| Monte Carlo | Fan chart: median line plus 5/25/75/95 percent bands of account curve | "Where could my account be after 100 trades?" |
| Drawdown histogram | Bars of max drawdown across 5,000 runs, with a line at his pain limit | "How often do I breach my limit?" |
| Position-size stress | Slider for risk per trade that updates ruin probability | "What does 2x size really cost?" |
| Time-of-day | 24-column bar of average range (vol), shaded for his allowed hours | "When is it live?" |
| Volatility targeting | Suggested size shown next to current ATR | "Smaller when wild." |
| VWAP / z-score | Bands on the chart, plus a gauge from -3 to +3 | "How stretched is price?" |
| Volume profile | Sideways histogram on the price axis, HVN and LVN marked | "Where price sticks or slips." |
| Confluence | Score badge on each SR channel (0 to 5 dots) | "How many things agree here?" |
| Multi-market | Two thin lines: BTC vs Nasdaq, rebased | "Is BTC following stocks today?" |

## Ranked shortlist

Overfitting risk is the chance the result is a false find, after the lesson of the 459-config bench.

| # | Build | Value to this trader | Effort (stdlib Python + vanilla JS) | Data | Overfit risk |
|---|---|---|---|---|---|
| 1 | **Monte Carlo risk panel** (bootstrap and block bootstrap, fan chart, drawdown histogram, ruin odds, size slider) | High. Answers "what size can I survive?" | Low. About 100 lines Python, one canvas chart. | His MT5 trade log (CSV). Backtest trades as a stand-in. | Low. It measures risk. It does not find edge. Warn when under 200 trades. |
| 2 | **Rule-based regime ribbon** (EMA slope + ATR percentile + range test, with a 4-state transition heatmap) | High. Gives context to every strategy already in the app. | Low to medium. Counting and rolling stats. | 1-minute OHLCV | Low if rules stay fixed with few thresholds. |
| 3 | **Session volatility clock** (hour-of-day range and volume profile for his allowed hours, with US open and 16:00 UTC marks) | Medium to high. Tells him when to expect moves and which stops to use. | Low. | 1-minute OHLCV, as much history as available | Low. Descriptive only. Note that effects drift ([Baur et al.](https://research-repository.uwa.edu.au/en/publications/bitcoin-time-of-day-day-of-week-and-month-of-year-effects-in-retu/)). |
| 4 | **Volatility-targeted sizing helper** (suggested size from ATR and his risk per trade) | Medium to high. Directly protects the account. | Low. | 1-minute OHLCV | Low. Best-supported idea in the brief. |
| 5 | **Volume profile with HVN/LVN overlaid on SR channels** (confluence score) | Medium. Fits how he already trades. | Medium. Binning volume by price. | 1-minute OHLCV with volume | Medium. Score weights can be tuned to noise. Fix weights up front. |
| 6 | **VWAP bands with z-score gauge, regime-gated** (anchored at 08:00 UTC) | Medium. Simple to read. Test only in "range" regime. | Low. | 1-minute OHLCV with volume | Medium to high. Same family as the failed bounce rules. Pre-register one setting and test once out of sample. |
| 7 | **Intraday momentum test** (first-window return vs later-window return, inside his hours) | Medium. Peer-reviewed support, easy to explain. | Low. One regression and a scatter plot. | 1-minute OHLCV | Medium. Window choice is a tuning knob. Fix it before looking. |
| 8 | **Funding/OI context flag** (extreme funding and OI spikes shown as a badge, with a study of what followed) | Low to medium. May warn of squeezes. | Low to medium. | Binance funding and OI history | High. Few events, weak evidence. Show as context only. |

**Top 5 picks:** 1 Monte Carlo risk panel, 2 regime ribbon with transition heatmap, 3 session volatility clock, 4 volatility-targeted sizing, 5 volume profile confluence.

**Defer:** a fitted HMM (do it after the rule-based ribbon proves useful), pairs trading, BTC-Nasdaq lead-lag (needs MT5 exports), liquidation-reversal strategy (evidence is anecdotal).

## Rules for any new signal (carry over from the bench)

- Write down the one setting before testing. Log every trial. Apply the deflated Sharpe correction ([summary of Bailey et al.](https://dev.to/rulyfi/we-ran-100-million-bitcoin-backtests-only-3130-beat-the-luck-bar-3ma2); check the original paper).
- Test out of sample with costs from his own MT5 spread.
- Prefer tools that manage risk and show context over new entry signals.
