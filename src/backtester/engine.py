"""Event-loop backtester. See docs/phase2/design.md (pre-registered) for the rules this implements.

Public entry point: run(). It always appends one line to the trial ledger. simulate() is the ledger-free core,
used by run() and by the prefix-invariance checker (diagnostic replays of an already-ledgered configuration).

WARNING: simulate() is UNLEDGERED. A result obtained from it is not counted as a trial, so using it to search or to
report a strategy result hides trials from the deflation count. Phase 3 and any reported result MUST go through
run() (or checks.ledgered_prefix_invariance for diagnostics), never simulate() directly.
"""
import hashlib
import json
import math
import os
import sys
from array import array
from collections import namedtuple

from .costs import RunConfig
from .data import BAR_SECONDS, HistoryView
from .ledger import INFORMATIONAL_SPLITS, canon, sha
from .metrics import summarize

EPS = 1e-9
BUY, SELL = 1, -1

PositionInfo = namedtuple("PositionInfo", "id side qty entry_price sl tp")
OrderInfo = namedtuple("OrderInfo", "id kind side qty price sl tp")


class Order:
    __slots__ = ("id", "kind", "side", "qty", "price", "sl", "tp", "active_from", "expire_at", "pos_id",
                 "reduce_only", "tag")


class Position:
    __slots__ = ("id", "side", "qty", "entry_price", "entry_idx", "entry_ts", "sl", "tp", "tp_from", "fund_t",
                 "ent_spread", "ent_slip", "ent_comm", "funding", "mae", "mfe")


class Result:
    def __init__(self):
        self.fills = []        # (bar, ts, order_id, pos_id, kind, side, qty, price, reason)
        self.submissions = []  # (bar, order_id, kind, side, qty, price, sl, tp, reduce_only)
        self.rejections = []   # (bar, order_id, reason)
        self.trades = []       # see TRADE_FIELDS
        self.equity = array("d")
        self.balance = array("d")
        self.final_balance = 0.0
        self.final_equity = 0.0
        self.cost_spread = self.cost_slippage = self.cost_commission = self.cost_funding = 0.0
        self.nbp_adjustment = 0.0
        self.stop_outs = 0
        self.max_leverage_used = 0.0

    TRADE_FIELDS = ("pos_id", "side", "qty", "entry_idx", "entry_ts", "entry_price", "exit_idx", "exit_ts",
                    "exit_price", "gross", "spread_cost", "slip_cost", "commission", "funding", "net", "mae",
                    "mfe", "reason")

    def trade_dicts(self):
        return [dict(zip(self.TRADE_FIELDS, t)) for t in self.trades]

    def result_hash(self):
        h = hashlib.sha256()
        for part in (self.fills, self.submissions, self.rejections, self.trades):
            h.update(json.dumps(part, separators=(",", ":")).encode("ascii"))
        h.update(self.equity.tobytes())
        h.update(json.dumps([self.final_balance, self.final_equity, self.nbp_adjustment, self.stop_outs,
                             self.cost_spread, self.cost_slippage, self.cost_commission, self.cost_funding]).encode())
        return h.hexdigest()


class Context:
    """Strategy-facing handle: submit/cancel/close orders and read account state as of the last closed bar."""

    __slots__ = ("_e",)

    def __init__(self, e):
        object.__setattr__(self, "_e", e)

    def __setattr__(self, k, v):
        raise AttributeError("Context is read-only")

    @property
    def now(self):
        return self._e.now

    @property
    def balance(self):
        return self._e.balance

    @property
    def equity(self):
        return self._e.last_equity

    def positions(self):
        return tuple(PositionInfo(p.id, p.side, p.qty, p.entry_price, p.sl, p.tp) for p in self._e.positions.values())

    def pending_orders(self):
        return tuple(OrderInfo(o.id, o.kind, o.side, o.qty, o.price, o.sl, o.tp) for o in self._e.orders)

    def market(self, side, qty, sl=None, tp=None, tag=None):
        return self._e.submit("market", side, qty, None, sl, tp, None, tag)

    def limit(self, side, qty, price, sl=None, tp=None, expire_bars=None, tag=None):
        return self._e.submit("limit", side, qty, price, sl, tp, expire_bars, tag)

    def stop(self, side, qty, price, sl=None, tp=None, expire_bars=None, tag=None):
        return self._e.submit("stop", side, qty, price, sl, tp, expire_bars, tag)

    def close(self, position_id=None):
        return self._e.submit_close(position_id)

    def cancel(self, order_id):
        return self._e.cancel(order_id)


