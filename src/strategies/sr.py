"""Adapter from complete higher-timeframe bars to the unmodified scripts/sr_channels.py port.

The port is imported by file path (scripts/ is not a package) and is NEVER edited. It is UNVALIDATED against TradingView.
The channel state at the latest bar is recomputed from a window of the last SR_WINDOW bars (the port's state at bar i depends
only on pivots detected in the last 290 bars and on the last 300 highs/lows at the latest pivot event, so a long enough window
reproduces the full-history state; tests/strategies compares the two). The result is memoised by a digest of the window's
highs and lows: a pure function of its inputs, so the cache carries no information between runs that the inputs do not.
"""
import hashlib
import importlib.util
import os
import struct

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SR_PATH = os.path.join(_ROOT, "scripts", "sr_channels.py")
SR_WINDOW = 800
MIN_GAP = 0.001   # a resistance counts only if its lower edge is at least 0.1% above the reference price

_mod = None
_cache = {}


def _sr():
    global _mod
    if _mod is None:
        spec = importlib.util.spec_from_file_location("sr_channels_port", SR_PATH)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _mod = m
    return _mod


def latest_channels(highs, lows):
    """Channel state ((top, bottom, strength), ...) at the last of the given bars, or None if not valid yet."""
    n = len(highs)
    if n != len(lows):
        raise ValueError("highs and lows differ in length")
    key = hashlib.blake2b(struct.pack("<%dd" % (2 * n), *highs, *lows), digest_size=16).digest()
    if key in _cache:
        return _cache[key]
    st = _sr().compute(list(highs), list(lows))
    out = st[-1] if st else None
    _cache[key] = out
    return out


def channels_from_bars(bars, window=SR_WINDOW):
    """bars: ClosedBars.bars tuples (t, o, h, l, c, v). Uses at most the last `window` bars."""
    w = bars[-window:]
    return latest_channels([b[2] for b in w], [b[3] for b in w])


def nearest_resistance(channels, ref_price, min_gap=MIN_GAP):
    """Lower edge of the nearest channel whose lower edge is >= ref_price*(1+min_gap); None if there is none."""
    if not channels:
        return None
    floor = ref_price * (1.0 + min_gap)
    cands = [c[1] for c in channels if c[1] >= floor]
    return min(cands) if cands else None
