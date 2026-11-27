"""Post-freeze hardening (Job J): pinned holdout, ledger-backed single unlock, project-ledger rule, ledger anchor,
informational trial rule, unledgered simulate(), walk-forward fold >= 2, gap semantics (bar count vs wall time),
and the three small engine fixes. See docs/phase2/design.addendum.md."""
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from array import array
from unittest import mock

from src.backtester import (Bars, Dataset, HoldoutLockedError, HoldoutPin, HoldoutPinError, Ledger, load_csv,
                            ledgered_prefix_invariance, load_pin, pinned_dataset, run, simulate, walk_forward)
from src.backtester import splits
from src.backtester.ledger import is_informational
from .helpers import ROOT, Script, SmaBreakout, TempLedger, bars_from, cfg, flat, project_standin, random_walk

ANCHOR_SCRIPT = os.path.join(ROOT, "scripts", "ledger_anchor.py")
REAL_LEDGER = os.path.join(ROOT, "data", "ledger", "trials.jsonl")
REAL_ANCHOR = os.path.join(ROOT, "docs", "phase2", "ledger_anchor.txt")


def rd(path):
    with open(path) as fh:
        return fh.read()


def wr(path, text):
    with open(path, "w") as fh:
        fh.write(text)


def pin(status="CONFIRMED", symbol="BTCUSDT", start=None, hid="test_pin_v1"):
    return HoldoutPin(hid, symbol, start, status, "0" * 64)


def synth(symbol="BTCUSDT", n=600, t0=1_759_276_800 - 300 * 60):
    return flat(n, t0=t0, symbol=symbol)


