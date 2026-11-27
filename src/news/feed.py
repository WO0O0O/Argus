"""News tab collector (decision D50). LIVE DISPLAY ONLY: not research, no sentiment score, nothing here reaches the backtester (tests/radar/test_separation.py).
Server-side fetch of Google News RSS (HTTPS GET, fixed host news.google.com, through src/brief/net.py guards) with site: queries for named outlets plus signal-phrase queries, using the
parser, tagger, dedupe and no-look-ahead window of src/brief/news.py (itself a port of an earlier TypeScript RSS service). Each story is tagged macro, BTC and/or
institutional by KEYWORD RULES (not an assessment of importance or tone). Links are only kept if they are https and on a whitelist: news.google.com or an outlet domain. Python 3.9 compatible."""
import urllib.parse

from src.brief import net, news

WINDOW_H = 24
OUTLETS = [("reuters", "reuters.com"), ("bloomberg", "bloomberg.com"), ("ft", "ft.com"), ("wsj", "wsj.com"), ("cnbc", "cnbc.com"),
           ("coindesk", "coindesk.com"), ("theblock", "theblock.co"), ("decrypt", "decrypt.co"), ("cointelegraph", "cointelegraph.com")]
LINK_HOSTS = frozenset(["news.google.com"] + [d for _, d in OUTLETS])
SIGNAL_TAGS = ("rate_cut_odds", "fed_speakers", "data_surprise", "fomc", "dollar", "real_yields", "etf_flows", "liquidations", "btc_price")
INSTITUTIONAL_QUERY = '(BlackRock OR Fidelity OR MicroStrategy OR Strategy OR "spot ETF" OR JPMorgan OR "Goldman Sachs" OR Vanguard) (bitcoin OR crypto) (buys OR sells OR inflows OR outflows OR holdings OR filing OR stake)'
MACRO_TAGS = frozenset(["rate_cut_odds", "fed_speakers", "data_surprise", "fomc", "dollar", "real_yields", "liquidity", "tariffs", "geopolitics", "central_bank_gold"])
INSTITUTIONAL_TAGS = frozenset(["etf_flows", "regulation"])
INSTITUTIONAL_WORDS = ("blackrock", "fidelity", "ibit", "microstrategy", "jpmorgan", "goldman", "morgan stanley", "vanguard", "pension", "sovereign", "13f", "asset manager", "institutional", "treasury company", "spot etf")
MAX_ITEMS = 60


def qlist():
    """[(query, query tag, driver tag or None)] for src.brief.news.collect"""
    drivers = dict(news.DRIVERS)
    out = [("site:%s %s" % (dom, news.SITE_TOPICS), "outlet:" + key, None) for key, dom in OUTLETS]
    out += [(drivers[t], t, t) for t in SIGNAL_TAGS]
    out.append((INSTITUTIONAL_QUERY, "institutional", "etf_flows"))
    return out


def safe_url(url):
    """The link is kept only if it is https, has no credentials, and its host is news.google.com or an outlet domain (or a subdomain of one)."""
    try:
        p = urllib.parse.urlsplit(url)
    except ValueError:
        return None
    host = (p.hostname or "").lower()
    if p.scheme != "https" or p.username or p.password or not host or len(url) > news.MAX_URL:
        return None
    if any(host == h or host.endswith("." + h) for h in LINK_HOSTS):
        return url
    return None


def kinds_of(item):
    tags, low = set(item["tags"]), item["title"].lower()
    kinds = []
    if tags & MACRO_TAGS:
        kinds.append("macro")
    if "btc" in tags:
        kinds.append("BTC")
    if tags & INSTITUTIONAL_TAGS or any(w in low for w in INSTITUTIONAL_WORDS):
        kinds.append("institutional")
    return kinds


OUTLET_NAMES = {"reuters.com": "Reuters", "bloomberg.com": "Bloomberg", "ft.com": "Financial Times", "wsj.com": "The Wall Street Journal", "cnbc.com": "CNBC",
                "coindesk.com": "CoinDesk", "theblock.co": "The Block", "decrypt.co": "Decrypt", "cointelegraph.com": "Cointelegraph", "apnews.com": "Associated Press",
                "bbc.com": "BBC", "bbc.co.uk": "BBC", "nytimes.com": "The New York Times", "forbes.com": "Forbes", "marketwatch.com": "MarketWatch", "yahoo.com": "Yahoo Finance",
                "barrons.com": "Barron's", "economist.com": "The Economist", "theguardian.com": "The Guardian", "fortune.com": "Fortune", "businessinsider.com": "Business Insider"}


def source_name(source, domain):
    """Full outlet name for display: a known domain (or subdomain) maps to its proper name, otherwise the feed's own source title (cleaned, bounded)."""
    d = str(domain or "").lower()
    for dom, name in OUTLET_NAMES.items():
        if d == dom or d.endswith("." + dom):
            return name
    s = " ".join(str(source or "").split())[:60]
    return s or d[:60] or "Unknown source"


def collect(fetch, now, pause=0.15):
    """-> (stories newest first, report). Stories with no macro, BTC or institutional kind (for example gold only) are dropped."""
    errors = []

    def rec(url):
        try:
            return fetch(url)
        except Exception as e:                          # keep the real (fixed-text) error for the response; the collector itself only counts the failure
            errors.append("%s: %s" % (type(e).__name__, str(e)[:100]))
            raise
    items, rep = news.collect(rec, now, window_h=WINDOW_H, pause=pause, qlist=qlist())
    rep["errors"] = sorted(set(errors))[:5]
    out = []
    for it in items:
        kinds = kinds_of(it)
        if not kinds:
            continue
        out.append({"title": it["title"], "source": it["source"], "sourceName": source_name(it["source"], it["source_domain"]), "domain": it["source_domain"], "url": safe_url(it["url"]), "ts": it["ts"], "kinds": kinds,
                    "tags": sorted(str(t)[:30] for t in it["tags"])[:10], "trusted": bool(it["trusted_source"])})
    out.sort(key=lambda s: -s["ts"])
    return out[:MAX_ITEMS], rep


def default_fetch():
    return net.make_fetch(90, tries=1, timeout=8)
