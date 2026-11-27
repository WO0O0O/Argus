"""D45 evidence: the two configurations that scripts/trade_attribution.py replays with an UNLEDGERED simulate() are exactly the ledgered rows p5dan2@none and p5bounce@none
(RunConfig, params, leverage, profile, hold cap, strategy constructor values). The ledger is only READ."""
import importlib.util
import json
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
LEDGER = os.path.join(ROOT, "data", "ledger", "trials.jsonl")


def load(name):
    if ROOT not in sys.path:
        sys.path.insert(0, ROOT)
    sys.path.insert(0, os.path.join(ROOT, "scripts"))
    spec = importlib.util.spec_from_file_location(name, os.path.join(ROOT, "scripts", name + ".py"))
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def simple_attrs(obj):
    return {k: v for k, v in vars(obj).items() if isinstance(v, (int, float, str, bool, type(None))) and not k.startswith("_")}


@unittest.skipUnless(os.path.exists(LEDGER), "ledger not present")
class MatchesTheLedger(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.attr = load("trade_attribution")
        cls.p5 = load("phase5_search")
        with open(LEDGER) as fh:
            rows = [json.loads(x) for x in fh if x.strip()]
        cls.rows = {}
        for fam in ("p5dan2", "p5bounce"):
            r = [e for e in rows if e.get("event") == "run" and e.get("split") == "phase5_search" and e.get("family") == fam and (e.get("params") or {}).get("control") == "none"]
            assert len(r) == 1, (fam, len(r))
            cls.rows[fam] = r[0]
        from src.explore import costs
        cls.prof = costs.load_profiles()[cls.attr.REPLAY_PROFILE]

    def pair(self):
        b = {n: (mk, lev) for n, mk, lev in self.attr.replay_bases()}
        return (("p5dan2", "dan2"), ("p5bounce", "bounce2h")), b

    def test_run_config_equals_the_ledger_config_field_for_field(self):
        pairs, b = self.pair()
        for fam, name in pairs:
            mk, lev = b[name]
            mine = self.attr.replay_config(name, lev, self.prof).to_dict()
            led = self.rows[fam]["config"]
            self.assertEqual(mine, led, "%s: RunConfig differs from the ledger row" % fam)

    def test_params_profile_leverage_and_hold_cap_equal_the_ledger_params(self):
        pairs, b = self.pair()
        d = self.rows["p5dan2"]["params"]
        self.assertEqual(d["dan2"], self.attr.REPLAY_DAN2_PARAMS)
        self.assertEqual(d["leverage"], b["dan2"][1])
        for fam, _ in pairs:
            p = self.rows[fam]["params"]
            self.assertEqual(p["profile"], self.attr.REPLAY_PROFILE)
            self.assertEqual(p["hold_cap_h"], self.attr.REPLAY_HOLD_CAP_H)
            self.assertEqual((p["control"], p["condition"], p["base"]), ("none", None, fam))

    def test_strategy_objects_equal_the_ones_phase5_builds(self):
        pairs, b = self.pair()
        p5 = {fam: fn for fam, _, fn, _, _ in self.p5.BASES}
        for fam, name in pairs:
            mine = b[name][0]()
            theirs = p5[fam]()
            self.assertIs(type(mine), type(theirs))
            self.assertEqual(simple_attrs(mine), simple_attrs(theirs), fam)
            wrapped = self.attr.replay_strategy(b[name][0])
            self.assertEqual(wrapped.max_hold_s, 24 * 3600)
            self.assertEqual((wrapped.cond.p, wrapped.cond.id), (1.0, "always"))      # the always-open gate the ledgered 'none' control uses
        _, _, f, _, lev = [x for x in self.p5.BASES if x[0] == "p5dan2"][0]
        self.assertEqual(lev, b["dan2"][1])
        self.assertEqual([x for x in self.p5.BASES if x[0] == "p5bounce"][0][4], b["bounce2h"][1])


if __name__ == "__main__":
    unittest.main()
