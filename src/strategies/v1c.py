"""v1c: multi-timeframe SR hierarchy, long only, intraday. Pre-registered in docs/phase3/preregistration_v2.md section C, amended by preregistration_v2_1.md (anchor, tier-3 abandon).

Every assumption the owner has not confirmed is marked ASSUMPTION. The strategy sees only HistoryView / Context. Position state is
read from ctx (the engine); the strategy keeps only campaign bookkeeping.
"""
from collections import deque

from . import intraday
from .mtf import TIER_SECONDS, TierState, best_support, reachable
from . import sr as srmod

WINDOW_SECONDS = 14 * 60
COOLDOWN_SECONDS = 60 * 60       # ASSUMPTION
UNIT = 0.25                      # ASSUMPTION N4: unit notional as a share of campaign-start equity
MULT = {1: 1, 2: 2, 3: 4}        # ASSUMPTION N4: size multiplier by tier
CONTROL_FRAC = 0.5               # no-scaling control: fixed notional share of E0
LEVERAGE_CAP = 2.0               # notional / current equity
MAX_ADDS = 3
ADD_STEP = 0.002                 # ASSUMPTION: an add needs a close 0.2% below the latest leg
ADD_DEEPER = 0.001               # ASSUMPTION: a deeper channel's bottom must be 0.1% below
COOLDOWN_REASONS = ("loss_limit", "abandon", "no_support")


