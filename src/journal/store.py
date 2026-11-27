"""Trade journal storage and statistics (work order 6). Standard library only, Python 3.9 compatible, NO network, NO radar or brief file access.

The journal is an append-only JSON-lines file (data/journal/journal.jsonl, git-ignored). History is never edited: a correction is a NEW line that names the entry id and the
changed fields; fold() replays the lines in order, so the latest correction wins and the original line stays in the file. Line kinds:
  entry       a trade opened (symbol, side, entry price and time, size, planned stop and target, one-line macro thesis, tags, optional context captured at entry)
  close       exit price, exit time, reason (one close per trade; a second close is refused, correct it instead)
  correction  {"id": ..., "changes": {field: value}, "reason": ...}; changes are validated against the same rules as entry and close; "voided": true hides a trade from the statistics
Everything here is DESCRIPTIVE. Statistics on a small n are shown with their n and interval and make no claim of edge (docs/JOURNAL_AND_ATTRIBUTION.md).
"""
import datetime as dt
import json
import math
import os
import random
import re

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
JOURNAL_DIR = os.path.join(ROOT, "data", "journal")
JOURNAL_PATH = os.path.join(JOURNAL_DIR, "journal.jsonl")        # must equal app.journal.JOURNAL_PATH (tested)
VERSION = 1
SYMBOLS = ("BTCUSD", "XAUUSD", "NAS100")
SIDES = ("long", "short")
TAGS = ("macro-regime", "support-touch", "resistance-touch", "fear-flush", "news", "other")
TIERS = ("WEAK", "MODERATE", "STRONG", "MAJOR")
REASONS = ("target", "stop", "breakeven", "manual", "time", "other")
THESIS_MAX = 200
NOTE_MAX = 200
MAX_LINES = 20000
EDITABLE = ("symbol", "side", "entry_price", "entry_time", "size", "stop", "target", "thesis", "tags", "radar_tier", "brief_score", "exit_price", "exit_time", "reason", "note")
TS_FMT = "%Y-%m-%dT%H:%M:%SZ"
TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


class JournalError(ValueError):
    pass


# ---- validation
def parse_time(s):
    """UTC timestamp 'YYYY-MM-DDTHH:MM:SSZ' to an aware datetime. Anything else is refused (no local-time guessing)."""
    if not isinstance(s, str) or not TS_RE.match(s):
        raise JournalError("time must look like 2026-11-24T09:30:00Z (UTC, with the Z)")
    try:
        return dt.datetime.strptime(s, TS_FMT).replace(tzinfo=dt.timezone.utc)
    except ValueError:
        raise JournalError("not a real date and time: %r" % s)


def fmt_time(d):
    return d.astimezone(dt.timezone.utc).strftime(TS_FMT)


def _price(v, name):
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or v <= 0:
        raise JournalError("%s must be a positive number" % name)
    return float(v)


def _opt_price(v, name):
    return None if v is None else _price(v, name)


def clean_tags(tags):
    if isinstance(tags, str):
        tags = [t for t in re.split(r"[,\s]+", tags) if t]
    if not isinstance(tags, (list, tuple)) or not tags:
        raise JournalError("at least one tag is required, from: " + ", ".join(TAGS))
    out = []
    for t in tags:
        if t not in TAGS:
            raise JournalError("unknown tag %r; allowed: %s" % (t, ", ".join(TAGS)))
        if t not in out:
            out.append(t)
    return out


def clean_text(s, name, limit):
    if not isinstance(s, str) or not s.strip():
        raise JournalError("%s is required" % name)
    if "\n" in s or "\r" in s:
        raise JournalError("%s must be ONE line" % name)
    s = s.strip()
    if len(s) > limit:
        raise JournalError("%s is longer than %d characters" % (name, limit))
    return s


def check_levels(side, entry, stop, target):
    if stop is not None and ((side == "long" and stop >= entry) or (side == "short" and stop <= entry)):
        raise JournalError("the stop is on the wrong side of the entry for a %s" % side)
    if target is not None and ((side == "long" and target <= entry) or (side == "short" and target >= entry)):
        raise JournalError("the target is on the wrong side of the entry for a %s" % side)