def _norm_side(side):
    if side in (BUY, "buy", "long"):
        return BUY
    if side in (SELL, "sell", "short"):
        return SELL
    raise ValueError("side must be 1/-1 or 'buy'/'sell'")


class _Sim:
    def __init__(self, bars, strategy, cfg):
        self.bars, self.strategy, self.cfg = bars, strategy, cfg
        self.costs = cfg.effective_costs()
        self.fr = cfg.fills
        self.acct = cfg.account
        self.h = self.costs.spread / 2.0
        self.cs = self.acct.contract_size
        self.lev = self.acct.leverage
        self.so = self.acct.stop_out_level
        self.balance = self.acct.initial_balance
        self.last_equity = self.balance
        self.positions = {}
        self.orders = []
        self.res = Result()
        self.j = -1
        self.now = 0
        self.next_oid = 1
        self.next_pid = 1
        self.mark = bars.open[0] if len(bars) else 0.0
        self.bar_range = None   # (hi, lo) of the current bar once the open-price market orders are done (item 2)
        self.has_fund = bool(self.costs.funding_long_per_hour or self.costs.funding_short_per_hour)

    # ---------------------------------------------------------------- strategy-facing
    def _chk_price(self, name, v):
        if v is not None and not (isinstance(v, (int, float)) and math.isfinite(v) and v > 0):
            raise ValueError("%s must be a positive finite number" % name)

    def submit(self, kind, side, qty, price, sl, tp, expire_bars, tag):
        side = _norm_side(side)
        if not (isinstance(qty, (int, float)) and math.isfinite(qty) and qty > 0):
            raise ValueError("qty must be positive and finite")
        for nm, v in (("price", price), ("sl", sl), ("tp", tp)):
            self._chk_price(nm, v)
        if kind != "market" and price is None:
            raise ValueError("price required")
        ref = price if price is not None else (self.bars.close[self.j] if self.j >= 0 else None)
        if ref is not None and ((sl is not None and ((side > 0 and sl >= ref) or (side < 0 and sl <= ref))) or
                                (tp is not None and ((side > 0 and tp <= ref) or (side < 0 and tp >= ref)))):
            # static strategy error, judged against information available at submission (last close / order price)
            oid = self.next_oid
            self.next_oid += 1
            self.res.rejections.append((self.j, oid, "bad_sl_tp_side"))
            return None
        return self._add_order(kind, side, qty, price, sl, tp, expire_bars, None, False, tag)

    def _add_order(self, kind, side, qty, price, sl, tp, expire_bars, pos_id, reduce_only, tag):
        o = Order()
        o.id = self.next_oid
        self.next_oid += 1
        o.kind, o.side, o.qty, o.price, o.sl, o.tp = kind, side, float(qty), price, sl, tp
        o.active_from = self.j + 1
        o.expire_at = None if expire_bars is None else self.j + expire_bars
        o.pos_id, o.reduce_only, o.tag = pos_id, reduce_only, tag
        self.orders.append(o)
        self.res.submissions.append((self.j, o.id, kind, side, float(qty), price, sl, tp, reduce_only))
        return o.id

    def submit_close(self, position_id):
        ids = [position_id] if position_id is not None else list(self.positions)
        out = []
        for pid in ids:
            p = self.positions.get(pid)
            if p is None:
                raise ValueError("no such position %r" % (pid,))
            out.append(self._add_order("market", -p.side, p.qty, None, None, None, None, pid, True, None))
        return out

    def cancel(self, order_id):
        for o in self.orders:
            if o.id == order_id:
                self.orders.remove(o)
                return True
        return False

    # ---------------------------------------------------------------- account helpers
    def _unreal(self, p, mid):
        h = self.h
        if p.side > 0:
            return (mid - h - p.entry_price) * p.qty * self.cs
        return (p.entry_price - (mid + h)) * p.qty * self.cs

    def _equity_at(self, mid):
        e = self.balance
        for p in self.positions.values():
            e += self._unreal(p, mid)
        return e

    def _margin_at(self, mid):
        m = 0.0
        for p in self.positions.values():
            m += p.qty * mid * self.cs / self.lev
        return m

    def _level(self, mid):
        m = self._margin_at(mid)
        return math.inf if m <= 0 else self._equity_at(mid) / m * 100.0

    def _reject(self, o, reason):
        self.res.rejections.append((self.j, o.id, reason))

    def _excursion(self, p, hi, lo, exit_price=None):
        """Update MAE/MFE (quote currency, whole current position) from a bar's adverse/favourable extremes, and
        optionally from an exit price (so MAE can never be smaller in magnitude than the realised exit excursion)."""
        h = self.h
        if p.side > 0:
            adv, fav = (lo - h - p.entry_price), (hi - h - p.entry_price)
            if exit_price is not None:
                adv = min(adv, exit_price - p.entry_price)
                fav = max(fav, exit_price - p.entry_price)
        else:
            adv, fav = (p.entry_price - (hi + h)), (p.entry_price - (lo + h))
            if exit_price is not None:
                adv = min(adv, p.entry_price - exit_price)
                fav = max(fav, p.entry_price - exit_price)
        adv *= p.qty * self.cs
        fav *= p.qty * self.cs
        if adv < p.mae:
            p.mae = adv
        if fav > p.mfe:
            p.mfe = fav

    def _accrue(self, p, upto_t, price):
        dt = upto_t - p.fund_t
        if dt <= 0:
            return
        rate = self.costs.funding_long_per_hour if p.side > 0 else self.costs.funding_short_per_hour
        p.fund_t = upto_t
        if rate:
            ch = p.qty * self.cs * price * rate * dt / 3600.0
            self.balance -= ch
            p.funding += ch
            self.res.cost_funding += ch

    # ---------------------------------------------------------------- executions
    def _comm(self, qty, price):
        c = self.costs
        return qty * price * self.cs * c.commission_rate + qty * c.commission_per_unit

    def _reduce(self, p, q, price, j, t, reason, slip, order_id, kind, comm):
        self._accrue(p, t, price)
        if self.bar_range is not None:
            # the exit bar counts (item 2): a position that exits inside bar j was exposed to that bar's range. An
            # exit at the bar OPEN (market order, bar_range still None) was not exposed to the bar, so it is skipped.
            self._excursion(p, self.bar_range[0], self.bar_range[1], price)
        frac = q / p.qty
        gross = (price - p.entry_price) * p.side * q * self.cs
        e_comm, fund = p.ent_comm * frac, p.funding * frac
        e_spr, e_slp = p.ent_spread * frac, p.ent_slip * frac
        x_spr, x_slp = self.h * q * self.cs, slip * q * self.cs
        net = gross - e_comm - comm - fund
        self.balance += gross - comm
        r = self.res
        r.cost_spread += x_spr
        r.cost_slippage += x_slp
        r.cost_commission += comm
        r.trades.append((p.id, p.side, q, p.entry_idx, p.entry_ts, p.entry_price, j, t, price, gross,
                         e_spr + x_spr, e_slp + x_slp, e_comm + comm, fund, net, p.mae * frac, p.mfe * frac, reason))
        r.fills.append((j, t, order_id, p.id, kind, -p.side, q, price, reason))
        p.qty -= q
        p.ent_comm -= e_comm
        p.funding -= fund
        p.ent_spread -= e_spr
        p.ent_slip -= e_slp
        p.mae -= p.mae * frac
        p.mfe -= p.mfe * frac
        if p.qty <= 1e-12:
            del self.positions[p.id]

    def _open(self, o, q, price, j, t, slip, intrabar, comm):
        """Open (or, in netting mode, add to) a position. Returns the position or None if rejected."""
        side = o.side
        sl, tp = o.sl, o.tp
        # No side re-validation at fill: if a market order gaps through its own SL the position opens and is
        # stopped out under the gap rules (rejecting would hide the loss).
        extra = q * price * self.cs / self.lev
        free = self._equity_at(self.mark) - self._margin_at(self.mark)
        if extra > free + EPS:
            self._reject(o, "margin")
            return None
        r = self.res
        r.cost_spread += self.h * q * self.cs
        r.cost_slippage += slip * q * self.cs
        r.cost_commission += comm
        self.balance -= comm
        pos = self.positions[next(iter(self.positions))] if (self.acct.netting and self.positions) else None
        if pos is not None:  # netting add (same side guaranteed by caller)
            self._accrue(pos, t, price)
            tot = pos.qty + q
            pos.entry_price = (pos.entry_price * pos.qty + price * q) / tot
            pos.qty = tot
            pos.ent_comm += comm
            pos.ent_spread += self.h * q * self.cs
            pos.ent_slip += slip * q * self.cs
            if sl is not None:
                pos.sl = sl
            if tp is not None:
                pos.tp = tp
                pos.tp_from = j + 1 if intrabar else j
        else:
            pos = Position()
            pos.id = self.next_pid
            self.next_pid += 1
            pos.side, pos.qty, pos.entry_price, pos.entry_idx, pos.entry_ts = side, q, price, j, t
            pos.sl, pos.tp = sl, tp
            pos.tp_from = j + 1 if intrabar else j
            # Funding (item 3, design section 6): a position held through a bar's close pays for that bar, so an
            # intrabar fill is charged from the bar OPEN (the fill minute is unknown inside a 1m bar; this is the
            # conservative, design-consistent choice). A position filled and closed inside the same bar pays nothing.
            pos.fund_t = self.bars.ts[j]
            pos.ent_spread, pos.ent_slip, pos.ent_comm, pos.funding = self.h * q * self.cs, slip * q * self.cs, comm, 0.0
            pos.mae = pos.mfe = 0.0
            self.positions[pos.id] = pos
        r.fills.append((j, t, o.id, pos.id, o.kind, side, q, price, "entry"))
        return pos

    def _exec(self, o, price, qty, j, t, slip, intrabar, reason_exit):
        """Execute `qty` of order o at `price`. Returns (filled_qty, new_position_or_None)."""
        comm_unit = self._comm(qty, price) / qty if qty > 0 else 0.0
        if o.reduce_only:
            if self.acct.netting:
                p = next(iter(self.positions.values()), None)
            else:
                p = self.positions.get(o.pos_id) if o.pos_id is not None else None
            if p is None or p.side == o.side:
                self._reject(o, "no_position")
                return 0.0, None
            q = min(qty, p.qty)
            self._reduce(p, q, price, j, t, reason_exit, slip, o.id, o.kind, comm_unit * q)
            return q, None
        remaining = qty
        if self.acct.netting and self.positions:
            p = next(iter(self.positions.values()))
            if p.side != o.side:
                q = min(remaining, p.qty)
                self._reduce(p, q, price, j, t, reason_exit if o.kind != "market" else "flip", slip, o.id, o.kind, comm_unit * q)
                remaining -= q
        new = None
        if remaining > 1e-12:
            new = self._open(o, remaining, price, j, t, slip, intrabar, comm_unit * remaining)
            if new is None:
                return qty - remaining, None
        return qty, new

    # ---------------------------------------------------------------- price-path rules
    def _sl_check(self, p, j, o_, hi, lo, gap_ok):
        sl = p.sl
        h, c = self.h, self.costs
        t = self.bars.ts[j]
        if p.side > 0:
            if lo - h <= sl + EPS:
                bid_open = o_ - h
                if gap_ok and bid_open <= sl + EPS:
                    price, slip = bid_open - c.gap_slippage, c.gap_slippage
                else:
                    price, slip = sl - c.stop_slippage, c.stop_slippage
                self._reduce(p, p.qty, price, j, t, "sl", slip, 0, "sl", self._comm(p.qty, price))
                return True
        else:
            if hi + h >= sl - EPS:
                ask_open = o_ + h
                if gap_ok and ask_open >= sl - EPS:
                    price, slip = ask_open + c.gap_slippage, c.gap_slippage
                else:
                    price, slip = sl + c.stop_slippage, c.stop_slippage
                self._reduce(p, p.qty, price, j, t, "sl", slip, 0, "sl", self._comm(p.qty, price))
                return True
        return False

    def _limit_qty(self, side, price, qty, hi, lo):
        """Quantity a resting limit at `price` fills in this bar (through / touch rules)."""
        fr, h = self.fr, self.h
        thr = fr.limit_through_ticks * fr.tick_size
        if side > 0:
            ref = lo + h
            if ref <= price - thr + EPS:
                return qty
            if ref <= price + EPS:
                return qty * fr.touch_fill_fraction
        else:
            ref = hi - h
            if ref >= price + thr - EPS:
                return qty
            if ref >= price - EPS:
                return qty * fr.touch_fill_fraction
        return 0.0

    def _stop_fill(self, side, price, o_, hi, lo):
        """Returns (fill_price, slip) if a stop at `price` triggers this bar, else None."""
        h, c = self.h, self.costs
        if side > 0:  # buy stop: triggers on ask high
            if hi + h >= price - EPS:
                if o_ + h >= price - EPS:
                    return o_ + h + c.gap_slippage, c.gap_slippage
                return price + c.stop_slippage, c.stop_slippage
        else:
            if lo - h <= price + EPS:
                if o_ - h <= price + EPS:
                    return o_ - h - c.gap_slippage, c.gap_slippage
                return price - c.stop_slippage, c.stop_slippage
        return None

    # ---------------------------------------------------------------- one bar
    def _process_bar(self, j, o_, hi, lo):
        ts = self.bars.ts
        t_open = ts[j]
        h = self.h
        self.mark = o_
        orders = self.orders
        # 0. expiry
        if orders:
            self.orders = orders = [x for x in orders if x.expire_at is None or j <= x.expire_at]
        # 1. market orders at the open
        mk = [x for x in orders if x.kind == "market"]
        for x in mk:
            if x.active_from > j:
                continue
            orders.remove(x)
            price = o_ + h if x.side > 0 else o_ - h
            self._exec(x, price, x.qty, j, t_open, 0.0, False, "close")
        self.bar_range = (hi, lo)
        # 2. protective stops of existing positions (adverse first)
        for p in list(self.positions.values()):
            if p.sl is not None:
                self._sl_check(p, j, o_, hi, lo, True)
        if self.positions:
            self._stop_out_gap(j, o_)
        # 3. resting stop / limit orders in creation order
        for x in list(self.orders):
            if x.active_from > j:
                continue
            if x.kind == "limit":
                q = self._limit_qty(x.side, x.price, x.qty, hi, lo)
                if q <= 0:
                    continue
                price, slip = x.price, 0.0
            else:
                sf = self._stop_fill(x.side, x.price, o_, hi, lo)
                if sf is None:
                    continue
                price, slip = sf
                q = x.qty
            filled, new = self._exec(x, price, q, j, t_open, slip, True, "close" if x.kind == "limit" else "stop_close")
            if filled == 0.0 and self.res.rejections and self.res.rejections[-1][1] == x.id:
                if x in self.orders:
                    self.orders.remove(x)
                continue
            x.qty -= filled
            if x.qty <= 1e-12 and x in self.orders:
                self.orders.remove(x)
            if new is not None and new.sl is not None and new.id in self.positions:
                self._sl_check(new, j, o_, hi, lo, False)
        # 4. take-profits (limit rule), only from tp_from
        fr = self.fr
        for p in list(self.positions.values()):
            if p.tp is None or p.tp_from > j:
                continue
            q = self._limit_qty(-p.side, p.tp, p.qty, hi, lo)
            if q > 0:
                self._reduce(p, min(q, p.qty), p.tp, j, t_open, "tp", 0.0, 0, "tp", self._comm(min(q, p.qty), p.tp))
        # 5. stop-out
        if self.positions:
            self._stop_out(j, o_, hi, lo)
        self.bar_range = None

    def _liquidate(self, pstar, slip, j):
        t = self.bars.ts[j]
        h, so = self.h, self.so
        self.res.stop_outs += 1
        while self.positions and self._level(pstar) <= so:
            worst = min(self.positions.values(), key=lambda p: self._unreal(p, pstar))
            price = pstar - h - slip if worst.side > 0 else pstar + h + slip
            self._reduce(worst, worst.qty, price, j, t, "stop_out", slip, 0, "stop_out",
                         self._comm(worst.qty, price))

    def _stop_out_gap(self, j, o_):
        """Stage A (before resting orders): margin level already breached at the bar open."""
        if self.positions and self._level(o_) <= self.so:
            # addendum3 rule: an open-price exit takes no bar range (Job O fix, was the whole bar range). The exposure
            # is the open price only, so MAE/MFE see (open, open) and the exit price, never the bar's high/low.
            saved, self.bar_range = self.bar_range, (o_, o_)
            try:
                self._liquidate(o_, self.costs.gap_slippage, j)
            finally:
                self.bar_range = saved

    def _stop_out(self, j, o_, hi, lo):
        """Stage B: margin level crossing the threshold inside the bar (adverse extreme), found by bisection."""
        so, c = self.so, self.costs
        for _ in range(len(self.positions) + 1):
            if not self.positions:
                return
            net = sum(p.side * p.qty for p in self.positions.values())
            # L2 fix: if the level is already breached at the open (for example after intrabar fills), liquidate at
            # the OPEN; never at a price better than the open (that would credit the strategy with a favourable move).
            at_open = False
            if net > 0 and self._level(lo) <= so:
                if self._level(o_) <= so:
                    pstar, at_open = o_, True
                else:
                    a, b = lo, o_          # level(lo) <= so < level(o_): the crossing lies inside the bar
                    for _i in range(80):
                        m = (a + b) / 2.0
                        if self._level(m) <= so:
                            a = m
                        else:
                            b = m
                    pstar = a
            elif net < 0 and self._level(hi) <= so:
                if self._level(o_) <= so:
                    pstar, at_open = o_, True
                else:
                    a, b = o_, hi
                    for _i in range(80):
                        m = (a + b) / 2.0
                        if self._level(m) <= so:
                            b = m
                        else:
                            a = m
                    pstar = b
            else:
                return
            # Design section 7: a breach already present at the bar open (a gap) is closed at the open with
            # gap_slippage (fixed in Job N, was stop_slippage); a crossing found inside the bar keeps stop_slippage.
            self._liquidate(pstar, c.gap_slippage if at_open else c.stop_slippage, j)

    def _close_bar(self, j, cl, hi, lo):
        """Funding accrual, MAE/MFE, floor, equity record."""
        ts = self.bars.ts
        h = self.h
        t_close = ts[j] + BAR_SECONDS
        r = self.res
        notional = 0.0
        for p in self.positions.values():
            if self.has_fund:
                self._accrue(p, t_close, cl)
            self._excursion(p, hi, lo)
            notional += p.qty * cl * self.cs
        # Negative-balance protection forgives a shortfall only once the book is FLAT. In hedging mode a closed
        # loser can leave realised balance < 0 while another open position carries unrealised profit; flooring
        # then would create money (post-freeze fix L1, see docs/phase2/design.addendum.md).
        if self.balance < 0 and self.acct.negative_balance_protection and not self.positions:
            r.nbp_adjustment += -self.balance
            self.balance = 0.0
        eq = self.balance
        for p in self.positions.values():
            eq += self._unreal(p, cl)
        if eq < 0 and self.acct.negative_balance_protection:
            eq = 0.0
        if notional > 0 and eq > 0:
            lv = notional / eq
            if lv > r.max_leverage_used:
                r.max_leverage_used = lv
        r.equity.append(eq)
        r.balance.append(self.balance)
        self.last_equity = eq

    def run(self):
        b = self.bars
        n = len(b)
        ts, O, H, L, C = b.ts, b.open, b.high, b.low, b.close
        view = HistoryView(b)
        ctx = Context(self)
        setn = object.__setattr__
        on_bar = self.strategy.on_bar
        for j in range(n):
            self.j = j
            if self.orders or self.positions:
                self._process_bar(j, O[j], H[j], L[j])
            self._close_bar(j, C[j], H[j], L[j])
            self.now = ts[j] + BAR_SECONDS
            setn(view, "_n", j + 1)
            on_bar(view, ctx)
        r = self.res
        if n:
            last = n - 1
            if self.cfg.close_at_end:
                for p in list(self.positions.values()):
                    price = C[last] - self.h if p.side > 0 else C[last] + self.h
                    self._reduce(p, p.qty, price, last, ts[last] + BAR_SECONDS, "end_of_data", 0.0, 0, "end",
                                 self._comm(p.qty, price))
                if self.balance < 0 and self.acct.negative_balance_protection:
                    r.nbp_adjustment += -self.balance
                    self.balance = 0.0
            r.final_balance = self.balance
            r.final_equity = self._equity_at(C[last])
            if r.final_equity < 0 and self.acct.negative_balance_protection:
                r.final_equity = 0.0
        else:
            r.final_balance = r.final_equity = self.balance
        self.orders = []
        return r


