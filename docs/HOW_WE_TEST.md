we# How we test strategies

This is the method behind every number in the app. It is written so you can judge whether it is fair before trusting any result. Status: PENDING the owner's sign-off of the method (the archive of losing strategies waits for that sign-off).

## The short version

- We replay history one minute at a time and let a strategy see only what had already happened.
- Every test we ever run is written into a permanent record and counted. The more things we try, the stricter we are about calling anything a success.
- The last 12 months of data are locked away until the very end. Nothing has been tuned on them.
- A result only counts if it survives the correction for how many things we tried, holds up year by year, and is not just one lucky stretch.
- Costs used so far are placeholders, not measured from your broker. No result is cost-realistic yet.

## Data

- Bitcoin against US dollars (BTCUSDT) from Binance spot, one-minute bars, January 2018 to September 2025: about 4.06 million bars.
- This is not your Vantage price feed. Prices differ by small amounts, and the broker's spread, swap and quirks are not in this data.
- Development data ends at September 2025. October 2025 onward is the sealed holdout.
- The first year (2018) is warm-up so indicators have history. Results are measured from 1 January 2019.

## No looking ahead

- A strategy only sees bars that have fully closed. A bar's open, high, low and close are treated as unknown until the bar ends.
- An order placed after a bar closes can fill no earlier than the open of the next bar. A signal can never trade at the price that triggered it.
- Strategies talk to the engine through a narrow, read-only view of history. Reading a future bar raises an error.
- A separate check re-runs a strategy on truncated data and must get identical decisions. This catches leaks the view cannot.
- The final 1,440 bars (one day) before the holdout are dropped as an embargo so nothing straddles the boundary.

## Fills, costs and risk

- Market orders fill at the next bar's open, buying at the ask and selling at the bid.
- Limit orders fill only if price trades through the limit by a set margin; touching it is not enough. No price improvement is assumed.
- Within one bar the engine assumes the worst order of events: stops are checked before profit targets, and if both could be hit the stop wins.
- Costs: a round-trip trading cost (placeholder 10 basis points, with 5 and 20 as sensitivity cases) and a yearly funding charge for positions held overnight (0, 5, 11 or 20 percent). These are placeholders. Costs are scaled in each run and shown as the "cost case".
- Account: 1 dollar notional per 1 dollar equity by default, with a modelled stop-out and margin check. The Dan Strat risk rules (campaign risk, float cap, circuit breaker) are not applied in these backtests; they live in the risk module.

## The trial record (the ledger)

- Every run writes one line to an append-only, hash-chained file. Each line includes a fingerprint of the data and of the settings. A check proves nothing was edited or deleted.
- The trial count is the number of counted runs. Today that count includes the 207 pre-registered Phase 3 runs plus anything started from the page.
- Runs started from the page are labelled EXPLORATORY. They are always counted. The hypothesis is written to the ledger before the run, so the rule precedes the result.
- Nothing is ever deleted. Archived strategies are only hidden, and still count.

## Deflation: why 207 trials matter

- If you test 200 coins' worth of ideas, the best few will look good by pure luck. The deflated Sharpe ratio estimates the chance a result is real after correcting for how many ideas were tried and how spread out their results were.
- It is recomputed at the current trial count each time you open the app, so it gets stricter as the count grows.
- Raw Sharpe and raw return are shown for context only. They are not corrected and flatter the best pick.
- Picking the best variant of an idea is itself a selection. That is why each idea shows its best variant but the deflated figure uses all trials.

## Years, regimes and walk-forward

- Each strategy is checked year by year from 2019 to 2025. A strategy that earns everything in one year is not robust.
- Market regimes are defined mechanically from closed daily bars only, for example: price above its 100-day average, a 20-day average above a 50-day average, MACD above zero, calm versus volatile markets, and the bull / bear / range label from the 90-day return.
- A regime rule is declared before testing. It only counts if it beats the same entry without the regime filter.
- Walk-forward means the rule is fixed first, then evaluated on years it was not chosen on. In this project the grid is small and fixed in advance; leave-years-out results are reported next to the full-sample figure.
- A pre-registered set of tests decides the label: a strategy is a candidate only if it has enough positive years, a high enough deflated Sharpe, a confidence interval above zero, and works across regimes. Otherwise it is Null or Inconclusive. Thresholds are in the pre-registration documents.

## The sealed holdout

- The most recent 12 months (from 1 October 2025) are held back. They are opened once, at the very end, only with the owner's explicit approval, and the ledger records that opening.
- No search, screen or exploratory run can read them. The app shows the holdout as sealed or raises a loud warning if it is not.

## What is not modelled

- Real Vantage spreads, slippage, swaps, requotes, rejections and weekend or news gaps. Real costs are probably higher than the placeholders in fast markets.
- Price differences between Binance spot and the Vantage CFD feed.
- Order book depth, partial fills and market impact (small size assumed).
- Movement inside a one-minute bar (the worst case is assumed instead of known).
- Your news-based judgement: oil, the Fed, wars, legislation, the AI boom. It cannot be backtested honestly because there is no point-in-time news archive. It is tested going forward with the alert log instead.
- Taxes, withdrawal limits, outages and latency.
- Survivorship: Bitcoin is the asset that survived and rose. Results on it will flatter long-only ideas.
- The Dan Strat risk invariants (campaign risk, float cap, circuit breaker, profit skim) in the backtests.

## How to read the app

- Overview: the honest status (trials counted, holdout sealed, costs uncalibrated) and a one-line headline.
- Strategies: one row per idea (its best variant), with variants behind "show". Trust the deflated Sharpe column.
- Compare: up to four ideas side by side.
- Run: a new exploratory backtest. Permanent, counted, labelled EXPLORATORY.
