"""The case reading: what the model decided the records mean. An empty reading = default rules.

Every override carries a source_id and a one-line reason so it can be audited.
`validate` returns a list of problems; a reading with problems is never applied.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date
from fractions import Fraction

from .data import Bundle

RULE_TYPES = {
    "min_confirmed_outcomes",     # params: {"count": int}
    "max_one_booking",            # params: {}
    "unallocate_if_nonpositive",  # params: {}  (already the default for net_value)
    "exclude_ad",                 # params: {"ad_id": str, "scope_id": str?}
    "extra_secondary_limit",      # params: {"metric": str, "operator": "<="|">=", "limit_pct": number}
    "shared_cap",                 # params: {"usd": number, "ad_ids": [str]}  (only offered when the question states one)
}
STATUSES = {"confirmed", "pending", "unavailable", "partial_window"}


@dataclass
class Reading:
    value_per_outcome: list = field(default_factory=list)  # {usd, ad_id?, source_id, reason}
    incentive_per_outcome: dict | None = None               # {usd, source_id, reason}
    projection: dict | None = None                          # {source_id, reason}
    snapshots: list = field(default_factory=list)           # {delivery_id, kind, use_report_id, status?, source_id, reason}
    limits: list = field(default_factory=list)              # {scope_id, ad_id, use_limit_id, indivisible, source_id, reason}
    rules: list = field(default_factory=list)               # {type, params, source_id, reason}
    analyzed: list | None = None                            # comparison ids; None = default
    proposed: dict | None = None                            # test design
    peers: list = field(default_factory=list)
    creative: list = field(default_factory=list)
    focus_records: list = field(default_factory=list)       # {source_id, reason}: cited because the question is about them
    unapplied_notes: list = field(default_factory=list)     # {rule_needed, source_id, quote}: counted
    notes: list = field(default_factory=list)               # commentary: never counted
    placement: list = field(default_factory=list)           # per-ad approval note verdicts (placement.py)

    @classmethod
    def from_dict(cls, data: dict | None) -> "Reading":
        data = dict(data or {})
        objective = data.pop("objective", None) or {}
        comparisons = data.pop("comparisons", None) or {}
        value = data.get("value_per_outcome", objective.get("value_per_outcome")) or []
        analyzed = comparisons.get("analyzed")
        proposed = comparisons.get("proposed")
        return cls(
            value_per_outcome=[value] if isinstance(value, dict) else list(value),
            incentive_per_outcome=data.get("incentive_per_outcome", objective.get("incentive_per_outcome")),
            projection=data.get("projection", objective.get("projection")),
            snapshots=data.get("snapshots") or [], limits=data.get("limits") or [],
            rules=data.get("rules") or [],
            analyzed=None if analyzed is None else [c["comparison_id"] if isinstance(c, dict) else c
                                                    for c in analyzed],
            proposed=proposed if proposed and proposed.get("wanted", True) else None,
            peers=data.get("peers") or [], creative=data.get("creative") or [],
            focus_records=data.get("focus_records") or [],
            unapplied_notes=data.get("unapplied_notes") or [], notes=data.get("notes") or [])

    def rule(self, kind):
        return [r for r in self.rules if r.get("type") == kind]


def _numeric(value) -> bool:
    try:
        Fraction(str(value))
    except (ValueError, ZeroDivisionError):
        return False
    return not isinstance(value, bool)


def _iso_date(value) -> bool:
    try:
        date.fromisoformat(str(value))
    except ValueError:
        return False
    return True


def validate(reading: Reading, bundle: Bundle) -> list:
    problems = []
    visible = bundle.source_ids()
    limits = {x.limit_id: x for x in bundle.limits}

    def cited(item, where):
        source = item.get("source_id")
        if source not in visible:
            problems.append(f"{where}: source_id {source!r} is not visible for this case at {bundle.request.as_of}")
        if not str(item.get("reason") or "").strip():
            problems.append(f"{where}: missing reason")

    for item in reading.snapshots:
        where = f"snapshots[{item.get('delivery_id')}/{item.get('kind')}]"
        cited(item, where)
        delivery = bundle.delivery(item.get("delivery_id"))
        if delivery is None or item.get("kind") not in ("outcome", "secondary"):
            problems.append(f"{where}: unknown delivery or kind")
            continue
        outcome = item["kind"] == "outcome"
        allowed = {r.report_id for r in (delivery.outcomes if outcome else delivery.secondaries)
                   if r.name == (bundle.request.success_event if outcome else bundle.request.secondary_metric)}
        if item.get("use_report_id") is not None and item["use_report_id"] not in allowed:
            problems.append(f"{where}: report {item['use_report_id']!r} is not a visible "
                            f"{item['kind']} report of the required event/metric for this delivery")
        if item.get("status") is not None and item["status"] not in STATUSES:
            problems.append(f"{where}: bad status {item['status']!r}")
    for item in reading.limits:
        where = f"limits[{item.get('scope_id')}/{item.get('ad_id')}]"
        cited(item, where)
        chosen = item.get("use_limit_id")
        if chosen is not None:
            limit = limits.get(chosen)
            if limit is None or (limit.scope_id, limit.ad_id) != (item.get("scope_id"), item.get("ad_id")):
                problems.append(f"{where}: {chosen!r} is not a visible limit for this scope and ad")
            elif not limit.active:
                problems.append(f"{where}: {chosen} takes effect on {limit.effective_on}, after the cutoff")
    for item in reading.rules:
        cited(item, f"rules[{item.get('type')}]")
        kind, params = item.get("type"), item.get("params") or {}
        if kind not in RULE_TYPES:
            problems.append(f"rules: unknown type {kind!r}; put it in unapplied_notes")
        elif kind == "min_confirmed_outcomes" and not isinstance(params.get("count"), int):
            problems.append("rules[min_confirmed_outcomes]: params.count must be an integer")
        elif kind == "shared_cap" and not (_numeric(params.get("usd")) and params.get("ad_ids")
                                           and set(params["ad_ids"]) <= set(bundle.ads)):
            problems.append("rules[shared_cap]: needs a numeric usd and ad_ids from this case")
        elif kind == "exclude_ad" and params.get("ad_id") not in bundle.ads:
            problems.append(f"rules[exclude_ad]: unknown ad {params.get('ad_id')!r}")
        elif kind == "extra_secondary_limit" and not (
                params.get("metric") and params.get("operator") in ("<=", ">=") and _numeric(params.get("limit_pct"))):
            problems.append("rules[extra_secondary_limit]: needs metric, operator <= or >=, numeric limit_pct")
    for item in reading.focus_records:
        cited(item, "focus_records")
    for item in reading.value_per_outcome:
        cited(item, "value_per_outcome")
        if not _numeric(item.get("usd")):
            problems.append("value_per_outcome: usd must be a number")
    if reading.incentive_per_outcome and not _numeric(reading.incentive_per_outcome.get("usd")):
        problems.append("incentive_per_outcome: usd must be a number")
    design = reading.proposed or {}
    for key in ("price_per_arm", "fees", "required_per_arm", "available_per_arm", "assigned_per_day"):
        if design.get(key) is not None and not _numeric(design[key]):
            problems.append(f"comparisons.proposed.{key} must be a number")
    for key in ("n_arms", "delivery_days", "review_days"):
        if design.get(key) is not None and not isinstance(design[key], int):
            problems.append(f"comparisons.proposed.{key} must be an integer")
    for key in ("start", "result_needed_by"):
        if design.get(key) and not _iso_date(design[key]):
            problems.append(f"comparisons.proposed.{key} must be YYYY-MM-DD")
    for item, name in ((reading.incentive_per_outcome, "incentive_per_outcome"), (reading.projection, "projection")):
        if item:
            cited(item, name)
    for comparison_id in reading.analyzed or []:
        if comparison_id not in {row["comparison_id"] for row in bundle.ab_rows}:
            problems.append(f"comparisons.analyzed: {comparison_id!r} is not a visible comparison for this case")
    for item in reading.creative:
        if item.get("ad_id") is not None and item["ad_id"] not in bundle.ads:
            problems.append(f"creative: unknown ad {item['ad_id']!r}")
        if item.get("source_id") is not None and item["source_id"] not in visible:
            problems.append(f"creative: source_id {item['source_id']!r} is not visible")
    return problems
