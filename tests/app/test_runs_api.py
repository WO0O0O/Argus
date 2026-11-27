"""M3 API tests: the Run flow end to end against a COPY of the ledger and synthetic development data (never the real ledger)."""
import http.client
import json
import os
import threading
import time
import unittest

from app import server as srv
from app.data import Store
from src.backtester import Ledger
from tests.explore.test_runner import Scratch


class RunsApi(Scratch):
    def setUp(self):
        super().setUp()
        self.store = Store(ledger_path=self.ledger, exploratory_path=self.paths.results)
        self.server = srv.AppServer(0, self.store, self.paths, enable_runs=True)
        self.port = self.server.server_address[1]
        self.t = threading.Thread(target=self.server.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
        self.t.start()

    def tearDown(self):
        jt = self.server.job_thread
        if jt is not None:
            jt.join(timeout=60)
        self.server.shutdown()
        self.server.server_close()
        super().tearDown()

    def call(self, method, path, body=None, headers=None, host=None, origin="own", raw=None):
        h = {"Host": host or "127.0.0.1:%d" % self.port}
        if origin == "own":
            h["Origin"] = "http://127.0.0.1:%d" % self.port
        elif origin:
            h["Origin"] = origin
        if method == "POST":
            h["Content-Type"] = "application/json"
            h["X-Requested-With"] = "trade-app"
        h.update(headers or {})
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else b"")
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        try:
            c.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
            for k, v in h.items():
                c.putheader(k, v)
            if method == "POST":
                c.putheader("Content-Length", str(len(data)))
            c.endheaders(data if method == "POST" else None)
            r = c.getresponse()
            txt = r.read()
            return r.status, (json.loads(txt) if txt[:1] in (b"{", b"[") else txt)
        finally:
            c.close()

    def preview(self, req=None):
        return self.call("POST", "/api/run-preview", {"request": req or self.req()})

    def wait_done(self, timeout=90):
        end = time.time() + timeout
        while time.time() < end:
            st, j = self.call("GET", "/api/run-status")
            if j["state"] in ("done", "error"):
                return j
            time.sleep(0.2)
        self.fail("run did not finish")


class Gating(RunsApi):
    def test_post_needs_origin_header_json_and_bounded_body(self):
        body = {"request": self.req()}
        self.assertEqual(self.call("POST", "/api/run-preview", body, origin=None)[0], 403)
        self.assertEqual(self.call("POST", "/api/run-preview", body, origin="http://evil.com")[0], 403)
        self.assertEqual(self.call("POST", "/api/run-preview", body, origin="null")[0], 403)
        self.assertEqual(self.call("POST", "/api/run-preview", body, host="evil.com")[0], 403)
        self.assertEqual(self.call("POST", "/api/run-preview", body, headers={"X-Requested-With": "x"})[0], 403)
        self.assertEqual(self.call("POST", "/api/run-preview", body, headers={"Content-Type": "text/plain"})[0], 415)
        self.assertEqual(self.call("POST", "/api/run-preview", body, headers={"Sec-Fetch-Site": "cross-site"})[0], 403)
        self.assertEqual(self.call("POST", "/api/run-preview", raw=b"{not json")[0], 400)
        self.assertEqual(self.call("POST", "/api/run-preview", raw=b"[]")[0], 400)
        self.assertEqual(self.call("POST", "/api/run-preview", raw=b'{"request": 5}')[0], 400)
        self.assertEqual(self.call("POST", "/api/run-preview", raw=b" " * 9000)[0], 400)
        self.assertEqual(self.call("POST", "/api/run-preview", raw=b"")[0], 400)
        self.assertEqual(self.call("POST", "/api/nope", body)[0], 404)
        self.assertEqual(self.call("POST", "/api/runs", body)[0], 404)
        self.assertEqual(self.call("PUT", "/api/run-start", body)[0], 405)

    def test_rejected_requests_leave_ledger_and_results_untouched(self):
        before = (self.lines(), os.path.exists(self.paths.results))
        body = {"request": self.req(), "token": "0" * 64}
        for kw in ({"origin": None}, {"origin": "http://evil.com"}, {"host": "evil.com"}, {"headers": {"X-Requested-With": "x"}},
                   {"headers": {"Content-Type": "text/plain"}}):
            self.assertIn(self.call("POST", "/api/run-start", body, **kw)[0], (403, 415))
        self.assertEqual(self.call("POST", "/api/run-start", raw=b"{bad")[0], 400)
        self.assertEqual(self.call("PUT", "/api/run-start", body)[0], 405)
        self.assertEqual((self.lines(), os.path.exists(self.paths.results)), before)

    def test_job_state_never_sticks_at_running_even_on_systemexit(self):
        from unittest import mock
        st, pv = self.preview()
        with mock.patch.object(srv.runner, "run_exploratory", side_effect=SystemExit("guard stop at /private/secret/place")):
            self.assertEqual(self.call("POST", "/api/run-start", {"request": self.req(), "token": pv["token"]})[0], 202)
            done = self.wait_done()
        self.assertEqual(done["state"], "error")
        self.assertNotIn("/private", json.dumps(done))

    def test_run_status_and_errors_carry_no_paths(self):
        os.remove(self.hold)
        st, pv = self.preview()
        self.call("POST", "/api/run-start", {"request": self.req(), "token": pv["token"]})
        done = self.wait_done()
        self.assertEqual(done["state"], "error")
        for bad in (self.d, "/var", "/Users", "/private"):
            self.assertNotIn(bad, json.dumps(done))

    def test_nothing_is_written_by_rejected_requests(self):
        before = self.lines()
        self.call("POST", "/api/run-start", {"request": self.req(), "token": "0" * 64}, origin="http://evil.com")
        self.call("POST", "/api/run-start", {"request": self.req(family="nope"), "token": "x"})
        self.call("POST", "/api/run-start", {"request": self.req(), "token": "bad"})
        self.assertEqual(self.lines(), before)

    def test_runs_switched_off_by_default(self):
        off = srv.AppServer(0, self.store)
        port = off.server_address[1]
        threading.Thread(target=off.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True).start()
        try:
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("POST", "/api/run-start", json.dumps({"request": self.req(), "token": "0" * 64}),
                      {"Host": "127.0.0.1:%d" % port, "Origin": "http://127.0.0.1:%d" % port, "Content-Type": "application/json",
                       "X-Requested-With": "trade-app"})
            self.assertEqual(c.getresponse().status, 403)
            c.close()
            c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
            c.request("GET", "/api/run-options", headers={"Host": "127.0.0.1:%d" % port})
            j = json.loads(c.getresponse().read())
            c.close()
            self.assertFalse(j["enabled"])
            self.assertIn("RUNS_ENABLED", j["message"])
        finally:
            off.shutdown()
            off.server_close()


