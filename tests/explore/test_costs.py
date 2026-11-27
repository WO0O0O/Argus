"""Cost profiles: Vantage figures marked UNVERIFIED, derivation reproducible, old placeholder meaning unchanged."""
import importlib.util
import json
import os
import re
import unittest

from src.explore import costs
from src.strategies import registry

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
HAVE = os.path.exists(os.path.join(ROOT, "context", "trad-data-2025.csv")) and os.path.exists(os.path.join(ROOT, "data", "raw", "coinbase_btcusd_1m.csv"))


def derive_module():
    spec = importlib.util.spec_from_file_location("dvc", os.path.join(ROOT, "scripts", "derive_vantage_costs.py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


class TestConfigFile(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with open(costs.PROFILES_PATH) as fh:
            cls.raw = json.load(fh)
        cls.profs = costs.load_profiles()

    def test_every_figure_has_a_source_a_retrieval_date_a_kind_and_the_unverified_label(self):
        self.assertGreaterEqual(len(self.raw["figures"]), 10)
        for f in self.raw["figures"]:
            self.assertEqual(f["status"], "UNVERIFIED", f["name"])
            self.assertTrue(f["source_url"], f["name"])
            self.assertRegex(f["retrieved"], r"^\d{4}-\d{2}-\d{2}$")
            self.assertIn(f["kind"], ("measured", "published_secondary", "published_secondary_and_measured", "not_found"), f["name"])
            if f["kind"] == "not_found":
                self.assertIsNone(f["value"], f["name"])                      # a missing figure is stated, never invented
                self.assertIn("NOT FOUND", f["note"])
        names = {f["name"] for f in self.raw["figures"]}
        for need in ("BTCUSD spread, Standard STP, typical", "BTCUSD spread, Raw ECN", "Commission, Standard STP", "Commission, Raw ECN", "Swap long (overnight), BTCUSD",
                     "Swap short, BTCUSD", "Contract size", "Minimum lot", "Leverage on crypto CFDs", "Trading hours, BTCUSD"):
            self.assertIn(need, names)
        self.assertIn("UNVERIFIED", self.raw["status_note"])

    def test_calibrated_profile_is_unverified_and_placeholder_keeps_its_label(self):
        self.assertEqual(self.profs["vantage_btc_v1"]["status"], "UNVERIFIED")
        self.assertFalse(costs.is_verified(self.profs["vantage_btc_v1"]))
        self.assertEqual(self.profs["placeholder_s10f5"]["status"], "PLACEHOLDER")
        self.assertEqual(self.profs["vantage_btc_v1_stress"]["status"], "UNVERIFIED")

    def test_malformed_profiles_are_refused(self):
        import tempfile
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "p.json")
            for bad in ({}, {"profiles": {}}, {"profiles": {"x": {"status": "MAYBE", "round_trip_bps": 1, "funding_long_annual_pct": 1, "funding_short_annual_pct": 1}}},
                        {"profiles": {"x": {"status": "UNVERIFIED", "round_trip_bps": -1, "funding_long_annual_pct": 1, "funding_short_annual_pct": 1}}},
                        {"profiles": {"x": {"status": "UNVERIFIED", "round_trip_bps": True, "funding_long_annual_pct": 1, "funding_short_annual_pct": 1}}}):
                with open(p, "w") as fh:
                    json.dump(bad, fh)
                with self.assertRaises(costs.CostProfileError):
                    costs.load_profiles(p)
            with self.assertRaises(costs.CostProfileError):
                costs.load_profiles(os.path.join(d, "missing.json"))

    def test_no_token_or_credential_shaped_text_in_the_file(self):
        txt = open(costs.PROFILES_PATH).read()
        self.assertIsNone(re.search(r"\b\d{8,10}:[A-Za-z0-9_-]{30,}\b", txt))


class TestWiring(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.profs = costs.load_profiles()
        cls.spec = registry.benchmark_trials()[1]

    def test_placeholder_profile_reproduces_the_registry_s10f5_run_config_exactly(self):
        mine = costs.run_config(self.spec, self.profs["placeholder_s10f5"])
        reg = registry.run_config(self.spec, "S10F5")
        self.assertEqual(mine.to_dict(), reg.to_dict())                      # old rows keep their meaning: same costs, same hash inputs

    def test_calibrated_profile_changes_only_the_cost_numbers(self):
        cal = costs.run_config(self.spec, self.profs["vantage_btc_v1"]).to_dict()
        reg = registry.run_config(self.spec, "S10F5").to_dict()
        self.assertNotEqual(cal["costs"], reg["costs"])
        for k in ("account", "fills", "symbol", "close_at_end", "cost_scale"):
            self.assertEqual(cal[k], reg[k], k)
        self.assertAlmostEqual(cal["costs"]["commission_rate"], 3.0 / 2.0 / 10000.0)
        self.assertAlmostEqual(cal["costs"]["funding_long_per_hour"], 0.182 / 8760.0)
        self.assertEqual(cal["costs"]["spread"], 0.0)

    def test_intraday_and_netting_specs_keep_their_leverage_and_netting(self):
        for sp in (registry.v1c_trials()[0], registry.benchmark_trials()[5]):
            c = costs.run_config(sp, self.profs["vantage_btc_v1"]).to_dict()
            self.assertEqual(c["account"]["leverage"], sp.leverage)
            self.assertEqual(c["account"]["netting"], sp.netting)

    def test_existing_ledger_rows_are_untouched_by_this_module(self):
        src = open(costs.__file__).read()
        for bad in ("Ledger", "append(", "write_anchor", "informational"):
            self.assertNotIn(bad, src)

    def test_profile_file_hash_is_stable_and_hex(self):
        self.assertRegex(costs.file_sha256(), r"^[0-9a-f]{64}$")


@unittest.skipUnless(HAVE, "trade export or feed not present")
class TestDerivationMatchesConfig(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.d = derive_module().derive()
        cls.p = costs.load_profiles()["vantage_btc_v1"]

    def test_commission_and_contract_size(self):
        self.assertEqual(self.d["commission_nonzero_trades"], 0)
        f = self.d["pnl_per_usd_move_per_lot"]
        self.assertTrue(0.70 < f["min"] < f["median"] < f["max"] < 0.80)      # a GBP-per-USD rate: 1 lot = 1 BTC
        self.assertEqual(self.d["lots_min"], 0.01)
        self.assertGreater(self.d["weekend_trades"], 20)

    def test_swap_and_spread_support_the_profile_numbers(self):
        s = self.d["swap"]
        self.assertAlmostEqual(s["annual_pct_if_charged_5_nights_a_week"], self.p["funding_long_annual_pct"], delta=0.2)
        self.assertEqual(s["uncharged_weekday_nights"], ["Sat", "Sun"])
        self.assertFalse(s["short_swap_observed"])
        sp = self.d["round_trip_spread"]
        self.assertAlmostEqual(sp["mean_bps"], 2.91, delta=0.15)
        self.assertLessEqual(sp["ci95_bps"][0], self.p["round_trip_bps"])
        self.assertGreaterEqual(sp["ci95_bps"][1] + 0.5, self.p["round_trip_bps"])        # 3.0 sits at the top of the 2.3 to 3.5 interval: rounded up, not down

    def test_derivation_is_deterministic(self):
        m = derive_module()
        a, b = m.derive(), m.derive()
        self.assertEqual(a["round_trip_spread"], b["round_trip_spread"])


if __name__ == "__main__":
    unittest.main()
