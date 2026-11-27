#!/usr/bin/env python3
"""Morning macro brief, layer 1 (collector and rule-based score). Start it by hand:

    python3 -I scripts/macro_brief.py                 (from the repo root)

Options
    --log               also append today's line to data/brief/forward_log.jsonl (one line per UTC day; an existing line is never changed)
    --score-yesterday   instead of collecting: fill in outcomes (BTC and gold-token close-to-close and max move) for logged days that have finished; forward evaluation only
    --no-news           skip the Google News queries (market data and score only)
    --notify            macOS notification with the one-line score
    --telegram-dry      print the short message through DryRunSender (nothing is sent; no token is read)

INFORMATION ONLY. No orders, no broker, no credentials, no paid source. No predictive value is claimed. See docs/MACRO_BRIEF.md.
After it runs, ask Claude Code to use the macro-brief skill to write the narrative from the files it wrote.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from src.brief import net, run    # noqa: E402

FLAGS = {"--log", "--score-yesterday", "--no-news", "--notify", "--telegram-dry"}


def main(argv):
    bad = [a for a in argv if a not in FLAGS]
    if bad:
        print(__doc__)
        return 2
    now = int(time.time())
    if "--score-yesterday" in argv:
        run.main_score_yesterday(run.BRIEF_DIR, net.make_fetch(), now)
        return 0
    run.main_collect(run.BRIEF_DIR, net.make_fetch(), now, do_log="--log" in argv, with_news="--no-news" not in argv, notify="--notify" in argv, telegram_dry="--telegram-dry" in argv)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
