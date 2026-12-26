"""Hard gate on the output contract (problem_statement.md).

Runs over the fully-assembled output rows before they are written, so a
contract violation is caught before submission rather than after.
"""
from __future__ import annotations

from datetime import date
from decimal import Decimal, InvalidOperation

from .loading import Request

STATUSES = {"affordable_now", "affordable_with_plan", "affordable_later", "not_affordable"}
METHODS = {"full_payment", "partial_payment", "installments", "wait", "not_recommended"}


def _parse_plan(plan_str: str):
    """Returns list[(date, Decimal)] or raises ValueError."""
    if plan_str == "none":
        return []
    out = []
    for part in plan_str.split("|"):
        d_str, _, amt_str = part.partition(":")
        d = date.fromisoformat(d_str)
        amt = Decimal(amt_str)
        out.append((d, amt))
    return out


def validate_row(row: dict, request: Request, options_by_id: dict) -> list[str]:
    errs = []
    rid = row["request_id"]

    try:
        safe = Decimal(row["amount_safe_to_pay"])
    except (InvalidOperation, KeyError):
        return [f"{rid}: amount_safe_to_pay is not a number: {row.get('amount_safe_to_pay')!r}"]
    if not (Decimal(0) <= safe <= request.requested_amount):
        errs.append(f"{rid}: amount_safe_to_pay {safe} not in [0, {request.requested_amount}]")

    status = row["affordability_status"]
    if status not in STATUSES:
        errs.append(f"{rid}: bad affordability_status {status!r}")

    method = row["recommended_payment_method"]
    if method not in METHODS:
        errs.append(f"{rid}: bad recommended_payment_method {method!r}")

    earliest_str = row["earliest_date_for_full_payment"]
    earliest = None
    if earliest_str:
        try:
            earliest = date.fromisoformat(earliest_str)
        except ValueError:
            errs.append(f"{rid}: earliest_date_for_full_payment not a date: {earliest_str!r}")
    if status == "affordable_now" and earliest != request.request_date:
        errs.append(f"{rid}: affordable_now but earliest={earliest_str!r} != request_date")

    try:
        plan = _parse_plan(row["payment_plan"])
    except ValueError as e:
        errs.append(f"{rid}: unparseable payment_plan: {e}")
        plan = None

    if plan is not None:
        dates_ = [d for d, _ in plan]
        if dates_ != sorted(dates_):
            errs.append(f"{rid}: payment_plan dates not chronological")
        if method == "not_recommended" and plan:
            errs.append(f"{rid}: not_recommended must have payment_plan=none")
        if method == "partial_payment":
            if len(plan) != 2:
                errs.append(f"{rid}: partial_payment must have exactly 2 payments")
            else:
                total = plan[0][1] + plan[1][1]
                if total != request.requested_amount:
                    errs.append(f"{rid}: partial_payment payments sum to {total} != {request.requested_amount}")
                if not (Decimal(0) < plan[0][1] < request.requested_amount):
                    errs.append(f"{rid}: partial_payment first amount {plan[0][1]} not in (0, requested)")
        if method == "installments":
            opts = options_by_id.get(rid, [])
            matched = False
            for o in opts:
                if o.payment_method != "installments":
                    continue
                if len(plan) == o.number_of_payments and abs(plan[0][1] - o.payment_amount) < Decimal("0.02"):
                    matched = True
                    break
            if not matched:
                errs.append(f"{rid}: installments plan does not match any supplied option")
        if method == "wait" and len(plan) != 1:
            errs.append(f"{rid}: wait must have exactly 1 payment")

    changes = row["spending_changes_needed"]
    if changes != "none":
        parts = changes.split("|")
        if len(parts) > 3:
            errs.append(f"{rid}: more than 3 spending changes")
        seen_events = []
        for p in parts:
            if p.startswith("stop:"):
                seen_events.append(p.split(":", 1)[1])
            elif p.startswith("reduce_to:"):
                bits = p.split(":")
                if len(bits) != 3:
                    errs.append(f"{rid}: malformed reduce_to entry {p!r}")
                else:
                    seen_events.append(bits[1])
            else:
                errs.append(f"{rid}: malformed spending change entry {p!r}")
        if len(seen_events) != len(set(seen_events)):
            errs.append(f"{rid}: same event referenced by more than one spending change")

    if not row["decision_explanation"].strip():
        errs.append(f"{rid}: empty decision_explanation")

    return errs


def validate_rows(rows: list[dict], requests: list[Request], options_by_id: dict) -> list[str]:
    errs = []
    req_by_id = {r.request_id: r for r in requests}
    expected_ids = [r.request_id for r in requests]
    got_ids = [r["request_id"] for r in rows]
    if got_ids != expected_ids:
        errs.append(
            f"row order/count mismatch: expected {len(expected_ids)} ids in requests.csv order, "
            f"got {len(got_ids)}"
        )
    for row in rows:
        req = req_by_id.get(row["request_id"])
        if req is None:
            errs.append(f"{row['request_id']}: not a known request_id")
            continue
        errs.extend(validate_row(row, req, options_by_id))
    return errs
