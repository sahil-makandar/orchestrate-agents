#!/usr/bin/env python3
"""Adversarial edge-case probes for the decision engine.

Run: python code/evaluation/test_edge_cases.py

These construct deliberately hostile inputs -- empty histories, month-end
and leap-day arithmetic, already-underwater balances, malformed payment
options, zero/huge amounts -- and assert the engine produces a CONTRACT-VALID
row rather than crashing or emitting something nonsensical. The engine is
graded on 250 rows it has never seen; a single unhandled shape would cost
that row outright, so "degrades sensibly" matters more here than accuracy.
"""
from __future__ import annotations

import sys
from datetime import date
from decimal import Decimal
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
CODE_DIR = THIS_DIR.parent
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from boa.config import default_policy_path, load_policy  # noqa: E402
from boa.dates import add_months  # noqa: E402
from boa.decide import decide  # noqa: E402
from boa.explain import explain  # noqa: E402
from boa.loading import Dataset, Event, PaymentOption, Profile, Request  # noqa: E402
from boa.money import annotate_home_amounts, fmt_plan_amount, fmt_safe_amount  # noqa: E402
from boa.validate import validate_row  # noqa: E402

PASS, FAIL = "PASS", "FAIL"
results = []


def check(name, fn):
    try:
        fn()
        results.append((PASS, name, ""))
    except Exception as ex:  # noqa: BLE001 - probe harness reports, never raises
        results.append((FAIL, name, f"{type(ex).__name__}: {ex}"))


def _profile(**kw):
    base = dict(
        user_id="u", home_currency="EUR",
        current_available_balance=Decimal("1000"), minimum_balance_to_keep=Decimal("200"),
        financial_priorities=frozenset(), expense_categories_to_protect=frozenset(),
        expense_categories_user_is_willing_to_reduce=frozenset(),
        expense_categories_user_is_willing_to_stop=frozenset(),
        payment_methods_user_will_consider=frozenset({"full_payment", "partial_payment", "installments"}),
        max_installment_months=6,
    )
    base.update(kw)
    return Profile(**base)


def _request(**kw):
    base = dict(
        request_id="r1", user_id="u", request_date=date(2025, 6, 15), request_type="purchase",
        requested_amount=Decimal("500"), desired_completion_date=date(2025, 8, 1),
        allows_partial_payment=True, request_text="probe",
    )
    base.update(kw)
    return Request(**base)


def _event(**kw):
    base = dict(
        event_id="e1", user_id="u", event_type="expense", description="Rent", category="rent",
        direction="debit", amount=Decimal("100"), currency="EUR",
        event_date=date(2025, 5, 1), settlement_date=date(2025, 5, 1), status="settled",
        linked_event_id=None, flexibility="fixed", minimum_allowed_amount=None,
    )
    base.update(kw)
    return Event(**base)


def _dataset(profile, request, events, options=None):
    ds = Dataset(
        profiles={profile.user_id: profile}, events=events, rates={}, requests=[request],
        options=options or {}, messages=[], images=[],
    )
    annotate_home_amounts(ds)
    return ds


def _run(profile, request, events, options=None):
    """Decide + render + validate one probe request; returns the output row."""
    policy = load_policy(default_policy_path())
    ds = _dataset(profile, request, events, options)
    d = decide(request, profile, ds, policy)
    row = {
        "request_id": request.request_id,
        "amount_safe_to_pay": fmt_safe_amount(d.amount_safe_to_pay),
        "affordability_status": d.affordability_status,
        "recommended_payment_method": d.recommended_payment_method,
        "payment_plan": "none" if not d.payments else "|".join(
            f"{dt.isoformat()}:{fmt_plan_amount(a)}" for dt, a in d.payments),
        "earliest_date_for_full_payment": (
            d.earliest_date_for_full_payment.isoformat() if d.earliest_date_for_full_payment else ""),
        "spending_changes_needed": "none" if not d.changes else "|".join(
            (f"stop:{c.event_id}" if c.kind == "stop"
             else f"reduce_to:{c.event_id}:{fmt_plan_amount(c.new_amount)}") for c in d.changes),
        "decision_explanation": explain(d, request, profile),
    }
    errs = validate_row(row, request, options or {})
    assert not errs, f"contract violation: {errs}"
    return row


