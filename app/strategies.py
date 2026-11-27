"""Read-only view of context/strategies/*.md for the Strategies tab. File names come from a directory listing filtered by a strict pattern; symlinks, oversize files and
anything else are ignored; no name from a request is ever used (the endpoint takes no parameter). The page renders the text with textContent only. Python 3.9 compatible."""
import os
import re

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DIR = os.path.join(ROOT, "context", "strategies")
NAME_RE = re.compile(r"^[a-z0-9_]{1,60}\.md$")
MAX_FILES, MAX_BYTES = 12, 60_000
LABELS = ("TESTED-FAILED", "TESTED-NULL", "UNTESTED", "UNTESTABLE-HERE", "UNVERIFIED")


class StrategiesView:
    def __init__(self, base=DIR):
        self.base = base

    def get(self):
        out = []
        try:
            names = sorted(n for n in os.listdir(self.base) if NAME_RE.match(n))[:MAX_FILES]
        except OSError:
            return {"present": False, "dir": "context/strategies/", "files": [], "message": "No strategy files found in context/strategies/."}
        for n in names:
            p = os.path.join(self.base, n)
            try:
                if os.path.islink(p) or not os.path.isfile(p) or os.path.getsize(p) > MAX_BYTES:
                    continue
                with open(p, "r", encoding="utf-8", errors="strict") as fh:
                    text = fh.read(MAX_BYTES + 1)[:MAX_BYTES]
            except (OSError, ValueError):
                continue
            title = next((l[2:].strip() for l in text.splitlines() if l.startswith("# ")), n)[:120]
            st = next((l.split(":", 1)[1].strip() for l in text.splitlines() if l.startswith("Status:")), "")[:120]
            out.append({"file": n, "title": title, "status": st, "labels": [x for x in LABELS if x in st], "text": text})
        return {"present": bool(out), "dir": "context/strategies/", "files": out,
                "message": "" if out else "No readable strategy files.",
                "editHint": "Edit these files in your editor (context/strategies/<name>.md). This page only displays them; there is no editing here."}
