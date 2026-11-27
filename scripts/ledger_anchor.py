"""Record and check an external anchor (line count, head hash) of the append-only trial ledger.

The hash chain alone cannot reveal that lines were removed from the END of the file (or that the whole file was
rebuilt consistently). An anchor stored somewhere else can. docs/phase2/ledger_anchor.txt is SELF-RECORDED by the
producer (this script, and Dataset.unlock() after it writes the unlock line): until the owner commits it to git (or pins
its head hash somewhere the producer cannot write) it is only a consistency check against accidents, not independent
evidence, because whoever can rewrite the ledger can also rewrite this file.

  python3 -I scripts/ledger_anchor.py --write    verify the chain, then record count/head (refuses if the existing anchor
                                                 is no longer consistent with the ledger, so a tamper cannot be re-anchored
                                                 silently; delete the anchor file by hand in a reviewed change to reset)
  python3 -I scripts/ledger_anchor.py --check    chain valid AND ledger line (anchor.count-1) has hash == anchor.head_hash
                                                 (lines appended after the anchor are allowed and reported)

Options: --ledger PATH, --anchor PATH (defaults: data/ledger/trials.jsonl, docs/phase2/ledger_anchor.txt).
Exit code 0 = ok, 1 = problem. Neither mode ever creates the ledger file. Dataset.unlock() runs the same check before
writing and re-anchors right after the unlock line.
"""
import os
import sys
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from src.backtester.ledger import Ledger, check_anchor, write_anchor  # noqa: E402
from src.backtester.ledger import read_anchor as _read_anchor  # noqa: E402

DEFAULT_LEDGER = os.path.join(ROOT, "data", "ledger", "trials.jsonl")
DEFAULT_ANCHOR = os.path.join(ROOT, "docs", "phase2", "ledger_anchor.txt")


def read_anchor(path):
    return _read_anchor(path)


def check(ledger_path, anchor_path):
    """Returns (ok, message). Never creates the ledger file."""
    return check_anchor(ledger_path, anchor_path)


def write(ledger_path, anchor_path):
    if not os.path.exists(ledger_path):
        return False, "ledger file missing; refusing to anchor (and never creating it here)"
    led = Ledger(ledger_path, create=False)
    ok, msg = led.verify()
    if not ok:
        return False, "refusing to anchor an invalid chain: " + msg
    if os.path.exists(anchor_path):
        cok, cmsg = check(ledger_path, anchor_path)
        if not cok:
            return False, "refusing to re-anchor: existing anchor is inconsistent with the ledger (%s)" % cmsg
    return write_anchor(ledger_path, anchor_path)


def main(argv):
    ledger_path, anchor_path = DEFAULT_LEDGER, DEFAULT_ANCHOR
    if "--ledger" in argv:
        ledger_path = argv[argv.index("--ledger") + 1]
    if "--anchor" in argv:
        anchor_path = argv[argv.index("--anchor") + 1]
    if "--write" in argv and "--check" not in argv:
        ok, msg = write(ledger_path, anchor_path)
    elif "--check" in argv and "--write" not in argv:
        ok, msg = check(ledger_path, anchor_path)
    else:
        print(__doc__)
        return 1
    print(msg)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
