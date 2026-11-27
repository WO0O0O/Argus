"""Shutdown must never abandon a running backtest: server wait_for_job and the trade.sh launcher (with a fake server)."""
import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest

from app import server as srv

Q4 = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


class WaitForJob(unittest.TestCase):
    def test_waits_for_a_running_job_and_says_so(self):
        class S:
            job_thread = threading.Thread(target=lambda: time.sleep(0.6))
        S.job_thread.start()
        msgs, hits = [], []
        t0 = time.time()
        self.assertTrue(srv.wait_for_job(S, on_interrupt=lambda: hits.append(1), log=lambda m, **k: msgs.append(m)))
        self.assertGreaterEqual(time.time() - t0, 0.5)
        self.assertEqual(hits, [1])
        self.assertIn("backtest is running", msgs[0])
        self.assertIn("Ctrl-C again to force", msgs[0])

    def test_no_job_returns_immediately(self):
        class S:
            job_thread = None
        self.assertFalse(srv.wait_for_job(S))


FAKE = """
import http.server, os, signal, sys, time
marker, port = sys.argv[1], int(sys.argv[3])
class H(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"ok")
    def log_message(self, *a): pass
srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), H)
def stop(*a):
    time.sleep(6)                      # a long "backtest" finishing during shutdown
    open(marker, "w").write("finished")
    os._exit(0)
signal.signal(signal.SIGTERM, lambda *a: __import__("threading").Thread(target=stop).start())
signal.signal(signal.SIGINT, lambda *a: None)
srv.serve_forever()
"""


