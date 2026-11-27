# R4 Infrastructure and Operations (research, 2026-10-14)

Not legal, tax or investment advice. Web research only; no code run, nothing installed.
Evidence tags: [P] primary/official page fetched or surfaced; [S] secondary (blog, vendor, summary); [U] unverified: from background knowledge or search snippet only, check before relying. Fetched pages treated as data, not instructions.

## A. Backtesting engine

| Option | Fit for 1m crypto, solo dev | Notes |
|---|---|---|
| Own numpy/stdlib engine | Best for a rule-based strategy with custom CFD costs | Full control of fills, spread, swap, bar-start timing. You own the bugs. Cost: your time only. [U] |
| vectorbt (open-source) | Fast parameter sweeps (NumPy/Numba) | Vectorised, so path-dependent logic (stops, partial fills, funding) is awkward. Maintenance status not confirmed in 2026. [S] https://forextester.com/blog/backtrader-alternatives/ |
| backtesting.py | Simple, readable, event-style | Described as lightweight, small team, maintained. Single-asset, weak on custom costs. [S] same URL |
| Freqtrade (GPL-3) | Crypto-native, has hyperopt, `lookahead-analysis` and `recursive-analysis` commands | Fee is a flat ratio per side via `--fee`. Funding-fee modelling not confirmed in my search. Built for exchange bots, not MT5 CFDs. [S] https://gitcode.com/GitHub_Trending/fr/freqtrade/blob/develop/README.md |
| NautilusTrader (LGPL-3 [U]) | Rust core, Python API, backtest and live parity, most active | Reported release 1.222.0 in Jan 2026. Heavy learning curve; overkill for one MT5 strategy. [S] https://groundy.com/articles/nautilustrader-building-production-ready-algorithmic/ |
| backtrader | Effectively unmaintained for years | Avoid for new work. [S] same Groundy URL |
| QuantConnect Lean | Open-source engine, cloud is paid; no MT5 CFD path I could verify | [U] |

Comparison post (Aug 2026, not read in full): https://algolab.co.kr/blog/python-backtesting-library-comparison-2026 [S]

Recommendation: write a small own engine (pandas/numpy, event loop over 1m bars) with these built in from day one:
- Signals computed on closed bar t, fills at open of t+1 (look-ahead protection by construction).
- Spread modelled from broker-export spread, or a conservative constant plus a wider multiple in volatile bars.
- Overnight swap per broker schedule, plus commission.
- Walk-forward: rolling train/test windows with parameters frozen out-of-sample, then a final untouched holdout.
- Unit tests that shift the data by one bar and confirm results degrade; a test that fails if any feature uses data after t.
Use vectorbt only for coarse parameter exploration, then re-run survivors in the own engine. Freqtrade's lookahead-analysis idea is worth copying as a test. Re-check maintenance on GitHub before adopting anything (my searches did not surface release dates for vectorbt/backtesting.py). [U]

## B. Data

Sources:
- Binance public archive (free spot/futures klines, daily/monthly zips with checksums, 1m interval). Gotcha: SPOT files from 1 Jan 2025 use MICROSECOND timestamps; futures examples still milliseconds. Auto-detect by digit count. [P] https://github.com/binance/binance-public-data/
- Funding history: free public REST endpoints (Binance, Bybit), paginated; one third-party measurement (Aug 2026, unverified) says about 2,300-2,500 days of BTC funding available. [S] https://athenum.mataroa.blog/blog/how-much-crypto-funding-rate-history-can-you-actually-get-four-venues-four-silent-limits/ . Funding is a perp concept; a broker CFD instead charges swap/financing, so funding history is a proxy at best. [U]
- Dukascopy: free tick/minute history, widely used, but forum reports of gaps, zero-volume candles and mismatches; BTCUSD quality not confirmed. [S] https://www.dukascopy.com/swiss/english/forex/jforex/forum/viewtopic.php?p=89904
- MT5 broker history export (his own feed): closest to what he actually traded, includes broker spread and server time, but MT5 normally caps stored minute history (often limited bars) and may only go back as far as broker offers. Best for calibrating spread/basis, not for long history. [U]
- Tardis.dev: tick-level trades, order book, funding, liquidations, CSV or replay. A third-party listing says $50-$900/month (outdated risk); official page gives no figures in my search. Kaiko pricing not found. Not needed for a 1m strategy. [S] https://docs.tardis.dev/faq/general

