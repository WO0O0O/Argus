"""Acceptance test A: prefix invariance, plus the leak detector must flag an introspecting cheat."""
import os
import unittest

from src.backtester import load_csv, prefix_invariance
from .helpers import COINBASE, SmaBreakout, cfg, random_walk


class Cheat:
    """Peeks at the next bar through private attributes (what the API forbids). Must be flagged."""

    def on_bar(self, view, ctx):
        n = view._n
        if n < 3:
            return
        try:
            nxt = view._f["close"][n]       # the FUTURE bar
        except IndexError:
            nxt = view._f["close"][n - 1]
        if not ctx.positions() and nxt > view.close() * 1.0005:
            ctx.market("buy", 1.0)
        elif ctx.positions() and nxt < view.close():
            ctx.close()


class TestPrefixInvariance(unittest.TestCase):
    def test_synthetic_random_walk(self):
        bars = random_walk(3000, seed=11)
        for netting in (False, True):
            rep = prefix_invariance(bars, lambda: SmaBreakout(), cfg(spread=2.0, commission_rate=1e-4, fl=1e-5,
                                                                      fs=1e-5, stop_slip=1.0, gap_slip=2.0,
                                                                      netting=netting),
                                    [400, 1234, 2000, 2999])
            self.assertTrue(rep["ok"], rep["problems"])

    @unittest.skipUnless(os.path.exists(COINBASE), "needs data/raw/coinbase_btcusd_1m.csv (download with scripts/fetch_public_data.py)")
    def test_real_coinbase_slice(self):
        full = load_csv(COINBASE, "BTCUSD")
        bars = full.slice(20000, 26000)
        rep = prefix_invariance(bars, lambda: SmaBreakout(30), cfg(spread=15.0, commission_rate=2e-4, fl=2e-5,
                                                                    fs=2e-5, stop_slip=5.0, gap_slip=10.0),
                                [1000, 3333, 5999])
        self.assertTrue(rep["ok"], rep["problems"])

    def test_strategy_actually_trades(self):
        from src.backtester import simulate
        r = simulate(random_walk(3000, seed=11), SmaBreakout(), cfg(spread=2.0))
        self.assertGreater(len(r.trades), 10)

    def test_checker_flags_introspecting_cheat(self):
        bars = random_walk(1500, seed=3)
        rep = prefix_invariance(bars, Cheat, cfg(spread=0.0), [700, 1100])
        self.assertFalse(rep["ok"], "cheat canary must be flagged by the prefix check")


if __name__ == "__main__":
    unittest.main()
