# Quant panels: Monte Carlo and regimes

Decision D57 (2026-11-28). Everything on these screens is **In-sample, not proven**. They describe and stress-test. They do not predict, they are not a trading signal, and nothing here is written to the trial ledger. The research bench already tested 459 counted trials (phases 3 to 5) and found no edge; the value of these panels is in risk and context.

Where: Lab, then QUANT, then "Monte Carlo and regimes". The Chart tab also has a thin regime stripe under the price (the "Regime" checkbox in the top bar) and a "Regime" section in the side panel.

```mermaid
flowchart LR
  subgraph data["Data (never the sealed year)"]
    HIST["Historical 1m candles<br/>2024-10 to 2025-09 and 2026-10 on"]
    LIVE["Chart candle feed<br/>recent hourly candles"]
  end
  HIST --> H1["Hourly bars"]
  LIVE --> H1
  H1 --> RG["Regime rules<br/>src/quant/regime.py"]
  RG --> RIB["Ribbon, heatmap,<br/>durations, forward table"]
  RG --> TAG["Regime at each entry"]
  HIST --> DEMO["Demo rule on 15m bars<br/>app/quant.py"]
  DEMO --> TR["Trade list in R"]
  PASTE["Your pasted numbers<br/>one GET parameter"] --> TR
  TAG --> TR
  TR --> MC["Monte Carlo<br/>src/quant/montecarlo.py"]
  MC --> OUT["Fan chart, drawdown,<br/>ruin odds, streaks"]
```

## The panels

**Regime ribbon over price.** One coloured stripe per hour under the price line: green trend up, red trend down, grey range, orange high volatility. Use it to see what mode the market was in before trusting a setup. The rules are in `config/quant_regime.json` and were fixed before any result was looked at (D57): high volatility if the 14-bar ATR is in the top 20 percent of its last 720 hours; else range if price is not getting anywhere (efficiency ratio under 0.25 over 24 hours); else trend up or down if the close is on the right side of the 50 EMA and the EMA moved at least half an ATR over 12 hours. A state uses only bars up to and including that hour.

**Transition heatmap.** Rows are the regime now, columns the regime next hour, each cell the chance in percent. Dark means unlikely, bright means likely. The bright diagonal says regimes tend to persist. A zero cell never happened in the sample.

**How long each regime lasts.** Expected hours = 1 divided by (1 minus the chance of staying). The sidebar on the Chart tab uses it: "Regime now: RANGE (expected stay ~13h)". The live regime comes from the chart's hourly candles; the expected stay comes from the long historical matrix because 40 days has too few switches.

**What happened next, by regime.** For each state, the move after the hour closed (1 h, 4 h, 24 h): average log return, share of up moves, share of moves bigger than two standard deviations of all hours, all next to the all-hours base rate. It is context, not a signal. The 4 h and 24 h rows overlap, so the real sample size is much smaller than n.

**Monte Carlo.** Takes a list of trade results and redraws them thousands of times.
- Fan chart: median line plus 25 to 75 percent and 5 to 95 percent bands of the account, with the ruin line in red.
- Ruin odds: share of paths whose balance touched the ruin line. Sliders: start balance, risk per trade, ruin line (percent of the start lost), block size.
- Max drawdown histogram: the worst peak-to-trough fall of each path in pounds, with the median, the 95th percentile and the ruin distance marked.
- Final return histogram: where paths end, as a percent of the start. Red bars are losses.
- Longest losing streak: plan for the 95th percentile.
- Methods: "random draws" picks trades independently; "blocks" picks runs of trades in their original order, which keeps winning and losing streaks together and shows worse risk when results cluster.
- Fewer than 200 trades shows a warning: the tails are not trustworthy. Resampling cannot repair a biased list: optimistic trades give optimistic fans. Re-run with other seeds; tail numbers are noisy.
- Money model: by default each trade risks a percent of the CURRENT balance (compounding), so a trade of R moves the balance by R times that percent. The alternative is a fixed pound risk (percent of the start balance). A pound-profit list is added as it is. An account cannot go below £0: a path that reaches £0 stays flat there and counts as ruined, so the fan chart, the histograms and the ruin odds always agree.
- Speed guard: paths times trades is capped at 4 million steps; if you ask for more, the number of paths is reduced and a banner says so.

