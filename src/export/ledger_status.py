"""Read-only exporter: writes ONE JSON status file for an external dashboard (contract v1).

Reads: the trial ledger (opened with create=False), its anchor file, the holdout pin file and the pin record.
Writes: exactly one file, atomically (temp file in the same directory, fsync, os.replace).
Never mutates the ledger, the anchor, the pin or anything under src/risk. No network, no broker, no state.

Usage:
  python3 -I scripts/export_ledger_status.py --out /abs/path/trading_status.json
  (or set ARGUS_LEDGER_STATUS_PATH; there is no default path)

Notes:
- Output path: a symlink or directory AS the target is refused; a symlink in a PARENT directory is allowed (the file
  lands where the parent resolves; equality with the protected inputs is checked on resolved paths).
- Reads are not atomic across files: the ledger is read twice and compared (head and length); the pin and pin record
  are read once each. A change to those between reads of different files is not detected (accepted limitation, L5).
- holdout.pinHashMatches: sha256(pin file now) == recorded hash (the equality splits.py requires to unlock); null when
  the record is absent or not 64-hex. Computed read-only. false is exported with state OK and must be shown prominently.
"""
import argparse
import hashlib
import json
import math
import os
import re
import sys
import time

from src.backtester.ledger import (GENESIS, PROJECT_ANCHOR, PROJECT_LEDGER, Ledger, check_anchor, is_informational)

SCHEMA_VERSION = 1
KIND = "ledger-status"
ENV_OUT = "ARGUS_LEDGER_STATUS_PATH"
MAX_RUNS = 500
MAX_BYTES = 1_000_000          # consumer cap is 1 MB; stay below it
MAX_STR = 200                  # consumer string cap
MAX_HASHES = 50
PIN_STATUSES = ("PROPOSED", "CONFIRMED")
COSTS_BANNER = ("UNCALIBRATED COSTS: no cost calibration record exists; results are not cost-realistic. "
                "This flag flips only when a calibration record is added to 04.")

_ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
PROJECT_HOLDOUT = os.path.join(_ROOT, "docs", "phase2", "holdout.json")
PROJECT_PIN_RECORD = os.path.join(_ROOT, "docs", "phase2", "holdout_pin.sha256.txt")
_HEX64 = re.compile(r"^[0-9a-f]{64}$")
_PATHLIKE = re.compile(r"(/[^\s'\"]+)+")


class ExportError(Exception):
    """A condition under which no honest OK status can be produced (becomes a FAILED envelope)."""


def _now_iso(now=None):
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime(time.time() if now is None else now))


def _s(v, limit=MAX_STR):
    return str(v)[:limit]


