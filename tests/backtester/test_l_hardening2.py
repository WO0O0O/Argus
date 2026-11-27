"""Job L hardening (review review 2): test_mode bypass, ledger copies, pin-hash record, ledger anchor in unlock(),
informational-run allow-list, and two documented divergences. See docs/phase2/design.addendum2.md. Every test uses
temp files; the real ledger, anchor, pin and data are never written or unlocked."""
import os
import shutil
import tempfile
import unittest

from src.backtester import (Dataset, HoldoutLockedError, InformationalNotAllowedError, Ledger, LedgerMissingError, run,
                            simulate)
from src.backtester import ledger as ledger_mod
from src.backtester.ledger import check_anchor, write_anchor
from .helpers import Script, SmaBreakout, TempLedger, bars_from, cfg, flat, project_standin, random_walk

START = 1759276800


def rd(path):
    with open(path) as fh:
        return fh.read()


def wr(path, text):
    with open(path, "w") as fh:
        fh.write(text)


def real_looking(symbol="BTCUSDT", n_after=3000):
    """Synthetic flat bars, but with the same shape as the real holdout: many rows at/after the pinned start epoch."""
    return flat(n_after + 300, t0=START - 300 * 60, symbol=symbol)


def small_synth(symbol="BTCUSDT"):
    return flat(600, t0=START - 300 * 60, symbol=symbol)


def seeded(tl, n=2):
    for i in range(n):
        tl.ledger.append({"event": "run", "strategy_id": "x@v1", "family": "x", "trial_key": "k%d" % i, "split": "adhoc"})


class TestTestModeBypass(unittest.TestCase):
    def setUp(self):
        self.tl = TempLedger()
        self.addCleanup(self.tl.cleanup)

    def test_throwaway_ledger_plus_real_shaped_bars_is_refused(self):
        # the exact bypass: test_mode=True, a fresh throwaway ledger, the real-sized dataset
        ds = Dataset(real_looking(), START, ledger=self.tl.ledger, test_mode=True)
        with self.assertRaises(HoldoutLockedError):
            ds.unlock("bypass attempt")
        with self.assertRaises(HoldoutLockedError):
            ds.holdout()
        self.assertEqual(len(self.tl.ledger.entries()), 0)

    def test_relabelling_the_symbol_does_not_help(self):
        ds = Dataset(real_looking(symbol="NOTBTC"), START, ledger=self.tl.ledger, test_mode=True)
        with self.assertRaises(HoldoutLockedError):
            ds.unlock("bypass attempt with another symbol label")
        self.assertEqual(len(self.tl.ledger.entries()), 0)

    def test_small_synthetic_fixture_still_works_in_test_mode(self):
        Dataset(small_synth(), START, ledger=self.tl.ledger, test_mode=True).unlock("synthetic fixture")
        self.assertEqual(len(self.tl.ledger.entries()), 1)

    def test_copy_of_the_project_ledger_is_refused_by_content_and_by_chain_origin(self):
        proj = TempLedger()
        self.addCleanup(proj.cleanup)
        seeded(proj)
        with project_standin(proj):
            cp = os.path.join(tempfile.mkdtemp(), "copy.jsonl")
            self.addCleanup(shutil.rmtree, os.path.dirname(cp), True)
            shutil.copy(proj.path, cp)                                       # byte-identical cp
            with self.assertRaises(HoldoutLockedError):
                Dataset(small_synth(), START, ledger=Ledger(cp), test_mode=True).unlock("cp of the project ledger")
            Ledger(cp).append({"event": "run", "strategy_id": "y@v1", "family": "y", "trial_key": "kk", "split": "adhoc"})
            self.assertNotEqual(rd(cp), rd(proj.path))     # content now differs: chain origin catches it
            with self.assertRaises(HoldoutLockedError):
                Dataset(small_synth(), START, ledger=Ledger(cp), test_mode=True).unlock("appended cp of the project ledger")
            link = cp + ".hard"
            os.link(proj.path, link)                                         # hard link: same file by identity
            with self.assertRaises(HoldoutLockedError):
                Dataset(small_synth(), START, ledger=Ledger(link), test_mode=True).unlock("hard link")
            self.assertEqual(len(Ledger(proj.path).entries()), 2)            # nothing was written to the stand-in project ledger

    def test_unrelated_empty_throwaway_ledger_is_not_mistaken_for_a_copy(self):
        proj = TempLedger()
        self.addCleanup(proj.cleanup)
        seeded(proj)
        with project_standin(proj):
            Dataset(small_synth(), START, ledger=self.tl.ledger, test_mode=True).unlock("unrelated temp ledger")
        self.assertEqual(len(self.tl.ledger.entries()), 1)


