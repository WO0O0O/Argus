"""The pre-registered trial list: single source of truth for the runner.

v2 (docs/phase3/preregistration_v2.md, the live one): 46 configurations (23 benchmarks + 2 v1a baseline + 21 v1c); benchmarks run under
6 cost scenarios, the intraday families under 3 = 207 ledgered runs. v1 (docs/phase3/preregistration.md, frozen history): 34 v1a + 23
benchmarks x 6 = 342 runs; its builders are kept for reference and tests but all_trials() is v2. A test asserts the counts.
"""
from dataclasses import dataclass

from src.backtester import AccountSpec, CostModel, FillRules, RunConfig

from .benchmarks import (BollingerReversion, BuyAndHold, DonchianBreakout, Rsi2Reversion, ShortReversal, TrendSma,
                         VolTarget)
from .v1a import DipBuyer
from .v1c import SrHierarchy

SYMBOL = "BTCUSDT"
INITIAL_BALANCE = 10_000.0
LEVERAGE = 2.0          # margin setting only; notional is sized at 1.0 x equity by the strategies
HOURS_PER_YEAR = 8760.0

# (round-trip bps, annual funding fraction). PLACEHOLDERS: uncalibrated; the 11% is unverified.
SCENARIOS = {
    "S10F5": (10.0, 0.05),     # PRIMARY
    "S5F5": (5.0, 0.05),
    "S20F5": (20.0, 0.05),
    "S10F0": (10.0, 0.00),
    "S10F11": (10.0, 0.11),
    "S10F20": (10.0, 0.20),
    "S5F0": (5.0, 0.00),       # v2 intraday families: funding irrelevant (flat every day), spread scenarios only
    "S20F0": (20.0, 0.00),
}
PRIMARY = "S10F5"
INTRADAY_PRIMARY = "S10F0"
OVERNIGHT_SCENARIOS = ("S10F5", "S5F5", "S20F5", "S10F0", "S10F11", "S10F20")
INTRADAY_SCENARIOS = ("S5F0", "S10F0", "S20F0")


@dataclass(frozen=True)
class TrialSpec:
    family: str
    label: str
    params: dict
    factory: object          # zero-argument callable returning a fresh strategy
    netting: bool = False
    intraday: bool = False
    leverage: float = LEVERAGE

    @property
    def strategy_id(self):
        return "%s@%s" % (self.family, self.label)


def run_config(spec, scenario):
    bps, annual = SCENARIOS[scenario]
    per_hour = annual / HOURS_PER_YEAR
    return RunConfig(
        symbol=SYMBOL,
        costs=CostModel(spread=0.0, commission_rate=bps / 2.0 / 10000.0, funding_long_per_hour=per_hour,
                        funding_short_per_hour=per_hour, stop_slippage=0.0, gap_slippage=0.0),
        account=AccountSpec(initial_balance=INITIAL_BALANCE, leverage=spec.leverage, stop_out_level=50.0,
                            netting=spec.netting, negative_balance_protection=True, contract_size=1.0),
        fills=FillRules(tick_size=0.01, limit_through_ticks=1, touch_fill_fraction=0.0),
        cost_scale=1.0, close_at_end=True)


def scenarios_for(spec):
    return INTRADAY_SCENARIOS if spec.intraday else OVERNIGHT_SCENARIOS


def primary_scenario(strategy_id):
    """Primary scenario of a strategy id (intraday families use S10F0); unknown ids get the benchmark primary."""
    return INTRADAY_PRIMARY if strategy_id.split("@")[0] in ("v1c",) or strategy_id.endswith("_intraday") else PRIMARY


def _v1a(drop, exit_kind, stop, session, ladder):
    label = "T%.1f_%s_sl%d_%s%s" % (drop * 100, exit_kind, round(stop * 100), session, "_ladder" if ladder else "")
    params = {"drop": drop, "exit": exit_kind, "stop": stop, "session": session, "ladder": ladder}
    return TrialSpec("v1a", label, params, lambda: DipBuyer(drop, exit_kind, stop, session, ladder))


def v1a_trials():
    out = []
    for T in (0.01, 0.02):                                   # base: 2 x 3 x 2 x 2 = 24
        for ex in ("sr1h", "fix1", "fix2"):
            for sl in (0.02, 0.03):
                for ses in ("all", "0817"):
                    out.append(_v1a(T, ex, sl, ses, False))
    for T in (0.01, 0.02):                                   # ladder (ASSUMPTION): 2 x 3 = 6
        for ex in ("sr1h", "fix1", "fix2"):
            out.append(_v1a(T, ex, 0.03, "all", True))
    for T in (0.01, 0.02):                                   # sr15 sensitivity: 2 x 2 = 4
        for sl in (0.02, 0.03):
            out.append(_v1a(T, "sr15", sl, "all", False))
    return out


