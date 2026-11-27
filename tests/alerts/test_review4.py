"""review round 4 (alerts): ambiguous sends keep a BUY armed, exact notice headers, delivery states in displays, the Phase 5 parameter match and the added stop.
No network (sockets blocked here), no token, nothing sent."""
import contextlib
import importlib.util
import io
import json
import os
import socket
import unittest
import urllib.error
from unittest import mock

from src.alerts import sender as S
from src.alerts.forward_log import ForwardLog, LogError
from src.alerts.service import Service
from tests.alerts.test_review2 import Base
from tests.alerts.test_review_fixes import ALL, DAN2, ENV, PATHS, REQ, T0, FakeFeed, FakeSender, flat, load_cli

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
_PATCHES, ATTEMPTS = [], []


def setUpModule():
    def blocked(*a, **k):
        ATTEMPTS.append(1)
        raise OSError("network disabled in these tests")
    for target, name in ((socket.socket, "connect"), (socket.socket, "connect_ex"), (socket, "create_connection"), (socket, "getaddrinfo")):
        p = mock.patch.object(target, name, blocked)
        p.start()
        _PATCHES.append(p)


def tearDownModule():
    while _PATCHES:
        _PATCHES.pop().stop()
    if ATTEMPTS:
        raise AssertionError("these tests attempted %d network operations" % len(ATTEMPTS))


class DeliversThenRaises(FakeSender):
    """The message went out, then the read timed out: the exact ambiguous case."""

    def send(self, text):
        super().send(text)
        raise S.AmbiguousSendError("read timed out after delivery")


class FailsBeforeSending(FakeSender):
    def send(self, text):
        raise S.SenderError("refused before the request was written")


class TestSenderClassification(unittest.TestCase):
    def sender(self, opener):
        return S.TelegramSender(env=dict(ENV), opener=opener, deliberate=True)

    def raising(self, exc):
        def op(req):
            raise exc
        return op

    def test_only_failures_where_nothing_could_have_gone_out_are_plain_sender_errors(self):
        for exc in (urllib.error.URLError(ConnectionRefusedError()), urllib.error.URLError(socket.gaierror("no dns")), ConnectionRefusedError(),
                    urllib.error.HTTPError("u", 401, "no", {}, None), urllib.error.HTTPError("u", 429, "slow", {}, None)):
            with self.assertRaises(S.SenderError) as c:
                self.sender(self.raising(exc)).send("hi")
            self.assertNotIsInstance(c.exception, S.AmbiguousSendError, repr(exc))

    def test_timeouts_read_errors_and_5xx_are_ambiguous(self):
        for exc in (TimeoutError("timed out"), socket.timeout("t"), urllib.error.URLError(TimeoutError()), urllib.error.HTTPError("u", 502, "bad gateway", {}, None),
                    ConnectionResetError(), OSError("read error"), ValueError("bad body")):
            with self.assertRaises(S.AmbiguousSendError, msg=repr(exc)):
                self.sender(self.raising(exc)).send("hi")

    def test_a_non_success_status_is_ambiguous_and_nothing_leaks(self):
        class R:
            status = 500

            def __enter__(s):
                return s

            def __exit__(s, *a):
                return False
        with self.assertRaises(S.AmbiguousSendError):
            self.sender(lambda req: R()).send("hi")
        from tests.alerts.test_review_fixes import FAKE
        with self.assertRaises(S.AmbiguousSendError) as c:
            self.sender(self.raising(TimeoutError("connect failed https://api.telegram.org/bot%s/x" % FAKE))).send("hi")
        self.assertNotIn(FAKE, str(c.exception) + repr(c.exception.__context__))


