"""Alert orchestration: bars in, at most one message out per new signal, everything logged. ALERT ONLY: no order is ever placed.

Global rules enforced on EVERY buy alert, whatever the strategy: trading window 08:00-17:00 UTC; the REAL macro calendar (config/macro_blackouts.csv) and it FAILS
CLOSED when the calendar does not cover the date; the daily circuit breaker (recorded outcomes only); a hard stop; the campaign-risk ceiling and tranche
budgets; the float cap; no missing 1-minute bar in the last two days (fail closed); and, for regime-gated strategies, enough DAILY history (230 closes, see
daily.py) or, without daily seeding, 230 days of post-holdout bars.

Every BUY alert has a matching CLOSE path, checked on every poll from the stored bars so it survives restarts: the take-profit level, the hard stop (scanned in TIME ORDER,
the first level hit wins, adverse first inside one bar), the explicit flat-by-20:00-UTC close for intraday strategies (Dan Strat 2.0), the one-day time limit, the daily
circuit breaker, and the strategy's own exit. A CLOSE alert closes ALL open alerts of that strategy and mode. An alert stays ARMED (CLOSE paths, and the tranche, campaign risk
and margin of the next BUY: fail closed) from the moment it is sent until a CLOSE alert for it was sent or the owner explicitly ignores it: the owner reads Telegram on a phone and
records later at a desk, and a spare CLOSE costs nothing while a missed one costs money. NEW BUY alerts use the strategy's sender (gated by the approved key); CLOSE, flat and
DATA STALE notices for alerts already sent live use a notice sender that does not check the approved key, so removing a key can never hide an open position. Time-based exits
run on stale data too (price shown as unknown). With an armed alert and stale or missing data a "DATA STALE" alert is sent (or logged in dry-run)
once per outage, and an "alerts back" message on recovery. Dry-run and live state never mix. Every message carries an "Evidence:" line (src/alerts/evidence.py).
"""
import bisect
import hashlib
import time

from src.explore.dan_strat2 import in_session

from . import constants as C
from . import evidence
from .bars import BarStore
from .feed import HARD_FLOOR_TS, BinanceKlines, FeedError
from .macro_calendar import CalendarError, MacroCalendar
from .sender import APPROVED_PATH, LIVE_ENV, AmbiguousSendError, LiveBlocked, SenderError, live_allowed   # noqa: F401  (re-exported: the gate lives in sender.py)
from .signals import SignalError, evaluate, strategy_key
from .sizing import SizingRefused, size_alert

TIME_LIMIT_S = 24 * 3600
FLAT_FAMILIES = {"dan2": C.FLAT_UTC_HOUR_DAN2}          # families that are intraday by construction (flat by this UTC hour)


def _fmt_ts(ts):
    return time.strftime("%H:%M UTC", time.gmtime(ts))


def accept_command(sid):
    return "python3 scripts/alerts.py record --id %s --decision accept" % sid


