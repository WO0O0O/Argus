"""Alert CLI (ALERT ONLY: no orders, no broker connection). DRY-RUN by default. Full guide: docs/ALERTS_SETUP.md

Setup and checks
    python3 -I scripts/alerts.py chat-id                  list the chat ids your bot has seen (send /start to the bot first); needs TELEGRAM_BOT_TOKEN
    python3 -I scripts/alerts.py test-telegram            send ONE labelled test message; needs TELEGRAM_BOT_TOKEN and TELEGRAM_CHAT_ID
    python3 -I scripts/alerts.py test-telegram --dry      print the test message, send nothing
    python3 -I scripts/alerts.py status                   state, keys of the configured strategies, what is approved
    python3 -I scripts/alerts.py approve KEY              allow live Telegram sending for KEY (a strategy key or 'briefing'); YOU run this

Running
    python3 -I scripts/alerts.py loop                     the forward loop in DRY-RUN (this is what launchd runs); add --send for live (needs ALERTS_LIVE=1, token, chat id, approved keys)
    python3 -I scripts/alerts.py briefing                 print today's briefing now (dry-run)
    python3 -I scripts/alerts.py once --strategy '{"family":"reversal","params":{"lookback_h":2,"hold_h":2}}' --stop-pct 0.02

Your own judgement, forward-tested
    python3 -I scripts/alerts.py call --view bullish      record today's call (once per UTC day, cannot be changed); or --view not-bullish
    python3 -I scripts/alerts.py calls                    score your calls against what BTC did

Records
    python3 -I scripts/alerts.py record --id ID --decision accept|ignore     for a BUY alert (the id is in the message), once; an accept can be recorded later from a desk
                                                                             (within 24 h, until a CLOSE alert was sent for it)
    python3 -I scripts/alerts.py record --id ID --pnl-gbp -23.5              outcome in GBP (needs an accept first), once

The token and chat id are read from the ENVIRONMENT only and never printed, logged or written (see docs/ALERTS_SETUP.md: Keychain wrapper scripts/run_alerts_live.sh).
Bars come from the public Binance feed, intraday only from AFTER the sealed holdout window (hard floor 2026-10-01 in src/alerts/feed.py); daily closes (D29, needs the owner's explicit
yes/no) seed the regime indicators. LIMITS: the daily breaker counts only outcomes you record; the forward log is hash-chained but not anchored.
A live loop and the launchd dry-run loop use SEPARATE files (data/alerts/live/) and each takes a lock: a second loop of the same kind refuses to start.
"""
import argparse
import calendar
import fcntl
import json
import logging
import logging.handlers
import os
import signal
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.alerts import briefing as B                          # noqa: E402
from src.alerts import constants as C                         # noqa: E402
from src.alerts import evidence, sender as S, service as SV   # noqa: E402
from src.alerts.bars import BarStore                          # noqa: E402
from src.alerts.daily import DailyCloses, DailyError          # noqa: E402
from src.alerts.feed import BinanceKlines, FeedError, HARD_FLOOR_TS          # noqa: E402
from src.alerts.forward_log import ForwardLog, LogError       # noqa: E402
from src.alerts.macro_calendar import CalendarError, MacroCalendar    # noqa: E402
from src.alerts.signals import strategy_key                   # noqa: E402
from src.explore import runner                                # noqa: E402

LOG = os.path.join(ROOT, "data", "alerts", "forward_log.jsonl")
BARS = os.path.join(ROOT, "data", "alerts", "bars_1m.csv")
DAILY = os.path.join(ROOT, "data", "alerts", "daily_closes.csv")
HEARTBEAT = os.path.join(ROOT, "data", "alerts", "heartbeat.json")
LOOPLOG = os.path.join(ROOT, "data", "alerts", "loop.log")
CONFIG = os.path.join(ROOT, "config", "alerts_config.json")
LIVE_DIR = os.path.join(ROOT, "data", "alerts", "live")
ERRLOG = os.path.join(ROOT, "data", "alerts", "launchd.err.log")
LOOP_LOG_BYTES, LOOP_LOG_KEEP = 1_000_000, 2
ERRLOG_MAX_BYTES = 100_000
BRIEFING_MAX_ATTEMPTS = 3
MIN_EVAL_DAYS = 20          # measured (D36): Dan Strat 2.0 signals were identical for windows of 20, 25, 30 and 35 days and for any start time of day; a 15-day window loses the 1-day channels and
                            # produces NO signals (it goes quiet, it does not flip). Windows start at a UTC midnight, so every poll inside one day simulates from the same start.


