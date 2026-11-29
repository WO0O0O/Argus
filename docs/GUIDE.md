# Using Argus

Argus is a local trading cockpit. It runs on your own Mac, next to your broker platform (for example MT5) and TradingView. It watches the market and the news, and tells you when something worth looking at happens. **You still place every trade yourself.** Argus has no broker connection and cannot place orders.

This guide covers setup, a normal trading day, each tab, the alerts, and how to judge whether any of it is helping.

## 1. What runs where

```mermaid
flowchart LR
  subgraph MAC["Your Mac"]
    L["trade launcher"] --> APP["App: 127.0.0.1:8765"]
    L --> RAD["SR radar"]
    L --> PW["Pressure watcher"]
    L --> NW["News-impact worker"]
    L --> BR["Macro brief, once a day"]
    RAD --> POP["Mac pop-ups"]
    PW --> POP
    NW --> POP
  end
  PUB["Public data: Binance, Coinbase, Deribit, Google News"] --> APP
  PUB --> RAD
  PUB --> PW
  NW -.-> CL["Local claude CLI, optional"]
  YOU["You"] --> APP
  YOU --> MT5["Broker platform: you place trades"]
```

Argus is **not** a website you host. Do not deploy it to Vercel or any server:

- It runs long-lived background watchers and Mac pop-ups. Serverless hosting cannot do that.
- The server only accepts requests from your own machine (127.0.0.1). This is a deliberate security choice.
- The news scorer uses the `claude` CLI logged in on your Mac.

To show Argus to other people, use the GitHub README, its screenshots and a screen recording.

## 2. One-time setup

1. Install Python 3.9 or newer. Nothing else is needed: no pip install, no npm.
2. Clone the repository:
   ```
   git clone https://github.com/WO0O0O/Argus.git
   cd Argus
   ```
3. Add a shell alias, so that typing `trade` starts everything. Put this line in your `~/.zshrc`, then open a new terminal:
   ```
   alias trade='sh "/full/path/to/Argus/scripts/trade.sh"'
   ```
4. Optional, for the Replay tab: download historical candles (a few minutes; stored in `data/raw/`, which git ignores):
   ```
   python3 -I scripts/fetch_binance_history.py
   ```
5. Optional, for model-scored news: install the Claude Code CLI and log in once. Without it, Argus uses keyword rules instead and shows a "Rule scorer" label.
6. Allow notifications. The first pop-up may ask macOS for permission.

## 3. A trading day

| When (UTC) | What to do |
|---|---|
| Before 08:00 | Nothing. Asia hours are muted; Argus sends no pop-ups. |
| About 07:45 | Type `trade`. The browser opens on the Chart tab. Leave the terminal window open. |
| Start of session | Read the **News** front page top to bottom (2 minutes), then check the **news pressure** number. Check the chart: where is price against the nearest strong channel? |
| During the session | Keep Argus on one screen next to MT5. React to pop-ups: each one names what happened. Look at the chart, then decide in MT5. |
| Before a trade | Open **Strategies** and look at the live check for the setup you are about to take. Every unmet condition is a reason to wait. |
| After a trade | Record it in the journal (Lab, Journal) so the forward evidence builds up. |
| End of session | Close all positions before the swap time (no overnight holds). Press Ctrl-C in the `trade` terminal. That stops everything. |

Argus only runs while `trade` is running in a terminal. Close the terminal, or press Ctrl-C, and every watcher stops. Nothing runs in the background without you.

## 4. The tabs

### Chart

A live BTC chart (Lightweight Charts) with drawing tools.

- **SR channel zones.** Support and resistance channels, coloured by strength: WEAK, MODERATE, STRONG, MAJOR. The zones adapt to your zoom. Zoomed in, you see the daily (1D) zones. Zoom out and the bigger timeframes appear (5D, 1W, 1M, 1Y), the same way TradingView behaves.
- **Reach probability (sidebar).** For the nearest two levels above and below: the model's chance that price touches each level within 1 h, 4 h and 24 h, next to how often that has actually happened recently. If the two disagree a lot, trust neither.
- **Pressure pane.** Below the price:
  - **CVD** (are aggressive buyers or sellers in control);
  - **Coinbase premium** (are US buyers paying more than Binance; positive is usually institutional buying);
  - **open-interest change** (are new positions being opened);
  - **funding** (are longs paying shorts).
