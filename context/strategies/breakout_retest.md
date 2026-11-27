# Breakout and retest zone trading (from the video)
State: DRAFT
Status: UNTESTED
Tag: breakout-retest
Source: a third-party video about mechanical NQ trading (transcript not included in this repository). Nothing in the video is evidence about BTC. The video describes a breakout trigger; I found no explicit "retest" rule in it, so the retest part is Owner to fill. Edit this file in your editor; the page only displays it.

## Thesis
- A breakout of a consolidation zone sets the bias; trade in the bias direction.
- Not tested here. The speaker's claim of 0.12 expectancy is his own and unseen by us (private playbook). One session is one data point; he says 100 trades are needed before judging.

## Market & session
- His market is NQ on a 5 minute chart (usual timeframe 15 minutes).
- Owner to fill: the session window for BTC and gold, and the equivalent size in dollars instead of NQ ticks.

## Setup conditions
- A valid candle has a body larger than its longest wick. Three valid candles define a consolidation zone. A breakout of the zone sets the bias.
- Owner to fill: how you draw the zone on BTC and gold; whether you use the SR radar channels instead.
- Indicators: none in his method beyond the zone and candles. Volume profile and GEX are candidate ideas, not built (private playbook).

## Entry
- Trigger on the day: two consecutive 5 minute candles of at least 60 ticks in the bias direction.
- Retest: Owner to fill (wait for price to come back to the broken zone edge? what counts as a hold?).

## Stop
- Above the high of the first momentum candle for a short (mirror for a long).

## Targets/exits
- Target fixed at 1.5 times the stop distance (same ratio as your 1:1.5).
- Owner to fill: any early exit rule.

## Position size
- His size is about 1,000 dollars risk per trade and he pyramids with a stop move. Not usable as is: the owner's invariants cap campaign risk and daily loss.
- Owner to fill: your size per trade.

## Macro filter
- The owner's playbook says stand aside near scheduled CPI, FOMC and the other blackout events.
- Owner to fill: any further macro rule.

## Invalidation
- After 100 trades logged in the journal, no positive result beyond chance.
- Owner to fill: your own rule.

## Notes
- Log trades with scripts/journal.py and tag them "breakout-retest".
