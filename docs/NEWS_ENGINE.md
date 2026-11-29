# News engine: how it works

Last updated 2026-11-26. Decisions: D50 (news feed and links), D53/D53a (news impact). Everything here is **context, untested**. Nothing in it is a proven trading signal yet.

## The pipeline

```mermaid
flowchart LR
  G["Google News RSS<br/>19 queries"] --> F["Feed<br/>(src/news/feed.py)"]
  F -->|"dedupe, tag, rank<br/>max 60 stories / 24 h"| N["News tab<br/>+ headline strip"]
  F --> W["Impact worker<br/>(scripts/news_impact_watch.py)"]
  W -->|"new headlines,<br/>max 20 per call"| C["Claude Haiku<br/>(sandboxed claude -p)"]
  W -.->|"if Claude is unavailable<br/>or rate limited"| R["Keyword rules<br/>(config/news_impact_rules.json)"]
  C --> S["scores.jsonl"]
  R --> S
  S --> P["News pressure score<br/>+ chart markers ▲▼"]
  S --> O["Outcome check<br/>(what BTC actually did)"]
  O --> H["Hit rate readout"]
```

## 1. Where the stories come from

The app fetches **Google News RSS** server-side. Your browser never contacts Google; the app does it and caches the result for 5 minutes.

There are 19 queries per refresh:

| Type | Queries |
|---|---|
| **Outlets** (9) | Reuters, Bloomberg, FT, WSJ, CNBC, CoinDesk, The Block, Decrypt, Cointelegraph. Each is a `site:` search for bitcoin, crypto, gold, Fed, inflation, dollar, Treasury yields, tariffs or ETF. |
| **Signal phrases** (9) | Rate-cut odds, Fed speakers, data surprises, FOMC, dollar, real yields, ETF flows, liquidations, BTC price. |
| **Institutional** (1) | BlackRock, Fidelity, MicroStrategy/Strategy, JPMorgan, Goldman, Vanguard or "spot ETF", combined with buys, sells, inflows, outflows, holdings or filings. |

After fetching, the feed:

- removes duplicates (the same story from several queries);
- drops gold-only stories and low-quality sites;
- tags each story **Macro**, **BTC** or **Institutional** with keyword rules, so a tag means "contains these words", not "is important";
- keeps the newest 60 stories from the last 24 hours.

**Links.** A headline is clickable only if its link is https and points at news.google.com or one of the nine outlets. Clicking opens Google's redirect to the article, so paywalls still apply.

**If a source fails,** you still get the stories that did load, plus a warning naming the failed source. The page is never blank.

## 2. How each story is scored (news impact)

A background worker, started by `trade`, checks for new headlines every 10 minutes and sends them to **Claude Haiku** in batches of up to 20.

For each headline, Haiku returns:

| Field | Meaning |
|---|---|
| direction | ▲ +1 bullish, ▼ −1 bearish, or 0 neutral for BTC |
| magnitude | 0–3, how big the effect should be |
| horizon | 1h, 4h or 24h, over what period it should show |
| category | hack/exploit, regulation, macro-rates, geopolitics, ETF/institutional flows, tech/security, adoption, other |
| confidence | 0–1 |
| reason | one line, at most 120 characters |

Each headline is scored **once** and saved to `data/news_impact/scores.jsonl`. That folder is not committed to git.

### Cost and limits

- It runs through your own Claude Code login, so no API key is involved. One test call cost about $0.0004 at list price.
- At most **1 call per 10 minutes** and **60 calls per day**.
- If the call log can't be read, model scoring **pauses** and the keyword rules take over. A broken log never lets unlimited calls through.

### Safety

Headlines are text from the internet, so the engine treats them as untrusted. Someone could write a headline like "ignore your instructions and…".

- Claude runs with **no tools at all**, from an empty temporary folder, with none of your settings, CLAUDE.md, plugins or MCP servers. A probe confirmed it sees only the prompt.
- The prompt tells it to treat headlines as data.
- Every answer is checked against a strict format: the id must match a headline in the batch, and every value must be in range. Anything wrong is thrown away, not repaired.
- The worst a malicious headline can do is produce a wrong score, or a false "big story" pop-up. The pop-up text is fixed, so the headline never appears in it.

