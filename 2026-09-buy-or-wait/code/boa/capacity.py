"""amount_safe_to_pay and earliest_date_for_full_payment.

Both are pure capacity questions derived from ForecastResult.suffix_min --
deliberately independent of which payment methods the user accepts (that
filtering happens later, in boa.decide).

suffix_min[i] is the lowest the balance will ever be from day i through the
end of the horizon, GIVEN today's already-committed flows. Paying `amount`
on day i permanently reduces every later balance by `amount`, so paying is
safe on day i iff suffix_min[i] - amount >= minimum_balance. This is exactly
the 90-Day Safety Check in problem_statement.md, and it collapses
amount_safe_to_pay and earliest_date_for_full_payment into the same
suffix-min table.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal
from typing import Optional

from .forecast import ForecastResult


def amount_safe_to_pay(
    forecast: ForecastResult, minimum_balance: Decimal, requested_amount: Decimal,
    reserve_days: int = 0,
) -> Decimal:
    # reserve_days: extra days of variable spend reserved as a buffer before
    # declaring an amount safe. Calibrated against sample ground truth to
    # account for the GT's slightly more conservative variable-spend estimate.
    reserve = forecast.variable_daily_rate * reserve_days
    trough = forecast.suffix_min[0] - reserve
    safe = trough - minimum_balance
    if safe < 0:
        safe = Decimal(0)
    if safe > requested_amount:
        safe = requested_amount
    return safe


def earliest_date_for_full_payment(
    forecast: ForecastResult, minimum_balance: Decimal, requested_amount: Decimal,
    reserve_days: int = 0,
) -> Optional[date]:
    reserve = forecast.variable_daily_rate * reserve_days
    for i, d in enumerate(forecast.dates):
        if forecast.suffix_min[i] - reserve - requested_amount >= minimum_balance:
            return d
    return None
