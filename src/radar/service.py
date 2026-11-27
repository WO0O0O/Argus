"""The radar loop: poll, detect touches, alert. LIVE side (decision D42): reads and writes data/alerts/radar/ only. ALERT ONLY: no orders, no broker, no credentials.

Outputs per alert: a terminal block, a macOS notification (osascript) and a Telegram message in DRY-RUN only (DryRunSender: nothing is ever sent, no token is read).
Alerts in the Asia window (configurable, default 00:00-08:00 UTC) and alerts about bars older than LATE_S are MUTED: terminal and log only.
Started by hand in the foreground (scripts/sr_radar.py). Not a daemon, no launchd.
"""
import subprocess
import sys
import time

from src.alerts.macro_calendar import CalendarError, MacroCalendar
from src.alerts.sender import DryRunSender

from . import cache as ca
from . import candles as cd
from . import channels as chn
from . import indicators as ind
from . import score as sc
from . import symbols as sy
from . import touch as tc

LATE_S = 300                    # (default of Symbol.late_s; the per-symbol value is used) an event whose bar closed more than 5 minutes ago is LATE (after sleep or an outage): logged and shown, never notified
CONTEXT_REFRESH_S = 300
CHART_BARS = 400                # 15-minute candles kept for the chart (about 4 days)
MAX_STATE_ALERTS = 40
STATE_VERSION = 1


def fmt_utc(ts):
    return time.strftime("%Y-%m-%d %H:%M:%SZ", time.gmtime(ts))


class Notifier:
    """macOS desktop notification through osascript. The text is passed as ONE argument (no shell); quotes and backslashes are escaped for AppleScript."""

    def __init__(self, enabled=True, run=subprocess.run, platform=sys.platform):
        self.enabled = bool(enabled) and platform == "darwin"
        self._run = run
        self.sent = []

    @staticmethod
    def _esc(s):
        return str(s).replace("\\", "\\\\").replace('"', "'").replace("\n", " ")[:220]

    def notify(self, title, body):
        self.sent.append((title, body))
        if not self.enabled:
            return False
        script = 'display notification "%s" with title "%s"' % (self._esc(body), self._esc(title))
        try:
            self._run(["osascript", "-e", script], timeout=10, check=False, capture_output=True)
            return True
        except Exception:
            return False


