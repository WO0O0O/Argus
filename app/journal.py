"""Read-only view for the Journal tab (work order 6). Reads ONE fixed file, data/journal/journal.jsonl, through src.journal.store (which replays the append-only lines; it never writes).
No path is built from a request: the endpoint takes no parameter. Every field that reaches the page is re-validated by the replay (tags from a fixed list, one-line text of bounded length,
finite numbers) and again bounded here; the page inserts all text with textContent. Nothing here writes, runs a program or touches the network. It does NOT read the radar or the brief:
the context captured at entry was stored in the journal line by scripts/journal.py. Python 3.9 compatible.

Evidence tier: INFORMATION. Statistics are descriptive, carry their n, and make no claim of edge (docs/JOURNAL_AND_ATTRIBUTION.md).
"""
import os

from src.journal import store

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
JOURNAL_PATH = os.path.join(ROOT, "data", "journal", "journal.jsonl")     # must equal src.journal.store.JOURNAL_PATH (tested)
MAX_ROWS = 200


def _ctx_state(t, key):
    c = t["context"].get(key) if isinstance(t["context"].get(key), dict) else {}
    s = c.get("state")
    return str(s)[:60] if isinstance(s, str) else None


class JournalView:
    def __init__(self, path=JOURNAL_PATH):
        self.path = path

    def get(self):
        lines = store.read_lines(self.path)
        trades = store.fold(lines)
        if not trades:
            return {"present": False, "message": "No journal yet. Log a trade in a terminal: python3 -I scripts/journal.py add ... (from the repo root). This tab only displays what it writes.",
                    "tags": list(store.TAGS)}
        rows = []
        for t in reversed(trades[-MAX_ROWS:]):
            rows.append({"id": t["id"], "entry_time": t["entry_time"], "symbol": t["symbol"], "side": t["side"], "entry_price": t["entry_price"], "size": t["size"], "stop": t["stop"],
                         "target": t["target"], "thesis": t["thesis"], "tags": t["tags"], "radar_tier": t["radar_tier"], "brief_score": t["brief_score"], "closed": t["closed"],
                         "voided": t["voided"], "exit_price": t["exit_price"], "exit_time": t["exit_time"], "reason": t["reason"], "corrections": t["corrections"],
                         "ret": store.signed_return(t) if t["closed"] else None, "r": store.r_multiple(t) if t["closed"] else None, "points": store.points_pnl(t) if t["closed"] else None,
                         "radar_state": _ctx_state(t, "radar_at_entry"), "brief_state": _ctx_state(t, "brief_at_entry")})
        return {"present": True, "count": len(trades), "shown": len(rows), "overall": store.stats(trades), "byTag": store.tag_stats(trades), "byTier": store.tier_stats(trades),
                "byBrief": store.brief_stats(trades), "rows": rows, "tags": list(store.TAGS),
                "note": "Descriptive statistics of your own logged trades. Information only: no claim of edge, and under 30 closed trades no interval means much. Groups overlap (a trade with two tags is in both)."}