class ConfigError(Exception):
    """config/alerts_config.json is unusable. The loop exits cleanly (exit code 0, reason logged and printed) so launchd does not restart it forever."""


def live_allowed(send_flag, key, **kw):
    return SV.live_allowed(send_flag, key, **kw)


def load_config(path=None, strict=False):
    try:
        with open(path or CONFIG) as fh:
            cfg = json.load(fh)
        if not isinstance(cfg, dict):
            raise ValueError("not an object")
    except (OSError, ValueError):
        if strict:
            raise ConfigError("config/alerts_config.json is missing or not valid JSON")
        cfg = {}
    cfg.setdefault("briefing_utc", "07:30")
    cfg.setdefault("poll_seconds", 60)
    cfg.setdefault("eval_days", 30)
    cfg.setdefault("daily_seed", True)
    cfg.setdefault("gbp_per_usd", C.GBP_PER_USD_DEFAULT)
    cfg.setdefault("dry_run_strategies", [])
    if strict:
        ok = (isinstance(cfg["poll_seconds"], (int, float)) and not isinstance(cfg["poll_seconds"], bool) and cfg["poll_seconds"] >= 5
              and isinstance(cfg["eval_days"], (int, float)) and not isinstance(cfg["eval_days"], bool) and cfg["eval_days"] >= MIN_EVAL_DAYS
              and isinstance(cfg["daily_seed"], bool) and isinstance(cfg["gbp_per_usd"], (int, float)) and 0.5 <= cfg["gbp_per_usd"] <= 1.2
              and isinstance(cfg["dry_run_strategies"], list) and all(isinstance(s, dict) and isinstance(s.get("request"), dict) for s in cfg["dry_run_strategies"]))
        try:
            hh, mm = (int(x) for x in str(cfg["briefing_utc"]).split(":"))
            ok = ok and 0 <= hh < 24 and 0 <= mm < 60
        except ValueError:
            ok = False
        if not ok:
            raise ConfigError("config/alerts_config.json has an invalid value (poll_seconds, eval_days, daily_seed, gbp_per_usd, briefing_utc or dry_run_strategies)")
    return cfg


def paths_for(live):
    """Files used by one kind of loop. The forward log is shared (one hash-chained log, events carry their mode); everything else is SEPARATE so a live loop and the launchd
    dry-run loop never write the same bar cache, log, heartbeat or lock."""
    if live:
        return {"bars": os.path.join(LIVE_DIR, "bars_1m.csv"), "daily": os.path.join(LIVE_DIR, "daily_closes.csv"), "heartbeat": os.path.join(LIVE_DIR, "heartbeat.json"),
                "looplog": os.path.join(LIVE_DIR, "loop.log"), "lock": os.path.join(LIVE_DIR, "loop.lock"), "kind": "live"}
    return {"bars": BARS, "daily": DAILY, "heartbeat": HEARTBEAT, "looplog": LOOPLOG, "lock": os.path.join(os.path.dirname(LOOPLOG), "loop.lock"), "kind": "dry-run"}


