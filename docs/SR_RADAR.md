# SR Channel Radar (work order 4, item S)

Written 2026-11-22. Alert only: no orders, no broker connection, no credentials, no Telegram send. You place every order yourself in Vantage.
Evidence tier of everything here: **INFORMATION**. The channel code is an **UNVALIDATED** port of the LonesomeTheBlue indicator (no TradingView export was available). The exploratory study (section 9) found **no detectable difference** between channel-edge touches and matched random levels in development data (no evidence of a reversal edge; one tier-cell, STRONG at 15 minutes, is detectably worse, see section 9).

## 1. Start it (one command)

From the repo root, in a terminal, in the foreground:

```
python3 -I scripts/sr_radar.py
```

Ctrl-C stops it. It is not a daemon: no launchd, no background install. To see the Channels tab, run the app in a second terminal as usual (`sh scripts/trade.sh`) and open the Channels tab.

| Option | Meaning |
|---|---|
| `--once` | one cycle, then exit (quick check) |
| `--interval N` | seconds between polls (default 60, minimum 20) |
| `--asia 0-8` | Asia mute window in UTC hours (default 0-8; `0-0` turns the mute off; `22-6` wraps midnight) |
| `--debounce-min N` | minutes a channel stays silent after it fired (default 120) |
| `--no-notify` / `--notify-tier T` | no desktop notification / lowest tier that raises one (default MODERATE) |
| `--channels` [`--tv-defaults`] | print every current channel and exit (for the TradingView comparison, section 11) |
| `--symbol NAME` | market: `btc` (default, unchanged) or `gold` (Binance PAXG/USDT, a gold-backed token; section 12). One symbol per process: for both markets start a second terminal with `--symbol gold`. Each symbol has its own cache folder. |

First start downloads the daily history (about 3,400 candles, 4 requests, a few seconds). After that it fetches only the missing days.

## 2. How it fits together

```mermaid
flowchart LR
  B["Binance public klines (no key)"] --> D["daily_ohlc.csv (live cache, D42)"]
  D --> C["candles.py: 5D, 1W, 1M, 1Y from daily, closed periods only"]
  C --> P["channels.py: scripts/sr_channels.py port, per-timeframe settings"]
  P --> S["score.py: weight x pivots + confluence, tier"]
  S --> T["touch.py: edge touches, debounce, Asia mute"]
  B -->|"1m bars, about every 60 s"| T
  T --> O1["terminal block"]
  T --> O2["macOS notification (osascript)"]
  T --> O3["Telegram DRY-RUN (never sent)"]
  T --> ST["state.json + alerts.jsonl"]
  ST --> APP["app: Channels tab (GET /api/channels)"]
```

Code: `src/radar/` (candles, channels, score, touch, indicators, service, cache, live, symbols, study), `scripts/sr_radar.py`, `scripts/sr_radar_study.py`, `app/channels.py`.
It reuses `src/alerts/sender.py` (`DryRunSender` only) and `src/alerts/macro_calendar.py`. No alert safety gate was changed.

## 3. Channels on several timeframes

`scripts/sr_channels.py` is used unchanged (its `--selfcheck` still passes; a test runs it). Daily candles come from Binance 1d klines (UTC days). The other timeframes are built from them by `src/radar/candles.py`:

- **5D**: blocks of 5 epoch days. **UNVERIFIED** against TradingView's 5D alignment (checklist item below).
- **1W**: Monday 00:00 to Sunday 24:00 UTC. **1M**: calendar month. **1Y**: calendar year.
- **Closed periods only.** A candle exists only after its last day has closed. A period with a missing day is dropped (1M may lose up to 2 days and 1Y up to 3 to an exchange outage; nothing is ever filled in). The first, partial period of the history is dropped.
- **No look-ahead** (tested): building from any prefix of the daily data gives a prefix of the same candles; channels at time t computed from data cut at t equal channels from all data; spiking the last day of a week changes nothing until that week has closed.

### Per-timeframe settings (judgement, chosen before any outcome was looked at)

