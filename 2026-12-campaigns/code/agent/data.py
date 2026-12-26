"""Loads the dataset and builds one evidence bundle per case.

The as_of cutoff is applied here and nowhere else:
  - reports, ab_tests and video segments need reported_on <= as_of
  - deliveries need delivery_date <= as_of
  - limits need reported_on <= as_of; a limit is `active` only if effective_on <= as_of too
Records past the cutoff never enter a bundle.
"""
from __future__ import annotations

import csv
import re
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

DATASET = Path(__file__).resolve().parents[2] / "dataset"


def number(value):
    """Exact Fraction from a CSV string or SQLite number; None for blank."""
    if value is None or str(value).strip() == "":
        return None
    return Fraction(str(value).strip())


def id_number(identifier: str) -> int:
    match = re.search(r"(\d+)$", identifier or "")
    return int(match.group(1)) if match else 0


@dataclass(frozen=True)
class Request:
    case_id: str
    campaign_id: str
    question: str
    as_of: str
    decision_deadline: str
    budget: Fraction
    objective: str
    success_event: str
    outcome_value: Fraction | None
    incentive: Fraction | None
    secondary_metric: str
    operator: str
    limit: Fraction
    source: str = "scored"

    @classmethod
    def from_row(cls, row: dict, source: str = "scored") -> "Request":
        return cls(case_id=row["case_id"], campaign_id=row["campaign_id"], question=row["question"],
                   as_of=row["as_of"], decision_deadline=row["decision_deadline"],
                   budget=number(row["budget_usd"]), objective=row["objective"],
                   success_event=row["success_event"], outcome_value=number(row["outcome_value_usd"]),
                   incentive=number(row["incentive_cost_usd"]), secondary_metric=row["secondary_metric"],
                   operator=row["secondary_operator"], limit=number(row["secondary_limit_pct"]), source=source)


@dataclass
class Scope:
    scope_id: str
    case_id: str | None
    region: str | None
    country: str
    audience: str
    platform: str
    channel: str
    device: str | None
    os: str | None
    language: str | None
    age_band: str | None
    eligible: bool | None
    cap: Fraction | None


@dataclass
class Report:
    """One outcome or secondary snapshot."""
    report_id: str
    delivery_id: str
    name: str  # outcome event, or secondary metric
    reported_on: str
    settles_on: str | None = None
    count: int | None = None
    numerator: int | None = None
    denominator: int | None = None
    window_days: int | None = None
    stage: str | None = None
    definition: str | None = None


@dataclass
class Delivery:
    delivery_id: str
    scope_id: str
    ad_id: str
    date: str
    spend: Fraction
    impressions: int = 0
    clicks: int = 0
    interactions: int | None = None
    video_starts: int | None = None
    outcomes: list = field(default_factory=list)
    secondaries: list = field(default_factory=list)


@dataclass
class Limit:
    limit_id: str
    scope_id: str
    ad_id: str
    max_spend: Fraction | None
    capacity: int | None
    effective_on: str
    reported_on: str
    reason: str
    active: bool = True


@dataclass
class Ad:
    ad_id: str
    campaign_id: str
    copy: str | None
    cta: str | None
    media_path: str
    source: str
    brand: str

    @property
    def media_files(self):
        return [p.strip() for p in (self.media_path or "").split("\n") if p.strip()]


@dataclass
class Bundle:
    request: Request
    brief: str | None
    scopes: dict
    deliveries: list  # client deliveries, ordered by (date, id)
    ads: dict
    limits: list
    ab_rows: list
    segments: list
    peer_scopes: dict = field(default_factory=dict)
    peer_deliveries: list = field(default_factory=list)
    hidden_counts: dict = field(default_factory=dict)

    def eligible_scopes(self):
        return {k: s for k, s in self.scopes.items() if s.eligible}

    def delivery(self, delivery_id):
        for d in self.deliveries + self.peer_deliveries:
            if d.delivery_id == delivery_id:
                return d
        return None

    def active_limits(self, scope_id, ad_id):
        found = [x for x in self.limits if x.active and x.scope_id == scope_id and x.ad_id == ad_id]
        return sorted(found, key=lambda x: (x.effective_on, x.reported_on, id_number(x.limit_id)))

    def source_ids(self) -> set:
        """Every id that may be cited: visible at the cutoff and belonging to this case."""
        ids = {self.request.case_id, self.request.campaign_id}
        ids |= set(self.scopes) | set(self.peer_scopes) | set(self.ads)
        for d in self.deliveries + self.peer_deliveries:
            ids.add(d.delivery_id)
            ids |= {r.report_id for r in d.outcomes} | {r.report_id for r in d.secondaries}
        ids |= {x.limit_id for x in self.limits}
        ids |= {row["comparison_id"] for row in self.ab_rows}
        ids |= {s["segment_report_id"] for s in self.segments}
        return ids


