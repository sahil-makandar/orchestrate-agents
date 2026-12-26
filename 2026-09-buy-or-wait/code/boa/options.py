"""request_payment_options.csv filtering and materialization into dated
payment schedules."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from decimal import Decimal
from typing import Optional

from .loading import Dataset, PaymentOption, Profile


@dataclass
class MaterializedPlan:
    option: PaymentOption
    payments: list  # list[tuple[date, Decimal]], chronological
    completion_date: date
    total_paid: Decimal


def materialize(option: PaymentOption) -> Optional[MaterializedPlan]:
    """Expand an option into concrete dated payments, or None if it cannot be
    scheduled.

    An option with no first_payment_date (or a non-positive payment count)
    can't produce the concrete `payment_plan` the output contract requires,
    and a plan we can't write down is not one we can recommend. Returning
    None drops just that option; raising would take down the whole run over
    one malformed row.
    """
    n = option.number_of_payments
    first = option.first_payment_date
    if first is None or n is None or n < 1:
        return None
    step = option.payment_frequency_days or 0
    payments = [(first + timedelta(days=step * i), option.payment_amount) for i in range(n)]
    return MaterializedPlan(
        option=option,
        payments=payments,
        completion_date=payments[-1][0],
        total_paid=option.total_payable_amount,
    )


def full_payment_option(request_id: str, dataset: Dataset) -> Optional[PaymentOption]:
    for o in dataset.options.get(request_id, []):
        if o.payment_method == "full_payment":
            return o
    return None


def eligible_installment_plans(
    request_id: str,
    dataset: Dataset,
    profile: Profile,
    desired_completion_date: date,
) -> list[MaterializedPlan]:
    """Installment options the user could use: accepted method, within
    max_installment_months (compared against the option's number_of_payments
    -- installment cadence is ~monthly in every observed option), and whose
    last scheduled payment lands on or before desired_completion_date.
    """
    if "installments" not in profile.payment_methods_user_will_consider:
        return []
    if profile.max_installment_months is None:
        return []
    out = []
    for o in dataset.options.get(request_id, []):
        if o.payment_method != "installments":
            continue
        if o.number_of_payments > profile.max_installment_months:
            continue
        plan = materialize(o)
        if plan is None:  # unschedulable option -- skip it, don't fail the run
            continue
        if plan.completion_date > desired_completion_date:
            continue
        out.append(plan)
    out.sort(key=lambda p: p.option.option_num)
    return out