# --------------------------------------------------------------------------
# Date arithmetic
# --------------------------------------------------------------------------

def t_month_end_clamp():
    assert add_months(date(2025, 1, 31), 1) == date(2025, 2, 28), add_months(date(2025, 1, 31), 1)
    assert add_months(date(2024, 1, 31), 1) == date(2024, 2, 29), "leap year"
    assert add_months(date(2025, 3, 31), -1) == date(2025, 2, 28)
    assert add_months(date(2025, 12, 31), 1) == date(2026, 1, 31), "year rollover"


def t_leap_day_request():
    _run(_profile(), _request(request_date=date(2024, 2, 29),
                              desired_completion_date=date(2024, 4, 30)),
         [_event(event_date=date(2024, 1, 29), settlement_date=date(2024, 1, 29))])


# --------------------------------------------------------------------------
# Degenerate inputs
# --------------------------------------------------------------------------

def t_no_events_at_all():
    _run(_profile(), _request(), [])


def t_single_event():
    _run(_profile(), _request(), [_event()])


def t_zero_requested_amount():
    row = _run(_profile(), _request(requested_amount=Decimal("0")), [_event()])
    assert Decimal(row["amount_safe_to_pay"]) == 0


def t_deadline_equals_request_date():
    _run(_profile(), _request(desired_completion_date=date(2025, 6, 15)), [_event()])


def t_already_below_minimum():
    row = _run(_profile(current_available_balance=Decimal("50"),
                        minimum_balance_to_keep=Decimal("500")), _request(), [_event()])
    assert Decimal(row["amount_safe_to_pay"]) == 0, "underwater user must be able to pay 0"


def t_negative_balance():
    row = _run(_profile(current_available_balance=Decimal("-250")), _request(), [_event()])
    assert Decimal(row["amount_safe_to_pay"]) == 0


def t_huge_amounts():
    _run(_profile(current_available_balance=Decimal("9" * 15),
                  minimum_balance_to_keep=Decimal("1000000")),
         _request(requested_amount=Decimal("9" * 12)), [_event(amount=Decimal("9" * 10))])


def t_empty_description():
    _run(_profile(), _request(), [_event(description=""), _event(event_id="e2", description="")])


def t_settlement_before_event_date():
    _run(_profile(), _request(),
         [_event(event_date=date(2025, 5, 10), settlement_date=date(2025, 5, 1))])


def t_all_history_in_future():
    _run(_profile(), _request(request_date=date(2020, 1, 1),
                              desired_completion_date=date(2020, 3, 1)), [_event()])


def t_blank_settlement_date():
    _run(_profile(), _request(), [_event(settlement_date=None)])


# --------------------------------------------------------------------------
# Malformed / hostile payment options
# --------------------------------------------------------------------------

def _opt(**kw):
    base = dict(
        payment_option_id="payment_option_01", request_id="r1", payment_method="installments",
        payment_amount=Decimal("100"), number_of_payments=3, first_payment_date=date(2025, 6, 20),
        payment_frequency_days=30, financing_fee=Decimal("10"), total_payable_amount=Decimal("510"),
    )
    base.update(kw)
    return PaymentOption(**base)


def t_option_missing_frequency():
    _run(_profile(), _request(), [_event()], {"r1": [_opt(payment_frequency_days=None)]})


def t_option_single_payment():
    _run(_profile(), _request(), [_event()], {"r1": [_opt(number_of_payments=1)]})


def t_option_no_first_payment_date():
    """A None first_payment_date must not crash plan materialization."""
    try:
        _run(_profile(), _request(), [_event()], {"r1": [_opt(first_payment_date=None)]})
    except TypeError:
        raise AssertionError("installments option with no first_payment_date crashes materialize()")


def t_option_zero_payments():
    _run(_profile(), _request(), [_event()], {"r1": [_opt(number_of_payments=0)]})


def t_option_negative_payments():
    _run(_profile(), _request(), [_event()], {"r1": [_opt(number_of_payments=-3)]})


def t_option_zero_amount():
    _run(_profile(), _request(), [_event()], {"r1": [_opt(payment_amount=Decimal("0"))]})


def t_option_frequency_zero_all_same_day():
    """freq=0 puts every installment on one date -- must stay chronological."""
    _run(_profile(), _request(), [_event()], {"r1": [_opt(payment_frequency_days=0)]})


