"""v1a: baseline "dumb dip-buyer" (price only, long only). Pre-registered in docs/phase3/preregistration.md section A.

Every assumption below that the owner has not confirmed is marked ASSUMPTION. The strategy sees only HistoryView / Context.
"""
from collections import deque

from . import intraday as intramod
from .series import ClosedBars
from . import sr as srmod

WINDOW_SECONDS = 14 * 60          # the 15 most recent one-minute bars by open time: [last_ts - 14 min, last_ts]
TIME_STOP_SECONDS = 24 * 3600     # ASSUMPTION: give-up rule unknown
COOLDOWN_SECONDS = 60 * 60        # ASSUMPTION: cooldown after a stop-out
LADDER_LEGS = 3                   # ASSUMPTION: up to 2 adds
LADDER_STEP = 0.01                # ASSUMPTION: add on a further 1% drop from the prior leg


class DipBuyer:
    """drop: trigger threshold (0.01 / 0.02). exit_kind: 'sr1h' | 'sr15' | 'fix1' | 'fix2'. stop: 0.02 / 0.03.
    session: 'all' | '0817' (entries only). ladder: ASSUMPTION variant, up to 3 equal-notional legs."""

    def __init__(self, drop, exit_kind, stop, session="all", ladder=False, intraday=False):
        if exit_kind not in ("sr1h", "sr15", "fix1", "fix2"):
            raise ValueError("bad exit_kind")
        if session not in ("all", "0817"):
            raise ValueError("bad session")
        self.drop, self.exit_kind, self.stop, self.session, self.ladder = drop, exit_kind, stop, session, ladder
        self.intraday = intraday      # v2: no entries late/Friday/weekend, flat at 20:00 UTC (preregistration_v2.md C7)
        self._win = deque()
        self._prev_cond = False
        self._in_trade = False
        self._closing = False
        self._cool_until = 0
        self._t_entry = 0
        self._sl = self._tp = None
        self._legs = 0
        self._leg_notional = 0.0
        self._bal_submit = None
        self._sr = ClosedBars(60 if exit_kind == "sr1h" else 15, srmod.SR_WINDOW) if exit_kind.startswith("sr") else None
        self.stats = {"signals": 0, "entries": 0, "skip_cooldown": 0, "skip_session": 0, "skip_no_sr": 0,
                      "skip_rejected": 0, "stops": 0, "adds": 0, "skip_intraday": 0, "flats": 0}

    # ------------------------------------------------------------------ helpers
    def _take_profit(self, ref):
        if self.exit_kind == "fix1":
            return ref * 1.01
        if self.exit_kind == "fix2":
            return ref * 1.02
        return srmod.nearest_resistance(srmod.channels_from_bars(self._sr.bars), ref)

    # ------------------------------------------------------------------ event loop
    def on_bar(self, view, ctx):
        ts = view.last_ts
        close = view.close(0)
        win = self._win
        win.append((ts, view.high(0)))
        lo_t = ts - WINDOW_SECONDS
        while win[0][0] < lo_t:
            win.popleft()
        if self._sr is not None:
            self._sr.update(view)
        h15 = max(h for _, h in win)
        cond = (h15 - close) >= self.drop * h15
        edge = cond and not self._prev_cond
        self._prev_cond = cond
        if not self._in_trade and not edge:
            return
        if self._in_trade:
            pos = ctx.positions()
            pend = ctx.pending_orders()
            if not pos and not pend:
                self._in_trade = False
                # A stop needs the position to have existed: an entry the engine rejected at fill (margin) leaves the
                # balance exactly as it was at submission, so it is not a stop-out and starts no cooldown.
                rejected_at_fill = ctx.balance == self._bal_submit
                if rejected_at_fill:
                    self.stats["skip_rejected"] += 1
                    self.stats["entries"] -= 1                    # submitted but never filled: not an entry
                elif not self._closing and view.low(0) <= self._sl:     # SL wins ties in the engine
                    self._cool_until = ctx.now + COOLDOWN_SECONDS
                    self.stats["stops"] += 1
                self._closing = False
            else:
                if pos and not pend and not self._closing:
                    if self.intraday and intramod.must_flatten(ctx.now, self._t_entry // 86400):
                        ctx.close()
                        self._closing = True
                        self.stats["flats"] += 1
                    elif ctx.now >= self._t_entry + TIME_STOP_SECONDS:
                        ctx.close()
                        self._closing = True
                    elif self.ladder and self._legs < LADDER_LEGS:
                        self._maybe_add(ctx, close, pos)
                return
        if edge:
            self._signal(view, ctx, close)

    def _maybe_add(self, ctx, close, pos):
        prior = max(pos, key=lambda p: p.id).entry_price
        if close <= prior * (1.0 - LADDER_STEP) and self._sl < close < self._tp:
            oid = ctx.market("buy", self._leg_notional / close, sl=self._sl, tp=self._tp)
            if oid is not None:
                self._legs += 1
                self.stats["adds"] += 1

    def _signal(self, view, ctx, close):
        st = self.stats
        st["signals"] += 1
        if ctx.now < self._cool_until:
            st["skip_cooldown"] += 1
            return
        if self.session == "0817" and not (8 <= (ctx.now // 3600) % 24 < 17):
            st["skip_session"] += 1
            return
        if self.intraday and not intramod.entry_allowed(ctx.now):
            st["skip_intraday"] += 1
            return
        eq = ctx.equity
        if eq <= 0:
            return
        sl = close * (1.0 - self.stop)
        tp = self._take_profit(close)
        if tp is None:
            st["skip_no_sr"] += 1
            return
        notional = eq / LADDER_LEGS if self.ladder else eq
        oid = ctx.market("buy", notional / close, sl=sl, tp=tp)
        if oid is None:
            st["skip_rejected"] += 1
            return
        st["entries"] += 1
        self._in_trade, self._closing = True, False
        self._t_entry = ctx.now
        self._sl, self._tp = sl, tp
        self._bal_submit = ctx.balance
        self._legs = 1
        self._leg_notional = notional