def acquire_lock(path):
    """Exclusive non-blocking lock held for the life of the process. Returns the open file (keep it referenced) or None if another loop of this kind holds it."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    fh = open(path, "a+")
    try:
        fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        fh.close()
        return None
    return fh


def bound_file(path, max_bytes):
    """Keep only the last half of a log file that grew past max_bytes (launchd.err.log has no rotation of its own)."""
    try:
        if os.path.getsize(path) <= max_bytes:
            return False
        with open(path, "rb") as fh:
            fh.seek(-max_bytes // 2, os.SEEK_END)
            tail = fh.read()
        tmp = path + ".tmp"
        with open(tmp, "wb") as fh:
            fh.write(tail)
        os.replace(tmp, path)
        return True
    except OSError:
        return False


def _logger(path=None):
    path = path or LOOPLOG
    lg = logging.getLogger("trade-alerts:" + path)
    if not lg.handlers:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        h = logging.handlers.RotatingFileHandler(path, maxBytes=LOOP_LOG_BYTES, backupCount=LOOP_LOG_KEEP)
        h.setFormatter(logging.Formatter("%(asctime)sZ %(message)s", "%Y-%m-%dT%H:%M:%S"))
        logging.Formatter.converter = time.gmtime
        lg.addHandler(h)
        lg.setLevel(logging.INFO)
        lg.propagate = False
    return lg


class Runtime:
    """Everything the loop needs, built once. Senders: a service sends live only if --send, ALERTS_LIVE=1, a good token and chat id and its key is approved; otherwise it runs
    DRY-RUN. Every cycle re-checks this (sync_senders), so removing a key from config/alerts_approved.json drops that part to dry-run within one poll, and the TelegramSender
    re-checks the same gate at the moment of every send."""

    def __init__(self, cfg, send, feed=None, log=None, calendar=None, out=None, strategies=None, bars=None, daily=None, paths=None):
        self.cfg, self.log = cfg, log or ForwardLog(LOG)
        self.paths = paths or paths_for(bool(send))
        self.feed = feed or BinanceKlines()
        gated = any((s["request"].get("params") or {}).get("regime", "none") != "none" for s in (strategies or cfg["dry_run_strategies"]))
        self.bars = bars or BarStore(self.feed, self.paths["bars"], from_earliest=gated and not cfg["daily_seed"], keep_days=None if (gated and not cfg["daily_seed"]) else 90, floor=HARD_FLOOR_TS)
        if not cfg["daily_seed"]:                                   # D29 off switch: also remove any cached closes from the sealed window
            for p in {DAILY, paths_for(True)["daily"], self.paths["daily"]}:
                try:
                    os.remove(p)
                except OSError:
                    pass
        self.daily = daily if daily is not None else (DailyCloses(self.paths["daily"]) if cfg["daily_seed"] else None)
        self.out = out or (lambda t: _logger(self.paths["looplog"]).info("DRY-RUN message:\n%s", t))
        self.calendar = calendar
        if self.calendar is None:
            try:
                self.calendar = MacroCalendar.load()
            except CalendarError:
                self.calendar = MacroCalendar.unavailable()
        self.send_flag = send
        self.services = []
        self.briefing_sender = self._sender_for("briefing", None)
        for s in strategies or cfg["dry_run_strategies"]:
            key = strategy_key(s["request"])
            snd = self._sender_for(key, None)
            self.services.append(SV.Service(self.feed, snd, self.log, s["request"], runner.real_paths(), s.get("stop_pct"), s.get("risk_gbp"), cfg["gbp_per_usd"],
                                            calendar=self.calendar, bars=self.bars, daily=self.daily, eval_days=cfg["eval_days"], name=s.get("name"),
                                            flat_hour=s.get("flat_utc_hour"), close_sender=self._notice_sender(None), dry_sender=S.DryRunSender(out=self.out)))

    def _sender_for(self, key, current):
        """The sender this key should have RIGHT NOW: Telegram only if the whole live gate passes, else DRY-RUN. Reuses the current one when nothing changed."""
        ok, why = live_allowed(self.send_flag, key, approved_path=SV.APPROVED_PATH)
        live = isinstance(current, S.TelegramSender)
        if ok and not live:
            try:
                return S.TelegramSender(key=key, send_flag=True, approved_path=SV.APPROVED_PATH)
            except S.SenderError:
                return current if (current is not None and not live) else S.DryRunSender(out=self.out)
        if (not ok) and (live or current is None):
            return S.DryRunSender(out=self.out)
        return current

    def sync_senders(self, lg=None):
        """Re-evaluate every sender. Returns a list of 'name: old -> new' strings for changes (also logged)."""
        changes = []
        old = self.briefing_sender
        self.briefing_sender = self._sender_for("briefing", old)
        if self.briefing_sender is not old:
            changes.append("briefing: %s -> %s" % (old.mode, self.briefing_sender.mode))
        for svc in self.services:
            old = svc.sender
            svc.sender = self._sender_for(svc.key, old)
            svc.close_sender = self._notice_sender(svc.close_sender)
            if svc.sender is not old:
                changes.append("%s: %s -> %s" % (svc.name, old.mode, svc.sender.mode))
                if old.mode == "sent" and svc.sender.mode != "sent":
                    n = len(self.log.armed_buys(svc.key, "sent", time.time()))
                    if n and lg is not None:
                        lg.warning("WARNING: the approved key for %s was removed (or live sending lost) while %d live BUY alert(s) are armed. NEW BUYs stop; CLOSE, flat and DATA STALE "
                                   "notices for those alerts CONTINUE. Stop the loop to switch everything off.", svc.name, n)
        if changes and lg is not None:
            lg.info("sender mode changed: %s", "; ".join(changes))
        return changes

    def _notice_sender(self, current):
        """The sender for CLOSE, flat and DATA STALE notices about alerts already sent live: intent, ALERTS_LIVE and credentials, but NOT the approved key."""
        ok, _why = live_allowed(self.send_flag, None, approved_path=SV.APPROVED_PATH, check_key=False)
        if not ok:
            return None
        if isinstance(current, S.TelegramSender):
            return current
        try:
            return S.TelegramSender(key=None, send_flag=True, approved_path=SV.APPROVED_PATH, notice=True)
        except S.SenderError:
            return None

    def modes(self):
        """The REAL mode of every sender, never the requested one: {'briefing': 'dry-run'|'sent', '<strategy name>': ...}."""
        m = {"briefing": self.briefing_sender.mode}
        for svc in self.services:
            m[svc.name] = svc.mode
        return m

    def armed_live(self, now=None):
        """Number of live ('sent') BUY alerts that are still armed across the strategies: positions the owner may hold whatever the sender mode now says."""
        now = time.time() if now is None else now
        return sum(len(self.log.armed_buys(svc.key, "sent", now)) for svc in self.services)

    def notice_senders(self):
        """{strategy name: True if a live NOTICE sender (CLOSE, flat, DATA STALE) exists for it}."""
        return {svc.name: svc.close_sender is not None for svc in self.services}

    def mode_label(self, now=None):
        vals = set(self.modes().values())
        base = "live" if vals == {"sent"} else ("dry-run" if vals == {"dry-run"} else "mixed")
        n = self.armed_live(now)
        if n and base != "live":
            return "%s (live notices ON for %d armed live alert(s))" % (base, n) if any(self.notice_senders().values()) else "%s (%d armed live alert(s) and NO live sender: manage them in MT5)" % (base, n)
        return base

    def dry_loop_running(self):
        """True if ANOTHER process holds the dry-run loop's lock (so this live loop must not also process the dry-run book)."""
        path = paths_for(False)["lock"]
        try:
            fh = open(path, "a+")
        except OSError:
            return False
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            return True
        else:
            fcntl.flock(fh, fcntl.LOCK_UN)
            return False
        finally:
            fh.close()


