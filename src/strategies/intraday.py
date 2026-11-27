"""Intraday rule (docs/phase3/preregistration_v2.md C7). Pure functions of `now` (epoch seconds, UTC).

ctx.now is the time the NEXT order would fill (the open of the next bar). ASSUMPTION B1/N1: cutoffs are placeholders.
"""
ENTRY_CUTOFF_H = 18
FRIDAY_CUTOFF_H = 12
FLAT_H = 20


def weekday(now):
    """Monday = 0 .. Sunday = 6 (1970-01-01 was a Thursday)."""
    return (now // 86400 + 3) % 7


def entry_allowed(now, cutoff_h=ENTRY_CUTOFF_H, friday_h=FRIDAY_CUTOFF_H):
    wd, sod = weekday(now), now % 86400
    if wd >= 5 or sod >= cutoff_h * 3600:
        return False
    return not (wd == 4 and sod >= friday_h * 3600)


def must_flatten(now, entry_day, flat_h=FLAT_H):
    """True from the flat time on, or as soon as the UTC date differs from the entry date (a data hole must not carry a position)."""
    return now // 86400 != entry_day or now % 86400 >= flat_h * 3600