| Timeframe | Pivot period (bars each side) | Range window (bars) | Loopback (bars) | Why |
|---|---|---|---|---|
| 1D | 10 | 300 | 290 | TradingView defaults, the settings you used |
| 5D | 8 | 120 | 120 | the defaults would give the first channel only after 300 candles (about 4 years: 2022 on 2018-2025 data); 8 bars is 40 days each side |
| 1W | 6 | 80 | 80 | defaults would need about 6 years of history; 6 weeks each side, 1.5 years of memory |
| 1M | 3 | 24 | 48 | the defaults give 5 pivot events and no valid state at all on the 93 development months; 3 months each side, 2 years range, 4 years memory |
| 1Y | 1 | 3 | 6 | only 7 closed years exist in development data (2018-2024); 1 year each side is the most that can work; this timeframe is thin by nature |

"Range window" is the Pine `ta.highest(300)/ta.lowest(300)` window that sizes the maximum channel width (5% of it). Maximum width 5%, minimum strength 1 and at most 6 channels per timeframe are the TradingView defaults and are kept. A channel with a single pivot has zero width (a line), exactly as in the indicator. Like the indicator, a timeframe's channels only change when a new pivot is confirmed (`pivot period` candles after the pivot), so on 1D they can be weeks old.

On the data to 2025-09, channels exist from: 1D Nov 2018, 5D Dec 2019, 1W Aug 2019, 1M Jun 2020, 1Y Jan 2023.

## 4. Score

Deterministic, symmetric (a support and a resistance with the same shape score the same; tested by reflecting all levels), and simple. The weights are judgement, not fitted.

```
base       = TF_WEIGHT[tf] x min(pivots in the channel, 4)        TF_WEIGHT: 1D 1 < 5D 2 < 1W 3 < 1M 5 < 1Y 8
confluence = 0.5 x sum of TF_WEIGHT of every OTHER timeframe that has a channel overlapping this one (each timeframe counts once)
score      = base + confluence
tier       = WEAK under 4, MODERATE 4 to 8, STRONG 8 to 12, MAJOR 12 and above
```

"Pivots in the channel" is the number of confirmed pivot values inside it (more reactions at the level means stronger). Overlap means the two price bands intersect. The tier cut-offs were set from the distribution of scores on development days (so no tier is empty) before any outcome was computed. Other numbers shown per channel: `touches` (candles of that timeframe whose range overlapped it within the loopback when it was calculated) and `age` (days since the newest pivot inside it).

## 5. Touch alerts: what each one means

A bar's whole range is compared with each channel: **above** (bar low over the channel top), **below** (bar high under the bottom) or **in** (overlap).

| Alert | When | Bias line |
|---|---|---|
| `SUPPORT touched from above` | the previous bar was above the channel and this bar's range reaches its TOP edge | long bias (information, not a signal) |
| `RESISTANCE touched from below` | the previous bar was below and this bar reaches its BOTTOM edge | short bias |
| `price is ALREADY INSIDE a channel` | first time a channel is seen with price inside it (start-up, or a recalculated channel) | none; terminal and log only, no notification |

Each message states: timeframe, tier and score (with pivots and touches), the bounds, the edge touched, the level age, the **distance to the next stronger channel** in both directions (if the level fails and if it holds, measured from the touched edge), the direction, **one context line** and the macro status. If the touching bar already **closed through** the far edge the message says so (a break, not a bounce).

Example (illustrative: a touch simulated on the live levels; the context line was typed in):

```
SR RADAR | SUPPORT touched from above | long bias | BTCUSDT 82,883.14
5D channel 80,600.00-82,850.00 | tier STRONG (score 8.5; 2 pivots, 25 touches) | edge touched 82,850.00
Level age: last pivot 205 days ago; 25 candles of this timeframe traded in it (loopback window).
If it fails, next stronger: 1M 73,777-74,508 (tier STRONG, 10.1% below); if it holds, next stronger: 1W 124,474-126,200 (tier STRONG, 50.2% above)
Context: RSI(14) 1h 31 | 1d 44. Daily: below EMA50 (-4.1%), above EMA200 (+8.3%).
Macro: no CPI/PPI/NFP/FOMC window active (only those four are checked).
ALERT ONLY: no order placed. Levels from an UNVALIDATED port of the LonesomeTheBlue indicator; evidence tier INFORMATION (docs/SR_RADAR.md).
```

