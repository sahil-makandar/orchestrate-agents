"""Candidate generation + ranking -> final Decision.

Eligibility (problem_statement.md, "Choosing Between Safe Plans"):
  full_payment / partial_payment / installments -- eligible only when the
    method is in payment_methods_user_will_consider (plus their own extra
    conditions: partial_payment needs allows_partial_payment and
    0 < amount_safe_to_pay < requested_amount with earliest_date_for_full_
    payment on/before desired_completion_date; installments must match a
    supplied, deadline-compliant, max_installment_months-compliant option).
  wait -- eligible when full_payment is accepted and a full payment is
    forecast safe on some date within the 90-day horizon (independent of the
    deadline: it is ranked, not filtered, on deadline compliance).
  not_recommended -- the fallback when nothing above is eligible.

Ranking key (ascending sort, first wins), exactly the six tie-breakers in
order: completes_by_deadline, no_spending_changes, total_paid, start_date,
fewer_payments, lowest payment_option_id.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Optional

from .capacity import amount_safe_to_pay, earliest_date_for_full_payment
from .money import to_cents
from .changes import ChangeOption, eligible_changes, find_minimal_changes
from .forecast import ForecastResult, build_forecast
from .loading import Dataset, Profile, Request
from .options import eligible_installment_plans, full_payment_option


@dataclass
class Candidate:
    status: str
    method: str
    payments: list  # list[tuple[date, Decimal]]
    total_paid: Decimal
    changes: list  # list[ChangeOption]
    option_num: int
    n_payments: int
    start_date: date
    meets_deadline: bool

    def sort_key(self):
        return (
            0 if self.meets_deadline else 1,
            0 if not self.changes else 1,
            self.total_paid,
            self.start_date,
            self.n_payments,
            self.option_num,
        )


@dataclass
class Decision:
    request_id: str
    amount_safe_to_pay: Decimal
    affordability_status: str
    recommended_payment_method: str
    payments: list  # list[tuple[date, Decimal]]
    earliest_date_for_full_payment: Optional[date]
    changes: list  # list[ChangeOption]
    forecast: ForecastResult
    winning_candidate: Optional[Candidate] = None


_NO_OPTION = 10**9


def decide(request: Request, profile: Profile, dataset: Dataset, policy: dict) -> Decision:
    forecast = build_forecast(profile.user_id, request.request_date, dataset, policy)
    min_bal = profile.minimum_balance_to_keep
    reserve_days = policy.get("variable_spend", {}).get("reserve_days", 0)
    safe = amount_safe_to_pay(forecast, min_bal, request.requested_amount, reserve_days=reserve_days)
    earliest = earliest_date_for_full_payment(forecast, min_bal, request.requested_amount, reserve_days=reserve_days)
    methods = profile.payment_methods_user_will_consider
    fp_opt = full_payment_option(request.request_id, dataset)
    fp_opt_num = fp_opt.option_num if fp_opt else 0

    candidates: list[Candidate] = []

    if "full_payment" in methods and safe >= request.requested_amount:
        candidates.append(
            Candidate(
                status="affordable_now",
                method="full_payment",
                payments=[(request.request_date, request.requested_amount)],
                total_paid=request.requested_amount,
                changes=[],
                option_num=fp_opt_num,
                n_payments=1,
                start_date=request.request_date,
                meets_deadline=True,
            )
        )

    for plan in eligible_installment_plans(
        request.request_id, dataset, profile, request.desired_completion_date
    ):
        candidates.append(
            Candidate(
                status="affordable_with_plan",
                method="installments",
                payments=plan.payments,
                total_paid=plan.total_paid,
                changes=[],
                option_num=plan.option.option_num,
                n_payments=len(plan.payments),
                start_date=plan.payments[0][0],
                meets_deadline=True,
            )
        )

    if (
        "partial_payment" in methods
        and request.allows_partial_payment
        and 0 < safe < request.requested_amount
        and earliest is not None
        and earliest <= request.desired_completion_date
    ):
        # Derive the second payment from the ALREADY-ROUNDED first one, so the
        # two printed amounts always sum to requested_amount exactly. Splitting
        # the raw values and rounding each independently can drift by a cent
        # when requested_amount carries more than 2 decimals -- which the
        # output contract rejects ("the two payments must add up").
        first_payment = to_cents(safe)
        second_payment = to_cents(request.requested_amount) - first_payment
        candidates.append(
            Candidate(
                status="affordable_with_plan",
                method="partial_payment",
                payments=[(request.request_date, first_payment), (earliest, second_payment)],
                total_paid=request.requested_amount,
                changes=[],
                option_num=_NO_OPTION,
                n_payments=2,
                start_date=request.request_date,
                meets_deadline=True,
            )
        )

    if "full_payment" in methods and earliest is not None and earliest > request.request_date:
        candidates.append(
            Candidate(
                status="affordable_later",
                method="wait",
                payments=[(earliest, request.requested_amount)],
                total_paid=request.requested_amount,
                changes=[],
                option_num=_NO_OPTION,
                n_payments=1,
                start_date=earliest,
                meets_deadline=(earliest <= request.desired_completion_date),
            )
        )

    if "full_payment" in methods and safe < request.requested_amount:
        elig = eligible_changes(forecast, profile)
        if elig:

            def sufficient(overrides, _req=request, _uid=profile.user_id, _min=min_bal, _res=reserve_days):
                fc = build_forecast(_uid, _req.request_date, dataset, policy, overrides=overrides)
                reserve = fc.variable_daily_rate * _res
                return fc.suffix_min[0] - reserve - _req.requested_amount >= _min

            best_changes = find_minimal_changes(
                elig, sufficient, policy["spending_changes"]["max_changes"]
            )
            if best_changes:
                candidates.append(
                    Candidate(
                        status="affordable_with_plan",
                        method="full_payment",
                        payments=[(request.request_date, request.requested_amount)],
                        total_paid=request.requested_amount,
                        changes=best_changes,
                        option_num=fp_opt_num,
                        n_payments=1,
                        start_date=request.request_date,
                        meets_deadline=True,
                    )
                )

    if not candidates:
        return Decision(
            request_id=request.request_id,
            amount_safe_to_pay=safe,
            affordability_status="not_affordable",
            recommended_payment_method="not_recommended",
            payments=[],
            earliest_date_for_full_payment=earliest,
            changes=[],
            forecast=forecast,
        )

    candidates.sort(key=Candidate.sort_key)
    winner = candidates[0]
    return Decision(
        request_id=request.request_id,
        amount_safe_to_pay=safe,
        affordability_status=winner.status,
        recommended_payment_method=winner.method,
        payments=winner.payments,
        earliest_date_for_full_payment=earliest,
        changes=winner.changes,
        forecast=forecast,
        winning_candidate=winner,
    )
