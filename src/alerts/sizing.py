"""Position sizing for an alert, from the stop backward (overview.md section 3). Pure functions; no I/O. Advisory only: it never places an order."""
import math

from . import constants as C


class SizingRefused(Exception):
    """The alert must not be issued; the message says why."""


def size_alert(entry_usd, stop_usd, risk_gbp=None, gbp_per_usd=C.GBP_PER_USD_DEFAULT, float_free_gbp=C.FLOAT_CAP_GBP,
               campaign_risk_used_gbp=0.0, contract=C.CONTRACT_SIZE_BTC_PER_LOT, lot_step=C.LOT_STEP, min_lot=C.MIN_LOT,
               leverage=C.LEVERAGE):
    """Return a dict with lots, risk, margin and notes. Raises SizingRefused if the invariants forbid the alert.

    risk_gbp defaults to the T1 probe budget. The risk is clipped so the campaign total never exceeds the ceiling, and the lots are clipped so the
    margin fits the free float. Lots round DOWN to the lot step."""
    for name, v in (("entry", entry_usd), ("stop", stop_usd), ("gbp_per_usd", gbp_per_usd), ("float_free", float_free_gbp)):
        if not isinstance(v, (int, float)) or isinstance(v, bool) or not math.isfinite(v) or v <= 0:
            raise SizingRefused("%s must be a positive number" % name)
    if stop_usd >= entry_usd:
        raise SizingRefused("the hard stop must be below the entry for a long")
    risk = C.TRANCHE_RISK_GBP[0] if risk_gbp is None else float(risk_gbp)
    if not math.isfinite(risk) or risk <= 0:
        raise SizingRefused("risk must be positive")
    room = C.CAMPAIGN_RISK_GBP - float(campaign_risk_used_gbp)
    if room <= 0:
        raise SizingRefused("the campaign risk ceiling (GBP %.0f) is already used" % C.CAMPAIGN_RISK_GBP)
    notes = []
    if risk > room:
        notes.append("risk clipped to the remaining campaign ceiling")
        risk = room
    dist = entry_usd - stop_usd
    qty = risk / (dist * gbp_per_usd)                                   # BTC
    margin_per_btc = entry_usd * gbp_per_usd / leverage
    max_qty = float_free_gbp / margin_per_btc
    if qty > max_qty:
        notes.append("size clipped to the free float margin")
        qty = max_qty
    lots = math.floor(qty / contract / lot_step + 1e-9) * lot_step
    if lots < min_lot - 1e-12:
        raise SizingRefused("the size would be below the minimum lot (%.2f); the stop is too wide for this risk" % min_lot)
    qty_real = lots * contract
    return {"lots": round(lots, 2), "qty_btc": qty_real, "risk_gbp": round(qty_real * dist * gbp_per_usd, 2),
            "margin_gbp": round(qty_real * margin_per_btc, 2), "stop_distance_usd": dist, "notional_usd": qty_real * entry_usd,
            "notes": notes}