def benchmark_trials():
    out = [TrialSpec("buyhold", "base", {}, BuyAndHold)]
    for n in (50, 100, 200):
        out.append(TrialSpec("sma", "N%d" % n, {"n": n}, lambda n=n: TrendSma(n)))
    for n, m in ((20, 10), (55, 20)):
        out.append(TrialSpec("donchian", "N%d_M%d" % (n, m), {"n": n, "m": m}, lambda n=n, m=m: DonchianBreakout(n, m)))
    for v in (0.30, 0.50):
        out.append(TrialSpec("voltarget", "vol%d" % round(v * 100), {"target": v}, lambda v=v: VolTarget(v),
                             netting=True))
    for e in (5, 10):
        for ts in (24, 72):
            out.append(TrialSpec("rsi2", "E%d_ts%d" % (e, ts), {"entry": e, "time_stop_h": ts},
                                 lambda e=e, ts=ts: Rsi2Reversion(e, ts)))
    for ts in (24, 72):
        out.append(TrialSpec("bollinger", "ts%d" % ts, {"time_stop_h": ts}, lambda ts=ts: BollingerReversion(ts)))
    for L in (1, 2, 4):
        for H in (1, 2, 4):
            out.append(TrialSpec("reversal", "L%d_H%d" % (L, H), {"lookback_h": L, "hold_h": H},
                                 lambda L=L, H=H: ShortReversal(L, H)))
    return out


def v1a_baseline_trials():
    """v2 section B: T {1%, 2%} x sr1h x stop 2% x session all x intraday-flat."""
    out = []
    for T in (0.01, 0.02):
        out.append(TrialSpec("v1a", "T%.1f_sr1h_sl2_all_intraday" % (T * 100),
                             {"drop": T, "exit": "sr1h", "stop": 0.02, "session": "all", "ladder": False, "intraday": True},
                             lambda T=T: DipBuyer(T, "sr1h", 0.02, "all", False, True), intraday=True))
    return out


V1C_LEVERAGE = 4.0     # margin setting only; the strategy caps notional at 2.0 x equity


def _v1c(entry, T, x, b, d, l, tp, flat, scaling):
    label = "%s%s_X%g_B%g_D%g_L%g_tp%s_f%d%s" % (entry, "T%.1f" % (T * 100) if T else "", x * 100, b * 100, d * 100, l * 100,
                                                  "any" if tp == "any" else "ge", flat, "" if scaling else "_ctl")
    params = {"entry": entry, "drop": T, "prox": x, "buffer": b, "reach": d, "loss_limit": l, "tp_rule": tp, "flat_hour": flat,
              "scaling": scaling}
    return TrialSpec("v1c", label, params,
                     lambda: SrHierarchy(entry, T, x, b, d, l, tp, scaling, flat), intraday=True, leverage=V1C_LEVERAGE)


def v1c_trials():
    """v2 section C8: 12 core + 6 one-at-a-time sensitivities + 3 controls = 21."""
    entries = ((("E1", 0.01), ("E1", 0.02), ("E2", None)))
    out = []
    for e, T in entries:
        for x in (0.005, 0.015):
            for l in (0.03, 0.05):
                out.append(_v1c(e, T, x, 0.005, 0.03, l, "any", 20, True))
    for b in (0.0025, 0.01):
        out.append(_v1c("E1", 0.01, 0.005, b, 0.03, 0.05, "any", 20, True))
    for d in (0.015, 0.06):
        out.append(_v1c("E1", 0.01, 0.005, 0.005, d, 0.05, "any", 20, True))
    out.append(_v1c("E1", 0.01, 0.005, 0.005, 0.03, 0.05, "ge_tier", 20, True))
    out.append(_v1c("E1", 0.01, 0.005, 0.005, 0.03, 0.05, "any", 19, True))
    for e, T in entries:
        out.append(_v1c(e, T, 0.005, 0.005, 0.03, 0.05, "any", 20, False))
    return out


def all_trials_v1():
    return v1a_trials() + benchmark_trials()


def all_trials():
    return benchmark_trials() + v1a_baseline_trials() + v1c_trials()


def expected_run_count():
    return sum(len(scenarios_for(s)) for s in all_trials())
