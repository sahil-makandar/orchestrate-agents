"""Deterministic arithmetic: snapshot choice, metrics, ranking, allocation, test cost. Exact Fractions only.

Inputs are a Bundle (already cut at as_of) and a Reading (empty = default rules).
See code/edge_cases.md for why each special case is handled as it is.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from fractions import Fraction

from .data import Bundle, id_number
from .reading import Reading


@dataclass
class Pair:
    ad_id: str
    scope_id: str
    delivery_ids: list
    spend: Fraction
    outcomes: int | None
    value: Fraction | None
    status: str
    numerator: int | None
    denominator: int | None
    secondary: Fraction | None
    secondary_status: str
    meets_limit: bool | None
    outcome_report_ids: list = field(default_factory=list)
    secondary_report_ids: list = field(default_factory=list)
    projected: int | None = None
    value_per_outcome: Fraction | None = None
    incentive: Fraction = Fraction(0)
    blocked: str | None = None  # why a pair that would otherwise fund was not eligible to


@dataclass
class Allocation:
    ad_id: str
    scope_id: str
    amount: int
    limit_id: str | None


@dataclass
class Result:
    pairs: list
    allocations: list
    unallocated: Fraction
    analyzed: list
    proposed: dict | None
    ties: list = field(default_factory=list)
    flags: list = field(default_factory=list)

    def pair(self, ad_id, scope_id):
        return next((p for p in self.pairs if p.ad_id == ad_id and p.scope_id == scope_id), None)


def meets(value: Fraction | None, operator: str, limit: Fraction) -> bool | None:
    """Compares the unrounded value with the limit."""
    if value is None:
        return None
    return value <= limit if operator == "<=" else value >= limit


def round2(value: Fraction) -> Fraction:
    """2 dp for reporting, the way the samples were produced: Python's round() on the float.

    Exact halves go to even (5.125 -> 5.12, 9.375 -> 9.38). Used only for display, never for a limit check.
    """
    return Fraction(str(round(float(value), 2)))


def _pick(reports, name, override):
    if override is not None and "use_report_id" in override:
        chosen = override["use_report_id"]
        return next((r for r in reports if r.report_id == chosen), None)
    same = [r for r in reports if r.name == name]
    return same[-1] if same else None  # sorted by (reported_on, id)


def _combine(statuses):
    for status in ("pending", "unavailable", "partial_window"):
        if status in statuses:
            return status
    return "confirmed"


def pool(deliveries, request, reading: Reading, metric: str | None = None):
    """Pool spend, outcomes and the secondary metric over several deliveries of one ad."""
    metric = metric or request.secondary_metric
    overrides = {(s["delivery_id"], s["kind"]): s for s in reading.snapshots}
    spend, outcomes, num, den = Fraction(0), 0, 0, 0
    o_status, s_status, o_ids, s_ids = [], [], [], []
    for d in deliveries:
        spend += d.spend
        o_over = overrides.get((d.delivery_id, "outcome"))
        report = _pick(d.outcomes, request.success_event, o_over)
        status = "unavailable" if report is None else (
            "confirmed" if report.count is not None else ("pending" if report.settles_on else "unavailable"))
        if o_over and o_over.get("status"):
            status = o_over["status"]
        if report is not None:
            o_ids.append(report.report_id)
            outcomes += report.count or 0
            if report.count is None and status in ("confirmed", "partial_window"):
                status = "unavailable"
        o_status.append(status)

        s_over = overrides.get((d.delivery_id, "secondary")) if metric == request.secondary_metric else None
        report = _pick(d.secondaries, metric, s_over)
        status = "unavailable" if report is None else (
            "confirmed" if report.numerator is not None else ("pending" if report.settles_on else "unavailable"))
        if s_over and s_over.get("status"):
            status = s_over["status"]
        if report is not None:
            s_ids.append(report.report_id)
            num += report.numerator or 0
            den += report.denominator or 0
            if report.numerator is None and status in ("confirmed", "partial_window"):
                status = "unavailable"
        s_status.append(status)
    outcome_status, secondary_status = _combine(o_status), _combine(s_status)
    secondary = None
    if secondary_status in ("confirmed", "partial_window"):
        if den:
            secondary = Fraction(100 * num, den)
        else:
            secondary_status = "unavailable"
    return dict(spend=spend, outcomes=outcomes if outcome_status in ("confirmed", "partial_window") else None,
                status=outcome_status, numerator=num if secondary is not None else None,
                denominator=den if secondary is not None else None, secondary=secondary,
                secondary_status=secondary_status, outcome_ids=o_ids, secondary_ids=s_ids)


def limit_for(bundle: Bundle, reading: Reading, scope_id: str, ad_id: str):
    """(limit or None, indivisible). Default: the latest active limit for the pair."""
    for item in reading.limits:
        if item.get("scope_id") == scope_id and item.get("ad_id") == ad_id:
            if "use_limit_id" in item:
                chosen = next((x for x in bundle.limits if x.limit_id == item["use_limit_id"]), None)
            else:
                active = bundle.active_limits(scope_id, ad_id)
                chosen = active[-1] if active else None
            return chosen, bool(item.get("indivisible"))
    active = bundle.active_limits(scope_id, ad_id)
    return (active[-1] if active else None), False


def limit_dollars(limit):
    """Dollar ceiling a limit imposes; None when it imposes none."""
    if limit is None:
        return None
    if limit.capacity == 0:
        return Fraction(0)
    return limit.max_spend


def _build_pair(bundle, reading, scope_id, ad_id, deliveries, flags):
    request = bundle.request
    data = pool(deliveries, request, reading)
    pair = Pair(ad_id=ad_id, scope_id=scope_id, delivery_ids=[d.delivery_id for d in deliveries],
                spend=data["spend"], outcomes=data["outcomes"], value=None, status=data["status"],
                numerator=data["numerator"], denominator=data["denominator"], secondary=data["secondary"],
                secondary_status=data["secondary_status"], meets_limit=None,
                outcome_report_ids=data["outcome_ids"], secondary_report_ids=data["secondary_ids"])
    if pair.secondary_status == "confirmed":
        pair.meets_limit = meets(pair.secondary, request.operator, request.limit)

    values = {v.get("ad_id"): Fraction(str(v["usd"])) for v in reading.value_per_outcome}
    pair.value_per_outcome = values.get(ad_id, values.get(None, request.outcome_value))
    if reading.incentive_per_outcome:
        pair.incentive = Fraction(str(reading.incentive_per_outcome["usd"]))
    elif request.incentive is not None:
        pair.incentive = request.incentive

    outcomes, price = pair.outcomes, None
    if outcomes is None:
        return pair
    if reading.projection and pair.spend:
        limit, _ = limit_for(bundle, reading, scope_id, ad_id)
        ceiling = limit_dollars(limit)
        price = request.budget if ceiling is None else ceiling
        pair.projected = math.floor(price * outcomes / pair.spend)
        outcomes, pair.status = pair.projected, "projected"
    if request.objective == "cost_per_outcome":
        if pair.outcomes:
            pair.value = pair.spend / pair.outcomes
        else:
            pair.status = "unavailable"  # zero outcomes: no defined cost
    elif request.objective == "max_confirmed_outcomes":
        pair.value = Fraction(outcomes)
    elif request.objective == "net_value":
        if pair.value_per_outcome is None:
            pair.status = "unavailable"
            flags.append(f"needs_value_per_outcome:{ad_id}:{scope_id}")
        else:
            cost = price if price is not None else pair.spend
            pair.value = outcomes * (pair.value_per_outcome - pair.incentive) - cost
    else:
        flags.append(f"unknown_objective:{request.objective}")
        pair.status = "unavailable"
    return pair


def _blocked_reason(bundle, reading, pair):
    request = bundle.request
    if pair.status not in ("confirmed", "projected") or pair.value is None:
        return f"primary {pair.status}"
    if pair.meets_limit is not True:
        return "secondary limit not met" if pair.meets_limit is False else f"secondary {pair.secondary_status}"
    if request.objective == "net_value" and pair.value <= 0:
        return "net value not positive"
    for rule in reading.rule("exclude_ad"):
        params = rule.get("params") or {}
        if params.get("ad_id") == pair.ad_id and params.get("scope_id") in (None, pair.scope_id):
            return "excluded by rule"
    for rule in reading.rule("min_confirmed_outcomes"):
        if (pair.outcomes or 0) < rule["params"]["count"]:
            return "below minimum confirmed outcomes"
    for rule in reading.rule("extra_secondary_limit"):
        params = rule["params"]
        deliveries = [d for d in bundle.deliveries if d.delivery_id in pair.delivery_ids]
        data = pool(deliveries, request, reading, metric=params["metric"])
        if data["secondary_status"] != "confirmed" or not meets(
                data["secondary"], params["operator"], Fraction(str(params["limit_pct"]))):
            return f"extra limit {params['metric']} not met"
    return None


def rank_key(request, reading, pair):
    """Primary objective only; smaller is better."""
    if request.objective == "cost_per_outcome":
        return pair.value
    if request.objective == "max_confirmed_outcomes" or reading.projection:
        return -pair.value
    return -(pair.value / pair.spend) if pair.spend else Fraction(0)


def _tie_break(request, pair):
    secondary = pair.secondary if request.operator == "<=" else -pair.secondary
    return (secondary, -(pair.outcomes or 0), id_number(pair.ad_id), id_number(pair.scope_id))


def allocate(bundle: Bundle, reading: Reading, pairs: list):
    request = bundle.request
    for pair in pairs:
        pair.blocked = _blocked_reason(bundle, reading, pair)
    ranked = sorted((p for p in pairs if p.blocked is None),
                    key=lambda p: (rank_key(request, reading, p), _tie_break(request, p)))
    ties = []
    for first, second in zip(ranked, ranked[1:]):
        if rank_key(request, reading, first) == rank_key(request, reading, second):
            ties.append(((first.ad_id, first.scope_id), (second.ad_id, second.scope_id)))
    left = request.budget
    scope_left = {k: s.cap for k, s in bundle.eligible_scopes().items()}  # None = no scope cap
    allocations = []
    one_booking = bool(reading.rule("max_one_booking"))
    shared = [[Fraction(str(r["params"]["usd"])), set(r["params"]["ad_ids"])] for r in reading.rule("shared_cap")]
    for pair in ranked:
        if left <= 0 or (one_booking and allocations):
            break
        limit, indivisible = limit_for(bundle, reading, pair.scope_id, pair.ad_id)
        ceilings = [c for c in (left, scope_left[pair.scope_id], limit_dollars(limit)) if c is not None]
        ceilings += [room for room, ads in shared if pair.ad_id in ads]
        amount = min(ceilings)
        if indivisible:
            block = limit_dollars(limit)
            if block is None or block > amount or block.denominator != 1:
                continue
            amount = block
        amount = math.floor(amount)  # whole dollars
        if amount <= 0:
            continue
        allocations.append(Allocation(pair.ad_id, pair.scope_id, amount, limit.limit_id if limit else None))
        left -= amount
        for group in shared:
            if pair.ad_id in group[1]:
                group[0] -= amount
        if scope_left[pair.scope_id] is not None:
            scope_left[pair.scope_id] -= amount
    return allocations, left, ties


def analyzed_comparisons(bundle: Bundle, reading: Reading):
    """Pooled arm results for each comparison. Default: comparisons with a delivery in an eligible scope."""
    client = {d.delivery_id: d for d in bundle.deliveries}
    eligible = set(bundle.eligible_scopes())
    grouped = {}
    for row in bundle.ab_rows:
        if row["delivery_id"] in client:
            grouped.setdefault(row["comparison_id"], {}).setdefault(row["arm_id"], []).append(row)
    wanted = reading.analyzed
    if wanted is None:
        wanted = [c for c, arms in grouped.items()
                  if any(client[r["delivery_id"]].scope_id in eligible for rows in arms.values() for r in rows)]
    found = []
    for comparison_id in sorted(wanted, key=id_number):
        arms = []
        for arm_id in sorted(grouped.get(comparison_id, {}), key=id_number):
            rows = grouped[comparison_id][arm_id]
            deliveries = [client[r["delivery_id"]] for r in rows]
            data = pool(deliveries, bundle.request, reading)
            arms.append(dict(arm_id=arm_id, delivery_ids=[d.delivery_id for d in deliveries],
                             ad_ids=sorted({d.ad_id for d in deliveries}), spend=data["spend"],
                             outcomes=data["outcomes"], status=data["status"], secondary=data["secondary"],
                             secondary_status=data["secondary_status"],
                             meets_limit=meets(data["secondary"], bundle.request.operator, bundle.request.limit)
                             if data["secondary_status"] == "confirmed" else None,
                             changed_element=rows[0]["changed_element"], held_fixed=rows[0]["held_fixed"],
                             outcome_report_ids=data["outcome_ids"],
                             secondary_report_ids=data["secondary_ids"]))
        if arms:
            found.append(dict(comparison_id=comparison_id, arms=arms))
    return found


def price_test(design: dict | None, available: Fraction):
    """Adds cost, budget fit and (only when a date is given) deadline fit to a proposed test."""
    if not design:
        return None
    out = dict(design)
    if design.get("price_per_arm") is not None:
        arms = design.get("n_arms") or len(design.get("arms") or []) or 2
        cost = Fraction(str(design["price_per_arm"])) * arms + Fraction(str(design.get("fees") or 0))
        out.update(estimated_cost_usd=cost, available_for_test_usd=available, fits_budget=cost <= available)
    needed_by = design.get("result_needed_by")
    if needed_by and design.get("start"):
        delivery_days = design.get("delivery_days")
        required, per_day = design.get("required_per_arm"), design.get("assigned_per_day")
        if required and per_day:  # arithmetic belongs to code, whatever the reading said
            delivery_days = math.ceil(Fraction(str(required)) / Fraction(str(per_day)))
        if delivery_days is not None and design.get("review_days") is not None:
            done = date.fromisoformat(design["start"]) + timedelta(days=delivery_days + design["review_days"])
            fits = done <= date.fromisoformat(needed_by)
            have = design.get("available_per_arm")
            if required and have is not None and required > have:
                fits = False
            out.update(result_date=done.isoformat(), fits_deadline=fits)
    return out


def run(bundle: Bundle, reading: Reading | None = None) -> Result:
    """Pairs, metrics, ranking and allocation for one case under a reading (default rules if none)."""
    reading = reading or Reading()
    flags = []
    eligible = bundle.eligible_scopes()
    grouped = {}
    for d in bundle.deliveries:  # already ordered by (date, id), which fixes the pair order
        ad = bundle.ads.get(d.ad_id)
        if d.scope_id not in eligible:
            continue
        if ad is None:
            flags.append(f"ad_not_in_catalog:{d.ad_id}:{d.delivery_id}")
            continue
        if ad.source != "campaign" or ad.campaign_id != bundle.request.campaign_id:
            flags.append(f"non_client_ad_in_client_scope:{d.ad_id}:{d.delivery_id}")
            continue
        grouped.setdefault((d.scope_id, d.ad_id), []).append(d)
    pairs = [_build_pair(bundle, reading, scope_id, ad_id, ds, flags) for (scope_id, ad_id), ds in grouped.items()]
    if not eligible:
        flags.append("no_eligible_scope")
    elif not pairs:
        flags.append("no_eligible_delivery")
    allocations, unallocated, ties = allocate(bundle, reading, pairs)
    for pair in pairs:
        for limit in bundle.active_limits(pair.scope_id, pair.ad_id)[-1:]:
            if limit.max_spend is None and limit.capacity:
                flags.append(f"capacity_only_limit:{limit.limit_id}")
    if ties:
        flags.append("tie_in_ranking")
    return Result(pairs=pairs, allocations=allocations, unallocated=unallocated,
                  analyzed=analyzed_comparisons(bundle, reading),
                  proposed=price_test(reading.proposed, unallocated), ties=ties, flags=flags)
