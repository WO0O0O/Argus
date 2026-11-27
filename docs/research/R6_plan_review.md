# R6: Plan Review (candid assessment)

Written 2026-10-22 at the owner's request: is the plan right, did we make mistakes, should we restart, what are the alternatives. Evidence quality: mostly web search snippets and our own project results, not deep reads. Where nothing was found, it says so.

## Verdict
**No restart.** The foundations hold: honest engine, sealed holdout, trial ledger, data, tests. There are real gaps that change how much weight the results deserve. "Perfect" is not achievable. The achievable standard is a system that cannot fool its user, is cheap to run, and says plainly when it has found nothing.

## Mistakes and gaps
1. **The core of the method was barely tested.** Confidence in the original method came from strong SR channels on large timeframes. With Binance data from 2018, the weekly tier exists for about 1.9 years and monthly or yearly channels cannot be computed (the indicator needs 300 bars). The multi-timeframe SR family's null result is therefore weaker evidence than it looks. Fix: fetch longer history (Bitstamp goes back to 2011), re-register that family, rerun. This adds trials.
2. **The SR port is unvalidated against TradingView.** The whole hierarchy depends on it. Fix: compare channels on a few dates against the owner's own charts.
3. **Process outweighed insight.** Most weekly credit went to guard machinery and review rounds, and the result so far is a null baseline. Fix: tiered review (D11, D12).
4. **Costs and broker specs are placeholders.** Results can flip once real spreads and swaps are known.
5. **Throughput will not support autonomous search.** Pure Python took roughly 1.5 to 3.5 hours for 207 runs. A leaderboard fed by agents needs thousands. Standard fix: two tiers, a fast vectorised screen to narrow candidates and the strict engine to confirm. Every screened config must still count as a trial in the ledger.
6. **Base rates are harsh.** An alternative-beta study of 215 strategies found a median 72% drop from backtest to live Sharpe and only 8.4% matched or beat their backtest. Harvey and Liu's multiple-testing work shows how fast apparent edges disappear as trials grow. A fully automated, adapting system is a low-probability goal. The high-probability value is a research system plus discretionary alerts.
7. **The macro-judgement test is slow.** The forward alert log needs hundreds of decisions: months, not weeks.

## Restart tripwires (redo parts if)
- The SR port differs materially from TradingView: redo the SR-family tests.
- Paper-trading fills differ materially from the engine's assumptions: recalibrate the cost model.
- Throughput cannot support the search: add a vectorised screening tier.
- After a pre-set number of forward decisions the accepts do not beat the ignores: drop the automation goal and keep the research and alert tool.

## Alternatives considered
| Option | What it is | Assessment |
|---|---|---|
| Our own engine + borrowed ideas | Current path (D1) | Recommended. Unique guards (holdout, ledger, closed-bar views). |
| QuantConnect LEAN | Open-source platform for backtest, research and live; CLI needs Docker | Strongest off-the-shelf rival. Licence and brokers not verified here. Would replace our guards. Evaluate only if multi-broker automation becomes central. |
| Freqtrade / Jesse | Crypto exchange bots with backtest, optimisation, web UIs | Fit exchange trading, not an MT5 CFD account. Legality of exchange derivatives for UK residents is a Phase 0 question. |
| TradingView Pine + webhook to Telegram | Quickest route to a buy-signal alert | Useful interim. Possible paid plan (unverified), repainting and look-ahead pitfalls, alerts bound to the script copy they were created from, and a second implementation of the same rule that needs an equivalence check. |
| cTrader Open API | Language-neutral API (JSON/Protobuf), community Python client, demo first, needs a cTrader-affiliated broker | Automation-friendly route if leaving MT5. macOS specifics and MT5 comparison not verified. MT5's Python package is Windows-only. |
| NautilusTrader | Rust-native engine | Borrow only (R5). |

## Recommended path
1. Close the evidence gaps: SR validation, longer history, real cost specs.
2. Code Dan Strat 2.0 and test it with the same battery on the long history.
3. Alerts via the simplest route that is also validated, with a forward log of the owner's decisions.
4. Two-tier search with total trial counting and a leaderboard that shows only deflated metrics.
5. Paper trade, then small capped live trading if everything holds.

## Related decision
A file-contract design (Python writes schema-checked JSON, a separate app reads it) is preferred over a live API: no second server, smaller attack surface, less memory risk, and the trading view stays out of any remote mode.

## Sources
- [Lean CLI](https://pypi.org/project/lean/1.0.30/)
- [wraquant backtest docs (two-engine design)](https://wraquant.readthedocs.io/en/latest/api/backtest.html)
- [r/quant hybrid backtesting thread](https://lr.eu.psf.lt/r/quant/comments/1id279h/hybrid_backtesting/ma8xvpm/?context=3)
- [TradersPost: TradingView alerts and webhooks](https://blog.traderspost.io/categories/tradingview/alerts-webhooks?page=2)
- [cTrader Open API](https://help.ctrader.com/open-api/)
- [cTrader Open API FAQ](https://ctrader.com/faq/open-api)
- [Freqtrade vs Jesse vs Hummingbot](https://www.pistack.xyz/posts/2026-04-27-freqtrade-vs-jesse-vs-hummingbot-self-hosted-algorithmic-trading-guide-2026/)
- [Harvey and Liu, Backtesting](https://people.duke.edu/~charvey/Research/Published_Papers/P120_Backtesting.PDF)
- [Alpha Architect: backtest overfitting in alternative beta strategies](https://alphaarchitect.com/?p=36892)