- **GEX (toggle).** Up to three dashed lines from the Deribit options book: the gamma flip, the call wall and the put wall. Price tends to be pinned between the walls when dealers are long gamma. The "Copy for Pine" box pastes the same levels into TradingView.
- **News markers.** ▲ and ▼ at the time of a story. The Markers selector defaults to "Big only". Hover to read the headline and why it was flagged.
- **Big news.** Only big, breaking news is meant to reach the chart. A story is big if the scorer rated its magnitude 3, or if it is the scheduled CPI or FOMC release itself. Stories about one event are grouped, so ten outlets reporting the same thing count once. The News tab shows a "Big news, last 24 h" strip with the reason and the next scheduled release. Small grey squares on the chart mark past CPI and FOMC release times. The history behind this ([NEWS_ENGINE.md](NEWS_ENGINE.md)): after those releases BTC moves further than in a normal hour, but the direction is not predictable. The size of the move is the signal, not the sign.
- **Regime band (toggle).** A thin coloured strip under the price showing the market mode for each hour (see Quant lab).
- **Macro sidebar.** The news-pressure number and the three stories driving it.

### News

A front page, refreshed every 5 minutes:

- **Top stories.** The most important recent stories (last 12 hours), ranked by impact × confidence × recency, with the full outlet name, the age and an impact label (for example "▼ Bearish · 2 · ETF flows"). The lead story shows the model's one-line reason.
- **News pressure.** The single number at the top right, from −10 to +10. Positive means the recent news flow leans bullish for BTC. A story's weight halves every 6 hours.
- **Latest.** The 8 newest headlines.
- **Sections.** Macro & rates, Bitcoin, Institutional & ETFs, Geopolitics, Hacks & security, Regulation.
- **All stories.** The dense table, with keyboard shortcuts.

Click any headline to open a drawer with the full scoring and, once enough time has passed, what BTC actually did afterwards. Details: [NEWS_ENGINE.md](NEWS_ENGINE.md).

### Strategies

One spec sheet per strategy: thesis, session, setup conditions, entry, stop, targets, size, macro filter, invalidation. Fields marked **"Owner to fill"** are yours to complete. A strategy is not ready to trade until none are left.

The **live check** tests each condition against current data (channel tier, RSI, EMA200 side, Asia block, funding, premium, news pressure) and shows pass or fail. Rows marked "conv" are conventions, not tested rules.

### Lab

Everything for testing and research, kept out of the way:

- **Journal.** Your trade log.
- **Forward logs.** What the radar, pressure alerts and news scorer have recorded since you started running Argus. This is the honest evidence.
- **Research.** The backtest summary, strategy comparison, periods and conditions (read-only).
- **Costs.** The spread and swap model.
- **Method.** How testing works ([HOW_WE_TEST.md](HOW_WE_TEST.md)).
- **Replay.** Practice (see below).
- **Quant.** Descriptive context and calculators, described in the next section.

### Quant lab

The Quant tab. Everything here is labelled "In-sample, not proven": it describes the past and stress-tests numbers, it does not predict and it is not a trading signal. Nothing here is written to the trial ledger, and nothing here can place an order. Full detail: [QUANT.md](QUANT.md).

- **Monte Carlo.** Give it a list of trade results (a built-in demo rule, or numbers you paste in) and it re-orders them thousands of times to show how bad a run of bad luck could get: a fan of possible account paths, the deepest fall from a peak, the chance of losing a set share of the account, and the longest losing streak to expect. A small edge shows up as a big overlap with zero.
- **Market regimes.** Each hour is labelled trend up, trend down, range or high volatility, by fixed rules. The Chart tab can show this as a coloured band under the price (tick "Regime" in the top bar). A table shows how often one regime follows another, how long each lasts, and what price did next.
- **Forecast.** The chance of each regime 1, 4, 12 and 24 hours ahead, checked against a "no skill" guess. It beats the no-skill guess, mostly because regimes tend to persist.
- **Session clock.** For each hour of the UTC day, how big the typical swing is, so you can see when the market is quiet or lively.
- **Size helper.** Lots for your balance, risk percent and stop distance (an ATR multiple or a number of points), plus how today's volatility ranks against the last 30 days. A compact version sits in the Chart side panel. The money figures start as examples, and a warning shows above the example ceiling set in `config/quant_q2.json`. It only displays: it places no order and blocks nothing.
- **Volume profile.** Where trading happened at each price, the busiest price, and a confluence tag on each SR channel when volume agrees with it.
- **Strategy by regime grid.** Four simple strategies against the four regimes, after costs. Cells whose interval spans zero are drawn faint and hatched. Read it as "no cell is clearly profitable", not as a recipe.
- **Momentum test.** Does the first hour of a session predict the last? The stored result says no.

