"""Server gating tests for app/server.py: Host/Origin/Sec-Fetch-Site, methods, path traversal, malformed input, headers."""
import http.client
import json
import os
import socket
import tempfile
import threading
import unittest

from app import server as srv
from app.data import Store


class FakeStore(Store):
    def ledger_status(self):
        return {"state": "OK", "ledger": {"lineCount": 1, "anchorMatch": True}, "holdout": {"id": "h", "status": "CONFIRMED", "unlocked": False,
                "pinHashMatches": True}, "trials": {"count": 2, "distinct": 2, "informational": 0}, "costs": {"calibrated": False, "banner": "x"},
                "holdoutSealed": True}


def _run(sid, scn):
    days = list(range(17890, 17910))
    return {"type": "run", "strategy_id": sid, "family": sid.split("@")[0], "scenario": scn, "params": {"n": 50}, "n_trades": 1,
            "days": days, "equity": [10000.0 * 1.01 ** i for i in range(20)], "trades": [[1514764860, 1514851260, 5.0]]}


class Base(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        res = os.path.join(cls.tmp.name, "results.jsonl")
        with open(res, "w") as fh:
            fh.write(json.dumps(_run("sma@N50", "S10F5")) + "\n")
        cls.server = srv.AppServer(0, FakeStore(res, os.path.join(cls.tmp.name, "analysis.json")))
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()

    def req(self, method, path, headers=None, host="default", body=None):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            c.putheader("Host", "127.0.0.1:%d" % self.port if host == "default" else host) if host is not None else None
            for k, v in (headers or {}).items():
                c.putheader(k, v)
            c.putheader("Content-Length", str(len(body or b"")))
            c.endheaders(body)
            r = c.getresponse()
            return r.status, dict(r.getheaders()), r.read()
        finally:
            c.close()


class Gating(Base):
    def test_good_host_ok_for_both_loopback_names(self):
        for h in ("127.0.0.1:%d" % self.port, "localhost:%d" % self.port, "LOCALHOST:%d" % self.port):
            self.assertEqual(self.req("GET", "/api/health", host=h)[0], 200, h)

    def test_bad_or_missing_host_rejected_everywhere(self):
        for h in ("evil.com", "evil.com:%d" % self.port, "127.0.0.1", "127.0.0.1:1", "127.0.0.1.evil.com:%d" % self.port,
                  "localhost:%d.evil.com" % self.port, "", "[::1]:%d" % self.port):
            for path in ("/", "/api/status", "/api/runs", "/app.js", "/nope"):
                self.assertEqual(self.req("GET", path, host=h)[0], 403, (h, path))
        self.assertEqual(self.req("GET", "/api/health", host=None)[0], 403)

    def test_foreign_origin_rejected(self):
        for o in ("http://evil.com", "null", "https://127.0.0.1:%d" % self.port, "http://127.0.0.1", "http://localhost:1",
                  "http://127.0.0.1:%d.evil.com" % self.port, ""):
            self.assertEqual(self.req("GET", "/api/status", {"Origin": o})[0], 403, o)

    def test_own_origin_and_no_origin_ok(self):
        self.assertEqual(self.req("GET", "/api/status", {"Origin": "http://127.0.0.1:%d" % self.port})[0], 200)
        self.assertEqual(self.req("GET", "/api/status", {"Origin": "http://localhost:%d" % self.port})[0], 200)
        self.assertEqual(self.req("GET", "/api/status")[0], 200)

    def test_cross_site_fetch_metadata_rejected(self):
        for v in ("cross-site", "same-site", "bogus"):
            self.assertEqual(self.req("GET", "/api/runs", {"Sec-Fetch-Site": v})[0], 403, v)
        for v in ("same-origin", "none"):
            self.assertEqual(self.req("GET", "/api/runs", {"Sec-Fetch-Site": v})[0], 200, v)

    def test_only_get_and_head(self):
        for m in ("POST", "PUT", "DELETE", "PATCH", "OPTIONS"):
            want = 404 if m == "POST" else 405                 # POST exists only on the two run routes
            self.assertEqual(self.req(m, "/api/runs", body=b"{}")[0], want, m)
            self.assertEqual(self.req(m, "/api/runs", {"Origin": "http://evil.com"}, body=b"{}")[0], 403, m)   # gate first
            self.assertEqual(self.req(m, "/api/runs", host="evil.com", body=b"{}")[0], 403, m)
        st, _, body = self.req("HEAD", "/api/health")
        self.assertEqual((st, body), (200, b""))

    def test_security_headers_present(self):
        st, hdr, _ = self.req("GET", "/")
        self.assertEqual(st, 200)
        self.assertIn("default-src 'none'", hdr["Content-Security-Policy"])
        self.assertNotIn("unsafe-inline", hdr["Content-Security-Policy"])
        self.assertEqual(hdr["X-Content-Type-Options"], "nosniff")
        self.assertEqual(hdr["Cache-Control"], "no-store")

    def test_binds_loopback_only(self):
        self.assertEqual(self.server.server_address[0], "127.0.0.1")


class Paths(Base):
    def test_static_whitelist_only(self):
        for p in ("/", "/index.html", "/app.js", "/app.css"):
            self.assertEqual(self.req("GET", p)[0], 200, p)
        for p in ("/server.py", "/app/server.py", "/app/data.py", "/static/index.html", "/index.html/", "/APP.JS", "/app.js/",
                  "/.git/config", "/data/ledger/trials.jsonl", "/docs/phase2/holdout.json", "/api", "/api/", "/api/status/x"):
            self.assertEqual(self.req("GET", p)[0], 404, p)

    def test_traversal_attempts_never_leak_files(self):
        attempts = ["/../app/server.py", "/..%2fapp%2fserver.py", "/%2e%2e/%2e%2e/etc/passwd", "/static/../../etc/passwd",
                    "/app.js/../server.py", "/%252e%252e/etc/passwd", "//etc/passwd", "/....//....//etc/passwd",
                    "/app.js%00.py", "/index.html%00", "/\\..\\etc\\passwd", "/..;/etc/passwd", "/%c0%ae%c0%ae/etc/passwd"]
        for p in attempts:
            st, _, body = self.req("GET", p)
            self.assertIn(st, (400, 404), p)
            self.assertNotIn(b"root:", body)
            self.assertNotIn(b"import ", body)

    def test_absolute_form_and_odd_targets(self):
        for p in ("http://evil.com/", "*", "x"):
            try:
                st = self.req("GET", p)[0]
            except (http.client.HTTPException, OSError):
                continue                                   # the stdlib parser may refuse a malformed request line outright
            self.assertIn(st, (400, 403, 404), p)

    def test_overlong_target_rejected(self):
        self.assertIn(self.req("GET", "/api/run?id=" + "a" * 3000)[0], (400, 414))
        self.assertIn(self.req("GET", "/" + "a" * 70000)[0], (400, 404, 414))


class ApiInput(Base):
    def run_id_url(self, rid):
        from urllib.parse import quote
        return "/api/run?id=" + quote(rid, safe="")

    def test_valid_run_detail(self):
        st, hdr, body = self.req("GET", self.run_id_url("sma@N50~S10F5"))
        self.assertEqual(st, 200)
        self.assertIn("application/json", hdr["Content-Type"])
        d = json.loads(body)
        self.assertEqual(d["strategyId"], "sma@N50")
        self.assertTrue(d["curve"]["days"])

    def test_malformed_ids_and_queries(self):
        cases = {"/api/run": 400, "/api/run?id=": 400, "/api/run?id=a&id=b": 400, "/api/run?x=1": 400,
                 "/api/run?id=nope": 404, "/api/run?id=../../etc/passwd": 404, "/api/run?id=%00": 404,
                 "/api/run?id=<script>alert(1)</script>": 404, "/api/run?id=%ff%fe": 404, "/api/run?id=sma@N50~S10F5%00": 404,
                 "/api/run?id=" + "a" * 400: 400}
        for path, want in cases.items():
            st, _, body = self.req("GET", path)
            self.assertEqual(st, want, path)
            json.loads(body)                                # always valid JSON, never a traceback
            self.assertNotIn(b"Traceback", body)

    def test_too_many_query_fields_does_not_crash(self):
        q = "&".join("a%d=1" % i for i in range(50)) + "&id=sma@N50~S10F5"
        self.assertEqual(self.req("GET", "/api/run?" + q)[0], 400)

    def test_method_page_serves_the_how_we_test_document(self):
        st, _, body = self.req("GET", "/api/method")
        self.assertEqual(st, 200)
        txt = json.loads(body)["text"]
        for section in ("## Data", "## No looking ahead", "## Fills, costs and risk", "## The trial record", "## Deflation",
                        "## The sealed holdout", "## What is not modelled"):
            self.assertIn(section, txt)
        self.assertEqual(self.req("GET", "/api/method", host="evil.com")[0], 403)

    def test_status_and_runs_shapes(self):
        st, _, body = self.req("GET", "/api/status")
        s = json.loads(body)
        self.assertEqual(s["state"], "OK")
        self.assertIn("overview", s)
        self.assertEqual(len(json.loads(self.req("GET", "/api/runs")[2])["runs"]), 1)
        fam = json.loads(self.req("GET", "/api/families")[2])
        self.assertEqual([f["family"] for f in fam["families"]], ["sma"])
        self.assertEqual(self.req("GET", "/api/families", host="evil.com")[0], 403)

    def test_raw_garbage_request_does_not_kill_server(self):
        for junk in (b"\x00\x01\x02\r\n\r\n", b"GET\r\n\r\n", b"GET / HTTP/1.1\r\nHost\r\n\r\n", b"A" * 100000 + b"\r\n\r\n"):
            s = socket.create_connection(("127.0.0.1", self.port), timeout=3)
            try:
                s.sendall(junk)
                s.recv(4096)
            except OSError:
                pass
            finally:
                s.close()
        self.assertEqual(self.req("GET", "/api/health")[0], 200)


class Startup(unittest.TestCase):
    def test_port_in_use_is_detected(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        try:
            self.assertTrue(srv.port_in_use(s.getsockname()[1]))
        finally:
            s.close()

    def test_main_refuses_when_port_taken_and_bad_args(self):
        s = socket.socket()
        s.bind(("127.0.0.1", 0))
        s.listen(1)
        try:
            self.assertEqual(srv.main(["--port", str(s.getsockname()[1])]), 1)
        finally:
            s.close()
        self.assertEqual(srv.main(["--port", "abc"]), 2)
        self.assertEqual(srv.main(["--bogus"]), 2)
        self.assertEqual(srv.main(["--port", "99999"]), 2)


if __name__ == "__main__":
    unittest.main()
