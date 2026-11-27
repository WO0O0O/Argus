# R5 - NautilusTrader evaluation for this project

Scope: read-only review of a local clone of nautilus_trader (docs, manifests, listings). Nothing was installed or run. Tags: [V] verified in a repo file, [D] stated in docs only (not executed), [U] unverified.

## Verdict

Option A: keep our engine and borrow ideas. Revisit B (second engine for live parity) only if execution moves beyond Telegram alerts. Do not migrate (C). Do not ignore it (D) entirely, because its docs are a good design reference.

## 1. Licence [V]

- `LICENSE` is GNU LGPL v3 (29 June 2007). The copy at `python/LICENSE` is also present.
- Importing it as an unmodified dependency from a private repo is fine. We can keep our code proprietary. We must not block users from relinking or replacing the library. This matters little for a private tool that is never distributed.
- Copying or vendoring its source files into our repo makes those files LGPL. Modifications to them must stay LGPL if we distribute them. Private use only, with no distribution, carries no practical obligation. The risk is accidentally mixing code into a shared app later.
- `TRADEMARK.md`: "NautilusTrader", "nautilus_trader" and the logo are registered marks of Nautech Systems Pty Ltd. We may not use them as a prefix in a project, package or registry name. Forks and wrappers must state their relationship honestly and carry a disclaimer.
- `CLA.md` applies only to contributions. This is not legal advice. I have not read the full LGPL application rules for Python or Cython.

## 2. Architecture and build burden

