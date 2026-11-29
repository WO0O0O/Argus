# Argus

Argus, the hundred-eyed watchman. A local BTC trading cockpit that watches charts, news, order-flow pressure and support/resistance channels so the trader does not have to. It is decision support, not an auto-trader: it cannot place orders and has no broker connection.

![Chart](docs/img/chart.png)

**How to use it day to day: [docs/GUIDE.md](docs/GUIDE.md).**

## What it does

| Area | What you get |
|---|---|
| SR channel radar | Support/resistance channels from daily to yearly timeframes (a stdlib port of the LonesomeTheBlue method), scored by strength and confluence, with adaptive zones on the chart and edge-touch alerts. |
| GEX | Dealer gamma exposure levels computed from the public Deribit option book, drawn on the chart. |
| Pressure pane | Cumulative volume delta (Binance taker flow), Coinbase premium, open-interest change and funding, as a chart pane with optional pop-ups. |
| Reach probability | A model estimate of how likely price is to touch each level within 1 h, 4 h and 24 h, next to the recent observed rate. |
| News | Google News RSS, deduplicated and tagged, ranked into a front page. A sandboxed LLM scorer rates each headline for likely BTC impact, with a keyword-rule fallback, and the app reports its hit rate against the base rate so you can see whether the scores are worth anything. |
| Strategies | Spec sheets for each strategy (thesis, entry, stop, exits, invalidation) with a live check of each condition against current data. |
| Replay | Practice on real historical candles revealed bar by bar, with stop-first fills and a cost model. A rule mode runs one rule-based strategy and counts every variant tried. The sealed holdout year is never served. |
| Big news and news history | Only big stories reach the chart: magnitude 3, or the scheduled CPI/FOMC release itself; stories about one event are grouped. A stored study of 2020 to 2025 CPI and FOMC releases and curated events shows how far BTC moved after each. |
| Quant lab: Monte Carlo | Re-orders a list of trade results thousands of times to show the fan of account paths, drawdown, ruin odds and losing streaks. |
| Quant lab: regimes and forecast | Hourly Markov regimes (trend up, trend down, range, high volatility) as a band on the chart, the transition table and a forecast checked against a no-skill baseline. |
| Quant lab: session clock, size helper, volume profile | Typical swing per UTC hour, a lots calculator (example risk ceiling, display only) and a volume profile with confluence on SR channels. |
| Quant lab: strategy by regime grid | Four simple strategies split by regime, after costs, with intervals. |
| Research bench | A 1-minute backtester, a trial ledger and three pre-registered searches. See below. |

| News | Strategies | Replay |
|---|---|---|
| ![News](docs/img/news.png) | ![Strategies](docs/img/strategies.png) | ![Replay](docs/img/replay.png) |

![Quant lab: regimes and forecast](docs/img/quant.png)

![Quant lab: momentum test and strategy grid](docs/img/quant_grid.png)

![Quant lab: Monte Carlo](docs/img/quant_mc.png)

## Architecture

```mermaid
flowchart LR
  subgraph PUB["Public data, no keys"]
    BN["Binance klines, OI, funding"]
    CB["Coinbase"]
    DR["Deribit options"]
    GN["Google News RSS"]
  end
  PUB --> SRC
  subgraph SRC["src: pure Python, stdlib only"]
    RAD["radar: SR channels"]
    GEX["gex"]
    PRS["pressure"]
    RCH["reach"]
    NWS["news"]
    NI["news_impact: scorer"]
  end
  NI -. "sandboxed claude -p, no tools" .-> LLM["Local Claude CLI"]
  SRC --> APP["app/server.py: GET-only JSON API plus static UI"]
  APP --> UI["Browser, 127.0.0.1"]
  subgraph BENCH["Research bench"]
    HO["sealed holdout pin"] --> BT["backtester"]
    BT --> LED[("hash-chained trial ledger")]
  end
  RAD --> REP["replay"]
  BT --> REP
```

Everything is Python standard library on the server and plain JavaScript (plus two vendored chart libraries) in the browser. No build step, no package install.

## The research discipline

The backtester came with rules meant to stop self-deception, and they were enforced in code:

- **Sealed holdout.** The last twelve months of data (2025-10-01 to 2026-09-30) are pinned by hash and unreadable by research code. Unlocking needs an explicit, recorded step.
- **Pre-registered trial ledger.** Every configuration that runs is appended to a hash-chained ledger, with an anchor file that detects truncation. Search plans are hashed before the first run, and the run scripts refuse to start if the plan changed.
- **Trial counting.** Results are corrected for the number of trials with the deflated Sharpe ratio, plus matched random-gate controls and leave-one-year-out checks.
- **Costs and separation.** Live-side code (radar, news, journal) cannot be imported by research code, and tests enforce it.

