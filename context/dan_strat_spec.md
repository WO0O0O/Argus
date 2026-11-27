> **Note:** This file is the backtest-coded Dan Strat 2.0 version (the one that lost money in the Phase 3 to 5 tests). The owner's fuller discretionary playbook is private and not part of this repository. The invariants below still apply.

# Dan Strat 2.0 Specification

> **EXAMPLE VALUES.** The pound amounts below (float 10,000, campaign risk 1%, daily stop 2%, skim 5,000) are placeholders chosen for this public copy. Use your own risk budget.

## Mathematical Invariants

- **Float cap:** The active trading float is capped at `£10,000` (example).
- **Profit skim:** Once cumulative realized profit reaches `£5,000` (example), that profit is skimmed out and is not recycled into the active float. The £5,000 profit target is therefore an invariant of the capital-protection loop, not permission to increase risk.
- **Daily circuit breaker:** Trading must stop for the day when realized net loss reaches `£200` (example).
- **Campaign risk:** The maximum total risk across one inverted ladder campaign is `£100` (example).
- **Inverted T1-T4 ladder:** Position risk is allocated across four tranches, with later entries receiving greater size only within the fixed campaign-risk ceiling. The aggregate of T1 through T4 hard-stop risk must never exceed `£100` (example).

## Guard Conditions

- Reject an order or campaign that would exceed the float cap, campaign-risk cap, or daily loss limit.
- Do not treat unrealized profit as available float or as satisfying the profit-skim invariant.
- A circuit-breaker breach disables new entries until the next approved trading session.
- Any change to risk calculations or `src/risk/` requires explicit approval before implementation.
