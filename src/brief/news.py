"""Google News RSS collector (a Python rewrite of an earlier TypeScript RSS service). No key. Terms of use UNVERIFIED: Google's feed notice says
"personal, non-commercial use" in a feed reader; this is personal local use and nothing is republished.

Site-restricted queries (named outlets) and signal-phrase queries (named BTC/gold macro drivers). Items are tagged by driver, de-duplicated by normalised headline, kept inside a
window (default 48 h) and never dated after `now` (no look-ahead). News TONE is NOT scored by code (the score never reads items.json).
"""
import calendar
import email.utils
import re
import time
import urllib.parse
import xml.etree.ElementTree as ET

from src.brief import net

WINDOW_H = 48
MAX_ITEMS = 80
MAX_URL = 600
FUTURE_SLACK_S = 600
MAX_FAIL_STREAK = 4

OUTLETS = [("ft", "ft.com"), ("reuters", "reuters.com"), ("bloomberg", "bloomberg.com"), ("coindesk", "coindesk.com"), ("theblock", "theblock.co"), ("blockworks", "blockworks.co")]
SITE_TOPICS = '(bitcoin OR crypto OR gold OR "Federal Reserve" OR Fed OR inflation OR dollar OR "Treasury yields" OR tariffs OR ETF)'
PREFERRED_DOMAINS = frozenset(d for _, d in OUTLETS)
# Outlets treated as higher quality when ranking (a judgement list, not a measurement). Long-tail aggregators are not dropped, they just rank lower. LOW_QUALITY are dropped:
# user-posted analysis pages and social sites that surface as "news" in Google results.
TRUSTED_DOMAINS = PREFERRED_DOMAINS | frozenset(["cnbc.com", "wsj.com", "apnews.com", "barrons.com", "marketwatch.com", "finance.yahoo.com", "fortune.com", "bbc.co.uk", "bbc.com",
                                                 "economist.com", "federalreserve.gov", "cryptoslate.com", "decrypt.co", "kitco.com", "theguardian.com"])
LOW_QUALITY_DOMAINS = frozenset(["tradingview.com", "medium.com", "reddit.com", "youtube.com", "facebook.com", "x.com", "twitter.com", "stocktwits.com", "substack.com", "quora.com"])
RANK_TRUSTED_BONUS = 2