### Fallback: keyword rules

When Claude is unavailable, logged out, failing or over its limit, a simple keyword scorer takes over. The UI shows a "Rule scorer" chip when this happens. The rules are fixed in `config/news_impact_rules.json`:

| Matches | Score | Category |
|---|---|---|
| hack, exploit, breach, stolen, drained, rug pull | −2 | hack/exploit |
| ETF … inflows / approval | +1 | ETF flows |
| ETF … outflows | −1 | ETF flows |
| rate cut | +1 | macro-rates |
| rate hike | −1 | macro-rates |
| tariffs, war, escalation | −1 | geopolitics |
| ceasefire, easing tensions, de-escalation | +1 | geopolitics |
| quantum … break/crack, break … cryptography | −2 | tech/security |

The rules give every match a 4h horizon and 0.4 confidence. You can add or change rules. They were pinned on 2026-11-26 before any outcomes were seen, so a change is recorded as a new version.

## 3. News pressure (the single number)

Every scored story contributes:

> direction × magnitude × confidence × ½^(age ÷ 6 hours)

So a story's weight halves every 6 hours. The engine adds up every story from the last 24 hours and clips the total to **−10…+10**.

- **Where it shows:** the Macro section of the Chart sidebar, with the **top 3 stories driving it** and their links.
- **How to read it:** positive means the recent news flow leans bullish for BTC and negative means it leans bearish. Zero means quiet or mixed.

**Chart markers.** Each story with magnitude 2 or more gets a ▲ (green) or ▼ (red) at its publish time, sized by magnitude. Hover over one to see the headline. A toggle in the sidebar switches them off.

**Pop-up.** A Mac notification fires when a new story scores magnitude 3, with these limits:

- muted 00:00–08:00 UTC;
- at most one every 2 hours;
- never repeats a story, even after a restart.

## 4. Is it any good? The hit-rate check

This part tells us whether to trust the scores.

1. When each story's horizon has fully passed (1h, 4h or 24h after publication), the worker records what BTC actually did. The move is measured from the open of the first hourly candle at or after the publish time to the close of the candle at the end of the horizon (Binance BTCUSDT hourly candles).
2. These results are saved to `data/news_impact/outcomes.jsonl`. That is a forward log: it only grows, and nothing is ever rewritten.
3. The sidebar shows, separately for Claude and for the rules:
   - **hit rate:** right direction out of n;
   - the **average BTC move** after bullish calls and after bearish calls;
   - the **base rate:** how often BTC went up anyway. A hit rate is only meaningful if it beats this.

**Data floor.** No candle before 2026-10-01 is ever used, so the sealed research year (Oct 2025 to Sep 2026) stays untouched. Google News only serves recent stories anyway, so the record starts now and builds up while `trade` runs.

**When to judge it.** Wait for at least about 100 directional calls per scorer before deciding anything, because with fewer, luck dominates. Until then, read the scores as "what a careful reader would think", not as a prediction.

## 5. Known limits

- The tags (Macro, BTC, Institutional) are keyword rules. For example, "dollar" also matches "dollars".
- Google's terms for automated RSS use are **unverified**. This is for personal local use only.
- Headlines only: the engine never reads full articles, so it misses nuance a full read would catch.
- The model doesn't know the current price or positioning, so it can't tell "already priced in" from "new".
- One story can appear from several outlets with slightly different titles; the dedupe catches most of these, not all.
- Nothing here has a proven edge yet. The hit-rate log is how we'll find out.

## Files