class TestPinHashRecord(unittest.TestCase):
    def setUp(self):
        self.tl = TempLedger()
        self.addCleanup(self.tl.cleanup)
        seeded(self.tl)

    def test_confirmed_pin_with_recorded_hash_unlocks_and_reanchors(self):
        with project_standin(self.tl, hid="h1") as (p, paths):
            before = rd(paths["anchor"])
            Dataset(small_synth(), START, pin=p, ledger=Ledger(self.tl.path)).unlock("recorded hash matches")
            after = rd(paths["anchor"])
            self.assertNotEqual(before, after)
            self.assertIn("count  3", after)
            self.assertTrue(check_anchor(self.tl.path, paths["anchor"])[0])
            self.assertIn("0 appended", check_anchor(self.tl.path, paths["anchor"])[1])

    def test_holdout_json_edited_after_confirmation_is_refused(self):
        with project_standin(self.tl) as (p, paths):
            ds = Dataset(small_synth(), START, pin=p, ledger=Ledger(self.tl.path))
            with open(paths["pin"], "a") as fh:
                fh.write("\n")                                             # any byte change after the hash was recorded
            with self.assertRaises(HoldoutLockedError):
                ds.unlock("pin edited after confirmation")
            self.assertEqual(len(Ledger(self.tl.path).entries()), 2)

    def test_pin_loaded_before_a_swap_does_not_match_the_record(self):
        with project_standin(self.tl) as (p, paths):
            other = os.path.join(os.path.dirname(paths["pin"]), "other.json")
            with open(paths["pin"]) as fh, open(other, "w") as out:
                out.write(fh.read().replace("CONFIRMED", "CONFIRMED ").replace('"CONFIRMED "', '"CONFIRMED"') + " ")
            from src.backtester import load_pin
            q = load_pin(other)                                              # same content plus a space: different hash
            self.assertNotEqual(q.sha256, p.sha256)
            with self.assertRaises(HoldoutLockedError):
                Dataset(small_synth(), START, pin=q, ledger=Ledger(self.tl.path)).unlock("pin object not the recorded file")

    def test_missing_hash_record_is_refused(self):
        with project_standin(self.tl, write_record=False) as (p, _paths):
            with self.assertRaises(HoldoutLockedError):
                Dataset(small_synth(), START, pin=p, ledger=Ledger(self.tl.path)).unlock("no record")

    def test_shipped_holdout_json_is_confirmed_and_matches_its_recorded_hash(self):
        from src.backtester import load_pin, splits
        p = load_pin()
        self.assertEqual(p.status, "CONFIRMED")
        rec = dict(l.split(None, 1) for l in rd(splits.PIN_HASH_RECORD_PATH).splitlines() if len(l.split(None, 1)) == 2)
        self.assertEqual(rec["sha256"].strip(), p.sha256)


