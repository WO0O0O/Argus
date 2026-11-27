# R2: Evidence Review of LLM Agents for Trading and Quant Research

Date: 2026-10-14. Method: web fetch of primary sources; arXiv papers read via arxiv.org/html text (not summaries) unless noted. All fetched content treated as untrusted data. Where a figure is missing from my extraction (math/tables stripped by HTML conversion), I say so. Items labelled [MEMORY] or [INFERENCE] are mine, not from a source.

Evidence tags: **peer-reviewed** (accepted at a named venue; I did not verify the review process), **preprint**, **vendor claim**, **blog**, **unverified**.

---

## 1. Gençay, "What survives honest evaluation?" (arXiv 2608.27734, 27 Aug 2026)
URL: https://arxiv.org/abs/2608.27734 (full text read via /html/). Tag: **preprint**, single independent author, CC BY 4.0. Not yet replicated.

**Tested.** An LLM discovers strategies; every claim is judged by a Deflated Sharpe Ratio (DSR) indexed to the agent's own logged trial count, PBO (CSCV), stationary-bootstrap CIs on a held-out window, and paired tests vs buy-and-hold.
**Universe/period.** E1-E4: 453 US large caps (Tiingo), point-in-time top-200 by liquidity, design 2017-2021, held-out 2022-2025. E5-E6b: 39 multi-asset ETFs (incl. bitcoin), design 2007-2016, held-out 2017-2025.
**Costs.** 1 bp commission, 2 bp spread, square-root market impact, 50 bp/yr borrow; stress-tested at half and double.
**Guardrail design.**
- The agent never writes code. It calls typed registry tools (`add_feature`, `add_node`, `add_signal_term`, `select_strategy`, `set_combo`, `finalize`). Strategies are declarative JSON plans.
- Look-ahead features are excluded from the agent-selectable registry, so look-ahead is "inexpressible". Lags are non-negative only; the engine applies a one-day execution lag globally. A deterministic audit layer enforces publication delays for event data.
- Every candidate flows through one evaluation entry point, so the trial ledger is complete by construction. Invalid calls return structured errors for in-loop repair.
- The held-out window is never visible to the search.
**Results.**
- E1: a planted look-ahead oracle had design Sharpe 34.7, eval Sharpe 51.5 and DSR 1.00. Deflation does not catch leakage; leakage control and trial deflation are complementary.
- E2: no classic factor (momentum, reversal, low-vol) survived deflation (DSR: reversal 0.25, momentum 0.22, low-vol 0.03; the hyperparameter search itself was flagged as overfit by PBO). Only equal-weight buy-and-hold (0.97) and SPY (0.94) approached the 0.95 bar.
- E3: gpt-4.1, 100 candidates (102 logged trials). Best find (RSI + volume contrarian) had design Sharpe 1.69 vs B&H 1.15, but DSR 0.86 (below 0.95; threshold reached 1.21), and eval Sharpe collapsed to 0.18 vs B&H 0.60. Replicated on claude-sonnet-5: 80/100 valid proposals, best design Sharpe 0.44, degraded out of sample, not certifiable.
- E4: five independent repeats all converged on a volatility-breakout family, were profitable out of sample, and none survived deflation (0/5). Halving or doubling costs did not change the verdict.
- E5: only passive benchmarks had eval CIs excluding zero. A random-weights null earned a positive return over nine out-of-sample years: raw OOS profit is not evidence. PBO computed on design data predicted the agent's OOS degradation.
- JSON-emitting critic without in-loop validation: 0/60 usable proposals vs 99/100 (gpt-4.1) via the tool loop.
**Human rule system (E6/E6b).** The author's own production PineScript trend-following system (weekly, 84-node graph, ported bar-for-bar with zero mismatches) on gold: profitable over the 2007-2016 development decade, but over 2017-2025 it lagged buy-and-hold gold; a paired test rejected it. Pre-registration earned near-zero deflation but did not rescue it.
**Sample-size/power arithmetic.** The t-stat on a Sharpe grows as sqrt(years); roughly 11 years of OOS data is needed to reach t=2 for a Sharpe-near-0.6 strategy, more after deflation. Four-year windows cannot certify moderate edges; even time-series momentum over nine years was under-powered. I did not recover an explicit table of required years by Sharpe (the HTML conversion dropped the math); treat the figures above as the paper's prose only.
**Limitations stated.** Fixed current constituent list (survivorship flatters actives, so null is conservative); price features only (news and fundamentals excluded from headline runs); only two LLMs; default-temperature runs converged, so seed dispersion understates search diversity.
**Evidence quality.** Strongest methodological source here, but it is a single-author preprint and its universe is the hardest (US large-cap equities). Its negative result is about daily-bar price-feature strategies; it says nothing direct about crypto microstructure. Authors of the audit also built the system being audited [INFERENCE: self-evaluation risk, partly mitigated by public protocol].
**Design implications.** (a) Give agents a typed, whitelisted tool surface, not a code sandbox. (b) Log every trial, always, and deflate by it. (c) Keep a sequestered final window the search cannot touch. (d) Treat any Sharpe above ~2-3 on daily bars as a bug hunt first.