**Trade sources.** (a) The built-in demo rule: fade a 2 sigma move from the 48-bar mean on 15m bars, stop 1.5 ATR, target the mean, time stop 8 h, filled at the next bar's open with the replay's fill order (gap first, stop before target). It exists to give the panels trades; it is not a strategy candidate (on 2024-10 to 2025-09 it loses). (b) The same trades split by the regime at entry, and a menu to run the Monte Carlo on one regime. (c) Paste your own numbers (commas or new lines, up to 1000, R-multiples or pounds).

## Why paste goes to the server

The numbers travel as one bounded GET parameter (`values=1.5,-1,2`, at most 1000 numbers, each matching a strict numeric pattern). The alternative was a second copy of the maths in JavaScript. One copy is easier to test and cannot drift, and the GET-only rule and strict CSP stay untouched. The cost is a longer query limit (14500 characters, enough for 1000 values of the longest allowed shape) for `/api/quant/montecarlo` only; every other route keeps 2000.

## Routes

| Route | Parameters |
|---|---|
| `GET /api/quant/regime` | `asof` (unix seconds) and `days` (7 to 365), or `live=1` alone |
| `GET /api/quant/montecarlo` | `source=demo` with optional `asof`, `days`, `group`; or `source=paste` with `values` and `unit`; plus `method`, `block`, `paths` (to 10000), `horizon`, `seed`, `balance`, `risk`, `ruin` |

Any window that touches the sealed holdout 2025-10-01 to 2026-09-30 is a 400. Candles come only through the replay store, which never opens a sealed month. Unknown or repeated parameters are a 400.

## Known limits

- The ATR is in price units, so in a long rally it drifts to the top of its own 720-hour history and more hours read as high volatility. This was noticed after the first results and the thresholds were kept at version 1 (D57a), so the regime numbers are not independent of that observation; a change needs a new version.
- A missing hour restarts the indicators, so the hours after a data gap stay unknown (n/a) for about 10 days. A regime that was never followed by another hour shows "n/a (too few)" for its duration and long-run share.
- Demo costs use the UNVERIFIED round-trip figure from the cost profile and ignore swap.
- Binance spot candles, not Vantage prices.

# Q2: session clock, size helper, volume profile, news clusters

Decision D58 (and D58a for the results). Thresholds: `config/quant_q2.json` (now version 2; version 1 was written before any Q2 result, self-reported: see D58c). The stored `docs/q2/confluence_study.json` was computed under config version 1; version 2 (D58b) changed only the news clusters and the London fix, so the study is unaffected. Everything is **In-sample, not proven**, nothing is written to the trial ledger. The Lab tab is now called "Quant lab".