class TestPinnedHoldout(unittest.TestCase):
    def test_shipped_pin_is_proposed_twelve_months_and_consistent(self):
        p = load_pin()
        self.assertEqual(p.symbol, "BTCUSDT")
        self.assertEqual(p.start_epoch, 1759276800)           # 2025-10-01T00:00:00Z
        self.assertIn(p.status, ("PROPOSED", "CONFIRMED"))
        raw = json.loads(rd(splits.DEFAULT_PIN_PATH))
        self.assertEqual(raw["holdout_start_utc"], "2025-10-01T00:00:00Z")
        self.assertEqual(raw["rows_in_current_data"], 525600)   # 12 x 43,800 average-month minutes, 0 missing
        self.assertEqual(len(p.sha256), 64)

    def test_dataset_requires_pin_or_test_mode(self):
        with self.assertRaises(HoldoutPinError):
            Dataset(synth(), 1759276800)

    def test_dataset_refuses_start_or_symbol_mismatch_and_accepts_match(self):
        b = synth()
        with self.assertRaises(HoldoutPinError):
            Dataset(b, 1759276800 + 60, pin=pin(start=1759276800))
        with self.assertRaises(HoldoutPinError):
            Dataset(synth(symbol="BTCUSD"), 1759276800, pin=pin(start=1759276800))
        ds = Dataset(b, 1759276800, embargo_bars=10, pin=pin(start=1759276800))
        self.assertEqual(ds.search_len, 300 - 10)

    def test_pinned_dataset_uses_the_shipped_pin_and_wrong_pin_file_is_rejected(self):
        ds = pinned_dataset(synth(), embargo_bars=5)
        self.assertEqual(ds.holdout_start_ts, load_pin().start_epoch)
        with tempfile.TemporaryDirectory() as d:
            bad = os.path.join(d, "pin.json")
            j = json.loads(rd(splits.DEFAULT_PIN_PATH))
            j["holdout_start_epoch"] += 60                      # epoch and UTC string now disagree
            wr(bad, json.dumps(j))
            with self.assertRaises(HoldoutPinError):
                load_pin(bad)
            j["holdout_start_epoch"] -= 60
            j["status"] = "MAYBE"
            wr(bad, json.dumps(j))
            with self.assertRaises(HoldoutPinError):
                load_pin(bad)

    def test_proposed_pin_cannot_unlock_even_on_the_project_ledger(self):
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        with mock.patch.object(splits, "PROJECT_LEDGER_PATH", tl.path):      # stand-in for the project ledger
            ds = Dataset(synth(), 1759276800, pin=pin("PROPOSED", start=1759276800), ledger=tl.ledger)
            with self.assertRaises(HoldoutLockedError):
                ds.unlock("should be refused: pin not confirmed")
        self.assertEqual(len(tl.ledger.entries()), 0)
        with self.assertRaises(HoldoutLockedError):
            ds.holdout()

    def test_unlock_refuses_a_temp_ledger_unless_test_mode(self):
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        ds = Dataset(synth(), 1759276800, pin=pin("CONFIRMED", start=1759276800), ledger=tl.ledger)
        with self.assertRaises(HoldoutLockedError):
            ds.unlock("temp ledger must be rejected")
        self.assertEqual(len(tl.ledger.entries()), 0)
        ds_t = Dataset(synth(), 1759276800, pin=pin("CONFIRMED", start=1759276800), ledger=tl.ledger, test_mode=True)
        ds_t.unlock("explicit test flag")
        self.assertEqual(len(tl.ledger.entries()), 1)
        self.assertTrue(tl.ledger.entries()[0]["test_mode"])

    def test_test_mode_may_never_use_the_project_ledger(self):
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        with mock.patch.object(splits, "PROJECT_LEDGER_PATH", tl.path):
            ds = Dataset(synth(), 1759276800, ledger=tl.ledger, test_mode=True)
            with self.assertRaises(HoldoutLockedError):
                ds.unlock("test mode on the project ledger")
        self.assertEqual(len(tl.ledger.entries()), 0)

    def test_second_unlock_refused_from_a_new_dataset_and_a_new_ledger_object(self):
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        with project_standin(tl, hid="once_only") as (p, _paths):   # setup edit (Job L): stand-in also patches anchor/pin-hash paths
            Dataset(synth(), 1759276800, pin=p, ledger=tl.ledger).unlock("first and only")
            rec = tl.ledger.entries()[0]
            self.assertEqual((rec["holdout_id"], rec["test_mode"], rec["pin_status"]), ("once_only", False, "CONFIRMED"))
            fresh = Ledger(tl.path)                              # new Ledger object, new Dataset object
            ds2 = Dataset(synth(), 1759276800, pin=p, ledger=fresh)
            with self.assertRaises(HoldoutLockedError):
                ds2.unlock("again from a new Dataset")
            with self.assertRaises(HoldoutLockedError):
                ds2.holdout()
        self.assertEqual(len(Ledger(tl.path).entries()), 1)
        self.assertTrue(Ledger(tl.path).verify()[0])

    def test_second_unlock_refused_from_a_new_process(self):
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        Dataset(synth(), 1759276800, ledger=tl.ledger, test_mode=True).unlock("process one")
        code = ("import sys; sys.path.insert(0, %r)\n"
                "from src.backtester import Dataset, Ledger, HoldoutLockedError\n"
                "from tests.backtester.helpers import flat\n"
                "b = flat(600, t0=1759276800 - 300*60, symbol='BTCUSDT')\n"
                "ds = Dataset(b, 1759276800, ledger=Ledger(%r), test_mode=True)\n"
                "try:\n    ds.unlock('process two')\nexcept HoldoutLockedError as e:\n    print('REFUSED'); sys.exit(0)\n"
                "print('ACCEPTED'); sys.exit(3)\n") % (ROOT, tl.path)
        out = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual((out.returncode, out.stdout.strip()), (0, "REFUSED"), out.stderr)
        self.assertEqual(len(Ledger(tl.path).entries()), 1)