class TestBuyAmbiguity(Base):
    def rows(self):
        return flat(T0, 9 * 60) + flat(T0 + 9 * 3600, 60, 97.0)

    def test_a_buy_that_was_delivered_and_then_raised_stays_armed_gets_its_close_and_can_be_accepted(self):
        rows = self.rows()
        snd = DeliversThenRaises()
        s = Service(FakeFeed(rows), snd, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        acts = s.run_once(rows[-1][0] + 65)
        self.assertEqual(acts[0]["action"], "send_ambiguous")
        self.assertEqual(len(snd.texts), 1)                                          # it WAS delivered
        sid = [e["id"] for e in self.log.events() if e["event"] == "signal"][0]
        now = rows[-1][0] + 120
        self.assertEqual(self.log.armed_buys(s.key, "fake", now), [sid])             # not voided
        self.assertEqual(self.log.delivery_state(sid), "ambiguous")
        self.log.record_decision(sid, "accept", now=now)                              # and it can be accepted
        later = rows + flat(T0 + 10 * 3600, 60)
        i = len(rows) + 20
        later[i] = (later[i][0], 100.0, 101.0, 90.0, 100.0, 1.0)                     # the stop is hit afterwards
        fs = FakeSender()
        s2 = Service(FakeFeed(later), fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        out = s2.run_once(T0 + 11 * 3600 + 5)
        self.assertTrue([a for a in out if a["action"] == "alert" and a["type"] == "CLOSE"], out)
        self.assertIn(sid, fs.texts[-1])

    def test_a_pre_send_failure_voids_the_buy(self):
        rows = self.rows()
        s = Service(FakeFeed(rows), FailsBeforeSending(), self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        acts = s.run_once(rows[-1][0] + 65)
        self.assertEqual(acts[0]["action"], "send_failed")
        sid = [e["id"] for e in self.log.events() if e["event"] == "signal"][0]
        self.assertEqual(self.log.armed_buys(s.key, "fake", rows[-1][0] + 70), [])
        self.assertEqual(self.log.delivery_state(sid), "void")
        with self.assertRaises(LogError):
            self.log.record_decision(sid, "accept", now=rows[-1][0] + 70)

    def test_an_ambiguous_buy_you_never_received_appears_in_earlier_alerts_until_you_ignore_it(self):
        rows = self.rows()
        s = Service(FakeFeed(rows), DeliversThenRaises(), self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.run_once(rows[-1][0] + 65)
        sid = [e["id"] for e in self.log.events() if e["event"] == "signal"][0]
        s.sender = FakeSender()
        now = T0 + 10 * 3600 + 400
        r = s._buy("second", {"type": "BUY", "bar_ts": T0 + 36000, "ref_price": 100.0, "sl": None, "tp": 104.0}, "r", now)
        self.assertEqual(r["action"], "alert")
        self.assertIn("EARLIER alerts still unanswered", s.sender.texts[-1])
        self.assertIn(sid, s.sender.texts[-1])
        self.log.record_decision(sid, "ignore", now=now + 10)                         # the way out of a phantom
        self.assertNotIn(sid, self.log.armed_buys(s.key, "fake", now + 20))

    def test_four_phantoms_hit_the_tranche_cap(self):
        s = Service(FakeFeed([]), FakeSender(), self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = flat(T0, 10 * 60)
        for i in range(4):
            self.seed(s.key, sid="ph%d" % i, sent=T0 + 8 * 3600 + i * 60, decision=None)
            self.log.append({"event": "send_ambiguous", "id": "ph%d" % i, "strategy": s.key, "mode": "fake"})
        r = s._buy("x", {"type": "BUY", "bar_ts": T0 + 36000, "ref_price": 100.0, "sl": None, "tp": 104.0}, "r", T0 + 10 * 3600)
        self.assertEqual(r["action"], "suppressed")
        self.assertIn("all four tranches", r["reason"])


class TestDeliveryDisplays(Base):
    def test_confirmed_rows_are_not_shown_as_unsent_and_status_reports_armed_vs_void_vs_confirmed(self):
        key = "k"
        for sid, st in (("c1", "confirmed"), ("v1", "void"), ("a1", "ambiguous"), ("u1", "unconfirmed")):
            self.seed(key, sid=sid, decision=None, mode="sent")
            if st == "confirmed":
                self.log.append({"event": "sent_ok", "id": sid, "strategy": key, "mode": "sent"})
            elif st == "void":
                self.log.append({"event": "send_failed", "id": sid, "strategy": key, "mode": "sent", "terminal": True})
            elif st == "ambiguous":
                self.log.append({"event": "send_ambiguous", "id": sid, "strategy": key, "mode": "sent"})
            self.assertEqual(self.log.delivery_state(sid), st)
        cli = load_cli()
        cli.LOG = self.log.path
        cli.LIVE_DIR = os.path.join(self.d.name, "live")
        cli.HEARTBEAT = os.path.join(self.d.name, "none.json")
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli.main(["status"])
        self.assertIn('"ambiguous": 1', out.getvalue())
        self.assertIn('"confirmed": 1', out.getvalue())
        self.assertIn('"void": 1', out.getvalue())
        self.assertIn("ARMED", out.getvalue())


class TestPhase5ParametersAndAddedStop(Base):
    def test_the_live_dan_strat_parameters_equal_the_p5dan2_set_tested_in_phase_5(self):
        spec = importlib.util.spec_from_file_location("p5s_for_test", os.path.join(ROOT, "scripts", "phase5_search.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        cfg = json.load(open(os.path.join(ROOT, "config", "alerts_config.json")))
        dcfg = [s for s in cfg["dry_run_strategies"] if s["request"]["family"] == "dan2"]
        self.assertEqual(len(dcfg), 1)
        self.assertEqual(dcfg[0]["request"]["params"], m.DAN2_PARAMS)                   # identical to what Phase 5 tested
        self.assertEqual(dcfg[0]["stop_pct"], 0.02)                                     # the ONE difference: an added protective stop

    def test_the_buy_text_and_the_guide_say_the_live_variant_adds_a_stop_the_backtest_did_not_have(self):
        s = Service(FakeFeed([]), self.fs, self.log, REQ, PATHS, stop_pct=0.02, calendar=ALL)
        s.rows = flat(T0, 10 * 60)
        s.bars.latest_gap = lambda *a, **k: None
        s._buy("x", {"type": "BUY", "bar_ts": T0 + 36000, "ref_price": 100.0, "sl": None, "tp": 104.0}, "r", T0 + 10 * 3600)
        self.assertIn("ADDED by the alert layer", self.fs.texts[-1])
        self.assertIn("backtest of this strategy had no stop-loss", self.fs.texts[-1])
        guide = open(os.path.join(ROOT, "docs", "ALERTS_SETUP.md")).read()
        self.assertIn("identical to the set Phase 5 tested", guide)
        self.assertIn("write-before-send", guide.lower().replace("write before send", "write-before-send"))
        self.assertIn("phantom", guide)

    def test_decision_log_records_d41_and_fixes_the_stale_d30_wording(self):
        txt = open(os.path.join(ROOT, "docs", "DECISIONS.md")).read()
        d41 = [ln for ln in txt.splitlines() if ln.startswith("| D41 ")]
        self.assertEqual(len(d41), 1)
        for needle in ("AMBIGUOUS", "PHANTOM", "20:00", "24 hours", "four phantoms"):
            self.assertIn(needle, d41[0])
        d30 = [ln for ln in txt.splitlines() if ln.startswith("| D30 ")][0]
        self.assertNotIn("labelled UNPROVEN,", d30.replace("labelled UNPROVEN_FAILED", ""))
        self.assertIn("UNPROVEN_FAILED", d30)
        doc = open(os.path.join(ROOT, "src", "alerts", "forward_log.py")).read().split("def has_signal")[1].split("def decided")[0]
        self.assertIn("logged BEFORE it is sent", doc)
        self.assertNotIn("leaves a pending line that blocks a second send", doc)


class TestPhase5DriftScript(unittest.TestCase):
    def test_the_drift_script_reproduces_the_quoted_figures_adds_no_ledger_line_and_is_read_only(self):
        spec = importlib.util.spec_from_file_location("drift_for_test", os.path.join(ROOT, "scripts", "phase5_drift_check.py"))
        m = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(m)
        ledger = os.path.join(ROOT, "data", "ledger", "trials.jsonl")
        n = sum(1 for _ in open(ledger))
        r = m.compute()
        self.assertEqual(sum(1 for _ in open(ledger)), n)                              # no ledger line
        self.assertEqual(r["days"], 2464)
        self.assertAlmostEqual(r["btc_buy_hold_return"], 29.87, delta=0.05)
        self.assertAlmostEqual(r["strategy_return"], 2.65, delta=0.01)
        self.assertAlmostEqual(r["correlation_with_btc"], 0.55, delta=0.01)
        self.assertAlmostEqual(r["beta_to_btc"], 0.28, delta=0.01)
        c = r["comparison"]
        self.assertAlmostEqual(c["time_in_market"]["gross"]["excess_mean_bps_per_day"], 3.6, delta=0.1)
        self.assertAlmostEqual(c["time_in_market"]["gross"]["excess_naive_t"], 1.2, delta=0.05)
        self.assertAlmostEqual(c["beta"]["gross"]["excess_mean_bps_per_day"], 1.2, delta=0.1)
        self.assertAlmostEqual(r["scalings"]["stored_notional_exposure"], 0.154, delta=0.005)
        self.assertLess(c["beta"]["net_funding"]["return"], c["beta"]["gross"]["return"])      # the hold is charged funding in the second variant
        txt = open(os.path.join(ROOT, "docs", "phase5", "results.md")).read()
        self.assertIn("phase5_drift_check.py", txt)
        self.assertIn("the data cannot exclude zero excess", txt)
        self.assertNotIn("small, unproven excess", txt)
        self.assertIn("NO costs or funding", txt)
        self.assertIn("1 beats its matched random control", txt)
        src = open(os.path.join(ROOT, "scripts", "phase5_drift_check.py")).read()
        self.assertNotIn("Ledger", src)
        self.assertEqual(src.count("open("), 3)                                          # results (r), costs (r), the one output file (w)

    def test_fifteen_of_sixteen_bounce_random_controls_are_inconclusive_and_one_is_null(self):
        a = json.load(open(os.path.join(ROOT, "data", "phase5", "analysis.json")))
        labels = [v["label"] for k, v in a["configs"].items() if k.startswith("p5bounce@rnd_")]
        self.assertEqual((len(labels), labels.count("INCONCLUSIVE"), labels.count("NULL")), (16, 15, 1))


if __name__ == "__main__":
    unittest.main()
