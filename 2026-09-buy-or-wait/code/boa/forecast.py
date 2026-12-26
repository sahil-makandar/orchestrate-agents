"""Build the daily balance forecast for one user as of one request_date.

Ledger composition (all amounts in the user's home_currency, via
Event.amount_home):

1. Explicit future events -- any event dated strictly after request_date and
   on/before the horizon end, whose status is included for its direction by
   policy.cash_rules (pending debits reserved; pending credits excluded;
   scheduled debits/credits counted; cancelled/failed/unrealized excluded).
   These are ground truth -- e.g. the dataset's one "next confirmed salary"
   row -- and always win over inference.
2. Recurring-series projections (boa.recurrence) for months/weeks beyond
   what's already covered by an explicit event of the same series (matched
   by category + direction within the series' cadence tolerance) -- this is
   what avoids double-counting the "next confirmed salary" row against a
   naive "last settled + 1 month" projection.
3. A smoothed daily rate for debits that never form a recurring series
   (H3): replaying history is too optimistic on days with no historical
   analog, so non-recurring debits are averaged over whole lookback months
   and spread evenly across every day of the forecast, including
   request_date itself (conservative: today's incidental spending is priced
   in before the payment is judged safe).

Non-cash, cancelled, failed, and unrealized events never enter the ledger.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from decimal import Decimal

from .dates import add_months
from .loading import Dataset, Event
from .recurrence import RecurringSeries, detect_credit_series, detect_debit_series


@dataclass
class ForecastResult:
    request_date: date
    horizon_end: date
    dates: list  # list[date], request_date..horizon_end inclusive
    balances: list  # list[Decimal], end-of-day balance for each date
    suffix_min: list  # list[Decimal], min(balances[i:]) for each i
    flow_labels: dict = field(default_factory=dict)  # date -> list[str] (for explanations)
    debit_series: list = field(default_factory=list)
    credit_series: list = field(default_factory=list)
    variable_daily_rate: Decimal = Decimal(0)
    variable_category_avg: dict = field(default_factory=dict)  # category -> avg monthly spend
    variable_representative: dict = field(default_factory=dict)  # category -> most recent Event

    def suffix_min_on(self, d: date) -> Decimal:
        idx = (d - self.request_date).days
        idx = max(0, min(idx, len(self.suffix_min) - 1))
        return self.suffix_min[idx]


def _signed(direction: str, amount: Decimal) -> Decimal:
    return amount if direction == "credit" else -amount


def series_signature(s: RecurringSeries) -> tuple:
    """Identity used to target a series with a spending-change override."""
    return (s.kind, s.category, s.description)


def _apply_income_suppressions(user_id: str, credit_series: list, dataset: Dataset) -> None:
    """Resolve "this income is discontinued/uncertain" message facts against
    the series actually detected for this user.

    Resolution order, deliberately conservative about which streams it
    silences:
      1. Hint matches one or more series (by description substring) -> stop
         exactly those. A user's unrelated salary keeps projecting.
      2. No usable hint, but the user has exactly ONE income series -> stop
         it. There is nothing to disambiguate: the message can only be about
         that stream.
      3. Multiple series and an unmatchable hint -> stop NOTHING, and record
         it as unresolved. Guessing here is what previously silenced a real
         salary because an unrelated commission happened to be more recent;
         missing a suppression is the less damaging of the two errors.
    """
    hints = getattr(dataset, "income_suppressions", {}).get(user_id)
    if not hints or not credit_series:
        return
    for hint in hints:
        matched = []
        if hint:
            needle = hint.lower()
            matched = [
                s
                for s in credit_series
                if any(needle in e.description.lower() for e in s.occurrences)
            ]
        if matched:
            for s in matched:
                s.stop_projection = True
        elif len(credit_series) == 1:
            credit_series[0].stop_projection = True
        # else: ambiguous -- leave every series projecting rather than risk
        # silencing the wrong one.


def _project_series(
    s: RecurringSeries,
    explicit_by_key: dict,
    request_date: date,
    horizon_end: date,
    policy: dict,
    overrides: dict | None = None,
) -> list[tuple[date, Decimal, str]]:
    rc = policy["recurrence"]
    monthly_tol = rc["monthly_tolerance_days"]
    weekly_tol = rc["weekly_tolerance_days"]
    weekly_hi = rc["weekly_gap_range_days"][1]
    monthly_lo = rc["monthly_gap_range_days"][0]
    is_weekly = s.cadence_days <= (weekly_hi + monthly_lo) / 2.0
    tol = weekly_tol if is_weekly else monthly_tol
    label = f"{s.kind}:{s.category}" + (f":{s.description}" if s.description else "")

    override = (overrides or {}).get(series_signature(s))
    if override is not None and override[0] == "stop":
        return []

    anchor_date = s.last_date
    anchor_amount = override[1] if (override is not None and override[0] == "reduce") else s.last_amount
    candidates = explicit_by_key.get((s.category, s.direction), [])
    flows = []
    for _ in range(36):  # 90-day horizon; generous safety bound
        if s.stop_projection:
            break
        nd = (
            anchor_date + timedelta(days=round(s.cadence_days))
            if is_weekly
            else add_months(anchor_date, 1)
        )
        if nd > horizon_end:
            break
        match = min(
            (c for c in candidates if abs((c.effective_date - nd).days) <= tol),
            key=lambda c: abs((c.effective_date - nd).days),
            default=None,
        )
        if match is None:
            # >= request_date, not > : a recurring bill falling ON the request
            # date has NOT been paid (there would be a settled event for it if
            # it had), so it is still a claim on today's balance and must be
            # reserved. Skipping it silently overstated available cash --
            # measured at 8 of 25 sample requests, worth a full month's rent
            # (36,100) on one of them.
            if nd >= request_date:
                flows.append((nd, _signed(s.direction, anchor_amount), label))
            anchor_date = nd
        else:
            # Ground truth already carries this occurrence via the explicit-
            # events pass; just re-anchor so later periods project from it.
            anchor_date, anchor_amount = match.effective_date, match.amount_home
    return flows


def build_forecast(
    user_id: str,
    request_date: date,
    dataset: Dataset,
    policy: dict,
    overrides: dict | None = None,
) -> ForecastResult:
    """overrides: {(kind, category, description): ("stop", None) | ("reduce", new_amount)},
    keyed by boa.forecast.series_signature(series). Used by boa.changes to test
    "what if this recurring series were stopped/reduced" without duplicating
    the whole ledger-construction logic.
    """
    profile = dataset.profiles[user_id]
    events = dataset.events_by_user.get(user_id, [])
    horizon_days = policy["forecast"]["horizon_days"]
    horizon_end = request_date + timedelta(days=horizon_days)

    cash_rules = policy["cash_rules"]
    include_status = cash_rules["include_status"]

    explicit: list[tuple[date, Decimal, str]] = []
    explicit_by_key: dict = {}
    for e in events:
        if e.direction == "non_cash":
            continue
        if not (request_date < e.effective_date <= horizon_end):
            continue
        if e.status not in include_status.get(e.direction, []):
            continue
        amt = e.amount_home
        if amt is None:
            continue
        explicit.append((e.effective_date, _signed(e.direction, amt), f"explicit:{e.category}"))
        explicit_by_key.setdefault((e.category, e.direction), []).append(e)

    debit_series, leftover_debits = detect_debit_series(events, request_date, policy)
    credit_series = detect_credit_series(events, request_date, policy)
    _apply_income_suppressions(user_id, credit_series, dataset)

    projected: list[tuple[date, Decimal, str]] = []
    for s in debit_series + credit_series:
        projected.extend(
            _project_series(s, explicit_by_key, request_date, horizon_end, policy, overrides)
        )

    # Variable spend (H3): non-recurring debits, averaged per CATEGORY over
    # a fixed lookback WINDOW (total spend / window length in days), then
    # smoothed into a daily rate -- a day-based window rather than bucketing
    # by calendar month, deliberately: bucketing by month means a SPARSE
    # category (e.g. one investment contribution in five months) divides by
    # only the few months it happens to have activity in, wildly overstating
    # its ongoing rate (18,300 total treated as 18,300/month instead of
    # 18,300/~150 days); a day-based window correctly dilutes it whether or
    # not every month had activity, and also removes the need to special-
    # case an in-progress "current month" (every day in the window is
    # complete by construction). Broken down by category (not just
    # totalled) because spending_changes_needed targets a category's
    # flexible spend regardless of whether that category cleared the
    # discrete-series bar above -- e.g. dining split across seven different
    # one/two-off descriptions never reaches min_occurrences_expense
    # individually, but the dataset still marks each dining event
    # `reducible` with the same minimum_allowed_amount, and a spending
    # change must be able to target it (boa.changes).
    vs = policy["variable_spend"]
    lookback_months = vs["lookback_months"]
    multiplier = Decimal(str(vs["multiplier"]))
    days_per_month = Decimal(str(vs["days_per_month"]))
    cutoff = add_months(request_date, -lookback_months)
    window_days = Decimal(max(1, (request_date - cutoff).days))
    totals_by_cat: dict[str, Decimal] = {}
    variable_representative: dict[str, Event] = {}
    for e in leftover_debits:
        if e.effective_date < cutoff or e.effective_date > request_date:
            continue
        totals_by_cat[e.category] = totals_by_cat.get(e.category, Decimal(0)) + e.amount_home
        prev = variable_representative.get(e.category)
        if prev is None or e.effective_date >= prev.effective_date:
            variable_representative[e.category] = e

    # Monthly-EQUIVALENT figure per category (total/window_days*days_per_month),
    # kept for boa.changes' saving estimates; the daily rate below is what
    # actually drives the ledger and uses window_days directly.
    variable_category_avg: dict[str, Decimal] = {
        cat: (total / window_days) * days_per_month for cat, total in totals_by_cat.items()
    }

    daily_rate = Decimal(0)
    for cat, total in totals_by_cat.items():
        cat_daily = total / window_days
        override = (overrides or {}).get(("variable", cat, None))
        if override is not None and override[0] == "stop":
            continue
        if override is not None and override[0] == "reduce":
            cat_daily = cat_daily * override[1]  # override[1] is a 0..1 ratio
        daily_rate += cat_daily * multiplier

    flows: dict[date, Decimal] = {}
    labels: dict[date, list[str]] = {}
    for d, amt, label in explicit + projected:
        flows[d] = flows.get(d, Decimal(0)) + amt
        labels.setdefault(d, []).append(label)

    dates = []
    balances = []
    bal = profile.current_available_balance
    d = request_date
    while d <= horizon_end:
        bal = bal + flows.get(d, Decimal(0)) - daily_rate
        dates.append(d)
        balances.append(bal)
        d = d + timedelta(days=1)

    suffix_min = [Decimal(0)] * len(balances)
    running = balances[-1]
    suffix_min[-1] = running
    for i in range(len(balances) - 2, -1, -1):
        running = min(running, balances[i])
        suffix_min[i] = running

    return ForecastResult(
        request_date=request_date,
        horizon_end=horizon_end,
        dates=dates,
        balances=balances,
        suffix_min=suffix_min,
        flow_labels=labels,
        debit_series=debit_series,
        credit_series=credit_series,
        variable_daily_rate=daily_rate,
        variable_category_avg=variable_category_avg,
        variable_representative=variable_representative,
    )
