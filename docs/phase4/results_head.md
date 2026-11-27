# Phase 4 results: regime search on BTC (plain English)

Run 2026-11-11 under the pre-registered plan `search_plan.md` (plan hash `1f85a221...`). Development data only (2018-01 to 2025-09). The sealed final 12 months were not touched. Costs are placeholders. Read the "What these numbers cannot tell us" section before drawing any conclusion.

## The answer in one paragraph

**Nothing passed. This is an honest null.** We tested 126 strategy variants (six families, each with and without five mechanical market-regime filters). None is a candidate under the pre-registered rules: none came close on the deflated Sharpe (the best is 0.2% against the 95% needed), none had a confidence interval above zero, and the most any variant passed was two of the four gates. Regime filters made Dan Strat 2.0 lose less and mostly helped the simple dip buyer; for the other families the effect was mixed or negative (descriptive only, see the gated-minus-control table below, not a test). A few variants ended mildly positive, but the best result (+76% over seven years, earned in 2019-2021 and partly given back after) is far below simply holding bitcoin or following the long-term trend. We have found no evidence yet that a mechanical regime filter turns a dip-buying style into a strategy worth running.

## What was tested

- 126 configurations: Dan Strat 2.0 (24), a simple dip buyer (24), RSI-2 dip buy (12), short-term bounce (24), intraday momentum (36, new), Bollinger dip buy (6). Every family was run without a regime filter (the control) and with each of five filters: trend (price above its 100-day average), EMA20 above EMA50, MACD above zero, calm volatility, and "not a bear market".
- Everything is long-only, held at most one day, with placeholder trading costs (10 basis points round trip).
- Each configuration is a counted trial. The deflated Sharpe uses **333 trials in total** (207 from Phase 3 plus these 126), and the spread of results across this search. The ledger file has 335 lines because it also holds the Phase 2 replay line and the line that registered the plan.
- 0 crashed, 0 orphaned, 0 missing.

## Verdict by the pre-registered rules

| Rule | Result |
|---|---|
| Label | 115 NULL, 11 INCONCLUSIVE, 0 CANDIDATE |
| Gate: at least 5 of 7 years positive | 5 of 126 configurations pass |
| Gate: deflated Sharpe at least 0.95 | 0 of 126 (best is 0.0020, i.e. 0.2%) |
| Gate: bootstrap interval of the mean daily return above zero | 0 of 126 |
| Gate: positive in at least two of bull / bear / range markets | 29 of 126 |
| Most gates passed by any configuration | 2 of 4 |
| Leave-one-year-out minimum above zero | 7 of 126 |
| A regime "counts" (candidate AND beats its own no-regime control) | none |

## Best variant of each family

| Family | Best variant | Deflated Sharpe | Raw Sharpe | Return since 2019 | Worst fall | Years positive (of 7) | Verdict |
|---|---|---|---|---|---|---|---|
| RSI-2 dip buy | RSI below 10, trend filter | 0.20% | 0.51 | +76% | 51% | 3 | Null |
| Short-term bounce | 2 h fall, hold 4 h, MACD filter | 0.06% | 0.38 | +46% | 35% | 5 | Inconclusive |
| Intraday momentum | 2 h rise of 1.5%, hold 4 h, calm-volatility filter | 0.04% | 0.35 | +32% | 38% | 5 | Inconclusive |
| Simple dip buyer | 2% drop, fixed exit, calm-volatility filter | under 0.01% | -0.02 | -2% | 21% | 2 | Null |
| Bollinger dip buy | trend filter | under 0.01% | -0.15 | -34% | 58% | 2 | Null |
| Dan Strat 2.0 | E1, 5% loss limit, calm-volatility filter | about 0 | -0.71 | -19% | 23% | 1 | Null |

Raw Sharpe and return are not corrected for the number of trials and flatter any "best of many". Picking the best variant is itself a selection.

## How Dan Strat 2.0 did

All 24 Dan Strat 2.0 variants lost money. Without a regime filter the entry-on-a-1%-drop version lost about half of the account (-52%) and the support-level entry lost about three quarters (-72% to -73%). Each regime filter helped a little: the best gated version lost 19% instead of 52%, and the calm-volatility and trend filters were the least bad. But every filtered variant still lost money in at least five of seven years. The filters mostly reduce how often it trades, which reduces how much it loses; they do not make it profitable. Caveats: the 08:00-17:00 window is built in, the macro-blackout rule used is only a crude proxy (it over- and under-blocks), and the break-even rule after the larger tranches is not modelled.

## The regime picture

