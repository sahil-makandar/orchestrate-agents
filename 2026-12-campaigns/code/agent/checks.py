"""Hard checks on a finished row. They re-read the bundle instead of trusting the engine wherever they can.

check_row returns a list of Failure(check, message, hard). Hard failures go back to the model.
check_file enforces the file-level output contract.
"""
from __future__ import annotations

import csv
import io
import json
import re
from dataclasses import dataclass
from fractions import Fraction
from pathlib import Path

from . import reading as reading_module
from . import rules
from .data import Bundle
from .engine import Result, limit_for, limit_dollars, round2
from .reading import Reading
from .writer import COLUMNS, num

JSON_COLUMNS = [c for c in COLUMNS if c.endswith("_json")]
STATUSES = {"confirmed", "pending", "unavailable", "partial_window", "projected"}
REQUIRED_KEYS = {
    "allocations_json": ("ad_variant_id", "scope", "allocation_usd"),
    "decision_metrics_json": ("ad_variant_id", "scope", "primary", "secondary"),
    "creative_recommendations_json": ("ad_variant_id", "element", "proposed_change"),
    "comparisons_json": ("status", "comparison_id", "arms", "varied", "held_fixed"),
    "evidence_refs_json": ("source_id", "detail"),
}


@dataclass
class Failure:
    check: str
    message: str
    hard: bool = True


def _parse(row, failures):
    parsed = {}
    if list(row) != COLUMNS:
        failures.append(Failure("contract", f"columns {list(row)} differ from the contract"))
    for column in JSON_COLUMNS:
        raw = row.get(column, "")
        try:
            value = json.loads(raw)
        except (TypeError, ValueError) as error:
            failures.append(Failure("contract", f"{column}: invalid JSON ({error})"))
            continue
        if not isinstance(value, list) or not all(isinstance(x, dict) for x in value):
            failures.append(Failure("contract", f"{column}: not an array of objects"))
            continue
        if "\n" in raw or "\r" in raw:
            failures.append(Failure("contract", f"{column}: not single-line"))
        for item in value:
            missing = [k for k in REQUIRED_KEYS[column] if k not in item]
            if missing:
                failures.append(Failure("contract", f"{column}: missing {missing}"))
        parsed[column] = value
    return parsed


def _allocations(bundle, reading, parsed, failures):
    eligible = bundle.eligible_scopes()
    ran = {(d.ad_id, d.scope_id) for d in bundle.deliveries}
    totals = {}
    metric_rows = {(m.get("ad_variant_id"), (m.get("scope") or {}).get("scope_id")): m
                   for m in parsed.get("decision_metrics_json", [])}
    seen = set()
    for a in parsed.get("allocations_json", []):
        ad_id, scope_id = a.get("ad_variant_id"), (a.get("scope") or {}).get("scope_id")
        amount = a.get("allocation_usd")
        where = f"{ad_id}@{scope_id}"
        if (ad_id, scope_id) in seen:
            failures.append(Failure("allocation", f"{where}: listed twice"))
        seen.add((ad_id, scope_id))
        if not isinstance(amount, int) or isinstance(amount, bool) or amount <= 0:
            failures.append(Failure("allocation", f"{where}: amount {amount!r} is not a positive whole dollar"))
            continue
        ad = bundle.ads.get(ad_id)
        if scope_id not in eligible:
            failures.append(Failure("eligibility", f"{where}: scope is not an eligible scope of this case"))
            continue
        if ad is None or ad.source != "campaign" or ad.campaign_id != bundle.request.campaign_id:
            failures.append(Failure("eligibility", f"{where}: not a campaign ad of this client"))
            continue
        if (ad_id, scope_id) not in ran:
            failures.append(Failure("eligibility", f"{where}: ad has no delivery in this scope"))
        totals[scope_id] = totals.get(scope_id, 0) + amount
        limit, indivisible = limit_for(bundle, reading, scope_id, ad_id)
        ceiling = limit_dollars(limit)
        if ceiling is not None and amount > ceiling:
            failures.append(Failure("caps", f"{where}: ${amount} exceeds {limit.limit_id} ${num(ceiling)}"))
        if indivisible and amount != ceiling:
            failures.append(Failure("caps", f"{where}: indivisible block must be exactly ${num(ceiling)}"))
        metric = metric_rows.get((ad_id, scope_id))
        if not metric:
            failures.append(Failure("funding", f"{where}: funded but has no decision metric"))
        else:
            if metric["primary"].get("status") not in ("confirmed", "projected"):
                failures.append(Failure("funding", f"{where}: primary is {metric['primary'].get('status')}"))
            if metric["secondary"].get("meets_limit") is not True:
                failures.append(Failure("funding", f"{where}: secondary limit not established as met"))
    for scope_id, total in totals.items():
        cap = eligible[scope_id].cap
        if cap is not None and total > cap:
            failures.append(Failure("caps", f"{scope_id}: total ${total} exceeds scope cap ${num(cap)}"))
    stated = rules.shared_cap(bundle.request.question, bundle.request.as_of)
    if stated:
        usd, ads = stated
        total = sum(a.get("allocation_usd") or 0 for a in parsed.get("allocations_json", [])
                    if a.get("ad_variant_id") in ads)
        if total > usd:
            failures.append(Failure("caps", f"{' and '.join(ads)} total ${total}, over the shared cap ${num(usd)}"))
    if reading.rule("max_one_booking") and len(parsed.get("allocations_json", [])) > 1:
        failures.append(Failure("caps", "rule allows one booking only"))


