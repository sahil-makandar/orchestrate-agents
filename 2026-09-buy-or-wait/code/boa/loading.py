"""Typed CSV records for every dataset/ file. No business logic here."""
from __future__ import annotations

import csv
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Optional


def _d(s: str) -> Optional[date]:
    s = (s or "").strip()
    return date.fromisoformat(s) if s else None


def _dec(s: str) -> Optional[Decimal]:
    s = (s or "").strip()
    if s == "":
        return None
    return Decimal(s)


def _int(s: str) -> Optional[int]:
    s = (s or "").strip()
    return int(s) if s else None


def _bool(s: str) -> bool:
    return (s or "").strip().lower() == "true"


def _pipe_set(s: str) -> frozenset:
    s = (s or "").strip()
    return frozenset(x for x in s.split("|") if x)


def _rows(path: Path):
    with open(path, encoding="utf-8-sig", newline="") as f:
        yield from csv.DictReader(f)


@dataclass(frozen=True)
class Profile:
    user_id: str
    home_currency: str
    current_available_balance: Decimal
    minimum_balance_to_keep: Decimal
    financial_priorities: frozenset
    expense_categories_to_protect: frozenset
    expense_categories_user_is_willing_to_reduce: frozenset
    expense_categories_user_is_willing_to_stop: frozenset
    payment_methods_user_will_consider: frozenset
    max_installment_months: Optional[int]


@dataclass
class Event:
    event_id: str
    user_id: str
    event_type: str
    description: str
    category: str
    direction: str  # debit | credit | non_cash
    amount: Optional[Decimal]  # None = blank, must be resolved via image evidence
    currency: str
    event_date: date
    settlement_date: Optional[date]
    status: str
    linked_event_id: Optional[str]
    flexibility: str
    minimum_allowed_amount: Optional[Decimal]
    # Derived, filled once by boa.money.annotate_home_amounts after evidence
    # resolution: `amount` converted into the user's home_currency. None
    # until annotated. Recurrence/forecast arithmetic always uses this field;
    # `amount` (raw currency) is kept only for evidence/debugging.
    amount_home: Optional[Decimal] = None
    # Same treatment as amount_home, for minimum_allowed_amount (used to
    # compute reduce_to:<event_id>:<new_amount> in the user's home currency).
    minimum_allowed_home: Optional[Decimal] = None

    @property
    def effective_date(self) -> date:
        return self.settlement_date or self.event_date


@dataclass(frozen=True)
class ExchangeRate:
    rate_date: date
    from_currency: str
    to_currency: str
    rate: Decimal


@dataclass(frozen=True)
class Request:
    request_id: str
    user_id: str
    request_date: date
    request_type: str
    requested_amount: Decimal
    desired_completion_date: date
    allows_partial_payment: bool
    request_text: str


@dataclass(frozen=True)
class PaymentOption:
    payment_option_id: str
    request_id: str
    payment_method: str
    payment_amount: Decimal
    number_of_payments: int
    first_payment_date: Optional[date]
    payment_frequency_days: Optional[int]
    financing_fee: Decimal
    total_payable_amount: Decimal

    @property
    def option_num(self) -> int:
        return int(self.payment_option_id.rsplit("_", 1)[-1])


@dataclass(frozen=True)
class Message:
    message_id: str
    user_id: str
    request_id: Optional[str]
    related_event_id: Optional[str]
    sent_at: datetime
    source_type: str
    message_text: str


@dataclass(frozen=True)
class ImageRef:
    image_id: str
    user_id: str
    request_id: Optional[str]
    related_event_id: Optional[str]


def load_profiles(path: Path) -> dict[str, Profile]:
    out = {}
    for r in _rows(path):
        out[r["user_id"]] = Profile(
            user_id=r["user_id"],
            home_currency=r["home_currency"],
            current_available_balance=_dec(r["current_available_balance"]),
            minimum_balance_to_keep=_dec(r["minimum_balance_to_keep"]),
            financial_priorities=_pipe_set(r["financial_priorities"]),
            expense_categories_to_protect=_pipe_set(r["expense_categories_to_protect"]),
            expense_categories_user_is_willing_to_reduce=_pipe_set(
                r["expense_categories_user_is_willing_to_reduce"]
            ),
            expense_categories_user_is_willing_to_stop=_pipe_set(
                r["expense_categories_user_is_willing_to_stop"]
            ),
            payment_methods_user_will_consider=_pipe_set(
                r["payment_methods_user_will_consider"]
            ),
            max_installment_months=_int(r["max_installment_months"]),
        )
    return out


def load_events(path: Path) -> list[Event]:
    out = []
    for r in _rows(path):
        out.append(
            Event(
                event_id=r["event_id"],
                user_id=r["user_id"],
                event_type=r["event_type"],
                description=r["description"],
                category=r["category"],
                direction=r["direction"],
                amount=_dec(r["amount"]),
                currency=r["currency"],
                event_date=_d(r["event_date"]),
                settlement_date=_d(r["settlement_date"]),
                status=r["status"],
                linked_event_id=(r["linked_event_id"].strip() or None),
                flexibility=r["flexibility"],
                minimum_allowed_amount=_dec(r["minimum_allowed_amount"]),
            )
        )
    return out