def simulate(bars, strategy, cfg):
    """UNLEDGERED core simulation: writes nothing to any trial ledger and is NOT counted as a trial.

    Public only for run() itself, the prefix-invariance checker and unit tests. Do not use it to evaluate or
    search strategies: use run(), which appends exactly one ledger line. Phase 3 must use the ledgered path.
    """
    return _Sim(bars, strategy, cfg).run()


_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
# Informational (non-trial) runs are an accident hazard: a Phase 3 call that passes informational=True, or a split in
# INFORMATIONAL_SPLITS, would silently drop a real trial from the deflation count. run() therefore honours either only
# when its direct caller is one of these files (checked from the call frame), else it raises. This is an accident guard,
# not security: code can still append to a Ledger by hand.
_INFORMATIONAL_CALLER_FILES = frozenset(os.path.join(_ROOT, "scripts", n) for n in
                                        ("phase2_replay_check.py", "phase2_replay_reconcile.py"))
_INFORMATIONAL_CALLER_DIRS = (os.path.join(_ROOT, "tests", "backtester") + os.sep,)


class InformationalNotAllowedError(Exception):
    """informational=True or an informational split was requested by a caller that is not allow-listed."""


def _informational_caller_ok(depth=2):
    try:
        fn = os.path.realpath(sys._getframe(depth).f_code.co_filename)
    except (ValueError, AttributeError):
        return False
    return fn in {os.path.realpath(x) for x in _INFORMATIONAL_CALLER_FILES} or any(
        fn.startswith(os.path.realpath(d.rstrip(os.sep)) + os.sep) for d in _INFORMATIONAL_CALLER_DIRS)


