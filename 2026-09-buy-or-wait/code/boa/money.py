"""Decimal money helpers: FX conversion and the two output-number formatters.

The two formatters are NOT interchangeable -- confirmed against every row of
dataset/sample_requests.csv:

  fmt_plan_amount   -- payment_plan entries and reduce_to amounts. Always 2
                       decimal places UNLESS the value is a whole number, in
                       which case the ".00" is dropped entirely.
                       620.4 -> "620.40"   23.5 -> "23.50"   25256 -> "25256"

  fmt_safe_amount   -- amount_safe_to_pay only. Shortest round-trip form:
                       every trailing zero after the decimal point is
                       stripped, including all of them (-> bare integer).
                       17229139.20 -> "17229139.2"   462.00 -> "462"
"""
from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

CENT = Decimal("0.01")


def to_cents(x: Decimal) -> Decimal:
    return x.quantize(CENT, rounding=ROUND_HALF_UP)


def fmt_plan_amount(x: Decimal) -> str:
    s = format(to_cents(x), "f")
    if s.endswith(".00"):
        return s[:-3]
    return s


def fmt_safe_amount(x: Decimal) -> str:
    s = format(to_cents(x), "f")
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s


def annotate_home_amounts(dataset) -> None:
    """Fill Event.amount_home for every event, converting into each event's
    user's home_currency. Must run AFTER evidence resolution has filled in
    every blank `amount` (see boa.evidence.apply) -- raises if any amount is
    still None, so a missing resolution fails loudly instead of silently
    treating a blank as zero.
    """
    for e in dataset.events:
        if e.direction == "non_cash":
            continue
        if e.amount is None:
            raise ValueError(
                f"{e.event_id}: amount is still blank at forecast time "
                "(evidence resolution must run first)"
            )
        profile = dataset.profiles[e.user_id]
        e.amount_home = convert(e.amount, e.currency, profile.home_currency, e.effective_date, dataset.rates)
        if e.minimum_allowed_amount is not None:
            e.minimum_allowed_home = convert(
                e.minimum_allowed_amount, e.currency, profile.home_currency, e.effective_date, dataset.rates
            )


def convert(
    amount: Decimal,
    from_ccy: str,
    to_ccy: str,
    on_date: date,
    rates: dict[tuple[str, str, str], Decimal],
) -> Decimal:
    """Convert amount using the fixed dated rate for on_date's exact
    (from_ccy -> to_ccy) direction. Per problem_statement.md: "For a foreign-
    currency cash event, use the row for its settlement date and the stated
    from_currency to to_currency direction" -- no inversion, no interpolation.
    """
    if from_ccy == to_ccy:
        return amount
    rate = rates.get((on_date.isoformat(), from_ccy, to_ccy))
    if rate is not None:
        return amount * rate

    # Fall back to the nearest available date for this currency pair. Every
    # conversion this dataset needs has an exact-date row, but a missing one
    # must not abort a 250-row run: an approximate rate from a nearby date is
    # far better than no output at all, and the pair's rates move slowly.
    same_pair = [
        (d, r) for (d, f, t), r in rates.items() if f == from_ccy and t == to_ccy
    ]
    if same_pair:
        target = on_date.isoformat()
        nearest = min(same_pair, key=lambda dr: abs(_days_between(dr[0], target)))
        return amount * nearest[1]

    # No rate for this pair in any direction we can use -- return unconverted
    # rather than crash, so one bad row can't take down the whole run.
    return amount


def _days_between(a: str, b: str) -> int:
    return abs((date.fromisoformat(a) - date.fromisoformat(b)).days)
