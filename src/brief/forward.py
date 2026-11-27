"""Forward log of the macro score. FORWARD ONLY: one line per day appended at brief time; the outcome of that UTC day is added later (next day or after) from public daily klines.
No backtest, no ledger trial, no holdout use. The score line is never edited: outcomes go to a SEPARATE file keyed by date, and the table joins them.

Outcome of brief day D (a UTC date): the daily candle of D and of D-1 for BTCUSDT and PAXGUSDT (a gold-backed token, NOT the Vantage gold CFD).
  ret_cc          close(D) / close(D-1) - 1
  ret_from_brief  close(D) / price at brief time - 1
  max_up, max_down  high(D) / close(D-1) - 1 and low(D) / close(D-1) - 1   (largest excursion either way, from the prior close)
A "hit" counts only BULLISH with ret_from_brief > 0 and BEARISH with ret_from_brief < 0 (brief-time price to the day close, so a brief made late in the day cannot score on moves already made; ret_cc is shown, NOT scored). NEUTRAL days are counted but have no hit. n is tiny for a long time: read counts, never a percentage alone.
"""
import calendar
import json
import os
import time

from src.brief import market

LOG_NAME, OUT_NAME = "forward_log.jsonl", "forward_outcomes.jsonl"
MAX_LINES = 2000


LATE_AFTER_UTC_HOUR = 12          # a brief generated at or after 12:00 UTC is flagged LATE on the page (flag only: it is still scored, from its own brief-time price)


def is_late(generated_utc):
    """True/False from an ISO 'YYYY-MM-DDTHH:MM:SSZ' string; None when it cannot be read."""
    try:
        s = str(generated_utc)
        if len(s) < 13 or s[10] != "T":
            return None
        h = int(s[11:13])
        return None if not 0 <= h <= 23 else h >= LATE_AFTER_UTC_HOUR
    except (ValueError, TypeError):
        return None


def read_jsonl(path, cap=MAX_LINES):
    out = []
    try:
        with open(path) as fh:
            for i, ln in enumerate(fh):
                if i >= cap:
                    break
                try:
                    d = json.loads(ln)
                except ValueError:
                    continue
                if isinstance(d, dict):
                    out.append(d)
    except OSError:
        pass
    return out


def build_entry(metrics, score, now):
    pr = metrics.get("prices", {})
    px = lambda k: pr[k]["price"] if pr.get(k, {}).get("ok") else None
    return {"date": metrics["date"], "generated_utc": metrics["asof_utc"], "score_version": score["version"], "total": score["total"], "label": score["label"],
            "confidence": score["confidence"], "available": score["available"],
            "components": {k: {"value": v["value"], "mapped": v["mapped"], "available": v["available"]} for k, v in score["components"].items()},
            "btc_price": px("BTC"), "gold_paxg_price": px("GOLD_PAXG"), "evidence": "FORWARD LOG ONLY: no predictive value claimed"}


def append_entry(path, entry):
    """Appends one line unless the date is already logged. Returns True when written."""
    if os.path.islink(path):
        raise OSError("the forward log is a symlink; refusing to write through it")
    if any(e.get("date") == entry["date"] for e in read_jsonl(path)):
        return False
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.islink(path):
        raise OSError("the forward log is a symlink; refusing to write through it")
    with open(path, "a") as fh:
        fh.write(json.dumps(entry, sort_keys=True) + "\n")
    return True


