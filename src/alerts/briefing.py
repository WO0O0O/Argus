"""Daily briefing (INFORMATION, not a trade signal) and the forward scoring of the owner's own 'bullish today' calls.

The briefing states regime flags RG1-RG5 from completed DAILY closes, the volatility state from hourly ranges, the day's macro releases from the real calendar,
the session window, open alerts, the breaker and skim state, and the owner's call scoreboard. It carries the INFORMATION evidence tier and says plainly that the
regime flags have not been shown to predict returns (Phase 4 found no regime filter that produced a candidate).
"""
import time

from src.explore.conditions import VolCond
from src.explore.regimes import RegimeTracker

from . import constants as C
from . import evidence

RG_NAMES = (("RG1", "price above its 100-day average"), ("RG2", "20-day EMA above 50-day EMA"), ("RG3", "daily MACD histogram above zero"),
            ("RG4", "calm: 30-day volatility below its 1-year median"), ("RG5", "not a bear market (90-day return above -20%)"))


def _yn(v):
    return "not enough history" if v is None else ("yes" if v else "no")


def regime_flags(daily_closes):
    t = RegimeTracker()
    for c in daily_closes:
        t.push(c)
    return dict(t.flags) if daily_closes else {k: None for k, _ in RG_NAMES}


def vol_state(rows):
    """('low'|'normal'|'high'|'unknown', range_pct_of_last_24h). Uses the same VolCond as the research conditions."""
    if len(rows) < 24 * 60 * 2:
        return "unknown", None
    lo, hi = VolCond("v_low", "low"), VolCond("v_high", "high")
    for r in rows:
        lo.update(r[0], r[1], r[2], r[3], r[4])
        hi.update(r[0], r[1], r[2], r[3], r[4])
    last = rows[-1][0]
    day = [r for r in rows if r[0] > last - 86400]
    rng = (max(r[2] for r in day) - min(r[3] for r in day)) / rows[-1][4] * 100.0 if day else None
    if hi.open(last):
        return "high", rng
    if lo.open(last):
        return "low", rng
    return "normal", rng


def score_calls(calls, rows, now):
    """Resolve each call against the stored bars: the return from the call price to the last close of that UTC day (and 24 hours after the call).
    A bullish call is a hit if the day return is above zero; a not-bullish call is a hit if it is not above zero."""
    out = []
    for c in calls:
        d0 = calendar_ts(c["date"])
        end = d0 + 86400
        res = {"date": c["date"], "view": c["view"], "price": c["price"], "day_return": None, "hit": None, "ret_24h": None}
        if now >= end:
            last = [r for r in rows if d0 <= r[0] < end]
            if last and last[-1][0] >= end - 5 * 60:
                res["day_return"] = last[-1][4] / c["price"] - 1.0
                res["hit"] = (res["day_return"] > 0) if c["view"] == "bullish" else (res["day_return"] <= 0)
        t24 = c["price_ts"] + 86400
        if now >= t24:
            nxt = [r for r in rows if r[0] >= t24]
            if nxt and nxt[0][0] <= t24 + 10 * 60:
                res["ret_24h"] = nxt[0][4] / c["price"] - 1.0
        out.append(res)
    return out


def calendar_ts(date_str):
    import calendar
    return calendar.timegm(time.strptime(date_str, "%Y-%m-%d"))


def call_summary(scored):
    done = [s for s in scored if s["hit"] is not None]
    if not done:
        return "no call has resolved yet"
    hits = sum(1 for s in done if s["hit"])
    bull = [s["day_return"] for s in done if s["view"] == "bullish"]
    non = [s["day_return"] for s in done if s["view"] == "not-bullish"]
    txt = "%d resolved, %d hits (%.0f%%)" % (len(done), hits, hits / len(done) * 100)
    if bull:
        txt += "; mean day return after bullish calls %+.2f%%" % (sum(bull) / len(bull) * 100)
    if non:
        txt += "; after not-bullish calls %+.2f%%" % (sum(non) / len(non) * 100)
    if len(done) < 30:
        txt += ". Too few calls (under 30) to mean anything"
    return txt


STALE_WARN_MINUTES = 15