def _budget(bundle, row, parsed, failures):
    try:
        unallocated = Fraction(row["unallocated_budget_usd"])
    except (ValueError, KeyError, ZeroDivisionError):
        failures.append(Failure("budget", f"unallocated {row.get('unallocated_budget_usd')!r} is not a number"))
        return
    amounts = [a.get("allocation_usd") for a in parsed.get("allocations_json", [])]
    spent = sum(Fraction(str(x)) for x in amounts if isinstance(x, (int, float)))
    if unallocated < 0 or spent + unallocated != bundle.request.budget:
        failures.append(Failure("budget", f"allocated {num(spent)} + unallocated {num(unallocated)} != budget "
                                          f"{num(bundle.request.budget)}"))


def _metrics(bundle, result, parsed, failures):
    eligible = bundle.eligible_scopes()
    expected = {(d.ad_id, d.scope_id) for d in bundle.deliveries
                if d.scope_id in eligible and d.ad_id in bundle.ads and bundle.ads[d.ad_id].source == "campaign"
                and bundle.ads[d.ad_id].campaign_id == bundle.request.campaign_id}
    rows = parsed.get("decision_metrics_json", [])
    got = [(m.get("ad_variant_id"), (m.get("scope") or {}).get("scope_id")) for m in rows]
    if len(got) != len(set(got)) or set(got) != expected:
        failures.append(Failure("metrics", f"decision_metrics must list each eligible pair once; missing "
                                           f"{sorted(expected - set(got))}, extra {sorted(set(got) - expected)}"))
    for key, m in zip(got, rows):
        pair = result.pair(*key)
        if pair is None:
            continue
        primary, secondary = m.get("primary") or {}, m.get("secondary") or {}
        for block, label in ((primary, "primary"), (secondary, "secondary")):
            if block.get("status") not in STATUSES:
                failures.append(Failure("metrics", f"{key}: bad {label} status {block.get('status')!r}"))
        shown = pair.value if pair.status in ("confirmed", "projected", "partial_window") else None
        if primary.get("value") != num(shown) or secondary.get("value") != num(pair.secondary):
            failures.append(Failure("metrics", f"{key}: values differ from the computed values"))
        if secondary.get("meets_limit") != pair.meets_limit:
            failures.append(Failure("metrics", f"{key}: meets_limit differs from the unrounded comparison"))


