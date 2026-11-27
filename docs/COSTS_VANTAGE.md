# Vantage BTCUSD costs: what is known, what is measured, what is missing

Written 2026-11-14 (work order 3, item B). **Every figure is UNVERIFIED** until confirmed against a live account (MT5: right-click BTCUSD in Market Watch, then Specification; and the account statement). The machine-readable version, with a source URL and retrieval date per figure, is `config/cost_profiles.json`.

## What I could and could not find

Vantage's own specification, swap and spread pages return 403 to automated fetches, and its marketing pages give no BTCUSD numbers. Published BTCUSD spread, Raw ECN BTC spread, MT5 swap values and the minimum lot were **not found**. What exists is review-site material (variable spreads, Raw ECN commission of $3 per lot per side, leverage by entity) and one marketing claim of "zero funding rate" for crypto CFDs that does not match what the owner's account was actually charged.

## The better evidence: measured from a real retail CFD account (data not included)

`scripts/derive_vantage_costs.py` reads a private trade log (not included in this repository) and the Coinbase 1-minute file and prints, reproducibly:

| Figure | Measured | How |
|---|---|---|
| Commission | 0.00 on every observed trade | first number of "Charges/Swap" |
| Contract size | 1 lot = 1 BTC | PnL / (price move x lots) = 0.733 to 0.757, an account-currency conversion rate |
| Minimum lot | 0.01 seen (largest trade 3.0) | trade sizes; published minimum not found |
| Long swap | 0.070% of position value per charged night (0.066 to 0.074), charged on Mon, Tue, Thu, Fri nights, not on Sat or Sun nights; about 18.2% a year at five nights a week | charged trades and uncharged crossings; Wednesday not observed |
| Short swap | not observable | every observed short trade lasted minutes |
| Round-trip friction | 2.91 bps (95% CI 2.30 to 3.53), about 33 USD at a mean price of 114,984 | BUY trades: entry (ask) and exit (bid) against the Coinbase feed; the feed offset cancels |
| Trading hours | 24/7; about a fifth of trades opened on a weekend | trade timestamps (export time is MT5 server time, UTC+3) |
| Leverage | not found officially; reviews: up to 200x (marketing), 1:500 (one entity), 30:1 to 2000:1 by entity | |

The friction figure is not a pure spread (it includes slippage on stops and limits) and its reference feed is Coinbase, not Vantage. It rests on a short sample in one regime.

## The calibrated profile (`vantage_btc_v1`)

3.0 bps round trip (the measured 2.9 rounded up), 18.2% yearly long funding, zero commission. It replaces the 10 bps placeholder only for Phase 5 and later; Phase 3 and Phase 4 runs keep their placeholder cost label (the ledger stores each run's cost numbers in its config, and results files store the cost case by name). The placeholder profile reproduces the old registry scenario exactly (tested). A 6 bps / 25% stress profile exists for an analytic stress estimate only.

## Differences that matter for backtests

- The 3 bps profile is LOWER than the old 10 bps placeholder for trading cost, but the 18.2% funding is higher than the old 5%. Strategies that trade a lot and are flat overnight look better than before; strategies that hold through the rollover look worse.
- Real funding is a lump sum at 21:00 UTC on five nights a week; the engine accrues hourly on every day.
- Weekend and fast-market spreads can be many times the average measured.
- If an account type or entity differs from the one that produced the measurements, the figures change.

## To verify (five minutes in MT5)

BTCUSD specification: contract size, minimum volume, volume step, swap long, swap short, swap type and the rollover time; the Market Watch spread at three different times of day; leverage shown for the account. Then edit `status` to VERIFIED in `config/cost_profiles.json` and update the numbers; that changes the file hash, so any pinned plan must be re-registered.

## v2 swap figures (2026-11-24), file `config/cost_profiles_vantage_v2.json`

Quoted from a Vantage platform. **Everything below is UNVERIFIED** until read off the MT5 symbol specification; the sign convention (negative = charged) is assumed. `config/cost_profiles.json` (v1) is unchanged and is still the only file the engine and the Phase 5 hashes read; nothing loads the v2 file yet.

| Symbol | Swap type | Long | Short | Triple swap | Spread / friction |
|---|---|---|---|---|---|
| BTCUSD | percent of current price, per year | -20% a year | 0 | FRIDAY (v1 assumed Wednesday, never observed) | 3 bps round trip kept from v1 (measured 2.91 bps on a real retail CFD account, data not included, UNVERIFIED) |
| XAUUSD | points per lot per night | -72.69 | +15.81 | none | UNKNOWN (no data) |
| NAS100 | USD per lot per night | -5.4353 | +1.0673 | not stated | UNKNOWN (no data) |

**Implied rates (ARITHMETIC):**
- BTC long: 20 / 365 = about 0.055% of position value per night, 3 times that (about 0.164%) on Friday. v1 measured about 0.070% on Mon, Tue, Thu and Fri nights (about 18.2% a year); the yearly level roughly agrees, the daily shape does not (v1 saw no charge on Sat or Sun nights). Not reconciled. BTC short swap is 0.
- Gold long: if the point is 0.01 and 1 lot = 100 oz (both PROBABLE, UNVERIFIED), -72.69 points is about -0.73 USD per oz, -72.69 USD per lot per night. At a stated gold price of 3,600 USD that is 0.020% of the 360,000 USD notional per night, about 7.4% a year. The share moves with the price. Short earns +15.81 USD per lot per night (about 1.6% a year at the same price), as quoted.
- NAS100 long: -5.4353 USD per lot per night. Without the contract size no share of notional can be given. Short +1.0673.
- Shorts: BTC short pays nothing; gold and NAS100 shorts show a small credit (as quoted; the sign convention is UNVERIFIED).

**What must be read off MT5 to close the labels** (Market Watch, right-click the symbol, Specification, for BTCUSD, XAUUSD and NAS100): contract size, digits and point size, minimum volume, volume step, swap type, swap long, swap short, the 3-day swap weekday, rollover time. Also the spread for XAUUSD and NAS100 at Asia, London and New York open and during news, and one real overnight charge per symbol on the account statement (confirms sign and size).

Consumers of the cost profile (checked 2026-11-24): `src/explore/costs.py`, `app/views.py`, `scripts/phase5_search.py`, `scripts/phase5_drift_check.py` and `tests/explore/test_phase5_search.py` read v1 and need no change. No radar or alert code contains a swap figure; the swap arithmetic lives only in the private playbook and `docs/ALERTS_SETUP.md` text. If a later change makes the engine charge gold or NAS100 swap, it must load v2 and be a new, ledgered cost case.
