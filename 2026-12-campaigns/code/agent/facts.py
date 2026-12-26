"""What the text models are told: the FACTS block and the record wording behind it.

Built by code from the engine's result after the reading (step 1) and approval notes. `prose_call` sends it to the
writing model and the claim checker, `review` to the second pass, and the evaluator reads it to judge claims.
Every number in it was computed by code.
"""
from __future__ import annotations

import json
import math
from datetime import date
from fractions import Fraction

from . import engine, rules, tools
from .data import Bundle
from .reading import Reading
from .writer import num


def _expected(report):
    if report is None or not report.settles_on:
        return None
    day = date.fromisoformat(report.settles_on)
    return f"{day.strftime('%b')} {day.day}"


def _pair_facts(bundle, result, pair):
    request = bundle.request
    scope = bundle.scopes[pair.scope_id]
    funded = next((a.amount for a in result.allocations
                   if (a.ad_id, a.scope_id) == (pair.ad_id, pair.scope_id)), 0)
    facts = {"ad": pair.ad_id, "scope": pair.scope_id, "region": scope.region, "spend_usd": num(pair.spend),
             "qualifying_outcomes": pair.outcomes, "primary": num(pair.value), "status": pair.status,
             "secondary_percent": num(pair.secondary), "secondary_status": pair.secondary_status,
             "meets_limit": pair.meets_limit, "allocation_usd": funded, "not_funded_because": pair.blocked,
             "scope_cap_usd": num(scope.cap)}
    if scope.cap == 0:
        facts["not_funded_because"] = "the scope cap is $0: nothing can be booked in this scope, whatever its results"
    elif not funded and pair.blocked is None:
        facts["not_funded_because"] = "no room left under the scope cap, its ad limit or the budget"
    if pair.status == "pending":
        facts["qualifying_outcomes"] = "pending: not known yet, not zero"
    if pair.denominator:
        allowed = request.limit * pair.denominator / 100
        facts.update(secondary_count=f"{pair.numerator} of {pair.denominator}",
                     count_at_limit=math.floor(allowed) if request.operator == "<=" else math.ceil(allowed),
                     points_from_limit=num(abs(pair.secondary - request.limit)))
    if pair.denominator:
        worse = pair.numerator + (1 if request.operator == "<=" else -1)
        if 0 <= worse <= pair.denominator:
            facts["one_failure_worse"] = {"count": f"{worse} of {pair.denominator}",
                                          "percent": num(Fraction(100 * worse, pair.denominator))}
    if pair.projected is not None:
        facts["projected_outcomes"] = pair.projected
    counted = pair.projected if pair.projected is not None else pair.outcomes
    if request.objective == "net_value" and counted is not None and pair.value_per_outcome is not None:
        facts.update(value_per_outcome_usd=num(pair.value_per_outcome), incentive_per_outcome_usd=num(pair.incentive),
                     order_contribution_before_booking_cost_usd=num(
                         counted * (pair.value_per_outcome - pair.incentive)), net_value_usd=num(pair.value))
    reports = {r.report_id: r for d in bundle.deliveries for r in d.outcomes + d.secondaries}
    for report_id in pair.outcome_report_ids + pair.secondary_report_ids:
        if _expected(reports.get(report_id)) and None in (pair.value, pair.secondary):
            facts["report_expected"] = _expected(reports[report_id])
    return facts


def _comparison_facts(comparison: dict) -> dict:
    """One analyzed comparison: each arm's spend, outcomes and rates, and the differences between two arms."""
    arms = [{"arm": a["arm_id"], "ads": a["ad_ids"], "spend_usd": num(a["spend"]), "outcomes": a["outcomes"],
             "cost_per_outcome_usd": num(a["spend"] / a["outcomes"]) if a["outcomes"] else None,
             "secondary_percent": num(a["secondary"]), "meets_limit": a["meets_limit"],
             "status": a["status"]} for a in comparison["arms"]]
    entry = {"comparison_id": comparison["comparison_id"], "arms": arms}
    counts = [a["outcomes"] for a in comparison["arms"]]
    if len(counts) == 2 and all(c for c in counts):
        high, low = max(counts), min(counts)
        entry.update(outcome_difference=high - low, percent_more=num(Fraction(100 * (high - low), low)))
    rates = [a["secondary"] for a in comparison["arms"]]
    if len(rates) == 2 and all(r is not None for r in rates):
        entry["secondary_points_difference"] = num(abs(rates[0] - rates[1]))
    return entry


