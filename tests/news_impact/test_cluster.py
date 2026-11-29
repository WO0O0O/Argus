"""D58: news event clustering and the news pressure that counts each event once. Pure functions on hand-made headlines (no network, no files)."""
import unittest

from src.news_impact import cluster, pressure, rules
from src.quant import q2config

Q2 = q2config.load()
CFG = rules.load_config()
NOON = 1790000000
H = 3600


def rec(title, age_h=1.0, d=-1, m=2, c=0.8, src="Outlet", i=None):
    return {"id": i or ("%012x" % (abs(hash((title, age_h, src))) % (16 ** 12))), "ts": NOON - age_h * H, "title": title, "source": src, "direction": d, "magnitude": m, "confidence": c}


ETF = [rec("U.S. Spot Bitcoin ETFs Post Record $5.78 Billion Monthly Outflow", 4, src="Reuters"),
       rec("Bitcoin's $5.78B November ETF Outflow Beats June's Record", 2, src="CoinDesk"),
       rec("Bitcoin price decline hits 26.3% as ETF outflows set a $5.78B November record", 3, src="Decrypt")]


class Features(unittest.TestCase):
    def test_the_same_key_number_is_found_in_every_spelling(self):
        keys = [cluster.features(t, Q2)[1] for t in ("ETF outflows hit $5.78B", "A $5.78 billion outflow", "outflow of 5.78bn dollars", "record $5.780B exit")]
        self.assertEqual(keys[0], frozenset(["5.78b"]))
        self.assertEqual(keys[1], keys[0])
        self.assertEqual(keys[2], keys[0])
        self.assertEqual(keys[3], keys[0])

    def test_plain_numbers_and_years_are_not_key_numbers(self):
        self.assertEqual(cluster.features("In 2026 bitcoin has 3 big problems", Q2)[1], frozenset())
        self.assertEqual(cluster.features("Bitcoin falls 26% in a month", Q2)[1], frozenset(["26%"]))
        self.assertEqual(cluster.features("Bitcoin falls to $60,000", Q2)[1], frozenset(["60000"]))
        self.assertEqual(cluster.features("a $389M outflow", Q2)[1], frozenset(["389m"]))

    def test_stopwords_short_words_and_plurals(self):
        w, _ = cluster.features("The ETFs are bleeding outflows from the funds", Q2)
        self.assertIn("etf", w)
        self.assertIn("outflow", w)
        self.assertNotIn("the", w)
        self.assertNotIn("are", w)
        self.assertEqual(cluster.features("Gas glass", Q2)[0], frozenset(["gas", "glass"]))      # 'ss' words keep their s, 3-letter words are not stemmed

    def test_bad_titles_do_not_raise(self):
        for t in (None, "", 5, "$", "%%%", "\u0000"):
            cluster.features(t, Q2)


