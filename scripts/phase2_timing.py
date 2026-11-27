"""Timing run: 1 year of Binance 1m BTCUSDT through the engine with a simple causal test strategy.
Usage: python3 -I scripts/phase2_timing.py [YEAR]     (writes to a temp ledger, not the project ledger)"""
import os
import sys
import tempfile
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.backtester import AccountSpec, CostModel, Ledger, RunConfig, concat, load_csv, run  # noqa: E402


class Sma:
    def on_bar(self, view, ctx):
        if view.n < 61 or ctx.positions():
            return
        w = view.window("close", 60)
        m = sum(w) / 60
        c = view.close()
        if c > m * 1.001:
            ctx.market("buy", 0.1, sl=c * 0.995, tp=c * 1.004)
        elif c < m * 0.999:
            ctx.market("sell", 0.1, sl=c * 1.005, tp=c * 0.996)


year = sys.argv[1] if len(sys.argv) > 1 else "2023"
d = os.path.join(ROOT, "data", "raw", "binance")
t0 = time.time()
parts = [load_csv(os.path.join(d, "BTCUSDT_1m_%s-%02d.csv" % (year, m)), "BTCUSDT") for m in range(1, 13)]
bars = concat("BTCUSDT", parts)
t1 = time.time()
cfg = RunConfig("BTCUSDT", CostModel(spread=10.0, commission_rate=1e-4, funding_long_per_hour=1e-5,
                                     funding_short_per_hour=1e-5, stop_slippage=5.0, gap_slippage=10.0),
                AccountSpec(initial_balance=100000.0, leverage=10.0))
with tempfile.TemporaryDirectory() as td:
    led = Ledger(os.path.join(td, "l.jsonl"))
    res, met, rec = run(bars, Sma(), cfg, led, "timing_sma@v0", {})
t2 = time.time()
print("year", year, "bars", len(bars), "gaps", len(bars.gaps()))
print("load+concat %.2fs" % (t1 - t0), "| hash+run+metrics+ledger %.2fs" % (t2 - t1))
print("trades", met["n_trades"], "net_pnl %.1f" % met["net_pnl"], "stop_outs", met["stop_outs"], "rejected", met["rejected_orders"])
print("result_hash", rec["result_hash"])   # added in Job N so the hash is recorded by the script
print("us per bar: %.2f" % ((t2 - t1) / len(bars) * 1e6))
