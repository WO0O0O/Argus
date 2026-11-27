"""Cost, fill-rule and account parameter objects. All prices in quote currency; spread in price units."""
from dataclasses import dataclass, asdict, replace


@dataclass(frozen=True)
class CostModel:
    spread: float                      # full bid-ask spread in price units (REQUIRED: no silent zero-cost default)
    commission_rate: float = 0.0       # fraction of notional per side
    commission_per_unit: float = 0.0   # quote currency per unit of quantity per side
    funding_long_per_hour: float = 0.0   # fraction of notional per hour held; positive = pays
    funding_short_per_hour: float = 0.0
    stop_slippage: float = 0.0         # adverse price units on stop fills that do not gap
    gap_slippage: float = 0.0          # extra adverse price units when the bar gaps through the stop

    def scaled(self, m):
        return CostModel(self.spread * m, self.commission_rate * m, self.commission_per_unit * m,
                         self.funding_long_per_hour * m, self.funding_short_per_hour * m,
                         self.stop_slippage * m, self.gap_slippage * m)


@dataclass(frozen=True)
class FillRules:
    tick_size: float = 0.01
    limit_through_ticks: int = 1       # limit fills fully only if price trades THROUGH by this many ticks
    touch_fill_fraction: float = 0.0   # fraction of remaining qty filled when price only touches


@dataclass(frozen=True)
class AccountSpec:
    initial_balance: float = 10000.0
    leverage: float = 10.0
    stop_out_level: float = 50.0       # percent, margin level at or below which positions are closed
    netting: bool = False              # False = hedging (separate positions); True = one net position
    negative_balance_protection: bool = True
    contract_size: float = 1.0         # units of base asset per unit of quantity


@dataclass(frozen=True)
class RunConfig:
    symbol: str
    costs: CostModel
    account: AccountSpec = AccountSpec()
    fills: FillRules = FillRules()
    cost_scale: float = 1.0            # scenario multiplier: 1, 1.5, 2
    close_at_end: bool = True          # force-close open positions at the last bar close (reason end_of_data)

    def effective_costs(self):
        return self.costs.scaled(self.cost_scale)

    def with_scale(self, m):
        return replace(self, cost_scale=m)

    def to_dict(self):
        return asdict(self)
