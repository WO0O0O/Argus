"""Loader and validator for config/quant_q2.json (Q2, D58): the pinned thresholds of the session clock, the size helper, the volume profile, the confluence score and the news clusters.
Pure standard library. A missing or malformed key raises ValueError (the app turns that into an error banner, never a silent default)."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
CONFIG_PATH = os.path.join(ROOT, "config", "quant_q2.json")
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
        c, s, p, f, n = raw["clock"], raw["sizing"], raw["profile"], raw["confluence"], raw["news_cluster"]
        cfg = {"version": raw.get("version"), "raw": raw}
        cfg["clock"] = {"window_days": _num(c, "default_window_days", 7, 365, True), "slots": [int(x) for x in c["slot_minutes_allowed"]], "z": _num(c, "z_multiple", 0.5, 10),
                        "weekend": [int(x) for x in c["weekend_weekdays_utc"]], "min_days": _num(c, "min_days_per_cell", 1, 365, True), "asia": [int(x) for x in c["asia_utc"]],
                        "funding": [int(x) for x in c["funding_utc"]]}
        cfg["sizing"] = {"atr_len": _num(s, "atr_len", 2, 100, True), "tfs": list(s["atr_tfs_allowed"]), "pct_days": _num(s, "percentile_days", 5, 90, True), "min_pct_days": _num(s, "min_percentile_days", 1, 90, True),
                         "max_mult": _num(s, "max_atr_mult", 0.1, 100), "max_points": _num(s, "max_points", 1, 1e9), "lot_step": _num(s, "lot_step", 0.0001, 10), "gbp_per_usd": _num(s, "gbp_per_usd", 0.1, 10),
                         "cap_gbp": _num(s, "display_campaign_cap_gbp", 1, 1e9), "cost_profile": str(s["cost_profile"])}
        cfg["profile"] = {"bins": _num(p, "bins", 10, 400, True), "lookbacks": [int(x) for x in p["lookbacks_days"]], "tf_by_lookback": dict((int(k), str(v)) for k, v in p["live_tf_by_lookback_days"].items()),
                          "va": _num(p, "value_area", 0.5, 0.95), "smooth": _num(p, "smooth_bins", 1, 15, True), "halfwidth": _num(p, "peak_halfwidth_bins", 1, 10, True), "hvn": _num(p, "hvn_ratio", 1.0, 10), "lvn": _num(p, "lvn_ratio", 0.0, 1.0)}
        cfg["confluence"] = {"w_poc": _num(f, "w_poc", 0, 10), "w_hvn": _num(f, "w_hvn", 0, 10), "high_min": _num(f, "high_min", 0, 20), "none_max": _num(f, "none_max", 0, 20), "study": f["study"]}
        st = f["study"]
        cfg["study"] = {"lookback": _num(st, "profile_lookback_days", 1, 60, True), "horizons": [int(x) for x in st["horizons_min"]], "primary_h": int(st["primary"]["horizon_min"]), "boot": _num(st["bootstrap"], "resamples", 50, 10000, True),
                        "seed": _num(st["bootstrap"], "seed", 0, 10 ** 9, True), "min_events": _num(st, "min_events_per_group", 1, 10000, True)}
        cfg["news"] = {"jaccard": _num(n, "jaccard_min", 0.05, 1.0), "window_h": _num(n, "window_hours", 1, 168), "min_len": _num(n, "min_word_len", 1, 10, True), "min_tokens": _num(n, "min_tokens", 1, 20, True),
                       "num_words": _num(n, "number_min_shared_words", 0, 10, True), "stop": frozenset(str(w) for w in n["stopwords"])}
    except KeyError as ex:
        raise ValueError("config key missing: %s" % ex)
    except (TypeError, AttributeError) as ex:
        raise ValueError("config malformed: %s" % ex)
    if cfg["confluence"]["none_max"] >= cfg["confluence"]["high_min"]:
        raise ValueError("confluence none_max must be below high_min")
    return cfg