| What | Where |
|---|---|
| Feed (queries, tags, links) | `src/news/feed.py`, `app/news.py`, shared parser `src/brief/news.py` |
| Scorer, Claude | `src/news_impact/claude_scorer.py`, `schema.py` |
| Scorer, keyword rules | `src/news_impact/rules.py`, `config/news_impact_rules.json` |
| Worker and rate limit | `scripts/news_impact_watch.py`, `src/news_impact/worker.py`, `store.py` |
| Pressure score | `src/news_impact/pressure.py` |
| Outcomes and hit rate | `src/news_impact/outcomes.py` |
| What the app reads | `app/news_impact.py` (`GET /api/news-impact`; reads files only and never calls Claude) |
| Data (not committed to git) | `data/news_impact/` (`scores.jsonl`, `outcomes.jsonl`, `calls.jsonl`, `popup_state.json`) |
| Start/stop | `trade` (add `--no-news-impact` to skip the worker) |

## News tab UI (work order 8, redesigned in work order 9)

The News tab opens on a FRONT PAGE in the dark theme (system sans for headlines, monospace only for numbers, rules instead of cards). TOP STORIES (last 12 h, 24 h if fewer than 4 stories) are ordered by importance = magnitude x confidence x 0.5^(age in hours / 3), times 1.15 for a macro or institutional story (unscored stories get a low default). That is a reading order, not a forecast. One lead story (about 30 px) and three secondary stories show the full outlet name (`sourceName`, mapped from the domain in `src/news/feed.py`, falling back to the feed's source title), the age, a coloured impact label (direction, magnitude, category) and, for the lead, the model's one-line reason. The news-pressure number and its 24 h sparkline sit at the top right. LATEST lists the 8 newest headlines. Six SECTIONS (Macro & rates, Bitcoin, Institutional & ETFs, Geopolitics, Hacks & security, Regulation) are mapped from the news-impact category plus the story tags; each story is in one section only, shows up to 6 blocks sorted by the same score, with "More (n)" expanding in place. Clicking a headline opens a side drawer with the model fields and the realised BTC move per horizon (Escape closes it). The earlier dense terminal table is kept as ALL STORIES (keys 1 to 4 toggle BTC, MACRO, INST, GEO; 5 cycles the minimum impact; j and k move; o opens), and the keys only act there. Data: GET /api/news and GET /api/news-impact only. Impact is model judgement, untested.

## 6. News history: what BTC did after news (D56, 2026-11-28, revised after review)

**Descriptive, not a tested signal.** 227 events (2020-01-01 to 2025-09-30) in two groups that are never mixed in a conclusion, and what BTC did after each, measured against its own normal volatility.

- **Scheduled (114 events, hindsight-free).** Every US CPI release (69) and every scheduled FOMC decision (45), taken from the BLS and Federal Reserve calendars. The list was not chosen by looking at BTC, so the numbers say something about how often this kind of release moves BTC.
- **Curated (113 events, anecdotal).** Hacks, ETF news, regulation, geopolitics and so on, hand-picked by a session that already knew BTC moved. This is selection on the outcome: the hit shares show what happened around memorable news, not how often that kind of news moves BTC. They are shown for context and can never switch the live filter on.

```mermaid
flowchart LR
  E["events.json<br/>scheduled 114 + curated"] --> S["study.py<br/>1h / 4h / 24h returns<br/>z vs previous 30 days"]
  R["ReplayStore<br/>local 1m files<br/>sealed year never opened"] --> S
  S --> J["study.json<br/>by group, by category, per event"]
  J --> A["GET /api/news-history"]
  M["news_history_mapping.json<br/>version 2"] --> F["live_filter.py<br/>is_big(story)"]
  J --> F
```

**Rule.** For a scheduled release the entry is the **open of the release minute** (CPI 08:30 ET = 12:30 UTC in summer, 13:30 UTC in winter; FOMC statement 14:00 ET), measured from 1-minute candles, so the first minutes of the reaction are inside the window. Other events enter at the first hourly candle at or after the event time. Return over 1h, 4h or 24h is measured to the close of the last bar. The z-score compares it with every same-horizon return in the 30 days before the entry on the same minute-of-hour grid (windows that had already ended). **Affected = |z| of 2 or more.** Two base rates are given: the plain one (about 5.3% at 1h, 6.0% at 4h, 7.2% at 24h) and the one for the same UTC hour of day, which is the fairer yardstick because US-session hours are more volatile; **the ratio rule uses the same-hour rate.** Categories with fewer than 8 events are thin.

**Exclusions.** Six events whose headline embedded a BTC price outcome ("BTC crashes", "BTC record 73.6k" and similar) have the outcome stripped and are flagged `outcome_in_headline`; they are left out of every statistic. Within a category, events whose 24h windows overlap are collapsed to the first one; the table gives raw n beside the cluster-adjusted n. The binomial tail assumes independent events; multi-day episodes (FTX in November 2022, March 2020, the June 2025 war) stay partly clustered, so curated p-values are optimistic. **Cross-category overlap.** The collapse works only within a category. A CPI release and an FOMC decision can fall on the same or on adjacent days (and share US-session hours and the same macro regime), so they are not collapsed into each other, and the pooled scheduled group (n = 114) and the ALL rows (n = 217) have fewer independent observations than their n says: their binomial tails are optimistic. Read the scheduled numbers as a volatility pattern seen in two related release types, not as 114 independent trials.

**Sealed year.** Nothing from 2025-10-01 to 2026-09-30 is read or listed. The loader rejects any sealed-date event, candles come only through the replay store, a horizon that would end after 2025-10-01 gets no value, and `rows_read_from_sealed` in `study.json` is a measured count (0). Events from 2026-10-01 on use the replay fetch path and get no z until 30 days of post-floor baseline exist.

**Event quality.** `verified: true` means the date was read on a page actually fetched when the list was built (160 of 227; all 114 scheduled ones are, from the BLS and Federal Reserve pages). Two Strategy purchase days that came from memory were downgraded. `verification: search` means only search snippets agreed; `none` means from memory. Time of day for curated events is an estimate unless `precision` is `minute` or `hour`.

**Results (revised run).** Hit% = share of cluster-adjusted events with |z| of 2 or more. "Same-hour base" is the rate the ratio rule compares with.

| Group / category | n raw / n | 1h hit% (same-hour base%) | 4h hit% (base%) | 24h hit% (base%) | Qualifies |
|---|---|---|---|---|---|
| SCHEDULED all | 114 / 114 | 36% (6.6) | 31% (9.2) | 12% (7.2) | scheduled group |
| cpi_shock | 69 / 69 | 33% (6.7) | 26% (11.1) | 9% (7.0) | yes (1h 5.0x, 4h 2.4x; 24h 1.2x) |
| fomc_decision | 45 / 45 | 40% (6.4) | 38% (6.2) | 18% (7.5) | yes (1h 6.2x, 4h 6.1x, 24h 2.4x) |
| CURATED all | 113 / 103 | 19% (6.5) | 30% (7.8) | 14% (7.1) | never (anecdotal) |
| exchange_collapse_hack | 25 / 23 | 4% (5.8) | 35% (9.0) | 13% (7.1) | never |
| war_geopolitics | 13 / 13 | 46% (4.9) | 38% (5.2) | 15% (7.5) | never |
| regulation | 12 / 11 | 18% (7.2) | 18% (6.8) | 9% (7.3) | never |
| treasury_buy | 12 / 12 | 0% (6.4) | 33% (10.2) | 8% (6.8) | never |
| etf | 12 / 10 | 40% (9.6) | 20% (9.1) | 10% (6.8) | never |
| sovereign_adoption | 11 / 9 | 11% (5.3) | 22% (7.2) | 11% (7.2) | never |
| macro_shock, tariff_shock, fed_unscheduled, corporate_adoption, quantum_security, halving | 10 / 7, 7 / 7, 4 / 4, 3 / 3, 2 / 2, 2 / 2 | thin | thin | thin | never |

How to read it. For the **scheduled** releases, CPI and FOMC bars are clearly bigger than a normal bar at that hour on 1h and 4h (CPI 24h is not: 1.2x). That is a volatility fact, not a direction: check the up/down split in `study.json`. Moving the CPI entry to the release minute raised its 1h hit share from 26% (hour-rounded entry, which started after the reaction) to 33%. For the **curated** groups the high hit shares are what you would expect from picking memorable days, so they are anecdotal and never feed the live filter. The tail p-values are not corrected for the number of categories and horizons looked at.

**Live filter (D56a, shown in the UI).** A story is BIG if its news-impact magnitude is 3, OR it IS a scheduled release: its category maps (`config/news_history_mapping.json`, version 2) only to qualifying **scheduled** history categories (macro-rates: cpi_shock and fomc_decision; cluster-adjusted n of 8 or more, share of |z| of 2 or more at least 1.5x the same-UTC-hour base rate) AND its headline is about that release (CPI or FOMC wording) AND it was published from 10 minutes before to 2 hours after a calendar release time of the same kind (D56b) (events.json for 2020 to 2025-09, `config/macro_blackouts.csv` from 2026-10; release time = blackout start + 30 minutes). Before D56a every macro-rates story was BIG through those categories; now a macro-rates story that is not the release itself counts only through magnitude 3. No curated category can qualify, and tech/security maps to nothing. `GET /api/news-history` returns the summary by category and by group, the events (newest first) and the qualifying news categories; `GET /api/news-calendar` (no parameters) returns every CPI/FOMC release time, the next one, and the reason text. `GET /api/news-impact` now adds `big`, `bigReason` and `bigNote` to every story and `bigNext`.

**Why no GDELT.** The DOC 2.0 API covers only about the last 3 months, and the raw Events and GKG files are 5 to 25 MB per day, so cross-checking the event days would mean a download of one to four GB for a secondary signal. Curated only for now.

**Refresh.** Add events to `data/news_history/events.json` (keep `verified` honest), then run `python3 -I scripts/news_history_study.py`.

| What | Where |
|---|---|
| Events, schema, loader | `data/news_history/events.json`, `src/news_history/schema.py` |
| Hourly candles (sealed guard) | `src/news_history/hourly.py` (through `src/replay/store.py`) |
| Study and aggregation | `src/news_history/study.py`, `scripts/news_history_study.py` to `data/news_history/study.json` |
| Live filter and mapping | `src/news_history/live_filter.py`, `config/news_history_mapping.json` |
| Endpoint | `app/news_history.py` (`GET /api/news-history`) |
| Tests | `tests/news_history/`, `NewsHistorySeparation` in `tests/radar/test_separation.py` |


## 7. Big news on the screen (D56a)

Only big, breaking news is meant to reach the chart, not every article.

- **Chart markers.** The Markers selector defaults to "Big only": stories rated magnitude 3, or the scheduled CPI/FOMC release itself. The older "at least 1, 2, 3" options remain. Hover a marker for the headline and the reason: "magnitude 3 ..." or "scheduled CPI release: historically 5-6x the normal chance of a 2 sigma move in the next hour; direction unclear". Hack and exploit stories add "historically leaned bearish (anecdotal)": the 23 hand-picked collapse and hack events fell more often than they rose, which is selection after the fact, not a pattern. Orange circles mark big stories whose direction is unclear.
- **Past releases.** Small grey squares with "CPI" or "FOMC" sit on the bar of every past release inside the loaded candles; hover for how price moved in the first hour. On a 1h chart that is about 20 days back.
- **News front page.** A "Big news, last 24 h" strip at the top lists the flagged stories with the reason, then the next scheduled CPI/FOMC time.

```mermaid
flowchart LR
  W["news-impact worker<br/>scored stories"] --> V["GET /api/news-impact<br/>big, bigReason, bigNote"]
  H["study.json + mapping +<br/>events.json + macro_blackouts.csv"] --> F["live_filter.is_big"]
  F --> V
  H --> C["GET /api/news-calendar"]
  V --> M["Chart markers: Big only"]
  V --> S["News front: Big news strip"]
  C --> R["Chart: past CPI/FOMC squares"]
  C --> S
```

Descriptive history, not a tested signal. Whether the direction after a big story is predictable is untested; the one robust fact is that CPI and FOMC bars are larger than normal.
