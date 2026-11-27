"""Trade journal (work order 6). Local, standard library only, no network, no broker, no orders, no Telegram. Evidence tier: INFORMATION (it records; it proves nothing by itself).

    python3 -I scripts/journal.py add --symbol BTCUSD --side long --entry 82500 --size 0.25 --stop 81200 --target 84000 \\
        --thesis "No bad news behind the drop, DXY soft, Fed speakers calm" --tag fear-flush --tag support-touch
    python3 -I scripts/journal.py close --id T0001 --price 83900 --reason target
    python3 -I scripts/journal.py list [--all]
    python3 -I scripts/journal.py show-stats
    python3 -I scripts/journal.py correct --id T0001 --set entry_price=82490 --reason "typo"     (a NEW line; history is never edited)

Data: data/journal/journal.jsonl (git-ignored, append-only; see src/journal/store.py). Times are UTC, written 2026-11-24T09:30:00Z; with no --time the entry is stamped NOW.
Tags (fixed list): macro-regime, support-touch, resistance-touch, fear-flush, news, other. The thesis is ONE line (200 characters at most).

AUTOMATIC CONTEXT at entry (live side, read-only, never written):
  - radar: the SR radar's tier for a channel that holds your entry price (a 0.25 percent band around its edges, a declared default), read through app/channels.py, the app's own
    accessor of the radar state file. Only when the entry time is within 10 minutes of NOW (a trade logged later would otherwise be matched to levels that did not exist then),
    the radar is running (state fresh) and the symbol has a radar (BTCUSD, XAUUSD via the PAXG gold proxy). Otherwise the field stays empty and says why.
  - macro brief: the day's score (total -7..+7, label, confidence) read through app/brief.py, only when the brief folder is for the SAME UTC date as the entry. If the brief was
    generated AFTER the entry time that is recorded (brief_after_entry), because a score produced after the trade could not have informed it.
  --radar-tier and --brief-score override the automatic values (recorded as source "manual"); --no-capture skips both reads.
This file is live-side (like macro_brief.py): research code must not import it (tests/radar/test_separation.py).
"""
import argparse
import datetime as dt
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.journal import store                                                       # noqa: E402

RADAR_SYMBOL = {"BTCUSD": "BTCUSDT", "XAUUSD": "PAXGUSDT"}                          # NAS100 has no radar
BAND = 0.0025                                                                        # a channel "holds" the entry price within 0.25 percent of its edges (judgement default)
CAPTURE_WINDOW_S = 600
FUTURE_SLACK_S = 300


def _now():
    return dt.datetime.now(dt.timezone.utc)


def radar_context(symbol, entry_price, entry_dt, now_dt, channels=None):
    """Radar tier at entry from the app's read-only channels view. Returns a dict that always says what happened."""
    sid = RADAR_SYMBOL.get(symbol)
    if sid is None:
        return {"state": "no-radar-for-symbol"}
    if abs((now_dt - entry_dt).total_seconds()) > CAPTURE_WINDOW_S:
        return {"state": "not-captured-entry-time-not-now"}
    if channels is None:
        from app.channels import ChannelsView
        channels = ChannelsView()
    d = channels.get(sid)
    if not d.get("present"):
        return {"state": "radar-not-running"}
    if d.get("stale"):
        return {"state": "radar-stale", "age_s": d.get("ageSeconds")}
    hits = [c for c in d.get("channels", []) if c["bottom"] * (1 - BAND) <= entry_price <= c["top"] * (1 + BAND)]
    out = {"state": "ok", "radar_price": d.get("price"), "age_s": d.get("ageSeconds"), "band": BAND, "market_closed": bool(d.get("marketClosed")), "n_channels_holding_price": len(hits)}
    if hits:
        best = max(hits, key=lambda c: (store.TIERS.index(c["tier"]), c["score"]))
        out.update({"tier": best["tier"], "tf": best["tf"], "top": best["top"], "bottom": best["bottom"], "score": best["score"]})
    else:
        out["tier"] = None
    return out


