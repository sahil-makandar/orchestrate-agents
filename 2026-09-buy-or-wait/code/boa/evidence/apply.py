"""Deterministic application of evidence to the event model.

`resolve_blank_amounts` fills every Event.amount that is blank in
financial_events.csv (problem_statement.md: "Do not treat a blank amount as
zero"). The real value comes from the event's linked image
(boa.evidence.images.make_image_resolver); when no resolver is supplied, or
it returns None (no API key, request failed, no linked image), a
conservative deterministic fallback is used instead so the pipeline always
produces a complete, valid output even with --no-llm.
"""
from __future__ import annotations

import statistics
from datetime import timedelta
from decimal import Decimal

from ..loading import Dataset, Event
from .schema import MessageFact

def _inject_event(dataset: Dataset, event: Event) -> None:
    dataset.events.append(event)
    dataset.events_by_id[event.event_id] = event
    bucket = dataset.events_by_user.setdefault(event.user_id, [])
    bucket.append(event)
    bucket.sort(key=lambda e: (e.effective_date, e.event_id))


def _fallback_amount(dataset: Dataset, event: Event) -> Decimal:
    """Median of the user's own settled amounts in the same category and
    direction; falls back to the median across the user's settled events of
    the same direction if that category has no other history."""
    same_cat = [
        e.amount
        for e in dataset.events_by_user.get(event.user_id, [])
        if e.category == event.category
        and e.direction == event.direction
        and e.status == "settled"
        and e.amount is not None
        and e.event_id != event.event_id
    ]
    if same_cat:
        return Decimal(str(statistics.median(same_cat)))
    same_dir = [
        e.amount
        for e in dataset.events_by_user.get(event.user_id, [])
        if e.direction == event.direction
        and e.status == "settled"
        and e.amount is not None
        and e.event_id != event.event_id
    ]
    if same_dir:
        return Decimal(str(statistics.median(same_dir)))
    return Decimal(0)


def resolve_blank_amounts(dataset: Dataset, policy: dict, image_resolver=None) -> dict:
    """Fills Event.amount in place for every blank-amount event.

    image_resolver: optional callable(image_ref, event) -> Optional[Decimal].
    Returns dict[event_id, str] describing how each was resolved (for the
    usage report).
    """
    notes = {}
    for e in dataset.events:
        if e.amount is not None:
            continue
        resolved = None
        source = "fallback:median"
        image = dataset.images_by_event_id.get(e.event_id)
        if image_resolver is not None and image is not None:
            resolved = image_resolver(image, e)
            if resolved is not None:
                source = f"image:{image.image_id}"
        if resolved is None:
            resolved = _fallback_amount(dataset, e)
        e.amount = resolved
        notes[e.event_id] = source
    return notes


def _latest_event(dataset: Dataset, user_id: str, direction: str, category=None, description_hint=None):
    """Most recent settled event of a direction (optionally an exact
    `category` match, for expense_amount_change).

    `description_hint`: a free-text hint (MessageFact.category, reused for
    income facts -- see schema.py) naming WHICH income stream a fact is
    about, matched as a case-insensitive substring against `description`.
    Needed because income `category` in this dataset is always "salary"
    regardless of stream, so a plain most-recent-credit-event anchor picks
    whichever stream happens to be chronologically last -- for a dual-income
    user that can be the WRONG one entirely (confirmed regression: a message
    about uncertain commission wrongly suppressed a stable, unrelated base
    salary because commission happened to be the later of the two that
    month). Falls back to the unfiltered candidates when the hint matches
    nothing, so an unmatched/absent hint never makes an otherwise-good
    anchor disappear.
    """
    candidates = [
        e
        for e in dataset.events_by_user.get(user_id, [])
        if e.direction == direction
        and e.status == "settled"
        and e.amount is not None
        and (category is None or e.category == category)
    ]
    if description_hint:
        hinted = [e for e in candidates if description_hint.lower() in e.description.lower()]
        if hinted:
            candidates = hinted
    return max(candidates, key=lambda e: e.effective_date) if candidates else None