def format_buy(sig, size, stop, tranche, used, now, strategy_id, gbp_per_usd, tier_line=None, alert_id=None, flat_hour=None, macro_line=None, earlier=None, added_stop=False):
    tp = "n/a" if sig["tp"] is None else "%.0f" % sig["tp"]
    sid = alert_id or "(not assigned)"
    lines = [
        "BUY BTCUSD  (ALERT ONLY: no order placed)",
        "Alert id: %s" % sid,
        tier_line or evidence.line("UNPROVEN"),
        "Strategy: %s" % strategy_id,
        "Entry: about %.0f (market)" % sig["ref_price"],
        "Hard stop: %.0f  (%.2f%% below entry)%s" % (stop, (sig["ref_price"] - stop) / sig["ref_price"] * 100,
                                                   "  NOTE: this protective stop is ADDED by the alert layer; the backtest of this strategy had no stop-loss" if added_stop else ""),
        "Take profit: %s" % tp,
        "Size: %.2f lots  (risk GBP %.2f, margin GBP %.2f at %g:1)" % (size["lots"], size["risk_gbp"], size["margin_gbp"], C.LEVERAGE),
        "Tranche T%d. Campaign risk after this: GBP %.2f of %.0f" % (tranche + 1, used + size["risk_gbp"], C.CAMPAIGN_RISK_GBP)]
    if size["notes"]:
        lines.append("Note: " + "; ".join(size["notes"]))
    lines += ["UNVERIFIED sizing: 1 lot = %g BTC, minimum lot %.2f, GBP/USD %.4f used. Check all three in MT5 before acting." % (
                  C.CONTRACT_SIZE_BTC_PER_LOT, C.MIN_LOT, gbp_per_usd),
              "ENTRY PRICE valid until %s (%d minutes). After that the price has moved: enter only if you accept that." % (_fmt_ts(now + C.ALERT_VALID_MINUTES * 60), C.ALERT_VALID_MINUTES),
              "IF YOU ENTER, record it (a desk is fine, any time within %d hours): %s" % (C.ALERT_RECORD_HOURS, accept_command(sid)),
              "IF YOU DO NOT ENTER: python3 scripts/alerts.py record --id %s --decision ignore  (stops CLOSE alerts for it)." % sid,
              "CLOSE alerts follow for this BUY whether or not you record it (a spare CLOSE is harmless; a missed one costs money). An unanswered alert still COUNTS toward the tranche, the "
              "campaign risk (GBP %.0f) and the margin of the next BUY (fail closed): record accept or ignore to settle it. Only an accept feeds the daily breaker." % C.CAMPAIGN_RISK_GBP,
              ("Closes will follow at the target, the stop, the flat time %02d:00 UTC (intraday: never held overnight), or the daily breaker." % flat_hour) if flat_hour else
              "Closes will follow at the target, the stop, 24 hours, or the daily breaker.",
              "Window 08:00-17:00 UTC. Never widen a stop. The daily breaker counts only outcomes you record."]
    if earlier:
        lines.append("EARLIER alerts still unanswered (they count in this size and risk): %s. Record accept or ignore for each." % ", ".join(earlier))
    if macro_line:
        lines.append(macro_line)
    return "\n".join(lines)


def format_close(sig, strategy_id, reason="strategy exit", tier_line=None, hit_ts=None, unconfirmed=None):
    lines = ["CLOSE BTCUSD  (ALERT ONLY: no order placed)", tier_line or evidence.line("UNPROVEN"), "Strategy: %s" % strategy_id, "Reason: %s" % reason]
    price = sig.get("ref_price")
    ptxt = ("price now about %.0f" % price) if price else "price UNKNOWN (the data is stale: look at MT5 now)"
    if hit_ts is not None:
        lines.append("Level hit at %s; %s. Close at market now if you are still in." % (_fmt_ts(hit_ts), ptxt))
    else:
        lines.append(("Price about %.0f." % price) if price else "Price UNKNOWN (the data is stale): look at MT5 now.")
    lines.append("Close ALL open positions from the BUY alerts of this strategy at market.")
    if unconfirmed:
        lines.append("Includes alert(s) you never confirmed: %s. If you did not enter them, ignore this part." % ", ".join(unconfirmed))
    return "\n".join(lines)


def format_stale(strategy_id, age_min, n_open):
    return "\n".join(["DATA STALE: manage your positions manually  (ALERT ONLY: no order placed)", "Strategy: %s" % strategy_id,
                      "The price feed has been silent or stale for about %d minutes and you have %d open alert(s). Stops, targets and the time limit CANNOT be watched "
                      "right now: look at your positions in MT5 yourself and use your hard stops." % (age_min, n_open),
                      "You will get one 'alerts back' message when the data returns."])


def format_back(strategy_id):
    return "ALERTS BACK: price data is flowing again for %s. Exit checks resumed; any level hit meanwhile is reported in a CLOSE alert." % strategy_id


