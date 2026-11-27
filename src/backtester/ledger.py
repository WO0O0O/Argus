"""Append-only, hash-chained JSONL trial ledger. Written by the engine itself on every run()."""
import hashlib
import json
import math
import os
import time

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT_LEDGER = os.path.join(_ROOT, "data", "ledger", "trials.jsonl")
PROJECT_ANCHOR = os.path.join(_ROOT, "docs", "phase2", "ledger_anchor.txt")


class LedgerMissingError(Exception):
    """The ledger file does not exist but an anchor says it should (or explicit creation was required)."""


def sanitize(o):
    """Make JSON-safe and canonical: non-finite floats become None."""
    if isinstance(o, float):
        return o if math.isfinite(o) else None
    if isinstance(o, dict):
        return {str(k): sanitize(v) for k, v in o.items()}
    if isinstance(o, (list, tuple)):
        return [sanitize(v) for v in o]
    return o


def canon(o):
    return json.dumps(sanitize(o), sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def sha(o):
    return hashlib.sha256(canon(o).encode("ascii")).hexdigest()


GENESIS = "0" * 64

# Trial-counting rule (the ledger is append-only, so earlier lines are never edited). A `run` record is
# INFORMATIONAL, and excluded from trial_count()/distinct_trials() by default, if it carries `informational: true`
# or its `split` is one of INFORMATIONAL_SPLITS. The Phase 2 test-J replay line (split "replay_informational")
# is excluded by the split rule. `trial_index` stays the raw run sequence number and is NOT a deflation count:
# Phase 3 must use trial_count()/distinct_trials().
INFORMATIONAL_SPLITS = frozenset({"replay_informational"})


def is_informational(rec):
    return rec.get("event") == "run" and (rec.get("informational") is True or rec.get("split") in INFORMATIONAL_SPLITS)


def read_anchor(path):
    """Parse an anchor file. Returns (count, head_hash, all_fields)."""
    d = {}
    with open(path) as fh:
        for line in fh:
            parts = line.strip().split(None, 1)
            if len(parts) == 2:
                d[parts[0]] = parts[1].strip()
    return int(d["count"]), d["head_hash"], d


def _same_file(a, b):
    try:
        return os.path.samefile(a, b)
    except OSError:
        return os.path.realpath(a) == os.path.realpath(b)


def check_anchor(ledger_path, anchor_path):
    """Returns (ok, message): file exists, chain valid, and line (anchor.count-1) carries the anchored head hash.
    Lines appended after the anchor are allowed. Never creates the ledger file."""
    if not os.path.exists(ledger_path):
        return False, "ledger file missing"
    led = Ledger(ledger_path, create=False)
    ok, msg = led.verify()
    if not ok:
        return False, "chain invalid: " + msg
    try:
        count, head, _ = read_anchor(anchor_path)
    except (OSError, KeyError, ValueError) as e:
        return False, "anchor unreadable: %s" % e
    recs = led.entries()
    if len(recs) < count:
        return False, "ledger has %d lines, anchor expects at least %d (truncated?)" % (len(recs), count)
    at = GENESIS if count == 0 else recs[count - 1]["hash"]
    if at != head:
        return False, "line %d hash differs from the anchored head (ledger rewritten?)" % count
    extra = len(recs) - count
    return True, "ok: chain valid, anchor matches (%d lines at anchor, %d appended since)" % (count, extra)


def write_anchor(ledger_path, anchor_path, recorded_by="scripts/ledger_anchor.py (self-recorded)"):
    """Verify the chain and record (count, head). Does NOT check the previous anchor: callers decide that."""
    led = Ledger(ledger_path, create=False)
    ok, msg = led.verify()
    if not ok:
        return False, "refusing to anchor an invalid chain: " + msg
    count, head = led.anchor()
    rel = os.path.relpath(ledger_path, _ROOT) if os.path.abspath(ledger_path).startswith(_ROOT) else os.path.basename(ledger_path)
    _atomic_write(anchor_path, "ledger  %s\ncount  %d\nhead_hash  %s\nrecorded_utc  %s\nrecorded_by  %s\n" % (
        rel, count, head, time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), recorded_by))
    return True, "anchored count=%d head=%s" % (count, head)


def _atomic_write(path, text):
    """Write `text` to `path` via a temp file in the same directory, fsync, then os.replace (atomic on POSIX)."""
    d = os.path.dirname(os.path.abspath(path))
    tmp = os.path.join(d, ".%s.tmp%d" % (os.path.basename(path), os.getpid()))
    try:
        with open(tmp, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)                    # no stray temp file after a failed write
        except OSError:
            pass
        raise
    _fsync_dir(d)