class LauncherWaits(unittest.TestCase):
    def test_launcher_does_not_kill_a_running_job_and_second_interrupt_forces(self):
        import socket
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "fake_server.py")
            with open(fake, "w") as fh:
                fh.write(FAKE)
            marker = os.path.join(d, "marker")
            env = dict(os.environ, TRADE_SERVER=fake, TRADE_PORT=str(port), TRADE_NEWS_IMPACT=os.path.join(d, "noop_ni.py"))
            # the fake takes (marker, --port N): launcher passes "--port N", so wrap with a shim that prepends the marker
            shim = os.path.join(d, "shim.py")
            with open(shim, "w") as fh:
                fh.write("import sys, runpy\nsys.argv=[sys.argv[0], %r] + sys.argv[1:]\nrunpy.run_path(%r, run_name='__main__')\n" % (marker, fake))
            env["TRADE_SERVER"] = shim
            p = subprocess.Popen(["sh", os.path.join(Q4, "scripts", "trade.sh"), "--no-open"], env=env, start_new_session=True, preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                for _ in range(60):
                    try:
                        socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
                        break
                    except OSError:
                        time.sleep(0.25)
                else:
                    self.fail("fake server never came up")
                os.killpg(p.pid, signal.SIGINT)                    # first Ctrl-C
                time.sleep(4.5)                                    # the old launcher SIGKILLed after ~3 s
                self.assertIsNone(p.poll(), "launcher exited while the job was still running")
                self.assertFalse(os.path.exists(marker))
                p.wait(timeout=15)                                 # the job finishes (6 s), then everything exits
                self.assertEqual(open(marker).read(), "finished")
                self.assertEqual(p.returncode, 0)
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
            out = p.stdout.read()
            self.assertIn("Ctrl-C again to force", out)

    def test_second_interrupt_forces_the_quit(self):
        import socket
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        with tempfile.TemporaryDirectory() as d:
            fake = os.path.join(d, "fake_server.py")
            with open(fake, "w") as fh:
                fh.write(FAKE)
            marker = os.path.join(d, "marker")
            shim = os.path.join(d, "shim.py")
            with open(shim, "w") as fh:
                fh.write("import sys, runpy\nsys.argv=[sys.argv[0], %r] + sys.argv[1:]\nrunpy.run_path(%r, run_name='__main__')\n" % (marker, fake))
            env = dict(os.environ, TRADE_SERVER=shim, TRADE_PORT=str(port), TRADE_NEWS_IMPACT=os.path.join(d, "noop_ni.py"))
            p = subprocess.Popen(["sh", os.path.join(Q4, "scripts", "trade.sh"), "--no-open"], env=env, start_new_session=True, preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
                                 stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                for _ in range(60):
                    try:
                        socket.create_connection(("127.0.0.1", port), timeout=0.3).close()
                        break
                    except OSError:
                        time.sleep(0.25)
                else:
                    self.fail("fake server never came up")
                os.killpg(p.pid, signal.SIGINT)
                time.sleep(1.0)
                self.assertIsNone(p.poll())
                os.killpg(p.pid, signal.SIGINT)                    # second Ctrl-C
                p.wait(timeout=5)
                self.assertFalse(os.path.exists(marker))           # forced: the job never finished
            finally:
                if p.poll() is None:
                    os.killpg(p.pid, signal.SIGKILL)
                    p.wait()
                subprocess.run(["pkill", "-f", shim], check=False)


FAKE_HELPER = """
import os, signal, sys, time
d, name = os.environ["TRADE_TEST_DIR"], sys.argv[1]
open(os.path.join(d, name + ".started"), "w").write("1")
def stop(*a):
    open(os.path.join(d, name + ".stopped"), "w").write("1")
    os._exit(0)
signal.signal(signal.SIGTERM, stop)
time.sleep(60)
"""


class LauncherStartsEverything(unittest.TestCase):
    """B: one `trade` starts the app, the radar and (once a day) the brief log; stopping it stops all of them. Fakes only: no network, no real radar, nothing real is started."""

    def run_launcher(self, forward_line, extra=(), sig=signal.SIGINT):
        import socket
        s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: __import__("shutil").rmtree(d, ignore_errors=True))
        fake = os.path.join(d, "fake_server.py")
        shim = os.path.join(d, "shim.py")
        helper = os.path.join(d, "helper.py")
        with open(fake, "w") as fh:
            fh.write(FAKE.replace("time.sleep(6) ", "time.sleep(0.3) "))
        marker = os.path.join(d, "marker")
        with open(shim, "w") as fh:
            fh.write("import sys, runpy\nsys.argv=[sys.argv[0], %r] + sys.argv[1:]\nrunpy.run_path(%r, run_name='__main__')\n" % (marker, fake))
        for n in ("radar", "brief", "pressure", "newsimpact"):
            with open(os.path.join(d, n + ".py"), "w") as fh:
                fh.write(FAKE_HELPER.replace("sys.argv[1]", repr(n)))
        fwd = os.path.join(d, "forward_log.jsonl")
        if forward_line:
            with open(fwd, "w") as fh:
                fh.write(forward_line + "\n")
        env = dict(os.environ, TRADE_SERVER=shim, TRADE_PORT=str(port), TRADE_RADAR=os.path.join(d, "radar.py"), TRADE_BRIEF=os.path.join(d, "brief.py"), TRADE_PRESSURE=os.path.join(d, "pressure.py"), TRADE_NEWS_IMPACT=os.path.join(d, "newsimpact.py"),
                   TRADE_FORWARD_LOG=fwd, TRADE_TEST_DIR=d)
        p = subprocess.Popen(["sh", os.path.join(Q4, "scripts", "trade.sh"), "--no-open"] + list(extra), env=env, start_new_session=True, preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL),
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        import socket as so
        try:
            for _ in range(60):
                try:
                    so.create_connection(("127.0.0.1", port), timeout=0.3).close()
                    break
                except OSError:
                    time.sleep(0.25)
            else:
                self.fail("fake server never came up")
            time.sleep(1.5)
            started = {n: os.path.exists(os.path.join(d, n + ".started")) for n in ("radar", "brief", "pressure", "newsimpact")}
            (os.kill if sig == signal.SIGHUP else os.killpg)(p.pid, sig)          # HUP goes to the launcher only: it must stop the helpers itself
            p.wait(timeout=15)
            stopped = {n: os.path.exists(os.path.join(d, n + ".stopped")) for n in ("radar", "brief", "pressure", "newsimpact")}
        finally:
            if p.poll() is None:
                os.killpg(p.pid, signal.SIGKILL)
                p.wait()
        return started, stopped, p.returncode, p.stdout.read()

    def test_starts_radar_and_brief_when_not_logged_today_and_stops_both(self):
        started, stopped, rc, out = self.run_launcher("")
        self.assertEqual((started, stopped, rc), ({"radar": True, "brief": True, "pressure": True, "newsimpact": True}, {"radar": True, "brief": True, "pressure": True, "newsimpact": True}, 0), out)
        self.assertIn("SR radar started", out)
        self.assertIn("macro brief --log started", out)

    def test_brief_is_skipped_when_today_is_already_logged(self):
        today = time.strftime("%Y-%m-%d", time.gmtime())
        started, stopped, rc, out = self.run_launcher('{"date": "%s", "label": "NEUTRAL"}' % today)
        self.assertEqual((started, stopped["radar"], rc), ({"radar": True, "brief": False, "pressure": True, "newsimpact": True}, True, 0), out)

    def test_flags_turn_the_helpers_off(self):
        started, _, rc, _ = self.run_launcher("", ("--no-radar", "--no-brief", "--no-pressure", "--no-news-impact"))
        self.assertEqual((started, rc), ({"radar": False, "brief": False, "pressure": False, "newsimpact": False}, 0))

    def test_closing_the_terminal_sighup_stops_all_of_them(self):
        started, stopped, rc, out = self.run_launcher("", sig=signal.SIGHUP)
        self.assertEqual((started, stopped, rc), ({"radar": True, "brief": True, "pressure": True, "newsimpact": True}, {"radar": True, "brief": True, "pressure": True, "newsimpact": True}, 0), out)

    def plan(self, **extra):
        env = {k: v for k, v in os.environ.items() if not k.startswith("TRADE_")}
        env.update(extra)
        return subprocess.run(["sh", os.path.join(Q4, "scripts", "trade.sh"), "--print", "--no-brief"], capture_output=True, text=True, timeout=30, env=env).stdout

    def test_skip_path_a_running_python_radar_is_detected_without_the_test_bypass(self):
        # a dummy python process whose command line names scripts/sr_radar.py (a real radar is never started: --print only)
        dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "scripts/sr_radar.py"])
        try:
            time.sleep(0.5)
            self.assertIn("already running, so it would NOT be started again", self.plan().split("radar   :")[1].split("\n")[0])
        finally:
            dummy.kill()
            dummy.wait()

    def test_pressure_watcher_skip_path_uses_a_pidfile_checked_against_the_command_line(self):
        with tempfile.TemporaryDirectory() as d:
            pf = os.path.join(d, "w.pid")
            line = lambda: self.plan(TRADE_PRESSURE_PIDFILE=pf).split("pressure:")[1].split("\n")[0]
            self.assertNotIn("already running", line())                                       # no pidfile
            dummy = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "scripts/pressure_watch.py"])
            other = subprocess.Popen(["sleep", "30"])
            try:
                time.sleep(0.5)
                open(pf, "w").write(str(dummy.pid))
                self.assertIn("already running", line())                                       # live pid whose command line names the script
                open(pf, "w").write(str(other.pid))
                self.assertNotIn("already running", line())                                    # live pid, but another program (a reused pid)
                open(pf, "w").write("not-a-pid")
                self.assertNotIn("already running", line())
            finally:
                dummy.kill(); other.kill(); dummy.wait(); other.wait()
            open(pf, "w").write(str(dummy.pid))
            self.assertNotIn("already running", line())                                        # stale pid (process gone)

    def test_an_editor_or_tail_showing_the_file_does_not_count_as_a_running_radar(self):
        before = self.plan()
        if "radar   : already running" in before:
            self.skipTest("a real radar is running on this machine")
        fake = subprocess.Popen(["sh", "-c", "sleep 30", "vim", "scripts/sr_radar.py"])          # command line names the file but is not python
        try:
            time.sleep(0.5)
            line = self.plan().split("radar   :")[1].split("\n")[0]
            self.assertNotIn("already running", line)
        finally:
            fake.kill()
            fake.wait()

    def test_script_has_no_telegram_no_zshrc_and_keeps_enable_runs(self):
        src = open(os.path.join(Q4, "scripts", "trade.sh")).read()
        for bad in (".zshrc", "TELEGRAM", "--send", "ALERTS_LIVE", "api.telegram"):
            self.assertNotIn(bad, src.replace("Telegram is dry-run", "").replace("no Telegram", ""), bad)
        self.assertIn('if [ -f "$Q4/config/RUNS_ENABLED.txt" ]; then EXTRA=--enable-runs; fi', src)
        self.assertIn('"$PY" -B -I "$SERVER" --port "$PORT" $EXTRA &', src)
        self.assertNotIn("com.argus.trade-alerts", src.split("\n\n")[-1])      # the launchd loop is not touched (only mentioned in the header)


if __name__ == "__main__":
    unittest.main()
