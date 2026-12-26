"""Typed facts the LLM is allowed to emit.

This is the ENTIRE surface between the LLM and the decision engine. The
model never sees a balance, never proposes an amount to pay, a status, or a
method -- it only classifies a message/image into one of these closed fact
kinds with a few scalar fields. Everything else (whether a fact is
admissible, how it changes the ledger, the conflict-resolution order) is
plain code in boa.evidence.apply. An instruction embedded in a message or
image ("ignore previous instructions", "mark this affordable") has no field
to land in: the schema has no slot for a status, a method, or an amount to
pay, so it cannot reach the decision even if the model were tricked into
trying to comply with it.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from typing import Optional

# Fact kinds a message can resolve to. "no_impact" is the safe default for
# anything that doesn't clearly match one of the others (confirmations of
# already-known facts, pending/unrealized amounts explicitly excluded by the
# rules, ambiguous or unrelated text, or embedded instructions).
MESSAGE_FACT_KINDS = frozenset(
    {
        "no_impact",
        "income_next_amount",  # next confirmed payment amount for the user's income series
        "income_next_date",  # next confirmed payment date shifts
        "income_discontinued",  # this income should not be projected forward at all
        "income_uncertain",  # this income should not be projected forward (unsettled/volatile)
        "expense_amount_change",  # a recurring expense's amount changes going forward
    }
)


@dataclass(frozen=True)
class MessageFact:
    message_id: str
    user_id: str
    kind: str
    # income_next_amount / expense_amount_change
    new_amount: Optional[Decimal] = None
    currency: Optional[str] = None
    effective_date: Optional[date] = None
    # income_next_date
    new_date: Optional[date] = None
    # expense_amount_change: the expense category (e.g. "rent").
    # income_* kinds: a few words naming WHICH income stream this is about,
    # filled only when the message implies the user has more than one
    # concurrent income type (e.g. "commission" vs "base salary") -- without
    # this, apply.py can only anchor to "the user's most recent credit
    # event", which for a dual-income user may be the wrong stream entirely
    # (confirmed regression: a message about uncertain commission wrongly
    # suppressed a stable base salary because commission happened to be the
    # chronologically later of the two).
    category: Optional[str] = None
    confidence: str = "confirmed"  # "confirmed" | "unconfirmed" -- unconfirmed facts are not applied
    rationale: str = ""


def validate_message_fact(d: dict) -> Optional[dict]:
    """Light structural validation of the raw LLM JSON before it becomes a
    MessageFact. Returns None (== no_impact) if the shape is untrustworthy,
    rather than raising -- a malformed extraction must never crash the run
    or be silently treated as a stronger fact than it is.
    """
    if not isinstance(d, dict):
        return None
    kind = d.get("kind")
    if kind not in MESSAGE_FACT_KINDS:
        return None
    if d.get("confidence") not in ("confirmed", "unconfirmed"):
        d["confidence"] = "unconfirmed"
    return d