def apply_message_facts(dataset: Dataset, facts: list, policy: dict) -> dict:
    """Applies CONFIRMED message facts to the event model.

    Amount/date facts are applied by injecting a synthetic event that flows
    through the EXISTING recurrence/forecast machinery (a scheduled income
    row, a scheduled expense update), so a malformed or unanchored fact
    degrades to "no effect" the same way a missing row would.

    Discontinued/uncertain-income facts are NOT injected as events: they are
    recorded as suppression intents on the Dataset and resolved later, in
    boa.forecast, where the detected series (and their cadences) are
    actually known. An injected "terminator" event had to be placed a fixed
    ~30 days out to land on a series' next slot, which silently orphaned
    itself on weekly or biweekly income.

    Must run BEFORE boa.money.annotate_home_amounts (injected events carry
    only raw amount/currency; amount_home is filled in with everything else).

    Returns dict[message_id, str] describing what was applied, for the
    usage report. Unconfirmed facts and "no_impact" are recorded but never
    change the event model -- an unconfirmed message never overrides a
    settled fact (conflict-resolution order in problem_statement.md).
    """
    applied = {}
    for fact in facts:
        if fact.kind == "no_impact":
            applied[fact.message_id] = "no_impact"
            continue
        if fact.confidence != "confirmed":
            applied[fact.message_id] = f"skipped (unconfirmed {fact.kind})"
            continue

        profile = dataset.profiles.get(fact.user_id)
        home_ccy = profile.home_currency if profile else (fact.currency or "")

        if fact.kind == "income_next_amount" and fact.new_amount is not None:
            anchor = _latest_event(dataset, fact.user_id, "credit", description_hint=fact.category)
            when = fact.effective_date or (anchor.effective_date + timedelta(days=30) if anchor else None)
            if when is None:
                applied[fact.message_id] = "skipped (no anchor date for income_next_amount)"
                continue
            _inject_event(
                dataset,
                Event(
                    event_id=f"synth_{fact.message_id}",
                    user_id=fact.user_id,
                    event_type="income",
                    description="Message-confirmed income update",
                    category=anchor.category if anchor else "salary",
                    direction="credit",
                    amount=fact.new_amount,
                    currency=fact.currency or home_ccy,
                    event_date=when,
                    settlement_date=when,
                    status="scheduled",
                    linked_event_id=None,
                    flexibility="fixed",
                    minimum_allowed_amount=None,
                ),
            )
            applied[fact.message_id] = f"injected income_next_amount {fact.new_amount} on {when}"

        elif fact.kind == "income_next_date" and fact.new_date is not None:
            anchor = _latest_event(dataset, fact.user_id, "credit", description_hint=fact.category)
            if anchor is None:
                applied[fact.message_id] = "skipped (no anchor event for income_next_date)"
                continue
            _inject_event(
                dataset,
                Event(
                    event_id=f"synth_{fact.message_id}",
                    user_id=fact.user_id,
                    event_type="income",
                    description="Message-confirmed income update",
                    category=anchor.category,
                    direction="credit",
                    amount=anchor.amount,
                    currency=anchor.currency,
                    event_date=fact.new_date,
                    settlement_date=fact.new_date,
                    status="scheduled",
                    linked_event_id=None,
                    flexibility="fixed",
                    minimum_allowed_amount=None,
                ),
            )
            applied[fact.message_id] = f"injected income_next_date {fact.new_date}"

        elif fact.kind in ("income_discontinued", "income_uncertain"):
            # Record the intent; boa.forecast resolves it against the series
            # actually detected for this user (see _apply_income_suppressions).
            # Deliberately NOT an injected "terminator" event: that only ever
            # worked for monthly income, because the marker had to be placed
            # a hardcoded ~30 days out to land on the series' next slot, and
            # silently orphaned itself on weekly/biweekly income instead.
            dataset.income_suppressions.setdefault(fact.user_id, []).append(fact.category)
            target = f"stream {fact.category!r}" if fact.category else "the user's income"
            applied[fact.message_id] = f"recorded {fact.kind} suppression for {target}"

        elif fact.kind == "expense_amount_change" and fact.new_amount is not None:
            anchor = _latest_event(dataset, fact.user_id, "debit", fact.category)
            when = fact.effective_date or (anchor.effective_date + timedelta(days=30) if anchor else None)
            if anchor is None or when is None:
                applied[fact.message_id] = "skipped (no matching expense category to anchor to)"
                continue
            _inject_event(
                dataset,
                Event(
                    event_id=f"synth_{fact.message_id}",
                    user_id=fact.user_id,
                    event_type="expense",
                    description="Message-confirmed expense update",
                    category=anchor.category,
                    direction="debit",
                    amount=fact.new_amount,
                    currency=fact.currency or anchor.currency,
                    event_date=when,
                    settlement_date=when,
                    status="scheduled",
                    linked_event_id=None,
                    flexibility=anchor.flexibility,
                    minimum_allowed_amount=anchor.minimum_allowed_amount,
                ),
            )
            applied[fact.message_id] = f"injected expense_amount_change {fact.new_amount} on {when}"
        else:
            applied[fact.message_id] = f"skipped (incomplete {fact.kind})"

    return applied
