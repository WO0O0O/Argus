"""Job O: empty-ledger anchor hole (review Job N review), directory fsync, temp-file cleanup. Temp paths only."""
import os
import shutil
import tempfile
import unittest
from unittest import mock

from src.backtester import Ledger
from src.backtester import ledger as ledger_mod
from src.backtester.ledger import AnchorError, check_anchor


class TestEmptyLedgerAnchor(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)
        self.lp = os.path.join(self.d, "trials.jsonl")
        self.ap = os.path.join(self.d, "ledger_anchor.txt")

    def _two_lines(self):
        led = Ledger(self.lp, auto_anchor=self.ap)
        led.append({"event": "note", "n": 1})
        led.append({"event": "note", "n": 2})

    def test_reviewer_probe_truncate_to_zero_bytes_then_append_raises(self):
        self._two_lines()
        open(self.lp, "w").close()
        anchor_before = open(self.ap).read()
        with self.assertRaises(AnchorError):
            Ledger(self.lp, auto_anchor=self.ap).append({"event": "note", "n": 3})
        self.assertEqual(os.path.getsize(self.lp), 0)             # nothing written
        self.assertEqual(open(self.ap).read(), anchor_before)     # anchor not laundered
        self.assertFalse(check_anchor(self.lp, self.ap)[0])

    def test_stale_instance_after_truncation_is_also_refused(self):
        led = Ledger(self.lp, auto_anchor=self.ap)
        led.append({"event": "note", "n": 1})
        open(self.lp, "w").close()
        fresh = Ledger(self.lp, auto_anchor=self.ap)
        with self.assertRaises(AnchorError):
            fresh.append({"event": "note"})

    def test_project_standin_zero_byte_ledger_is_refused(self):
        with mock.patch.multiple(ledger_mod, PROJECT_LEDGER=self.lp, PROJECT_ANCHOR=self.ap):
            led = Ledger(self.lp, create=True)
            led.append({"event": "note", "n": 1})
            open(self.lp, "w").close()
            with self.assertRaises(AnchorError):
                Ledger(self.lp).append({"event": "note", "n": 2})

    def test_unreadable_anchor_on_empty_ledger_is_refused(self):
        open(self.lp, "w").close()
        with open(self.ap, "w") as fh:
            fh.write("garbage\n")
        with self.assertRaises(AnchorError):
            Ledger(self.lp, auto_anchor=self.ap).append({"event": "note"})

    def test_first_creation_without_file_or_anchor_still_works(self):
        with mock.patch.multiple(ledger_mod, PROJECT_LEDGER=self.lp, PROJECT_ANCHOR=self.ap):
            led = Ledger(self.lp, create=True)
            led.append({"event": "note"})
        self.assertEqual(ledger_mod.read_anchor(self.ap)[0], 1)
        self.assertTrue(check_anchor(self.lp, self.ap)[0])

    def test_empty_existing_file_with_zero_count_anchor_works(self):
        open(self.lp, "w").close()
        with open(self.ap, "w") as fh:
            fh.write("ledger  x\ncount  0\nhead_hash  %s\n" % ledger_mod.GENESIS)
        Ledger(self.lp, auto_anchor=self.ap).append({"event": "note"})
        self.assertEqual(ledger_mod.read_anchor(self.ap)[0], 1)

    def test_empty_file_no_anchor_works(self):
        open(self.lp, "w").close()
        Ledger(self.lp, auto_anchor=self.ap).append({"event": "note"})
        self.assertEqual(ledger_mod.read_anchor(self.ap)[0], 1)


class TestAtomicWrite(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.d, True)

    def test_directory_is_fsynced_and_content_written(self):
        p = os.path.join(self.d, "a.txt")
        with mock.patch.object(ledger_mod.os, "fsync", wraps=os.fsync) as fs:
            ledger_mod._atomic_write(p, "hello\n")
        self.assertEqual(open(p).read(), "hello\n")
        self.assertEqual(fs.call_count, 2)                         # file + directory
        self.assertEqual(os.listdir(self.d), ["a.txt"])

    def test_directory_fsync_failure_is_ignored(self):
        p = os.path.join(self.d, "a.txt")
        real = os.fsync
        calls = []

        def fake(fd):
            calls.append(fd)
            if len(calls) == 2:
                raise OSError("no dir fsync")
            return real(fd)
        with mock.patch.object(ledger_mod.os, "fsync", fake):
            ledger_mod._atomic_write(p, "x")
        self.assertEqual(open(p).read(), "x")

    def test_failed_write_leaves_no_stray_tmp_and_keeps_old_file(self):
        p = os.path.join(self.d, "a.txt")
        with open(p, "w") as fh:
            fh.write("old")
        with mock.patch.object(ledger_mod.os, "replace", side_effect=OSError("boom")):
            with self.assertRaises(OSError):
                ledger_mod._atomic_write(p, "new")
        self.assertEqual(os.listdir(self.d), ["a.txt"])
        self.assertEqual(open(p).read(), "old")


if __name__ == "__main__":
    unittest.main()
