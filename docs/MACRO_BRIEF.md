# Morning macro brief v1 (work order 5, item B)

Written 2026-11-24. **Evidence tier: INFORMATION.** The score summarises macro conditions with declared rules. It is not a forecast, it is not tested, and no predictive value is claimed anywhere. Nothing here is a backtest, a ledger trial or a use of the sealed holdout; the only evaluation is the FORWARD LOG (section 6). No orders, no broker, no credentials, no paid source, no API (the narrative is written by Claude Code in your session under your Claude Pro plan).

## 1. Use it (about 2 minutes to read)

```
python3 -I scripts/macro_brief.py                 # collect + score + write files (about 25 s)
python3 -I scripts/macro_brief.py --log           # same, and append today's line to the forward log (one line per UTC day)
python3 -I scripts/macro_brief.py --score-yesterday   # next day: fill in outcomes for logged days that have finished
```

Options: `--no-news` (market data and score only), `--notify` (macOS notification with the one-line score), `--telegram-dry` (prints the short message through `DryRunSender`; nothing is sent, no token is read).
Then, optionally, ask an LLM session to write the narrative from those files (the skill that did this is not part of this repository). It writes `brief.md` beside the data. Open the **Brief** tab in the trade app (`sh scripts/trade.sh`) to read it with the articles and the forward table.

```mermaid
flowchart LR
  F["FRED CSV (7 series)"] --> M["metrics.json"]
  B["Binance public: funding, OI, klines, ticker"] --> M
  G["fear/greed endpoint (file fallback)"] --> M
  C["config/macro_blackouts.csv"] --> M
  R["radar state + daily cache"] --> M
  N["Google News RSS (22 queries)"] --> I["items.json"]
  M --> S["score.json (rules, code)"]
  S --> L["forward_log.jsonl (--log)"]
  M --> SM["summary.md (code)"]
  I --> SM
  S --> K["optional narrative (LLM session)"]
  M --> K
  I --> K
  K --> BR["brief.md (narrative)"]
  BR --> TAB["Brief tab (read-only)"]
  S --> TAB
  L --> TAB
```

Files, per UTC day, in `data/brief/YYYY-MM-DD/` (git-ignored; rule added in the root `.gitignore`): `items.json`, `metrics.json`, `score.json`, `summary.md` (code), `brief.md` (Claude). Beside them: `data/brief/forward_log.jsonl` and `forward_outcomes.jsonl`.

## 2. Sources, each probed with a real call on 2026-11-24

| Source | What | Result |
|---|---|---|
| FRED `fredgraph.csv` | DTWEXBGS broad dollar, DGS10, DFII10 real yield, VIXCLS, WALCL, RRPONTSYD, WTREGEN (TGA) | All 7 worked. **Finding:** the host hangs until timeout when a request carries any custom User-Agent ("Mozilla/5.0" and "macro-brief/1.0" both timed out) and answers in under a second with none; `src/brief/net.py` sends no custom header to FRED. Values lag: dollar index about 4 days, balance sheet and TGA about 6 days. |
| Binance futures (`fapi.binance.com`) | funding history, open interest now, open-interest history (daily) | Worked, no key. |
| Binance spot (`api.binance.com`) | daily klines and ticker for BTCUSDT and PAXGUSDT | Worked (same host the radar uses). |
| `api.alternative.me/fng` | fear and greed | Worked; `data/raw/fear_greed_daily.csv` is the fallback (used only if its last row is under 3 days old). |
| Google News RSS | 6 site queries (ft.com, reuters.com, bloomberg.com, coindesk.com, theblock.co, blockworks.co) and 16 driver queries | 22 of 22 returned, about 1,200 raw items before filtering. |
| `config/macro_blackouts.csv` | NFP, CPI, PPI, FOMC today and tomorrow | Read only, via `MacroCalendar`. Fails closed: a date outside COVERED makes the event component "unavailable". |
| Radar cache and `state.json` | prior-day closes, nearest channels | Read only. BTC had no radar state on 2026-11-24 (radar not running); PAXG did. |