DRIVERS = [
    ("rate_cut_odds", '("rate cut" OR "rate cuts" OR "rate hike") (Fed OR FOMC) (odds OR pricing OR "CME FedWatch" OR traders OR markets)'),
    ("fed_speakers", '(Powell OR Waller OR Williams OR Bowman OR Jefferson OR Logan OR Hammack OR Goolsbee OR Musalem) (Fed OR "Federal Reserve") (rates OR inflation OR policy)'),
    ("data_surprise", '(CPI OR PPI OR NFP OR payrolls OR PCE OR "jobless claims") ("than expected" OR hotter OR cooler OR surprise OR beat OR miss)'),
    ("fomc", '(FOMC OR "Fed minutes" OR "Fed decision") (rates OR hold OR cut OR hike OR dissent)'),
    ("dollar", '("US dollar" OR "dollar index" OR DXY) (rally OR slides OR falls OR rises OR weakens OR strengthens)'),
    ("real_yields", '("Treasury yields" OR "real yields" OR "10-year yield") (rise OR fall OR jump OR drop OR surge OR slip)'),
    ("liquidity", '("Treasury General Account" OR "reverse repo" OR "Fed balance sheet" OR "quantitative tightening" OR "repo market" OR "funding markets" OR "bank reserves")'),
    ("etf_flows", '(bitcoin OR ether OR gold) ETF (inflows OR outflows OR flows) (IBIT OR BlackRock OR Fidelity OR GLD OR SPDR OR "spot ETF")'),
    ("stablecoin", '(stablecoin OR USDT OR USDC OR Tether) (supply OR mint OR "market cap" OR regulation OR GENIUS)'),
    ("liquidations", '(crypto OR bitcoin) (liquidations OR liquidated OR "long squeeze" OR "short squeeze" OR "open interest")'),
    ("tariffs", '(tariffs OR "trade war" OR "trade deal") (Trump OR China OR EU) (markets OR stocks OR dollar)'),
    ("geopolitics", '(war OR sanctions OR ceasefire OR "Middle East" OR Ukraine OR Taiwan OR Iran) (oil OR gold OR markets OR "safe haven")'),
    ("regulation", '(SEC OR CFTC OR "crypto bill" OR "market structure" OR CLARITY) (crypto OR bitcoin) (approve OR delay OR vote OR rule OR lawsuit)'),
    ("central_bank_gold", '("central bank" OR "central banks" OR PBOC OR "World Gold Council") gold (buying OR purchases OR reserves)'),
    ("gold_price", 'gold price (record OR slides OR rallies OR "safe haven") (Fed OR dollar OR yields)'),
    ("btc_price", 'bitcoin price (falls OR rises OR slides OR rallies OR drops) (Fed OR macro OR ETF OR dollar OR yields)'),
]
# Keyword tagging of a headline (lower-case substrings). Applied to every item, so site-restricted results get driver tags too. An item with no tag at all is dropped as off-topic.
KEYWORDS = {
    "btc": ["bitcoin", "btc", "crypto"], "gold": ["gold", "bullion"],
    "rate_cut_odds": ["rate cut", "rate hike", "fedwatch", "rate-cut"],
    "fed_speakers": ["powell", "waller", "williams", "bowman", "jefferson", "logan", "hammack", "goolsbee", "musalem", "fed official"],
    "data_surprise": ["cpi", "ppi", "payroll", "nfp", "pce", "jobless claims", "inflation data", "than expected"],
    "fomc": ["fomc", "fed minutes", "fed decision", "federal reserve"],
    "dollar": ["dollar", "dxy"], "real_yields": ["yield", "treasuries", "10-year"],
    "liquidity": ["reverse repo", "treasury general account", "balance sheet", "quantitative tightening", "repo ", "liquidity"],
    "etf_flows": [" etf", "inflow", "outflow"], "stablecoin": ["stablecoin", "tether", "usdt", "usdc"], "liquidations": ["liquidat", "squeeze", "open interest"],
    "tariffs": ["tariff", "trade war", "trade deal"],
    "geopolitics": ["war ", "sanction", "ceasefire", "middle east", "ukraine", "taiwan", "iran", "israel", "geopolit"],
    "regulation": ["sec ", "cftc", "crypto bill", "market structure", "regulat", "clarity act", "lawsuit"],
    "central_bank_gold": ["central bank", "pboc", "world gold council"],
}


def queries():
    """[(query text, query tag, driver tag or None)]"""
    out = [("site:%s %s" % (dom, SITE_TOPICS), "outlet:" + key, None) for key, dom in OUTLETS]
    out += [(q, tag, tag) for tag, q in DRIVERS]
    return out


def feed_url(query):
    return "https://news.google.com/rss/search?q=%s&hl=en-GB&gl=GB&ceid=GB:en" % urllib.parse.quote(query + " when:2d")


def norm_headline(s):
    return re.sub(r"[^a-z0-9 ]+", "", re.sub(r"\s+", " ", s.lower())).strip()


def _tokens(s):
    return frozenset(w for w in norm_headline(s).split() if len(w) > 2)


def parse_feed(data):
    """RSS bytes -> [{title, source, source_domain, url, ts}]. Raises net.FetchError on anything that is not a plain RSS file. DOCTYPE and ENTITY are refused."""
    if data[:1] != b"<":                              # a feed must start with an ASCII '<' (no BOM, no leading text, no UTF-16 tricks)
        raise net.FetchError("unexpected feed start")
    if b"<!doctype" in data.lower() or b"<!entity" in data.lower():
        raise net.FetchError("unexpected feed markup")
    try:
        root = ET.fromstring(data)
    except ET.ParseError:
        raise net.FetchError("feed is not valid XML")
    out = []
    for it in root.iter("item"):
        title = (it.findtext("title") or "").strip()
        link = (it.findtext("link") or "").strip()
        pub = (it.findtext("pubDate") or "").strip()
        src_el = it.find("source")
        source = ((src_el.text or "").strip() if src_el is not None else "")[:80]
        dom = ""
        if src_el is not None and src_el.get("url"):
            dom = (urllib.parse.urlsplit(src_el.get("url")).hostname or "").lower()
            dom = dom[4:] if dom.startswith("www.") else dom
        try:
            ts = calendar.timegm(email.utils.parsedate_to_datetime(pub).utctimetuple())
        except (TypeError, ValueError):
            continue
        if source and title.endswith(" - " + source):
            title = title[: -len(source) - 3].rstrip()
        if not title or not link.startswith("https://") or len(link) > MAX_URL:
            continue
        out.append({"title": title[:300], "source": source or "unknown", "source_domain": dom[:80], "url": link, "ts": ts})
    return out


