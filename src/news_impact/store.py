"""Files of the news-impact worker (decision D53), all under data/news_impact/ (git-ignored): scores.jsonl and outcomes.jsonl and calls.jsonl are APPEND-ONLY (one JSON object per line, never
rewritten); status.json is replaced atomically by the worker. The app reads these files and never writes them. LIVE CONTEXT ONLY, UNTESTED. Python 3.9 compatible."""
import json
import os

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DIR = os.path.join(ROOT, "data", "news_impact")
MAX_LINES = 20000


def path(name, base=None):
    return os.path.join(base or DIR, name)


def read_jsonl(name, base=None, limit=MAX_LINES):
    """-> list of dict (bad lines are skipped, never fatal); at most the last `limit` lines."""
    out = []
    try:
        with open(path(name, base), "r", encoding="utf-8") as fh:
            lines = fh.readlines()[-limit:]
    except OSError:
        return out
    for ln in lines:
        try:
            o = json.loads(ln)
        except ValueError:
            continue
        if isinstance(o, dict):
            out.append(o)
    return out


def append_jsonl(name, obj, base=None):
    p = path(name, base)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(obj, ensure_ascii=True, separators=(",", ":"), allow_nan=False) + "\n")


def write_status(obj, base=None):
    p = path("status.json", base)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=True, allow_nan=False)
    os.replace(tmp, p)


def read_status(base=None):
    try:
        with open(path("status.json", base), "r", encoding="utf-8") as fh:
            o = json.load(fh)
        return o if isinstance(o, dict) else None
    except (OSError, ValueError):
        return None


def read_jsonl_strict(name, base=None, limit=MAX_LINES):
    """-> (rows, state). state: 'ok', 'missing' (no file: a fresh start) or 'corrupt' / 'unreadable' (the rate log cannot be trusted: callers must FAIL CLOSED)."""
    try:
        with open(path(name, base), "r", encoding="utf-8") as fh:
            lines = fh.readlines()
    except FileNotFoundError:
        return [], "missing"
    except (OSError, UnicodeDecodeError):
        return [], "unreadable"
    rows = []
    for ln in lines[-limit:]:
        if not ln.strip():
            continue
        try:
            o = json.loads(ln)
        except ValueError:
            return [], "corrupt"
        if not isinstance(o, dict):
            return [], "corrupt"
        rows.append(o)
    return rows, "ok"


class Lock:
    """Exclusive fcntl.flock on data/news_impact/calls.lock: held around the rate check, the 'started' stamp and the call, so two processes (a worker and a --once) cannot race."""

    def __init__(self, base=None):
        self.p = path("calls.lock", base)
        self.fh = None

    def __enter__(self):
        import fcntl
        os.makedirs(os.path.dirname(self.p), exist_ok=True)
        self.fh = open(self.p, "a")
        try:
            fcntl.flock(self.fh, fcntl.LOCK_EX)
        except BaseException:
            self.fh.close()                      # never leak the handle if the lock cannot be taken
            raise
        return self

    def __exit__(self, *a):
        import fcntl
        try:
            fcntl.flock(self.fh, fcntl.LOCK_UN)
        finally:
            self.fh.close()


def read_json(name, base=None):
    try:
        with open(path(name, base), "r", encoding="utf-8") as fh:
            o = json.load(fh)
        return o if isinstance(o, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(name, obj, base=None):
    p = path(name, base)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump(obj, fh, ensure_ascii=True, allow_nan=False)
    os.replace(tmp, p)


def best_scores(rows):
    """Latest record per story id, but a model ("claude") score is never replaced by a rule score. -> {id: record}"""
    best = {}
    for r in rows:
        i = r.get("id")
        if not isinstance(i, str):
            continue
        cur = best.get(i)
        if cur is None or r.get("scorer") == "claude" or cur.get("scorer") != "claude":
            best[i] = r
    return best
