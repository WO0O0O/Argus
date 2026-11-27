"""Mechanical regime rules RG1..RG5 (docs/research/R7_regime_strategies.md section 3), declared BEFORE testing.

`RegimeTracker` is fed COMPLETED daily closes in order, one at a time, and exposes the flags as of the last completed day. A strategy
deciding on day D therefore uses only closes up to D-1. Pure functions of the closes: no I/O, no clock. Rules are fixed, not tuned.

  RG1  last close above the 100-day simple average
  RG2  20-day EMA above 50-day EMA
  RG3  daily MACD(12,26,9) histogram above zero
  RG4  30-day realised volatility (daily returns) below the median of its own last 365 values (needs 200)
  RG5  not a bear market: the 90-day return is not below -20 percent
  none always true
A flag is None while there is not enough history; the strategy treats None as "regime not confirmed" and does not trade.
"""
import math
from collections import deque

RULES = ("none", "RG1", "RG2", "RG3", "RG4", "RG5")


def _ema_step(prev, v, n):
    k = 2.0 / (n + 1)
    return v if prev is None else prev + k * (v - prev)


class RegimeTracker:
    def __init__(self):
        self.closes = []
        self._e = {12: None, 26: None, 20: None, 50: None}
        self._sig = None
        self._macd = None
        self._vol = deque(maxlen=365)
        self.flags = {r: (True if r == "none" else None) for r in RULES}

    def push(self, close):
        c = self.closes
        c.append(close)
        j = len(c) - 1
        for n in self._e:
            self._e[n] = _ema_step(self._e[n], close, n)
        self._macd = self._e[12] - self._e[26]
        self._sig = _ema_step(self._sig, self._macd, 9)
        f = self.flags
        f["RG1"] = (close > sum(c[j - 99:j + 1]) / 100.0) if j >= 99 else None
        f["RG2"] = (self._e[20] > self._e[50]) if j >= 50 else None
        f["RG3"] = ((self._macd - self._sig) > 0) if j >= 35 else None
        vol = None
        if j >= 30:
            w = [c[i] / c[i - 1] - 1.0 for i in range(j - 29, j + 1)]
            m = sum(w) / 30.0
            vol = math.sqrt(sum((x - m) ** 2 for x in w) / 29.0)
            self._vol.append(vol)
        hist = list(self._vol)
        if vol is not None and len(hist) >= 200:
            f["RG4"] = vol < sorted(hist)[len(hist) // 2]
        else:
            f["RG4"] = None if len(hist) < 200 else False
        f["RG5"] = (c[j] / c[j - 90] - 1.0 >= -0.20) if j >= 90 else None
        return dict(f)

    def ok(self, rule):
        """True only if the rule is confirmed true. 'none' is always true; an undefined flag is not a green light."""
        if rule not in RULES:
            raise ValueError("unknown regime rule %r" % rule)
        return self.flags[rule] is True
