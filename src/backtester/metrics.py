"""Summary metrics from a simulation result (stdlib)."""
import math


def _daily_returns(ts, equity):
    days, last = [], {}
    for i in range(len(ts)):
        last[ts[i] // 86400] = equity[i]
    keys = sorted(last)
    vals = [last[k] for k in keys]
    rets = []
    for i in range(1, len(vals)):
        if vals[i - 1] > 0:
            rets.append(vals[i] / vals[i - 1] - 1.0)
    return rets


def summarize(res, ts, initial_balance):
    tr = res.trades
    nets = [t[14] for t in tr]
    wins = [x for x in nets if x > 0]
    losses = [x for x in nets if x <= 0]
    gp, gl = sum(wins), -sum(losses)
    eq = res.equity
    peak, mdd, mdd_pct = initial_balance, 0.0, 0.0
    for v in eq:
        if v > peak:
            peak = v
        d = peak - v
        if d > mdd:
            mdd = d
            mdd_pct = d / peak if peak > 0 else 0.0
    rets = _daily_returns(ts, eq)
    sharpe = None
    if len(rets) > 2:
        m = sum(rets) / len(rets)
        sd = math.sqrt(sum((r - m) ** 2 for r in rets) / (len(rets) - 1))
        sharpe = (m / sd * math.sqrt(365)) if sd > 0 else None
    n = len(tr)
    return {
        "final_balance": res.final_balance, "final_equity": res.final_equity,
        "net_pnl": res.final_equity - initial_balance,
        "return": (res.final_equity / initial_balance - 1.0) if initial_balance else None,
        "n_trades": n, "win_rate": (len(wins) / n) if n else None,
        "expectancy": (sum(nets) / n) if n else None,
        "profit_factor": (gp / gl) if gl > 0 else None,
        "max_drawdown": mdd, "max_drawdown_pct": mdd_pct, "sharpe_daily_ann": sharpe,
        "mae_mean": (sum(t[15] for t in tr) / n) if n else None,
        "mfe_mean": (sum(t[16] for t in tr) / n) if n else None,
        "mae_worst": min((t[15] for t in tr), default=None),
        "cost_spread": res.cost_spread, "cost_slippage": res.cost_slippage,
        "cost_commission": res.cost_commission, "cost_funding": res.cost_funding,
        "stop_outs": res.stop_outs, "rejected_orders": len(res.rejections),
        "nbp_adjustment": res.nbp_adjustment, "max_leverage_used": res.max_leverage_used,
        "bars": len(ts),
    }
