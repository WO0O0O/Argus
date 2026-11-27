#!/usr/bin/env python3
"""Pressure watcher (decision D52): a Mac pop-up when the Coinbase premium or the BTC futures open-interest change crosses the thresholds pinned in config/pressure_alerts.json.

    python3 -I scripts/pressure_watch.py                 (from the repo root)

Options:  --once (one poll, no sleeping, nothing notified: prints the readings)   --no-notify (print only)
ALERT ONLY, CONTEXT ONLY, UNTESTED. No orders, no broker, no credentials, no Telegram (osascript pop-up only, fixed text with the threshold). Public key-less GET calls to api.exchange.coinbase.com,
api.binance.com and fapi.binance.com through src/brief/net.py (docs/DECISIONS.md D52). Edge trigger, muted in the Asia window, 120 minute debounce per kind; the first poll after a start fires nothing.
"""
import json
import os
import subprocess
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.pressure import logic, sources    # noqa: E402

CONFIG = os.path.join(ROOT, "config", "pressure_alerts.json")
PIDFILE = os.path.join(ROOT, "data", "alerts", "pressure_watch.pid")      # git-ignored; trade.sh reads it to tell whether a watcher is already running


def load_config(path=CONFIG):
    with open(path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
    for k in ("coinbase_premium_pct", "oi_change_pct", "oi_change_window_minutes", "debounce_minutes", "poll_seconds"):
        if not isinstance(cfg.get(k), (int, float)) or isinstance(cfg.get(k), bool) or cfg[k] <= 0:
            raise ValueError("bad config value: " + k)
    a = cfg.get("asia_utc")
    if not (isinstance(a, list) and len(a) == 2 and all(isinstance(x, int) and 0 <= x <= 24 for x in a)):
        raise ValueError("bad config value: asia_utc")
    return cfg


def notify(title, body, run=subprocess.run, platform=sys.platform):
    """macOS pop-up through osascript; the text is fixed (a threshold sentence), passed as one argument, never a shell string."""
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
        return pid != os.getpid() and "pressure_watch.py" in out
    except Exception:
        return False


def write_pidfile(pidfile=PIDFILE):
    os.makedirs(os.path.dirname(pidfile), exist_ok=True)
    tmp = pidfile + ".tmp"
    with open(tmp, "w") as fh:
        fh.write(str(os.getpid()))
    os.replace(tmp, pidfile)


def readings(fetch, cfg):
    """-> (premium %, oi change % over the window, [errors]); a failing source gives None and its error text."""
    errs, prem, oic = [], None, None
    try:
        prem = sources.premium_now(fetch)
    except Exception as e:
        errs.append("coinbase premium: %s: %s" % (type(e).__name__, str(e)[:80]))
    try:
        oic = logic.oi_change_over(sources.open_interest_hist(fetch, 300), cfg["oi_change_window_minutes"] * 60)
    except Exception as e:
        errs.append("open interest: %s: %s" % (type(e).__name__, str(e)[:80]))
    return prem, oic, errs


def run_loop(cfg, fetch_factory, once=False, do_notify=True, sleep=time.sleep, clock=time.time, out=print, notifier=notify, max_polls=None):
    ev = logic.Evaluator(cfg)
    n = 0
    while True:
        now = clock()
        prem, oic, errs = readings(fetch_factory(), cfg)         # a fresh fetch (and time budget) per poll: the net.py budget is per batch
        out("%s UTC  Coinbase premium %s  OI change %s%s" % (time.strftime("%H:%M:%S", time.gmtime(now)), "n/a" if prem is None else "%+.3f%%" % prem, "n/a" if oic is None else "%+.2f%%" % oic,
                                                           ("  [" + "; ".join(errs) + "]") if errs else ""))
        if not once:
            for kind, text in ev.poll(now, prem, oic):
                out("ALERT %s: %s" % (kind, text))
                if do_notify:
                    notifier("BTC pressure (context, untested)", text)
        n += 1
        if once or (max_polls is not None and n >= max_polls):
            return 0
        sleep(cfg["poll_seconds"])


def main(argv):
    bad = [a for a in argv if a not in ("--once", "--no-notify")]
    if bad:
        print(__doc__)
        return 2
    cfg = load_config()
    if "--once" not in argv:
        if other_running():
            print("pressure watch: another watcher is already running (see %s); not starting a second one." % PIDFILE, file=sys.stderr)
            return 1
        write_pidfile()
    print("pressure watch: premium threshold %s%%, OI change %s%% over %s min, Asia %s UTC muted, debounce %s min. Mac pop-ups only, no Telegram. Ctrl-C stops." % (
        cfg["coinbase_premium_pct"], cfg["oi_change_pct"], cfg["oi_change_window_minutes"], cfg["asia_utc"], cfg["debounce_minutes"]), flush=True)
    try:
        return run_loop(cfg, sources.default_fetch, once="--once" in argv, do_notify="--no-notify" not in argv)
    except KeyboardInterrupt:
        return 0
    finally:
        try:
            if "--once" not in argv and not other_running():
                os.remove(PIDFILE)
        except OSError:
            pass


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