def _tests(bundle, reading, row, parsed, failures):
    design = reading.proposed or {}
    proposed = [c for c in parsed.get("comparisons_json", []) if c.get("status") == "proposed"]
    for item in parsed.get("comparisons_json", []):
        if item.get("status") not in ("analyzed", "proposed"):
            failures.append(Failure("tests", f"bad comparison status {item.get('status')!r}"))
        if item.get("status") == "proposed" and item.get("comparison_id") is not None:
            failures.append(Failure("tests", "a proposed test must have comparison_id null"))
        for key in ("arms", "varied", "held_fixed"):
            if not all(isinstance(x, str) for x in item.get(key, [None])):
                failures.append(Failure("tests", f"{key} must be a list of strings"))
    for item in proposed:
        if "estimated_cost_usd" in item:
            available = Fraction(row["unallocated_budget_usd"])
            arms = design.get("n_arms") or len(design.get("arms") or []) or 2
            cost = Fraction(str(design.get("price_per_arm", 0))) * arms + Fraction(str(design.get("fees") or 0))
            if (item["estimated_cost_usd"] != num(cost) or item.get("available_for_test_usd") != num(available)
                    or item.get("fits_budget") != (cost <= available)):
                failures.append(Failure("tests", "test cost or budget fit does not recompute"))
        if "fits_deadline" in item and not design.get("result_needed_by"):
            failures.append(Failure("tests", "fits_deadline given without a result date"))


def _citations(bundle, parsed, failures):
    visible = bundle.source_ids()
    refs = parsed.get("evidence_refs_json", [])
    for ref in refs:
        if ref.get("source_id") not in visible:
            failures.append(Failure("citations", f"{ref.get('source_id')!r} is unknown, belongs to another case, "
                                                 f"or is dated after {bundle.request.as_of}"))
    cited = {r.get("source_id") for r in refs}
    for item in parsed.get("creative_recommendations_json", []):
        if item.get("source_id") and item["source_id"] not in cited:
            failures.append(Failure("citations", f"creative source {item['source_id']} missing from evidence_refs"))


NUMBER = re.compile(r"(?<![\w.:\-])\$?(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?![\d:\-_])")


MONTH = (r"(?:Jan(?:uary)?|Feb(?:ruary)?|Mar(?:ch)?|Apr(?:il)?|May|June?|July?|Aug(?:ust)?|Sep(?:t(?:ember)?)?|"
         r"Oct(?:ober)?|Nov(?:ember)?|Dec(?:ember)?)")
# "Dec 22", "January 31, 2026", "4 June 2026": the numbers in these are dates, not claims about results
WRITTEN_DATE = re.compile(rf"\b{MONTH}\.?\s+\d{{1,2}}(?:st|nd|rd|th)?(?!\d)(?:,?\s+\d{{4}}(?!\d))?|"
                          rf"(?<![\d.$])\b\d{{1,2}}(?:st|nd|rd|th)?\s+{MONTH}\b(?:\s+\d{{4}}(?!\d))?")


def _numbers(text):
    return {Fraction((m.group(1).replace(",", "")) + (m.group(2) or "")) for m in NUMBER.finditer(text)}


STAMP = re.compile(r"(?<!\d)(\d{1,2}):(\d{2}(?:\.\d+)?)(?!\d)")


def _stamps(text):
    return [int(m.group(1)) * 60 + float(m.group(2)) for m in STAMP.finditer(text)]


def _timestamps(bundle, row, parsed, failures, media_text):
    """Soft: a cited timestamp must sit within 1s of a measured window edge or a described scene edge."""
    known = [s[k] / 1000 for s in bundle.segments for k in ("segment_start_ms", "segment_end_ms")]
    known += _stamps(media_text)
    texts = [row.get("rationale", "")]
    for c in parsed.get("creative_recommendations_json", []):
        texts += [str(c.get(k) or "") for k in ("reference", "proposed_change", "reason")]
    unknown = [s for s in _stamps(" ".join(texts)) if not any(abs(s - k) <= 1.0 for k in known)]
    if unknown:
        failures.append(Failure("prose", f"timestamps (seconds) with no matching window or scene: {unknown[:6]}", False))