class SrHierarchy:
    """entry 'E1' (needs drop in {0.01, 0.02}) or 'E2'; prox X; buffer b; reach D; loss_limit L; tp_rule 'any'|'ge_tier';
    scaling False = the no-scaling control; flat_hour 20 (19 sensitivity)."""

    def __init__(self, entry, drop, prox, buffer, reach, loss_limit, tp_rule="any", scaling=True, flat_hour=20, tiers=None):
        if entry not in ("E1", "E2") or tp_rule not in ("any", "ge_tier") or (entry == "E1") != (drop is not None):
            raise ValueError("bad v1c parameters")
        self.entry, self.drop, self.prox, self.buffer, self.reach = entry, drop, prox, buffer, reach
        self.loss_limit, self.tp_rule, self.scaling, self.flat_hour = loss_limit, tp_rule, scaling, flat_hour
        self.tiers = tiers if tiers is not None else TierState()
        self._win = deque()
        self._prev_cond = False
        self._cool_until = 0
        self._in = False
        self.campaigns = []          # [open_ts, close_ts, legs, peak_leverage, mae_frac, pnl_frac, reason, entry_tier]
        self.stats = {"signals": 0, "entries": 0, "skip_cooldown": 0, "skip_time": 0, "skip_no_tp": 0, "skip_rejected": 0,
                      "skip_cap": 0, "adds": 0, "weeks_dropped": 0, "first_avail_1h": None, "first_avail_1d": None,
                      "first_avail_1w": None, "exit_tp": 0, "exit_flat": 0, "exit_loss_limit": 0, "exit_abandon": 0,
                      "exit_no_support": 0}

    # ------------------------------------------------------------------ helpers
    def _take_profit(self, ref, tier):
        pool = []
        for t in (1, 2, 3):
            if self.tp_rule == "any" or t >= tier:
                pool.extend(self.tiers.channels[t] or ())
        return srmod.nearest_resistance(pool, ref)

    def _start(self, ctx, sup, tp, notional, close, ts_now):
        oid = ctx.market("buy", notional / close, tp=tp)
        if oid is None:
            self.stats["skip_rejected"] += 1
            return
        self.stats["entries"] += 1
        self._in, self._closing, self._filled = True, False, False
        self._e0, self._tp, self._reason = ctx.equity, tp, "tp"
        self._open_ts, self._bal0 = ts_now, ctx.balance
        self._entry_day = ts_now // 86400
        self._adds, self._peak, self._mae, self._tier0 = 0, 0.0, 0.0, sup[0]
        self._leg_tier, self._leg_bottom = sup[0], sup[2]     # the latest leg's own channel: the v2 add rule compares with it
        self._set_ref(self._anchor(close, sup), ts_now)

    def _set_ref(self, anchor, now):
        self._ref_tier, self._ref_bottom, self._ref_now = anchor[0], anchor[2], now

    def _anchor(self, close, own):
        """v2.1 change 1: the highest-tier support channel (ties: strength, then lowest bottom) with tier >= the entry-leg tier,
        bottom < close and top >= close x (1 - D); else the leg's own channel `own`."""
        best, floor = None, close * (1.0 - self.reach)
        for t in (1, 2, 3):
            if t < self._tier0:
                continue
            for top, bot, st in self.tiers.channels[t] or ():
                if bot < close and top >= floor and (best is None or (t, st, -bot) > (best[0], best[3], -best[2])):
                    best = (t, top, bot, st)
        return best if best is not None else own

    def _leg_notional(self, tier):
        return UNIT * MULT[tier] * self._e0 if self.scaling else CONTROL_FRAC * self._e0

    # ------------------------------------------------------------------ event loop
    def on_bar(self, view, ctx):
        ts = view.last_ts
        close = view.close(0)
        self.tiers.update(view)
        st = self.stats
        fa = self.tiers.first_avail
        st["first_avail_1h"], st["first_avail_1d"], st["first_avail_1w"] = fa[1], fa[2], fa[3]
        st["weeks_dropped"] = getattr(self.tiers, "weeks_dropped", 0)
        cond = None
        if self.entry == "E1":
            win = self._win
            win.append((ts, view.high(0)))
            lo_t = ts - WINDOW_SECONDS
            while win[0][0] < lo_t:
                win.popleft()
            h15 = max(h for _, h in win)
            drop_ok = (h15 - close) >= self.drop * h15
            sup = best_support(close, self.tiers.channels, self.prox) if drop_ok else None
            cond = sup is not None
        else:
            sup = best_support(close, self.tiers.channels, self.prox)
            cond = sup is not None
        edge = cond and not self._prev_cond
        self._prev_cond = cond
        if self._in:
            pos, pend = ctx.positions(), ctx.pending_orders()
            if not pos and not pend:
                self._finish(ctx)
            else:
                if pos:
                    self._filled = True
                if pos and not pend:
                    self._manage(view, ctx, pos, close)
                return
        if edge:
            self._signal(ctx, sup, close)

    def _finish(self, ctx):
        self._in = False
        if not self._filled and ctx.balance == self._bal0:   # never became a position (margin rejection). A take-profit that
            # filled inside the entry bar changes the balance and is a normal campaign.
            self.stats["skip_rejected"] += 1
            self.stats["entries"] -= 1
            return
        reason = self._reason
        self.stats["exit_" + reason] += 1
        if reason in COOLDOWN_REASONS:
            self._cool_until = ctx.now + COOLDOWN_SECONDS
        self.campaigns.append([self._open_ts, ctx.now, 1 + self._adds, self._peak, self._mae,
                               (ctx.balance - self._bal0) / self._e0, reason, self._tier0])

    def _signal(self, ctx, sup, close):
        st = self.stats
        st["signals"] += 1
        if ctx.now < self._cool_until:
            st["skip_cooldown"] += 1
            return
        if not intraday.entry_allowed(ctx.now):
            st["skip_time"] += 1
            return
        if ctx.equity <= 0:
            return
        tp = self._take_profit(close, sup[0])
        if tp is None:
            st["skip_no_tp"] += 1
            return
        e0 = ctx.equity
        notional = (UNIT * MULT[sup[0]] if self.scaling else CONTROL_FRAC) * e0
        self._start(ctx, sup, tp, notional, close, ctx.now)

    def _manage(self, view, ctx, pos, close):
        now = ctx.now
        notional = sum(p.qty * close for p in pos)
        self._peak = max(self._peak, notional / ctx.equity if ctx.equity > 0 else 0.0)
        loss_low = sum(p.qty * (p.entry_price - view.low(0)) for p in pos)
        self._mae = max(self._mae, loss_low / self._e0)
        reason = None
        if intraday.must_flatten(now, self._entry_day, self.flat_hour):
            reason = "flat"
        elif loss_low >= self.loss_limit * self._e0:
            reason = "loss_limit"
        elif self._abandoned(view, close):
            reason = "abandon"
        else:
            avg = sum(p.qty * p.entry_price for p in pos) / sum(p.qty for p in pos)
            if close < avg and not reachable(close, self.tiers.channels, self.reach):
                reason = "no_support"
        if reason is not None:
            ctx.close()
            self._reason = reason
            return
        if self.scaling and self._adds < MAX_ADDS:
            self._maybe_add(ctx, pos, close, notional)

    def _abandoned(self, view, close):
        """v2.1: a closed bar of the relevant timeframe (tier 1: 1m; tier 2 and 3: 1h), closed after the latest leg's signal, below
        anchor bottom x (1 - b)."""
        tier = self._ref_tier
        if tier == 1:
            t_open, c, sec = view.ts(0), close, 60
        else:
            bar = self.tiers.last_bar_for_check(tier)
            if bar is None:
                return False
            t_open, c, sec = bar[0], bar[1], TIER_SECONDS[1]
        return t_open + sec > self._ref_now and c < self._ref_bottom * (1.0 - self.buffer)

    def _maybe_add(self, ctx, pos, close, notional):
        now = ctx.now
        if not intraday.entry_allowed(now):
            return
        last = max(pos, key=lambda p: p.id).entry_price
        if not (close <= last * (1.0 - ADD_STEP) and close < self._tp):
            return
        sup = best_support(close, self.tiers.channels, self.prox)
        if sup is None:
            return
        if not (sup[2] < self._leg_bottom * (1.0 - ADD_DEEPER) or sup[0] > self._leg_tier):
            return
        headroom = LEVERAGE_CAP * ctx.equity - notional
        if headroom <= 0:
            self.stats["skip_cap"] += 1
            return
        size = min(self._leg_notional(sup[0]), headroom)
        if ctx.market("buy", size / close, tp=self._tp) is None:
            self.stats["skip_rejected"] += 1
            return
        self._adds += 1
        self.stats["adds"] += 1
        self._leg_tier, self._leg_bottom = sup[0], sup[2]
        self._set_ref(self._anchor(close, sup), now)