class TestLedgerAnchor(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.lp, self.ap = os.path.join(self.d, "l.jsonl"), os.path.join(self.d, "anchor.txt")
        self.led = Ledger(self.lp)
        for i in range(3):
            self.led.append({"event": "run", "strategy_id": "x@v1", "family": "x", "trial_key": "k%d" % i, "split": "adhoc"})

    def cli(self, *args):
        out = subprocess.run([sys.executable, "-I", ANCHOR_SCRIPT, "--ledger", self.lp, "--anchor", self.ap] + list(args),
                             capture_output=True, text=True, cwd=ROOT)
        return out.returncode, out.stdout.strip()

    def test_write_then_check_then_append_still_ok(self):
        self.assertEqual(self.cli("--write")[0], 0)
        self.assertIn("count  3", rd(self.ap))
        self.assertEqual(self.cli("--check")[0], 0)
        self.led.append({"event": "run", "strategy_id": "x@v1", "family": "x", "trial_key": "k9", "split": "adhoc"})
        rc, msg = self.cli("--check")
        self.assertEqual(rc, 0)
        self.assertIn("1 appended", msg)

    def test_tail_truncation_is_caught(self):
        self.cli("--write")
        lines = rd(self.lp).splitlines()
        wr(self.lp, "\n".join(lines[:-1]) + "\n")
        rc, msg = self.cli("--check")
        self.assertEqual(rc, 1)
        self.assertIn("truncated", msg)

    def test_edited_line_and_rebuilt_chain_are_caught(self):
        self.cli("--write")
        lines = rd(self.lp).splitlines()
        rec = json.loads(lines[1])
        rec["strategy_id"] = "tampered@v1"
        lines[1] = json.dumps(rec)
        wr(self.lp, "\n".join(lines) + "\n")
        self.assertEqual(self.cli("--check")[0], 1)              # hash chain breaks
        # a fully rebuilt, internally consistent ledger of the same length has a different head hash
        os.remove(self.lp)
        new = Ledger(self.lp)
        for i in range(3):
            new.append({"event": "run", "strategy_id": "other@v1", "family": "other", "trial_key": "z%d" % i, "split": "adhoc"})
        rc, msg = self.cli("--check")
        self.assertEqual(rc, 1)
        self.assertIn("rewritten", msg)

    def test_cannot_silently_reanchor_after_tamper_and_missing_anchor_fails(self):
        self.assertEqual(self.cli("--check")[0], 1)              # no anchor yet
        self.cli("--write")
        lines = rd(self.lp).splitlines()
        wr(self.lp, "\n".join(lines[:-1]) + "\n")
        self.assertEqual(self.cli("--write")[0], 1)              # refuses to re-anchor a truncated ledger

    def test_project_ledger_matches_its_recorded_anchor(self):
        out = subprocess.run([sys.executable, "-I", ANCHOR_SCRIPT, "--check"], capture_output=True, text=True, cwd=ROOT)
        self.assertEqual(out.returncode, 0, out.stdout + out.stderr)
        self.assertTrue(Ledger(REAL_LEDGER).verify()[0])


class TestInformationalTrials(unittest.TestCase):
    def setUp(self):
        self.tl = TempLedger()
        self.addCleanup(self.tl.cleanup)
        self.bars = random_walk(600, seed=3)

    def test_informational_runs_are_logged_but_not_counted(self):
        run(self.bars, SmaBreakout(), cfg(spread=1.0), self.tl.ledger, "a@v1", {"n": 1})
        run(self.bars, SmaBreakout(), cfg(spread=1.0), self.tl.ledger, "b@v1", {"n": 2}, informational=True)
        run(self.bars, SmaBreakout(), cfg(spread=1.0), self.tl.ledger, "c@v1", {"n": 3}, split="replay_informational")
        recs = self.tl.ledger.entries()
        self.assertEqual(len(recs), 3)
        self.assertNotIn("informational", recs[0])               # ordinary lines keep their exact shape
        self.assertTrue(recs[1]["informational"])
        self.assertEqual([is_informational(r) for r in recs], [False, True, True])
        led = self.tl.ledger
        self.assertEqual((led.trial_count(), led.distinct_trials()), (1, 1))
        self.assertEqual((led.trial_count(include_informational=True), led.distinct_trials(include_informational=True)), (3, 3))
        self.assertEqual(led.informational_count(), 2)
        self.assertEqual(led.trial_count("b"), 0)
        self.assertEqual(led.trial_count("b", include_informational=True), 1)
        self.assertEqual([r["trial_index"] for r in recs], [1, 2, 3])    # raw run sequence, NOT the deflation count
        self.assertTrue(led.verify()[0])

    def test_phase2_j_replay_line_is_excluded_by_the_field_rule(self):
        tmp = os.path.join(self.tl.path + ".copy")
        shutil.copyfile(REAL_LEDGER, tmp)                        # read the real ledger only through a copy
        led = Ledger(tmp)
        # The public ledger no longer holds the original private informational replay row, so an equivalent record is appended to the copy.
        led.append({"event": "run", "strategy_id": "replay_phase1_log@v1", "family": "replay_phase1_log", "split": "replay_informational",
                    "config_hash": "0" * 64, "data_hash": "0" * 64, "metrics": {}})
        led = Ledger(tmp)
        j = [r for r in led.entries() if r.get("strategy_id") == "replay_phase1_log@v1"]
        self.assertEqual(len(j), 1)
        self.assertEqual(j[0]["split"], "replay_informational")
        self.assertTrue(is_informational(j[0]))
        self.assertEqual(led.trial_count(include_informational=True) - led.trial_count(), led.informational_count())
        self.assertEqual(led.trial_count("replay_phase1_log"), 0)
        self.assertEqual(led.distinct_trials("replay_phase1_log"), 0)
        self.assertEqual(led.trial_count("replay_phase1_log", include_informational=True), 1)


class TestUnledgeredSimulate(unittest.TestCase):
    def test_docstrings_warn_and_simulate_writes_nothing(self):
        self.assertIn("UNLEDGERED", simulate.__doc__)
        self.assertIn("Phase 3", simulate.__doc__)
        self.assertIn("LEDGERED", run.__doc__)
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        simulate(random_walk(300, seed=1), SmaBreakout(), cfg(spread=1.0))
        self.assertEqual(len(tl.ledger.entries()), 0)
        run(random_walk(300, seed=1), SmaBreakout(), cfg(spread=1.0), tl.ledger, "s@v1")
        self.assertEqual(len(tl.ledger.entries()), 1)

    def test_ledgered_prefix_check_leaves_one_non_trial_line(self):
        tl = TempLedger()
        self.addCleanup(tl.cleanup)
        out = ledgered_prefix_invariance(random_walk(800, seed=5), SmaBreakout, cfg(spread=1.0), [300, 600], tl.ledger, "s@v1", {"n": 20})
        self.assertTrue(out["ok"])
        recs = tl.ledger.entries()
        self.assertEqual([r["event"] for r in recs], ["prefix_check"])
        self.assertTrue(recs[0]["ok"])
        self.assertEqual((tl.ledger.trial_count(), tl.ledger.informational_count()), (0, 0))
        self.assertTrue(tl.ledger.verify()[0])


class TestWalkForwardEmbargoFold2(unittest.TestCase):
    def test_embargo_is_not_a_no_op_for_the_third_fold(self):
        a = walk_forward(1000, train=300, test=100, step=100, embargo=0)
        b = walk_forward(1000, train=300, test=100, step=100, embargo=15)
        self.assertEqual(b[0].test, (300, 400))
        self.assertEqual(b[0].train, ((0, 300),))
        self.assertEqual(b[1].train, a[1].train)                   # fold index 1: previous test ends where train ends
        self.assertEqual(a[2].train, ((200, 500),))                # no embargo: train spans the earlier test (300,400)
        self.assertEqual(b[2].test, (500, 600))
        self.assertEqual(b[2].train, ((200, 400), (415, 500)))     # embargo removes (400,415) = 15 bars after test (300,400)
        c = walk_forward(1000, train=300, test=100, step=100, purge=20, embargo=15)
        self.assertEqual(c[2].train, ((200, 400), (415, 480)))
        self.assertEqual(c[3].train, ((300, 400), (415, 500), (515, 580)))   # fold index 3: two embargoes subtracted
        anchored = walk_forward(1000, 300, 100, 100, embargo=15, anchored=True)
        self.assertEqual(anchored[2].train, ((0, 400), (415, 500)))


class TestGapSemantics(unittest.TestCase):
    """Lags, windows, expire_bars, funding and embargo across a data gap. Bars carry an 80-minute hole after row 19."""

    def gapped(self, n=60, hole=80, price=100.0):
        t0, rows, ts = 1_700_000_040, [], []
        for i in range(n):
            ts.append(t0 + 60 * i + (60 * hole if i >= 20 else 0))
            rows.append((price, price, price, price))
        return Bars("TEST", array("q", ts), [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows],
                    [r[3] for r in rows], [1.0] * n)

    def test_lags_and_windows_count_rows_not_minutes(self):
        b = self.gapped()
        seen = {}

        class S:
            def on_bar(self, view, ctx):
                if view.n == 21:                                   # first row after the hole just closed
                    seen["dt_lag1"] = view.ts(0) - view.ts(1)
                    seen["win_span"] = view.ts(0) - view.ts(4)
                    seen["win_len"] = len(view.window("close", 5))
        simulate(b, S(), cfg())
        self.assertEqual(seen["dt_lag1"], 81 * 60)                 # lag 1 is 81 minutes earlier, not 1
        self.assertEqual(seen["win_span"], (81 + 3) * 60)          # a 5-row window spans 84 minutes
        self.assertEqual(seen["win_len"], 5)

    def test_expire_bars_counts_rows_so_a_gap_does_not_age_the_order(self):
        b = self.gapped()
        # limit buy at 99, never touched (flat 100) except via a final dip row; expire_bars=3 from submission row 18
        rows = list(zip(b.open, b.high, b.low, b.close))
        rows[21] = (100.0, 100.0, 98.0, 99.0)                      # row 21 is the 3rd row after submission, 81+ min later
        rows[22] = (100.0, 100.0, 98.0, 99.0)                      # row 22 is the 4th: order must be gone
        b2 = Bars("TEST", b.ts, [r[0] for r in rows], [r[1] for r in rows], [r[2] for r in rows], [r[3] for r in rows], b.volume)
        r = simulate(b2, Script({18: lambda c, v: c.limit("buy", 1, 99.0, expire_bars=3)}), cfg())
        fills = [f for f in r.fills if f[8] == "entry"]
        self.assertEqual([f[0] for f in fills], [21])             # filled at row 21: 3 rows later but > 80 minutes later
        self.assertGreater(b2.ts[21] - b2.ts[18], 80 * 60)
        rows3 = list(rows)
        rows3[21] = (100.0, 100.0, 100.0, 100.0)
        b3 = Bars("TEST", b.ts, [x[0] for x in rows3], [x[1] for x in rows3], [x[2] for x in rows3], [x[3] for x in rows3], b.volume)
        r3 = simulate(b3, Script({18: lambda c, v: c.limit("buy", 1, 99.0, expire_bars=3)}), cfg())
        self.assertEqual([f for f in r3.fills if f[8] == "entry"], [])   # row 22 is past expiry although it is wall-time near

    def test_funding_accrues_on_wall_time_including_the_gap(self):
        b = self.gapped()
        rate = 0.01
        r = simulate(b, Script({5: lambda c, v: c.market("buy", 1), 40: lambda c, v: c.close()}), cfg(fl=rate))
        entry_row, exit_row = 6, 41                                # fills at the open of the row after the callback
        wall = b.ts[exit_row] - b.ts[entry_row]
        self.assertEqual(wall, (35 + 80) * 60)
        self.assertAlmostEqual(r.cost_funding, 1 * 100.0 * rate * wall / 3600.0, places=9)
        per_row = 1 * 100.0 * rate * 60.0 * (exit_row - entry_row) / 3600.0   # what design.md section 6 literally says
        self.assertGreater(r.cost_funding, per_row + 1e-6)         # code charges the hole too; design text would not

    def test_embargo_is_a_bar_count_so_a_gap_widens_it_in_wall_time(self):
        t0, n = 1_700_000_040, 400
        ts = [t0 + 60 * i + (60 * 80 if i >= 250 else 0) for i in range(n)]
        b = Bars("TEST", array("q", ts), [100.0] * n, [100.0] * n, [100.0] * n, [100.0] * n, [1.0] * n)
        hs = ts[300]
        ds = Dataset(b, hs, embargo_bars=100, test_mode=True)
        self.assertEqual(ds.search_len, 200)
        self.assertEqual(hs - ds.search().ts[-1], 101 * 60 + 80 * 60)    # 101 rows + the 80-minute hole, not 101 minutes

    def test_resampled_bucket_with_missing_minutes_is_still_complete(self):
        t0 = 1_700_000_040 - (1_700_000_040 % 300) + 300             # 5-minute aligned
        ts = [t0 + 60 * i for i in (0, 1, 3, 4)] + [t0 + 300]          # minute 2 missing inside the first 5m bucket
        b = Bars("TEST", array("q", ts), [100.0] * 5, [101.0] * 5, [99.0] * 5, [100.0] * 5, [1.0] * 5)
        out = {}

        class S:
            def on_bar(self, view, ctx):
                if view.n == 5:
                    out["r"] = view.resampled(5, 3)
        simulate(b, S(), cfg())
        self.assertEqual(len(out["r"]), 1)
        self.assertEqual(out["r"][0][5], 4.0)                         # volume of the 4 existing rows: built from what exists


class TestEngineFixes(unittest.TestCase):
    def test_bars_reject_open_or_close_outside_high_low(self):
        ok = [(100.0, 101.0, 99.0, 100.5)]
        bars_from(ok)
        for bad in ((102.0, 101.0, 99.0, 100.0), (98.0, 101.0, 99.0, 100.0), (100.0, 101.0, 99.0, 101.5), (100.0, 101.0, 99.0, 98.5)):
            with self.assertRaises(ValueError):
                bars_from([bad])

    def test_loader_rejects_a_csv_row_with_close_above_high(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "x.csv")
            wr(p, "ts_utc_epoch,open,high,low,close,volume\n1700000040,100,101,99,100,1\n1700000100,100,101,99,102,1\n")
            with self.assertRaises(ValueError):
                load_csv(p, "X")

    def test_L1_hedged_loss_does_not_get_forgiven_while_a_winner_is_open(self):
        flat120 = (120.0, 120.0, 120.0, 120.0)
        rows = [flat120, flat120, flat120, (120.0, 120.0, 100.0, 100.0), (100.0, 100.0, 70.0, 70.0), (70.0, 70.0, 70.0, 70.0),
                (70.0, 70.0, 70.0, 70.0)]
        b = bars_from(rows)

        def both(c, v):
            c.market("buy", 3.0, sl=80.0)                 # long A: stopped at 80 on row 4, realised loss 3 x 40 = 120
            c.market("sell", 2.0)                         # short B: stays open and is in profit
        r = simulate(b, Script({1: both}), cfg(balance=100.0, leverage=1000.0, stop_out=50.0))
        self.assertEqual(r.stop_outs, 0)
        self.assertEqual([t[17] for t in r.trades][0], "sl")
        self.assertAlmostEqual(r.balance[4], -20.0, places=9)        # realised balance may be negative while B is open
        self.assertAlmostEqual(r.equity[4], -20.0 + 2.0 * (120.0 - 70.0), places=9)   # equity 80, not 100
        self.assertEqual(r.nbp_adjustment, 0.0)                       # nothing forgiven: B's profit covers the loss
        self.assertAlmostEqual(r.final_balance, 80.0, places=9)

    def test_L1_floor_still_applies_once_flat(self):
        b = bars_from([(100.0, 100.0, 100.0, 100.0), (100.0, 100.0, 100.0, 100.0), (100.0, 100.0, 100.0, 100.0), (30.0, 30.0, 30.0, 30.0)])
        r = simulate(b, Script({1: lambda c, v: c.market("buy", 1.0)}), cfg(balance=50.0, leverage=2.0, stop_out=0.0))
        self.assertGreater(r.nbp_adjustment, 0.0)
        self.assertEqual(r.final_balance, 0.0)

    def test_L2_intrabar_stop_out_is_never_better_than_the_open(self):
        # buy-stop gaps: fills at 105 (open 100 + gap slippage 5). At the open mark the level is 55% <= 60%.
        rows = [(100.0, 100.0, 100.0, 100.0), (100.0, 100.0, 100.0, 100.0), (100.0, 110.0, 95.0, 100.0), (100.0, 100.0, 100.0, 100.0)]
        b = bars_from(rows)
        c = cfg(balance=100.0, leverage=10.0, stop_out=60.0, gap_slip=5.0)
        r = simulate(b, Script({1: lambda ctx, v: ctx.stop("buy", 9.5, 100.0)}), c)
        so = [f for f in r.fills if f[8] == "stop_out"]
        self.assertEqual(len(so), 1)
        self.assertEqual(r.stop_outs, 1)
        # AMENDED in Job N (disclosed in design.addendum3.md): the open-breach liquidation now carries gap_slippage
        # per frozen design section 7. BEFORE: price 100.0 (stop_slip 0), final_balance 52.5. AFTER: price 100 - 5 = 95.0,
        # final_balance 100 - 9.5*(105-95) = 5.0. The property under test is unchanged and still asserted: the
        # liquidation is never better than the open (<= 100), and no favourable crossing price (~100.5) is credited.
        self.assertLessEqual(so[0][7], 100.0 + 1e-12)
        self.assertAlmostEqual(so[0][7], 100.0 - 5.0, places=9)
        self.assertAlmostEqual(r.final_balance, 100.0 - 9.5 * 10.0, places=9)


if __name__ == "__main__":
    unittest.main()
