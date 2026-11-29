"""Q3 stored results (decision D59): runs the forecast, momentum and grid studies on the allowed year and writes docs/q3/q3_results.json, the same way the Q2 confluence study is stored.
Deterministic: fixed config (config/quant_q3.json), fixed window (2024-10-01 to 2025-09-30), seeded bootstrap, no timestamps, sorted keys, so running it twice gives the same bytes.
Reads candles only through the ReplayStore (the sealed year is never opened). Run: python3 -B -I scripts/q3_results.py [--out PATH]
Live-side context tool, not research (listed in NOT_RESEARCH in tests/radar/test_separation.py). "In-sample, not proven"; nothing is written to the trial ledger."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.quant import QuantView   # noqa: E402

OUT = os.path.join(ROOT, "docs", "q3", "q3_results.json")


def build(view=None):
    v = view or QuantView()
    cfg = v._q3cfg()
    start, asof = v._window({})
    return {"label": "In-sample, not proven", "configVersion": cfg["version"], "window": {"start": start, "end": asof},
            "forecast": v._forecast_body(cfg, start, asof), "momentum": v._momentum_body(cfg, start, asof), "grid": v._grid_body(cfg, start, asof)}


def main(argv):
    out = OUT
    if "--out" in argv:
        out = argv[argv.index("--out") + 1]
    res = build()
    os.makedirs(os.path.dirname(out), exist_ok=True)
    tmp = out + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, out)
    print("written", out, os.path.getsize(out), "bytes")


if __name__ == "__main__":
    main(sys.argv[1:])
