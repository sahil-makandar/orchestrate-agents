"""Turns an engine Result (plus optional model prose) into one output.csv row and writes the file.

Without prose, template text built from computed numbers is used (also the fallback path).
`prose` = {rationale?, findings?: {comparison_id: {finding, varied, held_fixed}}, decision_rule?,
           creative?: [ {ad_variant_id, element, proposed_change, reference?, reason?, source_id?} ]}
"""
from __future__ import annotations

import csv
import json
import math
import os
import re
from fractions import Fraction
from pathlib import Path

from . import textcheck
from .data import Bundle, id_number
from .engine import Result, _tie_break, limit_dollars, limit_for, rank_key, round2
from .reading import Reading

COLUMNS = ["case_id", "allocations_json", "unallocated_budget_usd", "decision_metrics_json",
           "creative_recommendations_json", "comparisons_json", "evidence_refs_json", "rationale"]
PRIMARY_UNITS = {"cost_per_outcome": "USD", "net_value": "USD", "max_confirmed_outcomes": "count"}


def num(value):
    """JSON number: None, int when whole, else float rounded to 2 dp."""
    if value is None:
        return None
    rounded = round2(Fraction(value))
    return int(rounded) if rounded.denominator == 1 else float(rounded)


def compact(value) -> str:
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text.replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def allocations_json(result: Result):
    # fill (rank) order, as in the samples
    """The allocations_json entries: one per funded ad and scope."""
    return [{"ad_variant_id": a.ad_id, "scope": {"scope_id": a.scope_id}, "allocation_usd": a.amount}
            for a in result.allocations]


def metrics_json(bundle: Bundle, result: Result):
    """The decision_metrics_json entries: primary and secondary metric per ad and scope."""
    request = bundle.request
    rows = []
    for p in result.pairs:
        value = p.value if p.status in ("confirmed", "projected", "partial_window") else None
        rows.append({
            "ad_variant_id": p.ad_id, "scope": {"scope_id": p.scope_id}, "spend_usd": num(p.spend),
            "qualifying_outcomes": p.outcomes,
            "primary": {"name": request.objective, "value": num(value),
                        "unit": PRIMARY_UNITS.get(request.objective, "USD"), "status": p.status},
            "secondary": {"name": request.secondary_metric, "value": num(p.secondary), "unit": "percent",
                          "status": p.secondary_status, "operator": request.operator, "limit": num(request.limit),
                          "meets_limit": p.meets_limit}})
    return rows


def _rate(value):
    return "n/a" if value is None else f"{num(value)}%"


def comparisons_json(bundle: Bundle, result: Result, prose: dict):
    """The comparisons_json entries: analyzed tests and the proposed test, with their text."""
    out = []
    findings = prose.get("findings") or {}
    for comparison in result.analyzed:
        text = findings.get(comparison["comparison_id"]) or {}
        parts = [f"{arm['arm_id']} ({', '.join(arm['ad_ids'])}) spent ${num(arm['spend'])}, "
                 f"{arm['outcomes'] if arm['outcomes'] is not None else 'pending'} qualifying outcomes, "
                 f"{bundle.request.secondary_metric} {_rate(arm['secondary'])}" for arm in comparison["arms"]]
        first = comparison["arms"][0]
        out.append({
            "status": "analyzed", "comparison_id": comparison["comparison_id"],
            "arms": [arm["arm_id"] for arm in comparison["arms"]],
            "varied": text.get("varied") or [comparison["arms"][-1]["changed_element"]],
            "held_fixed": text.get("held_fixed") or [first["held_fixed"]],
            "finding": text.get("finding") or ". ".join(parts) + "."})
    design = result.proposed
    if design:
        item = {"status": "proposed", "comparison_id": None, "arms": list(design.get("arms") or []),
                "varied": list(design.get("varied") or []), "held_fixed": list(design.get("held_fixed") or []),
                "decision_rule": prose.get("decision_rule") or design.get("decision_rule") or (
                    f"Switch only if the new arm improves {bundle.request.objective} and "
                    f"{bundle.request.secondary_metric} stays {bundle.request.operator} "
                    f"{num(bundle.request.limit)}% after both arms settle.")}
        if "estimated_cost_usd" in design:
            item.update(estimated_cost_usd=num(design["estimated_cost_usd"]),
                        available_for_test_usd=num(design["available_for_test_usd"]),
                        fits_budget=design["fits_budget"])
        if "fits_deadline" in design:
            item["fits_deadline"] = design["fits_deadline"]
        out.append(item)
    return out


