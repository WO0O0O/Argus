"""Acceptance test B: peeking is impossible through the API; close[t] cannot trade at close[t]."""
import unittest

from src.backtester import LookAheadError, simulate
from .helpers import Script, cfg, flat, random_walk, bars_from


class TestLookahead(unittest.TestCase):
    def test_negative_lag_and_overlong_window_raise(self):
        seen = {}

        def probe(ctx, view):
            for name, fn in (("neg_close", lambda: view.close(-1)), ("neg_field", lambda: view.field("high", -3)),
                             ("neg_ts", lambda: view.ts(-1)), ("zero_window", lambda: view.window("close", 0))):
                try:
                    fn()
                    seen[name] = "NO ERROR"
                except LookAheadError:
                    seen[name] = "LookAheadError"
            for name, fn in (("long_window", lambda: view.window("close", view.n + 1)),
                             ("long_lag", lambda: view.close(view.n))):
                try:
                    fn()
                    seen[name] = "NO ERROR"
                except IndexError:
                    seen[name] = "IndexError"

        simulate(random_walk(50), Script({10: probe}), cfg())
        self.assertEqual(seen, {"neg_close": "LookAheadError", "neg_field": "LookAheadError",
                                "neg_ts": "LookAheadError", "zero_window": "LookAheadError",
                                "long_window": "IndexError", "long_lag": "IndexError"})

    def test_view_is_read_only(self):
        def attack(ctx, view):
            with self.assertRaises(AttributeError):
                view._n = 10 ** 9
            with self.assertRaises(AttributeError):
                view.n = 5
            with self.assertRaises(AttributeError):
                ctx.now = 0
        simulate(random_walk(30), Script({5: attack}), cfg())

    def test_view_never_exposes_last_closed_bar_plus_one(self):
        bars = random_walk(100)
        lasts = []

        def rec(ctx, view):
            lasts.append((view.n, view.last_ts, view.close(0), view.window("close", view.n)[-1]))
        sc = Script({k: rec for k in range(100)})
        simulate(bars, sc, cfg())
        for n, lt, c0, wl in lasts:
            self.assertEqual(lt, bars.ts[n - 1])
            self.assertEqual(c0, bars.close[n - 1])
            self.assertEqual(wl, bars.close[n - 1])

    def test_resampled_has_only_complete_buckets(self):
        bars = random_walk(400, t0=1_700_000_040)
        res = []

        def rec(ctx, view):
            res.append((view.last_ts + 60, view.resampled(5, 3)))
        simulate(bars, Script({k: rec for k in range(60, 400, 7)}), cfg())
        for now, bs in res:
            for b in bs:
                self.assertLessEqual(b[0] + 300, now, "partial higher-timeframe bar leaked")
            self.assertEqual(len(bs), 3)

    def test_market_order_fills_at_next_open_never_at_signal_close(self):
        # open[t+1] deliberately differs from close[t] (random_walk bars are continuous so would not discriminate)
        bars = bars_from([(100.0 + i, 102.0 + i, 99.0 + i, 100.5 + i + (0.7 if i % 2 else -0.7)) for i in range(300)])
        h = 1.5
        fired = []

        def go(ctx, view):
            fired.append(view.n - 1)
            ctx.market("buy", 1.0)
        r = simulate(bars, Script({100: go, 150: lambda c, v: c.close()}), cfg(spread=2 * h))
        entry = [f for f in r.fills if f[8] == "entry"][0]
        self.assertEqual(entry[0], 101)                       # bar index t+1
        self.assertEqual(entry[1], bars.ts[101])              # open time of t+1
        self.assertAlmostEqual(entry[7], bars.open[101] + h)  # open[t+1] + half spread
        self.assertNotAlmostEqual(entry[7], bars.close[100] + h)

    def test_price_argument_to_market_is_rejected(self):
        def bad(ctx, view):
            ctx.market("buy", 1.0, price=view.close())
        with self.assertRaises(TypeError):
            simulate(random_walk(20), Script({5: bad}), cfg())

    def test_every_market_fill_is_exactly_one_bar_after_signal(self):
        from .helpers import SmaBreakout
        bars = random_walk(2500, seed=21)
        r = simulate(bars, SmaBreakout(use_limit=False), cfg(spread=2.0))
        subs = {s[1]: s for s in r.submissions if s[2] == "market" and not s[8]}
        n_checked = 0
        for f in r.fills:
            if f[8] == "entry" and f[2] in subs:
                self.assertEqual(f[0], subs[f[2]][0] + 1)
                n_checked += 1
        self.assertGreater(n_checked, 20)

    def test_one_bar_delay_of_decision_moves_fill_by_exactly_one_bar(self):
        bars = random_walk(200, seed=9)
        r1 = simulate(bars, Script({50: lambda c, v: c.market("buy", 1)}), cfg())
        r2 = simulate(bars, Script({51: lambda c, v: c.market("buy", 1)}), cfg())
        e1 = [f for f in r1.fills if f[8] == "entry"][0]
        e2 = [f for f in r2.fills if f[8] == "entry"][0]
        self.assertEqual(e2[0] - e1[0], 1)
        self.assertEqual(e1[7], bars.open[51])
        self.assertEqual(e2[7], bars.open[52])


if __name__ == "__main__":
    unittest.main()
