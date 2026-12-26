"""Rejects readings that contradict the raw records: numbers or dates the cited text does not contain,
statuses that disagree with a report, and overrides that skip a newer record for no stated reason.

Only precise checks live here. A false rejection costs a retry and possibly the whole reading.
"""
from __future__ import annotations

import re
from datetime import date
from fractions import Fraction

from .data import Bundle
from .reading import Reading

WORDS = {"once": 1, "one": 1, "single": 1, "twice": 2, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
         "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
SUPERSEDABLE = re.compile(r"provisional|preliminary|proposal|next|not approved|superseded|future", re.I)
BLOCK = re.compile(r"indivisible|no partial|full|complete|block|all[- ]or[- ]nothing|whole", re.I)
REQUIREMENT = re.compile(r"\b(must|requires|required|requirement|approval|approved|clearance|satisfy|satisfies|"
                         r"hard stop|not permitted|not allowed|prohibit\w*)\b", re.I)
OPTIONAL_TEST_FIELDS = ("required_per_arm", "available_per_arm", "assigned_per_day", "review_days",
                        "delivery_days", "start", "result_needed_by")
PARTIAL = re.compile(r"partial|incomplete|first \w+ hours|still open|interim|so far", re.I)


def texts_by_id(bundle: Bundle) -> dict:
    found = {bundle.request.case_id: bundle.request.question, bundle.request.campaign_id: bundle.brief or ""}
    for d in bundle.deliveries + bundle.peer_deliveries:
        for r in d.outcomes + d.secondaries:
            found[r.report_id] = r.definition or ""
    for x in bundle.limits:
        found[x.limit_id] = x.reason
    for a in bundle.ads.values():
        found[a.ad_id] = a.copy or ""
    for row in bundle.ab_rows:
        found[row["comparison_id"]] = " ".join([found.get(row["comparison_id"], ""), row["assignment_method"]
                                                if "assignment_method" in row else "", row["changed_element"],
                                                row["held_fixed"]])
    return found


def number_in(value, text: str) -> bool:
    wanted = Fraction(str(value))
    for match in re.finditer(r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?", text):
        if Fraction(match.group(1).replace(",", "") + (match.group(2) or "")) == wanted:
            return True
    return any(wanted == n and re.search(rf"\b{word}\b", text, re.I) for word, n in WORDS.items())


def date_in(value: str, text: str) -> bool:
    day = date.fromisoformat(value)
    if value in text:
        return True
    month = day.strftime("%B")
    pattern = rf"\b({month}|{month[:3]})\.?\s+0?{day.day}\b|\b0?{day.day}\s+({month}|{month[:3]})\b"
    return bool(re.search(pattern, text, re.I))


def quoted_in(quote: str, source_id: str, bundle: Bundle) -> bool:
    """True when the quote really is in that record (ignoring case, spacing and punctuation)."""
    flat = lambda s: " ".join(re.findall(r"\w+", str(s).lower()))
    text = texts_by_id(bundle).get(source_id, "")
    return len(flat(quote)) >= 10 and flat(quote) in flat(text)


def unsupported_test_fields(reading: Reading, bundle: Bundle) -> list:
    """Timing and sample fields of a proposed test that neither the cited records nor the question contain."""
    design = reading.proposed or {}
    texts = texts_by_id(bundle)
    said = " ".join([bundle.request.question] + [texts.get(i, "") for i in design.get("source_ids") or []])
    bad = []
    for key in OPTIONAL_TEST_FIELDS:
        value = design.get(key)
        if value is None:
            continue
        found = date_in(value, said) if key in ("start", "result_needed_by") else number_in(value, said)
        if not found:
            bad.append(key)
    return bad


def check(reading: Reading, bundle: Bundle) -> list:
    """Run after reading.validate has passed (ids and types are already known to be good)."""
    problems = []
    texts = texts_by_id(bundle)
    question = bundle.request.question

    def said(*ids):
        return " ".join([question] + [texts.get(i, "") for i in ids if i])

    def number(value, where, *ids):
        if value is not None and not number_in(value, said(*ids)):
            problems.append(f"{where}: {value} does not appear in the cited record or the question")

    for item in reading.value_per_outcome:
        number(item["usd"], "value_per_outcome", item.get("source_id"))
    incentive = reading.incentive_per_outcome
    if incentive and Fraction(str(incentive["usd"])) != bundle.request.incentive:
        number(incentive["usd"], "incentive_per_outcome", incentive.get("source_id"))
    design = reading.proposed or {}
    sources = design.get("source_ids") or []
    for key in ("price_per_arm", "required_per_arm", "available_per_arm", "assigned_per_day", "review_days",
                "delivery_days"):
        number(design.get(key), f"proposed_test.{key}", *sources)
    if design.get("fees"):
        number(design["fees"], "proposed_test.fees", *sources)
    for key in ("start", "result_needed_by"):
        if design.get(key) and not date_in(design[key], said(*sources)):
            problems.append(f"proposed_test.{key}: {design[key]} does not appear in the cited record or the question")
    metrics = {r.name for d in bundle.deliveries for r in d.secondaries}
    limit_ids = {x.limit_id for x in bundle.limits}
    for rule in reading.rules:
        params = rule.get("params") or {}
        source = rule.get("source_id")
        if (rule["type"] == "exclude_ad" and source not in limit_ids
                and not REQUIREMENT.search(texts.get(source, ""))):
            problems.append(f"rules[exclude_ad]: {source} states no requirement that {params.get('ad_id')} fails; "
                            f"remove the rule")
        if rule["type"] == "min_confirmed_outcomes":
            number(params["count"], "rules[min_confirmed_outcomes].count", rule.get("source_id"))
        if rule["type"] == "extra_secondary_limit":
            number(params["limit_pct"], "rules[extra_secondary_limit].limit_pct", rule.get("source_id"))
            if params["metric"] not in metrics:
                problems.append(f"rules[extra_secondary_limit]: no report has metric {params['metric']!r}; "
                                f"available: {sorted(metrics)}")

    for item in reading.snapshots:
        delivery = bundle.delivery(item["delivery_id"])
        outcome = item["kind"] == "outcome"
        name = bundle.request.success_event if outcome else bundle.request.secondary_metric
        same = [r for r in (delivery.outcomes if outcome else delivery.secondaries) if r.name == name]
        where = f"snapshots[{item['delivery_id']}/{item['kind']}]"
        chosen = next((r for r in same if r.report_id == item.get("use_report_id")), same[-1] if same else None)
        if chosen is not None and item.get("use_report_id"):
            skipped = [r for r in same[same.index(chosen) + 1:] if not (r.definition or "").strip()]
            if skipped:
                problems.append(f"{where}: {chosen.report_id} skips newer {skipped[-1].report_id}, which has no "
                                f"definition that disqualifies it")
        status = item.get("status")
        if status and chosen is not None:
            value = chosen.count if outcome else chosen.numerator
            if status == "confirmed" and value is None:
                problems.append(f"{where}: {chosen.report_id} has no value, so it cannot be confirmed")
            if status == "pending" and value is not None:
                problems.append(f"{where}: {chosen.report_id} has value {value}, so it is not pending")
            if status == "partial_window" and not PARTIAL.search(said(chosen.report_id)):
                problems.append(f"{where}: nothing says {chosen.report_id} covers only part of the window")
    for item in reading.limits:
        active = bundle.active_limits(item["scope_id"], item["ad_id"])
        where = f"limits[{item['scope_id']}/{item['ad_id']}]"
        chosen = next((x for x in active if x.limit_id == item.get("use_limit_id")), None)
        if chosen is not None:
            newer = [x for x in active[active.index(chosen) + 1:] if not SUPERSEDABLE.search(x.reason)]
            if newer:
                problems.append(f"{where}: {chosen.limit_id} was replaced by the newer {newer[-1].limit_id}")
        limit = chosen or (active[-1] if active else None)
        if item.get("indivisible") and not (limit and BLOCK.search(limit.reason + " " + question)):
            problems.append(f"{where}: neither the limit reason nor the question describes an all-or-nothing block")
    return problems