def validate_fields(f):
    """Validate and normalise a full set of entry fields. Returns a new dict."""
    if f.get("symbol") not in SYMBOLS:
        raise JournalError("symbol must be one of " + ", ".join(SYMBOLS))
    if f.get("side") not in SIDES:
        raise JournalError("side must be long or short")
    out = {"symbol": f["symbol"], "side": f["side"], "entry_price": _price(f.get("entry_price"), "entry price"), "size": _price(f.get("size"), "size"),
           "stop": _opt_price(f.get("stop"), "stop"), "target": _opt_price(f.get("target"), "target"),
           "thesis": clean_text(f.get("thesis"), "thesis", THESIS_MAX), "tags": clean_tags(f.get("tags"))}
    out["entry_time"] = fmt_time(parse_time(f.get("entry_time")))
    check_levels(out["side"], out["entry_price"], out["stop"], out["target"])
    tier = f.get("radar_tier")
    if tier is not None and tier not in TIERS:
        raise JournalError("radar tier must be one of " + ", ".join(TIERS))
    out["radar_tier"] = tier
    bs = f.get("brief_score")
    if bs is not None and (isinstance(bs, bool) or not isinstance(bs, int) or abs(bs) > 7):
        raise JournalError("brief score must be an integer from -7 to +7")
    out["brief_score"] = bs
    return out


def validate_close(entry_time, c):
    px = _price(c.get("exit_price"), "exit price")
    t = parse_time(c.get("exit_time"))
    if t < parse_time(entry_time):
        raise JournalError("the exit is before the entry")
    if c.get("reason") not in REASONS:
        raise JournalError("reason must be one of " + ", ".join(REASONS))
    note = c.get("note")
    return {"exit_price": px, "exit_time": fmt_time(t), "reason": c["reason"], "note": clean_text(note, "note", NOTE_MAX) if note else None}


# ---- file
def read_lines(path=JOURNAL_PATH, limit=MAX_LINES):
    out = []
    try:
        if os.path.islink(path):
            return out
        with open(path, "r", encoding="utf-8") as fh:
            for i, ln in enumerate(fh):
                if i >= limit:
                    break
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except (OSError, ValueError):
        pass
    return out


def _tail_fix(fh):
    """If the file does not end in a newline (a torn last write), add one so the next line starts clean."""
    fh.seek(0, os.SEEK_END)
    if fh.tell() > 0:
        fh.seek(fh.tell() - 1)
        if fh.read(1) != "\n":
            fh.seek(0, os.SEEK_END)
            fh.write("\n")
    fh.seek(0, os.SEEK_END)


def append_line(obj, path=JOURNAL_PATH, assign_id=False):
    """Append ONE line (never rewrite). Refuses a symlink target. flock guards two terminals. A torn last line is closed with a newline first. With assign_id the entry id is
    allocated INSIDE the lock from the lines on disk (two terminals cannot both get the same id). Returns the line written."""
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    if os.path.islink(path):
        raise JournalError("the journal file is a symlink; refusing")
    with open(path, "a+", encoding="utf-8") as fh:
        try:
            import fcntl
            fcntl.flock(fh, fcntl.LOCK_EX)
        except (ImportError, OSError):
            pass
        if assign_id:
            obj = dict(obj)
            obj["id"] = next_id(read_lines(path))
        line = json.dumps(obj, sort_keys=True, separators=(",", ":")) + "\n"
        _tail_fix(fh)
        fh.write(line)
        fh.flush()
        os.fsync(fh.fileno())
    return obj


def count_unreadable(path=JOURNAL_PATH, limit=MAX_LINES):
    """Lines that are not a JSON object (torn or hand-edited). Valid JSON that fails a rule is counted by fold_report."""
    bad = 0
    try:
        if os.path.islink(path):
            return 0
        with open(path, "r", encoding="utf-8") as fh:
            for i, ln in enumerate(fh):
                if i >= limit:
                    break
                try:
                    if not isinstance(json.loads(ln), dict):
                        bad += 1
                except ValueError:
                    bad += 1
    except (OSError, ValueError):
        pass
    return bad


def next_id(lines):
    n = sum(1 for x in lines if x.get("kind") == "entry")
    return "T%04d" % (n + 1)


# ---- replay
def fold(lines):
    return fold_report(lines)[0]


