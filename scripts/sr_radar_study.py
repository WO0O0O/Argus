#!/usr/bin/env python3
"""EXPLORATORY, DESCRIPTIVE study of channel edge touches on DEVELOPMENT data only (before 2025-10-01). Spends NO ledger trial and never reads the sealed holdout or the live cache.

    python3 -I scripts/sr_radar_study.py            (about a minute; writes docs/research/sr_radar_study.json and prints the tables)

Method and limits: src/radar/study.py (docstring) and docs/SR_RADAR.md. Output is deterministic (fixed seed).
"""
import json
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.radar import study   # noqa: E402

OUT = os.path.join(ROOT, "docs", "research", "sr_radar_study.json")
TIER_ORDER = ("WEAK", "MODERATE", "STRONG", "MAJOR")
MIN_N = 30            # fewer real events than this: UNTESTABLE, reported but never interpreted (marked * in the tables)


def table(res, scope):
    rows = [("all events", ("all", "all", scope))] + [("tier " + t, ("tier", t, scope)) for t in TIER_ORDER]
    if scope == "all":
        rows += [("timeframe " + t, ("tf", t, "all")) for t in ("1D", "5D", "1W", "1M", "1Y")] + [("support (long)", ("side", "support", "all")), ("resistance (short)", ("side", "resistance", "all"))]
    lines = []
    for h in study.HORIZONS:
        lines.append("  forward move %d min (bps, in the bounce direction; excess = real minus matched random levels)" % h)
        lines.append("  %-20s %7s %7s %9s %9s %9s %17s %8s" % ("group", "n real", "n ctrl", "real mean", "ctrl mean", "excess", "95% CI", "pos pp"))
        for name, g in rows:
            c = res["cells"].get((g, h))
            if not c or not c["stats"]:
                lines.append("  %-20s %7s" % (name, 0))
                continue
            s, ci = c["stats"], c.get("excess_bps_ci95")
            lines.append("  %-20s %7s %7d %9.2f %9.2f %9.2f %17s %8.1f" % (name, ("%d*" % c["n_real"]) if c["n_real"] < MIN_N else str(c["n_real"]), c["n_ctrl"], s["real_mean_bps"], s["ctrl_mean_bps"], s["excess_bps"],
                                                                      ("[%.1f, %.1f]" % tuple(ci)) if ci else "n/a", s["excess_pos"] * 100))
        lines.append("")
    lines.append("  * fewer than %d real events: UNTESTABLE (the interval is not meaningful)." % MIN_N)
    return "\n".join(lines)


def main():
    t0 = time.time()
    d = os.path.join(ROOT, "data", "raw", "binance")
    daily, mins = study.load_dev(d)
    print("EXPLORATORY study, development data only: %d daily candles, %d minute bars, last bar %s UTC (cutoff %s)" % (
        len(daily), len(mins["ts"]), time.strftime("%Y-%m-%d %H:%M", time.gmtime(mins["ts"][-1])), time.strftime("%Y-%m-%d", time.gmtime(study.CUTOFF_TS))))
    assert mins["ts"][-1] < study.CUTOFF_TS
    res = study.run_study(daily, mins)
    print("events: %s; days with channels: %d; seconds: %.0f\n" % (res["events"], res["days_used"], time.time() - t0))
    print("ALL HOURS\n" + table(res, "all"))
    print("NON-ASIA ONLY (08:00-24:00 UTC)\n" + table(res, "non_asia"))
    out = {"label": "EXPLORATORY", "data": "development only, before 2025-10-01", "events": res["events"], "days_used": res["days_used"], "seed": study.SEED, "bootstrap": study.BOOT,
           "k_controls": study.K_CONTROLS, "horizons_min": list(study.HORIZONS), "min_n_for_interpretation": MIN_N,
           "cells": [{"group": list(g), "horizon_min": h, "untestable": c["n_real"] < MIN_N, **c} for (g, h), c in sorted(res["cells"].items(), key=lambda kv: (kv[0][0], kv[0][1]))]}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as fh:
        json.dump(out, fh, indent=1, allow_nan=False)
    print("wrote", os.path.relpath(OUT, ROOT))


if __name__ == "__main__":
    main()
