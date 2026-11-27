"""Orchestration for scripts/macro_brief.py: collect, score, write files, optional forward log, optional dry-run Telegram text and macOS notification.

Files, per UTC day, in data/brief/YYYY-MM-DD/ (all local and git-ignored): items.json, metrics.json, score.json, summary.md. The Claude session writes brief.md beside them.
Telegram goes through DryRunSender ONLY (no token is read, nothing is sent). No order, no broker, no credential.
"""
import json
import os
import subprocess
import sys
import time

from src.alerts.sender import DryRunSender
from src.brief import forward, market, net, news, render, score

BRIEF_DIR = os.path.join(market.ROOT, "data", "brief")


def write_json(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(obj, fh, indent=1, sort_keys=True)
        fh.write("\n")
    os.rename(tmp, path)


def build(fetch, now, with_news=True, sleep=time.sleep, pause=0.4, **kw):
    metrics = market.collect_market(fetch, now, sleep=sleep, pause=min(pause, 0.2), **kw)
    sc = score.compute(metrics)
    if with_news:
        items, rep = news.collect(fetch, now, sleep=sleep, pause=pause)
    else:
        items, rep = [], {"queries": 0, "ok": 0, "failed": [], "raw": 0, "dropped": {}}
    return metrics, sc, items, rep


def write_day(base, metrics, sc, items, rep):
    d = os.path.join(base, metrics["date"])
    os.makedirs(d, exist_ok=True)
    write_json(os.path.join(d, "metrics.json"), metrics)
    write_json(os.path.join(d, "items.json"), {"date": metrics["date"], "generated_utc": metrics["asof_utc"], "collector": rep, "items": items,
                                                 "note": "news tone is NOT scored by code; links are Google News redirects"})
    write_json(os.path.join(d, "score.json"), sc)
    with open(os.path.join(d, "summary.md"), "w") as fh:
        fh.write(render.summary_md(metrics, sc, items, rep))
    return d


class Notifier:
    """macOS notification via osascript; the text is only the fixed score line (no external text), passed as one argument."""

    def __init__(self, enabled, run=subprocess.run, platform=sys.platform):
        self.enabled, self._run, self.sent = bool(enabled) and platform == "darwin", run, []

    def notify(self, title, body):
        if not self.enabled:
            return False
        esc = lambda s: str(s).replace("\\", "\\\\").replace('"', '\\"')
        self.sent.append(body)
        try:
            self._run(["osascript", "-e", 'display notification "%s" with title "%s"' % (esc(body), esc(title))], timeout=10, check=False, capture_output=True)
            return True
        except Exception:
            return False


def main_collect(base, fetch, now, do_log=False, with_news=True, notify=False, telegram_dry=False, out=print, sleep=time.sleep, pause=0.4, notifier=None, sender=None, **kw):
    metrics, sc, items, rep = build(fetch, now, with_news, sleep=sleep, pause=pause, **kw)
    d = write_day(base, metrics, sc, items, rep)
    out(render.summary_md(metrics, sc, items, rep))
    out("Written: " + d)
    if do_log:
        wrote = forward.append_entry(os.path.join(base, forward.LOG_NAME), forward.build_entry(metrics, sc, now))
        out("Forward log: " + ("line appended for %s" % metrics["date"] if wrote else "a line for %s already exists; not changed" % metrics["date"]))
    text = render.short_text(metrics, sc)
    if telegram_dry:
        (sender or DryRunSender(out=out)).send(text)
    if notify:
        (notifier or Notifier(True)).notify("Macro brief", text[:180])
    out("Next: ask Claude Code to run the macro-brief skill to write the narrative (docs/MACRO_BRIEF.md section 7).")
    return d, sc


def main_score_yesterday(base, fetch, now, out=print):
    written, skipped = forward.score_pending(os.path.join(base, forward.LOG_NAME), os.path.join(base, forward.OUT_NAME), fetch, now)
    out("Outcomes written for: %s" % (", ".join(written) or "none"))
    for dte, why in skipped:
        out("  skipped %s: %s" % (dte, why))
    t = forward.table(os.path.join(base, forward.LOG_NAME), os.path.join(base, forward.OUT_NAME))
    out("Logged %d, scored %d. Counts (hits out of n, NEUTRAL has no hit): %s" % (t["logged"], t["scored"], json.dumps(t["counts"], sort_keys=True)))
    out("FORWARD ONLY. Tiny n: no claim of predictive value.")
    return written, skipped


__all__ = ["build", "write_day", "main_collect", "main_score_yesterday", "Notifier", "net"]