def run(bars, strategy, cfg, ledger, strategy_id, params=None, split="adhoc", informational=False):
    """The LEDGERED entry point: simulate and append exactly one run line to the ledger. Returns (Result, metrics,
    ledger_record). informational=True marks the line as not a trial (replays, diagnostics); it is then excluded from
    Ledger.trial_count()/distinct_trials() by default. Phase 3 must call this, not simulate()."""
    if not isinstance(cfg, RunConfig):
        raise TypeError("cfg must be RunConfig")
    if (informational or split in INFORMATIONAL_SPLITS) and not _informational_caller_ok():
        raise InformationalNotAllowedError(
            "informational=True / split in %s is only allowed from scripts/phase2_replay_check.py, "
            "scripts/phase2_replay_reconcile.py and tests/backtester; this run would not count as a trial" % sorted(INFORMATIONAL_SPLITS))
    params = params or {}
    res = simulate(bars, strategy, cfg)
    metrics = summarize(res, bars.ts, cfg.account.initial_balance)
    cfg_d = cfg.to_dict()
    core = dict(cfg_d)
    core.pop("cost_scale")
    line = {
        "event": "run", "strategy_id": strategy_id, "family": strategy_id.split("@")[0],
        "params": params, "config": cfg_d, "config_hash": sha({"cfg": cfg_d, "params": params, "id": strategy_id}),
        "trial_key": sha({"core": core, "params": params, "id": strategy_id}),
        "data_hash": bars.data_hash(), "data_rows": len(bars), "split": split, "metrics": metrics,
        "result_hash": res.result_hash(),
    }
    if informational:
        line["informational"] = True   # only present when True, so ordinary lines keep their exact shape
    rec = ledger.append(line)
    return res, metrics, rec