def briefing_due(cfg, now, log, mode):
    hh, mm = (int(x) for x in cfg["briefing_utc"].split(":"))
    today = time.strftime("%Y-%m-%d", time.gmtime(now))
    return (now % 86400) >= hh * 3600 + mm * 60 and not log.briefing_done(today, mode)


def run_briefing(rt, now, force=False):
    mode = getattr(rt.briefing_sender, "mode", "dry-run")
    if not force and not briefing_due(rt.cfg, now, rt.log, mode):
        return None
    closes = rt.daily.closes() if rt.daily is not None else []
    modes = rt.modes()
    live_line = "Alerts loop alive: this briefing was produced by the running loop at %s UTC. Senders: %s." % (
        time.strftime("%H:%M", time.gmtime(now)), ", ".join("%s=%s" % (k, "LIVE" if v == "sent" else "dry-run") for k, v in sorted(modes.items())))
    text, data = B.build_briefing(now, rt.bars.rows, closes, rt.log, rt.calendar, mode, liveness=live_line,
                                  daily_last_ts=rt.daily.rows[-1][0] if (rt.daily is not None and rt.daily.rows) else None)
    n_fail, next_ts = rt.log.briefing_retry(data["date"], mode)                 # from the LOG: a restart cannot repeat a briefing that was delivered but reported as failed
    if not force:
        if n_fail >= BRIEFING_MAX_ATTEMPTS:
            rt.log.append({"event": "briefing", "date": data["date"], "mode": mode, "evidence_tier": "INFORMATION", "send": "gave_up", "vol": data["vol"],
                           "flags": {k: v for k, v in data["flags"].items() if k != "none"}})
            return {"action": "briefing_gave_up", "reason": "%d attempts failed; not retrying today (a timeout can hide a delivered message)" % n_fail}
        if next_ts is not None and now < next_ts:
            return None
    try:
        rt.briefing_sender.send(text)
    except S.SenderError:
        n_fail += 1
        nxt = int(now + min(3600, 120 * 2 ** n_fail))                           # back off: a timeout AFTER delivery must not repeat the briefing every minute
        rt.log.append({"event": "briefing_attempt", "date": data["date"], "mode": mode, "n": n_fail, "next_ts": nxt})
        return {"action": "briefing_send_failed", "reason": "attempt %d of %d; next try in %d s" % (n_fail, BRIEFING_MAX_ATTEMPTS, nxt - now)}
    if not force:
        rt.log.append({"event": "briefing", "date": data["date"], "mode": mode, "evidence_tier": "INFORMATION", "vol": data["vol"],
                       "flags": {k: v for k, v in data["flags"].items() if k != "none"}})
    return {"action": "briefing", "text": text}