def creative_json(reading: Reading, prose: dict):
    """The creative_recommendations_json entries, from the model's text or the reading."""
    if prose.get("creative") is not None:
        items = prose["creative"]
    else:
        items = [{"ad_variant_id": c.get("ad_id"), "element": c.get("element"),
                  "proposed_change": c.get("proposed_change") or f"Test a change to the {c.get('element')}.",
                  "reference": c.get("reference"), "source_id": c.get("source_id")} for c in reading.creative]
    return [{k: v for k, v in item.items() if v is not None or k == "ad_variant_id"} for item in items]


def evidence_json(bundle: Bundle, result: Result, reading: Reading, creative: list):
    """The evidence_refs_json entries: each source used and what it supports."""
    request = bundle.request
    refs = {}

    def add(source_id, detail):
        if source_id and source_id not in refs:
            refs[source_id] = detail

    add(request.case_id, f"Objective {request.objective} for {request.success_event}. Budget "
                         f"${num(request.budget)}, evidence cutoff {request.as_of}.")
    for scope_id, scope in sorted(bundle.eligible_scopes().items(), key=lambda kv: id_number(kv[0])):
        cap = "no scope cap" if scope.cap is None else f"spend cap ${num(scope.cap)}"
        add(scope_id, f"Eligible placement in {scope.region or scope.country}, {cap}.")
    reports = {r.report_id: r for d in bundle.deliveries for r in d.outcomes + d.secondaries}
    for pair in result.pairs:
        for report_id in pair.outcome_report_ids:
            r = reports[report_id]
            add(report_id, f"{pair.ad_id} in {pair.scope_id}: {r.name} " + (
                f"= {r.count} reported {r.reported_on}." if r.count is not None
                else f"pending, expected {r.settles_on}."))
        for report_id in pair.secondary_report_ids:
            r = reports[report_id]
            add(report_id, f"{pair.ad_id} in {pair.scope_id}: {r.name} " + (
                f"was {r.numerator} of {r.denominator}." if r.numerator is not None
                else f"pending, expected {r.settles_on}."))
        limit, _ = limit_for(bundle, reading, pair.scope_id, pair.ad_id)
        if limit:
            add(limit.limit_id, limit.reason)
    for comparison in result.analyzed:
        add(comparison["comparison_id"], "Completed comparison used for both arms.")
    funded = {(a.ad_id, a.scope_id) for a in result.allocations}
    deliveries = [i for p in result.pairs if (p.ad_id, p.scope_id) in funded for i in p.delivery_ids]
    deliveries += [i for c in result.analyzed for arm in c["arms"] for i in arm["delivery_ids"]]
    for delivery_id in deliveries:
        d = bundle.delivery(delivery_id)
        add(delivery_id, f"{d.ad_id} ran on {d.date} and spent ${num(d.spend)}.")
    for item in creative:
        add(item.get("source_id"), "Creative detail used in the recommendation.")
    ad_ids = [ad for c in result.analyzed for arm in c["arms"] for ad in arm["ad_ids"]]
    ad_ids += [c.get("ad_variant_id") for c in creative] + [(result.proposed or {}).get("base_ad")]
    for ad_id in ad_ids:
        if ad_id in bundle.ads:
            add(ad_id, f"Copy and creative of {ad_id}.")
    segments = {s["segment_report_id"]: s for s in bundle.segments}
    for item in reading.focus_records:  # records the question itself is about; wording is made by code
        source_id = item.get("source_id")
        delivery, segment = bundle.delivery(source_id), segments.get(source_id)
        if delivery:
            add(source_id, f"{delivery.ad_id} ran in {delivery.scope_id} on {delivery.date} and spent "
                           f"${num(delivery.spend)}.")
        elif segment:
            add(source_id, f"{segment['segment_start_ms']}-{segment['segment_end_ms']} ms of "
                           f"{segment['delivery_id']}: {segment['playbacks_at_start']} playbacks, "
                           f"{segment['cta_clicks']} CTA clicks.")
        elif source_id in bundle.ads:
            add(source_id, f"Copy and creative of {source_id}.")
    overrides = reading.snapshots + reading.limits + reading.rules + reading.value_per_outcome
    overrides += [x for x in (reading.incentive_per_outcome, reading.projection) if x]
    for item in overrides:
        add(item.get("source_id"), item.get("reason"))
    for source_id in (result.proposed or {}).get("source_ids", []):
        add(source_id, "Basis for the proposed test.")
    return [{"source_id": k, "detail": v} for k, v in refs.items()]