- Averaged over its 21 variants, no-filter strategies had a mean Sharpe of -0.70 and lost 55% on average; none of 21 made money. The trend filter (price above its 100-day average) was best at -0.40 and -23%, with 5 of 21 positive; the EMA filter was close (-0.47, 5 of 21 positive). MACD, calm volatility and "not a bear market" were worse (-0.55, -0.51, -0.73; 2, 2 and 1 positive).
- So the trend filter is the only one with any visible effect, and the effect is consistent with "trade less in downtrends" rather than a new source of profit (descriptive only).
- Gated-minus-control Sharpe (table below, descriptive, not a test): the trend and EMA filters were better than no filter for Dan Strat 2.0 (4 of 4 variants each), the simple dip buyer (4 of 4 and 3 of 4), the bounce (4 of 4 each) and RSI-2 (2 of 2 each). The calm-volatility filter was worse for Bollinger (0 of 1), the bounce (1 of 4) and RSI-2 (0 of 2); MACD was worse for Bollinger; the "not a bear market" filter was worse or neutral for momentum (0 of 6), the bounce (0 of 4) and Bollinger. Momentum with the trend or EMA filter was mixed (2 of 6 and 1 of 6 better).
- The strongest results earn their money in the early years: RSI-2 with the trend filter made +34%, +51%, +41% in 2019 to 2021 and then lost in 2022 to 2025 (-13%, -2%, -20%, -9%). It earned 6.5 basis points a day in bull-market days, about 0.2 in bear and 0.4 in range markets. That is consistent with market beta (its gain sits in bull-market days and early years), not a skill that works across regimes; no exposure-matched comparison was done, so this is a reading, not a measurement.
- The short-term bounce with the MACD filter was positive in five of seven years (+6, +9, +27, -21, +22, +8, -5) but its confidence interval includes zero and its deflated Sharpe is 0.06%.

## Compared with buy-and-hold and trend following (Phase 3)

| | Raw Sharpe | Return since 2019 | Worst fall | Years positive |
|---|---|---|---|---|
| Buy and hold | 1.07 | +2933% | 83% | 6 |
| Trend: price above 50-day average | 1.38 | +3436% | 58% | 6 |
| Best Phase 4 variant (RSI-2 + trend filter) | 0.51 | +76% | 51% | 3 |

Even the benchmarks did not pass the deflated test in Phase 3 (best deflated Sharpe under 1%), because bitcoin's long run-up is one market, one path. The Phase 4 variants are in the market a small fraction of the time, so their lower return and drawdown are partly just lower exposure. We did not compute an exposure-matched comparison for Phase 4, so we cannot say how much of any gain is the strategy and how much is being long a rising market. The visible pattern (gains in bull regimes and early years, none in 2022 to 2025) is consistent with the latter, but without an exposure-matched comparison that is a reading, not a measurement.

## What these numbers cannot tell us

- **Costs are placeholders** (10 basis points round trip, 5% yearly funding) and uncalibrated. Real Vantage spreads, swaps and slippage are probably worse in fast markets. The most active variants take thousands of trades (the best bounce variant 1,367), so real costs could erase gains that look small here.
- Development data only, from one exchange (Binance spot), not your broker feed. Bitcoin has risen enormously over this period, which flatters long-only ideas.
- The final 12 months are sealed and were not used. Nothing here says how any variant would do on them.
- Your news-based judgement (oil, the Fed, wars, legislation, the AI boom) cannot be tested with price data. A regime filter built from prices is not a proxy for it. That has to be tested forward, with alerts and a log.
- Trying 126 variants and reading the best raises the bar; that is why the deflation is strict. A different set of rules might behave differently, but each additional search adds trials and makes the bar higher.

## Recommendation

1. No candidate exists, so there is nothing to confirm and **no reason to open the sealed holdout**. It stays sealed.
2. Do not run more regime variants of these dip-buy families. The pre-registered conclusion for this search is null.
3. The informative next step is forward testing of your own judgement through the alert flow in dry-run (log each signal, your accept or ignore, and the outcome), which is the one thing price history cannot test.
4. Before any strategy is trusted, calibrate real costs from your broker data.
5. Any new search would be a new pre-registration with a larger trial count.

Families that did not pass (Dan Strat 2.0, the simple dip buyer, RSI-2 and Bollinger) are archived in the app: hidden by default, never deleted, still counted in the 333 trials. The archive is PENDING the owner's sign-off of the method (`docs/HOW_WE_TEST.md`). `config/archive.json` also hides the Phase 3 families rsi2, bollinger, reversal, v1a and v1c on the same terms. The short-term bounce and intraday momentum families stay visible because their best variants were inconclusive, not null.

---

## Generated tables (unedited output of `scripts/phase4_search.py analyze`)

A copy of the generated file is kept as `results_generated.md`. Re-running `analyze` overwrites `results.md`; the plain-English section above lives in `results_head.md`.

