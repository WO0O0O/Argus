"""Tests for the read-only ledger status exporter (src/export/ledger_status.py). stdlib unittest (pytest collects it too).

Fixture ledgers are built WITHOUT the ledger's mutating API: lines are chained here with the ledger's own sha()/canon()
and a fixed timestamp, so the golden file is deterministic.
Set UPDATE_GOLDEN=1 to regenerate tests/golden/ledger_status_v1.json.
"""
import ast
import hashlib
import json
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from src.backtester.ledger import GENESIS, canon, sha
from src.export import ledger_status as ts

HERE = os.path.dirname(os.path.abspath(__file__))
GOLDEN = os.path.join(os.path.dirname(HERE), "golden", "ledger_status_v1.json")
SRC = os.path.join(os.path.dirname(os.path.dirname(HERE)), "src", "export", "ledger_status.py")
NOW = 1_793_000_000      # fixed clock for determinism
H = lambda c: c * 64     # noqa: E731

PIN_TEXT = json.dumps({"holdout_id": "fixture_holdout_v1", "status": "CONFIRMED"}, sort_keys=True) + "\n"


def run_line(strategy, split, scale, sharpe, dd, ret, informational=False):
    r = {"event": "run", "strategy_id": strategy, "family": strategy.split("@")[0],
         "params": {"k": 1}, "config": {"cost_scale": scale}, "config_hash": H("c"), "trial_key": sha([strategy, scale]),
         "data_hash": H("d"), "data_rows": 100, "split": split, "result_hash": H("e"),
         "metrics": {"sharpe_daily_ann": sharpe, "max_drawdown_pct": dd, "max_drawdown": 12.5, "return": ret}}
    if informational:
        r["informational"] = True
    return r


def chain(recs):
    out, prev, runs = [], GENESIS, 0
    for i, rec in enumerate(recs):
        rec = dict(rec)
        rec["idx"] = i
        if rec["event"] == "run":
            runs += 1
            rec["trial_index"] = runs
        rec["ts"] = "2026-10-01T00:00:%02dZ" % i
        rec["prev_hash"] = prev
        rec["hash"] = sha(rec)
        prev = rec["hash"]
        out.append(rec)
    return out


DEFAULT_RECS = [
    run_line("alpha@A", "dev_view", 1.0, 0.5, 0.25, 0.1),
    run_line("alpha@A", "dev_view", 1.5, None, 0.3, -0.05),
    {"event": "note", "text": "not a run"},
    run_line("beta@B", "replay_informational", 1.0, 1.2, 0.1, 0.2, informational=True),
    run_line("beta@B", "dev_view", 2.0, -0.4, 0.5, -0.3),
]


def write_ledger(path, recs, anchor_path=None, anchor_count=None):
    lines = chain(recs)
    with open(path, "w") as fh:
        for r in lines:
            fh.write(canon(r) + "\n")
    if anchor_path:
        n = len(lines) if anchor_count is None else anchor_count
        head = GENESIS if n == 0 else lines[n - 1]["hash"]
        with open(anchor_path, "w") as fh:
            fh.write("ledger  x\ncount  %d\nhead_hash  %s\nrecorded_utc  2026-10-01T00:00:00Z\nrecorded_by  fixture\n" % (n, head))
    return lines