def template_rationale(bundle: Bundle, result: Result):
    """Code's own rationale, used when no model text holds up."""
    request = bundle.request
    parts = []
    for a in sorted(result.allocations, key=lambda a: -a.amount):
        p = result.pair(a.ad_id, a.scope_id)
        unit = "" if request.objective == "max_confirmed_outcomes" else "$"
        parts.append(f"Fund {a.ad_id} in {a.scope_id} with ${a.amount}: {request.objective} {unit}{num(p.value)}, "
                     f"{request.secondary_metric} {_rate(p.secondary)} meets {request.operator} "
                     f"{num(request.limit)}%.")
    funded = {(a.ad_id, a.scope_id) for a in result.allocations}
    for p in result.pairs:
        if (p.ad_id, p.scope_id) not in funded and p.blocked:
            parts.append(f"{p.ad_id} in {p.scope_id} is not funded: {p.blocked}.")
    for scope_id, scope in bundle.eligible_scopes().items():
        if scope.cap == 0:
            parts.append(f"{scope_id} has a $0 spend cap.")
    if not result.allocations:
        parts.insert(0, "No placement can be funded on the evidence available at the cutoff.")
    parts.append(f"${num(result.unallocated)} is left unallocated.")
    return " ".join(parts)


def build_row(bundle: Bundle, result: Result, reading: Reading | None = None, prose: dict | None = None) -> dict:
    """One output row: JSON columns from the engine result, text from `prose` or code's template."""
    reading, prose = reading or Reading(), prose or {}
    creative = creative_json(reading, prose)
    rationale = prose.get("rationale") or template_rationale(bundle, result)
    return {
        "case_id": bundle.request.case_id,
        "allocations_json": compact(allocations_json(result)),
        "unallocated_budget_usd": str(num(result.unallocated)),
        "decision_metrics_json": compact(metrics_json(bundle, result)),
        "creative_recommendations_json": compact(creative),
        "comparisons_json": compact(comparisons_json(bundle, result, prose)),
        "evidence_refs_json": compact(evidence_json(bundle, result, reading, creative)),
        "rationale": " ".join(rationale.split()),
    }


def write_csv(path: Path | str, rows: list):
    """Writes the rows to `path` through a temporary file, in the output column order."""
    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    os.replace(temp, path)


# Stock phrases the writing model copied from the facts. They name every possible constraint, or claim more than the
# records show, so code puts the actual reason there after all model steps are done.
_ROOM = r"(?:the |its |their )?(?:\$\d+ )?(?:scope caps?|ad limits?|shared cap|cap|(?:\w+ )?budget)"
NO_ROOM = re.compile(
    r"(?:(?P<lead>\b(?:because|and)\s+(?:it|its block)\s+has|\bbecause\s+there\s+(?:is|was)|\band\s+has|"
    r"\b(?:and\s+)?leaves|\bthere\s+(?:is|was)|\bhas|\bdue\s+to)\s+)?"
    rf"\bno room (?:(?:is )?(?:left|remains) )?under {_ROOM}(?:,? (?:(?:or|and) )?{_ROOM})*"
    r"(?: after (?:funding ad_\d+|ad_\d+ is funded))?"
    rf"|{_ROOM}(?:,? (?:(?:or|and) )?{_ROOM})+ (?:have no room left|leaves? no room)(?: after funding ad_\d+)?", re.I)
ALL_FULL = "under their scope caps, ad limits, or the budget"
ONLY_MEETS = re.compile(r"\bthe only (?P<adj>confirmed |eligible )?(?P<noun>placement|ad|option|variant|delivery)"
                        r"(?= (?:(?:that|which) (?:meets|satisfies|passes)|meeting|satisfying|to meet))", re.I)
# a second condition that the other placements really do fail, so "the only" holds
SECOND_CONDITION = re.compile(r"placement approval|placement requirement|copy requirement|\bsigned\b|"
                              r"\band (?:it )?(?:satisfies|uses the required|has allocation room|has room)\b", re.I)


