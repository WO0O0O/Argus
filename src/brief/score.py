"""Rule-based macro score, version v1. Pure function of metrics.json: no network, no clock, no news.

DECLARED 2026-11-24, BEFORE ANY OUTCOME WAS LOOKED AT, AND NOT TUNED. A change to any number below is a NEW VERSION (score v2) with its own forward log; it must never edit v1 after
outcomes exist. A test pins these values. The score says "macro tailwind or headwind for BTC and gold, read as risk appetite plus liquidity"; it is an information summary,
NOT a forecast, and no predictive value is claimed or tested here (docs/MACRO_BRIEF.md). News tone is deliberately NOT scored by code.

Each component maps to -1, 0 or +1 (+1 = tailwind). An unavailable component maps to 0 and counts against coverage and confidence.
"""
VERSION = "v1"
DECLARED = "2026-11-24"
STALE_MAX_DAYS = {"dollar": 10, "real_yield": 10, "vix": 10, "liquidity": 21}
T = {
    "dollar_change_5obs": 0.003,        # broad dollar index, latest vs 5 observations earlier: <= -0.30% -> +1, >= +0.30% -> -1
    "real_yield_change_5obs": 0.10,     # DFII10 in percentage points over 5 observations: <= -0.10 -> +1, >= +0.10 -> -1
    "vix_calm": 16.0,                   # VIX <= 16 -> +1
    "vix_stress": 25.0,                 # VIX >= 25 -> -1
    "liquidity_change_4w_bn": 50.0,     # net liquidity (WALCL - TGA - RRP) 4 weekly observations: >= +50bn -> +1, <= -50bn -> -1
    "funding_crowded_long": 0.0003,     # mean of the last 9 BTC perp funding settlements (per 8h): >= 0.0003 -> -1 (crowded longs), <= 0 -> +1 (shorts pay)
    "fng_fear": 25, "fng_greed": 75,    # fear and greed: <= 25 -> +1 (contrarian), >= 75 -> -1
    "label_bull": 2, "label_bear": -2,  # total >= +2 BULLISH, <= -2 BEARISH, else NEUTRAL
    "conf_high_abs": 4, "conf_min_available": 5,
}
ORDER = ["dollar", "real_yield", "vix", "liquidity", "funding", "event_risk", "fear_greed"]
RULES = {
    "dollar": "broad dollar, latest vs 5 observations earlier: change <= -0.30% -> +1; >= +0.30% -> -1; else 0",
    "real_yield": "10y real yield, latest minus 5 observations earlier: <= -0.10 pp -> +1; >= +0.10 pp -> -1; else 0",
    "vix": "VIX close: <= 16 -> +1; >= 25 -> -1; else 0",
    "liquidity": "net liquidity (Fed balance sheet - TGA - reverse repo), change over 4 weekly observations: >= +50bn -> +1; <= -50bn -> -1; else 0",
    "funding": "mean of last 9 BTC perpetual funding settlements: >= 0.0003 -> -1; <= 0 -> +1; else 0",
    "event_risk": "an NFP, CPI, PPI or FOMC release today (UTC) in config/macro_blackouts.csv -> -1; none -> 0 (never +1); date not covered by the file -> unavailable",
    "fear_greed": "fear and greed index: <= 25 -> +1 (contrarian); >= 75 -> -1; else 0",
}


def _comp(value, mapped, as_of, detail=""):
    return {"value": value, "mapped": mapped, "available": True, "as_of": as_of, "detail": detail, "rule": ""}


def _na(why):
    return {"value": None, "mapped": 0, "available": False, "as_of": None, "detail": why, "rule": ""}


def _fred_ok(b, key):
    return bool(b and b.get("ok")) and b.get("stale_days", 999) <= STALE_MAX_DAYS[key] and len(b.get("obs", [])) >= 6


def _tri(x, lo, hi, inverse=False):
    """+1 when x <= lo, -1 when x >= hi, else 0 (inverse swaps the signs)."""
    m = 1 if x <= lo else (-1 if x >= hi else 0)
    return -m if inverse else m