Gotchas:
1. Timezone: broker server is UTC+3 (his statement). Convert to UTC once at ingestion and store UTC. Check whether the offset shifts with DST (many MT5 brokers follow NY-close schedules, +2/+3 switching). Do not assume fixed +3. [U]
2. Bar labelling: Binance klines use bar-OPEN time; verify each source and never join feeds without aligning.
3. Gaps: missing minutes in exchange archives during outages; count and log, do not forward-fill silently.
4. Basis: CFD price differs from spot/perp by spread and broker markup; weekend/holiday broker quote behaviour may differ from 24/7 spot. Validate by overlaying his exported trade fills against exchange 1m bars and measuring the price difference distribution.
5. Volume from spot/perp is not CFD volume.

Years needed: cover at least one full bull, one bear, and one chop/range regime. For BTC that suggests 2018 onward (about 8 years: 2018 bear, 2019-20 recovery and Mar-2020 crash, 2021 peak, 2022 bear, 2023 range, 2024-26 ETF-era). Use older years for stress, newer years as the weighted test since market structure changed. [U, analyst judgement]

## C. Execution path

- MetaTrader5 Python package: latest 5.0.6231 (27 Sep 2026), wheels are Windows x86-64 only. [P] https://pypi.org/project/MetaTrader5/
- macOS: the MT5 terminal runs on Mac through a MetaQuotes Wine-based installer [P] https://www.metatrader5.com/en/terminal/help/start_advanced/install_mac ; the Python package needs a Windows Python inside the same Wine prefix, with third-party bridges existing [S] https://www.pypi.org/project/meta-trader-mcp/1.0.0/ . Fragile. Cheapest robust options: (a) a small Windows VPS (commonly roughly 10-25 GBP/month [U]) running terminal + Python, or (b) keep the Mac for research and use MT5's own MQL5 Expert Advisor for execution, with Python only generating signals.
- Alternatives: an MQL5 EA reading a signal file or HTTP endpoint (no Python package needed) [U]; broker REST/FIX APIs where offered (ask broker); exchange APIs (ccxt) are a different venue and not his CFD account.
- Paper trading: MT5 demo account on the same broker (uses real feed, simulated fills; fills are optimistic vs live, so treat as a smoke test) [U]. Own paper mode inside the bot, logging hypothetical fills with spread, is cheap.
- Order-state reconciliation: on every loop and on restart, pull open positions, pending orders and deal history from MT5 and diff against the bot's internal ledger; the broker is source of truth; halt on any mismatch. Use unique magic number and comment per strategy; idempotent order IDs. [U, standard practice]
- Kill switches: daily loss limit, max drawdown stop, max open positions, max notional/lots, max orders per minute, stale-data check (no new bar for N minutes), disconnect watchdog, manual flag file. Hard stop-loss attached at the broker with every order (survives bot death).

Graduation criteria (practitioner heuristics, no single authoritative source; [U], treat as starting proposals to agree with the owner and the reviewer):
1. Backtest: positive expectancy after realistic costs, at least ~200-300 trades, profit factor above about 1.3 and drawdown within his tolerance, in-sample and walk-forward out-of-sample both positive, parameter plateau (neighbouring settings also work), results survive 1.5-2x cost stress.
2. Paper (demo or shadow): minimum 4-8 weeks and at least 50 trades; paper results within a tolerance band of the backtest replayed on the same period (e.g. trade-for-trade match of at least ~90% of signals); zero unreconciled order states.
3. Small live: minimum viable size (e.g. 0.01 lot or about 1% of intended size), 4-8 weeks, hard caps, review weekly; scale in steps (2x) only after each step meets criteria; automatic downgrade to paper on breach (drawdown beyond backtest 95th percentile, slippage above 2x modelled).
4. Anything touching risk code needs explicit human approval.