def outcome_for(date, kl, brief_prices, now):
    """kl = {name: closed candles [(ts,o,h,l,c)]} -> outcome dict, or None when the day's candle has not closed (or the previous one is missing) for ANY asset."""
    day0 = _epoch(date)
    out = {"date": date, "scored_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now))}
    for name, cs in kl.items():
        by = {c[0]: c for c in cs}
        cur, prev = by.get(day0), by.get(day0 - 86400)
        if cur is None or prev is None or cur[0] + 86400 > now:
            return None
        bp = brief_prices.get(name)
        out[name] = {"prev_close": prev[4], "close": cur[4], "ret_cc": cur[4] / prev[4] - 1.0, "max_up": cur[2] / prev[4] - 1.0, "max_down": cur[3] / prev[4] - 1.0,
                     "ret_from_brief": (cur[4] / bp - 1.0) if bp else None}
    return out


def _epoch(date):
    return calendar.timegm(time.strptime(date, "%Y-%m-%d"))


def score_pending(log_path, out_path, fetch, now, kl_fetch=None):
    """Fills the outcome of every logged date earlier than today (UTC) that has none yet and whose candle has closed. Returns (written dates, skipped dates with reason)."""
    done = {o.get("date") for o in read_jsonl(out_path)}
    today = market.utc_date(now)
    written, skipped = [], []
    for e in read_jsonl(log_path):
        d = e.get("date")
        if not isinstance(d, str) or d in done:
            continue
        try:
            _epoch(d)
        except ValueError:
            skipped.append((d, "malformed date"))
            continue
        if d >= today:
            skipped.append((d, "day not finished"))
            continue
        try:
            start_ms = (_epoch(d) - 86400) * 1000
            kl = {n: market.klines(fetch, market.TICKERS[n][0], now, limit=4, start_ms=start_ms) for n in market.TICKERS}
        except Exception:
            skipped.append((d, "klines could not be fetched or the date is malformed"))
            continue
        o = outcome_for(d, kl, {"BTC": e.get("btc_price"), "GOLD_PAXG": e.get("gold_paxg_price")}, now)
        if o is None:
            skipped.append((d, "candle not closed or missing"))
            continue
        os.makedirs(os.path.dirname(out_path), exist_ok=True)
        with open(out_path, "a") as fh:
            fh.write(json.dumps(o, sort_keys=True) + "\n")
        written.append(d)
    return written, skipped


def hit(label, ret):
    """ret is the return from the BRIEF-TIME price to the day close (ret_from_brief), so a brief logged late in the day cannot score on moves that had already happened."""
    if ret is None or label not in ("BULLISH", "BEARISH"):
        return None
    return (ret > 0) if label == "BULLISH" else (ret < 0)


def table(log_path, out_path, display=400):
    """Joined rows (newest first, at most `display` shown) and counts over ALL logged rows (never truncated). `base` = scored days and days the asset rose from the brief-time
    price: the plain up-day base rate a BULLISH hit must be read against. No percentage is computed here."""
    outs = {o.get("date"): o for o in read_jsonl(out_path)}
    rows, counts, base = [], {}, {}
    for e in sorted(read_jsonl(log_path), key=lambda x: str(x.get("date")), reverse=True):
        o = outs.get(e.get("date"))
        row = {"date": e.get("date"), "label": e.get("label"), "total": e.get("total"), "confidence": e.get("confidence"), "btc_price": e.get("btc_price"),
               "gold_paxg_price": e.get("gold_paxg_price"), "generated_utc": e.get("generated_utc"), "late": is_late(e.get("generated_utc")), "scored": bool(o)}
        for name in ("BTC", "GOLD_PAXG"):
            a = (o or {}).get(name) or {}
            r = a.get("ret_from_brief")
            row[name] = {"ret_from_brief": r, "ret_cc": a.get("ret_cc"), "max_up": a.get("max_up"), "max_down": a.get("max_down"), "hit": hit(e.get("label"), r)}
            if o:
                if isinstance(r, (int, float)):
                    b = base.setdefault(name, {"n": 0, "up": 0})
                    b["n"] += 1
                    b["up"] += 1 if r > 0 else 0
                c = counts.setdefault(e.get("label"), {}).setdefault(name, {"n": 0, "hits": 0})
                if row[name]["hit"] is not None:
                    c["n"] += 1
                    c["hits"] += 1 if row[name]["hit"] else 0
        rows.append(row)
    return {"rows": rows[:display], "counts": counts, "base": base, "logged": len(rows), "scored": sum(1 for r in rows if r["scored"])}
