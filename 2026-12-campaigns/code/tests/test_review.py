"""The second pass over row text: what the code check catches, and that only text can change."""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))
from agent import engine, review, textcheck, writer  # noqa: E402
from agent.data import DATASET, Dataset  # noqa: E402
from agent.reading import Reading  # noqa: E402
from evaluation import text_checks  # noqa: E402


class NoCalls:
    def call(self, *_, **__):
        raise AssertionError("a model was called for text the code check accepts")


@unittest.skipUnless((DATASET / "marketing_requests.csv").exists(), "needs the dataset beside code/")
class ReviewTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        dataset = Dataset(DATASET)
        for case_id, request in dataset.requests.items():
            bundle = dataset.bundle(case_id)
            result = engine.run(bundle)
            paid = {(a.ad_id, a.scope_id) for a in result.allocations}
            ads = {p.ad_id for p in result.pairs}
            funded = {ad for ad in ads if all((p.ad_id, p.scope_id) in paid for p in result.pairs if p.ad_id == ad)}
            unfunded = ads - {a.ad_id for a in result.allocations}
            if funded and unfunded:
                break
        cls.bundle, cls.result = bundle, result
        cls.funded, cls.unfunded = sorted(funded)[0], sorted(unfunded)[0]
        cls.row = writer.build_row(bundle, result)
        cls.facts = cls.row["rationale"] + " " + cls.row["decision_metrics_json"]

    def problems(self, text):
        return textcheck.problems(text, self.bundle, self.result, self.facts, numbers=False)

    def test_funding_an_unfunded_ad_is_caught_when_the_next_sentence_starts_with_an_id(self):
        text = f"Fund {self.unfunded} with the whole budget. {self.funded} is not funded because it costs more."
        found = " ".join(self.problems(text))
        self.assertIn(f"{self.unfunded} is described as funded", found)
        self.assertIn(f"{self.funded} is funded but described as excluded", found)

    def test_code_wording_passes(self):
        self.assertEqual(self.problems(self.row["rationale"]), [])

    def test_text_the_code_check_accepts_is_left_alone_without_a_model_call(self):
        row = dict(self.row, rationale=f"Fund {self.funded} as planned.")
        trace = {}
        out = review.review(NoCalls(), self.bundle, self.result, Reading(), row, self.facts, trace)
        self.assertEqual(out, row)
        self.assertEqual(trace["review"]["status"], "passed_code_check")

    def test_a_test_on_funded_ads_is_not_replaced(self):
        row = dict(self.row, comparisons_json=writer.compact([{
            "status": "proposed", "comparison_id": None, "arms": [f"{self.funded} as delivered", "new version"],
            "varied": ["cta"], "held_fixed": ["audience"], "decision_rule": "Keep the cheaper arm."}]))
        self.assertEqual(review.replace_test(NoCalls(), self.bundle, self.result, Reading(), row, self.facts, {}), row)

    def test_a_replaced_text_changes_no_decision_column(self):
        out = review.patch(self.bundle, self.row, {"rationale": "New words."})
        self.assertTrue(out["rationale"].startswith("New words."))
        self.assertEqual({k for k in out if out[k] != self.row[k]}, {"rationale"})

    def test_a_replaced_creative_line_keeps_its_ad_and_source(self):
        item = {"ad_variant_id": self.funded, "element": "headline", "proposed_change": "Old.",
                "source_id": self.funded, "reason": "Old reason."}
        row = dict(self.row, creative_recommendations_json=writer.compact([item]))
        new = json.loads(review.patch(self.bundle, row, {"creative:0": "New."})["creative_recommendations_json"])[0]
        self.assertEqual(new, {"ad_variant_id": self.funded, "element": "headline", "proposed_change": "New.",
                               "source_id": self.funded})


class EvaluatorTextCheckTests(unittest.TestCase):
    """The evaluator's checks on a row's own words, each shown a planted fault."""

    PAID = [{"ad_variant_id": "ad_12", "allocation_usd": 64}]

    def row(self, rationale):
        return {"rationale": rationale, "comparisons_json": "[]", "creative_recommendations_json": "[]"}

    def test_wrong_amount_and_unfunded_ad_named_as_funded(self):
        self.assertTrue(text_checks.funding("Book Boston: spend $60 on ad_12 in Boston.", self.PAID))
        self.assertTrue(text_checks.funding("Fund ad_13 with $64.", self.PAID))
        self.assertFalse(text_checks.funding("Fund ad_12 with $64. $58 on ad_13 is not chosen.", self.PAID))

    def test_excluded_ad_said_to_go_live(self):
        self.assertTrue(text_checks.excluded_live(self.row("ad_199 can go live today."), {"ad_199"}))
        self.assertFalse(text_checks.excluded_live(self.row("ad_199 cannot go live today."), {"ad_199"}))

    def test_pending_called_settled_or_zero(self):
        self.assertTrue(text_checks.pending_as_settled(self.row("ad_5 has zero fulfilled orders."), {"ad_5"}))
        self.assertFalse(text_checks.pending_as_settled(
            self.row("A pending result is never treated as zero."), {"ad_5"}))


if __name__ == "__main__":
    unittest.main()