def brief_context(entry_dt, brief=None):
    """The day's macro-brief score from the app's read-only brief view, only for the entry's own UTC date."""
    if brief is None:
        from app.brief import BriefView
        brief = BriefView()
    b = brief.get()
    day = entry_dt.strftime("%Y-%m-%d")
    if not b.get("present"):
        return {"state": "no-brief"}
    if b.get("date") != day:
        return {"state": "brief-is-for-another-day", "brief_date": b.get("date")}
    out = {"state": "ok", "total": b.get("total"), "label": b.get("label"), "confidence": b.get("confidence"), "version": b.get("version"), "asof_utc": b.get("asof")}
    try:
        asof = dt.datetime.strptime(b.get("asof") or "", "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=dt.timezone.utc)
        out["brief_after_entry"] = asof > entry_dt
    except ValueError:
        out["brief_after_entry"] = None
    return out


def build_entry(a, now_dt, channels=None, brief=None):
    entry_dt = store.parse_time(a.time) if a.time else now_dt.replace(microsecond=0)
    if (entry_dt - now_dt).total_seconds() > FUTURE_SLACK_S:
        raise store.JournalError("the entry time is in the future")
    tags = []
    for t in a.tag or []:
        tags += [x for x in t.replace(",", " ").split() if x]
    f = {"symbol": a.symbol, "side": a.side, "entry_price": a.entry, "entry_time": store.fmt_time(entry_dt), "size": a.size, "stop": a.stop, "target": a.target, "thesis": a.thesis, "tags": tags,
         "radar_tier": a.radar_tier, "brief_score": a.brief_score}
    ctx = {}
    if not a.no_capture:
        ctx["radar_at_entry"] = radar_context(a.symbol, a.entry, entry_dt, now_dt, channels)
        ctx["brief_at_entry"] = brief_context(entry_dt, brief)
        if f["radar_tier"] is None and ctx["radar_at_entry"].get("tier"):
            f["radar_tier"] = ctx["radar_at_entry"]["tier"]
            ctx["radar_tier_source"] = "auto"
        if f["brief_score"] is None and ctx["brief_at_entry"].get("state") == "ok" and isinstance(ctx["brief_at_entry"].get("total"), int) and ctx["brief_at_entry"].get("brief_after_entry") is False:        # None (missing or unparseable as-of time) means "cannot show the brief existed before the entry": do not use
            f["brief_score"] = ctx["brief_at_entry"]["total"]
            ctx["brief_score_source"] = "auto"
    if a.radar_tier is not None:
        ctx["radar_tier_source"] = "manual"
    if a.brief_score is not None:
        ctx["brief_score_source"] = "manual"
    clean = store.validate_fields(f)
    line = dict(clean)
    line.update({"kind": "entry", "v": store.VERSION, "logged_utc": store.fmt_time(now_dt.replace(microsecond=0)), "context": ctx})
    return line


def fmt_row(t):
    ex = "open" if not t["closed"] else "%s %s (%s)" % (t["exit_price"], t["exit_time"], t["reason"])
    return "%s %s %s %s @ %s x%s stop %s target %s | %s | tags %s | tier %s brief %s | %s%s" % (
        t["id"], t["entry_time"], t["symbol"], t["side"], t["entry_price"], t["size"], t["stop"], t["target"], ex, ",".join(t["tags"]), t["radar_tier"] or "-",
        "-" if t["brief_score"] is None else "%+d" % t["brief_score"], t["thesis"], "  [VOID]" if t["voided"] else "")


def _p(x, d=1, pc=False):
    if x is None:
        return "n/a"
    return ("%.*f%%" % (d, x * 100)) if pc else ("%.*f" % (d, x))


def _ci(c, pc=False, d=2):
    return "n/a" if c is None else "[%s, %s]" % (_p(c[0], d, pc), _p(c[1], d, pc))


def stat_line(label, s):
    return "%-24s n=%-3d wins %d (%s, 95%% CI %s) | mean return %s %s | mean R %s %s (n=%d) | PF %s | points %+.0f%s" % (
        label, s["n"], s["wins"], _p(s["win_rate"], 0, True), _ci(s["win_rate_ci95"], True, 0), _p(s["mean_return"], 3, True), _ci(s["mean_return_ci95"], True, 3),
        _p(s["mean_r"], 2), _ci(s["mean_r_ci95"]), s["n_r"], _p(s["profit_factor"], 2), s["total_points"], "  UNDERPOWERED" if s["underpowered"] else "")


def show_stats(trades, out=print, unreadable=0, ignored=0):
    if unreadable or ignored:
        out("WARNING: %d line(s) in the journal file are not readable JSON objects and %d broke a rule and were ignored by the replay (the file keeps them)." % (unreadable, ignored))
    cl = [t for t in trades if t["closed"] and not t["voided"]]
    out("Trade journal statistics: %d closed, %d open, %d voided. DESCRIPTIVE ONLY: under 30 trades nothing here is evidence of edge; groups overlap (a trade with 2 tags is in both)."
        % (len(cl), sum(1 for t in trades if not t["closed"] and not t["voided"]), sum(1 for t in trades if t["voided"])))
    out(stat_line("ALL", store.stats(trades)))
    for title, fn in (("By tag", store.tag_stats), ("By radar tier at entry", store.tier_stats), ("By macro-brief score at entry", store.brief_stats)):
        out(title + ":")
        g = fn(trades)
        for k, v in g.items():
            out("  " + stat_line(k, v))
        if not g:
            out("  (no closed trades)")
    out("Points = price points x size, gross of swap and spread (BTCUSD: US dollars at 1 lot = 1 BTC). R = result divided by the planned stop distance.")


def parse_set(items):
    ch = {}
    for it in items or []:
        if "=" not in it:
            raise store.JournalError("--set needs field=value")
        k, v = it.split("=", 1)
        if k == "voided":
            ch[k] = v.lower() in ("1", "true", "yes")
        elif k not in store.EDITABLE:
            raise store.JournalError("field %r cannot be corrected; allowed: %s, voided" % (k, ", ".join(store.EDITABLE)))
        elif k == "tags":
            ch[k] = [x for x in v.replace(",", " ").split() if x]
        elif k in ("entry_price", "size", "stop", "target", "exit_price"):
            try:
                ch[k] = None if v.lower() == "none" and k in ("stop", "target") else float(v)
            except ValueError:
                raise store.JournalError("%s must be a number" % k)
        elif k == "brief_score":
            try:
                ch[k] = None if v.lower() == "none" else int(v)
            except ValueError:
                raise store.JournalError("brief_score must be an integer")
        elif k == "radar_tier":
            ch[k] = None if v.lower() == "none" else v
        else:
            ch[k] = v
    if not ch:
        raise store.JournalError("nothing to correct")
    return ch


def make_parser():
    p = argparse.ArgumentParser(prog="journal.py", description="Local append-only trade journal (information only; no orders, no network).")
    p.add_argument("--file", default=store.JOURNAL_PATH, help="journal file (default data/journal/journal.jsonl)")
    sub = p.add_subparsers(dest="cmd", required=True)
    a = sub.add_parser("add", help="log a new trade at entry")
    a.add_argument("--symbol", required=True, choices=store.SYMBOLS)
    a.add_argument("--side", required=True, choices=store.SIDES)
    a.add_argument("--entry", required=True, type=float, help="entry price")
    a.add_argument("--time", help="entry time UTC, 2026-11-24T09:30:00Z (default: now)")
    a.add_argument("--size", required=True, type=float, help="lots")
    a.add_argument("--stop", type=float, help="planned stop price")
    a.add_argument("--target", type=float, help="planned target price")
    a.add_argument("--thesis", required=True, help="ONE-line macro thesis")
    a.add_argument("--tag", action="append", required=True, help="one or more of: " + ", ".join(store.TAGS) + " (repeat or comma-separate)")
    a.add_argument("--radar-tier", choices=store.TIERS, help="override the automatic radar tier")
    a.add_argument("--brief-score", type=int, help="override the automatic macro-brief score (-7..+7)")
    a.add_argument("--no-capture", action="store_true", help="do not read the radar or the brief")
    c = sub.add_parser("close", help="close a trade")
    c.add_argument("--id", required=True)
    c.add_argument("--price", required=True, type=float)
    c.add_argument("--time", help="exit time UTC (default: now)")
    c.add_argument("--reason", required=True, choices=store.REASONS)
    c.add_argument("--note")
    l = sub.add_parser("list", help="list trades (open ones by default)")
    l.add_argument("--all", action="store_true")
    sub.add_parser("show-stats", help="statistics: overall, by tag, by radar tier, by brief score")
    k = sub.add_parser("correct", help="append a correction line (history is never edited)")
    k.add_argument("--id", required=True)
    k.add_argument("--set", action="append", help="field=value (repeatable); voided=true hides the trade from the statistics")
    k.add_argument("--reason", required=True)
    return p


def main(argv=None, now=None, channels=None, brief=None, out=print):
    args = make_parser().parse_args(argv)
    now_dt = now if now is not None else _now()
    path = args.file
    lines = store.read_lines(path)
    try:
        if args.cmd == "add":
            line = build_entry(args, now_dt, channels, brief)
            line = store.append_line(line, path, assign_id=True)
            out("logged %s: %s %s %s @ %s" % (line["id"], line["symbol"], line["side"], line["size"], line["entry_price"]))
            out("radar: %s | tier recorded: %s | brief: %s | score recorded: %s" % (line["context"].get("radar_at_entry", {}).get("state", "skipped"), line["radar_tier"] or "none",
                                                                                   line["context"].get("brief_at_entry", {}).get("state", "skipped"), line["brief_score"]))
        elif args.cmd == "close":
            tr = {t["id"]: t for t in store.fold(lines)}
            if args.id not in tr:
                raise store.JournalError("no such trade id")
            if tr[args.id]["closed"]:
                raise store.JournalError("already closed; use: correct --id %s --set exit_price=..." % args.id)
            t = args.time or store.fmt_time(now_dt.replace(microsecond=0))
            if store.parse_time(t) > now_dt + dt.timedelta(seconds=FUTURE_SLACK_S):
                raise store.JournalError("the exit time is in the future")
            c = {"kind": "close", "v": store.VERSION, "id": args.id, "exit_price": args.price, "exit_time": t, "reason": args.reason, "note": args.note,
                 "logged_utc": store.fmt_time(now_dt.replace(microsecond=0))}
            store.validate_close(tr[args.id]["entry_time"], c)
            store.append_line(c, path)
            r = dict(tr[args.id])
            r.update({"exit_price": args.price, "closed": True})
            out("closed %s: %+.3f%% price move, %+.0f points" % (args.id, store.signed_return(r) * 100, store.points_pnl(r)))
        elif args.cmd == "list":
            ts = [t for t in store.fold(lines) if args.all or (not t["closed"] and not t["voided"])]
            for t in ts:
                out(fmt_row(t))
            if not ts:
                out("(no %strades)" % ("" if args.all else "open "))
        elif args.cmd == "show-stats":
            trs, ign = store.fold_report(lines)
            show_stats(trs, out, store.count_unreadable(path), ign)
        elif args.cmd == "correct":
            tr = {t["id"]: t for t in store.fold(lines)}
            if args.id not in tr:
                raise store.JournalError("no such trade id")
            ch = parse_set(args.set)
            probe = store.fold(lines + [{"kind": "correction", "id": args.id, "changes": ch}])
            if [t for t in probe if t["id"] == args.id][0]["corrections"] != tr[args.id]["corrections"] + 1:
                raise store.JournalError("that correction is invalid (it would break a rule); nothing written")
            store.append_line({"kind": "correction", "v": store.VERSION, "id": args.id, "changes": ch, "reason": store.clean_text(args.reason, "reason", 200),
                               "logged_utc": store.fmt_time(now_dt.replace(microsecond=0))}, path)
            out("correction appended for %s" % args.id)
    except store.JournalError as e:
        out("refused: %s" % e)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
