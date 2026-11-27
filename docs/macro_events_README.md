# Macro events 2025-06-10 to 2025-09-25 (README)

File: `macro_events_2025_jun_sep.csv`. 74 rows, 36 verified=Y, 38 verified=N. Times are UTC (US 08:30 ET = 12:30 UTC, FOMC 14:00 ET = 18:00 UTC, ONS 07:00 BST = 06:00 UTC). Fetched pages were treated as untrusted data.

## Verification rule
Y only when both date and time were on the cited official page. All else N (memory, secondary summary, or time absent from page). Actuals are filled only where read from the official release; consensus/expected values were not sourced anywhere and are blank or marked "consensus not sourced".

## Sources used
- BLS schedule (bls.gov/schedule/2025/home.htm) and BLS release archives (CPI, Employment Situation actuals).
- BEA 2025 schedule (bea.gov/news/schedule/full-2025): GDP and PCE.
- Fed: FOMC calendar, three FOMC statements (time 2:00pm EDT), Powell Jackson Hole speech page.
- ONS release pages (CPI, labour market, monthly GDP): date and 7:00am time on page.
- BoE: MPC 2025 dates page (dates only, no times) and policy summary pages (decision and vote).
- ECB: 24 Jul and 11 Sep press release pages (no release time shown).
- Secondary, all N: Decrypt, The Defiant, Forklog, The Block, Barchart, Fortune, Wikipedia (GENIUS Act), Brown Hendrix/BHFS (tariff letters), whitehouse.gov EO 14326 (date only).

## Counts per category (total / verified Y)
inflation 15/15, labour 11/10, growth 14/8, central_bank 13/3, tariffs 6/0, crypto_regulation 5/0, consumption 4/0, geopolitics 3/0, crypto_market 2/0, liquidations 1/0.

## Missing or weak
- Retail sales (Census) and ISM dates/times are from memory (N); official pages were not retrievable (Census page returned 2027 only).
- BoE and ECB release times are from memory; the official pages give no times. Fed minutes dates are on the FOMC calendar page but the time is from memory.
- Powell semiannual testimony (24-25 Jun) is from memory; no official page fetched.
- PPI, JOLTS, GDP, PCE, ONS rows have no actuals (not fetched).
- Jobless claims and import prices omitted (not notable / low impact). Powell press conferences not listed separately (2:30pm ET after each FOMC, not sourced).
- Geopolitical and crypto events have no timestamps; dates are from news summaries. The 14 Jul BTC high date is unconfirmed (sources say "mid-July"). Liquidation figures differ between outlets.
- ECB 5 Jun meeting is outside the window and excluded. UK Q2 GDP first estimate (14 Aug) is not listed as its own row.
- web.archive.org was blocked, so no archive cross-checks.

---

# Addendum: geopolitics, Trump, oil and crypto coverage (Job E)

Added after the owner reported that the scheduled-data calendar under-covers what he actually traded around (war, Middle East, Trump, oil, daily crypto news). Method was data first: find the biggest BTC moves, then look for causes. Fetched pages were treated as untrusted data.

## New files
- `context/btc_big_moves_2025.csv`: 15 largest UTC daily moves (close to close) and 40 largest single-hour ranges, 10 Jun to 25 Sep 2025, from `data/raw/coinbase_btcusd_1m.csv`, with cause columns. Built by `scripts/find_btc_move_days.py`, then cause columns merged by `scripts/build_macro_events_extra.py` (curated rows live in that script).
- `context/macro_events_extra_2025.csv`: 44 sourced geopolitical, Trump, oil, tariff, fiscal and crypto events. Same 9 columns as the main CSV plus `btc_move_pct_24h` (close at event time, or 00:00 UTC if no time, to close 24h later) and `in_top_moves` (Y if the event date is a top daily-move date, or, when a time exists, within 1h before to 2h after a top hourly bucket).
- `data/raw/fred_brent_daily.csv`, `fred_wti_daily.csv`, `fred_vix_daily.csv`, `fred_us10y_daily.csv` (FRED, 1 May to 10 Oct 2025, 117 rows each). Brent blanks: 2025-05-05, 05-26, 08-25. WTI and US10y blanks: 05-26, 06-19, 07-04, 09-01. VIX: none. Fetched by `scripts/fetch_macro_series.py`.