def load_exchange_rates(path: Path) -> dict[tuple[str, str, str], Decimal]:
    out = {}
    for r in _rows(path):
        out[(r["rate_date"], r["from_currency"], r["to_currency"])] = _dec(r["rate"])
    return out


def load_requests(path: Path) -> list[Request]:
    out = []
    for r in _rows(path):
        out.append(
            Request(
                request_id=r["request_id"],
                user_id=r["user_id"],
                request_date=_d(r["request_date"]),
                request_type=r["request_type"],
                requested_amount=_dec(r["requested_amount"]),
                desired_completion_date=_d(r["desired_completion_date"]),
                allows_partial_payment=_bool(r["allows_partial_payment"]),
                request_text=r["request_text"],
            )
        )
    return out


def load_payment_options(path: Path) -> dict[str, list[PaymentOption]]:
    out: dict[str, list[PaymentOption]] = {}
    for r in _rows(path):
        opt = PaymentOption(
            payment_option_id=r["payment_option_id"],
            request_id=r["request_id"],
            payment_method=r["payment_method"],
            payment_amount=_dec(r["payment_amount"]),
            number_of_payments=int(r["number_of_payments"]),
            first_payment_date=_d(r["first_payment_date"]),
            payment_frequency_days=_int(r["payment_frequency_days"]),
            financing_fee=_dec(r["financing_fee"]) or Decimal(0),
            total_payable_amount=_dec(r["total_payable_amount"]),
        )
        out.setdefault(opt.request_id, []).append(opt)
    for lst in out.values():
        lst.sort(key=lambda o: o.option_num)
    return out


def load_messages(path: Path) -> list[Message]:
    out = []
    for r in _rows(path):
        sent = r["sent_at"].strip()
        # '...Z' -> +00:00 for fromisoformat portability
        if sent.endswith("Z"):
            sent = sent[:-1] + "+00:00"
        out.append(
            Message(
                message_id=r["message_id"],
                user_id=r["user_id"],
                request_id=(r["request_id"].strip() or None),
                related_event_id=(r["related_event_id"].strip() or None),
                sent_at=datetime.fromisoformat(sent),
                source_type=r["source_type"],
                message_text=r["message_text"],
            )
        )
    return out


def load_images(path: Path) -> list[ImageRef]:
    out = []
    for r in _rows(path):
        out.append(
            ImageRef(
                image_id=r["image_id"],
                user_id=r["user_id"],
                request_id=(r["request_id"].strip() or None),
                related_event_id=(r["related_event_id"].strip() or None),
            )
        )
    return out


@dataclass
class Dataset:
    profiles: dict[str, Profile]
    events: list[Event]
    rates: dict[tuple[str, str, str], Decimal]
    requests: list[Request]
    options: dict[str, list[PaymentOption]]
    messages: list[Message]
    images: list[ImageRef]

    events_by_user: dict[str, list[Event]] = field(default_factory=dict)
    events_by_id: dict[str, Event] = field(default_factory=dict)
    messages_by_user: dict[str, list[Message]] = field(default_factory=dict)
    images_by_event_id: dict[str, ImageRef] = field(default_factory=dict)
    # user_id -> list of stream-name hints (or None) from message facts that
    # said an income stream is discontinued/uncertain. Resolved in
    # boa.forecast AFTER series detection, where cadence and descriptions are
    # actually known -- deliberately not as an injected "terminator" event,
    # which only worked for monthly income (a +30d marker never lands on a
    # weekly series' next slot) and relied on a hardcoded description list.
    income_suppressions: dict = field(default_factory=dict)

    def __post_init__(self):
        for e in self.events:
            self.events_by_user.setdefault(e.user_id, []).append(e)
            self.events_by_id[e.event_id] = e
        for u, evs in self.events_by_user.items():
            evs.sort(key=lambda e: (e.effective_date, e.event_id))
        for m in self.messages:
            self.messages_by_user.setdefault(m.user_id, []).append(m)
        for im in self.images:
            if im.related_event_id:
                self.images_by_event_id[im.related_event_id] = im


def load_dataset(dataset_dir: str | Path) -> Dataset:
    d = Path(dataset_dir)
    return Dataset(
        profiles=load_profiles(d / "financial_profiles.csv"),
        events=load_events(d / "financial_events.csv"),
        rates=load_exchange_rates(d / "exchange_rates.csv"),
        requests=load_requests(d / "requests.csv"),
        options=load_payment_options(d / "request_payment_options.csv"),
        messages=load_messages(d / "messages.csv"),
        images=load_images(d / "images.csv"),
    )