- Layout [V]: `crates/` holds about 25 Rust crates (core, model, data, execution, risk, portfolio, backtest, live, persistence, indicators, network, adapters/*). `python/nautilus_trader/` is the Python layer, with a compiled `_libnautilus` extension. Docs for the event-driven kernel, MessageBus, cache, actors, data and execution engines are in `docs/concepts/` (architecture.md, message_bus.md, cache.md, actors.md).
- Version [V]: `python/pyproject.toml` has `2.0.0rc8`. This is a release candidate of a v2 rewrite toward a Rust-native core, and `MIGRATION_V2.md` exists. The 1.x Python/Cython API differs, so most blog posts and tutorials are stale.
- Python [V]: `requires-python = ">=3.13,<3.15"`. Our 3.14.3 is inside the range and `docs/getting_started/installation.md` lists 3.13-3.14.
- macOS [D]: wheels exist for macOS ARM64 (macOS 15+), installed with `uv pip install --pre nautilus_trader`. A Rust toolchain (pinned at 1.99.0 in `rust-toolchain.toml`) is only needed to build from source.
- Not checked: whether a 3.14 macOS wheel is actually published on PyPI today [U]. The effort is likely a pip install into a separate venv, which this task forbade running.
- The repo's own `uv.lock` and `exclude-newer` policy mean source checkout and wheel installs behave differently.

## 3. Backtest model

- Bar vs tick [D]: it supports bars, quotes, trades and order books (`docs/concepts/data/`). With bar-only data it simulates an OHLC path inside each bar (`backtesting/bar-execution.md`). The docs call the adaptive high/low ordering "a deterministic heuristic, not a reconstruction".
- Look-ahead [D]: the docs rely on `ts_init` timestamp discipline. Bars must have `ts_init` at the bar close. The docs warn that the engine processes the next bar's open before dispatching it, and that using the current bar's open in `on_bar` introduces look-ahead. This is convention plus a warning. We have no evidence of a structural closed-bar-view guarantee like ours.
- Fills and latency [D]: `fill-models.md` describes DefaultFillModel, BestPriceFillModel, `prob_fill_on_limit` and `prob_slippage`. A latency model queues submits, modifies and cancels (`execution-flow.md`).
- Fees and margin [D]: venues take a `fee_model` (for example `MakerTakerFeeModel`), with maker and taker rates. Account types are CASH, MARGIN and BETTING. Margin accounts default to `LeveragedMarginModel`, with `StandardMarginModel` as the alternative (`accounts-and-margin.md`).
- Gaps against our needs [U]: I did not find a CFD instrument with spread, overnight swap, Vantage-style stop-out level or a very high leverage tier. Our `costs.py` and margin/stop-out model would need to be rebuilt as custom models or as a custom instrument. Multi-timeframe: internal bar aggregation exists (`bar-execution.md` has a section on it), so 1m to 5m, 15m and 1h is supported. Confirm the details before relying on it.
- Holdout lock and trial ledger: not found. A grep of `docs/concepts` for holdout and ledger returned nothing. Our sealed holdout and hash-chained ledger have no equivalent, so they would sit on top of Nautilus in any option.

## 4. Data layer

- `docs/concepts/data/catalog.md`: `ParquetDataCatalog` writes Parquet files, with a Rust DataFusion query engine and object-store backends [D]. Bars, ticks and quotes are typed objects with price/size precision metadata.
- Ingestion [D]: `docs/how_to/loading_external_data.py` shows CSV to catalog for histdata quote ticks. Our Binance 1m CSV or Parquet needs a loader that builds `Bar` objects (fixed-point prices, `ts_event` and `ts_init`, `ts_init` at close) and an instrument definition. This is feasible, with modest effort. The catalog schema is a design reference for our own Parquet layout.

## 5. Live and MT5

- Official adapters in `crates/adapters/` [V]: architect_ax, betfair, binance, blockchain, bybit, coinapi, coinbase, databento, deribit, derive, dydx, hyperliquid, interactive_brokers, kraken, lighter, okx, polymarket, sandbox, tardis.
- There is no official MT5 or Vantage adapter [V]. `ADAPTERS.md` lists community entries (`mt5-connector` by aulekator, `tickerall-nt-community` as a market-data-only MT5 adapter). Quality, maintenance and licensing are unverified [U]. Listing is explicitly not endorsement.
- MetaTrader's Python API is Windows-only. That is background knowledge [U], not repo-derived. A Mac would need a Windows VM or bridge regardless of engine.
- Paper trading: a `sandbox` adapter exists [V], and live-node reconciliation is documented in `docs/concepts/live.md` [D].

## 6. Visualisation

- Built in [D]: Plotly tearsheets as self-contained HTML (`docs/concepts/visualization.md`, code in `python/nautilus_trader/analysis/tearsheet.py`, `themes.py`). They need the `visualization` extra (pandas, plotly, kaleido). There is also a reports module (`docs/concepts/reports.md`) for orders, fills and positions as DataFrames.
- There is no web UI or live-monitor dashboard [U]. I only found tearsheets and reports.
- Consumable by a Next.js frontend: Parquet, DataFrame to JSON/CSV exports, and static HTML in an iframe. Candlestick charts with SR overlays would still be our own work, for example lightweight-charts. That is outside this research.

## 7. Strategy API, indicators, stability

- Strategies subclass `Strategy` with `on_bar`, `on_start` and similar callbacks, plus an event-driven order API (`docs/concepts/strategies.md`) [D]. There are built-in indicators, mostly Rust-backed (`crates/indicators/src/`: average, momentum, volatility, ratio). Our SR-channel logic can be ported as a custom indicator or as plain Python inside `on_bar`. The port is feasible.
- Learning curve: steep for a solo non-specialist. It brings a MessageBus, cache, actors, OMS types, an instruments model and config objects. Most of that is irrelevant to a 1m SR mean-reversion study.
- Stability: v2 is `rc8`, still releasing candidates [V]. `RELEASES.md` shows the next release as "TBD" and lists breaking changes at rc8. `git tag` shows rc5 to rc7, so the cadence is active and fast. API churn is a real maintenance risk for a solo maintainer. The Rust and Python surface is large.
- `AI_POLICY.md` and `CLAUDE.md`/`AGENTS.md` exist in the clone. I did not read them.

## 8. Options

| Option | Pros | Cons | Rough effort |
|---|---|---|---|
| A. Keep our engine, borrow ideas | Keeps leak-proof views, holdout, ledger and 253+ tests. No dependency risk. | We maintain everything, including the visual layer. | Days per borrowed idea |
| B. Wrap Nautilus as a second engine | Cross-check of results. Possible live parity later. | Must rebuild the CFD cost and margin model. Needs a bar adapter and a custom instrument. No MT5 adapter. rc API churn. | 2-4 weeks, mostly the cost and margin port [U] |
| C. Full migration | Mature kernel, tearsheets, catalog. | Loses our guarantees unless reimplemented. Fits CFD/Vantage poorly. High learning cost. | Months |
| D. Ignore | Zero cost. | Loses a free design reference. | None |

Ideas worth borrowing (A):
- Explicit `ts_event` vs `ts_init` and a rule that bar timestamps are close times.
- Fill-model plug-ins: probabilistic limit fills and slippage, and an adaptive OHLC path as a stress variant.
- A latency queue for order submissions.
- A fee model attached to the venue.
- Parquet catalog layout with precision metadata.
- Tearsheet chart registry and themes as a spec for our results browser.
- Reconciliation and event-sourcing concepts, for later live work.

Recommendation: A. The project has stdlib-only guarantees (closed-bar views, sealed holdout, trial ledger) that Nautilus does not appear to offer. The target broker has no official adapter. The end state is Telegram alerts with no execution. v2 is still a release candidate. Spend effort on our own visual layer and shared Parquet/JSON outputs for a separate app.

What would change it:
- A tested, maintained MT5 bridge, or a move to a Nautilus-supported venue (for example Binance/Bybit perpetuals instead of Vantage CFDs).
- A decision to run live execution.
- A stable v2.0.0 final.
- Our engine's speed becoming a bottleneck on 8 years of 1m data.

Follow-up experiments (not run now):
1. In a throwaway venv, check whether `uv pip install --pre nautilus_trader` works on 3.14.3 macOS ARM64.
2. Load a 1-week Binance 1m slice into a catalog, run a trivial strategy, and compare fills against our engine on the same signals.
3. Test whether the next-bar-open look-ahead warning can be triggered deliberately, and compare with our closed-bar views.
4. Prototype the Vantage CFD cost and margin model as a custom model, and measure the effort.
5. Inspect the community `mt5-connector` code for licence, activity and Windows dependence.

## 9. Combination cautions

- Share data formats only (Parquet bars, JSON results, trial-ledger JSONL, PNG/HTML tearsheets). Do not copy Nautilus code into this project.
- Treat trading data as read-only inside any web UI. No credentials, no broker keys, and no path from the UI to execution code or `src/risk/`.
- If Nautilus is ever installed, keep it in its own venv and process, behind its own LGPL boundary, and avoid the name in our package names.

## Not verified

- Wheel availability on PyPI for 3.14.3 and the actual install behaviour.
- Runtime behaviour of any claim above. All [D] items come from docs, not execution.
- CFD, swap and stop-out support in the instrument model.
- The details of internal bar aggregation, the quality of the MT5 community adapters, and whether 3.14 free-threading has any bearing.
- No performance claims are made. The README marketing claims were not read.