def _fsync_dir(d):
    """Best effort: make the rename durable. Failure here is ignored (a lagging anchor is safe: ledger-ahead is allowed)."""
    try:
        fd = os.open(d, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


class AnchorError(Exception):
    """The project ledger's anchor is missing or inconsistent, so an append (which re-anchors) is refused."""


class Ledger:
    def __init__(self, path, create=None, anchor_path=None, auto_anchor=None):
        """create: None = legacy (create an empty file if absent, EXCEPT when an anchor says the file should exist,
        and for the project ledger, where first creation needs create=True); True = explicit first creation (still
        refused if an anchor says the file should exist); False = never create (raises FileNotFoundError)."""
        self.path = path
        # Auto-anchor (Job N, tail-deletion hole): the PROJECT ledger re-writes its anchor atomically after every
        # append, so deleting trailing lines is detected by check_anchor. auto_anchor=<path> turns the same behaviour
        # on for any other ledger (used by tests); ordinary temp ledgers stay unanchored.
        if auto_anchor is not None:
            self._auto_anchor = auto_anchor
        elif os.path.realpath(path) == os.path.realpath(PROJECT_LEDGER):
            self._auto_anchor = PROJECT_ANCHOR
        else:
            self._auto_anchor = None
        self._n = 0
        self._runs = 0
        self._head = GENESIS
        if os.path.exists(path):
            for rec in self.entries():
                self._n += 1
                self._head = rec["hash"]
                if rec.get("event") == "run":
                    self._runs += 1
            return
        if create is False:
            raise FileNotFoundError("ledger %s does not exist and create=False" % path)
        if anchor_path is None and os.path.realpath(path) == os.path.realpath(PROJECT_LEDGER):
            anchor_path = PROJECT_ANCHOR
        if anchor_path is not None and os.path.exists(anchor_path):
            try:
                cnt = read_anchor(anchor_path)[0]
            except (OSError, KeyError, ValueError):
                cnt = -1                      # unreadable anchor: do not create over it
            if cnt != 0:
                raise LedgerMissingError("ledger %s is missing but anchor %s says it should exist (count %s); "
                                         "refusing to recreate it" % (path, anchor_path, cnt))
        if os.path.realpath(path) == os.path.realpath(PROJECT_LEDGER) and create is not True:
            raise LedgerMissingError("the project ledger does not exist; first creation needs Ledger(path, create=True)")
        open(path, "a").close()

    def entries(self):
        out = []
        with open(self.path) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    out.append(json.loads(line))
        return out

    def append(self, rec):
        """Append one record (adds idx, trial_index for runs, ts, prev_hash, hash). Never rewrites."""
        if self._auto_anchor is not None and self._n > 0:
            # never re-anchor over a ledger that no longer matches its anchor (that would launder a tamper)
            if not os.path.exists(self._auto_anchor):
                raise AnchorError("anchor %s is missing but the ledger has %d lines; refusing to append" % (
                    self._auto_anchor, self._n))
            aok, amsg = check_anchor(self.path, self._auto_anchor)
            if not aok:
                raise AnchorError("ledger/anchor mismatch, append refused: %s" % amsg)
        elif self._auto_anchor is not None and os.path.exists(self._auto_anchor):
            # Job O: an EMPTY ledger (never written, or truncated to zero bytes) may only be appended to when the
            # anchor agrees it is empty (count 0). Otherwise the first append would re-anchor at 1 and hide a deletion.
            try:
                acnt = read_anchor(self._auto_anchor)[0]
            except (OSError, KeyError, ValueError) as e:
                raise AnchorError("anchor %s unreadable (%s); refusing to append to an empty ledger" % (
                    self._auto_anchor, e))
            if acnt != 0:
                raise AnchorError("ledger is empty but anchor %s says count %d (ledger deleted/truncated?); "
                                  "refusing to append" % (self._auto_anchor, acnt))
        rec = dict(rec)
        rec["idx"] = self._n
        if rec.get("event") == "run":
            rec["trial_index"] = self._runs + 1
        rec["ts"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        rec["prev_hash"] = self._head
        rec["hash"] = sha(rec)
        line = canon(rec)
        fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, (line + "\n").encode("ascii"))
            os.fsync(fd)
        finally:
            os.close(fd)
        self._n += 1
        self._head = rec["hash"]
        if rec["event"] == "run":
            self._runs += 1
        if self._auto_anchor is not None:
            ok, msg = write_anchor(self.path, self._auto_anchor, "Ledger.append auto-anchor (self-recorded)")
            if not ok:
                raise AnchorError("line appended but re-anchoring failed: %s" % msg)
        return rec

    def anchor(self):
        """(line_count, head_hash): record externally to detect tail truncation."""
        return self._n, self._head

    def verify(self, expected_count=None, expected_head=None):
        """Returns (ok, message). Walks the whole chain from the file on disk."""
        prev, n = GENESIS, 0
        try:
            recs = self.entries()
        except ValueError as e:
            return False, "unparseable line: %s" % e
        for i, rec in enumerate(recs):
            body = {k: v for k, v in rec.items() if k != "hash"}
            if rec.get("idx") != i:
                return False, "idx break at line %d" % i
            if rec.get("prev_hash") != prev:
                return False, "prev_hash break at line %d" % i
            if sha(body) != rec.get("hash"):
                return False, "hash mismatch at line %d" % i
            prev, n = rec["hash"], n + 1
        if expected_count is not None and n != expected_count:
            return False, "line count %d != expected %d" % (n, expected_count)
        if expected_head is not None and prev != expected_head:
            return False, "head hash differs from anchor"
        return True, "ok (%d lines)" % n

    def _runs_for_count(self, family, include_informational):
        return [r for r in self.entries()
                if r.get("event") == "run" and (family is None or r.get("family") == family)
                and (include_informational or not is_informational(r))]

    def trial_count(self, family=None, include_informational=False):
        """Number of run lines that count as trials (informational lines excluded unless asked for)."""
        return len(self._runs_for_count(family, include_informational))

    def distinct_trials(self, family=None, include_informational=False):
        return len({r["trial_key"] for r in self._runs_for_count(family, include_informational)})

    def informational_count(self):
        return sum(1 for r in self.entries() if is_informational(r))

    def counts(self):
        """Reporting helper: trials (deflation counts) and informational lines are always reported separately."""
        return {"trial_count": self.trial_count(), "distinct_trials": self.distinct_trials(),
                "informational_count": self.informational_count(),
                "run_lines_total": self.trial_count(include_informational=True)}

    def unlocked_holdout_ids(self):
        """Holdout ids that already have a holdout_unlock line (read from the file on disk, so it survives new processes)."""
        return {r.get("holdout_id") for r in self.entries() if r.get("event") == "holdout_unlock"}