def compute(metrics):
    fred = metrics.get("fred", {})
    c = {}
    b = fred.get("DTWEXBGS")
    if _fred_ok(b, "dollar"):
        chg = b["last"] / b["obs"][-6][1] - 1.0
        c["dollar"] = _comp(round(chg, 5), _tri(chg, -T["dollar_change_5obs"], T["dollar_change_5obs"]), b["last_date"], "change vs 5 observations earlier (%s)" % b["obs"][-6][0])
    else:
        c["dollar"] = _na("broad dollar series missing or stale")
    b = fred.get("DFII10")
    if _fred_ok(b, "real_yield"):
        d = b["last"] - b["obs"][-6][1]
        c["real_yield"] = _comp(round(d, 3), _tri(d, -T["real_yield_change_5obs"], T["real_yield_change_5obs"]), b["last_date"], "pp change vs %s; level %.2f" % (b["obs"][-6][0], b["last"]))
    else:
        c["real_yield"] = _na("real yield series missing or stale")
    b = fred.get("VIXCLS")
    if _fred_ok(b, "vix"):
        c["vix"] = _comp(b["last"], _tri(b["last"], T["vix_calm"], T["vix_stress"], inverse=False), b["last_date"], "VIX close")
    else:
        c["vix"] = _na("VIX missing or stale")
    nl = metrics.get("net_liquidity") or {}
    if nl.get("ok") and nl.get("stale_days", 999) <= STALE_MAX_DAYS["liquidity"]:
        ch = nl["change_4w_bn"]
        c["liquidity"] = _comp(ch, 1 if ch >= T["liquidity_change_4w_bn"] else (-1 if ch <= -T["liquidity_change_4w_bn"] else 0), nl["date"], "net liquidity %.0fbn, change vs %s" % (nl["net_liq_bn"], nl["prior_date"]))
    else:
        c["liquidity"] = _na("net liquidity unavailable or stale")
    f = metrics.get("funding") or {}
    if f.get("ok"):
        a = f["avg9"]
        c["funding"] = _comp(round(a, 7), -1 if a >= T["funding_crowded_long"] else (1 if a <= 0 else 0), f.get("last_utc"), "mean of last 9 settlements")
    else:
        c["funding"] = _na("funding unavailable")
    ev = metrics.get("events") or {}
    if ev.get("ok") and ev.get("covered"):
        n = len(ev.get("today", []))
        c["event_risk"] = _comp(n, -1 if n else 0, metrics.get("date"), ", ".join(e["label"] for e in ev.get("today", [])) or "no NFP/CPI/PPI/FOMC today")
    else:
        c["event_risk"] = _na("calendar does not cover today or is unreadable: check the event calendar yourself")
    g = metrics.get("fear_greed") or {}
    if g.get("ok"):
        v = g["value"]
        c["fear_greed"] = _comp(v, 1 if v <= T["fng_fear"] else (-1 if v >= T["fng_greed"] else 0), g.get("date"), g.get("classification", ""))
    else:
        c["fear_greed"] = _na("fear and greed unavailable")
    for k in ORDER:
        c[k]["rule"] = RULES[k]
    total = sum(c[k]["mapped"] for k in ORDER)
    n_av = sum(1 for k in ORDER if c[k]["available"])
    label = "BULLISH" if total >= T["label_bull"] else ("BEARISH" if total <= T["label_bear"] else "NEUTRAL")
    if n_av < T["conf_min_available"]:
        conf = "LOW"
    elif label == "NEUTRAL":
        conf = "MEDIUM"
    else:
        conf = "HIGH" if abs(total) >= T["conf_high_abs"] else "MEDIUM"
    return {"version": VERSION, "declared": DECLARED, "total": total, "max_abs": len(ORDER), "label": label, "confidence": conf, "available": n_av, "components_n": len(ORDER),
            "components": {k: c[k] for k in ORDER}, "thresholds": dict(T),
            "disclaimer": "Rule-based summary of macro conditions. Not a forecast; no predictive value is claimed. News tone is not scored."}
