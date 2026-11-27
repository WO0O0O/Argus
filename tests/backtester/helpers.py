"""Shared synthetic-data builders and test strategies (stdlib only)."""
import contextlib
import hashlib
import json
import os
import random
import tempfile
from unittest import mock
from array import array

from src.backtester import AccountSpec, Bars, CostModel, FillRules, Ledger, RunConfig

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
COINBASE = os.path.join(ROOT, "data", "raw", "coinbase_btcusd_1m.csv")


def bars_from(rows, t0=1_700_000_040, symbol="TEST"):
    """rows: (open, high, low, close); contiguous 60 s bars labelled by open time."""
    n = len(rows)
    return Bars(symbol, array("q", [t0 + 60 * i for i in range(n)]), [r[0] for r in rows], [r[1] for r in rows],
                [r[2] for r in rows], [r[3] for r in rows], [1.0] * n)


def flat(n, price=100.0, **kw):
    return bars_from([(price, price, price, price)] * n, **kw)


def random_walk(n, seed=7, start=20000.0, vol=0.0008, t0=1_700_000_040):
    rnd = random.Random(seed)
    rows, p = [], start
    for _ in range(n):
        o = p
        c = o * (1 + rnd.gauss(0, vol))
        hi = max(o, c) * (1 + abs(rnd.gauss(0, vol / 2)))
        lo = min(o, c) * (1 - abs(rnd.gauss(0, vol / 2)))
        rows.append((o, hi, lo, c))
        p = c
    return bars_from(rows, t0=t0)


def cfg(spread=0.0, commission_rate=0.0, commission_per_unit=0.0, fl=0.0, fs=0.0, stop_slip=0.0, gap_slip=0.0,
        balance=1_000_000.0, leverage=100.0, stop_out=50.0, netting=False, thr=1, touch=0.0, tick=0.01,
        scale=1.0, close_at_end=True, nbp=True):
    return RunConfig(
        symbol="TEST",
        costs=CostModel(spread=spread, commission_rate=commission_rate, commission_per_unit=commission_per_unit,
                        funding_long_per_hour=fl, funding_short_per_hour=fs, stop_slippage=stop_slip,
                        gap_slippage=gap_slip),
        account=AccountSpec(initial_balance=balance, leverage=leverage, stop_out_level=stop_out, netting=netting,
                            negative_balance_protection=nbp),
        fills=FillRules(tick_size=tick, limit_through_ticks=thr, touch_fill_fraction=touch),
        cost_scale=scale, close_at_end=close_at_end)


class TempLedger:
    def __init__(self):
        self._d = tempfile.TemporaryDirectory()
        self.ledger = Ledger(os.path.join(self._d.name, "ledger.jsonl"))
        self.path = self.ledger.path

    def cleanup(self):
        self._d.cleanup()


class Script:
    """Runs callables keyed by the index of the just-closed bar: {k: fn(ctx, view)}."""

    def __init__(self, actions):
        self.actions = actions

    def on_bar(self, view, ctx):
        fn = self.actions.get(view.n - 1)
        if fn:
            fn(ctx, view)


class SmaBreakout:
    """Deterministic causal rule used for prefix-invariance: market entries with SL/TP plus a resting limit."""

    def __init__(self, n=20, use_limit=True):
        self.n, self.use_limit = n, use_limit

    def on_bar(self, view, ctx):
        if view.n < self.n + 1:
            return
        w = view.window("close", self.n)
        m = sum(w) / self.n
        c = view.close()
        if ctx.positions() or ctx.pending_orders():
            return
        if c > m * 1.0004:
            ctx.market("buy", 0.5, sl=c * 0.998, tp=c * 1.003)
        elif c < m * 0.9996:
            ctx.market("sell", 0.5, sl=c * 1.002, tp=c * 0.997)
        elif self.use_limit and view.n % 7 == 0:
            ctx.limit("buy", 0.25, c * 0.9995, sl=c * 0.995, tp=c * 1.002, expire_bars=10)


@contextlib.contextmanager
def project_standin(tl, status="CONFIRMED", hid="test_pin_v1", start=1759276800, symbol="BTCUSDT",
                    write_record=True, write_anchor_file=True):
    """Make a TEMP ledger stand in for the project ledger: patches PROJECT_LEDGER_PATH, PROJECT_ANCHOR_PATH,
    PIN_HASH_RECORD_PATH and DEFAULT_PIN_PATH to temp files (never touches the real ones). Yields (pin, paths)."""
    from src.backtester import splits
    from src.backtester.ledger import write_anchor
    d = tempfile.mkdtemp()
    paths = {"pin": os.path.join(d, "holdout.json"), "record": os.path.join(d, "holdout_pin.sha256.txt"),
             "anchor": os.path.join(d, "ledger_anchor.txt")}
    with open(paths["pin"], "w") as fh:
        json.dump({"holdout_id": hid, "status": status, "symbol": symbol, "holdout_start_epoch": start,
                   "holdout_start_utc": "2025-10-01T00:00:00Z"}, fh)
    if write_record:
        with open(paths["pin"], "rb") as fh, open(paths["record"], "w") as out:
            out.write("sha256  %s\n" % hashlib.sha256(fh.read()).hexdigest())
    if write_anchor_file:
        write_anchor(tl.path, paths["anchor"])
    with mock.patch.object(splits, "PROJECT_LEDGER_PATH", tl.path), \
            mock.patch.object(splits, "PROJECT_ANCHOR_PATH", paths["anchor"]), \
            mock.patch.object(splits, "PIN_HASH_RECORD_PATH", paths["record"]), \
            mock.patch.object(splits, "DEFAULT_PIN_PATH", paths["pin"]):
        try:
            yield splits.load_pin(paths["pin"]), paths
        finally:
            import shutil
            shutil.rmtree(d, True)