class TestAnchorInUnlock(unittest.TestCase):
    def setUp(self):
        self.tl = TempLedger()
        self.addCleanup(self.tl.cleanup)
        seeded(self.tl)

    def ds(self, p):
        return Dataset(small_synth(), START, pin=p, ledger=Ledger(self.tl.path))

    def test_missing_anchor_file_refuses(self):
        with project_standin(self.tl, write_anchor_file=False) as (p, _paths):
            with self.assertRaises(HoldoutLockedError):
                self.ds(p).unlock("no anchor")

    def test_ledger_recreated_empty_while_anchor_says_otherwise_refuses(self):
        with project_standin(self.tl) as (p, _paths):
            d = Dataset(small_synth(), START, pin=p, ledger=Ledger(self.tl.path))
            wr(self.tl.path, "")                                  # truncated to empty
            fresh = Ledger(self.tl.path)
            with self.assertRaises(HoldoutLockedError):
                Dataset(small_synth(), START, pin=p, ledger=fresh).unlock("empty ledger")
            with self.assertRaises(HoldoutLockedError):
                d.unlock("stale object over an emptied file")
            self.assertEqual(os.path.getsize(self.tl.path), 0)

    def test_tail_truncated_and_edited_ledger_refuse(self):
        with project_standin(self.tl) as (p, _paths):
            lines = rd(self.tl.path).splitlines()
            wr(self.tl.path, lines[0] + "\n")
            with self.assertRaises(HoldoutLockedError):
                self.ds(p).unlock("truncated")
            wr(self.tl.path, lines[0].replace("x@v1", "z@v1") + "\n" + lines[1] + "\n")
            with self.assertRaises(HoldoutLockedError):
                self.ds(p).unlock("edited")

    def test_deleted_ledger_file_cannot_be_silently_recreated(self):
        with project_standin(self.tl) as (_p, paths):
            os.remove(self.tl.path)
            with self.assertRaises(LedgerMissingError):
                Ledger(self.tl.path, anchor_path=paths["anchor"])            # anchor says the file should exist
            with self.assertRaises(LedgerMissingError):
                Ledger(self.tl.path, create=True, anchor_path=paths["anchor"])   # create=True does not override an anchor
            self.assertFalse(os.path.exists(self.tl.path))
            with self.assertRaises(FileNotFoundError):
                Ledger(self.tl.path, create=False)

    def test_project_ledger_first_creation_needs_explicit_create(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        path = os.path.join(d, "trials.jsonl")
        from unittest import mock
        with mock.patch.object(ledger_mod, "PROJECT_LEDGER", path), \
                mock.patch.object(ledger_mod, "PROJECT_ANCHOR", os.path.join(d, "no_anchor.txt")):
            with self.assertRaises(LedgerMissingError):
                Ledger(path)
            self.assertFalse(os.path.exists(path))
            Ledger(path, create=True)
            self.assertTrue(os.path.exists(path))

    def test_legacy_temp_ledger_creation_still_works(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        self.assertTrue(Ledger(os.path.join(d, "a.jsonl")).verify()[0])

    def test_anchor_write_check_roundtrip_matches_script_format(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        a = os.path.join(d, "anchor.txt")
        self.assertTrue(write_anchor(self.tl.path, a)[0])
        self.assertTrue(check_anchor(self.tl.path, a)[0])


class TestInformationalAllowList(unittest.TestCase):
    def setUp(self):
        self.tl = TempLedger()
        self.addCleanup(self.tl.cleanup)
        self.bars = random_walk(300, seed=3)

    def _from_foreign_file(self, **kw):
        src = ("from src.backtester import run, Ledger\nfrom tests.backtester.helpers import SmaBreakout, cfg\n"
               "run(bars, SmaBreakout(), cfg(spread=1.0), led, 'p3@v1', {'n': 2}, **kw)\n")
        ns = {"bars": self.bars, "led": self.tl.ledger, "kw": kw}
        exec(compile(src, os.path.join(tempfile.gettempdir(), "phase3_fake_caller.py"), "exec"), ns)

    def test_informational_true_from_a_non_allowed_caller_raises_and_writes_nothing(self):
        with self.assertRaises(InformationalNotAllowedError):
            self._from_foreign_file(informational=True)
        self.assertEqual(len(self.tl.ledger.entries()), 0)

    def test_informational_split_from_a_non_allowed_caller_raises(self):
        with self.assertRaises(InformationalNotAllowedError):
            self._from_foreign_file(split="replay_informational")
        self.assertEqual(len(self.tl.ledger.entries()), 0)

    def test_ordinary_run_from_a_foreign_file_still_counts_as_a_trial(self):
        self._from_foreign_file()
        self.assertEqual(self.tl.ledger.trial_count(), 1)

    def test_allowed_caller_works_and_counts_are_reported_separately(self):
        run(self.bars, SmaBreakout(), cfg(spread=1.0), self.tl.ledger, "a@v1", {"n": 1})
        run(self.bars, SmaBreakout(), cfg(spread=1.0), self.tl.ledger, "b@v1", {"n": 2}, informational=True)
        self.assertEqual(self.tl.ledger.counts(), {"trial_count": 1, "distinct_trials": 1, "informational_count": 1,
                                                   "run_lines_total": 2})


class TestDocumentedDivergences(unittest.TestCase):
    """Pins behaviour that differs from design.md or was changed on purpose, so a later change is deliberate.
    AMENDED in Job N (docs/phase2/design.addendum3.md): the two tests below pinned DIVERGENCES that Job N fixed;
    they were renamed and now pin the corrected behaviour."""

    def test_stage_b_open_breach_uses_gap_slippage_per_design_section_7(self):
        # BEFORE (Job L): liquidation price 100 - 2 = 98 (stop_slippage). AFTER (Job N): 100 - 5 = 95 (gap_slippage).
        rows = [(100.0, 100.0, 100.0, 100.0), (100.0, 100.0, 100.0, 100.0), (100.0, 110.0, 95.0, 100.0), (100.0, 100.0, 100.0, 100.0)]
        c = cfg(balance=100.0, leverage=10.0, stop_out=60.0, gap_slip=5.0, stop_slip=2.0)
        r = simulate(bars_from(rows), Script({1: lambda ctx, v: ctx.stop("buy", 9.5, 100.0)}), c)
        so = [f for f in r.fills if f[8] == "stop_out"]
        self.assertEqual(len(so), 1)
        self.assertAlmostEqual(so[0][7], 100.0 - 5.0, places=9)

    def test_stage_b_crossing_inside_the_bar_still_uses_stop_slippage(self):
        # Level fine at the open, crosses 60% inside the bar: priced at the crossing price with stop_slippage (2).
        # Long 5 @100, equity 100, lev 10 -> margin 50; level(m)=(100+5(m-100))/(5m/10)*100 hits 60 at m ~ 83.33 (lo 70).
        rows = [(100.0, 100.0, 100.0, 100.0), (100.0, 100.0, 100.0, 100.0), (100.0, 100.0, 70.0, 80.0), (80.0, 80.0, 80.0, 80.0)]
        c = cfg(balance=100.0, leverage=10.0, stop_out=60.0, gap_slip=5.0, stop_slip=2.0)
        r = simulate(bars_from(rows), Script({1: lambda ctx, v: ctx.market("buy", 5.0)}), c)
        so = [f for f in r.fills if f[8] == "stop_out"]
        self.assertEqual(len(so), 1)
        a, b = 70.0, 100.0
        for _ in range(100):
            m = (a + b) / 2
            if (100 + 5 * (m - 100)) / (5 * m / 10) * 100 <= 60:
                a = m
            else:
                b = m
        self.assertAlmostEqual(so[0][7], a - 2.0, places=6)

    def test_mae_mfe_include_the_exit_bar(self):
        # BEFORE (Job L): (mae, mfe) == (0.0, 0.0) for this one-bar stop-out. AFTER (Job N): the exit bar's range
        # counts: bar (100,101,90,95) gives mae -10 (low 90 vs entry 100), mfe +1 (high 101).
        rows = [(100, 100, 100, 100)] * 3 + [(100, 101, 90, 95)] + [(95, 95, 95, 95)] * 2
        r = simulate(bars_from(rows), Script({1: lambda c, v: c.market("buy", 1.0, sl=95.0)}), cfg())
        t = r.trade_dicts()[0]
        self.assertEqual((t["reason"], t["net"]), ("sl", -5.0))
        self.assertEqual((t["mae"], t["mfe"]), (-10.0, 1.0))

    def test_mae_is_never_smaller_in_magnitude_than_the_realised_stop_loss(self):
        # gap through the stop: exit at 90 (open 90, stop 95); the bar range is a flat 90, entry 100 -> loss 10
        rows = [(100, 100, 100, 100)] * 3 + [(90, 90, 90, 90)] + [(90, 90, 90, 90)] * 2
        r = simulate(bars_from(rows), Script({1: lambda c, v: c.market("buy", 1.0, sl=95.0)}), cfg())
        t = r.trade_dicts()[0]
        self.assertEqual(t["net"], -10.0)
        self.assertLessEqual(t["mae"], t["net"])

    def test_short_exit_bar_mae_mfe(self):
        rows = [(100, 100, 100, 100)] * 3 + [(100, 106, 98, 105)] + [(105, 105, 105, 105)] * 2
        r = simulate(bars_from(rows), Script({1: lambda c, v: c.market("sell", 1.0, sl=105.0)}), cfg())
        t = r.trade_dicts()[0]
        self.assertEqual((t["reason"], t["net"]), ("sl", -5.0))
        self.assertEqual((t["mae"], t["mfe"]), (-6.0, 2.0))

    def test_exit_at_the_open_by_market_order_does_not_take_the_exit_bar_range(self):
        # a position closed by a market order at the OPEN of bar 3 was not exposed to bar 3's range
        rows = [(100, 100, 100, 100)] * 3 + [(100, 150, 50, 100)] + [(100, 100, 100, 100)] * 2
        r = simulate(bars_from(rows), Script({1: lambda c, v: c.market("buy", 1.0), 2: lambda c, v: c.close()}), cfg())
        t = r.trade_dicts()[0]
        self.assertEqual((t["exit_idx"], t["mae"], t["mfe"]), (3, 0.0, 0.0))

    def test_intrabar_entry_pays_funding_for_its_entry_bar(self):
        # limit buy at 99 fills in bar 2 (low 98) and is held to the end of bar 2 and bar 3 -> 2 bars of funding
        rows = [(100, 100, 100, 100)] * 2 + [(100, 100, 98, 100)] + [(100, 100, 100, 100)] * 2
        c = cfg(fl=6e-3)     # per-hour rate: one 60 s bar costs 1e-4 of notional
        r = simulate(bars_from(rows), Script({1: lambda ctx, v: ctx.limit("buy", 1.0, 99.0)}), c)
        ent = [f for f in r.fills if f[8] == "entry"][0]
        self.assertEqual(ent[0], 2)
        t = r.trade_dicts()[0]
        self.assertEqual(t["exit_idx"], 4)
        self.assertAlmostEqual(r.cost_funding, 3 * 100.0 * 1e-4, places=9)   # bars 2, 3 and 4 (end_of_data at close of 4)

    def test_intrabar_entry_closed_inside_its_own_bar_pays_no_funding(self):
        rows = [(100, 100, 100, 100)] * 2 + [(100, 103, 98, 101)] + [(101, 101, 101, 101)] * 2
        c = cfg(fl=6e-3)   # (tp cannot fill in its own entry bar: tp_from = j+1, so an SL is used)
        r = simulate(bars_from(rows), Script({1: lambda ctx, v: ctx.limit("buy", 1.0, 99.0, sl=98.5)}), c)
        self.assertEqual(r.trade_dicts()[0]["reason"], "sl")
        self.assertEqual(r.cost_funding, 0.0)


class TestAutoAnchor(unittest.TestCase):
    """Job N item 5: the PROJECT ledger re-anchors atomically after every append, closing the tail-deletion hole.
    Temp ledgers keep their old behaviour (no anchor file). Everything runs on temp paths."""

    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.lp = os.path.join(self.d, "trials.jsonl")
        self.ap = os.path.join(self.d, "ledger_anchor.txt")

    def _project(self):
        from unittest import mock
        return mock.patch.multiple(ledger_mod, PROJECT_LEDGER=self.lp, PROJECT_ANCHOR=self.ap)

    def test_append_two_lines_delete_the_last_check_anchor_fails(self):
        with self._project():
            led = Ledger(self.lp, create=True)
            led.append({"event": "note", "n": 1})
            led.append({"event": "note", "n": 2})
        self.assertTrue(check_anchor(self.lp, self.ap)[0])
        lines = rd(self.lp).splitlines(True)
        wr(self.lp, lines[0])                                  # tail deletion: the chain alone is still valid
        self.assertTrue(Ledger(self.lp, create=False).verify()[0])
        ok, msg = check_anchor(self.lp, self.ap)
        self.assertFalse(ok)
        self.assertIn("truncated", msg)

    def test_anchor_tracks_every_append(self):
        with self._project():
            led = Ledger(self.lp, create=True)
            for k in range(1, 4):
                led.append({"event": "note", "n": k})
                self.assertEqual(ledger_mod.read_anchor(self.ap)[:2], (k, led.anchor()[1]))
        self.assertEqual([f for f in os.listdir(self.d) if ".tmp" in f], [])   # atomic write leaves no temp file

    def test_temp_ledger_is_not_auto_anchored(self):
        with self._project():
            led = Ledger(os.path.join(self.d, "other.jsonl"))
            led.append({"event": "note"})
        self.assertFalse(os.path.exists(self.ap))

    def test_explicit_auto_anchor_works_on_a_non_project_ledger(self):
        led = Ledger(os.path.join(self.d, "x.jsonl"), auto_anchor=self.ap)
        led.append({"event": "note"})
        self.assertEqual(ledger_mod.read_anchor(self.ap)[0], 1)

    def test_append_is_refused_when_the_ledger_no_longer_matches_its_anchor(self):
        with self._project():
            led = Ledger(self.lp, create=True)
            led.append({"event": "note", "n": 1})
            led.append({"event": "note", "n": 2})
            lines = rd(self.lp).splitlines(True)
            wr(self.lp, lines[0])
            fresh = Ledger(self.lp)
            before = rd(self.ap)
            with self.assertRaises(ledger_mod.AnchorError):
                fresh.append({"event": "note", "n": 3})        # would otherwise launder the deletion
            self.assertEqual(rd(self.ap), before)
            self.assertEqual(rd(self.lp), lines[0])

    def test_append_is_refused_when_the_anchor_file_is_missing_on_a_nonempty_ledger(self):
        with self._project():
            led = Ledger(self.lp, create=True)
            led.append({"event": "note", "n": 1})
            os.remove(self.ap)
            with self.assertRaises(ledger_mod.AnchorError):
                Ledger(self.lp).append({"event": "note", "n": 2})

    def test_run_on_a_project_standin_ledger_anchors_the_run_line(self):
        with self._project():
            led = Ledger(self.lp, create=True)
            run(flat(50), Script({}), cfg(), led, "t@v1", {})
        self.assertEqual(ledger_mod.read_anchor(self.ap)[0], 1)
        self.assertTrue(check_anchor(self.lp, self.ap)[0])


if __name__ == "__main__":
    unittest.main()