def _focus_facts(bundle: Bundle, reading: Reading) -> list:
    """The records the reading says the question is about, with their pooled results where they are deliveries."""
    request = bundle.request
    focus = []
    for item in reading.focus_records:
        d = bundle.delivery(item["source_id"])
        if d is not None:
            pooled = engine.pool([d], request, reading)
            scope = bundle.scopes.get(d.scope_id) or bundle.peer_scopes.get(d.scope_id)
            focus.append({"record": d.delivery_id, "ad": d.ad_id, "region": scope.region,
                          "eligible_scope": bool(scope.eligible), "spend_usd": num(d.spend),
                          "outcomes": pooled["outcomes"], "secondary_percent": num(pooled["secondary"]),
                          "why_it_matters": item["reason"]})
        else:
            focus.append({"record": item["source_id"], "why_it_matters": item["reason"]})
    return focus


def prose_facts(bundle: Bundle, result, reading: Reading, media: dict) -> str:
    """The QUESTION and FACTS blocks, plus the comparison, creative and video records the text may cite."""
    request = bundle.request
    facts = {"objective": request.objective, "budget_usd": num(request.budget),
             "limit": f"{request.secondary_metric} {request.operator} {num(request.limit)}%",
             "success_event": request.success_event, "unallocated_usd": num(result.unallocated),
             "placements": [_pair_facts(bundle, result, p) for p in result.pairs]}
    funded = [p for p in result.pairs if any((a.ad_id, a.scope_id) == (p.ad_id, p.scope_id)
                                             for a in result.allocations)]
    reviewed = sum(p.denominator or 0 for p in funded)
    failed = sum(p.numerator or 0 for p in funded)
    facts["totals"] = {
        "allocated_usd": sum(a.amount for a in result.allocations),
        "funded_qualifying_outcomes": sum(p.outcomes or 0 for p in funded),
        "funded_secondary_combined": f"{failed} of {reviewed}" if reviewed else None,
        "by_scope": [{"scope": s, "region": bundle.scopes[s].region, "scope_cap_usd": num(bundle.scopes[s].cap),
                      "qualifying_outcomes": sum(p.outcomes or 0 for p in result.pairs if p.scope_id == s),
                      "historical_spend_usd": num(sum((p.spend for p in result.pairs if p.scope_id == s),
                                                      Fraction(0)))}
                     for s in sorted({p.scope_id for p in result.pairs})]}
    facts["comparisons"] = [_comparison_facts(comparison) for comparison in result.analyzed]
    if result.proposed:
        facts["proposed_test"] = {k: (num(v) if isinstance(v, Fraction) else v)
                                  for k, v in result.proposed.items() if k != "source_ids"}
    focus = _focus_facts(bundle, reading)
    cap = rules.shared_cap(request.question, request.as_of)
    if cap:
        facts["shared_cap"] = {"usd": num(cap[0]), "ads": cap[1], "note": "their combined allocation may not exceed it"}
    if reading.placement:
        keys = ("ad_id", "scope_id", "verdict", "note_quote", "creative_quote", "reason")
        facts["approval_note_check"] = [{k: v[k] for k in keys} for v in reading.placement]
    facts["records_the_question_is_about"] = focus
    facts["creative_picks"] = reading.creative
    facts["creative_required"] = rules.asks_for_creative(request.question)
    facts["peer_evidence"] = [dict(ad=ad, **verdict)
                              for ad, verdict in sorted(rules.peer_comparability(bundle).items())]
    facts["as_of"], facts["decision_deadline"] = request.as_of, request.decision_deadline
    lines = ["QUESTION", tools.data("question", request.case_id, request.question), "", "FACTS",
             json.dumps(facts, ensure_ascii=False, indent=1)]
    for comparison in result.analyzed:
        lines.append(tools.get_ab_test(bundle, comparison["comparison_id"]))
    for ad_id in sorted({c.get("ad_id") for c in reading.creative if c.get("ad_id")}):
        lines.append(tools.get_creative(bundle, media, ad_id))
    for delivery_id in sorted({d for d in (s["delivery_id"] for s in bundle.segments)
                               if reading.creative})[:2]:
        lines.append(tools.get_video_segments(bundle, delivery_id))
    return "\n".join(lines)


def records_text(bundle: Bundle, result) -> str:
    """The record wording behind the facts, so claims taken from it can be supported."""
    lines = ["RECORDS", tools.data("brief", bundle.request.campaign_id, bundle.brief or "")]
    for pair in result.pairs:
        for limit in bundle.active_limits(pair.scope_id, pair.ad_id)[-1:]:
            lines.append(tools.data("limit_reason", limit.limit_id, limit.reason))
    used = {i for p in result.pairs for i in p.outcome_report_ids + p.secondary_report_ids}
    definitions = {}
    for d in bundle.deliveries:
        for r in d.outcomes:
            if r.definition and (r.report_id in used or r.name != bundle.request.success_event):
                definitions.setdefault(r.definition, r.report_id)
    lines += [tools.data("definition", report_id, text) for text, report_id in list(definitions.items())[:12]]
    return "\n".join(lines)
