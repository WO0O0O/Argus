"""Run the news-history study (decision D56): data/news_history/events.json -> data/news_history/study.json.
Reads BTC candles only through src.replay.store (local month files before the seal; the sealed year is never opened). Run: python3 -I scripts/news_history_study.py
Live-side context tool, not research (listed in NOT_RESEARCH in tests/radar/test_separation.py)."""
import json
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from src.news_history import schema, study   # noqa: E402
from src.replay.store import ReplayStore     # noqa: E402

OUT = os.path.join(ROOT, "data", "news_history", "study.json")


def main():
    events = schema.load_events()
    store = ReplayStore()
    res = study.run(events, store)
    res["generated_from"] = {"events": len(events), "events_file": "data/news_history/events.json"}
    tmp = OUT + ".tmp"
    with open(tmp, "w") as fh:
        json.dump(res, fh, indent=1, sort_keys=True)
    os.replace(tmp, OUT)
    sealed = [p for p in store.opened if any(("BTCUSDT_1m_%s.csv" % m) in p for m in ("2025-10", "2025-11", "2025-12", "2026-01", "2026-02", "2026-03", "2026-04", "2026-05", "2026-06", "2026-07", "2026-08", "2026-09"))]
    print("events %d, files opened %d, sealed files opened %d, sealed rows read %d, wrote %s" % (len(events), len(store.opened), len(sealed), res["sealed"]["rows_read_from_sealed"], OUT))
    return 0 if not sealed and not res["sealed"]["rows_read_from_sealed"] else 1


if __name__ == "__main__":
    sys.exit(main())