def t_installments_not_accepted_by_user():
    prof = _profile(payment_methods_user_will_consider=frozenset({"full_payment"}))
    row = _run(prof, _request(), [_event()], {"r1": [_opt()]})
    assert row["recommended_payment_method"] != "installments"


def t_max_installment_months_blank_vetoes_installments():
    prof = _profile(max_installment_months=None)
    row = _run(prof, _request(), [_event()], {"r1": [_opt()]})
    assert row["recommended_payment_method"] != "installments", \
        "blank max_installment_months means the user won't consider installments"


def t_partial_payment_not_allowed_by_request():
    prof = _profile(payment_methods_user_will_consider=frozenset({"partial_payment"}),
                    current_available_balance=Decimal("300"))
    row = _run(prof, _request(allows_partial_payment=False, requested_amount=Decimal("500")), [_event()])
    assert row["recommended_payment_method"] != "partial_payment"


def t_option_finishes_after_deadline():
    row = _run(_profile(), _request(desired_completion_date=date(2025, 6, 25)),
               [_event()], {"r1": [_opt(first_payment_date=date(2025, 6, 20))]})
    assert row["recommended_payment_method"] != "installments", "late plan must be filtered out"


# --------------------------------------------------------------------------
# Spending-change edge cases
# --------------------------------------------------------------------------

def t_reduction_floor_above_amount():
    """minimum_allowed_amount above the actual amount is not a saving."""
    prof = _profile(current_available_balance=Decimal("400"),
                    expense_categories_user_is_willing_to_reduce=frozenset({"dining"}))
    evs = [_event(event_id=f"d{i}", category="dining", description="Dinner", flexibility="reducible",
                  amount=Decimal("50"), minimum_allowed_amount=Decimal("80"),
                  event_date=date(2025, 3 + i, 5), settlement_date=date(2025, 3 + i, 5))
           for i in range(3)]
    row = _run(prof, _request(), evs)
    assert "reduce_to" not in row["spending_changes_needed"], row["spending_changes_needed"]


def t_protected_category_never_changed():
    prof = _profile(expense_categories_to_protect=frozenset({"dining"}),
                    expense_categories_user_is_willing_to_stop=frozenset({"dining"}))
    evs = [_event(event_id=f"d{i}", category="dining", description="Dinner", flexibility="stoppable",
                  amount=Decimal("50"), event_date=date(2025, 3 + i, 5),
                  settlement_date=date(2025, 3 + i, 5)) for i in range(3)]
    row = _run(prof, _request(requested_amount=Decimal("100000")), evs)
    assert row["spending_changes_needed"] == "none", "protected category must never be changed"


# --------------------------------------------------------------------------
# Currency
# --------------------------------------------------------------------------

def t_missing_exchange_rate_does_not_crash():
    policy = load_policy(default_policy_path())
    prof, req = _profile(), _request()
    evs = [_event(currency="USD", amount=Decimal("100"))]  # rates dict is empty
    ds = _dataset(prof, req, evs)
    decide(req, prof, ds, policy)


# --------------------------------------------------------------------------
# Income detection (the area most heavily reworked)
# --------------------------------------------------------------------------

def _income(day, amt="1000", desc="Payroll credit", status="settled", **kw):
    return _event(event_id=f"i{day}", event_type="income", description=desc, category="salary",
                  direction="credit", amount=Decimal(amt), status=status,
                  event_date=day, settlement_date=day, **kw)


def t_income_only_scheduled_no_history():
    _run(_profile(), _request(), [_income(date(2025, 7, 1), status="scheduled")])


def t_income_duplicate_dates():
    evs = [_income(date(2025, 4, 15)), _event(event_id="i2", event_type="income",
           description="Payroll credit", category="salary", direction="credit",
           amount=Decimal("1000"), status="settled",
           event_date=date(2025, 4, 15), settlement_date=date(2025, 4, 15))]
    _run(_profile(), _request(), evs)


def t_income_wildly_varying_amounts():
    evs = [_income(date(2025, 3, 15), "100"), _income(date(2025, 4, 15), "50000"),
           _income(date(2025, 5, 15), "7")]
    _run(_profile(), _request(), evs)