def sha_file(p):
    with open(p, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


class Base(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp(prefix="tsx_")
        self.addCleanup(shutil.rmtree, self.d, True)
        self.led = os.path.join(self.d, "trials.jsonl")
        self.anc = os.path.join(self.d, "anchor.txt")
        self.pin = os.path.join(self.d, "holdout.json")
        self.rec = os.path.join(self.d, "pin_record.txt")
        outdir = os.path.join(self.d, "out")
        os.mkdir(outdir)
        self.out = os.path.join(outdir, "status.json")
        with open(self.pin, "w") as fh:
            fh.write(PIN_TEXT)
        with open(self.rec, "w") as fh:
            fh.write("sha256  %s\nstatus  CONFIRMED\n" % sha_file(self.pin))

    def build(self, recs=None, anchor=True, **kw):
        write_ledger(self.led, DEFAULT_RECS if recs is None else recs, self.anc if anchor else None, **kw)

    def export(self):
        return ts.export(self.out, self.led, self.anc, self.pin, self.rec, now=NOW)

    def load(self):
        with open(self.out) as fh:
            return json.load(fh)


class TestShape(Base):
    def test_ok_envelope_shape(self):
        self.build()
        code, _ = self.export()
        self.assertEqual(code, 0)
        s = self.load()
        self.assertEqual(s["schemaVersion"], 1)
        self.assertEqual(s["kind"], "ledger-status")
        self.assertEqual(s["state"], "OK")
        self.assertRegex(s["generatedAt"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertNotIn("heartbeatAt", s)
        self.assertNotIn("trialCounter", s)
        self.assertEqual(s["ledger"]["lineCount"], 5)
        self.assertEqual(s["ledger"]["headHash"], chain(DEFAULT_RECS)[-1]["hash"])
        self.assertTrue(s["ledger"]["anchorMatch"])
        self.assertEqual(s["holdout"], {"id": "fixture_holdout_v1", "status": "CONFIRMED", "unlocked": False,
                                        "pinHashMatches": True})
        self.assertEqual(s["trials"], {"count": 3, "distinct": 3, "informational": 1, "runLinesTotal": 4})
        self.assertEqual(s["costs"]["calibrated"], False)
        self.assertTrue(s["costs"]["banner"])
        self.assertEqual(s["runsSummary"], {"total": 4, "included": 4})
        r0 = s["runs"][0]
        self.assertEqual(r0["id"], "run-0")
        self.assertEqual(r0["ledgerLineIndex"], 0)
        self.assertEqual(r0["costScenario"], "cost_scale_1")
        self.assertEqual(s["runs"][1]["costScenario"], "cost_scale_1.5")
        self.assertEqual(r0["metrics"], {"sharpeDailyAnn": 0.5, "maxDrawdownFraction": 0.25, "totalReturn": 0.1})
        self.assertIsNone(s["runs"][1]["metrics"]["sharpeDailyAnn"])
        self.assertEqual(r0["configHash"], H("c"))
        self.assertEqual(r0["dataHash"], H("d"))
        self.assertNotIn("codeHash", r0)
        self.assertNotIn("label", r0)                      # never invented
        self.assertTrue(s["runs"][2]["informational"])
        self.assertEqual(s["runs"][3]["ledgerLineIndex"], 4)

    def test_input_hashes_valid(self):
        self.build()
        self.export()
        h = self.load()["inputHashes"]
        self.assertTrue(1 <= len(h) <= 50)
        for k, v in h.items():
            self.assertRegex(v, r"^[0-9a-f]{64}$", k)
        self.assertEqual(h["holdoutPinFileSha256"], sha_file(self.pin))
        self.assertEqual(h["ledgerHead"], chain(DEFAULT_RECS)[-1]["hash"])
        self.assertEqual(h["latestRunDataHash"], H("d"))

    def test_label_only_if_present(self):
        r = run_line("a@A", "dev_view", 1.0, 0.1, 0.1, 0.1)
        r["label"] = "EXPLORATORY"
        self.build([r])
        self.export()
        self.assertEqual(self.load()["runs"][0]["label"], "EXPLORATORY")

    def test_unlocked_true_from_unlock_event(self):
        self.build(DEFAULT_RECS + [{"event": "holdout_unlock", "holdout_id": "fixture_holdout_v1"}])
        self.export()
        self.assertTrue(self.load()["holdout"]["unlocked"])

    def test_pin_hash_matches_false_when_pin_edited(self):
        self.build()
        with open(self.pin, "w") as fh:
            fh.write(PIN_TEXT + " ")                      # edited after the hash was recorded
        self.assertEqual(self.export()[0], 0)
        s = self.load()
        self.assertEqual(s["state"], "OK")
        self.assertIs(s["holdout"]["pinHashMatches"], False)

    def test_pin_hash_matches_null_when_record_absent_or_invalid(self):
        self.build()
        os.remove(self.rec)
        self.assertEqual(self.export()[0], 0)
        self.assertIsNone(self.load()["holdout"]["pinHashMatches"])
        with open(self.rec, "w") as fh:
            fh.write("sha256  not-a-hash\n")
        self.assertEqual(self.export()[0], 0)
        self.assertIsNone(self.load()["holdout"]["pinHashMatches"])

    def test_anchor_mismatch_is_reported_false_not_failed(self):
        self.build(anchor_count=3)
        with open(self.anc) as fh:
            t = fh.read()
        with open(self.anc, "w") as fh:
            fh.write(re.sub(r"head_hash  \w+", "head_hash  " + H("f"), t))
        self.assertEqual(self.export()[0], 0)
        s = self.load()
        self.assertEqual(s["state"], "OK")
        self.assertFalse(s["ledger"]["anchorMatch"])

    def test_empty_ledger(self):
        self.build([])
        self.assertEqual(self.export()[0], 0)
        s = self.load()
        self.assertEqual(s["ledger"]["lineCount"], 0)
        self.assertEqual(s["ledger"]["headHash"], GENESIS)
        self.assertEqual(s["runs"], [])


class TestCaps(Base):
    def test_run_cap_500_keeps_most_recent(self):
        recs = [run_line("s@A", "dev_view", 1.0, 0.1, 0.1, 0.1) for _ in range(620)]
        self.build(recs)
        self.assertEqual(self.export()[0], 0)
        s = self.load()
        self.assertEqual(len(s["runs"]), 500)
        self.assertEqual(s["runs"][0]["ledgerLineIndex"], 120)
        self.assertEqual(s["runs"][-1]["ledgerLineIndex"], 619)
        self.assertEqual(s["runsSummary"], {"total": 620, "included": 500})
        self.assertLessEqual(os.path.getsize(self.out), 1_000_000)

    def test_size_cap_drops_oldest_runs(self):
        recs = [run_line("s%03d@A" % (i % 1000) + "x" * 150, "dev_view", 1.0, 0.1, 0.1, 0.1) for i in range(500)]
        self.build(recs)
        with mock.patch.object(ts, "MAX_BYTES", 60_000):
            self.assertEqual(self.export()[0], 0)
        s = self.load()
        self.assertLessEqual(os.path.getsize(self.out), 60_000)
        self.assertLess(len(s["runs"]), 500)
        self.assertEqual(s["runs"][-1]["ledgerLineIndex"], 499)
        self.assertEqual(s["runsSummary"]["included"], len(s["runs"]))

    def test_strings_capped_200(self):
        self.build([run_line("q" * 500 + "@A", "dev_view", 1.0, 0.1, 0.1, 0.1)])
        self.export()
        self.assertEqual(len(self.load()["runs"][0]["strategyId"]), 200)

    def test_size_cap_unfittable_is_failed(self):
        self.build()
        with mock.patch.object(ts, "MAX_BYTES", 10):
            code, _ = self.export()
        self.assertEqual(code, 1)
        self.assertEqual(self.load()["state"], "FAILED")


class TestFailed(Base):
    def assert_failed(self, code_expected=1):
        code, _ = self.export()
        self.assertEqual(code, code_expected)
        s = self.load()
        self.assertEqual(s["state"], "FAILED")
        self.assertEqual(s["schemaVersion"], 1)
        self.assertEqual(s["kind"], "ledger-status")
        self.assertRegex(s["generatedAt"], r"^\d{4}-")
        self.assertTrue(0 < len(s["failure"]) <= 200)
        self.assertNotIn("/", s["failure"])                # no paths
        self.assertNotIn(self.d, s["failure"])
        self.assertNotIn("Traceback", s["failure"])
        return s

    def test_missing_ledger(self):
        write_ledger(os.path.join(self.d, "other.jsonl"), [])
        self.assert_failed()
        self.assertFalse(os.path.exists(self.led), "exporter must not create the ledger")

    def test_corrupt_ledger_line(self):
        self.build()
        with open(self.led, "a") as fh:
            fh.write("{not json\n")
        s = self.assert_failed()
        self.assertEqual(s["failure"], "ledger has an unparseable line")

    def test_bad_pin_status(self):
        self.build()
        with open(self.pin, "w") as fh:
            fh.write(json.dumps({"holdout_id": "x", "status": "UNLOCKED"}))
        self.assert_failed()

    def test_missing_pin(self):
        self.build()
        os.remove(self.pin)
        self.assert_failed()

    def test_unexpected_exception_is_failed_without_stack(self):
        self.build()
        with mock.patch.object(ts, "build_status", side_effect=RuntimeError("boom /secret/path")):
            code, _ = self.export()
        self.assertEqual(code, 1)
        f = self.load()["failure"]
        self.assertNotIn("secret", f)
        self.assertIn("RuntimeError", f)

    def test_failed_replaces_previous_ok_file(self):
        self.build()
        self.assertEqual(self.export()[0], 0)
        os.remove(self.led)
        self.assert_failed()

    def test_relative_out_refused_nothing_written(self):
        self.build()
        code, _ = ts.export("status.json", self.led, self.anc, self.pin, self.rec, now=NOW)
        self.assertEqual(code, 2)

    def test_out_dir_missing_refused(self):
        self.build()
        code, _ = ts.export(os.path.join(self.d, "nope", "s.json"), self.led, self.anc, self.pin, self.rec, now=NOW)
        self.assertEqual(code, 2)

    def test_out_equal_input_refused_and_input_untouched(self):
        self.build()
        before = sha_file(self.led)
        code, _ = ts.export(self.led, self.led, self.anc, self.pin, self.rec, now=NOW)
        self.assertEqual(code, 2)
        self.assertEqual(sha_file(self.led), before)

    def test_symlink_out_refused_target_untouched(self):
        self.build()
        target = os.path.join(self.d, "elsewhere.json")
        with open(target, "w") as fh:
            fh.write("keep")
        os.symlink(target, self.out)
        code, _ = self.export()
        self.assertEqual(code, 2)
        with open(target) as fh:
            self.assertEqual(fh.read(), "keep")

    def test_symlink_to_input_refused_input_untouched(self):
        self.build()
        os.symlink(self.led, self.out)
        before = sha_file(self.led)
        code, _ = self.export()
        self.assertEqual(code, 2)
        self.assertEqual(sha_file(self.led), before)

    def test_directory_target_refused(self):
        self.build()
        os.mkdir(os.path.join(self.d, "dirout"))
        code, _ = ts.export(os.path.join(self.d, "dirout"), self.led, self.anc, self.pin, self.rec, now=NOW)
        self.assertEqual(code, 2)

    def test_parent_directory_symlink_is_allowed(self):
        self.build()
        link = os.path.join(self.d, "linkdir")
        os.symlink(os.path.dirname(self.out), link)
        code, _ = ts.export(os.path.join(link, "via.json"), self.led, self.anc, self.pin, self.rec, now=NOW)
        self.assertEqual(code, 0)
        self.assertTrue(os.path.exists(os.path.join(os.path.dirname(self.out), "via.json")))

    def test_cli_requires_out(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop(ts.ENV_OUT, None)
            self.assertEqual(ts.main([]), 2)

    def test_cli_env_out(self):
        self.build()
        with mock.patch.dict(os.environ, {ts.ENV_OUT: self.out}):
            rc = ts.main(["--ledger", self.led, "--anchor", self.anc, "--holdout", self.pin, "--pin-record", self.rec])
        self.assertEqual(rc, 0)
        self.assertEqual(self.load()["state"], "OK")


FORBIDDEN_CALLS = {"append", "unlock", "write_anchor", "anchor", "_atomic_write"}
# Any import path component that is risk, live, execution/broker, network or an http/socket/subprocess module.
BAD_MODULE = re.compile(r"(^|\.)(risk|live|execution|broker\w*|network\w*|http\w*|socket\w*|subprocess|requests|urllib\w*|MetaTrader5)(\.|$)")
# os-level process/command execution (attribute on the name 'os').
OS_EXEC = {"system", "popen", "spawnl", "spawnle", "spawnlp", "spawnlpe", "spawnv", "spawnve", "spawnvp", "spawnvpe",
           "execl", "execle", "execlp", "execlpe", "execv", "execve", "execvp", "execvpe"}


def _dynamic_import_violation(call):
    """Flag __import__(...) and import_module(...) calls that are not a constant, allowed module name.
    A constant name matching BAD_MODULE is flagged; a non-constant name is flagged (cannot be checked, so refused)."""
    f = call.func
    is_dyn = ((isinstance(f, ast.Name) and f.id in ("__import__", "import_module"))
              or (isinstance(f, ast.Attribute) and f.attr == "import_module"))
    if not is_dyn:
        return None
    arg = call.args[0] if call.args else None
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str) and not BAD_MODULE.search(arg.value):
        return None
    if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
        return "dynamic import of %s" % arg.value
    return "dynamic import with non-constant name"


def scan_source(text):
    """Return a list of read-only violations found in python source text."""
    bad = []
    tree = ast.parse(text)
    for n in ast.walk(tree):
        if isinstance(n, ast.Attribute) and n.attr in FORBIDDEN_CALLS:
            bad.append("attribute .%s" % n.attr)
        if isinstance(n, ast.Name) and n.id in FORBIDDEN_CALLS:
            bad.append("name %s" % n.id)
        if isinstance(n, ast.ImportFrom) and n.module and BAD_MODULE.search(n.module):
            bad.append("import from %s" % n.module)
        if isinstance(n, ast.ImportFrom):
            for a in n.names:
                if a.name in FORBIDDEN_CALLS or a.name == "PROJECT_LEDGER_CREATE":
                    bad.append("imports %s" % a.name)
                if BAD_MODULE.search(a.name):                      # e.g. 'from src import risk'
                    bad.append("imports module %s" % a.name)
        if isinstance(n, ast.Import):
            for a in n.names:
                if BAD_MODULE.search(a.name):
                    bad.append("import %s" % a.name)
        if (isinstance(n, ast.Attribute) and n.attr in OS_EXEC and isinstance(n.value, ast.Name)
                and n.value.id == "os"):
            bad.append("os.%s" % n.attr)
        if isinstance(n, ast.Call):
            msg = _dynamic_import_violation(n)
            if msg:
                bad.append(msg)
    for w in ("write_anchor", "create=True", "requests", "urllib", "socket", "subprocess", "MetaTrader", "os.system"):
        if w in text:
            bad.append("text %s" % w)
    return bad


class TestReadOnly(Base):
    def test_source_scan_clean(self):
        with open(SRC) as fh:
            text = fh.read()
        self.assertEqual(scan_source(text), [])
        self.assertIn("create=False", text)

    def test_scan_negative_self_check(self):
        self.assertTrue(scan_source("led.append({})\n"))
        self.assertTrue(scan_source("ds.unlock('x')\n"))
        self.assertTrue(scan_source("from src.backtester.ledger import write_anchor\n"))
        self.assertTrue(scan_source("from src.risk.risk_manager import X\n"))
        self.assertTrue(scan_source("import src.risk\n"))
        self.assertTrue(scan_source("from src import risk\n"))
        self.assertTrue(scan_source("from src.live import runner\n"))
        self.assertTrue(scan_source("import src.live.x\n"))
        self.assertTrue(scan_source("from src.execution.mt5_client import C\n"))
        self.assertTrue(scan_source("import broker_api\n"))
        self.assertTrue(scan_source("import http.client\n"))
        self.assertTrue(scan_source("from http import client\n"))
        self.assertTrue(scan_source("import subprocess\n"))
        self.assertTrue(scan_source("from subprocess import run\n"))
        self.assertTrue(scan_source("import os\nos.system('x')\n"))
        self.assertTrue(scan_source("import os\nos.popen('x')\n"))
        self.assertTrue(scan_source("import os\nos.execv('x', [])\n"))
        self.assertTrue(scan_source("import importlib\nimportlib.import_module(\"src.risk\")\n"))
        self.assertTrue(scan_source("import importlib\nimportlib.import_module(\"src.risk.risk_manager\")\n"))
        self.assertTrue(scan_source("from importlib import import_module\nimport_module(\"src.live\")\n"))
        self.assertTrue(scan_source("__import__(\"src.risk\")\n"))
        self.assertTrue(scan_source("__import__(\"subprocess\")\n"))
        self.assertTrue(scan_source("import importlib\nimportlib.import_module(\"src\" + \".risk\")\n"))
        self.assertTrue(scan_source("name = 'x'\n__import__(name)\n"))
        self.assertTrue(scan_source("L = Ledger(p, create=True)\n"))
        self.assertEqual(scan_source("x = 1\n"), [])
        self.assertEqual(scan_source("import importlib\nimportlib.import_module(\"json\")\n"), [])
        self.assertEqual(scan_source("__import__(\"json\")\n"), [])

    def test_inputs_byte_identical_after_export(self):
        self.build()
        paths = (self.led, self.anc, self.pin, self.rec)
        before = {p: (sha_file(p), os.stat(p).st_mtime_ns) for p in paths}
        self.assertEqual(self.export()[0], 0)
        self.assertEqual({p: (sha_file(p), os.stat(p).st_mtime_ns) for p in paths}, before)
        self.assertEqual(sorted(os.listdir(self.d)), sorted(["trials.jsonl", "anchor.txt", "holdout.json", "pin_record.txt", "out"]))

    def test_only_one_file_written(self):
        self.build()
        self.export()
        self.assertEqual(os.listdir(os.path.dirname(self.out)), ["status.json"])


class TestAtomic(Base):
    def test_failed_replace_leaves_old_file_and_no_temp(self):
        self.build()
        self.assertEqual(self.export()[0], 0)
        old = sha_file(self.out)
        with mock.patch("os.replace", side_effect=OSError("disk")):
            with self.assertRaises(OSError):
                ts.atomic_write(self.out, "new content")
        self.assertEqual(sha_file(self.out), old)
        self.assertEqual(os.listdir(os.path.dirname(self.out)), ["status.json"])

    def test_temp_in_same_dir_and_fsync_before_replace(self):
        order, seen = [], {}
        real_fsync, real_replace = os.fsync, os.replace

        def fs(fd):
            order.append("fsync")
            return real_fsync(fd)

        def rp(a, b):
            order.append("replace")
            seen["a"], seen["b"] = a, b
            return real_replace(a, b)

        with mock.patch("os.fsync", fs), mock.patch("os.replace", rp):
            ts.atomic_write(self.out, "hello")
        self.assertLess(order.index("fsync"), order.index("replace"))
        self.assertEqual(os.path.dirname(seen["a"]), os.path.dirname(seen["b"]))
        self.assertEqual(seen["b"], self.out)
        with open(self.out) as fh:
            self.assertEqual(fh.read(), "hello")


class TestGolden(Base):
    def test_golden_matches_fixture_export(self):
        self.build()
        self.assertEqual(self.export()[0], 0)
        with open(self.out) as fh:
            got = fh.read()
        if os.environ.get("UPDATE_GOLDEN") == "1":
            os.makedirs(os.path.dirname(GOLDEN), exist_ok=True)
            with open(GOLDEN, "w") as fh:
                fh.write(got)
        with open(GOLDEN) as fh:
            self.assertEqual(got, fh.read())

    def test_golden_failed_sample_exists_shape(self):
        s = ts.failed_envelope("ledger file missing", now=NOW)
        self.assertEqual(sorted(s), ["failure", "generatedAt", "kind", "schemaVersion", "state"])


if __name__ == "__main__":
    unittest.main()