def cycle(rt, now):
    """One poll: refresh bars (once), refresh daily closes (hourly), the briefing if due, then every strategy. Never raises for feed problems."""
    out = []
    changes = rt.sync_senders(_logger(rt.paths["looplog"]))               # kill switch / re-approval takes effect within one poll
    try:
        rt.bars.refresh(now)
    except FeedError as e:
        out.append({"action": "feed_error", "reason": str(e)[:120]})      # NOT an early return: the services still run exit checks and the outage notice
    if rt.daily is not None and (not rt.daily.rows or now - rt.daily.rows[-1][0] > 2 * 86400 or int(now) % 3600 < 90):
        try:
            rt.daily.refresh(now)
        except DailyError as e:
            out.append({"action": "daily_error", "reason": str(e)[:120]})
    try:
        b = run_briefing(rt, now)
        if b:
            out.append(b)
    except Exception as e:                                                  # a briefing problem must not stop the strategies
        out.append({"action": "briefing_error", "reason": type(e).__name__})
    skip_dry = rt.paths["kind"] == "live" and rt.dry_loop_running()     # the always-on dry-run loop owns the dry-run book: two loops must not both write it
    for svc in rt.services:
        svc.skip_dry = skip_dry
        try:
            out += svc.run_once(now, refreshed=True)
        except Exception as e:                                              # one strategy failing must not kill the cycle (only the type is logged)
            out.append({"action": "service_error", "reason": "%s: %s" % (svc.name, type(e).__name__)})
    return out


def write_heartbeat(rt, now, acts):
    last = rt.bars.rows[-1] if rt.bars.rows else None
    try:
        os.makedirs(os.path.dirname(rt.paths["heartbeat"]), exist_ok=True)
        with open(rt.paths["heartbeat"], "w") as fh:
            json.dump({"utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(now)), "last_bar_ts": last[0] if last else None,
                       "last_price": last[4] if last else None, "bars": len(rt.bars.rows), "daily_closes": len(rt.daily.rows) if rt.daily else 0,
                       "loop_kind": rt.paths["kind"], "send_requested": bool(rt.send_flag), "mode": rt.mode_label(now), "modes": rt.modes(),
                       "notice_sender": rt.notice_senders(), "armed_live": rt.armed_live(now),
                       "last_actions": [a["action"] for a in acts][:10]}, fh)
    except OSError:
        pass