def t_income_exactly_at_lapse_boundary():
    """A single paycheck exactly `lapse_days` old must not crash either way."""
    policy = load_policy(default_policy_path())
    lapse = policy["recurrence"]["lapse_days"]
    from datetime import timedelta as td
    req = _request(request_date=date(2025, 6, 15))
    _run(_profile(), req, [_income(req.request_date - td(days=lapse))])


def t_weekly_income_detected():
    """Biweekly/weekly payroll must produce a projected income series."""
    from boa.recurrence import detect_credit_series
    policy = load_policy(default_policy_path())
    from datetime import timedelta as td
    start = date(2025, 3, 7)
    evs = [_income(start + td(days=14 * i), "800") for i in range(8)]
    ds = _dataset(_profile(), _request(), evs)
    series = detect_credit_series(ds.events_by_user["u"], date(2025, 6, 15), policy)
    assert series, "biweekly payroll produced NO income series"
    assert 10 <= series[0].cadence_days <= 18, f"cadence {series[0].cadence_days} not biweekly"


def t_terminal_income_not_projected():
    from boa.recurrence import detect_credit_series
    policy = load_policy(default_policy_path())
    evs = [_income(date(2025, 3, 15)), _income(date(2025, 4, 15)),
           _income(date(2025, 5, 15), desc="Final employer payroll")]
    ds = _dataset(_profile(), _request(), evs)
    series = detect_credit_series(ds.events_by_user["u"], date(2025, 6, 15), policy)
    assert all(s.stop_projection for s in series), "terminal payroll must stop projection"


def t_bonus_keyword_excluded_from_income():
    from boa.recurrence import detect_credit_series
    policy = load_policy(default_policy_path())
    evs = [_income(date(2025, 3, 15), desc="Annual retention bonus"),
           _income(date(2025, 4, 15), desc="Annual retention bonus"),
           _income(date(2025, 5, 15), desc="Annual retention bonus")]
    ds = _dataset(_profile(), _request(), evs)
    series = detect_credit_series(ds.events_by_user["u"], date(2025, 6, 15), policy)
    assert not series, "a 'bonus' stream must never be projected as recurring income"


# --------------------------------------------------------------------------
# Output-contract arithmetic
# --------------------------------------------------------------------------

def t_partial_payment_halves_sum_exactly():
    """The two printed partial payments must sum to requested_amount exactly,
    the way boa.decide builds them (second derived from the rounded first)."""
    from boa.money import fmt_plan_amount, to_cents
    for requested in ["500.01", "0.03", "999.99", "1234.565", "0.05", "46018000"]:
        req = Decimal(requested)
        for safe_frac in ["0.3333333", "0.5", "0.6666667"]:
            first = to_cents(req * Decimal(safe_frac))
            second = to_cents(req) - first
            total = Decimal(fmt_plan_amount(first)) + Decimal(fmt_plan_amount(second))
            assert total == to_cents(req), \
                f"{requested}: {fmt_plan_amount(first)} + {fmt_plan_amount(second)} = {total}"


def t_formatters_round_trip():
    from boa.money import fmt_plan_amount, fmt_safe_amount
    cases = {
        "620.4": ("620.40", "620.4"), "25256": ("25256", "25256"),
        "23.5": ("23.50", "23.5"), "17229139.20": ("17229139.20", "17229139.2"),
        "0": ("0", "0"), "462.00": ("462", "462"),
    }
    for raw, (plan, safe) in cases.items():
        assert fmt_plan_amount(Decimal(raw)) == plan, f"plan {raw} -> {fmt_plan_amount(Decimal(raw))}"
        assert fmt_safe_amount(Decimal(raw)) == safe, f"safe {raw} -> {fmt_safe_amount(Decimal(raw))}"


def main() -> int:
    probes = [(n[2:], f) for n, f in sorted(globals().items()) if n.startswith("t_") and callable(f)]
    for name, fn in probes:
        check(name, fn)
    width = max(len(n) for _, n, _ in results)
    for status, name, detail in results:
        mark = "ok  " if status == PASS else "FAIL"
        print(f"  [{mark}] {name:<{width}}  {detail}")
    failed = [r for r in results if r[0] == FAIL]
    print(f"\n{len(results) - len(failed)}/{len(results)} probes passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
