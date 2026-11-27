"""Regime/session/macro gate wrapper and a new intraday-momentum strategy (work order 2, search families).

`Gated` wraps ANY existing strategy without editing it: the inner strategy still sees every bar and keeps its own state, but its BUY orders
are refused (the order call returns None, exactly like a margin rejection) while the gate is closed. Sells and closes always pass. A hard cap closes
anything open longer than `max_hold_h` hours (default 24: nothing is ever held more than one day). The gate looks only at completed daily closes
(regimes.RegimeTracker), the time of the next fill and fixed calendar rules. Nothing here touches src/risk or the engine.
"""
from collections import deque

from src.strategies.benchmarks import HOUR, ClosedBars, _HourlyLong, _idle

from .dan_strat2 import in_session, macro_blackout
from .regimes import RULES, RegimeTracker


class _Proxy:
    """Context look-alike: same read surface, buy submissions filtered by the gate."""

    def __init__(self, ctx, allowed):
        self._c, self._ok = ctx, allowed

    now = property(lambda s: s._c.now)
    balance = property(lambda s: s._c.balance)
    equity = property(lambda s: s._c.equity)

    def positions(self):
        return self._c.positions()

    def pending_orders(self):
        return self._c.pending_orders()

    def _gate(self, side):
        return not (side == "buy" and not self._ok)

    def market(self, side, qty, sl=None, tp=None, tag=None):
        return self._c.market(side, qty, sl=sl, tp=tp, tag=tag) if self._gate(side) else None

    def limit(self, side, qty, price, sl=None, tp=None, expire_bars=None, tag=None):
        return self._c.limit(side, qty, price, sl=sl, tp=tp, expire_bars=expire_bars, tag=tag) if self._gate(side) else None

    def stop(self, side, qty, price, sl=None, tp=None, expire_bars=None, tag=None):
        return self._c.stop(side, qty, price, sl=sl, tp=tp, expire_bars=expire_bars, tag=tag) if self._gate(side) else None

    def close(self, position_id=None):
        return self._c.close(position_id)

    def cancel(self, order_id):
        return self._c.cancel(order_id)


class Gated:
    def __init__(self, inner, regime="none", session="off", macro=True, max_hold_h=24):
        if regime not in RULES or session not in ("on", "off"):
            raise ValueError("bad Gated parameters")
        self.inner, self.regime, self.session, self.macro = inner, regime, session, bool(macro)
        self.max_hold_s = int(max_hold_h * 3600)
        self._rt, self._day, self._last = RegimeTracker(), None, None
        self._open_since = None
        self.gate_stats = {"bars_gate_closed": 0, "bars_gate_open": 0, "hold_cap_closes": 0}

    @property
    def stats(self):
        s = dict(getattr(self.inner, "stats", None) or {})
        s.update(self.gate_stats)
        return s

    @property
    def campaigns(self):
        return getattr(self.inner, "campaigns", None)

    def _allowed(self, now):
        if not self._rt.ok(self.regime):
            return False
        if self.session == "on" and not in_session(now):
            return False
        if self.macro and macro_blackout(now):
            return False
        return True

    def on_bar(self, view, ctx):
        ts, close = view.last_ts, view.close(0)
        day = ts // 86400
        if self._day is None:
            self._day = day
        elif day != self._day:
            self._rt.push(self._last)
            self._day = day
        self._last = close
        ok = self._allowed(ctx.now)
        self.gate_stats["bars_gate_open" if ok else "bars_gate_closed"] += 1
        pos = ctx.positions()
        if pos:
            if self._open_since is None:
                self._open_since = ctx.now
            elif ctx.now - self._open_since >= self.max_hold_s:
                ctx.close()
                self.gate_stats["hold_cap_closes"] += 1
        else:
            self._open_since = None
        self.inner.on_bar(view, _Proxy(ctx, ok))


class IntradayMomentum(_HourlyLong):
    """Buy after an L-hour return of at least +thr (hourly closes), hold exactly H hours. The mirror image of ShortReversal."""

    def __init__(self, lookback_hours, hold_hours, threshold):
        super().__init__(hold_hours)
        self.L, self.thr = lookback_hours, threshold
        self._h = ClosedBars(HOUR, lookback_hours + 2)

    def on_bar(self, view, ctx):
        if not self._h.update(view):
            return
        cl = self._h.closes()
        pos, pend = _idle(ctx)
        if pend:
            return
        if pos:
            if self._timed_out(ctx):
                ctx.close()
        elif len(cl) >= self.L + 1 and cl[-1] / cl[-1 - self.L] - 1.0 >= self.thr:
            self._enter(ctx, cl[-1])
