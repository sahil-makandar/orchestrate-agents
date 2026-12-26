"""Builds small synthetic bundles so each edge case can be tested in isolation."""
from __future__ import annotations

import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import checks, engine, writer  # noqa: E402
from agent.data import Ad, Bundle, Delivery, Limit, Report, Request, Scope  # noqa: E402
from agent.reading import Reading  # noqa: E402

AS_OF = "2026-05-10"


class Case:
    """Fluent builder: Case().scope("s1", cap=100).ad("a1").delivery("a1", "s1", spend=60, outcomes=10)."""

    def __init__(self, budget=100, objective="cost_per_outcome", operator="<=", limit="10", value=None,
                 incentive=None, question="Pick the ad.", as_of=AS_OF):
        self.request = Request("case_x", "campaign_x", question, as_of, as_of, Fraction(str(budget)), objective,
                               "order", None if value is None else Fraction(str(value)),
                               None if incentive is None else Fraction(str(incentive)), "return_rate", operator,
                               Fraction(str(limit)))
        self.scopes, self.deliveries, self.ads, self.limits, self.ab_rows = {}, [], {}, [], []
        self.peer_scopes, self.peer_deliveries = {}, []
        self._n = 0

    def _id(self, prefix):
        self._n += 1
        return f"{prefix}_{self._n}"

    def scope(self, scope_id, cap=1000, eligible=True):
        self.scopes[scope_id] = Scope(scope_id, "case_x", "R", "US", "aud", "P", "feed", None, None, None, None,
                                      eligible, None if cap is None else Fraction(str(cap)))
        return self

    def ad(self, ad_id, source="campaign", campaign="campaign_x", copy="copy", cta="Buy", media=""):
        self.ads[ad_id] = Ad(ad_id, campaign, copy, cta, media, source, "Brand")
        return self

    def delivery(self, ad_id, scope_id, spend=60, outcomes=10, num=1, den=50, date="2026-05-01",
                 reported="2026-05-05"):
        """outcomes: int, "pending", or None (no report). num: int, "pending", or None (no report)."""
        delivery_id = self._id("delivery")
        d = Delivery(delivery_id, scope_id, ad_id, date, Fraction(str(spend)), 1000, 10)
        self.deliveries.append(d)
        if outcomes is not None:
            self.outcome(d, outcomes, reported)
        if num is not None:
            self.secondary(d, num, den, reported)
        if ad_id not in self.ads:
            self.ad(ad_id)
        return self

    def outcome(self, delivery, count, reported="2026-05-05", definition=None, name="order"):
        pending = count == "pending"
        delivery.outcomes.append(Report(self._id("outcome-report"), delivery.delivery_id, name, reported,
                                        "2026-05-20" if pending else None, count=None if pending else count,
                                        definition=definition))
        delivery.outcomes.sort(key=lambda r: (r.reported_on, int(r.report_id.split("_")[1])))

    def secondary(self, delivery, num, den=50, reported="2026-05-05", name="return_rate"):
        pending = num == "pending"
        delivery.secondaries.append(Report(self._id("secondary-report"), delivery.delivery_id, name, reported,
                                           "2026-05-20" if pending else None,
                                           numerator=None if pending else num, denominator=den, window_days=3))

    def limit(self, scope_id, ad_id, dollars, effective="2026-05-02", reported="2026-05-02", capacity=None):
        self.limits.append(Limit(self._id("ad-limit"), scope_id, ad_id,
                                 None if dollars is None else Fraction(str(dollars)), capacity, effective,
                                 reported, "reason", active=effective <= self.request.as_of))
        return self

    def ab(self, comparison, arm, delivery_index):
        self.ab_rows.append({"comparison_id": comparison, "arm_id": arm, "reported_on": "2026-05-05",
                             "delivery_id": self.deliveries[delivery_index].delivery_id,
                             "changed_element": "x", "held_fixed": "y"})
        return self

    def peer(self, ad_id, audience="aud", region="R", date="2026-05-01", event="order", window=3):
        """A peer delivery. The defaults match the client's scopes, goal, window and dates."""
        self.ad(ad_id, source="peer")
        scope_id = f"peer_{ad_id}"
        self.peer_scopes[scope_id] = Scope(scope_id, None, region, "US", audience, "P", "feed", None, None, None, None,
                                           None, None)
        delivery = Delivery(self._id("delivery"), scope_id, ad_id, date, Fraction(100), 1000, 10)
        self.outcome(delivery, 40, name=event)
        if window:
            self.secondary(delivery, 2, 50)
            delivery.secondaries[-1].window_days = window
        self.peer_deliveries.append(delivery)
        return self

    def bundle(self):
        self.deliveries.sort(key=lambda d: (d.date, int(d.delivery_id.split("_")[1])))
        return Bundle(self.request, "brief", self.scopes, self.deliveries, self.ads, self.limits, self.ab_rows, [],
                      peer_scopes=self.peer_scopes, peer_deliveries=self.peer_deliveries)

    def run(self, reading=None):
        return engine.run(self.bundle(), Reading.from_dict(reading))

    def row_and_failures(self, reading=None):
        bundle, parsed = self.bundle(), Reading.from_dict(reading)
        result = engine.run(bundle, parsed)
        row = writer.build_row(bundle, result, parsed)
        return row, [f for f in checks.check_row(row, bundle, result, parsed) if f.hard]


def funded(result):
    return {(a.ad_id, a.scope_id): a.amount for a in result.allocations}


def why(source_id="case_x", reason="because"):
    return {"source_id": source_id, "reason": reason}