STEMS = frozenset(["liquidat", "regulat", "sanction", "geopolit", "inflow", "outflow", "payroll", "tariff", "yield", "stablecoin", "squeeze", "crypto", "dollar", "etf", "bullion",
                   "lawsuit", "bitcoin", "rate cut", "rate hike", "rate-cut"])


def _kw_re(w):
    w = w.strip()
    return re.compile(r"(?<![a-z0-9])" + re.escape(w) + ("" if w in STEMS else r"(?![a-z0-9])"))


_KW_RE = {t: [_kw_re(w) for w in words] for t, words in KEYWORDS.items()}


def keyword_tags(title):
    """Whole-word matching (stems match as prefixes): 'ppi' no longer matches 'shipping'."""
    low = title.lower()
    return [t for t, rx in _KW_RE.items() if any(r.search(low) for r in rx)]


def collect(fetch, now, window_h=WINDOW_H, sleep=time.sleep, pause=0.4, qlist=None):
    """-> (items newest first, report). Never an item dated after now+slack (no look-ahead); older than the window is dropped; duplicates merge their tags into the newest copy."""
    t_min, t_max = now - window_h * 3600, now + FUTURE_SLACK_S
    raw, rep = [], {"queries": 0, "ok": 0, "failed": [], "raw": 0, "dropped": {"outside_window": 0, "no_tag": 0, "duplicate": 0, "low_quality": 0}}
    streak = 0
    for q, qtag, drv in (qlist if qlist is not None else queries()):
        if streak >= MAX_FAIL_STREAK:                      # the feed is down or blocking us: stop instead of waiting on every remaining query
            rep["failed"].append(qtag + " (skipped)")
            continue
        rep["queries"] += 1
        try:
            entries = parse_feed(fetch(feed_url(q)))
            rep["ok"] += 1
            streak = 0
        except Exception:
            rep["failed"].append(qtag)
            entries = []
            streak += 1
        for e in entries:
            e["_qtags"] = [drv] if drv else []
            raw.append(e)
        if pause:
            sleep(pause)
    rep["raw"] = len(raw)
    raw.sort(key=lambda e: -e["ts"])
    kept, seen_exact, seen_tok = [], {}, []
    for e in raw:
        if not (t_min <= e["ts"] <= t_max):
            rep["dropped"]["outside_window"] += 1
            continue
        if e["source_domain"] in LOW_QUALITY_DOMAINS:
            rep["dropped"]["low_quality"] += 1
            continue
        key, toks = norm_headline(e["title"]), _tokens(e["title"])
        dup = seen_exact.get(key)
        if dup is None and len(toks) >= 4:
            for k2, t2 in seen_tok:
                if len(toks & t2) / float(len(toks | t2)) >= 0.8:
                    dup = seen_exact[k2]
                    break
        if dup is not None:
            rep["dropped"]["duplicate"] += 1
            dup["tags"] = sorted(set(dup["tags"]) | set(e["_qtags"]))
            continue
        tags = sorted(set(e["_qtags"]) | set(keyword_tags(e["title"])))
        if not tags:
            rep["dropped"]["no_tag"] += 1
            continue
        item = {"title": e["title"], "source": e["source"], "source_domain": e["source_domain"], "preferred_source": e["source_domain"] in PREFERRED_DOMAINS, "trusted_source": e["source_domain"] in TRUSTED_DOMAINS, "url": e["url"],
                "published_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(e["ts"])), "ts": e["ts"], "age_h": round((now - e["ts"]) / 3600.0, 1), "tags": tags}
        seen_exact[key] = item
        seen_tok.append((key, toks))
        kept.append(item)
    for it in kept:
        it["n_tags"] = len(it["tags"])
        it["rank"] = it["n_tags"] + (RANK_TRUSTED_BONUS if it["trusted_source"] else 0)
    best = sorted(kept, key=lambda i: (-i["rank"], -i["ts"]))[:MAX_ITEMS]        # keep the best-ranked, then show newest first
    return sorted(best, key=lambda i: -i["ts"]), rep
