"""Archive: hiding only. Counts, variants and trial totals must be identical with or without it."""
import json
import os
import tempfile
import unittest

from app import data
from app.data import Store

REAL = os.path.exists(data.RESULTS) and os.path.exists(data.ANALYSIS)


class ArchiveFile(unittest.TestCase):
    def test_archive_file_is_well_formed_and_says_pending_signoff(self):
        with open(data.ARCHIVE) as fh:
            d = json.load(fh)
        self.assertIn("PENDING", d["status"])
        self.assertIn("nothing is deleted", d["status"].lower())
        for fam, v in d["archived"].items():
            self.assertTrue(v["reason"])
            self.assertRegex(v["date"], r"^\d{4}-\d{2}-\d{2}$")

    @unittest.skipUnless(REAL, "Phase 3 outputs not present")
    def test_archived_ids_exist_were_null_and_changes_no_counts(self):
        arch = Store()
        none = Store(archive_path=os.path.join(tempfile.gettempdir(), "no_such_archive.json"))
        fa, fn = arch.families(), none.families()
        self.assertEqual(fn["nArchived"], 0)
        self.assertGreater(fa["nArchived"], 0)
        # identical content apart from the archived flag: nothing removed, nothing recounted
        strip = lambda f: [{k: v for k, v in x.items() if k != "archived"} for x in f["families"]]
        self.assertEqual(strip(fa), strip(fn))
        self.assertEqual(sum(x["nVariants"] for x in fa["families"]), sum(x["nVariants"] for x in fn["families"]))
        self.assertEqual(arch.overview({"holdoutSealed": True})["nVariants"], none.overview({"holdoutSealed": True})["nVariants"])
        for x in fa["families"]:
            if x["archived"]:
                self.assertEqual(x["representative"]["verdict"], "NULL", x["family"])           # only NULL families are archived

    def test_missing_or_corrupt_archive_hides_nothing(self):
        with tempfile.TemporaryDirectory() as t:
            p = os.path.join(t, "a.json")
            with open(p, "w") as fh:
                fh.write("{broken")
            self.assertEqual(Store(archive_path=p).archive(), ("", {}))
            with open(p, "w") as fh:
                json.dump({"archived": ["x"]}, fh)
            self.assertEqual(Store(archive_path=p).archive()[1], {})

    def test_front_end_hides_by_default_and_offers_a_toggle(self):
        js = open(os.path.join(os.path.dirname(data.__file__), "static", "app.js")).read()
        self.assertIn("showArchived: false", js)
        self.assertIn("Show archived", js)
        self.assertIn("still counted", js)


if __name__ == "__main__":
    unittest.main()
