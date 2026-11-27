# Macro Blackout Schedule

**Rule:** Suppress all new trade entries ±30 minutes around any event below.
**Source:** ForexFactory economic calendar — update this file monthly.
**Instruments affected:** BTCUSD, XAUUSD — both react strongly to US macro data.

---

## How to Apply

Before staging any signal via the quant agent Mode 3 (Signal Dispatch):
1. Check this file for events within the next 60 minutes
2. If any HIGH impact US event is ≤30 minutes away, **reject the signal**
3. After an event, wait until the 30-minute post-event window closes before re-entering

---

## Standing Blackouts (Every Month)

| Event | Typical Schedule | Impact |
|---|---|---|
| US Non-Farm Payrolls (NFP) | First Friday of every month, 12:30 UTC | HIGH |
| US CPI (Consumer Price Index) | ~10th of each month, 12:30 UTC | HIGH |
| US PPI (Producer Price Index) | ~11th of each month, 12:30 UTC | MEDIUM-HIGH |
| FOMC Rate Decision | 8x per year, 18:00 UTC | HIGH |
| FOMC Meeting Minutes | ~3 weeks after decision, 18:00 UTC | MEDIUM |
| US GDP (Advance) | ~Last week of Jan/Apr/Jul/Oct, 12:30 UTC | HIGH |
| US Retail Sales | ~15th of each month, 12:30 UTC | MEDIUM |
| US Jobless Claims | Every Thursday, 12:30 UTC | MEDIUM |
| Fed Chair Press Conference | After FOMC decisions, 18:30 UTC | HIGH |

---

## Q4 2026 Schedule

**Status 2026-11-24:** only NFP, CPI, PPI and FOMC decision dates are checked, against `config/macro_blackouts.csv` (built from the BLS 2026 schedule and the Fed calendar; the CSV is the file the alert layer and radar use). Several dates in the first version of this table fell on weekends or were wrong and are corrected below. Winter times (after 1 Nov) are 13:30 UTC for NFP, CPI and PPI. Every other row (Jobless Claims, Retail Sales, GDP, PCE, FOMC Minutes, the press-conference rows) is NOT in the CSV and is **UNVERIFIED**: those dates and times are estimates, and the CSV covers none of them. The radar checks only NFP, CPI, PPI and FOMC.

| Date | Time UTC | Event | Impact | Notes |
|---|---|---|---|---|
| 02 Oct 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 02 Oct 2026 | 12:30 | US NFP (Sep) | HIGH | **FULL BLACKOUT ±30m**. Corrected 2026-11-24 from 03 Oct (a Saturday) to `config/macro_blackouts.csv` |
| 08 Oct 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 14 Oct 2026 | 12:30 | **US CPI (Sep)** | HIGH | **FULL BLACKOUT ±30m**. Corrected from 10 Oct (a Saturday) to the CSV |
| 15 Oct 2026 | 12:30 | US PPI (Sep) | MEDIUM-HIGH | **BLACKOUT ±30m**. Corrected from 11 Oct (a Sunday) to the CSV |
| 15 Oct 2026 | 12:30 | US Retail Sales (Sep) | MEDIUM | Caution ±30m |
| 15 Oct 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 22 Oct 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 29 Oct 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 29 Oct 2026 | 12:30 | US GDP Q3 Advance | HIGH | **FULL BLACKOUT ±30m** |
| 28 Oct 2026 | 18:00 | **FOMC Rate Decision** | HIGH | **FULL BLACKOUT ±30m**. Corrected from 30 Oct (a Friday) to the CSV (blackout 17:30 to 19:30 UTC there) |
| 28 Oct 2026 | 18:30 | Fed Chair Press Conference | HIGH | Extend blackout to 19:30. Date follows the decision row |
| 05 Nov 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 06 Nov 2026 | 13:30 | **US NFP (Oct)** | HIGH | **FULL BLACKOUT ±30m** |
| 10 Nov 2026 | 13:30 | **US CPI (Oct)** | HIGH | **FULL BLACKOUT ±30m**. Corrected from 12 Nov to the CSV |
| 13 Nov 2026 | 13:30 | US PPI (Oct) | MEDIUM-HIGH | **BLACKOUT ±30m** |
| 19 Nov 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 20 Nov 2026 | 18:00 | FOMC Meeting Minutes | MEDIUM | Caution ±30m |
| 26 Nov 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 27 Nov 2026 | 12:30 | US PCE Deflator (Oct) | HIGH | **FULL BLACKOUT ±30m** |
| 03 Dec 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 04 Dec 2026 | 13:30 | **US NFP (Nov)** | HIGH | **FULL BLACKOUT ±30m** |
| 10 Dec 2026 | 13:30 | **US CPI (Nov)** | HIGH | **FULL BLACKOUT ±30m** |
| 15 Dec 2026 | 13:30 | US PPI (Nov) | MEDIUM-HIGH | **BLACKOUT ±30m**. Corrected from 11 Dec to the CSV |
| 17 Dec 2026 | 12:30 | US Jobless Claims | MEDIUM | Weekly |
| 09 Dec 2026 | 19:00 | **FOMC Rate Decision** | HIGH | **FULL BLACKOUT ±30m**. Corrected from 17 Dec to the CSV (blackout 18:30 to 20:30 UTC there, i.e. 14:00 New York in winter) |
| 09 Dec 2026 | 19:30 | Fed Chair Press Conference | HIGH | Extend blackout. Date follows the decision row; time UNVERIFIED |
| 23 Dec 2026 | 12:30 | US GDP Q3 Final | MEDIUM | Caution ±30m |

*Exact dates to be verified against ForexFactory.com closer to the month. Update the first week of each month.*

---

## Historical Blackout Violations (From Trade Data)

From the Jun–Sep 2025 trade analysis, no specific FOMC/CPI dates were checked against the trade log. This will be added when the `src/data/calendar.py` scraper is built.

**Known concern:** The 29 Aug 2025 session (the worst session, -$2,133) should be checked against the macro calendar — high-volatility events may have contributed to the adverse price action that triggered the lot escalation.

---

## Update Protocol

1. Update this file at the start of each month with the full upcoming month's schedule
2. Verify dates on ForexFactory.com — the above dates are estimates
3. After FOMC decisions are announced, add the confirmed press conference time
4. When `src/data/calendar.py` is built, this file becomes the seed data for the automated blackout filter