def build_briefing(now, rows, daily_closes, log, calendar, mode, liveness=None, daily_last_ts=None):
    """-> (text, data). `daily_closes` are COMPLETED daily closes only (oldest first). `liveness` is a line proving the loop is running; `daily_last_ts` the day-start of the
    newest daily close (a warning is printed if the price data or the daily closes are stale)."""
    date = time.strftime("%Y-%m-%d", time.gmtime(now))
    L = ["DAILY BRIEFING %s (UTC)  (INFORMATION ONLY: not a trade signal, no order placed)" % date, evidence.line("INFORMATION")]
    if liveness:
        L.append(liveness)
    warn = []
    if not rows:
        warn.append("no price data at all")
    elif (now - (rows[-1][0] + 60)) / 60.0 > STALE_WARN_MINUTES:
        warn.append("the newest price bar is %.0f minutes old" % ((now - (rows[-1][0] + 60)) / 60.0))
    if daily_last_ts is not None and now - daily_last_ts > 3 * 86400:
        warn.append("the newest daily close is %.0f days old" % ((now - daily_last_ts) / 86400.0))
    if warn:
        L.append("WARNING: STALE DATA (%s). Do not rely on this briefing." % "; ".join(warn))
    if rows:
        last = rows[-1]
        age = (now - (last[0] + 60)) / 60.0
        p24 = [r for r in rows if r[0] <= last[0] - 86400]
        chg = (" (%+.2f%% over 24 h)" % ((last[4] / p24[-1][4] - 1) * 100)) if p24 else ""
        L.append("BTC about %.0f%s; last closed bar %.0f minutes old" % (last[4], chg, max(0.0, age)))
    else:
        L.append("BTC price: no recent bars available")
    if len(daily_closes) >= 8:
        L.append("7-day change %+.1f%%" % ((daily_closes[-1] / daily_closes[-8] - 1) * 100))
    flags = regime_flags(daily_closes)
    L.append("Regime rules (completed daily closes, %d days of history):" % len(daily_closes))
    for k, name in RG_NAMES:
        L.append("  %s %s: %s" % (k, name, _yn(flags.get(k))))
    vs, rng = vol_state(rows)
    L.append("Volatility: %s%s" % (vs, ("  (24 h range %.1f%% of price)" % rng) if rng is not None else ""))
    d0 = int(now) // 86400 * 86400
    if calendar.covers(d0) and calendar.covers(d0 + 86399):
        ev = calendar.events_between(d0, d0 + 2 * 86400)
        today = [e for e in ev if e[1] < d0 + 86400]
        nxt = [e for e in ev if e[1] >= d0 + 86400]
        L.append("Macro releases today: " + (", ".join("%s %s UTC" % (lab.split()[0], time.strftime("%H:%M", time.gmtime(t))) for lab, t in today) if today else "none"))
        if nxt:
            L.append("Tomorrow: " + ", ".join("%s %s UTC" % (lab.split()[0], time.strftime("%H:%M", time.gmtime(t))) for lab, t in nxt))
    else:
        L.append("Macro releases: the calendar does NOT cover today, so BUY alerts are blocked until config/macro_blackouts.csv is extended")
    hour = (now % 86400) / 3600.0
    L.append("Dan Strat window 08:00-17:00 UTC: %s" % ("inside now" if C.WINDOW_START_H <= hour < C.WINDOW_END_H else "outside now (opens in %.1f h)" % ((C.WINDOW_START_H - hour) % 24)))
    opens = 0
    for key in {e["strategy"] for e in log.events() if e.get("event") == "signal" and e.get("type") == "BUY" and e.get("mode") == mode}:
        opens += len(log.armed_buys(key, mode, now))
    L.append("Open alerts (%s): %d. Daily breaker: %s. Skim due: GBP %.0f" % (mode, opens, "ACTIVE" if log.circuit_breaker_active(now, mode) else "off", log.skim_due(mode)))
    scored = score_calls(log.calls(), rows, now)
    today_call = [c for c in log.calls() if c["date"] == date]
    L.append("Your calls so far: " + call_summary(scored))
    if not today_call:
        L.append("Record today's call: python3 scripts/alerts.py call --view bullish   (or not-bullish). Calls cannot be changed.")
    else:
        L.append("Today's call: %s at %.0f" % (today_call[0]["view"], today_call[0]["price"]))
    L.append("Note: the regime rules describe the past; no regime filter has been shown to predict BTC returns (Phase 4: nothing passed).")
    return "\n".join(L), {"date": date, "flags": flags, "vol": vs, "open_alerts": opens}
