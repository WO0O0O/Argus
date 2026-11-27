#!/usr/bin/env python3
"""News-impact worker (decision D53): scores BTC-relevant headlines with the local `claude -p` CLI (no tools, neutral temp directory, haiku, rate limited; a transparent keyword rule scorer is the
fallback), logs realised BTC moves after each story, and fires a Mac pop-up for a new magnitude-3 story (Asia muted, 120 minute debounce, thresholds in config/news_impact_rules.json).

    python3 -I scripts/news_impact_watch.py              (from the repo root)

Options:  --once (one poll, nothing notified)   --no-notify (no pop-ups)   --no-claude (rule scorer only; the CLI is never started)
LIVE CONTEXT ONLY, MODEL JUDGEMENT, UNTESTED. No orders, no broker, no credentials, no Telegram. Public key-less GET calls to news.google.com and api.binance.com through src/brief/net.py, plus the
local claude CLI on the user's existing login. Writes only data/news_impact/ (git-ignored). The app server never calls the CLI; it reads these files.
"""
import os
import signal
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.news import feed                     # noqa: E402
from src.news_impact import outcomes, rules, store, worker    # noqa: E402

PIDFILE = os.path.join(store.DIR, "news_impact_watch.pid")      # git-ignored; trade.sh reads it to tell whether a worker is already running


def notify(title, body, run=subprocess.run, platform=sys.platform):
    """macOS pop-up through osascript; the text is fixed (a sentence with a fixed category), passed as one argument, never a shell string."""
    if platform != "darwin":
        return False
    esc = lambda s: str(s).replace("\\", "\\\\").replace('"', '\\"')
    try:
        run(["osascript", "-e", 'display notification "%s" with title "%s"' % (esc(body), esc(title))], timeout=10, check=False, capture_output=True)
        return True
    except Exception:
        return False


def other_running(pidfile=PIDFILE, run=subprocess.run):
    """True if the pidfile names a live process whose command line is this script (a stale file or a reused pid does not count)."""
    try:
        with open(pidfile, "r") as fh:
            pid = int(fh.read().strip())
        os.kill(pid, 0)
        out = run(["ps", "-p", str(pid), "-o", "command="], capture_output=True, text=True, timeout=5).stdout
        return pid != os.getpid() and "news_impact_watch.py" in out
    except Exception:
        return False


def write_pidfile(pidfile=PIDFILE):
    os.makedirs(os.path.dirname(pidfile), exist_ok=True)
    tmp = pidfile + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(str(os.getpid()))
    os.replace(tmp, pidfile)


def main(argv):
    bad = [a for a in argv if a not in ("--once", "--no-notify", "--no-claude")]
    if bad:
        print(__doc__)
        return 2
    cfg = rules.load_config()
    once = "--once" in argv
    if not once:
        if other_running():
            print("news impact: another worker is already running (see %s); not starting a second one." % PIDFILE, file=sys.stderr)
            return 1
        write_pidfile()
    lim = cfg["limits"]
    print("news impact: model %s via the claude CLI (no tools, neutral dir), at most %d headlines per call, 1 call per %d min, %d per day; rule scorer as fallback. Pop-up at magnitude %d, Asia %s UTC muted. "
          "Model judgement, untested. Ctrl-C stops." % (lim["model"], lim["batch_max"], lim["min_gap_seconds"] // 60, lim["max_calls_per_day"], cfg["popup"]["min_magnitude"], cfg["popup"]["asia_utc"]), flush=True)
    w = worker.Worker(cfg, collect=feed.collect, fetch=feed.default_fetch(), hourly=lambda start, now: outcomes.fetch_hourly(outcomes.default_fetch(), start, now),
                      use_claude="--no-claude" not in argv, notifier=None if (once or "--no-notify" in argv) else notify)
    def _term(signum, frame):
        raise KeyboardInterrupt()
    signal.signal(signal.SIGTERM, _term)         # trade.sh stops the worker with TERM: leave through the same path as Ctrl-C so the pidfile is removed
    try:
        while True:
            w.fetch = feed.default_fetch()           # a fresh time budget per poll (the net.py budget is per batch)
            st = w.poll(notify=not once)
            print("%s UTC  stories +%d  scorer %s%s  claude-scored %d  outcomes +%d%s" % (time.strftime("%H:%M:%S", time.gmtime()), st["newStories"], st["scorer"], (" (" + st["reason"] + ")") if st["reason"] else "",
                                                                                         st["claudeScored"], st["outcomesLogged"], ("  [" + st["error"] + "]") if st["error"] else ""), flush=True)
            if once:
                return 0
            time.sleep(lim["poll_seconds"])
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            if not once and not other_running():
                os.remove(PIDFILE)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