class Matching(unittest.TestCase):
    def test_three_outlets_one_event(self):
        cl = cluster.cluster(ETF, Q2)
        self.assertEqual(len(cl), 1)
        self.assertEqual(sorted(cl[0]), [0, 1, 2])

    def test_different_events_stay_apart(self):
        rs = [rec("Bitcoin ETFs see record outflows in November", 3), rec("Fed holds rates steady as inflation cools", 3), rec("Ethereum upgrade goes live this week", 3)]
        self.assertEqual(len(cluster.cluster(rs, Q2)), 3)

    def test_high_word_overlap_without_a_number(self):
        a = rec("Bitcoin falls below sixty thousand after liquidation wave hits traders", 5)
        b = rec("Bitcoin falls below sixty thousand as liquidation wave hits traders", 4)
        self.assertEqual(len(cluster.cluster([a, b], Q2)), 1)
        c = rec("Bitcoin falls below sixty thousand while stocks rally", 4)
        self.assertEqual(len(cluster.cluster([a, c], Q2)), 2)                  # only 4 shared words of 10: under the 0.6 threshold (version 2; version 1 was 0.5)

    def test_ties_on_time_are_broken_by_title_then_url_not_input_order(self):
        a = rec("Zebra headline about bitcoin ETF outflow record", 2, src="A")
        b = rec("Alpha headline about bitcoin ETF outflow record", 2, src="B")
        b["ts"] = a["ts"]
        for order in ([a, b], [b, a]):
            cl = cluster.cluster(order, Q2)
            self.assertEqual([sorted(order[i]["title"] for i in m) for m in cl], [["Alpha headline about bitcoin ETF outflow record", "Zebra headline about bitcoin ETF outflow record"]])
            self.assertEqual(order[cl[0][0]]["title"], "Alpha headline about bitcoin ETF outflow record")      # the same lead either way round

    def test_same_number_alone_is_not_enough_it_needs_two_shared_words(self):
        a = rec("Strategy buys bitcoin worth $500M", 3)
        b = rec("Ether treasury raises $500M", 3)
        self.assertEqual(len(cluster.cluster([a, b], Q2)), 2)
        c = rec("Bitcoin treasury Strategy raises $500M", 3)
        self.assertEqual(len(cluster.cluster([a, c], Q2)), 1)

    def test_short_headlines_do_not_match_by_overlap(self):
        a, b = rec("Bitcoin falls", 2), rec("Bitcoin falls", 2.5)
        self.assertEqual(len(cluster.cluster([a, b], Q2)), 2)                  # fewer than 3 content words each: the overlap rule is off

    def test_the_24_hour_window(self):
        a = rec("Bitcoin ETFs post record $5.78B outflow", 30)
        b = rec("Bitcoin ETFs post record $5.78B outflow", 5)
        self.assertEqual(len(cluster.cluster([a, b], Q2)), 2)
        c = rec("Bitcoin ETFs post record $5.78B outflow", 7)
        self.assertEqual(len(cluster.cluster([a, c], Q2)), 1)                  # 23 h apart
        d = rec("Bitcoin ETFs post record $5.78B outflow", 4.9)
        self.assertEqual(len(cluster.cluster([rec("Bitcoin ETFs post record $5.78B outflow", 29.1), d], Q2)), 2)

    def test_no_chaining_a_story_is_compared_with_the_seed_only(self):
        a = rec("alpha bravo charlie delta echo foxtrot", 20)
        b = rec("alpha bravo charlie delta echo golf", 10)        # 5 of 7 shared with a: 0.71
        self.assertEqual(len(cluster.cluster([a, b], Q2)), 1)
        d = rec("alpha charlie delta echo golf juliet", 1)        # 4 of 8 with a (0.5), 5 of 7 with b (0.71): matches b but NOT the seed a
        self.assertEqual(len(cluster.cluster([a, b, d], Q2)), 2)  # version 1 chained d onto b; version 2 does not
        self.assertEqual(sorted(len(m) for m in cluster.cluster([a, b, d], Q2)), [1, 2])

    def test_different_key_numbers_never_merge(self):
        a = rec("Bitcoin ETFs post record outflow of $389M on Friday", 3)
        b = rec("Bitcoin ETFs post record outflow of $2.8B on Friday", 3)
        self.assertEqual(len(cluster.cluster([a, b], Q2)), 2)          # near-identical words, different figures
        c = rec("Bitcoin ETFs post record outflow on Friday", 3)       # no figure: no conflict, words decide
        self.assertEqual(len(cluster.cluster([a, c], Q2)), 1)

    def test_the_real_5_78b_failure_stays_apart(self):
        """TUNED-TO-BARS: the version 2 cluster rule was retuned on this very live example after the failure was seen (D58b), so passing it is a regression guard, not independent evidence that the rule is right."""
        story = [rec("U.S. Spot Bitcoin ETFs Post Record $5.78 Billion Monthly Outflow", 6, src="Reuters"),
                 rec("Bitcoin's $5.78B November ETF Outflow Beats June's Record", 5, src="CoinDesk"),
                 rec("Bitcoin price decline hits 26.3% as ETF outflows set a $5.78B November record", 4, src="Decrypt"),
                 rec("Spot Bitcoin ETFs see $389M outflow on one day as November record outflow nears", 3, src="A"),
                 rec("BlackRock bitcoin ETF sheds $2.8B in November outflow record month", 3, src="B"),
                 rec("$7B bitcoin options expiry looms after record ETF outflow in November", 2, src="C"),
                 rec("$228M liquidation hits bitcoin traders amid record ETF outflow in November", 2, src="D")]
        cl = cluster.cluster(story, Q2)
        groups = sorted(sorted(m) for m in cl)
        self.assertEqual(groups, [[0, 1, 2], [3], [4], [5], [6]])
        ann = cluster.annotate(story, Q2)
        self.assertEqual(len(ann), 5)
        self.assertEqual(max(s["clusterMore"] for s in story), 2)

    def test_config_version_two(self):
        self.assertEqual(Q2["version"], 2)
        self.assertEqual(Q2["news"]["jaccard"], 0.6)

    def test_records_without_a_time_or_title_are_their_own_cluster_and_nothing_raises(self):
        rs = [{"title": "x y z w"}, {"ts": None, "title": "x y z w"}, {"ts": NOON, "title": None}, {"ts": True, "title": "a b c d"}, rec("real story about bitcoin etf", 1)]
        self.assertEqual(len(cluster.cluster(rs, Q2)), 5)
        self.assertEqual(cluster.cluster([], Q2), [])

    def test_order_of_input_does_not_change_the_clusters(self):
        a = cluster.cluster(ETF + [rec("Fed holds rates steady", 2)], Q2)
        b = cluster.cluster(list(reversed(ETF + [rec("Fed holds rates steady", 2)])), Q2)
        sizes = lambda cl: sorted(len(x) for x in cl)
        self.assertEqual(sizes(a), sizes(b))