def unfunded_reasons(bundle: Bundle, result: Result, reading: Reading) -> dict:
    """(ad, scope) -> why it got nothing, as a clause. Replays the allocation order of engine.allocate."""
    request = bundle.request
    paid = {(a.ad_id, a.scope_id): a.amount for a in result.allocations}
    left = request.budget
    scope_left = {k: s.cap for k, s in bundle.eligible_scopes().items()}
    shared = [[Fraction(str(r["params"]["usd"])), set(r["params"]["ad_ids"])] for r in reading.rule("shared_cap")]
    one_booking, booked, out = bool(reading.rule("max_one_booking")), 0, {}
    blocked = {"secondary limit not met": "it does not meet the secondary limit",
               "primary pending": "its primary result is pending",
               "excluded by rule": "a rule excludes it",
               "below minimum confirmed outcomes": "it has fewer confirmed outcomes than required",
               "net value not positive": "its net value is not positive"}
    for p in result.pairs:
        cap = bundle.scopes[p.scope_id].cap
        if (p.ad_id, p.scope_id) in paid:
            continue
        if cap == 0:
            out[(p.ad_id, p.scope_id)] = "the scope cap is $0"
        elif p.blocked:
            out[(p.ad_id, p.scope_id)] = blocked.get(p.blocked) or (
                "it does not meet an extra limit" if p.blocked.startswith("extra limit") else
                "its secondary result is not confirmed" if p.blocked.startswith("secondary") else
                "its primary result is not available")
    ranked = sorted((p for p in result.pairs if p.blocked is None),
                    key=lambda p: (rank_key(request, reading, p), _tie_break(request, p)))
    for p in ranked:
        key = (p.ad_id, p.scope_id)
        if key in paid:
            amount = paid[key]
            left, booked = left - amount, booked + 1
            for group in shared:
                if p.ad_id in group[1]:
                    group[0] -= amount
            if scope_left[p.scope_id] is not None:
                scope_left[p.scope_id] -= amount
            continue
        if key in out:
            continue
        limit, indivisible = limit_for(bundle, reading, p.scope_id, p.ad_id)
        ceiling = limit_dollars(limit)
        used = [name for name, room in [("scope cap", scope_left[p.scope_id])]
                + [("shared cap", room) for room, ads in shared if p.ad_id in ads] + [("budget", left)]
                if room is not None and math.floor(room) <= 0]
        if one_booking and booked:
            out[key] = "only one booking is allowed and a higher-ranked placement takes it"
        elif ceiling is not None and math.floor(ceiling) <= 0:
            out[key] = "its ad limit is $0"
        elif used:
            verb = "go" if len(used) > 1 else "goes"
            out[key] = f"the {' and the '.join(used)} {verb} to higher-ranked spend first"
        elif indivisible and ceiling is not None:
            out[key] = f"its all-or-nothing ${num(ceiling)} booking does not fit in what is left"
        else:
            out[key] = "less than $1 of room is left for it"
    return out


def _subjects(bundle: Bundle, text: str, unfunded: dict) -> list:
    """The unfunded placements a piece of text is about: by ad, then by scope or region; all if it names none."""
    ads = set(re.findall(r"\bad_\d+\b", text))
    scopes = set(re.findall(r"\bscope_\d+\b", text))
    keys = [k for k in unfunded if k[0] in ads] or list(unfunded)
    named = [k for k in keys if k[1] in scopes] or [
        k for k in keys if bundle.scopes[k[1]].region
        and re.search(rf"\b{re.escape(bundle.scopes[k[1]].region)}\b", text)]
    return named or keys


def _clause(bundle: Bundle, keys: list, reasons: dict) -> str:
    distinct = list(dict.fromkeys(reasons[k] for k in keys))
    if len(distinct) == 1:
        text = distinct[0]
        if len(keys) > 1:
            text = re.sub(r"\bit does\b", "they do", text)
            text = re.sub(r"\bit has\b", "they have", text)
            text = re.sub(r"\bexcludes it\b", "excludes them", text)
            text = re.sub(r"\bfor it\b", "for them", text)
            text = re.sub(r"\bits (primary|secondary|net value|ad limit)\b", r"their \1", text)
            text = re.sub(r"(result) is\b", r"\1s are", text) if "their" in text else text
            text = re.sub(r"(limit|value) is\b", r"\1s are", text) if "their" in text else text
        return text
    def name(key):
        if sum(k[0] == key[0] for k in keys) == 1:
            return key[0]
        region = bundle.scopes[key[1]].region
        unique = region and sum(k[0] == key[0] and bundle.scopes[k[1]].region == region for k in keys) == 1
        return f"{key[0]} in {region if unique else key[1]}"
    return ", and ".join(f"for {', '.join(name(k) for k in keys if reasons[k] == r)} {r}" for r in distinct)


