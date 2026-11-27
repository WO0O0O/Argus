"""Holdout lock, walk-forward and purged/embargoed k-fold helpers (indices are bar positions).

Embargo and purge are BAR COUNTS (positions in the array), not wall-clock durations. Across a data gap an embargo of
N bars spans more than N minutes (see docs/phase2/design.addendum.md).

The holdout is pinned in docs/phase2/holdout.json. A Dataset must be built with that pin (start must match, symbol must
match) or with test_mode=True (synthetic data and temp ledgers only). unlock() is the only way to read the holdout and
is accepted once per holdout_id, against the project ledger only, and only when the pin is CONFIRMED.
"""
import hashlib
import json
import os
from calendar import timegm
from dataclasses import dataclass
from datetime import datetime

from .ledger import Ledger, check_anchor, write_anchor

_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT_LEDGER_PATH = os.path.join(_PROJECT_ROOT, "data", "ledger", "trials.jsonl")
DEFAULT_PIN_PATH = os.path.join(_PROJECT_ROOT, "docs", "phase2", "holdout.json")
PROJECT_ANCHOR_PATH = os.path.join(_PROJECT_ROOT, "docs", "phase2", "ledger_anchor.txt")
PIN_HASH_RECORD_PATH = os.path.join(_PROJECT_ROOT, "docs", "phase2", "holdout_pin.sha256.txt")
# test_mode is for synthetic data. Bars with more than this many rows at/after the pinned holdout start epoch are
# refused in test_mode (the real holdout has 525,600). No data file is read by the guard.
TEST_MODE_MAX_ROWS_AT_OR_AFTER_START = 2000
_FALLBACK_PIN_START = 1759276800


class HoldoutLockedError(Exception):
    pass


class HoldoutPinError(Exception):
    """The Dataset does not match the pinned holdout (start, symbol or malformed pin)."""


@dataclass(frozen=True)
class HoldoutPin:
    holdout_id: str
    symbol: str
    start_epoch: int
    status: str      # PROPOSED or CONFIRMED; unlock() needs CONFIRMED
    sha256: str      # hash of the pin file bytes (recorded in the unlock line)


def load_pin(path=None):
    path = path or DEFAULT_PIN_PATH
    with open(path, "rb") as fh:
        raw = fh.read()
    d = json.loads(raw.decode("utf-8"))
    try:
        start = int(d["holdout_start_epoch"])
        utc = timegm(datetime.strptime(d["holdout_start_utc"], "%Y-%m-%dT%H:%M:%SZ").timetuple())
        pin = HoldoutPin(str(d["holdout_id"]), str(d["symbol"]), start, str(d["status"]), hashlib.sha256(raw).hexdigest())
    except (KeyError, ValueError) as e:
        raise HoldoutPinError("malformed holdout pin: %s" % e)
    if utc != start:
        raise HoldoutPinError("holdout pin epoch and UTC string disagree")
    if pin.status not in ("PROPOSED", "CONFIRMED"):
        raise HoldoutPinError("holdout pin status must be PROPOSED or CONFIRMED")
    return pin


def _sha256_file(path):
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def _pinned_start_for_guard():
    """Start epoch of the shipped pin, used to recognise the real dataset even when test_mode has no pin."""
    try:
        return load_pin().start_epoch
    except (OSError, ValueError, HoldoutPinError):
        return _FALLBACK_PIN_START


def bars_look_like_pinned_data(bars):
    """True if `bars` hold more than a small N rows at/after the pinned start epoch (any symbol label). The real
    holdout has 525,600 such rows; synthetic fixtures have a few hundred. Used to refuse test_mode. Residual: a slice
    of at most N real rows passes (disclosed in design.addendum2.md); no real data file is read by this guard."""
    start = _pinned_start_for_guard()
    return len(bars) - bars.index_at_or_after(start) > TEST_MODE_MAX_ROWS_AT_OR_AFTER_START


@dataclass(frozen=True)
class Fold:
    train: tuple   # tuple of (start, end) half-open ranges, in search-region bar indices
    test: tuple    # (start, end) half-open


def _subtract(ranges, cut):
    a, b = cut
    if b <= a:
        return list(ranges)
    out = []
    for s, e in ranges:
        if e <= a or s >= b:
            out.append((s, e))
            continue
        if s < a:
            out.append((s, a))
        if e > b:
            out.append((b, e))
    return out