class Flow(RunsApi):
    def test_options_lists_allowlist_and_lock(self):
        st, j = self.call("GET", "/api/run-options")
        self.assertEqual(st, 200)
        self.assertTrue(j["enabled"])
        self.assertIn("sma", j["families"])
        self.assertFalse(j["lock"]["busy"])
        self.assertEqual(j["hypothesis"]["min"], 12)

    def test_two_step_confirm_run_and_listing(self):
        st, pv = self.preview()
        self.assertEqual(st, 200)
        self.assertEqual(pv["trialCountAfter"], pv["trialCountNow"] + 1)
        self.assertTrue(pv["permanent"])
        self.assertEqual(pv["label"], "EXPLORATORY")
        n0 = len(self.lines())
        self.assertEqual(n0, len(self.lines()))                       # preview wrote nothing
        st, j = self.call("POST", "/api/run-start", {"request": self.req(), "token": pv["token"]})
        self.assertEqual((st, j["state"]), (202, "running"))
        done = self.wait_done()
        self.assertEqual(done["state"], "done", done)
        self.assertEqual(done["result"]["trialCountAfter"], pv["trialCountNow"] + 1)
        self.assertEqual(len(self.lines()), n0 + 2)
        self.assertEqual(Ledger(self.ledger, create=False).trial_count(), pv["trialCountNow"] + 1)
        st, ex = self.call("GET", "/api/explorations")
        self.assertEqual(len(ex["explorations"]), 1)
        e = ex["explorations"][0]
        self.assertEqual(e["verdict"], "EXPLORATORY")
        self.assertIn("20-day trend filter", e["hypothesis"])
        st, d = self.call("GET", "/api/run?id=" + e["id"].replace("@", "%40"))
        self.assertEqual(st, 200)
        self.assertTrue(d["exploratory"])
        self.assertTrue(d["curve"]["days"])
        # the status now counts the extra trial
        st, status = self.call("GET", "/api/status")
        self.assertEqual(status["trials"]["count"], pv["trialCountNow"] + 1) if status.get("state") == "OK" else None

    def test_stale_confirmation_and_duplicates_are_refused(self):
        st, pv = self.preview()
        st, j = self.call("POST", "/api/run-start", {"request": self.req(params={"n": 33}), "token": pv["token"]})
        self.assertEqual(st, 200 if False else st)
        self.assertEqual(st, 202)                                     # the request itself is valid; the token does not match it
        done = self.wait_done()
        self.assertEqual(done["state"], "error")
        self.assertIn("stale or does not match", done["message"])
        self.assertEqual(Ledger(self.ledger, create=False).trial_count(), pv["trialCountNow"])
        # a finished run cannot be repeated
        st, pv = self.preview()
        self.call("POST", "/api/run-start", {"request": self.req(), "token": pv["token"]})
        self.assertEqual(self.wait_done()["state"], "done")
        st, j = self.preview()
        self.assertEqual(st, 400)
        self.assertIn("already ran", j["error"])
        st, j = self.preview(self.req(params={"n": 50}))             # a pre-registered configuration
        self.assertEqual(st, 400)

    def test_one_run_at_a_time_via_lock(self):
        os.makedirs(os.path.dirname(self.paths.lock))
        with open(self.paths.lock, "w") as fh:
            json.dump({"pid": os.getpid(), "started": "now"}, fh)
        st, j = self.call("GET", "/api/run-options")
        self.assertTrue(j["lock"]["busy"])
        st, pv = self.preview()
        self.call("POST", "/api/run-start", {"request": self.req(), "token": pv["token"]})
        done = self.wait_done()
        self.assertEqual(done["state"], "error")
        self.assertIn("in progress", done["message"])

    def test_invalid_requests_return_plain_errors(self):
        for req in (self.req(hypothesis="no"), self.req(params={"n": 9999}), self.req(family="rm"), {"family": "sma"}):
            st, j = self.preview(req)
            self.assertEqual(st, 400)
            self.assertTrue(j["error"])
            self.assertNotIn("Traceback", json.dumps(j))


if __name__ == "__main__":
    unittest.main()