def fold_report(lines):
    """(trades, n_ignored): n_ignored counts lines that parsed as objects but broke a rule and were skipped by the replay."""
    ignored = 0
    """Replay lines in file order into trades (dicts) in entry order. Bad lines are skipped, never fatal. A trade has 'closed' True once a valid close line exists."""
    trades, order = {}, []
    for x in lines:
        k, i = x.get("kind"), x.get("id")
        if not isinstance(i, str):
            continue
        try:
            if k == "entry" and i not in trades:
                f = validate_fields(x)
                f.update({"id": i, "logged_utc": x.get("logged_utc"), "context": x.get("context") if isinstance(x.get("context"), dict) else {}, "closed": False, "voided": False,
                          "exit_price": None, "exit_time": None, "reason": None, "note": None, "corrections": 0})
                trades[i] = f
                order.append(i)
            elif k == "close" and i in trades and not trades[i]["closed"]:
                trades[i].update(validate_close(trades[i]["entry_time"], x))
                trades[i]["closed"] = True
            elif k == "correction" and i in trades:
                ch = x.get("changes") if isinstance(x.get("changes"), dict) else {}
                t = trades[i]
                new = dict(t)
                for key, v in ch.items():
                    if key == "voided":
                        new["voided"] = bool(v)
                    elif key in EDITABLE:
                        new[key] = v
                f = validate_fields(new)
                if new["closed"]:
                    f.update(validate_close(f["entry_time"], new))
                else:
                    f.update({"exit_price": None, "exit_time": None, "reason": None, "note": None})
                ctx = dict(t["context"])
                for fld in ("radar_tier", "brief_score"):
                    if fld in ch:
                        ctx[fld + "_source"] = "corrected"
                f.update({"id": i, "logged_utc": t["logged_utc"], "context": ctx, "closed": new["closed"], "voided": new["voided"], "corrections": t["corrections"] + 1})
                trades[i] = f
        except JournalError:
            ignored += 1
            continue                                              # an invalid line never changes state (the file keeps it; the replay ignores it)
    return [trades[i] for i in order], ignored


# ---- statistics
def signed_return(t):
    return (1 if t["side"] == "long" else -1) * (t["exit_price"] - t["entry_price"]) / t["entry_price"]


def points_pnl(t):
    """Price points x size (for BTCUSD: US dollars at 1 lot = 1 BTC, UNVERIFIED for other symbols). Gross of swap and spread."""
    return (1 if t["side"] == "long" else -1) * (t["exit_price"] - t["entry_price"]) * t["size"]


def r_multiple(t):
    if t.get("stop") is None:
        return None
    return (1 if t["side"] == "long" else -1) * (t["exit_price"] - t["entry_price"]) / abs(t["entry_price"] - t["stop"])


def wilson(k, n, z=1.96):
    if n == 0:
        return None
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return [max(0.0, c - h), min(1.0, c + h)]


def boot_mean(xs, n_boot=2000, seed=1):
    if len(xs) < 5:
        return None
    rnd = random.Random(seed)
    m = len(xs)
    means = sorted(sum(xs[rnd.randrange(m)] for _ in range(m)) / m for _ in range(n_boot))
    return [means[int(0.025 * n_boot)], means[int(0.975 * n_boot) - 1]]


def stats(trades):
    """Statistics over CLOSED, non-voided trades. Always carries n and the underpowered flag (n under 30); never a claim of edge."""
    cl = [t for t in trades if t["closed"] and not t["voided"]]
    n = len(cl)
    rets = [signed_return(t) for t in cl]
    pts = [points_pnl(t) for t in cl]
    rs = [r for r in (r_multiple(t) for t in cl) if r is not None]
    wins = [p for p in pts if p > 0]
    losses = [p for p in pts if p < 0]
    gl = -sum(losses)
    return {"n": n, "wins": len(wins), "losses": len(losses), "win_rate": (len(wins) / n if n else None), "win_rate_ci95": wilson(len(wins), n),
            "mean_return": (sum(rets) / n if n else None), "mean_return_ci95": boot_mean(rets), "mean_r": (sum(rs) / len(rs) if rs else None), "n_r": len(rs), "mean_r_ci95": boot_mean(rs),
            "avg_win_points": (sum(wins) / len(wins) if wins else None), "avg_loss_points": (-sum(losses) / len(losses) if losses else None),
            "profit_factor": (sum(wins) / gl if gl > 0 else None), "total_points": sum(pts), "underpowered": n < 30,
            "note": "n=%d. Under 30 closed trades no interval means much; no claim of edge is made from this table." % n}


def group_stats(trades, key):
    """Per-group statistics. key(t) returns a list of group labels (a trade with several tags appears in each group; the groups are NOT additive)."""
    groups = {}
    for t in trades:
        if t["closed"] and not t["voided"]:
            for g in key(t):
                groups.setdefault(g, []).append(t)
    return {g: stats(v) for g, v in sorted(groups.items())}


def tag_stats(trades):
    return group_stats(trades, lambda t: t["tags"])


def tier_stats(trades):
    return group_stats(trades, lambda t: [t["radar_tier"] or "unknown"])


def brief_stats(trades):
    def band(t):
        s = t["brief_score"]
        return ["unknown"] if s is None else ["bullish (+2 or more)"] if s >= 2 else ["bearish (-2 or less)"] if s <= -2 else ["neutral (-1 to +1)"]
    return group_stats(trades, band)