## Big-move attribution (btc_big_moves_2025.csv)
`explained` codes: Y = a source ties the move to a discrete trigger; D = only a diffuse or multi-factor attribution; C = coincides with a sourced scheduled release but no source attributes the move; N = unexplained (cause written as "unexplained").
- Daily (15): Y 6, D 4, C 0, N 5. verified=Y 2 (14 Aug PPI, 10 Sep PPI).
- Hourly (40): Y 9, D 4, C 5, N 22. verified=Y 1 (14 Aug 12:00 UTC, PPI at 12:30 UTC).
- So 10 of 15 daily moves have a named cause (Y or D) and 5 do not; 13 of 40 hourly moves have one, 5 are coincident only, 22 are unexplained.
- Many unexplained hours are US-session or weekend hours with no news found. Do not read a cause into them.

## Coverage by theme (counts are total / verified Y)
| Theme | Extra file | Main file (`macro_events_2025_jun_sep.csv`) |
|---|---|---|
| War / Middle East (Israel-Iran, US strikes, ceasefire, Gaza, Qatar, Houthi) | 10 / 0 (`geopolitics_mideast`) | 3 / 0 (`geopolitics`: 13 Jun, 22 Jun, 23 Jun) |
| Russia-Ukraine (ultimatums, Witkoff, Alaska, Poland and Estonia incidents) | 7 / 0 (`geopolitics_russia_ukraine`) | 0 |
| Trump policy and tariffs (Vietnam, Japan, India, China truce, court ruling, Xi call) | 6 / 0 (`trade_tariffs`) | 6 / 0 (`tariffs`) |
| Trump vs Fed (Powell firing reports, renovation, Cook, Miran) | 5 / 0 (`trump_fed`) | Powell testimony and Jackson Hole rows (`central_bank`, 13 / 3) |
| Oil / OPEC+ (5 Jul, 3 Aug, 7 Sep decisions, 13 Jun spike, 24 Jun drop) | 5 / 0 (`energy_oil`) | 0 |
| US fiscal (budget bill, Sept stopgap and shutdown deadline) | 2 / 0 (`us_fiscal`) | 0 |
| Crypto-specific (whale sales, ATH, ETF outflows, hacks, Bessent reserve comment) | 4 market, 2 regulation, 3 hacks, all 0 verified | 5 `crypto_regulation` / 0, 2 `crypto_market` / 0, 1 `liquidations` / 0 |

Extra file total: 44 rows, 0 verified=Y. Only 10 of the 44 land on or near a top BTC move (`in_top_moves`=Y).

## Why verified=Y is zero in the extra file
OPEC pages, whitehouse.gov orders, court write-ups and news pages give a date but not a trigger time. Trump Truth Social posts, strikes and attacks have no clock time on any cited page. The only Y rows are in the big-moves file, where BLS pages print "8:30 a.m. (ET)".

## Still missing
- Exact UTC times for: Israel's 13 Jun strike, the US strike announcement (21 Jun, one blog says 7:50 pm ET), Iran's Al Udeid attack and Trump's ceasefire post (23 Jun), the 24 Aug whale order, the Cook letter (25 Aug), the Alaska summit start and end. A primary timestamp source (Truth Social, Reuters or AP wire stamps) is needed.
- Not researched: Gaza ceasefire talks and hostage news beyond the items listed, 28 Aug Israeli strike on Sanaa, UK, France and Canada recognising Palestine (21 Sep), Hyperliquid or ETH-specific events, the 8 Sep npm and SwissBorg incidents, Madrid US-China talks (14-15 Sep), Trump UN speech (23 Sep), SEC ETF approvals beyond the generic listing standards already in the main file, Treasury refunding or TGA moves, any Aug and Sep exchange hacks (only July found), Strategic Bitcoin Reserve updates beyond Bessent's 14 Aug comment.
- Duplicates not re-added (already in the main CSV): 31 Jul tariff EO, 7 Aug 401(k) EO (whitehouse.gov URL available: `https://www.whitehouse.gov/presidential-actions/2025/08/democratizing-access-to-alternative-assets-for-401k-investors/`, date only), GENIUS passage and signing, Jackson Hole, FOMC, 22 Sep liquidations.
- 24 Aug whale: Forklog says sales were spread over several days, Decrypt says one order on Sunday afternoon US time. Treat as disputed.
- 22 of 40 top hours and 5 of 15 top days are unexplained. Search was a news-search tool plus page fetches, so thin crypto-news pages were common; several price and figure claims differ across outlets.
- Brent/WTI/VIX/US10y are loaded but not yet joined to BTC moves.

## Timing rule
Unscheduled-event times (strikes, Truth Social posts, whale sales, hacks) are rarely reliable on the cited pages. Any timing or reaction-window analysis should use rows with verified=Y only. Date-level analysis (which day, direction of the next 24h) can use all rows but should mark `explained` and `verified`.
