"""Acceptance test J (INFORMATIONAL): replay the Phase 1 trade log's BTC entries through the engine on Coinbase prices.

Each BTCUSD log trade becomes a market buy/sell of the logged lots at the open of the 1m bar containing the logged
open time (log times are broker UTC+3 -> converted to UTC) and a close at the open of the bar containing the logged
close time (next bar if the same minute). Costs zero, hedging mode, effectively unlimited margin. 1 lot = 1 BTC.
The log PnL is in GBP; engine USD PnL is converted with the Phase 1 inferred factor 0.757 (UNVERIFIED).
Usage: python3 -I scripts/phase2_replay_check.py [--ledger PATH]"""
import csv
import math
import os
import sys
from calendar import timegm
from datetime import datetime

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.backtester import AccountSpec, CostModel, Ledger, RunConfig, load_csv, run  # noqa: E402

FMT = "%d/%m/%Y %H:%M:%S"
F = 0.757
OFFSET_H = 3


def load_trades():
    out = []
    with open(os.path.join(ROOT, "context", "trad-data-2025.csv"), newline="") as fh:
        rd = csv.reader(fh)
        next(rd)
        for k, r in enumerate(rd):
            try:
                net = float(r[5].replace(",", ""))
                gross = float(r[4].replace(",", ""))
            except ValueError:
                continue
            sym = r[0].split("\n")
            side, name = sym[0].strip(), sym[-1].strip()
            if name != "BTCUSD":
                continue
            lots = float(r[1].split("/")[1])
            o = timegm(datetime.strptime(r[7], FMT).timetuple()) - OFFSET_H * 3600
            c = timegm(datetime.strptime(r[8], FMT).timetuple()) - OFFSET_H * 3600
            out.append(dict(k=k, dir=1 if side == "B" else -1, lots=lots, entry=float(r[2].replace(",", "")),
                            exit=float(r[3].replace(",", "")), gross=gross, net=net, o=o, c=c))
    return out


class Replay:
    def __init__(self, plan):
        self.plan = plan   # bar_index -> list of ("open", trade_k) / ("close", trade_k)
        self.pid = {}
        self.order = {}

    def on_bar(self, view, ctx):
        # the callback for bar j-1 queues what must fill at the open of bar j
        for act, t in self.plan.get(view.n, []):
            if act == "open":
                ctx.market(t["dir"], t["lots"])
            else:
                pos = [p for p in ctx.positions() if p.id == t["pid"]]
                if pos:
                    ctx.close(t["pid"])


def main():
    ledger_path = os.path.join(ROOT, "data", "ledger", "trials.jsonl")
    if "--ledger" in sys.argv:
        ledger_path = sys.argv[sys.argv.index("--ledger") + 1]
    os.makedirs(os.path.dirname(ledger_path), exist_ok=True)
    bars = load_csv(os.path.join(ROOT, "data", "raw", "coinbase_btcusd_1m.csv"), "BTCUSD")
    t0 = bars.ts[0]
    n = len(bars)
    trades = [t for t in load_trades() if bars.ts[0] <= t["o"] and t["c"] < bars.ts[-1]]
    plan = {}
    for t in trades:
        i = (t["o"] - t0) // 60
        j = (t["c"] - t0) // 60
        if j <= i:
            j = i + 1
        t["i"], t["j"] = i, j
        plan.setdefault(i, []).append(("open", t))
        plan.setdefault(j, []).append(("close", t))
    # engine assigns position ids in fill order: sort entries by (bar, log order)
    seq = sorted(trades, key=lambda t: (t["i"], t["k"]))
    # within one bar, market orders fill in submission order; the strategy submits opens in plan-list order
    order_in_bar = {}
    for t in trades:
        order_in_bar.setdefault(t["i"], []).append(t)
    pid = 0
    for i in sorted(order_in_bar):
        for t in order_in_bar[i]:
            pid += 1
            t["pid"] = pid
    # plan lists were built trade by trade; opens before closes within a bar is required for same-bar open/close
    for b in plan:
        plan[b].sort(key=lambda a: 0 if a[0] == "open" else 1)
    cfg = RunConfig("BTCUSD", CostModel(spread=0.0), AccountSpec(initial_balance=1e9, leverage=1000.0, netting=False),
                    close_at_end=False)
    # shift submission one bar earlier: view.n == j means bar j-1 just closed, orders fill at open of bar j
    ledger = Ledger(ledger_path)
    res, met, rec = run(bars, Replay(plan), cfg, ledger, "replay_phase1_log@v1", {"trades": len(trades)},
                        split="replay_informational")
    eng = {t["pid"]: x for t in trades for x in [None]}
    by_pid = {tr[0]: tr for tr in res.trades}
    xs, ys, ent_d, exit_d, signs = [], [], [], [], 0
    for t in trades:
        tr = by_pid.get(t["pid"])
        if tr is None:
            continue
        xs.append(tr[9] * F)           # engine gross PnL (USD) converted to GBP-equivalent
        ys.append(t["gross"])
        ent_d.append(tr[5] - t["entry"])
        exit_d.append(tr[8] - t["exit"])
        signs += (xs[-1] > 0) == (ys[-1] > 0)
    m = len(xs)
    mx, my = sum(xs) / m, sum(ys) / m
    cov = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    corr = cov / math.sqrt(sum((a - mx) ** 2 for a in xs) * sum((b - my) ** 2 for b in ys))
    err = sorted(abs(a - b) for a, b in zip(xs, ys))
    print("log BTC trades in Coinbase window:", len(trades), "| matched in engine:", m, "| rejections:", len(res.rejections))
    print("total engine gross GBP-eq %.2f | total log gross PnL %.2f | ratio %.3f" % (sum(xs), sum(ys), sum(xs) / sum(ys)))
    print("per-trade correlation %.4f | sign agreement %.1f%%" % (corr, 100.0 * signs / m))
    print("abs error GBP per trade: mean %.2f median %.2f p90 %.2f max %.2f" % (
        sum(err) / m, err[m // 2], err[int(0.9 * (m - 1))], err[-1]))
    print("entry price diff engine-log USD: mean %.2f mean|.| %.2f ; exit: mean %.2f mean|.| %.2f" % (
        sum(ent_d) / m, sum(abs(x) for x in ent_d) / m, sum(exit_d) / m, sum(abs(x) for x in exit_d) / m))
    print("same-minute trades (closed at next bar open):", sum(1 for t in trades if t["c"] // 60 <= t["o"] // 60))
    lots = sum(t["lots"] for t in trades if t["pid"] in by_pid)
    d_ent = sum(t["dir"] * (by_pid[t["pid"]][5] - t["entry"]) for t in trades if t["pid"] in by_pid) / m
    d_exi = sum(t["dir"] * (t["exit"] - by_pid[t["pid"]][8]) for t in trades if t["pid"] in by_pid) / m
    print("direction-adjusted mean USD per trade: engine entry worse-than-log %.2f ; engine exit worse-than-log %.2f" % (d_ent, d_exi))
    print("implied (engine - log) GBP per lot: %.2f  (Phase 1 PH1 reported ~27.9 GBP/lot implied cost in the log)" % ((sum(xs) - sum(ys)) / lots))
    print("engine max drawdown on zero-cost replay, GBP-eq: %.1f" % (met["max_drawdown"] * F))
    print("ledger:", ledger_path, ledger.verify())


if __name__ == "__main__":
    main()