The honest headline: no simple rule made money after costs on the allowed year, and the two slightly positive grid cells cannot be told apart from chance.

### Replay

Practise on real past candles without risking anything.

1. Pick a start date, or press **Random start**. Only Oct 2024 to Sep 2025 and Oct 2026 onwards are available; the sealed research year is never shown.
2. **Practice mode:**
   - Press Play (speed 1 to 50x) or Step one bar at a time.
   - Set lots, stop and target, then BUY or SELL. Fills happen at the bar close.
   - P&L is shown in USD and GBP, after spread and swap costs.
   - When a bar hits both your stop and your target, the stop counts. This is deliberately pessimistic.
3. **Rule mode:** set a rule (channel tier, RSI filter, EMA200 side, Asia block, stop and target) and run it over the period to get trades, win rate, profit factor and an equity curve.
   - "Variants tried on this period" counts your attempts. The more variants you try on the same period, the less the best result means: that is overfitting.
4. Use **Export JSON** to save a session.

Replay is practice, not proof. Rule-mode results are in-sample and never go into the research ledger.

## 5. Alerts (Mac pop-ups)

| Pop-up | Fires when | Settings |
|---|---|---|
| SR radar | Price touches the edge of a MODERATE or stronger channel (first touch). | Flags on `scripts/sr_radar.py`: `--notify-tier`, `--debounce-min`, `--asia` |
| Pressure | Coinbase premium beyond ±0.15 %, or open interest moves more than 2 % in 60 minutes. | `config/pressure_alerts.json` |
| Big news | The scorer rates a new story magnitude 3. | `config/news_impact_rules.json` (rules) |

All alerts are muted 00:00–08:00 UTC by default and debounced, so the same event does not fire twice in a row (pressure and big-news pop-ups: at most one of a kind every 2 hours). The thresholds were set before any results were seen. Change them only on purpose, and write down why in `docs/DECISIONS.md`.

Telegram is optional and off by default (dry run). See [ALERTS_SETUP.md](ALERTS_SETUP.md).

## 6. Is it helping? Review after two weeks

None of Argus's signals are proven. The app records what it said, and what the market then did, so you can find out:

1. Run `trade` on every trading day for about two weeks.
2. Open **Lab → Forward logs**. For each signal (radar touches, pressure alerts, news calls), compare its hit rate with the **base rate**: how often price went that way anyway. A 60 % hit rate means nothing if price went up 60 % of the time regardless.
3. Keep what beats its base rate over a reasonable sample (aim for about 100 calls). Drop or mute what doesn't. Fewer, better signals is the goal.

## 7. Troubleshooting

| Problem | Fix |
|---|---|
| Browser shows "forbidden" | Open the address exactly as `http://127.0.0.1:8765/`, typed into the address bar. Links from other sites are refused on purpose. |
| "Port in use" | Another `trade` is already running. Use that one, or stop it with Ctrl-C. |
| News shows "Not scored yet" | The news-impact worker scores every 10 minutes, so wait. If the label says "Rule scorer", the `claude` CLI is missing or logged out; keyword rules are being used instead. |
| Replay has no candles | Run `python3 -I scripts/fetch_binance_history.py`. |
| A tab shows a source warning | One public feed failed. The rest still works. It retries on the next refresh. |
| No pop-ups | Check that the time is outside 00:00–08:00 UTC, that macOS notifications are allowed for Script Editor, and that `trade` is still running. |

Start options: `trade --no-news-impact` (no model calls), `trade --no-radar`, `trade --no-pressure`, `trade --no-brief`, `trade --no-open`, `trade --print` (show the plan only).

## 8. What Argus will not do

- Place, modify or close orders.
- Store or ask for any password, broker login or API key.
- Run when you have not started it.
- Claim an edge. The research bench tested 459 configurations and found no strategy that passed. That result is in [DECISIONS.md](DECISIONS.md), with the method that produced it.

Not financial advice.
