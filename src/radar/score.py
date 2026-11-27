"""Channel score. Deterministic, symmetric (a support and a resistance of the same shape score the same), and deliberately simple. Judgement weights, NOT fitted to any outcome.

  base       = TF_WEIGHT[tf] * min(pivots, PIVOT_CAP)
  confluence = CONFLUENCE_FACTOR * sum of TF_WEIGHT[other] over every OTHER timeframe that has at least one channel overlapping this one
  score      = base + confluence
  tier       = the highest tier whose threshold the score reaches (TIERS)

TF_WEIGHT 1D 1 < 5D 2 < 1W 3 < 1M 5 < 1Y 8 (the owner: bigger timeframe, stronger level). `pivots` is the number of confirmed pivots inside the channel (more touches of the level = stronger),
capped so one crowded channel cannot dominate. Overlap means the two price bands intersect (top_a >= bottom_b and top_b >= bottom_a). The tier thresholds were set from
the SCORE distribution on development data (so that no tier is empty), before any outcome was computed. Research-safe module.
"""
from collections import namedtuple

TF_WEIGHT = {"1D": 1, "5D": 2, "1W": 3, "1M": 5, "1Y": 8}
PIVOT_CAP = 4
CONFLUENCE_FACTOR = 0.5
TIERS = ((12.0, "MAJOR"), (8.0, "STRONG"), (4.0, "MODERATE"), (0.0, "WEAK"))
TIER_ORDER = ("WEAK", "MODERATE", "STRONG", "MAJOR")

Scored = namedtuple("Scored", "tf top bottom strength pivots touches last_pivot_ts calc_ts base confluence score tier")


def tier_of(score):
    for thr, name in TIERS:
        if score >= thr:
            return name
    return "WEAK"


def overlaps(a_top, a_bottom, b_top, b_bottom):
    return a_top >= b_bottom and b_top >= a_bottom


def score_channels(channels):
    """channels: flat list of radar.channels.Channel across timeframes. Returns a list of Scored in the same order."""
    out = []
    for c in channels:
        base = TF_WEIGHT[c.tf] * min(c.pivots, PIVOT_CAP)
        others = {o.tf for o in channels if o.tf != c.tf and overlaps(c.top, c.bottom, o.top, o.bottom)}
        conf = CONFLUENCE_FACTOR * sum(TF_WEIGHT[t] for t in others)
        s = float(base) + conf
        out.append(Scored(c.tf, c.top, c.bottom, c.strength, c.pivots, c.touches, c.last_pivot_ts, c.calc_ts, float(base), conf, s, tier_of(s)))
    return out


def side(ch, price):
    """'support' when the whole channel is below price, 'resistance' when above, 'inside' when price is within it."""
    if price > ch.top:
        return "support"
    if price < ch.bottom:
        return "resistance"
    return "inside"
