"""Append-only forward log of alerts, the owner's decisions and outcomes (JSONL). Hash-chained (prev_hash per line) so an edit or deletion in the middle is
detectable by verify(); it is NOT anchored, so deleting the tail is not detectable. Appends take an exclusive flock and fsync.

Events: signal (id, type, strategy, mode, sent_ts, prices, size), decision (id, accept|ignore), outcome (id, pnl_gbp), skim, suppressed, send_failed.
Accounting is per MODE ("dry-run" or "sent"): dry-run alerts never count against live tranche, risk, margin, breaker or skim state.
An unanswered BUY stays ARMED and keeps counting in the tranche, risk and margin budget (fail closed, D39): it arms the CLOSE paths and can
still be accepted later (record --decision accept) until a CLOSE alert was sent for it or ALERT_RECORD_HOURS passed. Only an explicit ignore, an outcome or a CLOSE alert removes it (a lapsed alert stays armed so the 24 h limit can fire).
LIMITATION: the daily circuit breaker only knows outcomes that are RECORDED here; an unrecorded loss does not trip it.
"""
import fcntl
import hashlib
import json
import os
import time

from . import constants as C

GENESIS = "0" * 64


class LogError(Exception):
    """A record was refused; the message is plain text."""


def _canon(ev):
    return json.dumps(ev, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


class ForwardLog:
    def __init__(self, path):
        self.path = path

    # ---- reading
    def events(self):
        out = []
        try:
            with open(self.path) as fh:
                for line in fh:
                    line = line.strip()
                    if line:
                        try:
                            out.append(json.loads(line))
                        except ValueError:
                            continue                      # a torn last line is skipped, never repaired in place
        except OSError:
            pass
        return out

    def verify(self):
        """(ok, message) for the hash chain over the valid lines."""
        prev = GENESIS
        for i, e in enumerate(self.events()):
            body = {k: v for k, v in e.items() if k != "hash"}
            if e.get("prev_hash") != prev:
                return False, "chain break at event %d" % i
            if hashlib.sha256(_canon(body).encode()).hexdigest() != e.get("hash"):
                return False, "hash mismatch at event %d" % i
            prev = e["hash"]
        return True, "ok"

    # ---- writing
    def append(self, ev):
        ev = dict(ev)
        ev.setdefault("utc", time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()))
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        fd = os.open(self.path, os.O_RDWR | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            prev = GENESIS
            last = self.events()
            if last:
                prev = last[-1].get("hash", GENESIS)
            ev["prev_hash"] = prev
            ev["hash"] = hashlib.sha256(_canon({k: v for k, v in ev.items() if k != "hash"}).encode()).hexdigest()
            size = os.fstat(fd).st_size
            prefix = b""
            if size:
                os.lseek(fd, size - 1, os.SEEK_SET)
                if os.read(fd, 1) != b"\n":
                    prefix = b"\n"                      # a torn last line: start a fresh line, never glue onto it
            os.write(fd, prefix + (_canon(ev) + "\n").encode("ascii"))
            os.fsync(fd)
        finally:
            try:
                fcntl.flock(fd, fcntl.LOCK_UN)
            finally:
                os.close(fd)
        return ev

    # ---- state
    def _signals(self):
        return {e["id"]: e for e in self.events() if e.get("event") == "signal"}

    def has_signal(self, sig_id):
        """True if the alert was logged (a BUY is logged BEFORE it is sent, marked unsent, so a crash between send and confirmation cannot lead to a second copy) OR a legacy
        'pending' line exists for it that did not end in a logged send failure. A BUY whose send failed terminally is never re-sent; a CLOSE failure is retried with backoff."""
        evs = self.events()
        done = {e["id"] for e in evs if e.get("event") == "signal"}
        failed = {e["id"] for e in evs if e.get("event") == "send_failed" and not e.get("blocked")}
        pending = {e["id"] for e in evs if e.get("event") == "pending"}
        return sig_id in done or sig_id in (pending - failed)

    def decided(self, sig_id):
        d = [e["decision"] for e in self.events() if e.get("event") == "decision" and e.get("id") == sig_id]
        return d[-1] if d else None

    def has_outcome(self, sig_id):
        return any(e.get("event") == "outcome" and e.get("id") == sig_id for e in self.events())

    def expired(self, sig, now):
        """The ENTRY price of the alert is no longer valid (ALERT_VALID_MINUTES after it was sent)."""
        return now > sig.get("sent_ts", 0) + C.ALERT_VALID_MINUTES * 60

    def record_window_open(self, sig, now):
        return now <= sig.get("sent_ts", 0) + C.ALERT_RECORD_HOURS * 3600

    def buy_state(self, sig, now):
        """pending | accepted | ignored | closed | unconfirmed | lapsed for a BUY signal event.
        pending: inside the entry-validity window, no decision yet (counts against the tranche and risk budget).
        unconfirmed: the entry window passed with no decision. It no longer counts against the budget, but it STILL arms the CLOSE paths and can still be accepted
        (from a desk, later) until a CLOSE alert was sent for it or ALERT_RECORD_HOURS passed. lapsed: that record window passed too."""
        if self.has_outcome(sig["id"]):
            return "closed"
        d = self.decided(sig["id"])
        if d == "accept":
            return "accepted"
        if d == "ignore":
            return "ignored"
        if not self.expired(sig, now):
            return "pending"
        return "unconfirmed" if self.record_window_open(sig, now) else "lapsed"

    def retry_state(self, strategy, mode, channel="close"):
        """(failed attempts so far, next allowed try time) for the CLOSE channel (every CLOSE reason and strategy-exit of this strategy and mode) or the NOTICE channel (DATA STALE
        and ALERTS BACK), derived from the log so a restart keeps it and a changed reason cannot bypass it. A successful CLOSE (or notice) resets it."""
        n, nxt = 0, None
        for e in self.events():
            if e.get("strategy") != strategy or e.get("mode") != mode:
                continue
            ev = e.get("event")
            if ev == "send_failed" and e.get("attempt") and e.get("channel", "close") == channel:
                n, nxt = e["attempt"], e.get("next_ts")
            elif channel == "close" and ev == "signal" and e.get("type") == "CLOSE":
                n, nxt = 0, None
            elif channel == "notice" and ev in ("data_stale", "data_back"):
                n, nxt = 0, None
        return n, nxt

    def briefing_retry(self, date_str, mode):
        """(failed attempts today, next allowed try time) for the daily briefing, from the log, so a restart cannot repeat a briefing that was delivered but reported as failed."""
        n, nxt = 0, None
        for e in self.events():
            if e.get("event") == "briefing_attempt" and e.get("date") == date_str and e.get("mode") == mode:
                n, nxt = e.get("n", 0), e.get("next_ts")
        return n, nxt

    def delivery_state(self, sig_id, evs=None):
        """'confirmed' (sent_ok logged), 'void' (send failed terminally: nothing delivered, not armed), 'ambiguous' (may have been delivered: ARMED) or 'unconfirmed' (armed, the
        process may have died before confirming). Used for displays; the unsent flag on the signal row itself is NOT a state once sent_ok exists."""
        evs = self.events() if evs is None else evs
        for e in evs:
            if e.get("id") == sig_id and e.get("event") == "sent_ok":
                return "confirmed"
        if sig_id in self.voided_ids(evs):
            return "void"
        if any(e.get("id") == sig_id and e.get("event") == "send_ambiguous" for e in evs):
            return "ambiguous"
        return "unconfirmed"

    def voided_ids(self, evs=None):
        """BUY alerts whose send FAILED (send_failed) and that were never confirmed sent (no sent_ok). A BUY is written to the log BEFORE it is sent, marked unsent, so a
        process that dies between the send and the confirmation leaves an armed record (fail towards arming: a spare CLOSE is harmless). Only a logged failure voids it."""
        evs = self.events() if evs is None else evs
        failed = {e.get("id") for e in evs if e.get("event") == "send_failed" and e.get("terminal")}
        ok = {e.get("id") for e in evs if e.get("event") == "sent_ok"}
        return failed - ok

    def _buys_after_last_close(self, strategy, mode):
        opens = []
        evs = self.events()
        void = self.voided_ids(evs)
        for e in evs:
            if e.get("event") != "signal" or e.get("strategy") != strategy or (mode is not None and e.get("mode") != mode):
                continue
            if e["type"] == "CLOSE":
                opens = []
            elif e["type"] == "BUY" and e.get("id") not in void:
                opens.append(e)
        return opens

    def open_buys(self, strategy, mode=None, now=None):
        """Signal ids of BUY alerts (this strategy, this mode) that count against the tranche and risk budget: pending or accepted, not closed, after the last CLOSE alert."""
        now = time.time() if now is None else now
        return [s["id"] for s in self._buys_after_last_close(strategy, mode) if self.buy_state(s, now) in ("pending", "accepted")]

    def armed_buys(self, strategy, mode=None, now=None):
        """Signal ids whose CLOSE paths are armed: everything after the last CLOSE alert that was not explicitly ignored or closed by an outcome (pending, accepted, unconfirmed AND lapsed:
        an alert stays armed until a CLOSE for it was actually sent, so the 24 h time limit can fire for it)."""
        now = time.time() if now is None else now
        return [s["id"] for s in self._buys_after_last_close(strategy, mode) if self.buy_state(s, now) in ("pending", "accepted", "unconfirmed", "lapsed")]

    def superseded_by_close(self, sig):
        """Time (sent_ts) of a later CLOSE alert of the same strategy and mode, or None."""
        seen = False
        for e in self.events():
            if e.get("event") == "signal" and e.get("id") == sig["id"]:
                seen = True
            elif seen and e.get("event") == "signal" and e.get("type") == "CLOSE" and e.get("strategy") == sig.get("strategy") and e.get("mode") == sig.get("mode"):
                return e.get("sent_ts", 0)
        return None

    # ---- data outages (per strategy and mode; survives restarts)
    def outage_open(self, strategy, mode):
        state = False
        for e in self.events():
            if e.get("strategy") == strategy and e.get("mode") == mode:
                if e.get("event") == "data_stale":
                    state = True
                elif e.get("event") == "data_back":
                    state = False
        return state

    # ---- suppression dedupe, briefings and the owner's own daily calls
    def has_suppressed(self, strategy, mode, typ, bar_ts):
        return any(e.get("event") == "suppressed" and e.get("strategy") == strategy and e.get("mode") == mode and e.get("type") == typ
                   and e.get("bar_ts") == bar_ts for e in self.events())

    def briefing_done(self, date_str, mode):
        return any(e.get("event") == "briefing" and e.get("date") == date_str and e.get("mode") == mode for e in self.events())

    def record_call(self, view, price, price_ts, now=None, note=""):
        """the owner's 'bullish today' call, one per UTC date and never editable (so the forward test cannot be adjusted with hindsight)."""
        now = time.time() if now is None else now
        if view not in ("bullish", "not-bullish"):
            raise LogError("the call must be bullish or not-bullish")
        if not isinstance(price, (int, float)) or isinstance(price, bool) or not price > 0 or price != price:
            raise LogError("no valid current price is available to record the call against")
        date = time.strftime("%Y-%m-%d", time.gmtime(now))
        if any(e.get("event") == "owner_call" and e.get("date") == date for e in self.events()):
            raise LogError("you already recorded a call for %s; calls cannot be changed" % date)
        return self.append({"event": "owner_call", "id": "call-" + date, "date": date, "view": view, "price": float(price), "price_ts": int(price_ts),
                            "note": str(note)[:200], "evidence": "INFORMATION"})

    def calls(self):
        return [e for e in self.events() if e.get("event") == "owner_call"]

    def record_decision(self, sig_id, decision, now=None):
        now = time.time() if now is None else now
        sig = self._signals().get(sig_id)
        if decision not in ("accept", "ignore"):
            raise LogError("decision must be accept or ignore")
        if sig is None or sig["type"] != "BUY":
            raise LogError("unknown alert id (decisions apply to BUY alerts)")
        if sig_id in self.voided_ids():
            raise LogError("that alert was never delivered (its send failed), so there is nothing to accept or ignore")
        if self.has_outcome(sig_id):
            raise LogError("an outcome is already recorded for this alert")
        if self.decided(sig_id) is not None:
            raise LogError("a decision is already recorded for this alert")
        closed_at = self.superseded_by_close(sig)
        if closed_at is not None:
            raise LogError("a CLOSE alert was already sent for this alert at %s UTC; if you entered, close the position now (it can no longer be accepted)" % time.strftime("%H:%M", time.gmtime(closed_at)))
        if not self.record_window_open(sig, now):
            raise LogError("this alert is more than %d hours old and counts as lapsed (not accepted)" % C.ALERT_RECORD_HOURS)
        return self.append({"event": "decision", "id": sig_id, "decision": decision})

    def record_outcome(self, sig_id, pnl_gbp, now=None):
        sig = self._signals().get(sig_id)
        if sig is None or sig["type"] != "BUY":
            raise LogError("unknown alert id (outcomes apply to BUY alerts)")
        if self.decided(sig_id) != "accept":
            raise LogError("record an accept decision before an outcome")
        if self.has_outcome(sig_id):
            raise LogError("an outcome is already recorded for this alert")
        if not isinstance(pnl_gbp, (int, float)) or isinstance(pnl_gbp, bool) or pnl_gbp != pnl_gbp or abs(pnl_gbp) > 1e7:
            raise LogError("pnl must be a finite number")
        return self.append({"event": "outcome", "id": sig_id, "pnl_gbp": float(pnl_gbp)})

    def _outcomes(self, mode):
        sigs = self._signals()
        for e in self.events():
            if e.get("event") == "outcome" and e.get("id") in sigs and (mode is None or sigs[e["id"]].get("mode") == mode):
                yield e

    def realized_by_day(self, mode=None):
        days = {}
        for e in self._outcomes(mode):
            days[e["utc"][:10]] = days.get(e["utc"][:10], 0.0) + float(e["pnl_gbp"])
        return days

    def circuit_breaker_active(self, now, mode=None):
        """True if the realized net loss of the current UTC day reached the limit, or the previous day's did and it is before 08:00 UTC.
        Only RECORDED outcomes count."""
        days = self.realized_by_day(mode)
        today = time.strftime("%Y-%m-%d", time.gmtime(now))
        yday = time.strftime("%Y-%m-%d", time.gmtime(now - 86400))
        if days.get(today, 0.0) <= -C.DAILY_LOSS_BREAKER_GBP:
            return True
        return days.get(yday, 0.0) <= -C.DAILY_LOSS_BREAKER_GBP and (now % 86400) < C.WINDOW_START_H * 3600

    def skim_due(self, mode=None):
        since = 0.0
        sigs = self._signals()
        for e in self.events():
            if e.get("event") == "outcome" and e.get("id") in sigs and (mode is None or sigs[e["id"]].get("mode") == mode):
                since += float(e["pnl_gbp"])
            elif e.get("event") == "skim" and (mode is None or e.get("mode") == mode):
                since = 0.0
        return since if since >= C.SKIM_GBP else 0.0
