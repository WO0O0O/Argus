# Channel dip-buy with macro view (Dan Strat)
State: DRAFT
Status: TESTED-FAILED (mechanical version) / UNTESTED (your discretionary version)
Tag: channel-dip
Source: the owner's private playbook (not part of this repository). Edit this file in your editor; the page only displays it. Gaps are marked "Owner to fill".

## Thesis
- Buy fear that has no bad news behind it, near support in a zone (a band, not a single line). Main charts 1D and 5D.
- Evidence: Dan Strat 2.0 as coded TESTED-FAILED (lost 45 percent unconditioned, 803 trades, negative in all 13 conditions; phase 3 to 5 results). Mechanical dip buyer TESTED-FAILED (phase 3). Reversal after a channel-edge touch TESTED-NULL (phase 3 to 5).
- Your discretionary version (macro read, ladder, longer holds) is UNTESTED (not testable by backtest); macro judgement can only be measured forward .

## Market & session
- BTC (gold kept in the code path). Never trade Asia: 00:00 to 08:00 UTC.
- No overnight holds (swap). The alerts close flat at 20:00 UTC.

## Setup conditions
- Price in or just above a support zone on 1D or 5D (SR channel radar).
- Fear without bad news. Rates, CPI and similar count as bad news.
- Owner to fill: your checklist for "fear without bad news" and "nothing has changed in the macro market".
- SR channels define zones. RSI, EMA50 and EMA200: context only, never a trigger. Keep indicators few.
- Owner to fill: any other indicator you want on the chart.

## Entry
- First entry at the FIRST TOUCH of a weak support, 0.25 lot (resolved 2026-11-24).
- If price drops to the next support, add a slightly larger position, only while nothing has changed in the macro picture. Follow it down to the last strong support.
- If it dips 100 to 300 and rises, open nothing more.

## Stop
- Below the strongest support on 1D or 5D (month chart at a new weekly extreme). At the final strong support all stops sit just under it.
- Never widen a stop during a drawdown (project rule).
- Stop-to-target ratio is a parameter to compare forward: 1:1.5, 1:1, reverse. Owner to fill: which one you use now.

## Targets/exits
- Exit at strong resistance on the 1D chart. Target about 1 percent from entry.
- Sell at once on a pump above 3 percent.

## Position size
- Default until forward evidence: 0.5 lot cap per level, at most 3 levels, ladder 0.25 / 0.5 / 0.5. This is a default, not a finding.
- The example full ladder would risk more than the campaign-risk ceiling (private playbook). The account limits stay in force.
- Owner to fill: whether the 5 percent and 15 percent of account figures are margin or loss.

## Macro filter
- Read: S&P 500, geopolitics, crypto legislation, rates, CPI, SPY.
- Stand aside within 30 minutes of NFP, CPI, PPI, FOMC (config/macro_blackouts.csv).
- Morning score exists (rule-based, forward only, not predictive).

## Invalidation
- Forward log of 3 months or more where alert signals do not beat a matched BTC hold.
- Owner to fill: your own invalidation rule (for example a number of losing days in a row).

## Notes
- Log each trade with scripts/journal.py and tag it "channel-dip"; the Journal section of the Lab tab shows them.