def true_reasons(bundle: Bundle, result: Result, reading: Reading, rationale: str) -> str:
    """The rationale with the actual reason in place of "no room left under ...", and without a false "the only"."""
    reasons = unfunded_reasons(bundle, result, reading)
    meeting = sum(p.meets_limit is True for p in result.pairs)
    sentences = re.split(r"(?<=[.?!])(\s+)(?=[A-Z$]|ad_|scope_)", rationale)
    for index in range(0, len(sentences), 2):
        sentence = sentences[index]
        if meeting > 1 and not SECOND_CONDITION.search(sentence):
            sentence = ONLY_MEETS.sub(
                lambda m: ("A " if m.group(0)[0] == "T" else "a ") + (m.group("adj") or "") + m.group("noun"), sentence)
            sentence = re.sub(r"\b([Aa]) eligible\b", r"\1n eligible", sentence)
        if all(bundle.scopes[x.scope_id].cap == sum(y.amount for y in result.allocations if y.scope_id == x.scope_id)
               for x in result.allocations):
            sentence = sentence.replace(ALL_FULL, "under their scope caps")
        while reasons and ALL_FULL not in sentence:
            match = NO_ROOM.search(sentence)
            if not match:
                break
            start, rest = match.start(), sentence[match.end():]
            clauses = re.split(r"[;:]\s|,\s+and\s+", sentence[:start])
            before = clauses[-1] if re.search(r"\b(?:ad|scope)_\d+\b", clauses[-1]) else sentence[:start]
            lead = " ".join((match.group("lead") or "").lower().split())
            # "scope_999 has no room left" is about the scope that another ad filled, not about an unfunded ad
            scope = re.search(r"(?<!in )\b(scope_\d+)\s+$", sentence[:start])
            filled = scope and [a.ad_id for a in result.allocations if a.scope_id == scope.group(1)]
            if filled and lead == "has":
                sentence = sentence[:start] + f"is used up by {' and '.join(filled)}" + rest
                continue
            target = re.match(r"\s*for (ad_\d+)(?: in (scope_\d+))?", rest)
            if target:
                keys = [k for k in reasons if k[0] == target.group(1) and target.group(2) in (None, k[1])]
            else:
                keys = []
            keys = keys or _subjects(bundle, f"{before} {rest}", reasons)
            clause = _clause(bundle, keys, reasons)
            if lead.startswith("because") or lead == "due to":
                clause = f"because {clause}"
            elif lead == "and leaves":
                clause = f"and gets nothing because {clause}"
            elif lead.startswith("and"):
                clause = f"and {clause}"
            elif lead in ("has", "leaves"):
                clause = f"gets nothing because {clause}"
            sentence = sentence[:start] + clause + rest
        sentences[index] = sentence[:1].upper() + sentence[1:] if sentence[:3] in ("for", "the", "its") else sentence
    return "".join(sentences)


def replace_excluded(bundle: Bundle, result: Result, row: dict) -> tuple:
    """The row with template text for every creative suggestion and proposed test that is about an excluded ad.

    Returns (row, what was replaced). A test moves to the first funded ad, or to "a newly approved version" when
    nothing is funded. Only these text fields change.
    """
    creative = json.loads(row["creative_recommendations_json"])
    comparisons = json.loads(row["comparisons_json"])
    excluded = textcheck.excluded_ads(result)
    found = textcheck.about_excluded(creative, comparisons, excluded)
    if not found:
        return row, {}
    replaced = {}
    for kind, index in found:
        if kind == "creative":
            item = creative[index]
            replaced[f"creative:{index}"] = item["proposed_change"]
            item["proposed_change"] = f"{item['ad_variant_id']} {textcheck.EXCLUDED_NOTE}"
    if any(kind == "test" for kind, _ in found):
        test = next(c for c in comparisons if c["status"] == "proposed")
        replaced["proposed_test"] = {k: test[k] for k in ("arms", "varied", "held_fixed", "decision_rule")}
        base = result.allocations[0].ad_id if result.allocations else "a newly approved version"
        other = base if result.allocations else "the same version"
        request = bundle.request
        test.update(arms=[f"{base} as delivered", f"{other} with one creative element changed"],
                    varied=["one creative element"],
                    held_fixed=[x for x in test["held_fixed"] if not x.lower().startswith("creative")],
                    decision_rule=f"Switch only if the new arm improves {request.objective} and "
                                  f"{request.secondary_metric} stays {request.operator} {num(request.limit)}% after "
                                  f"both arms settle.")
        rationale = _without_test_reference(row["rationale"], excluded)
        if rationale != row["rationale"]:
            replaced["rationale"] = row["rationale"]
            row = dict(row, rationale=rationale)
    return dict(row, creative_recommendations_json=compact(creative),
                comparisons_json=compact(comparisons)), replaced


def _without_test_reference(rationale: str, excluded: set) -> str:
    """The rationale without its mention of a test that was replaced."""
    rationale = re.sub(r",? or if the proposed [\w -]*test\b.*?(?=\.(?:\s|$))", "", rationale)
    sentences = re.split(r"(?<=\.)\s+", rationale)
    return " ".join(x for x in sentences
                    if not any(ad in excluded for ad in re.findall(r"\btest on (ad_\d+)", x)))
