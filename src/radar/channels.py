"""Multi-timeframe support/resistance channels. Wraps scripts/sr_channels.py (the stdlib port of LonesomeTheBlue, UNVALIDATED against TradingView) without changing it.

Per-timeframe parameters (documented in docs/SR_RADAR.md, chosen BEFORE any outcome was looked at, from the number of pivots and the warm-up on development candles only):

  tf   pivot period (bars each side)   range window (bars)   loopback (bars)   why
  1D   10                               300                   290               TradingView defaults, the settings the owner used
  5D   8                                120                   120               default 10/300/290 would only start in 2022 on 2018-2025 data; 8 bars = 40 days each side
  1W   6                                80                    80                6 weeks each side (about 1.4 months); 80 weeks (1.5 years) of memory
  1M   3                                24                    48                10 monthly bars each side leaves 0 valid bars on the 93 development months; 3 months each side
  1Y   1                                3                     6                 only 7 closed years of dev data (2018-2024): 1 year each side, thin by nature

`range window` is the pine `ta.highest(300)/ta.lowest(300)` window that sizes the maximum channel width (5% of it); `loopback` is pivot memory and the strength-count window.
The maximum width stays 5%, minimum strength 1 and maximum 6 channels per timeframe (the TradingView defaults).

Every channel carries details computed here (not in the port) at the candle where its state was last recalculated:
  pivots       number of confirmed pivot values inside [bottom, top] (the port's strength is 20 per pivot plus bar touches; this is the pivot part alone)
  touches      candles within the loopback whose high-low range overlapped the channel when it was calculated
  last_pivot_ts  start of the most recent pivot candle inside the channel
  calc_ts      the moment the channel state was calculated (close of the candle that confirmed the latest pivot)
Research-safe module: no network, no cache.
"""
import importlib.util
import os
from bisect import bisect_right
from collections import namedtuple

from . import candles as cd

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
SR_PATH = os.path.join(ROOT, "scripts", "sr_channels.py")

PARAMS = {
    "1D": {"prd": 10, "width_bars": 300, "loopback": 290},
    "5D": {"prd": 8, "width_bars": 120, "loopback": 120},
    "1W": {"prd": 6, "width_bars": 80, "loopback": 80},
    "1M": {"prd": 3, "width_bars": 24, "loopback": 48},
    "1Y": {"prd": 1, "width_bars": 3, "loopback": 6},
}
COMMON = {"chan_w": 5, "minstrength": 1, "maxnumsr": 6}

Channel = namedtuple("Channel", "tf top bottom strength pivots touches last_pivot_ts calc_ts")

_port = None


def port():
    """The scripts/sr_channels.py module, loaded by path (scripts/ is not a package)."""
    global _port
    if _port is None:
        spec = importlib.util.spec_from_file_location("sr_channels_port", SR_PATH)
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        _port = m
    return _port


class TfSeries:
    """The channel state of one timeframe after each CLOSED candle. `at(t)` is the state a trader could know at time t (candles with closes_at <= t only)."""

    def __init__(self, tf, cs, per_candle):
        self.tf, self.candles, self.states = tf, cs, per_candle
        self._closes = [c[5] for c in cs]

    def at(self, t):
        k = bisect_right(self._closes, t) - 1
        return self.states[k] if k >= 0 else ()

    def latest(self):
        return self.states[-1] if self.states else ()


TV_DEFAULTS = {tf: {"prd": 10, "width_bars": 300, "loopback": 290} for tf in PARAMS}      # the indicator's own defaults, for the TradingView comparison (sr_radar.py --channels --tv-defaults)


def analyse(cs, tf, params=None):
    """cs: closed candles of one timeframe (start, o, h, l, c, closes_at). Returns a TfSeries (state per candle; () before warm-up).
    The params argument replaces the per-timeframe table (used only for the TradingView comparison)."""
    sr, p = port(), (params or PARAMS)[tf]
    highs, lows = [c[2] for c in cs], [c[3] for c in cs]
    states, dbg = sr.compute(highs, lows, prd=p["prd"], chan_w=COMMON["chan_w"], minstrength=COMMON["minstrength"], maxnumsr=COMMON["maxnumsr"],
                             loopback=p["loopback"], width_bars=p["width_bars"], debug=True)
    ev = {bar: pivs for bar, pivs in dbg}
    per, cur = [], ()
    for i, st in enumerate(states):
        if st is None:
            per.append(())
            continue
        if i in ev:                                     # the port's state only changes at a pivot event; details are recomputed exactly then
            cur = _details(tf, cs, highs, lows, i, st, ev[i], p)
        per.append(cur)
    return TfSeries(tf, cs, per)


def _details(tf, cs, highs, lows, i, st, pivs, p):
    first = max(0, i - p["loopback"])
    out = []
    for top, bottom, strength in st:
        inside = [loc for val, loc in pivs if bottom <= val <= top]
        last_loc = max(inside) if inside else None
        touches = sum(1 for k in range(first, i + 1) if lows[k] <= top and highs[k] >= bottom)
        last_ts = cs[last_loc - p["prd"]][0] if last_loc is not None else cs[i][0]
        out.append(Channel(tf, top, bottom, strength, len(inside), touches, last_ts, cs[i][5]))
    return tuple(out)


def analyse_all(daily, tfs=cd.TIMEFRAMES, params=None):
    """daily: closed daily rows (day_start, o, h, l, c). Returns {tf: TfSeries}."""
    return {tf: analyse(cd.build(daily, tf), tf, params) for tf in tfs}


def channels_at(series, t):
    """All channels (every timeframe) known at time t, as a flat list (unscored)."""
    out = []
    for tf in cd.TIMEFRAMES:
        s = series.get(tf)
        if s is not None:
            out.extend(s.at(t))
    return out
