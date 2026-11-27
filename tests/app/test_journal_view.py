"""Journal tab (work order 6): /api/journal is GET only with no parameter, behind the same strict CSP and host gate; the view re-validates the file; the page uses textContent only."""
import http.client
import json
import os
import re
import tempfile
import threading
import unittest

from app import journal as jv
from app import server as srv
from src.journal import store
from tests.app.test_server import FakeStore


def entry(i, **kw):
    d = {"kind": "entry", "v": 1, "id": i, "symbol": "BTCUSD", "side": "long", "entry_price": 100.0, "entry_time": "2026-11-24T09:00:00Z", "size": 0.25, "stop": 95.0, "target": 110.0,
         "thesis": "calm dollar", "tags": ["news", "fear-flush"], "radar_tier": "STRONG", "brief_score": 2, "context": {"radar_at_entry": {"state": "ok"}, "brief_at_entry": {"state": "ok"}}}
    d.update(kw)
    return d


def close(i, px=105.0, t="2026-11-24T10:00:00Z"):
    return {"kind": "close", "v": 1, "id": i, "exit_price": px, "exit_time": t, "reason": "target"}


def write(path, lines):
    with open(path, "w") as fh:
        for x in lines:
            fh.write((x if isinstance(x, str) else json.dumps(x)) + "\n")


class View(unittest.TestCase):
    def setUp(self):
        self.t = tempfile.TemporaryDirectory()
        self.addCleanup(self.t.cleanup)
        self.path = os.path.join(self.t.name, "journal.jsonl")

    def test_default_path_matches_store(self):
        self.assertEqual(os.path.realpath(jv.JOURNAL_PATH), os.path.realpath(store.JOURNAL_PATH))

    def test_absent(self):
        r = jv.JournalView(self.path).get()
        self.assertFalse(r["present"])
        self.assertIn("scripts/journal.py", r["message"])

    def test_rows_and_stats(self):
        write(self.path, [entry("T0001"), close("T0001"), entry("T0002", tags=["macro-regime"], radar_tier=None, brief_score=None), "garbage", entry("T0003", tags=["bogus"])])
        r = jv.JournalView(self.path).get()
        self.assertEqual((r["count"], r["shown"]), (2, 2))                              # the bogus-tag entry is dropped by the replay
        self.assertEqual([x["id"] for x in r["rows"]], ["T0002", "T0001"])
        self.assertEqual(r["overall"]["n"], 1)
        self.assertTrue(r["overall"]["underpowered"])
        self.assertEqual(r["byTag"]["news"]["n"], 1)
        self.assertEqual(r["rows"][1]["radar_state"], "ok")
        self.assertAlmostEqual(r["rows"][1]["ret"], 0.05)

    def test_symlink_is_ignored(self):
        write(self.path, [entry("T0001")])
        link = os.path.join(self.t.name, "l.jsonl")
        os.symlink(self.path, link)
        self.assertFalse(jv.JournalView(link).get()["present"])

    def test_rows_capped(self):
        write(self.path, [entry("T%04d" % i) for i in range(1, 260)])
        r = jv.JournalView(self.path).get()
        self.assertEqual((r["count"], r["shown"]), (259, jv.MAX_ROWS))


class Endpoint(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        p = os.path.join(cls.tmp.name, "journal.jsonl")
        write(p, [entry("T0001"), close("T0001")])
        res = os.path.join(cls.tmp.name, "results.jsonl")
        open(res, "w").close()
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "analysis.json")), journal=jv.JournalView(p))
        cls.port = cls.server.server_address[1]
        cls.th = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.th.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def req(self, method, path, headers=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        hd = {"Host": "127.0.0.1:%d" % self.port}
        hd.update(headers or {})
        c.request(method, path, headers=hd)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, dict(r.getheaders()), body

    def test_get_ok_with_strict_csp(self):
        st, hd, body = self.req("GET", "/api/journal")
        self.assertEqual(st, 200)
        self.assertEqual(json.loads(body)["overall"]["n"], 1)
        csp = hd["Content-Security-Policy"]
        self.assertIn("default-src 'none'", csp)
        self.assertIn("script-src 'self'", csp)
        self.assertNotIn("unsafe", csp)
        self.assertEqual(hd["Cache-Control"], "no-store")

    def test_parameters_refused_and_no_write_methods(self):
        self.assertEqual(self.req("GET", "/api/journal?file=/etc/passwd")[0], 400)
        for m in ("POST", "PUT", "DELETE", "PATCH"):
            self.assertNotEqual(self.req(m, "/api/journal")[0], 200)

    def test_bad_host_and_cross_site_refused(self):
        self.assertNotEqual(self.req("GET", "/api/journal", {"Host": "evil.example"})[0], 200)
        self.assertNotEqual(self.req("GET", "/api/journal", {"Sec-Fetch-Site": "cross-site"})[0], 200)


class FrontEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        d = os.path.join(os.path.dirname(jv.__file__), "static")
        cls.js, cls.html = open(os.path.join(d, "app.js")).read(), open(os.path.join(d, "index.html")).read()
        cls.seg = cls.js.split("function renderJournal")[1].split("// ---------- routing")[0]

    def test_tab_wired(self):
        self.assertIn('data-tab="journal"', self.html)
        self.assertIn('id="view-journal"', self.html)
        self.assertIn('"journal"', self.js)
        self.assertIn("renderJournal()", self.js)
        self.assertIn('api("/api/journal")', self.js)

    def test_text_only_and_no_links_or_forms_and_no_claim_of_edge(self):
        for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "href:", "<form", "method:", "POST", "localStorage"):
            self.assertNotIn(bad, self.seg, bad)
        self.assertEqual(len(re.findall(r"fetch\(", self.seg)), 0)                      # only through the shared api() helper, a GET
        self.assertIn("no claim of edge", self.seg)
        self.assertIn("UNDERPOWERED", self.seg)


if __name__ == "__main__":
    unittest.main()