def loop(rt, max_cycles=None, sleep=time.sleep, clock=time.time):
    stop = {"flag": False}
    signal.signal(signal.SIGTERM, lambda *a: stop.update(flag=True))
    lg = _logger(rt.paths["looplog"])
    lg.info("loop started: requested %s, REAL sender modes %s, %d strategies", "LIVE (--send)" if rt.send_flag else "DRY-RUN", json.dumps(rt.modes(), sort_keys=True), len(rt.services))
    n, errs = 0, 0
    while not stop["flag"]:
        now = clock()
        try:
            acts = cycle(rt, now)
            errs = 0 if not any(a["action"] == "feed_error" for a in acts) else errs + 1
        except Exception as e:                                      # the loop must survive anything; only the type is logged
            lg.info("cycle failed: %s", type(e).__name__)
            acts, errs = [], errs + 1
        for a in acts:
            if a["action"] not in ("duplicate", "stale", "retrying"):
                lg.info("%s: %s", a["action"], (a.get("reason") or a.get("id") or "")[:160])
        write_heartbeat(rt, now, acts)
        n += 1
        if n % 60 == 1:
            bound_file(ERRLOG, ERRLOG_MAX_BYTES)
        if max_cycles is not None and n >= max_cycles:
            break
        sleep(min(300, max(5, rt.cfg["poll_seconds"] - (clock() % rt.cfg["poll_seconds"]) + 5)) * (1 + min(errs, 4)))
    lg.info("loop stopped")
    return 0


def _recent_price(feed=None, cache=BARS, now=None):
    """(price, ts) of the latest closed bar: fetch, else the cache if it is under 15 minutes old."""
    now = time.time() if now is None else now
    store = BarStore(feed or BinanceKlines(), cache, floor=HARD_FLOOR_TS)
    try:
        store.refresh(now)
    except FeedError:
        pass
    if store.rows and now - (store.rows[-1][0] + 60) <= 15 * 60:
        return store.rows[-1][4], store.rows[-1][0]
    return None, None


