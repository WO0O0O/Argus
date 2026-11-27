"""Deterministic markdown summary (summary.md) and short texts. The Claude-written narrative (brief.md) is a separate file produced by the session (docs/MACRO_BRIEF.md section 7)."""
from src.brief import score as sc

TOP_N = 12


def esc(s):
    return str(s).replace("[", "(").replace("]", ")").replace("\n", " ")


def top_items(items, n=TOP_N):
    return sorted(items, key=lambda i: (-i.get("rank", i.get("n_tags", 0)), -i["ts"]))[:n]


def _f(x, d=2):
    return "n/a" if x is None else ("%.*f" % (d, x))


def short_text(metrics, score):
    ev = metrics.get("events", {}).get("today", [])
    return "MACRO BRIEF %s | %s (%+d of +-%d), confidence %s, %d of %d components available%s | information only, no forecast" % (
        metrics["date"], score["label"], score["total"], score["max_abs"], score["confidence"], score["available"], score["components_n"],
        " | EVENT TODAY: " + ", ".join(e["label"] for e in ev) if ev else "")


def summary_md(metrics, score, items, report):
    L = ["# Macro brief data summary %s (UTC)" % metrics["date"], "",
         "**Score (%s): %s, total %+d of +-%d, confidence %s.** %d of %d components available. %s" % (score["version"], score["label"], score["total"], score["max_abs"], score["confidence"],
                                                                                           score["available"], score["components_n"], score["disclaimer"]), "",
         "| Component | Value | Mapped | As of | Detail |", "|---|---|---|---|---|"]
    for k in sc.ORDER:
        c = score["components"][k]
        L.append("| %s | %s | %s | %s | %s |" % (k, "n/a" if c["value"] is None else c["value"], ("%+d" % c["mapped"]) if c["available"] else "unavailable", c["as_of"] or "", esc(c["detail"])))
    ev = metrics.get("events", {})
    L += ["", "## Events (NFP, CPI, PPI, FOMC only)", ""]
    if not ev.get("ok") or not ev.get("covered"):
        L.append("- The event calendar does NOT cover today or is unreadable: check an economic calendar yourself.")
    L += ["- Today: " + (", ".join("%s at %s" % (e["label"], e["release_utc"]) for e in ev.get("today", [])) or "none listed"),
          "- Tomorrow: " + (", ".join("%s at %s" % (e["label"], e["release_utc"]) for e in ev.get("tomorrow", [])) or "none listed"),
          "- Not checked by code: GDP, retail sales, PCE, jobless claims, minutes, Fed speeches.", "", "## Prices", ""]
    for n, p in metrics.get("prices", {}).items():
        L.append("- %s: %s (prev close %s on %s, %+.2f%% since; source %s)%s" % (n, _f(p.get("price")), _f(p.get("prev_close")), p.get("prev_close_date"), 100 * p.get("change_vs_prev_close", 0), p.get("close_source"),
                                                                                  " " + p["note"] if p.get("note") else "") if p.get("ok") else "- %s: unavailable (%s)" % (n, p.get("error")))
    L += ["", "## Levels from the radar (live indicator, not an edge)", ""]
    for n, r in metrics.get("levels", {}).items():
        if not r.get("ok"):
            L.append("- %s: %s" % (n, r.get("error")))
            continue
        fmt = lambda rows: "; ".join("%s %s %s-%s (%+.1f%%, score %s)" % (x["tf"], x["tier"], x["bottom"], x["top"], x["distance_pct"], x["score"]) for x in rows) or "none"
        L.append("- %s at %s%s. Above: %s. Below: %s. Inside: %s." % (n, r["price"], " (STALE radar state, %d s old)" % r["state_age_s"] if r["stale"] else "", fmt(r["above"]), fmt(r["below"]), fmt(r["inside"])))
    L += ["", "## Context numbers (not scored)", ""]
    oi = metrics.get("open_interest", {})
    L.append("- BTC open interest: " + ("%.0f BTC now, %s vs last daily close (not scored)" % (oi["btc_now"], "n/a" if oi.get("change_vs_last_close") is None else "%+.1f%%" % (100 * oi["change_vs_last_close"])) if oi.get("ok") else "unavailable"))
    for sid, b in metrics.get("fred", {}).items():
        L.append("- %s: %s" % (sid, "%s on %s (%d days old)" % (b["last"], b["last_date"], b["stale_days"]) if b.get("ok") else b.get("error")))
    L += ["", "## News (%d items kept; tone is NOT scored; top %d by rank = drivers matched + 2 for a trusted outlet, then newest)" % (len(items), TOP_N), ""]
    for i in top_items(items):
        L.append("- [%s](%s) (%s, %s, %.0fh ago) tags: %s" % (esc(i["title"]), i["url"], esc(i["source"]), i["published_utc"], i["age_h"], ", ".join(i["tags"])))
    L += ["", "Collector: %d of %d news queries succeeded%s; %d raw items, dropped %s." % (report["ok"], report["queries"], (" (failed: " + ", ".join(report["failed"]) + ")") if report["failed"] else "", report["raw"], report["dropped"]),
          "Links open Google News redirects; publisher paywalls apply. Source terms of the Google News feed: UNVERIFIED (personal use only)."]
    return "\n".join(L) + "\n"