def walk_forward(n, train, test, step, purge=0, embargo=0, anchored=False):
    """Forward folds inside [0, n). The last `purge` bars of the training range before a test start are
    dropped; the `embargo` bars following each earlier test window are removed from later training."""
    if min(train, test, step) < 1 or purge < 0 or embargo < 0:
        raise ValueError("bad walk_forward parameters")
    folds, tests = [], []
    t0 = train
    while t0 + test <= n:
        ts_, te = t0, t0 + test
        tr_s = 0 if anchored else ts_ - train
        pieces = [(tr_s, ts_ - purge)] if ts_ - purge > tr_s else []
        for pt in tests:
            pieces = _subtract(pieces, (pt[1], pt[1] + embargo))
        folds.append(Fold(tuple(pieces), (ts_, te)))
        tests.append((ts_, te))
        t0 += step
    return folds


def purged_kfold(n, k, purge=0, embargo=0):
    """k contiguous test blocks; train = everything else minus `purge` bars before and `embargo` after the block."""
    if k < 2 or n < k:
        raise ValueError("bad k")
    edges = [n * i // k for i in range(k + 1)]
    out = []
    for i in range(k):
        a, b = edges[i], edges[i + 1]
        pieces = _subtract([(0, n)], (max(0, a - purge), min(n, b + embargo)))
        out.append(Fold(tuple(pieces), (a, b)))
    return out


def _same_path(a, b):
    try:
        if os.path.exists(a) and os.path.exists(b):
            return os.path.samefile(a, b)
    except OSError:
        pass
    return os.path.realpath(a) == os.path.realpath(b)


def _first_hash(path):
    try:
        with open(path) as fh:
            for line in fh:
                line = line.strip()
                if line:
                    return json.loads(line).get("hash")
    except (OSError, ValueError):
        return None
    return None


def _ledger_is_project_copy(path):
    """True if `path` is the project ledger by identity, by whole-file content hash, or by chain origin (its first
    line's hash equals the project ledger's first line hash, so it is a copy that may have been appended to)."""
    proj = PROJECT_LEDGER_PATH
    if not os.path.exists(proj) or not os.path.exists(path):
        return False
    if _same_path(path, proj):
        return True
    if _sha256_file(path) == _sha256_file(proj):
        return True
    f = _first_hash(path)
    return f is not None and f == _first_hash(proj)


def _disk_anchor(path):
    return Ledger(path, create=False).anchor()


class Dataset:
    """Wraps full Bars. search() / fold slices never include the embargo or holdout; holdout() needs unlock()."""

    def __init__(self, bars, holdout_start_ts, embargo_bars=0, ledger=None, pin=None, test_mode=False):
        if pin is None and not test_mode:
            raise HoldoutPinError("Dataset needs pin=load_pin() (the pinned holdout) or test_mode=True (synthetic data only)")
        if pin is not None:
            if holdout_start_ts != pin.start_epoch:
                raise HoldoutPinError("holdout start %r does not match the pinned start %r" % (holdout_start_ts, pin.start_epoch))
            if getattr(bars, "symbol", None) != pin.symbol:
                raise HoldoutPinError("bars symbol %r does not match the pinned symbol %r" % (getattr(bars, "symbol", None), pin.symbol))
        self._pin = pin
        self._test_mode = bool(test_mode)
        self._id = pin.holdout_id if pin is not None else "unpinned-" + hashlib.sha256(
            ("%s|%s" % (getattr(bars, "symbol", ""), holdout_start_ts)).encode()).hexdigest()[:16]
        self._bars = bars
        self.holdout_start_ts = holdout_start_ts
        self.embargo_bars = embargo_bars
        self._ledger = ledger
        self._unlocked = False
        h_i = bars.index_at_or_after(holdout_start_ts)
        if h_i >= len(bars) or h_i == 0:
            raise ValueError("holdout start outside data")
        self._h_i = h_i
        self._s_n = max(0, h_i - embargo_bars)

    @property
    def search_len(self):
        return self._s_n

    def search(self):
        return self._bars.slice(0, self._s_n)

    def slice_search(self, start, end):
        if start < 0 or end > self._s_n or start >= end:
            raise ValueError("range outside search region")
        return self._bars.slice(start, end)

    def folds(self, train, test, step, purge=0, embargo=0, anchored=False):
        return walk_forward(self._s_n, train, test, step, purge, embargo, anchored)

    def holdout(self):
        if not self._unlocked:
            raise HoldoutLockedError("holdout is locked; call unlock(reason) once, deliberately")
        return self._bars.slice(self._h_i, len(self._bars))

    def _check_pin_hash_record(self):
        """The sha256 of holdout.json recorded when it became CONFIRMED must equal both the hash of the pin this
        Dataset was built with and the hash of the file on disk now (so an edit after confirmation is refused)."""
        try:
            with open(PIN_HASH_RECORD_PATH) as fh:
                rec = dict(l.strip().split(None, 1) for l in fh if len(l.strip().split(None, 1)) == 2)
            recorded = rec["sha256"].strip()
        except (OSError, KeyError, ValueError):
            raise HoldoutLockedError("no readable record of the confirmed holdout.json hash (%s); unlock refused" % PIN_HASH_RECORD_PATH)
        try:
            now = _sha256_file(DEFAULT_PIN_PATH)
        except OSError:
            raise HoldoutLockedError("holdout.json unreadable; unlock refused")
        if self._pin.sha256 != recorded or now != recorded:
            raise HoldoutLockedError("holdout.json hash differs from the hash recorded at confirmation "
                                     "(recorded %s..., pin %s..., file now %s...); unlock refused" % (
                                         recorded[:12], self._pin.sha256[:12], now[:12]))

    def unlock(self, reason):
        if self._unlocked:
            raise HoldoutLockedError("holdout already unlocked once; a second unlock is refused")
        if not reason or not str(reason).strip():
            raise ValueError("unlock requires a reason")
        if self._ledger is None:
            raise HoldoutLockedError("unlock requires a ledger so the event is logged")
        is_project = _same_path(self._ledger.path, PROJECT_LEDGER_PATH)
        if self._test_mode:
            if is_project:
                raise HoldoutLockedError("test_mode may never write to the project ledger")
            # a copy of the project ledger (cp, hard link, same content or same chain origin) is the project ledger
            if _ledger_is_project_copy(self._ledger.path):
                raise HoldoutLockedError("test_mode refuses a ledger that is a copy of the project ledger (same file, "
                                         "same content hash or same chain origin)")
            if bars_look_like_pinned_data(self._bars):
                raise HoldoutLockedError("test_mode refuses bars that look like the real pinned dataset (synthetic data only)")
            ok, msg = self._ledger.verify()
            if not ok:
                raise HoldoutLockedError("test ledger chain is invalid: %s" % msg)
        else:
            if not is_project:
                raise HoldoutLockedError("unlock requires the project ledger (%s), not a temporary or other ledger" % PROJECT_LEDGER_PATH)
            if self._pin is None or self._pin.status != "CONFIRMED":
                raise HoldoutLockedError("the holdout pin is not CONFIRMED (status PROPOSED needs the owner's confirmation)")
            self._check_pin_hash_record()
            # chain and anchor first: a missing, recreated-empty, truncated or rewritten ledger is refused
            aok, amsg = check_anchor(self._ledger.path, PROJECT_ANCHOR_PATH)
            if not aok:
                raise HoldoutLockedError("ledger anchor check failed, unlock refused: %s" % amsg)
            if _disk_anchor(self._ledger.path) != self._ledger.anchor():
                raise HoldoutLockedError("the Ledger object is stale relative to the file on disk; reopen it")
        # the ledger file on disk is the authority, so this holds across new Dataset objects and new processes
        if self._id in self._ledger.unlocked_holdout_ids():
            raise HoldoutLockedError("holdout %r already has an unlock line in the ledger; a second unlock is refused" % self._id)
        self._ledger.append({"event": "holdout_unlock", "holdout_id": self._id, "test_mode": self._test_mode,
                             "pin_sha256": self._pin.sha256 if self._pin is not None else None,
                             "pin_status": self._pin.status if self._pin is not None else None,
                             "reason": str(reason),
                             "data_hash": self._bars.data_hash(), "holdout_start_ts": self.holdout_start_ts,
                             "holdout_rows": len(self._bars) - self._h_i, "embargo_bars": self.embargo_bars})
        if not self._test_mode:
            wok, wmsg = write_anchor(self._ledger.path, PROJECT_ANCHOR_PATH,
                                     recorded_by="src/backtester/splits.py Dataset.unlock() (self-recorded)")
            if not wok:
                raise HoldoutLockedError("unlock line written but re-anchoring failed: %s" % wmsg)
        self._unlocked = True


def pinned_dataset(bars, ledger=None, embargo_bars=0, pin_path=None):
    """The production constructor: a Dataset bound to the pinned holdout in docs/phase2/holdout.json."""
    pin = load_pin(pin_path)
    return Dataset(bars, pin.start_epoch, embargo_bars=embargo_bars, ledger=ledger, pin=pin)