def main(argv=None):
    ap = argparse.ArgumentParser(description="BTC alert service (alerts only)")
    ap.add_argument("cmd", choices=("once", "loop", "record", "status", "test-telegram", "chat-id", "call", "calls", "approve", "briefing"))
    ap.add_argument("key", nargs="?")
    ap.add_argument("--strategy")
    ap.add_argument("--stop-pct", type=float)
    ap.add_argument("--risk-gbp", type=float)
    ap.add_argument("--gbp-per-usd", type=float, default=C.GBP_PER_USD_DEFAULT)
    ap.add_argument("--send", action="store_true")
    ap.add_argument("--dry", action="store_true")
    ap.add_argument("--interval", type=int, default=60)
    ap.add_argument("--max-cycles", type=int)
    ap.add_argument("--id")
    ap.add_argument("--decision", choices=("accept", "ignore"))
    ap.add_argument("--pnl-gbp", type=float)
    ap.add_argument("--view", choices=("bullish", "not-bullish"))
    ap.add_argument("--note", default="")
    a = ap.parse_args(argv)
    log = ForwardLog(LOG)

    if a.cmd == "test-telegram":
        if a.dry:
            print(S.send_test(S.DryRunSender(out=lambda t: None)))
            return 0
        miss = S.missing_env()
        if miss:
            print("Cannot send the test message. Missing environment variable(s): %s" % ", ".join(miss))
            print("Set them in your shell (docs/ALERTS_SETUP.md, steps 1-3). Nothing was sent.")
            return 2
        print("DELIBERATE TEST: sending one labelled test message (this command is not gated by the approved-keys file; nothing else is).")
        try:
            S.send_test(S.TelegramSender(deliberate=True))
        except S.SenderError as e:
            print("Test message NOT sent: %s" % e)
            return 1
        print("Test message sent. Check Telegram.")
        return 0
    if a.cmd == "chat-id":
        try:
            chats = S.list_chats()
        except S.SenderError as e:
            print("Could not list chats: %s" % e)
            return 2 if "not set" in str(e) else 1
        if not chats:
            print("The bot has not seen any chat yet. Open Telegram, find your bot, press Start (or send /start), then run this again.")
            return 1
        print("Chats your bot has seen. Put the id of YOUR chat in TELEGRAM_CHAT_ID:")
        for c in chats:
            print("  id %s   type %s   %s" % (c["id"], c["type"], c["name"]))
        return 0
    if a.cmd == "status":
        ok, msg = log.verify()
        cfg = load_config()
        print("forward log: %d events, chain %s" % (len(log.events()), "ok" if ok else msg))
        print("breaker active (dry-run / live): %s / %s; skim due live: GBP %.2f" % (log.circuit_breaker_active(time.time(), "dry-run"),
                                                                                    log.circuit_breaker_active(time.time(), "sent"), log.skim_due("sent")))
        evs = log.events()
        counts = {}
        for e in evs:
            if e.get("event") == "signal" and e.get("type") == "BUY":
                k = log.delivery_state(e["id"], evs)
                counts[k] = counts.get(k, 0) + 1
        armed = sum(len(log.armed_buys(k, m, time.time())) for k in {e.get("strategy") for e in evs if e.get("event") == "signal"} for m in ("dry-run", "sent"))
        print("BUY alerts by delivery: %s; armed now: %d (confirmed = delivered, void = never delivered and not armed, ambiguous/unconfirmed = may have been delivered and ARMED)" % (
            json.dumps(counts, sort_keys=True), armed))
        print("telegram env: missing %s (names only)" % (", ".join(S.missing_env()) or "nothing"))
        for s in cfg["dry_run_strategies"]:
            k = strategy_key(s["request"])
            print("strategy %s  key %s  tier %s" % (s.get("name", "?"), k, evidence.tier_for(k, family=s["request"].get("family"))))
        for label, hb in (("dry-run loop (launchd)", paths_for(False)["heartbeat"]), ("live loop (terminal)", paths_for(True)["heartbeat"])):
            try:
                with open(hb) as fh:
                    d = json.load(fh)
                age = time.time() - calendar.timegm(time.strptime(d["utc"], "%Y-%m-%dT%H:%M:%SZ"))
                print("%s heartbeat: %s, %.0f s old, mode %s, REAL sender modes %s, notice sender %s, armed live alerts %s, last bar %s" % (
                    label, d.get("utc"), age, d.get("mode"), json.dumps(d.get("modes"), sort_keys=True), json.dumps(d.get("notice_sender"), sort_keys=True), d.get("armed_live"), d.get("last_bar_ts")))
            except (OSError, ValueError, KeyError, TypeError):
                print("%s heartbeat: none (that loop is not running)" % label)
        print("Limits: the breaker counts only outcomes you record; the log is hash-chained but not anchored.")
        return 0
    if a.cmd == "approve":
        if not a.key or not (a.key == "briefing" or (len(a.key) == 16 and all(c in "0123456789abcdef" for c in a.key))):
            print("approve needs KEY: 'briefing' or a 16-hex strategy key (see: alerts.py status)", file=sys.stderr)
            return 2
        path = SV.APPROVED_PATH
        try:
            with open(path) as fh:
                d = json.load(fh)
        except (OSError, ValueError):
            d = {"approved": []}
        if a.key not in d.setdefault("approved", []):
            d["approved"].append(a.key)
        with open(path, "w") as fh:
            json.dump(d, fh, indent=2)
        print("approved for live Telegram sending: %s (live still also needs --send and ALERTS_LIVE=1)" % a.key)
        return 0
    if a.cmd == "call":
        if not a.view:
            print("call needs --view bullish or --view not-bullish", file=sys.stderr)
            return 2
        price, pts = _recent_price()
        try:
            e = log.record_call(a.view, price, pts or 0, note=a.note)
        except LogError as ex:
            print("refused: %s" % ex, file=sys.stderr)
            return 2
        print("recorded: %s at about %.0f on %s. It cannot be changed." % (e["view"], e["price"], e["date"]))
        return 0
    if a.cmd == "calls":
        store = BarStore(None, BARS, floor=HARD_FLOOR_TS)
        scored = B.score_calls(log.calls(), store.rows, time.time())
        for s in scored:
            print("%s  %-11s at %.0f  day return %s  24h return %s  %s" % (s["date"], s["view"], s["price"],
                  "pending" if s["day_return"] is None else "%+.2f%%" % (s["day_return"] * 100),
                  "pending" if s["ret_24h"] is None else "%+.2f%%" % (s["ret_24h"] * 100), "" if s["hit"] is None else ("HIT" if s["hit"] else "miss")))
        print(B.call_summary(scored))
        return 0
    if a.cmd == "record":
        if not a.id or (a.decision is None and a.pnl_gbp is None):
            print("record needs --id and --decision and/or --pnl-gbp", file=sys.stderr)
            return 2
        try:
            if a.decision:
                log.record_decision(a.id, a.decision)
            if a.pnl_gbp is not None:
                log.record_outcome(a.id, a.pnl_gbp)
        except LogError as e:
            print("refused: %s" % e, file=sys.stderr)
            return 2
        print("recorded")
        return 0
    if a.cmd == "briefing":
        rt = Runtime(load_config(), False)
        try:
            rt.bars.refresh(time.time())
            if rt.daily:
                rt.daily.refresh(time.time())
        except (FeedError, DailyError):
            pass
        res = run_briefing(rt, time.time(), force=True)
        return 0 if res else 1
    if a.cmd == "loop":
        try:
            cfg = load_config(strict=True)
        except ConfigError as e:                                   # exit CLEANLY with a logged reason: under launchd (KeepAlive on failure only) this is not restarted forever
            _logger(paths_for(False)["looplog"]).info("NOT starting: %s", e)
            print("NOT starting: %s" % e, file=sys.stderr)
            return 0
        if a.send and S.missing_env():
            print("--send needs %s in the environment. Running DRY-RUN instead." % ", ".join(S.missing_env()))
            a.send = False
        p = paths_for(bool(a.send))
        lock = acquire_lock(p["lock"])
        if lock is None:
            msg = "another %s loop is already running (it holds %s). Not starting a second one." % (p["kind"], os.path.relpath(p["lock"], ROOT))
            _logger(p["looplog"]).info("NOT starting: %s", msg)
            print("NOT starting: %s" % msg, file=sys.stderr)
            return 0
        bound_file(ERRLOG, ERRLOG_MAX_BYTES)
        rt = Runtime(cfg, a.send, paths=p)
        return loop(rt, max_cycles=a.max_cycles)
    # once
    if a.risk_gbp is not None and not (0 < a.risk_gbp <= max(C.TRANCHE_RISK_GBP)):
        print("--risk-gbp must be above 0 and at most the largest tranche budget (%.0f); it is also capped per tranche" % max(C.TRANCHE_RISK_GBP), file=sys.stderr)
        return 2
    if not (0.5 <= a.gbp_per_usd <= 1.2):
        print("--gbp-per-usd must be between 0.5 and 1.2 (it is GBP per 1 USD)", file=sys.stderr)
        return 2
    if a.stop_pct is not None and not (0.002 <= a.stop_pct <= 0.10):
        print("--stop-pct must be between 0.002 (0.2%) and 0.10 (10%)", file=sys.stderr)
        return 2
    if not a.strategy:
        print("--strategy is required", file=sys.stderr)
        return 2
    try:
        req = json.loads(a.strategy)
    except ValueError:
        print("--strategy must be JSON", file=sys.stderr)
        return 2
    key = strategy_key(req)
    ok, why = live_allowed(a.send, key, approved_path=SV.APPROVED_PATH)
    if a.send and not ok:
        print("refusing to send live: %s. Running DRY-RUN instead." % why)
    try:
        snd = S.TelegramSender(key=key, send_flag=True, approved_path=SV.APPROVED_PATH) if ok else S.DryRunSender()
    except S.SenderError as e:
        print("refusing: %s" % e)
        return 2
    # `once` obeys the same file separation and lock as the loops: live uses the live cache and live lock (refused if a live loop is running); dry-run uses the dry-run cache
    # only if no dry-run loop holds the lock, else it works in memory.
    p = paths_for(bool(ok))
    lock = acquire_lock(p["lock"])
    if lock is None and ok:
        print("refusing: a live loop is already running (it holds %s). Use that loop, or stop it first." % os.path.relpath(p["lock"], ROOT), file=sys.stderr)
        return 2
    svc = SV.Service(BinanceKlines(), snd, log, req, runner.real_paths(), a.stop_pct, a.risk_gbp, a.gbp_per_usd, cache_path=p["bars"] if lock is not None else None,
                     bars=BarStore(BinanceKlines(), p["bars"] if lock is not None else None, floor=HARD_FLOOR_TS))
    for act in svc.run_once():
        if act["action"] != "alert":
            print("%s: %s" % (act["action"], act.get("reason", act.get("id", ""))))
    return 0


def guarded(argv=None):
    """Top-level guard: never let a traceback (which could carry a URL or token) reach the terminal."""
    try:
        return main(argv)
    except SystemExit:
        raise
    except KeyboardInterrupt:
        return 0
    except Exception as e:
        print("unexpected error (%s); details withheld" % type(e).__name__, file=sys.stderr)
        return 3


if __name__ == "__main__":
    sys.exit(guarded())
