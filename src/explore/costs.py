"""Cost profiles from config/cost_profiles.json, wired into the engine's RunConfig WITHOUT touching src/strategies/registry.py or any ledger row.

A profile is a named cost case (round-trip bps, yearly funding). `run_config(spec, profile_id)` builds the same RunConfig the registry builds for its placeholder
scenarios, only with the profile's numbers, so engine behaviour and guards are unchanged. The profile id is recorded in results files as the run's "scenario"
(a label), and the ledger keeps the cost numbers in each run's config, so old placeholder runs keep their meaning. A profile whose status is not VERIFIED
is always reported as such (`is_verified`).
"""
import hashlib
import json
import os

from src.backtester import AccountSpec, CostModel, FillRules, RunConfig
from src.strategies import registry

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROFILES_PATH = os.path.join(ROOT, "config", "cost_profiles.json")
STATUSES = ("PLACEHOLDER", "UNVERIFIED", "VERIFIED")


class CostProfileError(Exception):
    pass


def file_sha256(path=PROFILES_PATH):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def load_profiles(path=PROFILES_PATH):
    try:
        with open(path) as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        raise CostProfileError("cost profiles are missing or unreadable")
    profs = data.get("profiles") if isinstance(data, dict) else None
    if not isinstance(profs, dict) or not profs:
        raise CostProfileError("cost profiles are malformed")
    for pid, p in profs.items():
        if p.get("status") not in STATUSES:
            raise CostProfileError("profile %s has an unknown status" % pid)
        for k in ("round_trip_bps", "funding_long_annual_pct", "funding_short_annual_pct"):
            v = p.get(k)
            if not isinstance(v, (int, float)) or isinstance(v, bool) or not (0 <= v <= 500):
                raise CostProfileError("profile %s: %s must be a number between 0 and 500" % (pid, k))
    return profs


def is_verified(profile):
    return profile.get("status") == "VERIFIED"


def cost_model(profile):
    """Proportional round-trip cost split evenly over entry and exit (commission_rate carries it, as the registry does) plus hourly funding."""
    return CostModel(spread=0.0, commission_rate=profile["round_trip_bps"] / 2.0 / 10000.0,
                     funding_long_per_hour=profile["funding_long_annual_pct"] / 100.0 / registry.HOURS_PER_YEAR,
                     funding_short_per_hour=profile["funding_short_annual_pct"] / 100.0 / registry.HOURS_PER_YEAR,
                     stop_slippage=0.0, gap_slippage=0.0)


def run_config(spec, profile):
    """RunConfig for `spec` under `profile` (a dict from load_profiles). Everything except the CostModel is exactly the registry's."""
    return RunConfig(
        symbol=registry.SYMBOL, costs=cost_model(profile),
        account=AccountSpec(initial_balance=registry.INITIAL_BALANCE, leverage=spec.leverage, stop_out_level=50.0, netting=spec.netting,
                            negative_balance_protection=True, contract_size=1.0),
        fills=FillRules(tick_size=0.01, limit_through_ticks=1, touch_fill_fraction=0.0), cost_scale=1.0, close_at_end=True)