| Panel | Where | What it answers |
|---|---|---|
| Session volatility clock | Quant lab; small version in the Chart side panel ("Session clock") | When is the market busy? Median range %, volume, big-move rate, share of the day's range, by UTC hour or 15 minutes, weekday against weekend. Asia 00-08 shaded, US open (13:30 in US summer time, 14:30 in winter), London fix marked at 16:00 London time (16:00 UTC in winter, 15:00 UTC in British Summer Time; DST rule in config/quant_q2.json; the other half of the year is drawn faint), funding 00/08/16, "now" highlighted. Shows size and activity, never direction (Baur et al. 2019). |
| Size helper | Quant lab; compact box in the Chart side panel | Lots for your balance, risk % and a stop (ATR multiple or points). lots = risk £ / (stop USD x 1 BTC per lot x 0.745 GBP per USD), rounded down to 0.01. "Today's ATR is in the Xth percentile of the last 30 days, so size is Y% of a normal day's" (15m has about 10 days). Display only: no src/risk, no order, a warning (not a block) above the example ceiling (£100 by default, in config/quant_q2.json). Contract size and minimum lot come from `vantage_btc_v1`; the GBP per USD figure is the middle of the range in `cost_profiles.json`: all UNVERIFIED. |
| Volume profile | Quant lab; Chart top bar "Profile" (1, 5 or 20 days) | POC, 70% value area, HVN and LVN. The channel table lists only channels overlapping the profile price range plus or minus 5% (button "Show all N"); the radar emits zero-width channels (single-pivot levels, top equals bottom), shown as "single level". Chart: histogram on the right edge plus POC, VAH, VAL lines. Each radar zone label gets "vol conf N" (2 for the POC, +1 for an HVN) only when N is 1 or more; zones with 0 show no suffix. Link: `#chart&tf=1h&vp=5`. |
| Confluence study | Quant lab (stored result) | First touch per channel per day, HIGH against NONE confluence, bounce at 15, 60 and 240 minutes. Result: no evidence, groups too small (D58a). Re-run: a script that calls `app.quant.run_confluence_study` and writes `docs/q2/confluence_study.json`. |
| News clusters | News "Big news" strip, chart markers, news pressure | Same-event headlines (Jaccard 0.6 on content words, or the same key figure plus 2 shared words, within 24 h; compared with the cluster's first story only, and two headlines quoting different figures never merge: config version 2, D58b) show once with "+N more sources"; pressure counts each event once (strongest copy). The v1 over-merge (D58a (4)) is fixed in D58b. |

Routes (GET, whitelisted): `/api/quant/clock?asof&days&slot`, `/api/quant/size?balance&risk&tf&stop&mult|points`, `/api/quant/profile?days=1|5|20[&asof][&zones=top-bottom,...]`, `/api/quant/confluence`. Sealed windows are a 400 as before.

# Q3: regime forecast, intraday momentum, strategy x regime grid

Decision D59 (pinned before any result, `config/quant_q3.json` version 1) and D59a (results and notes). Everything is **In-sample, not proven**, nothing is written to the trial ledger. Each study has ONE primary comparison; everything else is secondary. Week-block bootstrap: whole Monday-to-Sunday UTC weeks, 1000 resamples, seed 20261129. Groups under 30 are greyed and not read.

| Panel | What it answers | Primary comparison |
|---|---|---|
| Regime forecast (Markov) | Chance of each regime 1, 4, 12 and 24 hours ahead from the live (or chosen) regime; after how many hours the starting regime stops mattering (distance to the long-run mix at most 5 points); was the 4-hour forecast any good (expanding fit refit each 00:00 UTC, first forecast after 60 days; Brier against the long-run-mix guess; reliability diagram in 10 bins). The Chart side panel shows "4 h after the last closed hour" (row of the hourly table to the 4th power, not a live clock). | Brier of the matrix minus Brier of the no-skill guess |
| Momentum test | Does the 08:00-09:00 UTC return predict the 19:00-20:00 UTC return (Shen, Urquhart and Wang 2022)? Scatter, slope, t, R squared, same-direction rate, and a timing rule (long the last hour after an up first hour) after 3 bps per side. Secondary US-open variant (13:30 or 14:30 UTC, DST aware, Monday to Friday). | OLS slope of the main variant |
| Strategy grid | Demo fade, momentum timing, VWAP reversion (2 sigma, target VWAP, stop 1.5 ATR, 4 h), opening-range breakout (08:00-09:00 range, 2R); columns All and the 4 regimes at entry (regime of the last closed hour). Click a cell to run the Monte Carlo on its trades. | VWAP reversion, average R in RANGE minus in all regimes |

Stored results: `python3 -B -I scripts/q3_results.py` runs the three studies on the allowed year and writes `docs/q3/q3_results.json` (deterministic: fixed config and seed, no timestamps, sorted keys; two runs give identical bytes). Grid cells whose interval spans zero are drawn hatched and faint.

Routes (GET, whitelisted, asof and days as elsewhere; sealed windows are a 400): /api/quant/forecast?from=live or a regime, /api/quant/momentum, /api/quant/grid; /api/quant/montecarlo accepts source=momentum and source=grid with strategy=demo, momentum, vwap or breakout, plus group.

Limits: costs are UNVERIFIED and double the Q1 demo's 3 bps round trip; no swap (the demo fade can hold overnight, so it is flattered); no look-ahead (signal at the close, fill at the next open, tested by changing later bars); the regime rules were seen on this year, so nothing here is out-of-sample.