class Radar:
    def __init__(self, feed, directory=None, notifier=None, sender=None, asia=None, debounce_s=tc.DEFAULT_DEBOUNCE_S, clock=time.time, out=print,
                 macro=None, min_notify_tier="MODERATE", symbol=None):
        self.sym = symbol or sy.BTC                              # LIVE INDICATOR ONLY for every symbol (D43)
        self.feed, self.paths, self.clock, self.out = feed, ca.paths(directory or ca.symbol_dir(self.sym)), clock, out
        self.market_closed, self.market_note, self.reopen_ts, self.closed_override = False, "", None, False
        self.notifier = notifier or Notifier(False)
        self.sender = sender or DryRunSender(out=lambda s: self.out("  [telegram DRY-RUN: %d characters, NOT sent]" % len(s.split("\n", 1)[-1])))
        self.asia, self.debounce_s = tuple(asia if asia is not None else self.sym.asia), debounce_s
        self.min_notify_rank = sc.TIER_ORDER.index(min_notify_tier)
        self.tracker = tc.TouchTracker(debounce_s)
        self.daily, self.series, self.scored = [], {}, []
        self.last_bar_ts = None
        self.price, self.price_ts = None, None
        self.ctx, self.ctx_at, self.ctx_text = {}, 0, "RSI(14) 1h n/a | 1d n/a. Daily: n/a."
        self.chart, self.chart_at = [], 0
        self.alerts = []
        self.feed_ok, self.feed_msg = True, ""
        try:
            self.macro = macro if macro is not None else MacroCalendar.load()
        except CalendarError:
            self.macro = MacroCalendar.unavailable()

    # ------------------------------------------------------------ data
    def load_cache(self):
        self.daily = ca.load_daily(self.paths["daily"])

    def refresh_daily(self, now):
        """Fetch only what is missing. Returns how many new completed days were added."""
        last = self.daily[-1][0] if self.daily else None
        need = last is None or last + 2 * cd.DAY <= (int(now) // cd.DAY) * cd.DAY       # the cache does not yet reach yesterday
        if not need:
            return 0
        rows = self.feed.daily_from(0 if last is None else last + cd.DAY)
        rows = [r for r in rows if last is None or r[0] > last]
        if rows:
            cd.check_daily(self.daily + rows)
            if last is None:
                ca.rewrite_daily(self.paths["daily"], rows)
            else:
                ca.append_daily(self.paths["daily"], rows)
            self.daily.extend(rows)
        return len(rows)

    def recompute(self, now):
        closed = [r for r in self.daily if r[0] + cd.DAY <= now]
        self.series = chn.analyse_all(closed)
        flat = chn.channels_at(self.series, now)
        self.scored = sc.score_channels(flat)
        self.tracker.set_channels(self.scored)

    def channel_table(self, now, params=None):
        """Plain-text table of every channel (for the TradingView comparison). params=chn.TV_DEFAULTS uses the indicator's own defaults on every timeframe."""
        closed = [r for r in self.daily if r[0] + cd.DAY <= now]
        series = chn.analyse_all(closed, params=params)
        scored = sc.score_channels(chn.channels_at(series, now))
        lines = ["Daily candles through %s UTC (last CLOSED day). Settings: %s" % (fmt_utc(closed[-1][0])[:10] if closed else "none", "indicator defaults 10/300/290 on every timeframe" if params else "radar per-timeframe table (docs/SR_RADAR.md)"),
                 "%-3s %12s %12s %9s %7s %8s %6s %-8s %s" % ("tf", "bottom", "top", "strength", "pivots", "touches", "score", "tier", "state calculated at candle close")]
        for tf in cd.TIMEFRAMES:
            for c in sorted([x for x in scored if x.tf == tf], key=lambda x: -x.top):
                lines.append("%-3s %12.2f %12.2f %9d %7d %8d %6.1f %-8s %s" % (c.tf, c.bottom, c.top, c.strength, c.pivots, c.touches, c.score, c.tier, fmt_utc(c.calc_ts)))
            if not [x for x in scored if x.tf == tf]:
                lines.append("%-3s (no channel yet: not enough closed candles for this setting)" % tf)
        return "\n".join(lines)

    def prime_debounce(self):
        fires = {}
        for a in ca.read_alerts_tail(self.paths["alerts"]):
            try:
                fires[(str(a["tf"]), round(float(a["top"]), 2), round(float(a["bottom"]), 2))] = int(a["bar_ts"])
            except (KeyError, ValueError, TypeError):
                continue
        self.tracker.prime(fires)

    def refresh_context(self, now, force=False):
        if not force and now - self.ctx_at < CONTEXT_REFRESH_S:
            return
        h1 = self.feed.klines("1h", 100)
        m15 = self.feed.klines("15m", CHART_BARS)
        closes_d = [r[4] for r in self.daily if r[0] + cd.DAY <= now]
        price = self.price if self.price is not None else (h1[-1][4] if h1 else None)
        self.ctx = ind.context([b[4] for b in h1], closes_d + ([price] if price else []))
        self.ctx_text = ind.context_line(self.ctx)
        self.chart = [[b[0], b[1], b[2], b[3], b[4]] for b in m15]
        self.ctx_at = now

    # ------------------------------------------------------------ polling
    def macro_text(self, ts):
        try:
            kind, label = self.macro.status(ts)
        except Exception:
            return "Macro: calendar unavailable; check the news yourself."
        if kind == "blocked":
            return "MACRO WARNING: %s release window (30 min either side) is ACTIVE. Stand aside unless you have a reason." % label
        if kind == "uncovered":
            return "Macro: the calendar does not cover this date (CPI/PPI/NFP/FOMC not checked); check the news yourself."
        return "Macro: no CPI/PPI/NFP/FOMC window active (only those four are checked)."

    def poll(self):
        """One cycle. Never raises for a feed problem: the failure is shown and the next cycle retries. Returns the list of alerts produced."""
        now = self.clock()
        produced = []
        scheduled_closed = sy.feed_closed(self.sym, now)
        if not scheduled_closed:
            self.closed_override = False
        age = None if self.price_ts is None else now - self.price_ts
        if scheduled_closed and not self.closed_override and age is not None and age > sy.max_closure_s(self.sym) + sy.CLOSED_MARGIN_S:
            self.closed_override = True                        # the last price is older than any legitimate closure: do not trust the schedule, poll for real
        if scheduled_closed and not self.closed_override:      # the market is shut: nothing to fetch, and silence is NOT a stale feed
            self.market_closed, self.reopen_ts = True, sy.reopens_at(self.sym, now)
            self.market_note = "Market closed; reopens %s. Last price %s." % (fmt_utc(self.reopen_ts) if self.reopen_ts else "at an unknown time",
                                                                              "age unknown (radar restarted)" if age is None else "%.1f h old" % (age / 3600.0))
            self.feed_ok, self.feed_msg = True, ""
            self.out("%s  %s %s No polling." % (fmt_utc(now), self.sym.short, self.market_note))
            self.write_state(now)
            return produced
        self.market_closed, self.reopen_ts = False, None
        self.market_note = self.sym.reference_note if sy.reference_closed(self.sym, now) else ""
        if scheduled_closed:                                   # override: the schedule says closed but the last price is too old for that
            self.market_note = "WARNING: the schedule says closed, but the last price is %.1f h old, longer than any closure. Polling anyway; the closed window may be wrong or the feed dead." % (age / 3600.0)
        try:
            if self.refresh_daily(now) or not self.series:
                self.recompute(now)
            n = 3 if self.last_bar_ts is None else max(3, min(1000, int((now - self.last_bar_ts) // 60) + 2))
            bars = self.feed.klines("1m", n)
            self.refresh_context(now, force=not self.chart)
            self.feed_ok, self.feed_msg = True, ""
        except Exception as e:                                  # FeedError, CacheError, ValueError: show, keep running
            self.feed_ok, self.feed_msg = False, "data problem: %s (retrying next cycle)" % (str(e)[:80] or type(e).__name__)
            self.out("%s  %s" % (fmt_utc(now), self.feed_msg))
            self.write_state(now)
            return produced
        if not bars:
            self.write_state(now)
            return produced
        for b in bars:
            ts, o, h, l, c, v, closed = b
            if self.last_bar_ts is not None and closed and ts <= self.last_bar_ts:
                continue
            for ev in self.tracker.feed_bar(ts, l, h, c, self.scored):
                produced.append(self.emit(ev, now))
            if closed:
                self.last_bar_ts = ts
        self.price, self.price_ts = bars[-1][4], bars[-1][0]
        self.out(self.status_line(now))
        self.write_state(now)
        return produced

    # ------------------------------------------------------------ alerts
    def emit(self, ev, now):
        ch = next((c for c in self.scored if tc.key_of(c) == ev.key), None)
        muted = tc.in_asia(ev.bar_ts, self.asia)
        late = now - (ev.bar_ts + 60) > self.sym.late_s
        info_only = muted or late
        asia_text = "%02d:00-%02d:00" % self.asia
        age = None
        if ch is not None:
            age = "Level age: last pivot %.0f days ago; %d candles of this timeframe traded in it (loopback window)." % (max(0, ev.bar_ts - ch.last_pivot_ts) / cd.DAY, ch.touches)
        text = tc.format_alert(ev, self.scored, self.ctx_text, self.macro_text(ev.bar_ts), muted, symbol=self.sym.feed_symbol, now=now, asia_text=asia_text, age_text=age, decimals=self.sym.decimals)
        if sy.reference_closed(self.sym, ev.bar_ts) and self.sym.reference_note:
            text += "\n" + self.sym.reference_note
        if late:
            text = "[LATE: bar from %s, %.0f min ago] " % (fmt_utc(ev.bar_ts), (now - ev.bar_ts) / 60.0) + text
        rec = {"utc": fmt_utc(now), "bar_ts": int(ev.bar_ts), "kind": ev.kind, "tf": ev.tf, "top": ev.top, "bottom": ev.bottom, "direction": ev.direction,
               "edge": ev.edge, "price": ev.price, "tier": ch.tier if ch else None, "score": ch.score if ch else None, "muted": muted, "late": late,
               "through": ev.through, "text": text}
        ca.append_alert(self.paths["alerts"], rec)
        self.alerts.append(rec)
        self.alerts = self.alerts[-MAX_STATE_ALERTS:]
        self.out("\n" + "=" * 78 + "\n" + fmt_utc(ev.bar_ts) + "\n" + text + "\n" + "=" * 78)
        if not info_only:
            if ev.kind == "TOUCH" and ch is not None and sc.TIER_ORDER.index(ch.tier) >= self.min_notify_rank:      # INSIDE is shown and logged, never a desktop notification
                label = "SUPPORT" if ev.direction == "long" else "RESISTANCE"
                self.notifier.notify("SR Radar: %s %s %s" % (label, ch.tf, ch.tier),
                                     "%s %s at %s-%s (score %.1f). %s" % (self.sym.short, self.money(ev.price), self.money(ch.bottom), self.money(ch.top), ch.score, self.ctx_text))
            self.sender.send(text)                               # DryRunSender only: prints a one-line note, sends nothing
        return rec

    # ------------------------------------------------------------ state for the app and the terminal
    def money(self, x):
        return ("{:,.%df}" % self.sym.decimals).format(x)

    def nearest(self):
        if self.price is None:
            return None, None
        sup = [c for c in self.scored if c.top < self.price]
        res = [c for c in self.scored if c.bottom > self.price]
        s = max(sup, key=lambda c: c.top) if sup else None
        r = min(res, key=lambda c: c.bottom) if res else None
        return s, r

    def status_line(self, now):
        s, r = self.nearest()

        def d(c, edge):
            return "none" if c is None else "%s %s-%s %s %.2f%%" % (c.tf, self.money(c.bottom), self.money(c.top), c.tier, abs(self.price - edge) / self.price * 100)
        mute = " [ASIA: muted]" if tc.in_asia(now, self.asia) else ""
        return "%s  %s %s%s | support: %s | resistance: %s" % (fmt_utc(now), self.sym.feed_symbol, "{:,.2f}".format(self.price), mute, d(s, s.top if s else 0), d(r, r.bottom if r else 0))

    def state(self, now):
        chans = []
        for c in self.scored:
            chans.append({"id": "%s:%.2f:%.2f" % (c.tf, c.top, c.bottom), "tf": c.tf, "top": c.top, "bottom": c.bottom, "score": c.score, "tier": c.tier, "base": c.base,
                          "confluence": c.confluence, "pivots": c.pivots, "touches": c.touches, "strength": c.strength, "lastPivotTs": c.last_pivot_ts, "calcTs": c.calc_ts})
        return {"version": STATE_VERSION, "updatedTs": int(now), "updatedUtc": fmt_utc(now), "symbol": self.sym.id, "symbolLabel": self.sym.label, "unit": self.sym.unit, "decimals": self.sym.decimals,
                "marketClosed": self.market_closed, "marketNote": self.market_note, "closedOverride": self.closed_override, "price": self.price, "priceTs": self.price_ts,
                "feedOk": self.feed_ok, "feedMessage": self.feed_msg, "asia": {"startHour": self.asia[0], "endHour": self.asia[1], "mutedNow": tc.in_asia(now, self.asia)},
                "debounceMinutes": int(self.debounce_s // 60), "context": {k: (round(v, 4) if isinstance(v, float) else v) for k, v in self.ctx.items()}, "contextText": self.ctx_text,
                "channels": chans, "candles": self.chart, "candleSeconds": 900, "alerts": [{k: a[k] for k in ("utc", "bar_ts", "kind", "tf", "tier", "score", "top", "bottom", "direction", "edge", "price", "muted", "late", "text")} for a in self.alerts],
                "dailyThrough": self.daily[-1][0] if self.daily else None, "evidence": "INFORMATION"}

    def write_state(self, now):
        try:
            ca.write_state(self.paths["state"], self.state(now))
        except (OSError, ValueError) as e:
            self.out("could not write the state file (%s)" % type(e).__name__)

    # ------------------------------------------------------------ run
    def start(self):
        now = self.clock()
        self.load_cache()
        self.out("%s  SR Radar starting for %s. ALERT ONLY, LIVE INDICATOR ONLY: no orders, no broker, no research use. Telegram is DRY-RUN (nothing is sent). Asia mute %02d:00-%02d:00 UTC." % (fmt_utc(now), self.sym.label, self.asia[0], self.asia[1]))
        try:
            self.refresh_daily(now)
        except Exception as e:                                  # feed down at start-up: keep going with the cache, every poll retries
            self.out("could not refresh the daily candles (%s); using the cache, retrying every cycle" % (str(e)[:60] or type(e).__name__))
        self.out("daily candles cached: %d (through %s)" % (len(self.daily), fmt_utc(self.daily[-1][0]) if self.daily else "none"))
        self.recompute(now)
        by_tf = {}
        for c in self.scored:
            by_tf[c.tf] = by_tf.get(c.tf, 0) + 1
        self.out("channels: " + ", ".join("%s %d" % (tf, by_tf.get(tf, 0)) for tf in cd.TIMEFRAMES) + "  (UNVALIDATED against TradingView; see docs/SR_RADAR.md)")
        self.prime_debounce()

    def run(self, interval=60, once=False, sleep=time.sleep):
        self.start()
        while True:
            t0 = self.clock()
            self.poll()
            if once:
                return
            sleep(max(1.0, interval - (self.clock() - t0)))
