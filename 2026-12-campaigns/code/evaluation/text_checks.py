"""Text checks on every submitted row, read against its allocations_json. No model calls.

They are literal pattern checks: a row that passes them is not thereby verified.
"""
from __future__ import annotations

import json
import re
from fractions import Fraction

from agent import textcheck

MONEY = textcheck.MONEY
AD = r"ad_\d+"
NEGATED = textcheck.NEGATION
# "<verb> ... $X on ad_N", "<verb> ad_N ... with $X", "ad_N ... receives $X"
AMOUNT_THEN_AD = re.compile(r"\b(?:fund|book|reserve|allocate[sd]?|spend|put|give|assign)\b[^.;]{0,30}?" + MONEY +
                            r"\s+(?:to|on|for|behind)\s+(?:[A-Z][\w-]*\s+){0,2}(" + AD + r")\b", re.I)
AD_THEN_AMOUNT = re.compile(r"\b(?:fund|book|reserve)\s+(?:only\s+)?(" + AD + r")\b[^$.;]{0,60}?\b(?:with|at|for)\s+"
                            r"(?:the\s+)?(?:(?:full|entire|whole)\s+)?" + MONEY, re.I)
AD_RECEIVES = re.compile(r"\b(" + AD + r")\b[^$.;]{0,40}?\b(?:receives|gets|is funded with|is allocated)\s+"
                         r"(?:the\s+)?(?:(?:full|entire)\s+)?" + MONEY, re.I)
NAMED_FUNDED = re.compile(r"(?:^|[.;:]\s+)(?:fund|book|reserve)\s+(?:only\s+)?(" + AD + r")\b|\b(" + AD +
                          r")\b(?:\s+in\s+scope_\d+)?\s+(?:is|was)\s+(?:funded|booked)\b", re.I)


def _clauses(text):
    for sentence in textcheck._sentences(text):
        yield from textcheck._clauses(sentence)


def funding(rationale: str, allocations: list) -> list:
    """Ad ids and dollar amounts the rationale presents as funded must be in allocations_json."""
    paid = {}
    for a in allocations:
        paid.setdefault(a["ad_variant_id"], []).append(Fraction(str(a["allocation_usd"])))
    found = []
    for sentence in textcheck._sentences(rationale):
        for m in NAMED_FUNDED.finditer(sentence):
            ad = m.group(1) or m.group(2)
            if ad not in paid and not NEGATED.search(sentence):
                found.append(f"{ad} is named as funded and has no allocation")
        for pattern, ad_group, money_group in ((AMOUNT_THEN_AD, 2, 1), (AD_THEN_AMOUNT, 1, 2), (AD_RECEIVES, 1, 2)):
            for m in pattern.finditer(sentence):
                ad, said = m.group(ad_group), textcheck._number(m.group(money_group))
                if NEGATED.search(sentence):
                    continue
                if ad not in paid and said > 0:
                    found.append(f"${m.group(money_group)} is said to go to {ad}, which has no allocation")
                elif ad in paid and said not in paid[ad] + [sum(paid[ad])]:
                    found.append(f"{ad} is said to get ${m.group(money_group)}; allocations_json has "
                                 f"${' + $'.join(str(x) for x in paid[ad])}")
    return sorted(set(found))


def texts(row: dict) -> list:
    """Every free-text value of a row, with the field it is in."""
    out = [("rationale", row["rationale"])]
    for c in json.loads(row["comparisons_json"]):
        out += [(f"comparison {c['comparison_id'] or 'proposed'}", c[k]) for k in ("finding", "decision_rule")
                if c.get(k)]
    for item in json.loads(row["creative_recommendations_json"]):
        out.append((f"creative {item.get('ad_variant_id')}", str(item.get("proposed_change") or "")))
    return out


def excluded_live(row: dict, excluded: set) -> list:
    """An ad a rule excludes must not be described as able to go live."""
    found = []
    for field, text in texts(row):
        for clause in _clauses(text):
            for ad in sorted(excluded & set(textcheck.AD.findall(clause))):
                if re.search(textcheck.LIVE, clause, re.I) and not NEGATED.search(clause) \
                        and set(textcheck.AD.findall(clause)) <= excluded:
                    found.append(f"{ad} is excluded and {field} says it can go live: {clause[:100]}")
    return found


def pending_as_settled(row: dict, pending: set) -> list:
    """A pending result must not be called settled or zero."""
    found = []
    for field, text in texts(row):
        for clause in _clauses(text):
            about = set(textcheck.AD.findall(clause))
            if not (about and about <= pending) and not re.search(r"\bpending\b", clause, re.I):
                continue
            said = re.search(r"\b(?:is|are|was|were|has|have|as)\s+(?:been\s+)?settled\b|\bzero\b|"
                             r"(?<![\d.$])\b0 (?:settled|confirmed|qualifying|fulfilled|outcomes|orders)\b",
                             clause, re.I)
            if said and not NEGATED.search(clause):
                found.append(f"a pending result is called settled or zero in {field}: {clause[:100]}")
    return found
