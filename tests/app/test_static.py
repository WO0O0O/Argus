"""Static checks: the app has no write-capable code; the front end has no HTML injection or hard-coded findings;
holdout and candidate claims depend on data."""
import ast
import json
import os
import re
import unittest
from unittest import mock

from app import data
from app.data import Store

APP = os.path.dirname(data.__file__)
PY_FILES = [os.path.join(APP, n) for n in sorted(os.listdir(APP)) if n.endswith(".py")]
STATIC = os.path.join(APP, "static")

FORBIDDEN_NAMES = {"eval", "exec", "compile", "__import__", "system", "popen", "Popen", "remove", "unlink", "rename", "replace",
                   "rmdir", "removedirs", "makedirs", "mkdir", "truncate", "chmod", "chown", "writelines", "write_text",
                   "write_bytes", "copy", "copyfile", "move", "rmtree", "symlink", "link", "fsync", "ftruncate", "utime",
                   "check_output", "check_call", "call", "spawn", "fork", "execv", "execvp", "startfile"}
FORBIDDEN_IMPORTS = {"shutil", "tempfile", "ctypes", "pickle", "marshal", "socketserver_unsafe", "importlib", "sqlite3"}
ALLOWED_WRITE_ATTR_CHAINS = {"self.wfile.write", "sys.stderr.write"}      # HTTP response body and error log only


def _chain(node):
    parts = []
    while isinstance(node, ast.Attribute):
        parts.append(node.attr)
        node = node.value
    if isinstance(node, ast.Name):
        parts.append(node.id)
    return ".".join(reversed(parts))


class NoWriteCapableCode(unittest.TestCase):
    def test_python_files_found(self):
        self.assertGreaterEqual(len(PY_FILES), 3)

    def test_ast_has_no_write_calls_or_dangerous_imports(self):
        for path in PY_FILES:
            with open(path) as fh:
                tree = ast.parse(fh.read(), path)
            for node in ast.walk(tree):
                if isinstance(node, (ast.Import, ast.ImportFrom)):
                    names = [a.name for a in node.names] + ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
                    for n in names:
                        self.assertNotIn(n.split(".")[0], FORBIDDEN_IMPORTS, (path, n))
                if not isinstance(node, ast.Call):
                    continue
                chain = _chain(node.func)
                last = chain.split(".")[-1] if chain else (node.func.id if isinstance(node.func, ast.Name) else "")
                where = "%s:%d %s" % (os.path.basename(path), node.lineno, chain)
                if chain not in ("re.compile", "argv.remove"):          # list.remove on the CLI arguments is not a file call
                    self.assertNotIn(last, FORBIDDEN_NAMES, where)
                if last == "write":
                    self.assertIn(chain, ALLOWED_WRITE_ATTR_CHAINS, where)
                if last == "open" and chain in ("open", "os.open", "io.open"):
                    self.assertEqual(chain, "open", where)               # os.open (flags) is not used at all
                    mode = None
                    if len(node.args) > 1:
                        mode = node.args[1]
                    for kw in node.keywords:
                        if kw.arg == "mode":
                            mode = kw.value
                    if mode is None:
                        continue                                          # default 'r'
                    self.assertIsInstance(mode, ast.Constant, where)      # a computed mode could hide a write
                    self.assertFalse(set(str(mode.value)) & set("wax+"), where)
                if chain.startswith("subprocess."):
                    self.assertEqual(chain, "subprocess.run", where)
                    first = node.args[0]
                    self.assertIsInstance(first, ast.List, where)
                    self.assertEqual(first.elts[0].value, "lsof", where)          # the one fixed, read-only command
                    for kw in node.keywords:
                        self.assertNotEqual(kw.arg, "shell", where)

    def test_only_lsof_subprocess_exists(self):
        n = 0
        for path in PY_FILES:
            with open(path) as fh:
                n += len(re.findall(r"subprocess\.run\(", fh.read()))
        self.assertEqual(n, 1)

    def test_no_http_method_handlers_beyond_get_head(self):
        with open(os.path.join(APP, "server.py")) as fh:
            tree = ast.parse(fh.read())
        defined = {n.name for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name.startswith("do_")}
        self.assertEqual(defined, {"do_GET", "do_HEAD", "do_POST"})
        post = [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "do_POST"][0]
        routes = {n.value for n in ast.walk(post) if isinstance(n, ast.Constant) and isinstance(n.value, str) and n.value.startswith("/api/")}
        self.assertEqual(routes, {"/api/run-preview", "/api/run-start"})       # the only two POST routes
        imports = [n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and (n.module or "").startswith("src")]
        self.assertEqual(imports, ["src.explore"])                              # the only engine-side import is the guarded runner


class FrontEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(os.path.join(STATIC, "app.js")) as fh:
            cls.js = fh.read()
        with open(os.path.join(STATIC, "index.html")) as fh:
            cls.html = fh.read()

    def test_no_html_injection_or_dynamic_code(self):
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function", "setTimeout(\"",
                    "setInterval(\"", "srcdoc", "javascript:"):
            self.assertNotIn(bad, self.js, bad)

    def test_html_has_no_inline_script_style_or_handlers(self):
        for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", self.html, re.S):
            self.assertIn("src=", m.group(1))
            self.assertEqual(m.group(2).strip(), "")
        self.assertIsNone(re.search(r"\son[a-z]+\s*=", self.html))
        self.assertIsNone(re.search(r"\sstyle\s*=", self.html))
        self.assertNotIn("<style", self.html)

    def test_default_sort_is_deflated_sharpe(self):
        self.assertIn('sortKey: "deflatedSharpe"', self.js)
        self.assertIn("sortDir: -1", self.js)

    def test_no_hard_coded_findings_or_thresholds(self):
        for bad in ("None has so far", "10 bps", "5 of 7", "95%", "Needs 95", "needs 95"):
            self.assertNotIn(bad, self.js, bad)

    def test_page_derives_holdout_and_candidates_from_data(self):
        self.assertIsNotNone(re.search(r'sealed \? "[^"]*SEALED" : "CHECK!', self.js))
        self.assertIn("st.holdoutSealed", self.js)
        self.assertIn("ov.candidates", self.js)

    def test_shared_banner_exists_and_is_rendered_for_every_tab(self):
        self.assertIn('id="sharedbanner"', self.html)
        self.assertIn("renderBanner()", self.js)
        self.assertIn("dt !== n", self.js)
        # the banner sits outside the per-tab sections, so it is visible on Overview, Runs and Compare alike
        self.assertLess(self.html.index('id="sharedbanner"'), self.html.index('id="view-overview"'))


def _fake_build_status(status="CONFIRMED", unlocked=False, pin_match=True, count=207):
    return {"ledger": {"lineCount": 1, "anchorMatch": True},
            "holdout": {"id": "h", "status": status, "unlocked": unlocked, "pinHashMatches": pin_match},
            "trials": {"count": count, "distinct": count, "informational": 0}, "costs": {"calibrated": False, "banner": "x"},
            "runsSummary": {"total": 1}, "runs": []}


class DataDrivenClaims(unittest.TestCase):
    def test_holdout_sealed_only_when_confirmed_locked_and_pin_matches(self):
        from src.export import ledger_status as ts
        cases = [(("CONFIRMED", False, True), True), (("PROPOSED", False, True), False), (("CONFIRMED", True, True), False),
                 (("CONFIRMED", False, False), False), (("CONFIRMED", False, None), False)]
        for args, want in cases:
            with mock.patch.object(ts, "build_status", return_value=_fake_build_status(*args)):
                self.assertIs(Store().ledger_status()["holdoutSealed"], want, args)

    def test_overview_does_not_claim_sealed_when_not_sealed(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            res = os.path.join(t, "r.jsonl")
            with open(res, "w") as fh:
                fh.write(json.dumps({"type": "meta", "first_ts": 1514764800, "last_ts": 1759190340, "rows": 5}) + "\n")
            s = Store(res, os.path.join(t, "a.json"))
            sealed = s.overview({"holdoutSealed": True})["dataRange"]["note"]
            self.assertIn("sealed holdout", sealed)
            for st in ({"holdoutSealed": False}, {}, None):
                note = s.overview(st)["dataRange"]["note"]
                self.assertNotIn("is a sealed holdout", note)
                self.assertIn("NOT confirmed sealed", note)

    def test_candidate_count_comes_from_labels(self):
        import tempfile
        with tempfile.TemporaryDirectory() as t:
            res = os.path.join(t, "r.jsonl")
            ana = os.path.join(t, "a.json")
            open(res, "w").close()
            for labels, want in ((["NULL", "NULL"], 0), (["NULL", "CANDIDATE", "CANDIDATE (regime-limited: bear)"], 2)):
                with open(ana, "w") as fh:
                    json.dump({"n_trials_ledger": 5, "configs": {"c%d" % i: {"label": l, "dsr": {"dsr": 0.5}} for i, l in enumerate(labels)}}, fh)
                ov = Store(res, ana).overview({"holdoutSealed": True})
                self.assertEqual(ov["candidates"], want)
                self.assertEqual("None passed" in " ".join(ov["headline"]), want == 0)
                self.assertNotIn("95", " ".join(ov["headline"]))

    def test_python_source_has_no_hard_coded_gate_numbers(self):
        with open(data.__file__) as fh:
            src = fh.read()
        self.assertNotIn("DSR_GATE", src)
        self.assertNotIn("at least %d%%", src)


if __name__ == "__main__":
    unittest.main()