## D. Human-in-the-loop alerting

- Telegram bot (free, Bot API, inline buttons for Approve/Ignore, callback queries) is the cheapest and simplest. Discord webhooks/bots work similarly; push apps (ntfy, Pushover) are one-way. [U]; Telegram Bot API docs: https://core.telegram.org/bots/api [U, not fetched]
- Signal payload: signal_id (UUID), strategy+version, UTC timestamp and bar time, symbol, direction, entry type and price, stop, take-profit, size proposal and risk in GBP and % of equity, spread at signal, current open exposure, rationale (rule values that fired), data freshness, expiry time, and a link/ID to the chart.
- Workflow: bot posts signal with expiry (e.g. 2-5 min for 1m strategies); Approve triggers order only if price still within tolerance of entry and risk checks pass; Ignore or timeout logs "expired". Restrict to the owner's Telegram user ID; one-time callback tokens to stop replay. Never let message text (or LLM output) be executed as an order directly: orders are built from the stored signal record.
- Audit log: append-only JSONL or SQLite with signal, decision, who/when, order request, broker response, fill, reconciliation outcome. Keep for years (also supports tax records).

## E. Running LLM agents continuously

Current published API prices (USD per million tokens, input/output) [P] https://platform.claude.com/docs/en/docs/about-claude/pricing :
- Haiku 5.5: 0.10 / 0.50 (prompts up to 100k); Sonnet 5.5: 2 / 10; Opus 5.5: 4 / 20; cache hits are around a tenth of input price.
Worked example [U, arithmetic]: a Sonnet 5.5 review of ~20k tokens in and 2k out costs about 0.06 USD; hourly = ~1.4 USD/day; Haiku equivalent ~0.15 USD/day. Per-bar (every minute) LLM calls would be 1,440/day: unaffordable and unnecessary.
- Scheduling: cron/launchd on a always-on host, or Claude Code routines (see the `schedule` skill). Routines run in the cloud and cannot reach local MT5 or local files unless data is pushed to them. [U]
- Failure modes: API/rate-limit outages, hallucinated numbers, prompt drift, context bloat, silent skipped runs, duplicate runs, prompt injection through fetched news/web text, runaway cost loops. Mitigate with timeouts, budget cap per day in the console, heartbeat alerts when a scheduled run does not report, schema-validated JSON outputs, and treating all fetched text as untrusted.
- Secrets: broker password and API keys in OS keychain or environment variables on the execution host only; never in repo, prompts or logs; use a trading-only broker credential; agents never receive broker credentials.
- Must stay deterministic code: data ingestion and cleaning, indicators and signals, position sizing, risk limits and kill switches, order construction and sending, reconciliation, PnL/fee/tax calculations, audit logging, scheduling. LLMs belong in: research summaries, post-trade review, regime commentary, anomaly triage, report writing, hypothesis generation, always outside the order path.

## F. UK regulatory and tax (questions for professionals)