Outcome: 459 counted trials across three searches (207, 126, 126), and no candidate strategy was found. The public ledger file has 461 lines: those 459 runs plus two search-plan registration events (one informational replay row from the private original was removed and the chain re-anchored; see `docs/README.md`). The best result, an unconditioned 2-hour bounce, passed three of four gates and failed deflation; its excess over an equal-exposure BTC hold was indistinguishable from zero. The decision log (`docs/DECISIONS.md`) and the phase documents under `docs/` show the whole path, including the null results. The app is for context, not for a claimed edge.

The news history and Quant lab studies (decisions D56 to D59b) were descriptive, ran on a fixed allowed year and spent no trials. The honest headline results:

- **No simple rule made money after costs.** Every "all regimes" row of the strategy-by-regime grid is negative (about -0.16R to -0.19R per trade at 3 bps a side). Two high-volatility cells are slightly positive, with intervals spanning zero, which is what chance looks like among 20 cells.
- **Session momentum:** no evidence that the first hour predicts the last.
- **High-confluence SR channels:** no evidence they bounce more than others (too few cases to say).
- **CPI and FOMC change the size of the move, not the direction.** Bars at those releases are bigger than a normal bar at that hour, mostly at 1 and 4 hours.
- **Regimes persist.** The regime forecast beats a no-skill guess mostly because regimes tend to stay the same, and the rules were seen on that same year, so it is not out-of-sample.

## Security model

- Standard-library HTTP server bound to 127.0.0.1 only.
- GET only for data, strict whitelisted parameters, strict Content-Security-Policy, no inline script, text inserted with `textContent` (never `innerHTML`).
- Host and Origin gate on every request; the page-started backtest switch is off unless you create `config/RUNS_ENABLED.txt`.
- The news scorer runs the local `claude` CLI with no tools, from an empty temporary directory, a scrubbed environment, a rate limit that fails closed, and strict output validation. A malicious headline can at worst produce a wrong score.
- No credentials in the repository. Telegram alerts (optional, dry-run by default) take their token from environment variables (`scripts/run_alerts_live.sh` can load them from the macOS Keychain), never from a file.

## Quickstart

Requires Python 3.9+ (standard library only). Tested on macOS; the launcher uses `curl`, `lsof` and `open`.

```
git clone https://github.com/WO0O0O/Argus.git
cd Argus
python3 -B -I app/server.py --port 8765
# open http://127.0.0.1:8765/
```

Or use the launcher, which also starts the SR radar, pressure watcher and news-impact worker (`sh scripts/trade.sh --print` shows the plan without running it; `--no-news-impact` skips the LLM scorer):

```
sh scripts/trade.sh
alias trade='sh "/path/to/Argus/scripts/trade.sh"'     # optional, put in your shell profile
```

The Chart and News tabs fetch public market data on demand. The Replay tab needs historical candles: run `python3 -I scripts/fetch_binance_history.py` (and `scripts/fetch_public_data.py` for the Coinbase file) first; they download into `data/raw/`, which is git-ignored.

## Tests

```
python3 -B -W ignore -m unittest discover -t . -s tests
```

About 1,580 tests, no network. A few tests that need the downloaded data in `data/raw/` skip themselves when it is absent.

## What is not in this repository

Personal trade history, the owner's private playbook, a third-party video transcript and the journal data were left out. The cost profile (`config/cost_profiles.json`) was measured from a real retail CFD account whose data is not included, so its figures are marked UNVERIFIED and cannot be re-derived here. Documents that are sha256-pinned are kept byte-for-byte and may contain original agent role names; see `docs/README.md`.

## Disclaimer

Not financial advice. Research and decision support only. Argus places no orders and connects to no broker. Trading leveraged products can lose more than you deposit.

## Credits

- [Lightweight Charts](https://github.com/tradingview/lightweight-charts) by TradingView, Apache-2.0 (vendored, licence in `app/static/vendor/`).
- [lightweight-charts-drawing](https://github.com/deepentropy/lightweight-charts-drawing) by deepentropy, MIT (vendored).
- Support/resistance channel method: LonesomeTheBlue, "Support Resistance Channels" for TradingView (MPL-2.0; the reference source in `pine/` keeps its header, and `scripts/sr_channels.py` is a Python port of it, so that one file is also distributed under MPL-2.0).
- GEX approach: method credit to Edge-GEX-Lab; no code taken.

## Licence

MIT, see `LICENSE`.
