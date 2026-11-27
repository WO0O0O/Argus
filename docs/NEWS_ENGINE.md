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
