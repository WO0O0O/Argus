"""The allowed windows of the replay (work order 9, D54, D55). Pure functions, no I/O.

SEALED holdout (docs/phase2/holdout.json, 2025-10-01 to 2026-09-30 inclusive): no candle from it is ever served, computed on or stored by replay code.
Allowed: [MIN_TS, SEAL_START) and [SEAL_END, now). Everything here works on half-open second ranges [start, end).
"""
SEAL_START = 1759276800        # 2025-10-01T00:00:00Z (equals holdout_start_epoch in docs/phase2/holdout.json, tested)
SEAL_END = 1790812800          # 2026-10-01T00:00:00Z (the first live-data second; equals app.candles.FLOOR_TS, tested)
MIN_TS = 1727740800            # 2024-10-01T00:00:00Z: the earliest replayable candle (the owner: about the last 2 years)
TF_SECONDS = {"1m": 60, "5m": 300, "15m": 900, "1h": 3600, "4h": 14400, "1d": 86400}
MAX_BARS = 1500                # bars per request
MAX_MINUTES = 100800          # 1m source rows per request (70 days); a 1d request is at most 70 bars, 4h 420, and the uncached-day fetch budget (store.MAX_FETCH_DAYS) always covers it


class RangeError(ValueError):
    """A requested range or instant that replay must refuse (a 400 at the endpoint)."""


def in_sealed(ts):
    return SEAL_START <= ts < SEAL_END


def overlaps_sealed(start, end):
    """True if the half-open range [start, end) touches the sealed window."""
    return start < SEAL_END and end > SEAL_START


def max_span_bars(tf):
    return min(MAX_BARS, MAX_MINUTES * 60 // TF_SECONDS[tf])


def check_range(start, end, tf, now):
    """Validate a candle request. Returns (start, end_clamped, clamped_flag). Raises RangeError with a message that says what to change."""
    if tf not in TF_SECONDS:
        raise RangeError("tf must be one of %s" % ", ".join(TF_SECONDS))
    if not (isinstance(start, int) and isinstance(end, int)) or isinstance(start, bool) or isinstance(end, bool):
        raise RangeError("start and end must be whole unix seconds")
    if start < MIN_TS:
        raise RangeError("start is before 2024-10-01 (the replay window begins there)")
    if end <= start:
        raise RangeError("end must be after start")
    if overlaps_sealed(start, end):
        raise RangeError("the range overlaps the sealed holdout 2025-10-01 to 2026-09-30, which replay never serves; use a range before 2025-10-01 or from 2026-10-01")
    if start >= now:
        raise RangeError("start is in the future")
    clamped = False
    if end > now:
        end, clamped = int(now), True
    if (end - start) > max_span_bars(tf) * TF_SECONDS[tf]:
        raise RangeError("span too large: at most %d bars of %s per request" % (max_span_bars(tf), tf))
    return start, end, clamped


def check_asof(asof, now):
    """Validate a channels request instant. An instant inside the sealed window is refused; asof == SEAL_START is allowed (it needs data before it only)."""
    if not isinstance(asof, int) or isinstance(asof, bool):
        raise RangeError("asof must be whole unix seconds")
    if asof < MIN_TS:
        raise RangeError("asof is before 2024-10-01 (the replay window begins there)")
    if SEAL_START < asof < SEAL_END:
        raise RangeError("asof is inside the sealed holdout 2025-10-01 to 2026-09-30, which replay never serves")
    if asof > now:
        raise RangeError("asof is in the future")
    return asof
