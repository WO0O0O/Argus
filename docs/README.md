# Docs index

Start with the top-level `README.md`, then `DECISIONS.md` (the decision log: what was decided, when, and why).

A note on the older documents. The research phases were written by an AI build agent and checked by a separate read-only review agent. Where a document names a role (for example "General Grievous" for the build agent or "Droideka" for the reviewer), that is the agent role, not a person. Documents that are sha256-pinned (the phase 2 design and addenda, the phase 3 pre-registrations, the phase 4 and 5 search plans, the holdout pin, `config/allowlist.json`) are kept byte-for-byte as they were pinned, because editing them would break the pins. Some of them therefore still contain the original role names and the names of private files that are not part of this repository.

## Method and decisions
| File | What it is |
|---|---|
| `DECISIONS.md` | Decision log, D1 to D59b (decided vs proposed, with the reason) |
| `HOW_WE_TEST.md` | The test method in plain language: sealed holdout, trial counting, deflated Sharpe |
| `COSTS_VANTAGE.md` | Cost model for BTC CFDs, with every figure marked UNVERIFIED |
| `macro_events_README.md` | Coverage and limits of the macro event files in `../context/` |

## Live-side features
| File | What it is |
|---|---|
| `SR_RADAR.md` | SR channel radar: method, thresholds, alerts |
| `NEWS_ENGINE.md` | News feed and the sandboxed LLM news-impact scorer, with the hit-rate versus base-rate check, big-news rules and the news history study |
| `QUANT.md` | Quant lab: Monte Carlo, market regimes and forecast, session clock, size helper, volume profile, strategy-by-regime grid, with the honest results |
| `MACRO_BRIEF.md` | Rule-based morning macro brief |
| `ALERTS_SETUP.md` | Telegram alert layer (dry-run by default, never places orders) |

## Research notes (evidence quality tagged; many claims rest on search summaries)
| File | What it is |
|---|---|
| `research/R2_llm_agent_evidence.md` | Evidence review of LLM trading and quant-research agents |
| `research/R3_validation_and_crypto_evidence.md` | Validation methods, skill versus luck, crypto and retail evidence |
| `research/R4_infrastructure_and_operations.md` | Backtester, data, execution, alerts, costs |
| `research/R5_nautilus_evaluation.md` | NautilusTrader evaluation: licence, fit, what to borrow |
| `research/R6_plan_review.md` | Candid plan review: mistakes, restart tripwires, alternatives |
| `research/R7_regime_strategies.md` | Regime-based strategy families, graded evidence |
| `research/R8_public_repos.md` | Concepts from public day-trading repositories (no code copied) |
| `research/QUANT_METHODS_BRIEF.md` | Methods brief behind the Quant lab (Monte Carlo, Markov regimes, bootstrap) |
| `research/sr_radar_study*` | Output of the SR radar study |

## Research phases
| Folder / file | What it is |
|---|---|
| `phase2/design.md` | Frozen backtester design (hashed) |
| `phase2/design.addendum*.md` | Hashed records of every change after the freeze |
| `phase2/phase2_results.md`, `phase2/data_notes.md` | Acceptance results, disclosures, data coverage |
| `phase2/holdout.json`, `holdout_pin.sha256.txt`, `ledger_anchor.txt` | Sealed holdout pin and ledger anchor records |
| `phase3/preregistration*.md`, `phase3/phase3_build.md` | Frozen Phase 3 rules (v2.1 is the live one) and the build note |
| `phase4/` | Regime search: plan (hashed), results, regime re-cut |
| `phase5/` | Condition search: plan (hashed), results |
| `q2/`, `q3/` | Stored Quant lab study results (confluence study, Q3 results): in-sample, nothing in the ledger |
| `../data/news_history/` | Public-news event list and the study of how BTC moved after them |
| `../data/phase3`, `phase4`, `phase5` | Raw per-run results and analysis output (JSONL, JSON) |
| `../data/ledger/trials.jsonl` | The hash-chained trial ledger |

Changes to a hashed file go in a new addendum, never an edit.

## Notes on this public copy

- **Ledger re-anchored.** `data/ledger/trials.jsonl` in this repository has 461 lines, not the original 462. The original row 0 was an informational replay of the owner's real trade log (excluded from the trial count); it was removed, the remaining rows were renumbered (`idx`, `trial_index`), the hash chain was recomputed, and `phase2/ledger_anchor.txt` plus the `ledger_hash` fields in `data/phase3..5/results.jsonl` were updated to match. The chain verifier and the anchor check pass. Counted trials are unchanged: 459 (207 + 126 + 126), plus two search-plan registration events.
- **Cost profile pin updated.** `config/cost_profiles.json` was reworded to remove the owner's account details (the numbers are unchanged). The Phase 5 plan pins that file by hash, so the `cost_profiles_sha256` line in `phase5/search_plan.md`, the plan hash in `phase5/search_plan.sha256.txt` and the matching fields in the ledger's `search_plan_p5` row and the Phase 5 results header were updated. Nothing else in the plan changed.
- **Rule-code hashes re-registered.** The `code_hash` / `code_sha256` values recorded in the results headers, the analysis files and the ledger's two search-plan events were computed over the private repository's source. Comments and docstrings in the hashed source files were edited for this public copy (names, paths, example values), so the hashes were recomputed over the public files and the ledger chain, anchor and results files were updated to match. The logic of the hashed code was not changed; the original hash values cannot be reproduced from this repository.