class Dataset:
    def __init__(self, root: Path | str = DATASET):
        self.root = Path(root)
        self.requests = {}
        for name, source in (("sample_marketing_requests.csv", "sample"), ("marketing_requests.csv", "scored")):
            path = self.root / name
            if path.exists():
                with open(path, encoding="utf-8-sig", newline="") as handle:
                    for row in csv.DictReader(handle):
                        self.requests[row["case_id"]] = Request.from_row(row, source)
        self._scopes = [self._scope(r) for r in self._rows("case_scopes", "case_scopes")]
        self.scope_by_id = {s.scope_id: s for s in self._scopes}
        self._case_scopes = defaultdict(list)
        for s in self._scopes:
            if s.case_id:
                self._case_scopes[s.case_id].append(s)
        self._deliveries = self._group("delivery_report", "delivery_report", "scope_id")
        self._ad_deliveries = defaultdict(list)
        for rows in self._deliveries.values():
            for row in rows:
                self._ad_deliveries[row["ad_id"]].append(row)
        self._outcomes = self._group("outcome_reports", "outcome_reports", "delivery_id")
        self._secondaries = self._group("secondary_reports", "secondary_reports", "delivery_id")
        self._limits = self._group("ad_limits", "ad_limits", "scope_id")
        self._ab = self._group("ab_tests", "ab_tests", "delivery_id")
        self._segments = self._group("video_segment_metrics", "video_segment_metrics", "delivery_id")
        self.ads = {r["ad_id"]: Ad(r["ad_id"], r["campaign_id"], r["ad_copy"], r["cta"], r["media_path"] or "",
                                   r["ad_source"], r["brand"]) for r in self._rows("ads", "ads")}
        self.briefs = {}
        for path in sorted((self.root / "campaign_briefs").glob("*.md")):
            text = path.read_text(encoding="utf-8-sig")
            match = re.search(r"campaign_\d+", text)
            if match:
                self.briefs[match.group(0)] = text

    def _rows(self, database, table):
        path = self.root / f"{database}.sqlite"
        connection = sqlite3.connect(f"{path.resolve().as_uri()}?mode=ro", uri=True)
        connection.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in connection.execute(f'select * from "{table}"')]
        finally:
            connection.close()

    def _group(self, database, table, key):
        grouped = defaultdict(list)
        for row in self._rows(database, table):
            grouped[row[key]].append(row)
        return grouped

    @staticmethod
    def _scope(r):
        return Scope(r["scope_id"], r["case_id"], r["region"], r["country"], r["audience"], r["platform"],
                     r["channel"], r["device"], r["os"], r["language"], r["age_band"],
                     None if r["eligible"] is None else bool(r["eligible"]), number(r["max_spend_usd"]))

    def _delivery(self, row, as_of, hidden):
        d = Delivery(row["delivery_id"], row["scope_id"], row["ad_id"], row["delivery_date"],
                     number(row["spend_usd"]), row["impressions"], row["clicks"], row["interactions"],
                     row["video_starts"])
        for o in self._outcomes.get(d.delivery_id, []):
            if o["reported_on"] > as_of:
                hidden["outcome_reports"] += 1
                continue
            d.outcomes.append(Report(o["report_id"], d.delivery_id, o["event"], o["reported_on"], o["settles_on"],
                                     count=o["count"], stage=o["stage"], definition=o["measurement_definition"]))
        for s in self._secondaries.get(d.delivery_id, []):
            if s["reported_on"] > as_of:
                hidden["secondary_reports"] += 1
                continue
            d.secondaries.append(Report(s["report_id"], d.delivery_id, s["metric"], s["reported_on"],
                                        s["settles_on"], numerator=s["numerator"], denominator=s["denominator"],
                                        window_days=s["window_days"]))
        order = lambda r: (r.reported_on, id_number(r.report_id))
        d.outcomes.sort(key=order)
        d.secondaries.sort(key=order)
        return d

    def bundle(self, case_id: str) -> Bundle:
        request = self.requests[case_id]
        as_of = request.as_of
        hidden = defaultdict(int)
        scopes = {s.scope_id: s for s in self._case_scopes.get(case_id, [])}
        order = lambda d: (d.date, id_number(d.delivery_id))
        rows = [r for sid in scopes for r in self._deliveries.get(sid, [])]
        deliveries = sorted((self._delivery(r, as_of, hidden) for r in rows if r["delivery_date"] <= as_of),
                            key=order)
        ads = {a.ad_id: a for a in self.ads.values() if a.campaign_id == request.campaign_id}
        for d in deliveries:
            if d.ad_id in self.ads:
                ads.setdefault(d.ad_id, self.ads[d.ad_id])
        peer_rows = [r for a in ads.values() if a.source == "peer" for r in self._ad_deliveries.get(a.ad_id, [])
                     if self.scope_by_id[r["scope_id"]].case_id is None and r["delivery_date"] <= as_of]
        peers = sorted((self._delivery(r, as_of, hidden) for r in peer_rows), key=order)
        limits = []
        for sid in scopes:
            for x in self._limits.get(sid, []):
                if x["reported_on"] > as_of:
                    hidden["ad_limits"] += 1
                    continue
                limits.append(Limit(x["limit_id"], sid, x["ad_id"], number(x["max_spend_usd"]),
                                    x["remaining_capacity"], x["effective_on"], x["reported_on"], x["reason"],
                                    active=x["effective_on"] <= as_of))
        ab_rows, segments = [], []
        for d in deliveries + peers:
            for row in self._ab.get(d.delivery_id, []):
                if row["reported_on"] <= as_of:
                    ab_rows.append(dict(row))
                else:
                    hidden["ab_tests"] += 1
            for row in self._segments.get(d.delivery_id, []):
                if row["reported_on"] <= as_of:
                    segments.append(dict(row))
                else:
                    hidden["video_segments"] += 1
        ab_rows.sort(key=lambda r: (r["comparison_id"], r["arm_id"], id_number(r["delivery_id"])))
        segments.sort(key=lambda r: (id_number(r["delivery_id"]), r["segment_start_ms"]))
        return Bundle(request=request, brief=self.briefs.get(request.campaign_id), scopes=scopes,
                      deliveries=deliveries, ads=ads, limits=limits, ab_rows=ab_rows, segments=segments,
                      peer_scopes={d.scope_id: self.scope_by_id[d.scope_id] for d in peers},
                      peer_deliveries=peers, hidden_counts=dict(hidden))
