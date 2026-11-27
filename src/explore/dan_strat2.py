"""Dan Strat 2.0 as code, with optional regime gates. Intraday only: every campaign is flat by 20:00 UTC (never held a day).

Built on the pre-registered v1c SR-hierarchy engine (src/strategies/v1c.py, imported and subclassed, NOT edited, so the Phase 3 code
hash stays valid) and adds the operating rules from overview.md sections 3 and 4:
  - trading window 08:00-17:00 UTC (entries and adds only), weekdays and v1c's Friday cutoff; param session="on"
  - macro "blackout" PROXY, not a calendar: 12:00-13:00 UTC on the first Friday and on days 10-12 of every month. It OVER-blocks (every day 10-12,
    including weekends and days with no release) AND UNDER-blocks (it misses releases that fall on other dates, and the 13:30 UTC release time of the
    winter months, since US data comes at 12:30 UTC only in summer time). Exact historical dates for 2018-2025 are not in the repo (only Jun-Sep 2025).
    Backtest results that depend on this rule are therefore approximate. The live alert layer does NOT use this proxy: it uses a real calendar and fails closed.
  - blow-off rule: a rise of 3 percent or more within 30 minutes closes every open leg at once
  - regime gate RG1..RG5 (regimes.py): no new campaign unless the regime is confirmed true on the previous completed day
NOT modelled here: the GBP risk invariants (float cap, campaign-risk ceiling, daily breaker, profit skim) live in src/risk and in the alert
layer; sizing here is v1c's fractional UNIT x tier multiple of equity. The T1..T4 break-even-after-T3/T4 rule is not modelled (v1c uses one take-profit for
all legs). Differences from the spec are therefore stated, not hidden.
"""
from collections import deque

from src.strategies import SrHierarchy
from src.strategies import intraday

from .regimes import RULES, RegimeTracker

WINDOW_START_H, WINDOW_END_H = 8, 17
BLOWOFF_PCT, BLOWOFF_SECONDS = 0.03, 30 * 60


def _ymd(now):
    import datetime
    d = datetime.datetime.fromtimestamp(now, datetime.timezone.utc)
    return d.day, d.weekday(), now % 86400


def in_session(now):
    sod = now % 86400
    return WINDOW_START_H * 3600 <= sod < WINDOW_END_H * 3600


def macro_blackout(now):
    """Proxy only (see module docstring): over-blocks AND under-blocks; not a calendar."""
    day, wd, sod = _ymd(now)
    if not (12 * 3600 <= sod < 13 * 3600):
        return False
    return (wd == 4 and day <= 7) or day in (10, 11, 12)


class DanStrat2(SrHierarchy):
    def __init__(self, entry, drop, prox, buffer, reach, loss_limit, regime="none", session="on", macro=True, blowoff=True,
                 tiers=None):
        if regime not in RULES or session not in ("on", "off"):
            raise ValueError("bad DanStrat2 parameters")
        super().__init__(entry, drop, prox, buffer, reach, loss_limit, "any", True, 20, tiers=tiers)
        self.regime, self.session, self.macro, self.blowoff = regime, session, bool(macro), bool(blowoff)
        self.stats.update({"skip_session": 0, "skip_regime": 0, "skip_macro": 0, "exit_blowoff": 0})
        self._rt = RegimeTracker()
        self._day, self._last_close = None, None
        self._win30 = deque()

    # ---- gates (pure checks on the time an order would fill, ctx.now)
    def _gate(self, now):
        if self.session == "on" and not in_session(now):
            self.stats["skip_session"] += 1
            return False
        if self.macro and macro_blackout(now):
            self.stats["skip_macro"] += 1
            return False
        return True

    def on_bar(self, view, ctx):
        ts, close = view.last_ts, view.close(0)
        day = ts // 86400
        if self._day is None:
            self._day = day
        elif day != self._day:
            self._rt.push(self._last_close)                    # the day that just completed
            self._day = day
        self._last_close = close
        w = self._win30
        w.append((ts, close))
        while w[0][0] < ts - BLOWOFF_SECONDS:
            w.popleft()
        super().on_bar(view, ctx)

    def _signal(self, ctx, sup, close):
        if not self._rt.ok(self.regime):
            self.stats["skip_regime"] += 1
            return
        if not self._gate(ctx.now):
            return
        super()._signal(ctx, sup, close)

    def _maybe_add(self, ctx, pos, close, notional):
        if self.session == "on" and not in_session(ctx.now):
            return
        if self.macro and macro_blackout(ctx.now):
            return
        super()._maybe_add(ctx, pos, close, notional)

    def _manage(self, view, ctx, pos, close):
        if self.blowoff and close >= min(c for _, c in self._win30) * (1.0 + BLOWOFF_PCT):
            ctx.close()
            self._reason = "blowoff"
            return
        super()._manage(view, ctx, pos, close)