def _num(v):
    """Finite real number or None (bool and non-finite are not numbers here)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    return float(v) if math.isfinite(v) else None


def _sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _read_holdout(pin_path, record_path):
    try:
        with open(pin_path) as fh:
            pin = json.load(fh)
    except (OSError, ValueError):
        raise ExportError("holdout pin file unreadable")
    hid, status = pin.get("holdout_id"), pin.get("status")
    if not isinstance(hid, str) or not hid:
        raise ExportError("holdout pin has no holdout_id")
    if status not in PIN_STATUSES:
        raise ExportError("holdout pin status is not PROPOSED or CONFIRMED")
    pin_sha = _sha256_file(pin_path)
    recorded = None
    try:
        with open(record_path) as fh:
            for line in fh:
                parts = line.split(None, 1)
                if len(parts) == 2 and parts[0] == "sha256":
                    recorded = parts[1].strip()
    except OSError:
        pass
    return hid, status, pin_sha, recorded


def _run_view(rec):
    cfg = rec.get("config") if isinstance(rec.get("config"), dict) else {}
    scale = _num(cfg.get("cost_scale"))
    m = rec.get("metrics") if isinstance(rec.get("metrics"), dict) else {}
    idx = rec["idx"]
    run = {
        "id": "run-%d" % idx,
        "strategyId": _s(rec.get("strategy_id", "unknown")) or "unknown",
        "split": _s(rec.get("split", "unknown")) or "unknown",
        "costScenario": ("cost_scale_%g" % scale) if scale is not None else "unspecified",
        "ledgerLineIndex": idx,
        "informational": is_informational(rec),
        "metrics": {
            "sharpeDailyAnn": _num(m.get("sharpe_daily_ann")),
            # max_drawdown_pct is a FRACTION (0.2 = 20%), not a percent, emitted as stored. metrics.py updates it only when
            # the ABSOLUTE drawdown sets a new maximum, so it is the fraction AT the deepest currency drawdown, which is
            # not necessarily the largest fractional drawdown.
            "maxDrawdownFraction": _num(m.get("max_drawdown_pct")),
            "totalReturn": _num(m.get("return")),
        },
    }
    # label: the ledger has no per-run label field, so none is emitted (never invented). Emitted only if one exists.
    if isinstance(rec.get("label"), str) and rec["label"]:
        run["label"] = _s(rec["label"])
    for key, src in (("configHash", "config_hash"), ("dataHash", "data_hash")):
        v = rec.get(src)
        if isinstance(v, str) and _HEX64.match(v):
            run[key] = v
    return run


def build_status(ledger_path, anchor_path, pin_path, pin_record_path, now=None):
    """Return the OK envelope as a dict, or raise ExportError. Reads only."""
    try:
        led = Ledger(ledger_path, create=False)
        entries = led.entries()
        counts = led.counts()
        unlocked = led.unlocked_holdout_ids()
        anchor_ok, _msg = check_anchor(ledger_path, anchor_path)
        entries_after = led.entries()
        head = entries[-1]["hash"] if entries else GENESIS
        head_after = entries_after[-1]["hash"] if entries_after else GENESIS
    except FileNotFoundError:
        raise ExportError("ledger file missing")
    except ValueError:
        raise ExportError("ledger has an unparseable line")
    except KeyError:
        raise ExportError("ledger line lacks an expected key")
    if len(entries) != len(entries_after) or head != head_after:
        raise ExportError("ledger changed while exporting; run again")
    if not _HEX64.match(head):
        raise ExportError("ledger head hash is not sha256 hex")

    hid, status, pin_sha, pin_recorded = _read_holdout(pin_path, pin_record_path)

    run_recs = [r for r in entries if r.get("event") == "run"]
    runs_all = [_run_view(r) for r in run_recs]
    runs = runs_all[-MAX_RUNS:]

    hashes = {"ledgerHead": head, "holdoutPinFileSha256": pin_sha}
    if pin_recorded is not None and _HEX64.match(pin_recorded):
        hashes["holdoutPinRecordedSha256"] = pin_recorded
    if run_recs and isinstance(run_recs[-1].get("data_hash"), str) and _HEX64.match(run_recs[-1]["data_hash"]):
        hashes["latestRunDataHash"] = run_recs[-1]["data_hash"]

    rec_ok = pin_recorded is not None and bool(_HEX64.match(pin_recorded))
    pin_matches = (pin_sha == pin_recorded) if rec_ok else None   # same equality splits.py requires to unlock

    return {
        "schemaVersion": SCHEMA_VERSION,
        "kind": KIND,
        "state": "OK",
        "generatedAt": _now_iso(now),
        "inputHashes": hashes,
        "ledger": {"lineCount": len(entries), "headHash": head, "anchorMatch": bool(anchor_ok)},
        "holdout": {"id": _s(hid), "status": status, "unlocked": hid in unlocked,
                    "pinHashMatches": pin_matches},
        "trials": {"count": counts["trial_count"], "distinct": counts["distinct_trials"],
                   "informational": counts["informational_count"], "runLinesTotal": counts["run_lines_total"]},
        "costs": {"calibrated": False, "banner": COSTS_BANNER},
        "runsSummary": {"total": len(runs_all), "included": len(runs)},
        "runs": runs,
    }


def _dumps(obj):
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=True, allow_nan=False) + "\n"


def render(status):
    """Serialise, enforcing the size cap by dropping the OLDEST runs. Raises ExportError if it cannot fit."""
    text = _dumps(status)
    while len(text.encode("ascii")) > MAX_BYTES and status["runs"]:
        status["runs"] = status["runs"][len(status["runs"]) // 10 + 1:]
        status["runsSummary"]["included"] = len(status["runs"])
        text = _dumps(status)
    if len(text.encode("ascii")) > MAX_BYTES:
        raise ExportError("status exceeds the size cap")
    return text


def failed_envelope(reason, now=None):
    safe = _PATHLIKE.sub("<path>", str(reason))[:MAX_STR] or "export failed"
    return {"schemaVersion": SCHEMA_VERSION, "kind": KIND, "state": "FAILED",
            "generatedAt": _now_iso(now), "failure": safe}


def atomic_write(path, text):
    """Temp file in the same directory, fsync, os.replace; no stray temp file on failure."""
    d = os.path.dirname(path)
    tmp = os.path.join(d, ".%s.tmp%d" % (os.path.basename(path), os.getpid()))
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
        with os.fdopen(fd, "w") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, path)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise
    try:
        dfd = os.open(d, os.O_RDONLY)
        try:
            os.fsync(dfd)
        finally:
            os.close(dfd)
    except OSError:
        pass


def _check_out(out, protected):
    if not out or not os.path.isabs(out):
        raise ExportError("output path must be absolute")
    if os.path.islink(out) or os.path.isdir(out):
        raise ExportError("output path is a symlink or directory")
    if not os.path.isdir(os.path.dirname(out)):
        raise ExportError("output directory does not exist")
    real = os.path.realpath(out)
    for p in protected:
        if os.path.realpath(p) == real:
            raise ExportError("output path equals an input file")


def export(out, ledger_path=PROJECT_LEDGER, anchor_path=PROJECT_ANCHOR, pin_path=PROJECT_HOLDOUT,
           pin_record_path=PROJECT_PIN_RECORD, now=None):
    """Write the OK status (or a FAILED envelope on error). Returns (exit_code, message)."""
    try:
        _check_out(out, (ledger_path, anchor_path, pin_path, pin_record_path))
    except ExportError as e:
        return 2, "refused: %s" % e              # no valid out path, nothing is written
    try:
        text = render(build_status(ledger_path, anchor_path, pin_path, pin_record_path, now))
        atomic_write(out, text)
        return 0, "OK written (%d bytes)" % len(text)
    except Exception as e:                       # any failure: try to leave an honest FAILED envelope
        reason = str(e) if isinstance(e, ExportError) else "unexpected %s" % type(e).__name__
        try:
            atomic_write(out, _dumps(failed_envelope(reason, now)))
        except Exception:
            return 1, "FAILED and could not write the FAILED envelope: %s" % _PATHLIKE.sub("<path>", reason)
        return 1, "FAILED written: %s" % _PATHLIKE.sub("<path>", reason)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Read-only ledger status exporter (writes one file).")
    ap.add_argument("--out", help="absolute output path (or env %s)" % ENV_OUT)
    ap.add_argument("--ledger", default=PROJECT_LEDGER)
    ap.add_argument("--anchor", dest="anchor_file", default=PROJECT_ANCHOR)
    ap.add_argument("--holdout", default=PROJECT_HOLDOUT)
    ap.add_argument("--pin-record", default=PROJECT_PIN_RECORD)
    a = ap.parse_args(argv)
    out = a.out or os.environ.get(ENV_OUT)
    if not out:
        print("refused: give --out or set %s (no default path)" % ENV_OUT, file=sys.stderr)
        return 2
    code, msg = export(out, a.ledger, a.anchor_file, a.holdout, a.pin_record)
    print(msg, file=sys.stderr if code else sys.stdout)
    return code


if __name__ == "__main__":
    sys.exit(main())