class Service:
    def __init__(self, feed, sender, log, req, paths, stop_pct=None, risk_gbp=None, gbp_per_usd=C.GBP_PER_USD_DEFAULT, send_mode=None,
                 cache_path=None, calendar=None, bars=None, daily=None, eval_days=None, tier=None, name=None, flat_hour=None, close_sender=None, dry_sender=None):
        self.sender, self.log, self.req, self.paths = sender, log, req, paths
        self.close_sender, self.dry_sender, self._warned_unsendable = close_sender, dry_sender, False
        self.skip_dry = False          # set by a LIVE loop while a dry-run loop holds its lock: the dry-run book then belongs to that loop
        self.stop_pct, self.risk_gbp, self.gbp_per_usd = stop_pct, risk_gbp, gbp_per_usd
        self.key = strategy_key(req)
        self.name = name or req.get("family", "strategy")
        self.tier = tier or evidence.tier_for(self.key, family=req.get("family"))
        self.daily, self.eval_days = daily, eval_days
        self.flat_hour = flat_hour if flat_hour is not None else FLAT_FAMILIES.get(req.get("family"))
        self.gated = (req.get("params") or {}).get("regime", "none") != "none"
        self.bars = bars or BarStore(feed, cache_path, from_earliest=self.gated, floor=HARD_FLOOR_TS if isinstance(feed, BinanceKlines) else 0)
        if calendar is None:
            try:
                calendar = MacroCalendar.load()
            except CalendarError:
                calendar = MacroCalendar.unavailable()               # nothing covered: every BUY fails closed
        self.calendar = calendar

    @property
    def mode(self):
        """The REAL mode of whatever sender this service currently has (a service that fell back to dry-run says dry-run)."""
        return getattr(self.sender, "mode", "unknown")

    # ---- bars
    @property
    def feed(self):
        return self.bars.feed

    @feed.setter
    def feed(self, value):
        self.bars.feed = value

    @property
    def rows(self):
        return self.bars.rows

    @rows.setter
    def rows(self, value):
        self.bars.rows = value

    def refresh(self, now):
        self.bars.refresh(now)

    def warmup_days(self):
        return self.bars.distinct_days()

    def tier_line(self):
        return evidence.line(self.tier)

    def _suppress(self, sig, reason):
        if not self.log.has_suppressed(self.key, self.mode, sig["type"], sig["bar_ts"]):
            self.log.append({"event": "suppressed", "strategy": self.key, "mode": self.mode, "type": sig["type"], "bar_ts": sig["bar_ts"], "reason": reason,
                             "evidence_tier": self.tier})
        return {"action": "suppressed", "reason": reason}

    def _data_age_s(self, now):
        return None if not self.rows else now - (self.rows[-1][0] + 60)

    # ---- books: one per MODE that can have armed alerts. NEW BUY alerts use self.sender (gated by the approved key). CLOSE, flat and DATA STALE notices for alerts that
    # were already sent keep using a NOTICE sender that does not check the approved key, so removing a key can never hide an open live position.
    def _books(self):
        books = {}
        books[self.mode] = self.close_sender if (self.mode == "sent" and self.close_sender is not None) else self.sender
        if self.close_sender is not None and "sent" not in books:
            books["sent"] = self.close_sender
        if self.dry_sender is not None and "dry-run" not in books:
            books["dry-run"] = self.dry_sender
        if self.skip_dry:
            books.pop("dry-run", None)
        return books

    def _warn_unsendable(self, now):
        """Live alerts are armed but there is no way to send: tell the loop log once (the loop prints every action)."""
        if self.mode == "sent" or "sent" in self._books():
            return []
        armed = self.log.armed_buys(self.key, "sent", now)
        if armed and not self._warned_unsendable:
            self._warned_unsendable = True
            return [{"action": "warning", "reason": "%d live BUY alert(s) are armed but live sending is not possible now (intent, ALERTS_LIVE or credentials missing): manage them in MT5 yourself" % len(armed)}]
        if not armed:
            self._warned_unsendable = False
        return []

    # ---- data outages: tell the owner once, and again when the data is back
    def outage_check(self, now):
        out = []
        age = self._data_age_s(now)
        stale = age is None or age > C.DATA_STALE_MINUTES * 60
        for mode, snd in self._books().items():
            armed = self.log.armed_buys(self.key, mode, now)
            was = self.log.outage_open(self.key, mode)
            if stale and armed and not was:
                out.append(self._notify("data_stale", format_stale(self.name, 0 if age is None else int(age // 60), len(armed)), now, mode, snd))
            elif (not stale) and was:
                out.append(self._notify("data_back", format_back(self.name), now, mode, snd))
        return out

    def _repeat(self, text, n, what):
        """Line 2 of a retried message: line 1 stays the exact header the notice allowlist expects (an ALERTS BACK message is one line, so the note goes after it)."""
        if n <= 0:
            return text
        head, _, rest = text.partition("\n")
        note = "REPEAT: an earlier %s may already have reached you (attempt %d)" % (what, n + 1)
        return head + "\n" + note + (("\n" + rest) if rest else "")

    def _notify(self, event, text, now, mode=None, snd=None):
        mode, snd = mode or self.mode, snd or self.sender
        n, next_ts = self.log.retry_state(self.key, mode, "notice")
        if next_ts is not None and now < next_ts:
            return {"action": "retrying", "reason": event}
        try:
            snd.send(self._repeat(text, n, "notice"))
        except SenderError as e:
            n += 1
            delay = self.RETRY_DELAYS[n - 1] if n <= len(self.RETRY_DELAYS) else 900
            self.log.append({"event": "send_failed", "id": "notice-" + event, "channel": "notice", "strategy": self.key, "mode": mode, "reason": str(e)[:200],
                             "attempt": n, "next_ts": int(now) + delay})
            return {"action": "notice_failed", "reason": "%s (attempt %d, next try in %d s)" % (str(e)[:100], n, delay)}
        self.log.append({"event": event, "strategy": self.key, "mode": mode, "sent_ts": int(now), "evidence_tier": "INFORMATION"})
        return {"action": event, "text": text}

    # ---- the poll
    def run_once(self, now=None, refreshed=False):
        now = time.time() if now is None else now
        err = None
        if not refreshed:
            try:
                self.refresh(now)
            except FeedError as e:
                err = e
        actions = self.outage_check(now)
        age = self._data_age_s(now)
        fresh = age is not None and age <= C.MAX_BAR_AGE_SECONDS
        for mode, snd in self._books().items():
            actions += self._exit_checks(now, mode, snd, fresh)        # ALWAYS: time-based exits and stored-bar level hits need no fresh data (price shown as unknown when stale)
        actions += self._warn_unsendable(now)
        if self.skip_dry and self.mode == "dry-run":                     # a live loop does not evaluate or log dry-run signals while the dry-run loop runs
            return actions
        if err is not None:
            return actions + [{"action": "error", "reason": str(err)[:200]}]
        try:
            seed = self.daily.rows if self.daily is not None else None
            res = evaluate(self.bars.window(self.eval_days, align=True), self.req, self.paths, now, seed)
        except SignalError as e:
            return actions + [{"action": "error", "reason": str(e)[:200]}]
        if res["stale"]:
            return actions + [{"action": "stale", "reason": "last closed bar is too old"}]
        for sig in res["signals"]:
            if sig["type"] == "CLOSE":
                for mode, snd in self._books().items():
                    sid = hashlib.sha256(("%s|%s|%s|%s" % (self.key, mode, sig["type"], sig["bar_ts"])).encode()).hexdigest()[:16]
                    if self.log.has_signal(sid):
                        actions.append({"action": "duplicate", "id": sid})
                        continue
                    if not self.log.armed_buys(self.key, mode, now):
                        if mode == self.mode:
                            actions.append(self._suppress(sig, "no open BUY alert to close"))
                        continue
                    actions.append(self._deliver(sid, sig, format_close(sig, res["strategy_id"], "strategy exit signal", self.tier_line(), unconfirmed=self._unconfirmed(now, mode)),
                                                 res["strategy_id"], {"reason": "strategy exit"}, now, mode, snd))
                continue
            sid = hashlib.sha256(("%s|%s|%s|%s" % (self.key, self.mode, sig["type"], sig["bar_ts"])).encode()).hexdigest()[:16]
            if self.log.has_signal(sid):
                actions.append({"action": "duplicate", "id": sid})
                continue
            actions.append(self._buy(sid, sig, res["strategy_id"], now))
        return actions

    def _unconfirmed(self, now, mode=None):
        mode = mode or self.mode
        opens = set(self.log.open_buys(self.key, mode, now))
        return [i for i in self.log.armed_buys(self.key, mode, now) if i not in opens]

    # ---- CLOSE paths that do not depend on the strategy object: level, time and breaker checks on the stored bars
    @staticmethod
    def _start_ts(b):
        """The first bar that can count for an alert is the one AFTER the signal bar (a bar that closed before the alert cannot have hit its levels)."""
        return b["bar_ts"] + 60 if isinstance(b.get("bar_ts"), (int, float)) else b.get("sent_ts", 0)

    def _first_level_hit(self, buys):
        """(reason, hit_ts) of the FIRST bar, in time order, that touched a stop or a target of any armed alert (stop before target inside one bar), or None. The reason names
        the alert id and its entry price."""
        ts_list = [r[0] for r in self.rows]
        start = bisect.bisect_left(ts_list, min(self._start_ts(b) for b in buys))
        for r in self.rows[start:]:
            for b in buys:
                if r[0] < self._start_ts(b):
                    continue
                stop = b.get("stop")
                if stop is not None and r[3] <= stop:
                    return "stop level %.0f reached on alert %s (entry about %.0f)" % (stop, b.get("id"), b.get("ref_price") or 0), r[0]
            for b in buys:
                if r[0] < self._start_ts(b):
                    continue
                tp = b.get("tp")
                if tp is not None and r[2] >= tp:
                    return "target %.0f reached on alert %s (entry about %.0f)" % (tp, b.get("id"), b.get("ref_price") or 0), r[0]
        return None

    def _flat_ts(self, oldest_sent):
        """The first flat time (flat_hour UTC) at or after the alert was sent."""
        day0 = int(oldest_sent) // 86400 * 86400
        t = day0 + self.flat_hour * 3600
        return t if t > oldest_sent else t + 86400

    def _exit_checks(self, now, mode=None, snd=None, fresh=True):
        mode, snd = mode or self.mode, snd or self.sender
        armed = self.log.armed_buys(self.key, mode, now)
        if not armed:
            return []
        sigs = {e["id"]: e for e in self.log.events() if e.get("event") == "signal"}
        buys = [sigs[i] for i in armed if i in sigs]
        if not buys:
            return []
        last = self.rows[-1] if self.rows else None
        reason, hit_ts = None, None
        if self.log.circuit_breaker_active(now, mode):
            reason = "daily GBP %.0f circuit breaker is active: close everything" % C.DAILY_LOSS_BREAKER_GBP
        if reason is None and self.rows:
            hit = self._first_level_hit(buys)
            if hit:
                reason, hit_ts = hit
        oldest = min(b.get("sent_ts", now) for b in buys)
        if reason is None and self.flat_hour is not None and now >= self._flat_ts(oldest):
            reason = "flat by %02d:00 UTC: this strategy is intraday and is never held overnight" % self.flat_hour
        if reason is None and now - oldest >= TIME_LIMIT_S:
            reason = "time limit: one day since the first alert"
        if reason is None:
            return []
        sid = hashlib.sha256(("%s|%s|CLOSE|%s|%s" % (self.key, mode, ",".join(sorted(armed)), reason.split()[0])).encode()).hexdigest()[:16]
        if self.log.has_signal(sid):
            return [{"action": "duplicate", "id": sid}]
        price = last[4] if (last is not None and fresh) else None
        sig = {"type": "CLOSE", "bar_ts": hit_ts if hit_ts is not None else (last[0] if last is not None else int(now)), "ref_price": price, "sl": None, "tp": None}
        unconf = self._unconfirmed(now, mode)
        return [self._deliver(sid, sig, format_close(sig, buys[0].get("strategy_id", self.name), reason, self.tier_line(), hit_ts, unconf),
                              buys[0].get("strategy_id", self.name), {"reason": reason}, now, mode, snd)]

    # ---- BUY gates
    def _regime_ready(self):
        """(ok, text). With daily seeding the history needed is 230 daily closes; without it, 230 days of post-holdout bars."""
        if self.daily is not None:
            n = len(self.daily.rows)
            return n >= C.REGIME_WARMUP_DAYS, "regime warm-up: %d of %d daily closes available (fail closed)" % (n, C.REGIME_WARMUP_DAYS)
        d = self.warmup_days()
        return d >= C.REGIME_WARMUP_DAYS, "regime warm-up: %.0f of %d post-holdout days available (fail closed)" % (d, C.REGIME_WARMUP_DAYS)

    def _buy(self, sid, sig, strategy_id, now):
        gap = self.bars.latest_gap(C.GAP_CHECK_DAYS)
        if gap:
            return self._suppress(sig, "gap in the 1-minute bars (%s to %s): data not trustworthy, fail closed" % (_fmt_ts(gap[0]), _fmt_ts(gap[1])))
        if self.gated:
            ok, why = self._regime_ready()
            if not ok:
                return self._suppress(sig, why)
        if not in_session(now):
            return self._suppress(sig, "outside the 08:00-17:00 UTC window")
        kind, why = self.calendar.status(now)
        if kind == "uncovered":
            return self._suppress(sig, "%s (fail closed; extend config/macro_blackouts.csv)" % why)
        if kind == "blocked":
            return self._suppress(sig, "macro blackout: %s" % why)
        if self.log.circuit_breaker_active(now, self.mode):
            return self._suppress(sig, "daily GBP %.0f circuit breaker is active (recorded outcomes only)" % C.DAILY_LOSS_BREAKER_GBP)
        stop = sig["sl"]
        if stop is None and self.stop_pct:
            stop = sig["ref_price"] * (1.0 - self.stop_pct)
        if stop is None:
            return self._suppress(sig, "no hard stop defined for this strategy (pass --stop-pct)")
        opens = self.log.armed_buys(self.key, self.mode, now)          # FAIL CLOSED: unanswered (unconfirmed) alerts count toward tranche, campaign risk and margin
        if len(opens) >= len(C.TRANCHE_RISK_GBP):
            return self._suppress(sig, "all four tranches already open (counting unanswered alerts: record accept or ignore)")
        ev = {e["id"]: e for e in self.log.events() if e.get("event") == "signal"}
        used = sum(ev[i].get("risk_gbp", 0.0) for i in opens if i in ev)
        margin_used = sum(ev[i].get("margin_gbp", 0.0) for i in opens if i in ev)
        tranche = len(opens)
        budget = C.TRANCHE_RISK_GBP[tranche]
        risk = budget if self.risk_gbp is None else min(float(self.risk_gbp), budget)          # never above the tranche budget
        try:
            size = size_alert(sig["ref_price"], stop, risk, self.gbp_per_usd, C.FLOAT_CAP_GBP - margin_used, used)
        except SizingRefused as e:
            return self._suppress(sig, "sizing refused: %s" % e)
        earlier = self._unconfirmed(now)
        text = format_buy(sig, size, stop, tranche, used, now, strategy_id, self.gbp_per_usd, self.tier_line(), alert_id=sid, flat_hour=self.flat_hour,
                          macro_line=self.calendar.describe(), earlier=earlier, added_stop=sig["sl"] is None)
        return self._deliver(sid, sig, text, strategy_id, {"stop": stop, "tp": sig["tp"], "lots": size["lots"], "risk_gbp": size["risk_gbp"],
                                                           "margin_gbp": size["margin_gbp"], "tranche": tranche + 1}, now)

    RETRY_DELAYS = (60, 120, 300)          # after the 1st, 2nd and 3rd failure; then every 15 minutes, with no cap on the number of tries

    def _deliver(self, sid, sig, text, strategy_id, extra, now, mode=None, snd=None):
        """BUY: the armed record is written BEFORE the send (marked unsent) and confirmed after (sent_ok), so a BUY that was sent is always armed. Only a failure where NOTHING
        could have gone out (LiveBlocked, a refusal before the request was written, a 4xx from Telegram) voids it. An AMBIGUOUS failure (timeout, read error or 5xx after the
        request was written) leaves it ARMED: a spare CLOSE is harmless, a missed one is not. A phantom BUY can appear in 'EARLIER alerts' until the owner records an ignore.
        CLOSE: nothing is logged until the send succeeded, and a failed or blocked CLOSE is RETRIED with backoff (1, 2, 5 minutes, then every 15), derived from the log so a
        restart does not reset it."""
        mode, snd = mode or self.mode, snd or self.sender
        ev = {"event": "signal", "id": sid, "strategy": self.key, "strategy_id": strategy_id, "type": sig["type"], "bar_ts": sig["bar_ts"],
              "ref_price": sig["ref_price"], "mode": mode, "sent_ts": int(now), "evidence_tier": self.tier}
        ev.update(extra)
        if sig["type"] == "BUY":
            ev["unsent"] = True
            self.log.append(ev)
            try:
                snd.send(text)
            except AmbiguousSendError as e:
                self.log.append({"event": "send_ambiguous", "id": sid, "strategy": self.key, "mode": mode, "reason": str(e)[:200]})
                return {"action": "send_ambiguous", "id": sid, "reason": "the BUY may have been delivered; it stays armed (record ignore if you never received it)"}
            except SenderError as e:
                self.log.append({"event": "send_failed", "id": sid, "strategy": self.key, "mode": mode, "reason": str(e)[:200], "terminal": True, "blocked": isinstance(e, LiveBlocked)})
                return {"action": "send_failed", "id": sid, "reason": str(e)[:120]}
            self.log.append({"event": "sent_ok", "id": sid, "strategy": self.key, "mode": mode})
            return {"action": "alert", "id": sid, "type": sig["type"], "text": text}
        n, next_ts = self.log.retry_state(self.key, mode, "close")         # one backoff per (strategy, mode): a new reason or a strategy-exit CLOSE cannot bypass it
        if next_ts is not None and now < next_ts:
            return {"action": "retrying", "id": sid}
        try:
            snd.send(self._repeat(text, n, "CLOSE"))
        except SenderError as e:
            n += 1
            delay = self.RETRY_DELAYS[n - 1] if n <= len(self.RETRY_DELAYS) else 900
            self.log.append({"event": "send_failed", "id": sid, "channel": "close", "strategy": self.key, "mode": mode, "reason": str(e)[:200], "blocked": isinstance(e, LiveBlocked),
                             "attempt": n, "next_ts": int(now) + delay})
            return {"action": "send_failed", "id": sid, "reason": "%s (attempt %d, next try in %d s)" % (str(e)[:100], n, delay)}
        self.log.append(ev)
        return {"action": "alert", "id": sid, "type": sig["type"], "text": text}