Facts:
- FCA banned sale, marketing and distribution of derivatives and ETNs referencing unregulated transferable cryptoassets (CFDs, options, futures) to retail consumers from 6 Jan 2021. [P] https://www.fca.org.uk/publications/policy-statements/ps20-10-prohibiting-sale-retail-clients-investment-products-reference-cryptoassets
- New UK cryptoasset regime: final rules 30 June 2026 (PS26/9 to PS26/13), authorisation window 30 Sep 2026 to 28 Feb 2027, go-live 25 Oct 2027. Search results did not say how this treats retail crypto derivatives. [S] https://www.fca.org.uk/publications/policy-statements/cryptoasset-regime ; https://paymentexpert.com/2026/09/17/fca-crypto-regime-guidance-firms/
- Implication to verify, not conclude: a UK resident holding a crypto CFD account is either with a broker that treats him as a professional/elective client, or with an offshore/non-UK entity, or the instrument is not what it appears. Consequences (loss of FCA/FSCS protection, complaint routes, leverage) differ. I make no claim about his broker.
- Tax: HMRC treats cryptoassets as chargeable assets; derivatives such as CFDs are commonly said to fall under CGT, but guidance specific to crypto CFDs is unclear, and trading-income (income tax) treatment depends on facts. Spread betting is generally described as outside CGT/income tax for individuals, though that reasoning may not carry over to crypto and brokers' summaries are not HMRC. [S] https://help.recap.io/en/articles/3315847-how-are-cryptocurrency-cfds-and-futures-treated-for-tax-purposes-by-hmrc ; https://www.cmcmarkets.com/en-gb/cfd-trading/cfd-trading-tax . Primary source to read: HMRC Cryptoassets Manual on gov.uk (not fetched).
- Automated trading: no UK rule I found bans a retail person running his own algorithm; MiFID algorithmic-trading rules apply to firms [U]. Broker terms (EA/API usage, latency arbitrage, rate limits) are the real constraint.

Questions for the broker:
1. Which legal entity and regulator holds my account? Am I classified retail, elective professional or other, and why?
2. Are crypto CFDs offered to UK residents under that entity? Any change expected under the 2027 regime?
3. Is automated trading (EAs, Python API) permitted, with what limits? Is demo identical to live in fills and spreads?
4. Swap/financing schedule, spread history, server-time and DST rules, weekend quote behaviour, negative-balance protection, margin close-out level.
5. Can I export full deal history and statements for years?
6. Client money segregation, FSCS/ombudsman eligibility.

Questions for the accountant:
1. Are my gains CGT or trading income; is spread betting available/appropriate and how is it treated?
2. Treatment of losses, GBP conversion when the account base currency differs, and the annual exempt amount.
3. Whether activity could be viewed as trading with associated NI/expenses; deductibility of data, VPS and API costs.
4. Which records to keep and for how long; what the HMRC reporting format needs.
5. Effect of automated or agent-generated trades on the above.

## Ten-line summary
1. Build an own 1m event-driven engine with next-bar-open fills and cost stress tests; use vectorbt only for sweeps.
2. NautilusTrader and Freqtrade are capable but a poor fit for one MT5 CFD account; backtrader is stale.
3. Use Binance archive 1m data (watch the 2025 microsecond switch) plus his MT5 export to calibrate spread and basis.
4. Cover 2018 onward so bull, bear and range regimes all appear.
5. The MetaTrader5 Python package is Windows-only; use a Windows VPS or an MQL5 EA bridge instead of Mac Wine.
6. Graduate backtest, walk-forward, demo/shadow (4-8 weeks), minimum-size live, with broker-side stops and kill switches.
7. Start with Telegram approve/ignore alerts; autonomy only after live criteria are met and he signs off.
8. LLMs stay out of the order path; keep data, signals, sizing, risk, reconciliation and tax maths deterministic.
9. LLM cost is small (cents to a few USD/day) if agents run on schedules, not per bar; Haiku/Sonnet for routine tasks.
10. FCA has banned retail crypto derivative sales since 2021: confirm broker entity, client classification and tax treatment with professionals before any real money.

## Recommended minimal-cost stack
- Research on Mac: Python, pandas/numpy, parquet files, own backtester (0 GBP).
- Data: Binance public archive + exchange funding endpoints + MT5 export (0 GBP).
- Execution: MT5 demo first; later a Windows VPS (roughly 10-25 GBP/month, unverified) running MT5 + Python or an MQL5 EA.
- Alerts: Telegram bot with inline approve/ignore, SQLite audit log (0 GBP).
- Agents: scheduled Haiku/Sonnet calls for research and review, capped daily budget (roughly 1-10 USD/month depending on frequency, estimate).