**Not verified:** how reliable any feed is over weeks; the Google News feed's terms (its notice says personal, non-commercial use in a feed reader, which matches personal local use; nothing is republished; UNVERIFIED legally); that FRED's no-User-Agent behaviour persists; DXY itself (ICE index) has no free feed here, so the **broad** dollar index (DTWEXBGS) stands in and is not the same series.
Gold is the **PAXG token** (a gold-backed token on Binance, trades 24/7), not spot gold and not the Vantage CFD. Binance klines are exchange prices, not Vantage prices.

## 3. The news layer

Queries follow an earlier TypeScript RSS service design: site-restricted searches plus signal-phrase searches by driver. Drivers: rate-cut odds, Fed speakers, data surprise (CPI/NFP/PCE), FOMC, dollar, real yields, liquidity (TGA/RRP/balance sheet), ETF flows, stablecoin, liquidations, tariffs, geopolitics, regulation (SEC/crypto bills), central-bank gold buying, gold price, BTC price. Each query asks for the last 2 days (`when:2d`).

Filtering, in order: window 48 hours (and never dated after now, no look-ahead); low-quality domains dropped (TradingView, Medium, Reddit, YouTube, social sites); duplicates merged by normalised headline and by 80% word overlap (tags are merged into the newest copy); items with no driver or asset tag dropped as off-topic (about 25% of raw items). Tags come from the query and from whole-word keyword matching of the headline. Rank = number of tags + 2 for a trusted outlet (a judgement list in `news.py`, not a measurement). The best 80 are kept, newest first. **News tone is not scored by code**; the score never reads `items.json`.
Links are Google News redirect links; paywalls apply (FT, Bloomberg). Keyword tags are crude (a tag can be wrong); the narrative step reads headlines, not the tags.

## 4. The score (rules declared 2026-11-24, before any outcome was looked at; NOT tuned)

Each component maps to -1, 0 or +1 (+1 = macro tailwind for BTC and gold: easier dollar, falling real yields, calm volatility, more liquidity, no crowded longs, no event risk, fear). An unavailable or stale component maps to 0 and lowers coverage. Code: `src/brief/score.py`; a test pins every number.

| Component | Input | +1 | 0 | -1 | Unavailable when |
|---|---|---|---|---|---|
| dollar | DTWEXBGS, latest vs 5 observations earlier | change <= -0.30% | between | change >= +0.30% | series failed, or last value more than 10 days old |
| real_yield | DFII10, latest minus 5 observations earlier | <= -0.10 pp | between | >= +0.10 pp | same |
| vix | VIXCLS latest | <= 16 | 16 to 25 | >= 25 | same |
| liquidity | net liquidity = WALCL - TGA - RRP (USD bn), change over 4 weekly observations | >= +50 bn | between | <= -50 bn | any of the 3 series failed, or older than 21 days |
| funding | mean of the last 9 BTC perpetual funding settlements (per 8 h) | <= 0 (shorts pay) | between | >= 0.0003 (crowded longs; usual baseline is 0.0001) | fewer than 9 records |
| event_risk | an NFP, CPI, PPI or FOMC release today (UTC) in the calendar | never | none today | one or more today | date not covered by the calendar file |
| fear_greed | index value | <= 25 (contrarian) | between | >= 75 | endpoint and file both failed |

Total is the sum, -7 to +7. **Label:** total >= +2 BULLISH, <= -2 BEARISH, else NEUTRAL. **Confidence:** LOW if fewer than 5 of 7 components are available; otherwise for BULLISH or BEARISH, HIGH if |total| >= 4 and MEDIUM if less; NEUTRAL is MEDIUM. Confidence describes data coverage and agreement, not the chance of being right.
Open interest and news are shown as context and are NOT scored. Funding is read as a crowding contrarian signal; the fear and greed mapping is contrarian; both are judgement choices. VIX is read as risk appetite for BTC; gold does not always respond the same way, and one score cannot show that.
A change to any number is a **new version (v2) with its own log**, never an edit of v1 after outcomes exist. On 2026-11-24 the live inputs gave NEUTRAL, total 0, confidence MEDIUM (dollar -1, real yield +1, VIX -1, fear and greed +1; liquidity, funding, event 0). That is a demonstration of the code, not evidence.