- **Context line** (information only, never a trigger): RSI(14) on 1h and 1d (Wilder), and the daily price against EMA50 and EMA200. No other indicator is used.
- **Debounce**: after a channel fires it is silent for 2 hours (configurable) and needs a real exit before the next touch. The log is read at start-up, so a restart does not repeat a recent alert.
- **Asia rule** (your rule: never trade Asia time): **assumed window 00:00 to 08:00 UTC** (Tokyo 09:00 to 17:00 JST; it also ends where the project's 08:00 UTC trading window begins; adjust with `--asia`). An alert whose bar falls inside it is still produced but marked `[MUTED: ASIA SESSION, INFO ONLY]`: terminal line and log only, no desktop notification, no Telegram dry-run message.
- **LATE**: if the machine slept and a touch is found more than 5 minutes after its bar closed, the message starts `[LATE: ...]` and is treated like a muted one (shown and logged, never notified).
- **Macro**: reuses the existing calendar (CPI, PPI, NFP, FOMC only). Inside a 30-minute window the message carries a `MACRO WARNING` line; it does not mute (your rule is Asia only). Outside the calendar's coverage the message says so.
- **Telegram**: `DryRunSender` only. The radar never reads a token, never builds a `TelegramSender`, and a test fails if it ever does.
- **Data problems** (feed down, Binance blocked): shown in the terminal and in the app banner, retried every cycle. The radar never crashes on a feed error.

### Further context indicators (recommended, NOT implemented)

At most two, in this order:
1. **ATR(14, 1h) relative to the channel width.** Tells whether the level is narrower than a normal hour of movement. If it is, a touch is likely to be pierced and swept (your own note: liquidity sweeps are common), so the stop belongs under the next support, not under this one.
2. **Volume on the touch bar against its 20-bar average.** A climactic bar into a level reads as capitulation or absorption; a thin drift into it reads as weak interest. Binance klines already carry volume, so this is cheap, but it needs a rolling baseline per channel and is left out until the first line has been used for a while.

## 6. The Channels tab

`Channels` in the app (GET only, existing strict Content-Security-Policy, SVG built with DOM calls, text inserted with `textContent`). It reads `data/alerts/radar/state.json` through `GET /api/channels` and refreshes every 15 seconds while the tab is open.

- A **market selector** (first box): Bitcoin or Gold. It asks `GET /api/channels?symbol=BTCUSDT|PAXGUSDT` (a fixed whitelist; anything else is a 400). The chosen market must have its own radar process running (`--symbol gold`), otherwise the tab says how to start it. A closed market shows "MARKET CLOSED (not a stale feed)"; gold shows the weekend note when spot gold is shut (section 12). No research is run on gold.
- Live price chart (15-minute candles, about 4 days) with the channels drawn as bands, colour by timeframe, label `tf tier score`.
- Toggles for 1D, 5D, 1W, 1M, 1Y and a **minimum score** slider (0 to 30).
- Click a channel (or a table row): timeframe, score (base plus confluence), pivots, touches, age, bounds, and where price is relative to it.
- A banner says whether the radar is alive (state file under 150 seconds old), whether the feed is healthy and whether the Asia window is active. Recent alerts are listed, muted ones tagged.
- Channels far from price are not drawn (the chart shows the last 4 days of range) but are always in the table.
- If the radar has never run the tab says how to start it. It cannot start, stop or configure anything.

## 7. The live cache and the holdout (decision D42, pending your confirmation)

Live levels need recent daily highs and lows. D29/D40 approved daily CLOSES only, for the regime flags. So the radar has its own cache, `data/alerts/radar/` (git-ignored): `daily_ohlc.csv` (Binance 1d candles since 2017-08-17, including days inside the sealed window 2025-10-01 to 2026-09-30), `state.json`, `alerts.jsonl`.

- Read only by the radar runner and the app's Channels tab. Research code is not meant to import or open it. `tests/radar/test_separation.py` is a **convention guard, not access control**. It checks that the LISTED research code (a fixed directory list: `src/backtester`, `explore`, `strategies`, `export`, `data`, `engine`, the research radar modules, and `scripts/` except `sr_radar.py` and `alerts.py`) does not import or name the cache: static import graph, a scan of short string constants for the cache paths, and a fresh interpreter that imports the research entry points and lists loaded modules. A runtime open-recorder checks that `study.load_dev` opens nothing under `alerts` (it covers that function only). Not caught: dynamic path building, code outside the list, other runtime paths, or deliberate access. Once I added an import to `touch.py` on purpose and three tests failed, as they should.
- No strategy metric, backtest or study is computed from it. The study (section 9) reads only `data/raw/binance` files for 2018-01 to 2025-09, chosen by file name, and drops any row at or after 2025-10-01 (tested).
- Honest limit, as for D29: the channels you see today contain pivots, touch counts and monthly/yearly candles made from sealed-period prices. That is an indicator read of the sealed window, not a strategy metric, but it is a read. The holdout unlock rule is unchanged. To revoke: delete `data/alerts/radar/` and say so; the radar then has no way to run.

## 8. Limits to keep in mind

- **Prices are Binance spot BTCUSDT, not the Vantage CFD.** Expect differences of tens of dollars (the repository already notes this for Coinbase); a single-pivot channel has zero width, so compare with MT5 before trusting an exact edge.
- Polling is about once a minute from 1-minute bars (highs and lows are kept, so a wick is caught, but you hear about it up to a minute or two late). A laptop asleep means no alerts; they are marked LATE on wake-up.
- The channel port is unvalidated (section 11). The 5D and 1W alignment and the per-timeframe settings are judgement.
- The bias line is a description of which side was touched, not a trade signal. Nothing here sizes a position or sets a stop.
- Binance can be unreachable from some networks; then the app banner shows the feed problem and nothing alerts.
- Not tried in a real browser, and the desktop notification was not fired on a real Mac in this build (unit-tested with a fake runner). UNVERIFIED until you run it.

## 9. EXPLORATORY study: do edge touches reverse more than random levels do?

Label: **EXPLORATORY**, descriptive, development data only (2018-01-01 to 2025-09-30, 4,065,934 one-minute bars, 2,829 daily candles). No strategy, no equity curve, no costs, **no ledger trial spent** (ledger before and after: 461 lines in this public copy, same SHA-256 `(old ledger sha, superseded by the public re-anchor)...`), the sealed holdout and the live cache untouched. Code `src/radar/study.py`, run `python3 -I scripts/sr_radar_study.py` (15 seconds, deterministic), full output `docs/research/sr_radar_study_output.txt`, numbers `docs/research/sr_radar_study.json`.

**Method (fixed before any outcome):** for each UTC day the channels known at 00:00 UTC are scored. A touch is produced by the same state machine the radar uses (1-minute bar ranges, 2-hour debounce). Outcome: the move from the close of the touch bar to the close 15, 60 or 240 minutes later, signed in the bounce direction (up after a support touch, down after a resistance touch), in basis points. **Matched random levels:** for every real channel and day, 3 controls with the same width and tier, placed at a random multiple (0.5 to 1.5) of the real channel's distance from the previous daily close, on a random side, using the same watch class and outcome code. A control is placed once, when its real channel first appears, and then persists with it, so zone state and the 2-hour debounce have the same lifecycle as the real channel (an earlier version rebuilt controls every day; that gave a different lifecycle, was found in review and fixed, and the study was re-run). Excess = real mean minus control mean. 95% intervals: bootstrap over calendar weeks (events in one week are not independent), 1,000 resamples. Cells with fewer than 30 real events are UNTESTABLE.

**Sample:** 3,613 real touches and 12,739 matched control touches (the ratio is not exactly 3 because controls are not touched at the same rate as real channels; MAJOR has 4 real but 458 control touches, so it is untestable and its interval is meaningless) on 2,516 days that had channels. Tier counts: WEAK 1,321, MODERATE 1,557, STRONG 731, MAJOR 4 (untestable). By timeframe: 1D 2,021, 5D 511, 1W 531, 1M 449, 1Y 101.

All hours, 60 minutes ahead (bps; the other horizons are in the output file):

| Group | n real | real mean | control mean | excess | 95% interval |
|---|---|---|---|---|---|
| all touches | 3,613 | +0.3 | +1.4 | -1.1 | -5.3 to +3.7 |
| WEAK | 1,321 | -0.3 | -0.3 | +0.0 | -6.1 to +6.5 |
| MODERATE | 1,557 | +2.3 | +3.2 | -0.9 | -8.7 to +7.6 |
| STRONG | 731 | -2.9 | +2.0 | -4.9 | -13.0 to +2.0 |
| MAJOR | 4 | untestable | | | |

The all-touch excess is +0.7 bps [-1.9, +3.6] at 15 minutes and -2.8 bps [-9.9, +4.3] at 240 minutes. Non-Asia hours (08:00 to 24:00 UTC), all touches: +1.9 [-1.5, +5.6], -1.3 [-6.5, +4.6], -3.2 [-12.0, +5.5] at 15, 60, 240 minutes; the full tables are in the output file.

**Plain-English result (a null):** in development data, price did **not** reverse after touching a channel edge detectably more often or further than after touching a random level of the same width at a similar distance. All-touch estimates are within a few basis points of zero with intervals that include zero at every horizon. Higher tiers did not do detectably better than lower ones: STRONG has the lowest point estimates (-6.0 bps [-11.7, -0.9] at 15 minutes is the one testable cell whose interval excludes zero, and it is on the wrong side for a bounce idea; at 60 and 240 minutes it includes zero). 5D and 1W at 15 minutes are +5.6 [-0.6, +11.3] and +5.2 [-0.9, +11.4]: suggestive at most, and one of 51 overlapping cells. MAJOR cells (4 real events, interval spuriously narrow) are meaningless. The earlier version of this study (daily-rebuilt controls) showed all-touch excesses of -1 to -7 bps; fixing the control lifecycle moved them toward zero, which is a reminder that these few-bps differences depend on the control design.

What this does and does not say:
- It tests a mechanical rule at 15 to 240 minutes after the first touch of the edge, on BTC, 2018 to 2025. It does **not** test your discretionary use: macro thesis, waiting for a sweep and a reclaim, laddering into stronger supports, the 1:1.5 risk plan, or holding for hours to days.
- There are 51 cells (12 groups and 5 non-Asia groups, 3 horizons) and they overlap heavily (the same events), so one or two would look "significant" by chance; one (STRONG, 15 minutes, negative) did.
- The control mimics distance and width, not the way real levels sit on former extremes. A different control could give a different excess. No costs are included (about 3 bps round trip, UNVERIFIED), which would only make a small positive excess smaller.
- The tier thresholds, weights and per-timeframe settings were chosen from score and pivot-count distributions before outcomes were computed. That is a producer claim: nothing independently timestamps it (the code was not committed between those steps), so treat it as unaudited. The control design was revised once after review (see Method); no tier, weight or setting was changed after seeing outcomes.
- Absence of evidence at these horizons is not evidence that levels are useless to you; it means the radar should be read as **a map with alarms, not as an edge**. Any claim of an edge would need its own pre-registered test (Tier 2) and the usual gates.

## 10. Tests

`python3 -m unittest discover -s tests/radar -t .` (about 6 seconds) and `tests/app/test_channels.py`. They cover: candle alignment and brute-force aggregation, closed-candle and prefix invariance, outage tolerance, the port's self-check, per-timeframe settings, channel prefix invariance across timeframes, score symmetry and determinism, RSI against Wilder's published example, touch from above and below as mirror images, debounce and restart, the Asia window (including wrap and end-exclusive), LATE handling, the fake-feed radar loop (terminal, notification, Telegram dry-run only, state file, daily cache, feed failure), the separation proofs, the study's development-only guard, determinism and no-look-ahead, and the endpoint (validation, bounds, gates, GET only).

Multi-symbol additions (D43): `tests/radar/test_symbols.py` (symbol config, weekly open/closed windows, feed URL per symbol, per-symbol folder and debounce restore, two-decimal gold text, closed-market handling, per-symbol Asia and LATE, the `--symbol` option), the extended `tests/radar/test_separation.py` (the new modules and folders are inside the guard) and the symbol cases in `tests/app/test_channels.py`.

## 11. TradingView validation checklist (you supply a screenshot)

Not done in this build: no TradingView export was available, so equality with the indicator is **UNVERIFIED**. To check it:

1. In TradingView open `BINANCE:BTCUSDT`, timeframe **1D**, add "Support Resistance Channels" by LonesomeTheBlue with its defaults (Pivot Period 10, Source High/Low, Maximum Channel Width 5, Minimum Strength 1, Maximum Number of S/R 6, Loopback 290).
2. Run `python3 -I scripts/sr_radar.py --channels --tv-defaults` and compare the 1D rows with the chart: each channel's bottom and top (within a few dollars of the exchange feed), and the six-channel selection. The `strength` column is the port's number; the indicator does not print it, but the channels it keeps and their order should match.
3. Compare 5D and 1W the same way (TradingView timeframes **5D** and **1W**; they need at least 300 candles, which BTC has). Check that the candle boundaries match (5D alignment and the Monday start of weeks are the assumptions to confirm) and that TradingView shows the same high and low for a recent 5D candle as `candles.py` builds.
4. 1M and 1Y cannot be matched exactly: TradingView needs 300 candles and its pivot period minimum is 4, so use the screenshot only to check that the channels sit on the obvious monthly and yearly pivot highs and lows. `--channels` (without `--tv-defaults`) prints what the radar uses.
5. Remember the indicator only recalculates when a new pivot is confirmed; a channel set that looks stale on both sides is expected.
6. Note differences (a missing or extra channel, a shifted edge) and the date of the last daily candle. A mismatch on 1D with the defaults is a bug in the port; send the screenshot and `--channels --tv-defaults` output.

## 12. Markets (gold and Nasdaq; decision D43)

**LIVE INDICATOR ONLY on every market except BTC's existing study.** No strategy study, backtest or research use of gold or Nasdaq data exists or is allowed here. No sealed holdout exists for them (work item M, `docs/MARKETS_PLAN.md`, is not started). The separation guard of D42 covers the new folders (`data/alerts/radar/<symbol>/`), and its tests were extended. The channel scoring, the tier weights and the multi-timeframe settings are exactly the BTC ones; they were judged on BTC and never looked at on gold. Nothing here says gold levels behave like BTC levels.

### 12.1 Feed research (2026-11-24, about 14:15 to 14:25 UTC, real calls from this Mac, no keys)

Everything below was tested once, by hand, on a Tuesday afternoon (UTC). A single probe shows nothing about reliability over weeks. Delays were measured as "newest 1-minute bar's open time against the wall clock".

| Candidate | What worked | Delay | History | Session | Verdict |
|---|---|---|---|---|---|
| Binance spot `PAXGUSDT` (api.binance.com, same host and code as BTC) | HTTP 200 for 1m and 1d klines | newest forming bar opened 12 to 15 s earlier; my clock was 0.11 s from Binance server time | daily from 2020-08-28: 2,279 candles through 2026-11-23, no missing day (checked: contiguous UTC days) | trades 24/7; Saturday 12:00 UTC had 60 of 60 minutes with volume | **USED for gold.** It is a gold-backed TOKEN, not spot gold (caveats below). |
| Binance spot `XAUUSDT` | HTTP 400 "Invalid symbol" | | | | does not exist |
| Binance futures `XAUUSDT` (TradFi perpetual, fapi host) | HTTP 200, 1m works | real time | daily from 2025-12-11: 349 candles | trades at weekends | not used: under a year of history (no useful 1M or 1Y channels), a perpetual with funding, a second host to wire |
| Binance futures `QQQUSDT` (TradFi perpetual) | HTTP 200 | real time | daily from 2026-04-06: 233 candles | traded on a Saturday | not used for Nasdaq: the price is the QQQ ETF in dollars (last close 639.22, not NAS100 points near 26,000), 7.5 months of history, a weekend-trading perpetual |
| Yahoo `GC=F` (COMEX gold future) | HTTP 200 with a plain User-Agent | newest 1m bar 10.2 minutes old (about 10 minutes delayed) | `period1=0` gives 6,668 daily rows from 2000-08-30 | near-24h futures | not used (delay, unofficial, roll gaps; below) |
| Yahoo `XAUUSD=X` | HTTP 404 "No data found, symbol may be delisted" | | | | does not work |
| Yahoo `NQ=F`, `MNQ=F` (Nasdaq futures) | HTTP 200 | newest 1m bar 10.1 and 10.0 minutes old | NQ=F 6,655 daily rows from 2000-09-18; MNQ=F 1,907 from 2019-05-03 | near-24h, closed at weekends and in a daily break (hours not verified by me) | not used (below) |
| Yahoo `^NDX` (Nasdaq-100 index) | HTTP 200 | market was closed at the probe (14:16 UTC, before the 14:30 open): newest 1m bar 21:00 UTC the previous day. Live delay UNVERIFIED | 10,367 daily rows from 1985-10-01 | cash session only (09:30 to 16:00 New York) | not used (below) |
| Stooq (`stooq.com`) | `/q/l/` returned HTTP 404; the daily CSV URL returned a JavaScript proof-of-work challenge page instead of data | | | | unusable from a script |

Quirks found in the Yahoo chart endpoint (all would need handling, none is handled):
- `range=max` with `interval=1d` silently returned only about 270 coarse rows; real daily history needs `period1=0&period2=<now>`.
- Daily bars of futures are stamped at 04:00 or 05:00 UTC (midnight New York) and of `^NDX` at 13:30 or 14:30 UTC (the cash open), not at UTC midnight. The radar's candle builder requires UTC-midnight days.
- Weekends and exchange holidays are simply absent (gaps of 3 and 4 days). The radar's 5D, 1W and 1M builders drop any period with a missing day, so every period with a weekend would be dropped. They would need a market calendar first.
- Some daily rows carry nulls (83 of 6,668 for `GC=F`).
- `GC=F` and `NQ=F` are continuous contracts: the roll from one contract to the next puts a gap in the series that would draw as a false level. Not handled.
- 1-minute bars: `range=8d` worked and returned about 10,600 bars (about 7 trading days).

Licence and terms (UNVERIFIED, from web search 2026-11-24, I did not read the legal text myself):
- Yahoo has no official public API for this endpoint. A secondary source says Yahoo's API terms prohibit automated collection by means other than Yahoo's own APIs and that access can be limited at its discretion; the `yfinance` project describes its own use as research, education and personal. I could not confirm whether a personal alert script is allowed. Treat it as not licensed.
- Binance serves its public market-data endpoints without a key. I did not read its terms. The radar makes about 3 requests a minute.

### 12.2 Gold: what is implemented, and what it is not

`python3 -I scripts/sr_radar.py --symbol gold` runs the same radar on Binance `PAXGUSDT`. Cache: `data/alerts/radar/PAXGUSDT/` (daily candles, `state.json`, `alerts.jsonl`; git-ignored; BTC keeps `data/alerts/radar/` itself, nothing moved). Prices print with two decimals (BTC with none). Alerts say `PAXGUSDT`, the desktop notification says `GOLD`. Asia mute is 00:00 to 08:00 UTC, the same as BTC (your rule; configurable with `--asia`, and per symbol in `src/radar/symbols.py`). A bar is LATE after 5 minutes, as for BTC.

What it is NOT:
- **Not spot gold and not Vantage XAUUSD.** PAXG is a token backed by physical gold, priced on a crypto order book. In the same minute (14:10 UTC) PAXG closed 5.68 dollars (0.16 percent) below the COMEX future, which itself carries its own premium to spot. Expect tens of cents to several dollars of difference against MT5; check an edge against MT5 before relying on it. Secondary reports say the premium or discount can be much larger at weekends (one report of a 20 percent Saturday spike in April 2024; UNVERIFIED).
- **It trades while spot gold is shut.** Saturday and Sunday candles are real PAXG trades, thin, and they feed the daily highs and lows of Friday-to-Monday channels. That is "market closed" for the thing you trade (Vantage gold), but not for the feed. The radar keeps polling and marks it: from Friday 22:00 to Sunday 23:00 UTC (an approximation; holidays and daylight-saving shifts are not modelled) alerts get an extra line "Spot gold is closed now: ...", and the Channels tab shows the same note. It does not mute them.
- **Short history.** 6.2 years of daily candles: only one 1Y channel (a single pivot), few 1M channels. BTC has 9 years. Higher-timeframe levels on gold rest on much less.
- The per-timeframe settings and the tier cut-offs were chosen on BTC. A gold tier means "the same arithmetic gave this score", nothing more.
- Evidence tier INFORMATION, as for BTC. The BTC study (section 9) does not transfer: a gold study would need its own pre-registered plan and sealed holdout.

### 12.3 Nasdaq: NOT implemented, and why

No feed met the bar "free, key-less, reliable, about one-minute live, with daily history in index points":
1. The only sources with NAS100 levels (`NQ=F`, `MNQ=F`, `^NDX`) are the Yahoo endpoints. They are unofficial and undocumented, their terms probably do not allow this use, and the futures are about 10 minutes delayed (measured). Your entry rule is the first touch; a touch alert ten minutes late is not that rule.
2. Using them needs real work that I did not do because of point 1: a market calendar for the candle builder (weekend and holiday days), New York day alignment, futures roll handling, session and daily-break hours, and a different late limit.
3. The one real-time Nasdaq-linked Binance product (`QQQUSDT`) is in ETF dollars with 7.5 months of history.
4. The traded instrument is the Vantage NAS100 CFD, not a futures or an ETF price. Levels from any other price source would need an offset check against MT5.

What would change this: an MT5 export of NAS100 (history and live, from the broker you trade on), or a licensed real-time feed. The symbol machinery supports it: a symbol has weekly closed windows (`feed_closed` stops polling and the tab says "market closed", not "stale feed", and tells when it reopens), its own decimals, Asia window and late limit. A "closed" claim is not blindly trusted: if the last price is older than the longest closure of that symbol plus one hour, the radar distrusts the schedule, polls anyway and shows a warning (state `closedOverride`); the tab also shows the last price age and flags a closed market whose price is over 3 days old. That closed-market path is tested with a made-up symbol; no real symbol uses it today, so it has never run against a real closed market.

### 12.4 Boundary (D43)

Same as D42, extended: the symbol module (`src/radar/symbols.py`) and every cache folder under `data/alerts/radar/` are read only by the radar runner, the radar service and the app view. `tests/radar/test_separation.py` now also checks that no research file names a live-only market (`PAXG`) or a symbol folder, that every symbol folder is inside `data/alerts/radar/` and git-ignored, that no unknown folder sits there, and that the research radar modules do not import the symbol config. It is a convention guard, not access control (limits as in section 7). The ledger was not touched (461 lines in this public copy, SHA-256 starts (old ledger sha, superseded by the public re-anchor)ed7e before and after).
