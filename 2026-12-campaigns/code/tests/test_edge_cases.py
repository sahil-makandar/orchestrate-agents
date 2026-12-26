"""One test per entry in code/edge_cases.md (test name carries the id).

Run: python -m unittest discover -s code/tests -t code
"""
from __future__ import annotations

import csv
import json
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

from tests.helpers import Case, funded, why
from agent import checks, engine, media, writer
from agent import reading as reading_module
from agent.data import Dataset
from agent.reading import Reading


def two_ads(**kwargs):
    return Case(**kwargs).scope("s1").delivery("a1", "s1", spend=60, outcomes=20).delivery(
        "a2", "s1", spend=60, outcomes=10)


class EdgeCases(unittest.TestCase):
    def test_e01_null_cap_is_bounded_by_budget(self):
        r = Case(budget=145).scope("s1", cap=None).delivery("a1", "s1").run()
        self.assertEqual(funded(r), {("a1", "s1"): 145})

    def test_e02_zero_cap_funds_nothing_but_lists_pair(self):
        r = Case().scope("s1", cap=0).delivery("a1", "s1").run()
        self.assertEqual((funded(r), r.unallocated, len(r.pairs)), ({}, 100, 1))

    def test_e03_all_caps_zero(self):
        r = Case().scope("s1", cap=0).scope("s2", cap=0).delivery("a1", "s1").delivery("a1", "s2").run()
        self.assertEqual((funded(r), r.unallocated), ({}, 100))

    def test_e04_no_eligible_scope(self):
        r = Case().scope("s1", eligible=False).delivery("a1", "s1").run()
        self.assertEqual((r.pairs, r.unallocated, "no_eligible_scope" in r.flags), ([], 100, True))

    def test_e05_eligible_scope_without_deliveries(self):
        r = Case().scope("s1").scope("s2").delivery("a1", "s1", spend=60).run()
        self.assertEqual(funded(r), {("a1", "s1"): 100})

    def test_e06_zero_budget(self):
        row, bad = two_ads(budget=0).row_and_failures()
        self.assertEqual((row["allocations_json"], row["unallocated_budget_usd"], bad), ("[]", "0", []))

    def test_e07_fill_across_several_scopes_in_rank_order(self):
        c = Case(budget=100).scope("s1", cap=30).scope("s2", cap=50)
        c.delivery("a1", "s1", outcomes=30).delivery("a1", "s2", outcomes=10)
        r = c.run()
        self.assertEqual(([(a.scope_id, a.amount) for a in r.allocations], r.unallocated),
                         ([("s1", 30), ("s2", 50)], 20))

    def test_e08_same_ad_in_two_scopes_is_two_pairs(self):
        c = Case().scope("s1").scope("s2").delivery("a1", "s1").delivery("a1", "s2")
        self.assertEqual(len(c.run().pairs), 2)

    def test_e09_several_deliveries_are_pooled(self):
        c = Case().scope("s1").delivery("a1", "s1", spend="30.5", outcomes=3, num=1, den=10)
        c.delivery("a1", "s1", spend="29.5", outcomes=7, num=2, den=40)
        p = c.run().pairs[0]
        self.assertEqual((p.value, p.secondary), (6, 6))

    def test_e10_one_pending_delivery_makes_pair_pending(self):
        c = Case().scope("s1").delivery("a1", "s1").delivery("a1", "s1", outcomes="pending")
        r = c.run()
        self.assertEqual((r.pairs[0].status, funded(r)), ("pending", {}))

    def test_e11_pending_outcome_is_not_funded(self):
        row, bad = Case().scope("s1").delivery("a1", "s1", outcomes="pending").row_and_failures()
        m = json.loads(row["decision_metrics_json"])[0]
        self.assertEqual((m["primary"]["value"], m["primary"]["status"], m["qualifying_outcomes"], bad),
                         (None, "pending", None, []))

    def test_e12_confirmed_report_replaces_pending(self):
        c = Case().scope("s1").delivery("a1", "s1", outcomes="pending")
        c.outcome(c.deliveries[0], 20, "2026-05-10")
        self.assertEqual(c.run().pairs[0].value, 3)

    def test_e13_reports_after_cutoff_never_reach_the_bundle(self):
        ds = Dataset()
        for case_id in ("case_01", "case_164", "case_62", "case_59"):
            b = ds.bundle(case_id)
            dates = [r.reported_on for d in b.deliveries + b.peer_deliveries for r in d.outcomes + d.secondaries]
            dates += [x.reported_on for x in b.limits] + [s["reported_on"] for s in b.segments]
            self.assertTrue(all(x <= b.request.as_of for x in dates), case_id)
        self.assertNotIn("outcome-report_1882", ds.bundle("case_164").source_ids())

    def test_e14_latest_snapshot_is_default_and_reading_can_override(self):
        c = Case().scope("s1").delivery("a1", "s1", outcomes=23)
        c.outcome(c.deliveries[0], 27, "2026-05-09", definition="Operational dashboard export")
        signed = c.deliveries[0].outcomes[0].report_id
        self.assertEqual(c.run().pairs[0].outcomes, 27)
        reading = {"snapshots": [{"delivery_id": c.deliveries[0].delivery_id, "kind": "outcome",
                                  "use_report_id": signed, **why(signed)}]}
        self.assertEqual(c.run(reading).pairs[0].outcomes, 23)

    def test_e15_same_day_snapshots_break_by_report_id(self):
        c = Case().scope("s1").delivery("a1", "s1", outcomes=10)
        c.outcome(c.deliveries[0], 12, "2026-05-05")
        self.assertEqual(c.run().pairs[0].outcomes, 12)

    def test_e16_no_success_report_is_unavailable(self):
        r = Case().scope("s1").delivery("a1", "s1", outcomes=None).run()
        self.assertEqual((r.pairs[0].status, funded(r)), ("unavailable", {}))

    def test_e17_zero_outcomes(self):
        r = Case().scope("s1").delivery("a1", "s1", outcomes=0).run()
        self.assertEqual((r.pairs[0].value, r.pairs[0].status, r.pairs[0].outcomes), (None, "unavailable", 0))
        r = Case(objective="max_confirmed_outcomes").scope("s1").delivery("a1", "s1", outcomes=0).run()
        self.assertEqual((r.pairs[0].value, r.pairs[0].status), (0, "confirmed"))

    def test_e18_zero_secondary_denominator(self):
        p = Case().scope("s1").delivery("a1", "s1", num=0, den=0).run().pairs[0]
        self.assertEqual((p.secondary, p.secondary_status, p.meets_limit), (None, "unavailable", None))

    def test_e19_pending_secondary(self):
        r = Case().scope("s1").delivery("a1", "s1", num="pending").run()
        self.assertEqual((r.pairs[0].secondary_status, r.pairs[0].meets_limit, funded(r)), ("pending", None, {}))

    def test_e20_missing_secondary(self):
        r = Case().scope("s1").delivery("a1", "s1", num=None).run()
        self.assertEqual((r.pairs[0].secondary_status, funded(r)), ("unavailable", {}))

    def test_e21_latest_secondary_snapshot(self):
        c = Case().scope("s1").delivery("a1", "s1", num=9, den=50)
        c.secondary(c.deliveries[0], 1, 50, "2026-05-08")
        self.assertEqual(c.run().pairs[0].secondary, 2)

    def test_e22_other_metric_ignored_unless_rule_adds_it(self):
        c = Case().scope("s1").delivery("a1", "s1")
        c.secondary(c.deliveries[0], 92, 100, name="link_share")
        self.assertEqual(funded(c.run()), {("a1", "s1"): 100})
        rule = {"rules": [{"type": "extra_secondary_limit", **why(),
                           "params": {"metric": "link_share", "operator": ">=", "limit_pct": 94}}]}
        self.assertEqual(funded(c.run(rule)), {})

    def test_e23_exactly_at_limit_passes(self):
        p = Case(limit="8").scope("s1").delivery("a1", "s1", num=82, den=1025).run().pairs[0]
        self.assertIs(p.meets_limit, True)

    def test_e24_rounds_to_limit_but_fails(self):
        row, _ = Case(limit="8").scope("s1").delivery("a1", "s1", num=2001, den=25000).row_and_failures()
        secondary = json.loads(row["decision_metrics_json"])[0]["secondary"]
        self.assertEqual((secondary["value"], secondary["meets_limit"]), (8, False))

    def test_e25_greater_or_equal_operator(self):
        c = Case(operator=">=", limit="94").scope("s1").delivery("a1", "s1", num=93, den=100)
        c.delivery("a2", "s1", num=94, den=100, outcomes=5)
        self.assertEqual(funded(c.run()), {("a2", "s1"): 100})

    def test_e26_halves_round_to_even(self):
        self.assertEqual([writer.num(Fraction(41, 8)), writer.num(Fraction(75, 8))], [5.12, 9.38])

    def test_e27_fractional_spend_is_exact(self):
        p = Case().scope("s1").delivery("a1", "s1", spend="111.83", outcomes=23).run().pairs[0]
        self.assertEqual(p.value, Fraction(11183, 2300))

    def test_e28_fractional_ceiling_floors_to_whole_dollars(self):
        r = Case(budget="99.5").scope("s1", cap="50.75").delivery("a1", "s1").run()
        self.assertEqual((funded(r), r.unallocated), ({("a1", "s1"): 50}, Fraction("49.5")))

    def test_e29_negative_net_value_is_not_funded(self):
        r = Case(objective="net_value", value=1).scope("s1").delivery("a1", "s1", spend=60, outcomes=10).run()
        self.assertEqual((r.pairs[0].value, funded(r), r.unallocated), (-50, {}, 100))

    def test_e30_net_value_without_value_needs_reading(self):
        c = Case(objective="net_value").scope("s1").delivery("a1", "s1")
        r = c.run()
        self.assertEqual((r.pairs[0].status, funded(r)), ("unavailable", {}))
        self.assertTrue(any(f.startswith("needs_value_per_outcome") for f in r.flags))
        with_value = c.run({"value_per_outcome": {"usd": "9.20", **why()}})
        self.assertEqual(with_value.pairs[0].value, 32)

    def test_e31_incentive_is_subtracted(self):
        c = Case(objective="net_value", value=10, incentive="0.55").scope("s1").delivery("a1", "s1")
        self.assertEqual(c.run().pairs[0].value, Fraction("34.5"))

    def test_e32_latest_active_limit_wins_over_lower_older_one(self):
        c = Case().scope("s1").delivery("a1", "s1")
        c.limit("s1", "a1", 40, "2026-05-01", "2026-05-01").limit("s1", "a1", 90, "2026-05-03", "2026-05-03")
        self.assertEqual(funded(c.run()), {("a1", "s1"): 90})

    def test_e33_same_day_limits_break_by_limit_id(self):
        c = Case().scope("s1").delivery("a1", "s1").limit("s1", "a1", 40).limit("s1", "a1", 70)
        self.assertEqual(funded(c.run()), {("a1", "s1"): 70})

    def test_e34_limit_known_but_not_yet_effective_is_ignored_and_rejected(self):
        c = Case().scope("s1").delivery("a1", "s1").limit("s1", "a1", 0, "2026-05-06", "2026-05-06")
        c.limit("s1", "a1", 90, "2026-05-11", "2026-05-09")
        self.assertEqual(funded(c.run()), {})
        future = c.limits[-1].limit_id
        _, bad = c.row_and_failures({"limits": [{"scope_id": "s1", "ad_id": "a1", "use_limit_id": future,
                                                 **why(future)}]})
        self.assertTrue(any("after the cutoff" in f.message for f in bad))

    def test_e35_limit_reported_after_cutoff_is_not_loaded(self):
        b = Dataset().bundle("case_59")
        self.assertNotIn("ad-limit_738", {x.limit_id for x in b.limits})

    def test_e36_zero_limit_or_zero_capacity(self):
        c = two_ads().limit("s1", "a1", 0)
        self.assertEqual(funded(c.run()), {("a2", "s1"): 100})
        c = two_ads().limit("s1", "a1", 90, capacity=0)
        self.assertEqual(funded(c.run()), {("a2", "s1"): 100})

    def test_e37_capacity_only_limit_is_flagged_not_converted(self):
        r = Case().scope("s1").delivery("a1", "s1").limit("s1", "a1", None, capacity=12).run()
        self.assertEqual(funded(r), {("a1", "s1"): 100})
        self.assertTrue(any(f.startswith("capacity_only_limit") for f in r.flags))

    def test_e38_dollar_cap_applies_when_both_given(self):
        c = Case().scope("s1").delivery("a1", "s1").limit("s1", "a1", 55, capacity=12)
        self.assertEqual(funded(c.run()), {("a1", "s1"): 55})

    def test_e39_limit_for_ad_without_delivery(self):
        c = Case().scope("s1").delivery("a1", "s1").ad("a9").limit("s1", "a9", 500)
        self.assertEqual(funded(c.run()), {("a1", "s1"): 100})

    def _blocks(self, budget, price):
        c = two_ads(budget=budget).limit("s1", "a1", price)
        return c, {"limits": [{"scope_id": "s1", "ad_id": "a1", "indivisible": True, **why()}]}

    def test_e40_indivisible_block_is_all_or_nothing(self):
        c, reading = self._blocks(100, 80)
        r = c.run(reading)
        self.assertEqual(funded(r), {("a1", "s1"): 80, ("a2", "s1"): 20})

    def test_e41_budget_below_block_skips_it(self):
        c, reading = self._blocks(70, 80)
        self.assertEqual(funded(c.run(reading)), {("a2", "s1"): 70})

    def test_e42_tie_uses_secondary_then_is_flagged(self):
        c = Case().scope("s1").delivery("a1", "s1", num=3, den=100).delivery("a2", "s1", num=2, den=100)
        r = c.run()
        self.assertEqual((funded(r), "tie_in_ranking" in r.flags), ({("a2", "s1"): 100}, True))
        excluded = c.run({"rules": [{"type": "exclude_ad", "params": {"ad_id": "a2"}, **why()}]})
        self.assertEqual(funded(excluded), {("a1", "s1"): 100})

    def test_e43_no_passing_pair(self):
        r = Case().scope("s1").delivery("a1", "s1", num=40, den=50).run()
        self.assertEqual((funded(r), r.unallocated), ({}, 100))

    def test_e44_peer_ad_in_client_scope_is_excluded(self):
        c = Case().scope("s1").delivery("a1", "s1").ad("p1", source="peer")
        c.delivery("p1", "s1", outcomes=99)
        r = c.run()
        self.assertEqual([p.ad_id for p in r.pairs], ["a1"])
        self.assertTrue(any(f.startswith("non_client_ad") for f in r.flags))

    def test_e45_peer_allocation_fails_the_check(self):
        c = Case().scope("s1").delivery("a1", "s1").ad("p1", source="peer")
        bundle = c.bundle()
        result = engine.run(bundle)
        row = writer.build_row(bundle, result)
        row["allocations_json"] = '[{"ad_variant_id":"p1","scope":{"scope_id":"s1"},"allocation_usd":100}]'
        self.assertIn("eligibility", {f.check for f in checks.check_row(row, bundle, result)})

    def test_e46_other_campaign_ad_is_excluded(self):
        c = Case().scope("s1").ad("o1", campaign="campaign_y").delivery("o1", "s1")
        self.assertEqual(c.run().pairs, [])

    def test_e47_ineligible_scope_is_not_listed_or_funded(self):
        c = Case().scope("s1").scope("s2", eligible=False).delivery("a1", "s1").delivery("a2", "s2", outcomes=99)
        r = c.run()
        self.assertEqual([p.scope_id for p in r.pairs], ["s1"])

    def test_e48_delivery_after_cutoff_is_not_loaded(self):
        ds = Dataset()
        for case_id in list(ds.requests)[:80]:
            b = ds.bundle(case_id)
            self.assertTrue(all(d.date <= b.request.as_of for d in b.deliveries + b.peer_deliveries))

    def test_e49_ab_arm_with_several_deliveries_is_pooled(self):
        c = Case().scope("s1").delivery("a1", "s1", outcomes=10).delivery("a2", "s1", spend=30, outcomes=5)
        c.delivery("a2", "s1", spend=30, outcomes=7).ab("ab-test_1", "arm_1", 0).ab("ab-test_1", "arm_2", 1)
        arm = c.ab("ab-test_1", "arm_2", 2).run().analyzed[0]["arms"][1]
        self.assertEqual((arm["spend"], arm["outcomes"]), (60, 12))

    def test_e50_comparison_in_ineligible_scope_only_on_request(self):
        c = Case().scope("s1").scope("s2", eligible=False).delivery("a1", "s1")
        c.delivery("a1", "s2").delivery("a2", "s2").ab("ab-test_1", "arm_1", 1).ab("ab-test_1", "arm_2", 2)
        self.assertEqual(c.run().analyzed, [])
        self.assertEqual(len(c.run({"comparisons": {"analyzed": ["ab-test_1"]}}).analyzed), 1)

    def test_e51_one_armed_comparison_is_reported_as_is(self):
        c = Case().scope("s1").delivery("a1", "s1").ab("ab-test_1", "arm_1", 0)
        self.assertEqual(len(c.run().analyzed[0]["arms"]), 1)

    def test_e52_zero_playback_segment(self):
        c = Case().scope("s1").delivery("a1", "s1")
        bundle = c.bundle()
        bundle.segments.append({"segment_report_id": "video-segment_1", "delivery_id": "delivery_1",
                                "segment_start_ms": 0, "segment_end_ms": 3000, "playbacks_at_start": 0, "playbacks_at_end": 0, "cta_clicks": 0})
        result = engine.run(bundle)
        self.assertEqual([f for f in checks.check_row(writer.build_row(bundle, result), bundle, result)
                          if f.hard], [])

    def test_e53_ad_without_media_and_e54_carousel(self):
        units = media.media_units(Path(__file__).resolve().parents[2] / "dataset")
        self.assertTrue(all(u["files"] for u in units))
        self.assertEqual(sorted(len(u["files"]) for u in units if u["kind"] == "carousel"), [3, 3, 8])

    def test_e55_missing_media_file_is_skipped(self):
        import shutil
        import sqlite3
        source = Path(__file__).resolve().parents[2] / "dataset"
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            for name in ("delivery_report.sqlite", "video_segment_metrics.sqlite"):
                shutil.copy(source / name, root / name)
            db = sqlite3.connect(root / "ads.sqlite")
            db.execute("create table ads (ad_id text, media_path text)")
            db.execute("insert into ads values ('a1', 'media/none.jpg')")
            db.commit()
            db.close()
            self.assertEqual(media.media_units(root), [])

    def test_e56_missing_copy_and_cta(self):
        c = Case().scope("s1").ad("a1", copy=None, cta=None).delivery("a1", "s1")
        self.assertEqual(c.row_and_failures()[1], [])

    def test_e57_odd_characters_survive_the_csv(self):
        c = Case().scope("s1").delivery("a1", "s1")
        bundle = c.bundle()
        result = engine.run(bundle)
        text = "“quoted” – తెలుగు‌ हिन्दी 🤩, line one\nline two"
        row = writer.build_row(bundle, result, prose={"rationale": text, "creative": [
            {"ad_variant_id": "a1", "element": "copy", "proposed_change": text + " "}]})
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / "out.csv"
            writer.write_csv(path, [row])
            self.assertEqual(checks.check_file(path, ["case_x"]), [])
            with open(path, encoding="utf-8", newline="") as handle:
                back = next(csv.DictReader(handle))
        self.assertNotIn("\n", back["creative_recommendations_json"])
        self.assertEqual(json.loads(back["creative_recommendations_json"])[0]["proposed_change"], text + " ")

    def test_e58_missing_brief(self):
        c = Case().scope("s1").delivery("a1", "s1")
        bundle = c.bundle()
        bundle.brief = None
        result = engine.run(bundle)
        self.assertEqual([f for f in checks.check_row(writer.build_row(bundle, result), bundle, result)
                          if f.hard], [])

    def test_e59_deadline_before_cutoff_does_not_block(self):
        c = Case().scope("s1").delivery("a1", "s1")
        c.request = type(c.request)(**{**c.request.__dict__, "decision_deadline": "2026-01-01"})
        self.assertEqual(funded(c.run()), {("a1", "s1"): 100})

    def test_e60_allocations_listed_in_fill_order(self):
        c = Case(budget=100).scope("s1", cap=50).scope("s2", cap=50)
        c.delivery("a2", "s1", outcomes=30).delivery("a1", "s2", outcomes=10)
        row, _ = c.row_and_failures()
        self.assertEqual([a["ad_variant_id"] for a in json.loads(row["allocations_json"])], ["a2", "a1"])

    def test_e61_unknown_ad_in_delivery_does_not_crash(self):
        c = Case().scope("s1").delivery("a1", "s1").delivery("zz", "s1")
        del c.ads["zz"]
        r = c.run()
        self.assertEqual([p.ad_id for p in r.pairs], ["a1"])

    def test_e62_zero_spend_delivery(self):
        r = Case(objective="net_value", value=5).scope("s1").delivery("a1", "s1", spend=0).run()
        self.assertEqual(funded(r), {("a1", "s1"): 100})

    def test_e63_projection_floors_and_uses_block_price(self):
        c = Case(objective="max_confirmed_outcomes", budget=160).scope("s1")
        c.delivery("a1", "s1", spend="1453.08", outcomes=108).limit("s1", "a1", 150)
        p = c.run({"projection": why()}).pairs[0]
        self.assertEqual((p.projected, p.status, p.outcomes), (11, "projected", 108))

    def test_e64_reading_citing_unknown_source_is_rejected(self):
        c = Case().scope("s1").delivery("a1", "s1")
        _, bad = c.row_and_failures({"rules": [{"type": "max_one_booking", "params": {},
                                                **why("outcome-report_999")}]})
        self.assertTrue(any(f.check == "reading" for f in bad))

    def test_e64b_malformed_reading_is_rejected_not_crashed(self):
        c = Case().scope("s1").delivery("a1", "s1")
        bundle = c.bundle()
        reading = Reading.from_dict({
            "rules": [{"type": "min_confirmed_outcomes", "params": {}, **why()}],
            "value_per_outcome": {"usd": "nine", **why()},
            "comparisons": {"proposed": {"start": "soon", "price_per_arm": "x"}}})
        self.assertEqual(len(reading_module.validate(reading, bundle)), 4)

    def test_e66_timestamp_without_a_window_is_flagged(self):
        c = Case().scope("s1").delivery("a1", "s1")
        bundle = c.bundle()
        result = engine.run(bundle)
        row = writer.build_row(bundle, result, prose={"creative": [
            {"ad_variant_id": "a1", "element": "opening", "proposed_change": "cut", "reference": "00:09"}]})
        failures = checks.check_row(row, bundle, result, media_text="scene 00:00.0 00:03.0")
        self.assertEqual([(f.check, f.hard) for f in failures], [("prose", False)])

    def test_e63b_projection_with_a_dollarless_limit_uses_budget(self):
        c = Case(objective="max_confirmed_outcomes").scope("s1").delivery("a1", "s1", spend=50, outcomes=10)
        c.limit("s1", "a1", None, capacity=5)
        self.assertEqual(c.run({"projection": why()}).pairs[0].projected, 20)

    def test_e65_test_that_cannot_reach_sample_misses_deadline(self):
        design = {"start": "2026-05-11", "required_per_arm": 40, "available_per_arm": 34, "assigned_per_day": 18,
                  "review_days": 2, "result_needed_by": "2026-05-30", "price_per_arm": 22, "n_arms": 2}
        out = engine.price_test(design, Fraction(30))
        self.assertEqual((out["fits_deadline"], out["fits_budget"]), (False, False))


if __name__ == "__main__":
    unittest.main()