MONEY = r"\$(\d[\d,]*(?:\.\d+)?)"
UNALLOCATED_CLAIMS = [re.compile(MONEY + r"\s+(?:is\s+|stays?\s+|remains?\s+|left\s+)*unallocated", re.I),
                      re.compile(r"unallocated(?:\s+budget)?(?:\s+remaining)?\s*(?:is|of|:)\s*" + MONEY, re.I)]
NET_CLAIMS = [re.compile(MONEY + r"\s+(?:in\s+)?net value", re.I),
              re.compile(r"net value\s+(?:of\s+|is\s+)?" + MONEY, re.I)]


def _claims(bundle, result, row, failures):
    """Soft: a figure called "unallocated" or "net value" must be that figure, not just any known number."""
    text = row.get("rationale", "")
    amount = lambda m: Fraction(m.group(1).replace(",", ""))
    wrong = [m.group(0) for p in UNALLOCATED_CLAIMS for m in p.finditer(text) if amount(m) != result.unallocated]
    if wrong:
        failures.append(Failure("prose", f"unallocated is ${num(result.unallocated)}, but the text says: {wrong}", False))
    if bundle.request.objective == "net_value":
        values = {round2(p.value) for p in result.pairs if p.value is not None}
        wrong = [m.group(0) for p in NET_CLAIMS for m in p.finditer(text) if amount(m) not in values]
        if wrong:
            failures.append(Failure("prose", f"these are not any placement's net value: {wrong}", False))


def _peer_claims(bundle, row, failures):
    """Soft: a peer that code finds not comparable may not be called comparable or a fair benchmark."""
    verdicts = rules.peer_comparability(bundle)
    if not verdicts or any(v["comparable"] for v in verdicts.values()):
        return
    names = [a.brand for a in bundle.ads.values() if a.ad_id in verdicts] + list(verdicts) + ["peer"]
    for sentence in re.split(r"(?<=[.?!])\s+", row.get("rationale", "")):
        if (any(n.lower() in sentence.lower() for n in names)
                and re.search(r"\bcomparable\b|\bfair benchmark\b", sentence, re.I)
                and not re.search(r"\b(not|no|cannot|never|isn't|can't)\b|n't\b", sentence, re.I)):
            failures.append(Failure("prose", f"this peer is not comparable, but the text says: {sentence[:160]}", False))


def _prose(bundle, result, row, parsed, failures, media_text):
    """Soft: every number in the prose must come from computed values or the records."""
    allowed = set()

    def take(*values):
        for v in values:
            if v is not None:
                allowed.update({Fraction(v), round2(Fraction(v))})

    request = bundle.request
    take(request.budget, request.limit, request.outcome_value, request.incentive, result.unallocated, 0, 1, 2)
    for p in result.pairs:
        take(p.spend, p.outcomes, p.value, p.secondary, p.numerator, p.denominator, p.projected,
             p.value_per_outcome)
        if p.outcomes and p.spend:
            take(p.spend / p.outcomes)
        if p.value is not None and p.spend:
            take(p.value / p.spend)
    for c in result.analyzed:
        for arm in c["arms"]:
            take(arm["spend"], arm["outcomes"], arm["secondary"])
            if arm["outcomes"]:
                take(arm["spend"] / arm["outcomes"])
    for a in result.allocations:
        take(a.amount)
    for s in bundle.scopes.values():
        take(s.cap)
    for d in bundle.deliveries + bundle.peer_deliveries:
        take(d.spend, d.impressions, d.clicks)
    for s in bundle.segments:
        take(s["playbacks_at_start"], s["playbacks_at_end"], s["cta_clicks"])
        if s["playbacks_at_start"] and s["cta_clicks"] is not None:
            take(Fraction(100 * s["cta_clicks"], s["playbacks_at_start"]))
    if result.proposed and "estimated_cost_usd" in result.proposed:
        cost = result.proposed["estimated_cost_usd"]
        take(cost, abs(result.unallocated - cost))
    source = " ".join([request.question, bundle.brief or "", media_text]
                      + [x.reason for x in bundle.limits] + [a.copy or "" for a in bundle.ads.values()])
    allowed |= _numbers(source)
    texts = [row.get("rationale", "")]
    for c in parsed.get("comparisons_json", []):
        texts += [c.get("finding") or "", c.get("decision_rule") or ""]
    unknown = sorted(float(x) for x in _numbers(WRITTEN_DATE.sub(" ", " ".join(texts))) - allowed)
    if unknown:
        failures.append(Failure("prose", f"numbers not found in computed values or records: {unknown[:8]}", False))


