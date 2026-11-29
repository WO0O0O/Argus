"""Loader and validator for config/quant_q3.json (Q3, D59): the pinned parameters of the regime forecast, the intraday momentum test and the strategy x regime grid.
Pure standard library. A missing or malformed key raises ValueError (the app turns that into an error banner, never a silent default)."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_PATH = os.path.join(ROOT, "config", "quant_q3.json")
LABEL = "In-sample, not proven"


def _num(sec, key, lo, hi, integer=False):
    v = sec[key]
    if isinstance(v, bool) or not isinstance(v, (int, float)) or not (lo <= v <= hi) or (integer and int(v) != v):
        raise ValueError("config %s must be a %snumber from %s to %s" % (key, "whole " if integer else "", lo, hi))
    return int(v) if integer else float(v)


def load(path=CONFIG_PATH):
    with open(path) as fh:
        raw = json.load(fh)
    try:
        b, f, m, g = raw["bootstrap"], raw["forecast"], raw["momentum"], raw["grid"]
        cal, conv = f["calibration"], f["convergence"]
        tr, vw, bo, cm = m["timing_rule"], g["vwap_reversion"], g["breakout"], g["common"]
        cfg = {"version": raw.get("version"), "raw": raw}
        cfg["boot"] = {"resamples": _num(b, "resamples", 50, 10000, True), "seed": _num(b, "seed", 0, 10 ** 9, True), "min_n": _num(b, "min_n", 1, 10000, True)}
        cfg["forecast"] = {"horizons": [int(x) for x in f["horizons_h"]], "path_hours": _num(f, "path_hours", 1, 200, True), "tv_max": _num(conv, "tv_max", 1e-6, 0.5), "max_hours": _num(conv, "max_hours", 10, 100000, True),
                           "cal_h": _num(cal, "horizon_h", 1, 48, True), "min_fit_days": _num(cal, "min_fit_days", 1, 365, True), "bins": _num(cal["reliability"], "bins", 2, 50, True)}
        cfg["momentum"] = {"bar": _num(m, "bar_minutes", 1, 60, True), "cost_bps": _num(tr, "cost_bps_per_side", 0, 100)}
        cfg["grid"] = {"cost_bps": _num(g, "cost_bps_per_side", 0, 100), "min_n": _num(g, "min_n", 1, 10000, True), "clip_r": _num(g["colour"], "clip_r", 0.01, 100),
                       "session": [int(x) for x in cm["session_utc"]],
                       "vwap": {"entry_sigma": _num(vw, "entry_sigma", 0.1, 10), "stop_atr": _num(vw, "stop_atr", 0.1, 20), "atr_len": _num(vw, "atr_len", 2, 100, True), "bars": _num(vw, "time_stop_bars", 1, 200, True)},
                       "breakout": {"target_r": _num(bo, "target_r", 0.1, 20), "min_stop_atr": _num(bo, "min_stop_atr", 0.0, 20)}}
        if len(cfg["grid"]["session"]) != 2 or not (0 <= cfg["grid"]["session"][0] < cfg["grid"]["session"][1] <= 24):
            raise ValueError("config session_utc must be [start hour, end hour]")
        if cfg["forecast"]["horizons"] != sorted(set(cfg["forecast"]["horizons"])) or not cfg["forecast"]["horizons"] or cfg["forecast"]["horizons"][0] < 1:
            raise ValueError("config horizons_h must be ascending whole hours")
        cfg["demo_cost_bps_round_trip"] = 2.0 * cfg["grid"]["cost_bps"]
    except KeyError as ex:
        raise ValueError("config key missing: %s" % ex)
    except (TypeError, AttributeError) as ex:
        raise ValueError("config malformed: %s" % ex)
    return cfg