## 2. FINSABER (arXiv 2505.07078, KDD 2026 Datasets and Benchmarks)
URL: https://arxiv.org/abs/2505.07078 . Tag: **peer-reviewed** (KDD '26 per the PDF front matter; I did not verify the review process). Read via /html/.
**Tested.** FinMem and FinAgent (LLM) vs buy-and-hold, MA crossover, Bollinger, trend following, ARIMA, XGBoost and RL (A2C/PPO/TD3/SAC), 2004-2024, long-only. "Selected 4" (TSLA, NFLX, AMZN, MSFT) and "Composite" setups on historical S&P 500 constituents including delisted names, with random-five, momentum, volatility and FinCon-agent selection.
**Costs.** Commission modelled on a US retail schedule ($0.0049/share, $0.99 min). Appendix G reports LLM cost analysis (I did not read it).
**Findings.** Reported LLM advantages vanish under broad, long evaluation. Only TSLA clearly favoured the LLMs. In composite setups buy-and-hold and simple rules beat both LLMs on risk-adjusted metrics (e.g. volatility-selection B&H Sharpe 0.703 vs FinAgent 0.241). Paired t-tests: B&H significantly beats both LLMs in robust setups. FinMem overtrades (commission ratio 5-9x FinAgent's) with negative alpha in all scenarios. LLMs were "overly conservative in bull markets and overly aggressive in bear markets" (abstract). Best LLM result was FinAgent momentum-selection AR 13.95% with Sharpe 0.104.
**Caveats.** The paper states LLM results are not adjusted for pretraining leakage (so the LLMs are, if anything, flattered). TradingAgents is cited but I found no TradingAgents result in FINSABER tables. Abstract names regime-aware risk control as the direction.
**Implication.** The LLM's behaviour is regime-dependent; do not let it set position size or risk. Benchmark against buy-and-hold and cheap rule baselines before anything else.

## 3. TradingAgents (arXiv 2412.20138; github.com/TauricResearch/TradingAgents)
Paper tag: **preprint** (v7; I did not verify a venue). Repo: **vendor claim** for performance, **documentation** for architecture.
**Architecture.** LangGraph multi-agent: analysts (fundamentals, sentiment, news, technical), bull/bear researcher debate, trader, risk team, portfolio manager approval; memory log of past decisions. 
**What was evaluated (paper).** Backtest 1 Jan - 29 Mar 2024 (about three months), AAPL, GOOGL, AMZN reported (text also lists NVDA, MSFT, META in the dataset); baselines Buy-and-Hold, MACD, KDJ+RSI, ZMR, SMA. Paper claims at least 23.21% cumulative return and 24.90% annual return on the three stocks, "exceeding 26%" on AAPL, and "max drawdown not exceeding 2" (units unclear). Transaction costs: I found no cost model in the sections I grepped [could not confirm absence]. Models: gpt-4o-mini/gpt-4o class "quick-thinking" models plus deeper models.
**Evidence quality: low.** Three months, three to five mega-cap tech stocks in a strong bull period, one run, no confidence intervals, no multiple-testing correction, baselines are classic technical rules not buy-and-hold alone as the headline, and pretrained LLMs likely know the 2024 outcomes of these tickers [INFERENCE; see Look-Ahead-Bench]. The paper asserts "no future data is used" but a pretrained model's parametric knowledge is not addressed.
**Repo (read via fetch summary).** README states results vary with model, temperature, dates, data quality and are not guaranteed to match any published figure; research only, not advice. Point-in-time handling exists: EDGAR figures dated by filing date; Yahoo statements withheld on past-dated runs; insider trades withheld; release notes (v0.4/v0.5) claim point-in-time integrity across data and memory layers. These are maintainers' own claims, not independently verified. Reasoning models ignore temperature, so reproducibility needs non-reasoning models. I could not find GitHub issue threads or an independent reproduction of the paper's numbers.
**Independent tests.** In the crypto live-gap benchmark (section 7) TradingAgents "performed closest to Buy&Hold" among non-ML families but none of the LLM/agent methods were profitable in the 2025 backtest.
**Implication.** Useful as an architecture sketch (role separation, debate, risk veto). Not evidence of edge.

## 4. RD-Agent(Q) (arXiv 2505.15155) and AlphaAgent (arXiv 2502.16789)
**RD-Agent(Q).** Tag: **peer-reviewed** (NeurIPS 2025 per arXiv listing; unverified). Five-unit loop (specification, synthesis, implementation via Co-STEER, validation via Qlib backtest, analysis) with a bandit scheduler choosing factor vs model work.
- Main data: CSI 300; train 2008-2014, valid 2015-2016, test Jan 2017 - Aug 2020. Best config (o3-mini joint): IC 0.0532, ARR 14.21%, IR 1.74. Claims about 2x ARR vs factor libraries with 70% fewer factors at under $10 LLM cost. "Realistic transaction costs" are stated but I did not extract the cost values.
- Extension: CSI 500 and NASDAQ 100 with train 2008-2021, valid 2022-2023, test 2024-2025, chosen so LLM cutoffs precede the test. The LLM sees schema-level info, never raw data or dates (an architectural leakage mitigation).
- Weaknesses: the main test period (2017-2020) precedes the cutoff of the LLMs used (GPT-4o, o3-mini) [INFERENCE from public cutoff dates]; no deflation by the number of trials the agent ran (paper shows trial clusters, not a multiplicity correction); Chinese A-share long-short with limited shorting realism [INFERENCE]. Gençay explicitly notes that such systems report backtests without trial-indexed correction.
**AlphaAgent.** Tag: **preprint**. Factor mining with originality (AST similarity vs existing alphas), hypothesis-factor alignment (LLM-judged) and AST complexity constraints, aimed at alpha decay. CSI 500 and S&P 500, train 2015-2019, valid 2020, test Jan 2021 - Jan 2025; GPT-3.5-turbo as base LLM; OHLCV only. Table 2 AR is annualized excess return; I did not extract numbers. Weakness: GPT-3.5-turbo's training data overlaps the test start [INFERENCE]; no trial deflation; no live data.
**Implication.** LLM as researcher generating candidate factors is the best-supported use, but both papers report the winner of an internal search. Structural novelty/complexity penalties are cheap and sensible; they are not a substitute for deflated OOS testing.

## 5. Look-Ahead-Bench and "Can Blindfolded LLMs Still Trade?"
**Look-Ahead-Bench** (arXiv 2601.13770; github.com/benstaf/lookaheadbench). Tag: **preprint**, single author (Benhenda). In-sample Apr-Sep 2021 vs out-of-sample Jul-Dec 2024, AAPL, MSFT, GOOGL, NVDA, TSLA, run through the AI Hedge Fund framework, measuring "alpha decay" between periods (equal B&H returns of about 25% in both). Standard LLMs (Llama 3.1 8B/70B, DeepSeek 3.2) show large decay; the "PiT-Inference" models (Pitinf-S/M/L) do not. A third-party aggregator listed decay figures (Pitinf-Large +1.30 pp; Llama 8B -17.23 pp; DeepSeek 3.2 -21.77 pp) that I could not check against the paper. Caveats: five mega-cap tech names, two windows, simulation only; the winning models are the author's cited vendor's own products and I found no conflict-of-interest disclosure on the abstract page [could not read full paper]. Treat the direction (memorization inflates in-sample results) as plausible, the magnitudes and the "scaling paradox" as vendor-adjacent.
**BlindTrade** (arXiv 2603.17692, ICLR 2026 FinAI workshop). Tag: **peer-reviewed workshop** (low bar). Tickers and names anonymized (e.g. "STOCK_0026") before four LLM agents score stocks; GNN over reasoning embeddings; PPO-DSR policy. Point-in-time S&P 500; train 2020-01 to 2024-09, valid Q4 2024, OOS 2025-01-02 to 2025-08-01 (145 trading days); 10 bps costs; Sharpe 1.40 +/- 0.22 over 20 seeds; annualized vol 42%, MDD -31.7%; no cash option; weaker alpha in trending bull regimes. Negative-control (shuffle) tests included. Weaknesses: 145 days of OOS is far too short to certify Sharpe 1.4 (Gençay's power arithmetic) [INFERENCE]; seeds measure policy noise, not market-sample noise; sector info leaks through anonymization; hyperparameters tuned on one validation quarter.
**Implication.** Anonymization and negative controls are worth copying for any LLM signal that sees tickers. For crypto, tickers like BTC are unavoidable and heavily memorized; use dates after the model cutoff, or live/forward testing only.

## 6. nof1 Alpha Arena
Primary source (nof1.ai / alphaarena.ai): **could not access** usable content (nof1.ai/blog 404; nof1.ai returned only a pointer). Everything below is secondary: **blog / news / unverified**.
**Season 1** (about 17/18 Oct - 3 Nov 2025). Six models, $10,000 real money each, crypto perpetuals on Hyperliquid, identical prompts, no human intervention (ForkLog via sipi.bot/incidents; gncrypto.news). Reported returns (MorningEdge blog, March 2026, citing the leaderboard; figures vary by source): Qwen3 Max +22.3% (43 trades), DeepSeek V3.1 +4.9%, Claude Sonnet 4.5 -30.8%, Grok 4 -45.3%, Gemini 2.5 Pro -56.7% (trade count 176 or 238, source inconsistent), GPT-5 -62.7%. A Datawallet snapshot cited fees of about $1,284 (Gemini) and $498 (GPT-5) and average leverage of 14.3x and 17.2x. Two of these secondary figures conflict across sources (GPT-5 -62.7% vs -75% PnL); leverage and fee figures are from a single aggregator. Exact prompt text: **could not access**.
**Season 1.5** (late Nov - early Dec 2025). US equities (TSLA, NVDA, MSFT, AMZN and Nasdaq-100 names), about two weeks, four formats (baseline with news, "Monk Mode" capital preservation, situational awareness, forced max leverage). Grok 4.20 ("mystery model") reported about +12% average and the only profitable model; GPT-5.1 and Gemini 3 next, both at a loss; Qwen3 Max reported to fall sharply (ForkLog, aihola; one tweet-sourced). Leverage cap and fees not stated.
**Why models lost (post-mortems are opinion).** Overtrading, high leverage, no regime filter, no ability to abstain, nothing halting a model after drawdown (sipi.bot and MorningEdge; both are their own recommendations, not findings). MorningEdge itself admits one 14-day season, one run per model, no significance tests, and cites unsourced "97% of day traders lose" figures.
**Evidence quality: very low for inference.** One short run, 4-6 models, huge variance, leverage not controlled for. The ranking is plausibly luck; Qwen won Season 1 then lost Season 1.5. Bloomberg (2026-05-06, via search snippet only, not read) reports AI contest bots mostly lose and give different decisions on identical instructions. The one defensible takeaway: unconstrained LLMs with leverage and discretionary size do not behave like risk managers.

## 7. Crypto-specific and practitioner evidence
**"Can AI Make Money in Crypto? Measuring the Gap from Backtests to Real Markets"** (arXiv 2609.34510, Yu et al., Sept 2026). Tag: **preprint**. Read abstract, protocol and Section 4.1; did not read the live-trading results in detail. 32 methods (24 ML, RL, LLM, agents incl. TradingAgents), ten large-cap crypto on OKX, taker fees 0.10% spot and 0.05% perp. Train 2021-2023, valid 2024, backtest test 2025, paper trading 2026-06-04 to 2026-09-21, live real-money 2026-08-24 to 2026-09-21 (about four weeks). Findings: in 2025 backtest 23 of 24 ML methods were profitable and none of the RL, LLM or agent methods were; DeepSeek had the top alpha despite a negative final return (volatile leveraged path). From a search summary only (not verified in full text): three of four live methods had lower live than paper returns, the paper-to-live gap reached 6.38 pp, median live return -0.56% vs market +11.63%, all four negative alpha. Live window is about four weeks with few methods, so it is weak statistically but it is the only prospective, real-money, cost-modelled crypto comparison I found.
**Other crypto items (abstract-level only, not read):** CryptoTrade reflective LLM agent (arXiv 2407.09546, preprint), CryptoBench (2512.00417), LATTICE (2604.26235). **Could not assess.**
**Practitioner anecdotes (blog / unverified).** From search snippets only: an MT5 LLM bot with 62-68% win rate and live profit factor 0.62; a GitHub issue where a Polymarket BTC bot's CSV logs counted unfilled orders as trades (CSV +$665 vs on-chain -$266, about 55% phantom trades) while Claude proposed config changes without reconciling to on-chain data (claudeissues.com issue 40796; single user account). Lesson independent of source credibility: reconcile logs to the exchange of record before any agent reads a PnL number.

---

## Cross-cutting findings
1. Every method that was evaluated honestly (wide universe, delistings, long window, trial-deflated or live) failed to show LLM-driven alpha: Gençay, FINSABER, crypto live benchmark.
2. Positive results come from short windows, few tickers, pretrained-knowledge-contaminated periods, and no trial correction: TradingAgents (3 months, bull), AlphaAgent, RD-Agent(Q) main test.
3. Leakage has two forms: data look-ahead (fixable structurally) and parametric look-ahead from model pretraining (not fixable by data hygiene; only by post-cutoff or forward testing).
4. Autonomy inflates trial counts; a search that reports its best result is a multiple-testing machine.
5. Position sizing and exit discipline are where LLM executors fail (FINSABER over/under-aggression; Alpha Arena leverage and overtrading).

## Ranked design principles
1. **LLM proposes; deterministic code disposes.** The LLM writes hypotheses or declarative strategy specs; fixed engines backtest and, if ever allowed, execute with hard limits. No LLM sets leverage, size or stops. (Gençay; FINSABER; Alpha Arena.)
2. **Tool-restricted agents.** Typed registry of allowed features/operations; no free code, no raw future-visible data, no network beyond a whitelist. (Gençay: 0/60 vs 99/100 valid; leakage inexpressible.)
3. **Log every trial, deflate by the true count.** Append-only ledger written by the evaluation function, not by the agent. Report DSR/PBO, never raw best Sharpe. (Gençay.)
4. **Sequestered final window and forward testing.** Search sees design data only; a final holdout is opened once. For LLM signals, treat only post-cutoff or live-forward data as clean. (Gençay; Look-Ahead-Bench; crypto gap paper.)
5. **Reviewer is a separate, read-only, tool-limited agent** that recomputes results from the ledger and cannot see the proposer's narrative. [DESIGN INFERENCE from the producer-verifier split already used in this project; not tested in any source.]
6. **Always benchmark against buy-and-hold and cheap rule baselines** under identical costs. (FINSABER.)
7. **Power budget before ambition.** Compute the OOS years or breadth required to certify the claimed Sharpe; if not achievable, label the idea unproven rather than "promising". Paper trade then tiny live as the evidence stage, not a validation. (Gençay; crypto gap paper.)
8. **Cost realism from day one:** taker fees (0.05-0.10% on OKX), spread, impact, funding, borrow. (Gençay; crypto gap paper.)
9. **Human gate on capital**, with external hard kill rules (daily loss cap, max leverage, order velocity, position cap) enforced outside the LLM. (Alpha Arena post-mortems are opinion, but the failure mode is consistent.)
10. **Reconcile to exchange of record;** log WAIT/no-trade decisions and model inputs, not just fills. (GitHub issue anecdote; unverified.)
11. **Negative controls** (shuffled labels, random-weights null, anonymized tickers) as standard tests. (Gençay; BlindTrade.)
12. **Pre-register hypotheses** in the ledger before testing; this lowers the deflation bar legitimately but does not guarantee success. (Gençay E6b.)

## Marketing-grade claims to ignore
- "TradingAgents outperforms baselines with 23-26% returns / Sharpe X": three months, three to five mega-caps, no CI, no deflation, possible parametric look-ahead. (Preprint; vendor repo.)
- "2x ARR with 70% fewer factors at under $10" (RD-Agent(Q)): reported winner of an internal search, 2017-2020 test, no trial count adjustment.
- AlphaAgent "resistant to alpha decay": 4 years, one search, GPT-3.5-era model; no deflation.
- Alpha Arena leaderboards as proof of model trading skill (or of "specialization beating scale", or any model ranking): one run, tiny n, huge variance, leverage differences.
- Any Sharpe above about 2-3 on daily bars (Gençay's oracle shows Sharpe 35 is what leakage looks like).
- Point-in-time LLM vendor claims ("scaling paradox") until independently replicated; the benchmark favours the author-cited vendor's models.
- Any out-of-sample result from a single window, short sample (e.g. 145 days at Sharpe 1.4), or best-of-N seeds.
- "Pre-registered" or "out-of-sample" labels without a trial ledger.
- Debate/multi-agent role-play as itself a source of edge; no ablation in the sources isolates it from the base model.
- Retail blog numbers ("97% of day traders lose") with no citation.

## Could not access / not verified
nof1.ai primary posts and prompts; Alpha Arena leverage caps and fee schedule; TradingAgents GitHub issues; full Look-Ahead-Bench paper body; Gençay explicit sample-size table (prose only recovered); AlphaAgent and RD-Agent numeric tables; crypto gap paper's live-trading section text; Bloomberg article; Appendix G of FINSABER (cost analysis).

## Sources
- https://arxiv.org/abs/2608.27734 (preprint)
- https://arxiv.org/abs/2505.07078 (peer-reviewed, KDD '26)
- https://arxiv.org/abs/2412.20138 (preprint) and https://github.com/TauricResearch/TradingAgents (repo, vendor)
- https://arxiv.org/abs/2505.15155 (peer-reviewed, NeurIPS 2025 per listing)
- https://arxiv.org/abs/2502.16789 (preprint)
- https://arxiv.org/abs/2601.13770 and https://github.com/benstaf/lookaheadbench (preprint / repo)
- https://arxiv.org/abs/2603.17692 (workshop paper)
- https://arxiv.org/abs/2609.34510 (preprint, crypto backtest-to-live)
- https://morningedge.io/blog/cost-caution (blog)
- https://sipi.bot/incidents/alpha-arena-six-models-lose-2025-11 (blog / incident database)
- https://forklog.com/en/ai-model-grok-4-2-triumphs-in-trading-tournament/ (news)
- https://www.datawallet.com/crypto/alpha-arena-nof1-ai-explained (blog; via search snippet)
- https://claudeissues.com/issue/40796-customer-lost-significant-money-following-claude-code-recommendations-built-on-u (user report, unverified; snippet only)
- https://www.bloomberg.com/news/articles/2026-05-06/ai-bots-auditioning-for-wall-street-trading-are-mostly-losing (snippet only)

## Summary (10 lines)
1. Honest evaluation (Gençay, FINSABER, crypto live benchmark) finds no LLM-driven alpha; passive and simple rules win.
2. Positive claims (TradingAgents, RD-Agent, AlphaAgent) rest on short or contaminated windows with no trial deflation.
3. Deflation does not catch leakage (oracle Sharpe 35, DSR 1.00); both guardrails are needed.
4. Typed tool surface plus a complete trial ledger is the most reusable design pattern found.
5. Certifying a moderate edge needs about a decade of OOS data or breadth; plan for it.
6. Alpha Arena is entertainment-grade evidence; its lesson is no unconstrained LLM with leverage.
7. LLMs belong as researcher/reviewer; execution, sizing and kill switches must be deterministic code.
8. Parametric look-ahead from pretraining means only post-cutoff or forward data is clean.
9. Gaps: nof1 primary data, TradingAgents issues, full crypto live results not read.
