"""Spending-change candidate search.

Only recurring/flexible expenses may be changed (problem_statement.md:
"Only recurring expenses marked as flexible may be changed"), and only when
their category is one the user is willing to stop/reduce and is not
protected. `reduce_to` uses the event's own `minimum_allowed_amount`
(converted to home currency) as the new amount -- there is no other source
of a "reduced" figure in the dataset.

Two kinds of target, both drawn from ForecastResult:
  * A discrete RecurringSeries (forecast.debit_series) -- e.g. a monthly
    streaming subscription. The override removes/caps its future
    occurrences directly (boa.forecast.build_forecast overrides).
  * A variable-bucket CATEGORY (forecast.variable_category_avg /
    .variable_representative) -- e.g. dining, which in this dataset is
    typically split across many one/two-off descriptions that never
    individually reach the discrete-series occurrence threshold, but are
    still marked `reducible`/`stoppable` with the SAME minimum_allowed_amount
    on every occurrence (confirmed against dataset/sample_requests.csv
    request_11, which targets exactly such an event). The override scales
    that category's contribution to the smoothed daily rate.

Selection is a small combinatorial search (rule ordering, confirmed against
dataset/sample_requests.csv request_21): among combinations of up to
max_changes non-conflicting changes that are jointly SUFFICIENT to meet a
target, prefer the one with the smallest total saving, then the fewest
changes. "Smallest sufficient cut" beats "fewest changes" as the primary
criterion -- a 2-change combo can beat a 1-change combo if its total saving
is smaller while still sufficient.
"""
from __future__ import annotations

import itertools
from dataclasses import dataclass
from decimal import Decimal
from typing import Callable, Optional

from .forecast import ForecastResult, series_signature


@dataclass(frozen=True)
class ChangeOption:
    kind: str  # "stop" | "reduce_to"
    event_id: str
    target: tuple  # override key for boa.forecast.build_forecast(overrides=...)
    saving: Decimal  # per-period saving, for ranking only
    new_amount: Optional[Decimal]  # the OUTPUT reduce_to:<event_id>:<new_amount> figure
    override_value: object  # value half of the overrides[target] tuple
    description: str = ""  # human-readable line-item name, for explanations


def _profile_allows(profile, category: str, flag: str) -> bool:
    if category in profile.expense_categories_to_protect:
        return False
    allowed = {
        "stop": profile.expense_categories_user_is_willing_to_stop,
        "reduce": profile.expense_categories_user_is_willing_to_reduce,
    }[flag]
    return category in allowed


def eligible_changes(forecast: ForecastResult, profile) -> list[ChangeOption]:
    out = []
    for s in forecast.debit_series:
        ev = s.last_event
        flex = ev.flexibility
        target = series_signature(s)
        if "stoppable" in flex and _profile_allows(profile, s.category, "stop"):
            out.append(ChangeOption("stop", ev.event_id, target, s.last_amount, None, ("stop", None), ev.description))
        if "reducible" in flex and _profile_allows(profile, s.category, "reduce"):
            min_amt = ev.minimum_allowed_home
            if min_amt is not None and min_amt < s.last_amount:
                out.append(
                    ChangeOption(
                        "reduce_to", ev.event_id, target, s.last_amount - min_amt, min_amt,
                        ("reduce", min_amt), ev.description,
                    )
                )

    for cat, ev in forecast.variable_representative.items():
        avg = forecast.variable_category_avg.get(cat, Decimal(0))
        if avg <= 0:
            continue
        flex = ev.flexibility
        target = ("variable", cat, None)
        if "stoppable" in flex and _profile_allows(profile, cat, "stop"):
            out.append(ChangeOption("stop", ev.event_id, target, avg, None, ("stop", None), ev.description))
        if "reducible" in flex and _profile_allows(profile, cat, "reduce"):
            min_amt = ev.minimum_allowed_home
            if min_amt is not None and ev.amount_home and min_amt < ev.amount_home:
                ratio = min_amt / ev.amount_home
                out.append(
                    ChangeOption(
                        "reduce_to", ev.event_id, target, avg * (Decimal(1) - ratio), min_amt,
                        ("reduce", ratio), ev.description,
                    )
                )
    return out


def find_minimal_changes(
    candidates: list[ChangeOption],
    is_sufficient: Callable[[dict], bool],
    max_changes: int = 3,
) -> Optional[list[ChangeOption]]:
    """Search combinations of 1..max_changes candidates (no two referencing
    the same event_id) for the smallest total saving that makes
    is_sufficient(overrides) true, tie-broken by fewest changes.

    is_sufficient receives an overrides dict shaped for
    boa.forecast.build_forecast(..., overrides=...).
    """
    best: Optional[tuple[Decimal, int, list[ChangeOption]]] = None
    for r in range(1, max_changes + 1):
        for combo in itertools.combinations(candidates, r):
            event_ids = [c.event_id for c in combo]
            if len(set(event_ids)) != len(event_ids):
                continue  # stop and reduce on the same event are mutually exclusive
            total = sum((c.saving for c in combo), Decimal(0))
            if best is not None and (total, r) >= (best[0], best[1]):
                continue  # cannot possibly improve on the current best
            overrides = {c.target: c.override_value for c in combo}
            if is_sufficient(overrides):
                best = (total, r, list(combo))
    return best[2] if best else None