class Annotate(unittest.TestCase):
    def test_lead_is_the_strongest_then_the_most_confident_then_the_earliest(self):
        rs = [rec("Bitcoin ETFs post record $5.78B outflow today", 4, m=2, c=0.9, src="A"), rec("Bitcoin ETFs post record $5.78B outflow", 3, m=3, c=0.5, src="B"),
              rec("Bitcoin ETFs post record $5.78B outflow", 2, m=3, c=0.5, src="C"), rec("Bitcoin ETFs post record $5.78B outflow", 1, m=3, c=0.7, src="D")]
        cl = cluster.annotate(rs, Q2)
        self.assertEqual(len(cl), 1)
        lead = [r for r in rs if r["clusterLead"]]
        self.assertEqual(len(lead), 1)
        self.assertEqual(lead[0]["source"], "D")
        self.assertEqual(lead[0]["clusterMore"], 3)
        self.assertEqual(sorted(lead[0]["clusterSources"]), ["A", "B", "C"])
        for r in rs:
            self.assertEqual(r["clusterId"], lead[0]["id"])
            if not r["clusterLead"]:
                self.assertEqual((r["clusterMore"], r["clusterSources"]), (0, []))
        tie = [rec("Bitcoin ETFs post record $5.78B outflow", 4, m=3, c=0.5, src="early"), rec("Bitcoin ETFs post record $5.78B outflow", 2, m=3, c=0.5, src="late")]
        cluster.annotate(tie, Q2)
        self.assertEqual([r["source"] for r in tie if r["clusterLead"]], ["early"])

    def test_singletons_lead_themselves(self):
        rs = [rec("Fed holds rates steady as inflation cools", 1), rec("Ethereum upgrade goes live this week", 2)]
        cluster.annotate(rs, Q2)
        self.assertTrue(all(r["clusterLead"] and r["clusterMore"] == 0 for r in rs))

    def test_source_names_are_bounded_and_deduplicated(self):
        rs = [rec("Bitcoin ETFs post record $5.78B outflow", 1 + i * 0.1, src=("X" * 100 if i % 2 else "Same")) for i in range(12)]
        cluster.annotate(rs, Q2)
        lead = [r for r in rs if r["clusterLead"]][0]
        self.assertLessEqual(len(lead["clusterSources"]), 6)
        self.assertTrue(all(len(s) <= 40 for s in lead["clusterSources"]))
        self.assertEqual(len(set(lead["clusterSources"])), len(lead["clusterSources"]))
        self.assertEqual(lead["clusterMore"], 11)