def check_row(row: dict, bundle: Bundle, result: Result, reading: Reading | None = None, media_text: str = ""):
    """Hard and soft checks of one row against the engine result and the reading; returns the failures."""
    reading = reading or Reading()
    failures = [Failure("reading", p) for p in reading_module.validate(reading, bundle)]
    if row.get("case_id") != bundle.request.case_id:
        failures.append(Failure("contract", "case_id does not match the request"))
    parsed = _parse(row, failures)
    if any(f.check == "contract" for f in failures):
        return failures
    _allocations(bundle, reading, parsed, failures)
    _budget(bundle, row, parsed, failures)
    _metrics(bundle, result, parsed, failures)
    _tests(bundle, reading, row, parsed, failures)
    _citations(bundle, parsed, failures)
    failures += [Failure("test_design", p) for p in rules.test_problems(reading.proposed, bundle)]
    required = {rule_type: note for rule_type, note in rules.covered_notes(reading)}
    if reading.placement:  # approval conditions were judged ad by ad, so no separate exclusion is demanded
        required.pop("rules: exclude_ad", None)
    ruled_out = {(v["ad_id"], v["scope_id"]) for v in reading.placement if v["verdict"] == "does_not_meet"}
    failures += [Failure("eligibility", f"{a.get('ad_variant_id')}@{(a.get('scope') or {}).get('scope_id')}: funded "
                                        f"although it does not meet the approval note")
                 for a in parsed.get("allocations_json", [])
                 if (a.get("ad_variant_id"), (a.get("scope") or {}).get("scope_id")) in ruled_out]
    failures += [Failure("question_rules", p) for p in
                 rules.question_rule_problems(reading, bundle) + rules.shared_cap_problems(reading, bundle)
                 + rules.missing_covered(reading, required)]
    if rules.asks_for_creative(bundle.request.question) and not parsed.get("creative_recommendations_json"):
        failures.append(Failure("creative", "the question asks for a creative change or brief: add a creative "
                                            "entry (ad to start from or null, element, proposed_change, reference, "
                                            "source_id)"))
    if not row.get("rationale", "").strip():
        failures.append(Failure("contract", "empty rationale"))
    _prose(bundle, result, row, parsed, failures, media_text)
    _timestamps(bundle, row, parsed, failures, media_text)
    _claims(bundle, result, row, failures)
    _peer_claims(bundle, row, failures)
    return failures


def check_file(path: Path | str, case_ids) -> list:
    """Output-contract failures of a written CSV: line endings, BOM, header, case ids and JSON cells."""
    failures = []
    data = Path(path).read_bytes()
    if b"\r" in data:
        failures.append(Failure("contract", "file must use LF line endings"))
    if data.startswith(b"\xef\xbb\xbf"):
        failures.append(Failure("contract", "file has a byte order mark"))
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as error:
        return failures + [Failure("contract", f"not UTF-8: {error}")]
    reader = csv.DictReader(io.StringIO(text))
    if reader.fieldnames != COLUMNS:
        failures.append(Failure("contract", f"header {reader.fieldnames} differs from the contract"))
    ids = [r["case_id"] for r in reader]
    wanted = list(case_ids)
    if len(ids) != len(set(ids)) or set(ids) != set(wanted):
        failures.append(Failure("contract", f"rows={len(ids)} expected={len(wanted)}; missing "
                                            f"{sorted(set(wanted) - set(ids))[:5]}, extra "
                                            f"{sorted(set(ids) - set(wanted))[:5]}"))
    return failures