## 5. The narrative layer (optional, no API)

The narrative prompt tells the session to read `score.json`, `metrics.json`, `items.json` and the playbook (section 4), and to write `brief.md`: score line, components, 5 or fewer items with "why it matters for BTC and gold" (labelled "Read:", judgement not evidence), event risk, radar levels, links, and a "cannot verify" list. It must never invent a number, never re-score, never predict a direction. Untested: no with/without comparison yet. If you prefer a prompt over a skill: paste "Run the macro-brief skill steps from `.claude/skills/macro-brief/SKILL.md`".

## 6. Forward log (the only evaluation)

`--log` appends one line to `data/brief/forward_log.jsonl`: date, generation time, components (value, mapped, available), total, label, confidence, BTC price and PAXG price at brief time. An existing date is never changed. `--score-yesterday` adds to `forward_outcomes.jsonl` (a separate file, so score lines are never edited) for every logged day that has finished: BTC and PAXG close-to-close return of that UTC day (shown, NOT scored), the largest up and down move from the prior close, and the **return from the brief-time price to the day close, which is what a hit is scored on**.
**Hit** = BULLISH and the price rose from brief time to that UTC day's close, or BEARISH and it fell; NEUTRAL has no hit. Scoring from brief time (not from the prior close) means a brief logged late in the day cannot score on a move that had already happened; the brief time is shown per row in the "Brief time (UTC)" column, with a LATE flag when it is 12:00 UTC or later (flag only: the row is still scored). Decision (review F1): scored on the brief-time return only; `--log` is NOT refused after a cut-off hour, so a late log simply has a shorter, less meaningful window. Log it in the morning.
The Brief tab shows hits out of n per label and asset (counted over ALL logged days; only the newest 90 rows are listed), never a percentage alone, and a **plain base rate** beside them: on how many scored days each asset rose from brief time. A BULLISH hit count is to be read against that rate, not against 50%. Up to 2,000 log lines are read.
With about 250 days a year and three labels, the n per cell stays under 100 for a long time. Read counts, not rates. No test of significance is built because none would mean anything at this n; if you ever want one, pre-register it first.

## 7. Safety and limits

- Network guards (review F4, F5): redirects are refused unless https and the same host; a total time budget of 300 s covers a whole run (new requests are refused once it is spent and each socket operation is capped at the time left; this is a per-operation cap, not a hard wall-clock limit, so one trickling response can overrun it); a feed must start with an ASCII `<` and may not contain DOCTYPE or ENTITY. The liquidity component is only as fresh as the OLDEST of its three series (21 days at most). Day folders or files that are symlinks are ignored by the Brief tab.
- Separation (review F3): `tests/radar/test_separation.py` forbids any research file from reaching `src/brief/market.py` or naming `data/brief`; `scripts/macro_brief.py` is excluded from the research list on purpose.

- Brief tab: read-only, GET only, one fixed path `/api/brief` with no parameter (a query string returns 400), same strict CSP and host gate as every route, text inserted with `textContent`, links only `https://` with `noopener noreferrer`. The narrative is shown as plain text.
- No file under `src/risk/`, `src/execution/`, `config/` or the ledger was touched; `config/macro_blackouts.csv` is only read.
- Tests (`tests/brief/`, `tests/app/test_brief_view.py`): fake fetchers only, urlopen patched to fail, no-look-ahead (rows dated after today and unclosed candles change nothing), pinned thresholds, boundary cases, dedupe, window, DOCTYPE refusal, forward log append-once, outcome maths, parity between the app's table and the writer's.
- UNVERIFIED: that the Brief tab renders well in a browser (never viewed by an agent); Telegram text formatting (dry-run only); the PAXG-for-gold proxy against your Vantage price.