class PressureOnceperEvent(unittest.TestCase):
    def test_three_copies_count_once_not_three_times(self):
        legacy = pressure.aggregate(ETF, NOON, CFG)
        cl = cluster.cluster(ETF, Q2)
        new = pressure.aggregate(ETF, NOON, CFG, cl)
        one = max(abs(pressure.contribution(r, NOON)) for r in ETF)
        self.assertAlmostEqual(abs(new["raw"]), one, places=2)
        self.assertGreater(abs(legacy["raw"]), 2.5 * abs(new["raw"]))
        self.assertEqual((new["n"], new["nStories"]), (1, 3))
        self.assertAlmostEqual(new["rawUnclustered"], legacy["raw"], places=2)
        self.assertEqual(new["drivers"][0]["copies"], 3)

    def test_the_member_with_the_largest_contribution_is_used(self):
        rs = [rec("Bitcoin ETFs post record $5.78B outflow", 10, m=3, c=0.9), rec("Bitcoin ETFs post record $5.78B outflow", 0.5, m=1, c=0.5)]
        new = pressure.aggregate(rs, NOON, CFG, cluster.cluster(rs, Q2))
        self.assertAlmostEqual(new["raw"], pressure.contribution(rs[1], NOON) if abs(pressure.contribution(rs[1], NOON)) > abs(pressure.contribution(rs[0], NOON)) else pressure.contribution(rs[0], NOON), places=2)

    def test_distinct_events_still_add_up_and_the_clip_holds(self):
        rs = [rec("Exchange hack drains $400M from users wallets", 1, m=3, c=1.0), rec("Fed signals surprise rate hike in december meeting", 1, m=3, c=1.0), rec("Tariffs on chips announced by White House", 1, m=3, c=1.0),
              rec("Whale dumps thousands of bitcoin on exchanges overnight", 1, m=3, c=1.0)]
        cl = cluster.cluster(rs, Q2)
        self.assertEqual(len(cl), 4)
        new = pressure.aggregate(rs, NOON, CFG, cl)
        self.assertEqual(new["score"], -10.0)
        self.assertGreater(abs(new["raw"]), 10.0)

    def test_without_clusters_the_old_shape_and_numbers_are_unchanged(self):
        a = pressure.aggregate(ETF, NOON, CFG)
        self.assertEqual(sorted(a), ["drivers", "n", "raw", "score"])
        self.assertEqual(a["n"], 3)
        self.assertEqual(pressure.aggregate([], NOON, CFG), {"score": 0.0, "raw": 0.0, "n": 0, "drivers": []})

    def test_a_record_the_clusters_forgot_still_counts(self):
        a = pressure.aggregate(ETF, NOON, CFG, [[0, 1]])
        self.assertEqual(a["n"], 2)

    def test_stale_and_future_members_do_not_count_and_do_not_hide_the_cluster(self):
        old = rec("Bitcoin ETFs post record $5.78B outflow", 30, m=3, c=1.0)
        fresh = rec("Bitcoin ETFs post record $5.78B outflow", 1, m=1, c=0.5)
        future = rec("Bitcoin ETFs post record $5.78B outflow", -2, m=3, c=1.0)
        rs = [old, fresh, future]
        new = pressure.aggregate(rs, NOON, CFG, [[0, 1, 2]])
        self.assertAlmostEqual(new["raw"], pressure.contribution(fresh, NOON), places=2)
        self.assertEqual(new["n"], 1)

    def test_an_event_with_conflicting_scores_uses_the_strongest_not_the_sum(self):
        up = rec("Bitcoin ETFs post record $5.78B outflow", 1, d=1, m=2, c=0.6)
        dn = rec("Bitcoin ETFs post record $5.78B outflow", 1, d=-1, m=3, c=0.9)
        new = pressure.aggregate([up, dn], NOON, CFG, [[0, 1]])
        self.assertLess(new["raw"], 0)
        self.assertAlmostEqual(new["raw"], pressure.contribution(dn, NOON), places=2)


if __name__ == "__main__":
    unittest.main()
