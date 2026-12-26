"""Code checks on one piece of text against what code decided. Used to accept or refuse rewritten text.

Deliberately narrow and literal: numbers, dates, ids and timestamps must be in the facts, and plain statements
about funding, the unallocated amount, the secondary limit and pending results must match the result.
"""
from __future__ import annotations

import re
from fractions import Fraction

from . import checks

ID = re.compile(r"\b(?:ad|scope|delivery|outcome-report|secondary-report|ad-limit|ab-test|case|campaign|"
                r"video-segment)[_-]\d+\b")
AD = re.compile(r"\bad_\d+\b")
ISO = re.compile(r"\b\d{4}-\d{2}-\d{2}\b")
MONTHS = "jan feb mar apr may jun jul aug sep oct nov dec".split()
NEGATION = re.compile(r"\b(not|no|never|cannot|neither|nor|without|unless|until|if|once|after|would|could|whether)\b|"
                      r"n't\b", re.I)
FUND = r"\b(?:fund|funds|funding|book|books|booking|reserve|reserves|allocate|allocates|go live with|launch)\b"
CHOSEN = (r"\b(?:is|was)\s+(?:funded|booked|reserved|allocated|the (?:funded|bookable|rollout-ready)\b)|"
          r"\b(?:receives|gets)\s+(?:the\s+)?(?:full\s+)?(?:\$|USD)\s?[1-9]")
LIVE = r"\b(?:can go live|go live today|is ready to (?:go live|book|launch)|can be booked|is bookable)\b"
MONEY = r"(?:\$|USD\s?)(\d[\d,]*(?:\.\d+)?)(?![\d,]|\.\d)(?!\s*(?:per|a|/|cost|CPO|each)\b)"


def _number(text) -> Fraction:
    return Fraction(text.replace(",", "").rstrip("."))


def _sentences(text):
    return [s for s in re.split(r"(?<=[.?!])\s+(?=[A-Z$\"'(]|(?:ad|arm|scope)_)|;\s+", text) if s.strip()]


def _clauses(sentence):
    return re.split(r",\s+(?=(?:and|but|while|whereas|although|though)\b)|\s+(?:but|while|whereas)\s+", sentence)


def _written_dates(text):
    found = set()
    for m in checks.WRITTEN_DATE.finditer(text):
        words = re.findall(r"[A-Za-z]+|\d+", m.group(0))
        month = next((MONTHS.index(w[:3].lower()) + 1 for w in words if w[:3].lower() in MONTHS), None)
        day = next((int(w) for w in words if w.isdigit() and len(w) <= 2), None)
        if month and day:
            found.add((month, day))
    return found


def _strip(text):
    """Text without ids, dates, timestamps and arm names, so that only real quantities are left."""
    for pattern in (ID, ISO, checks.WRITTEN_DATE, checks.STAMP, re.compile(r"\barm_\d+\b")):
        text = pattern.sub(" ", text)
    return text


def problems(text: str, bundle, result, facts: str, about: str | None = None, numbers: bool = True) -> list:
    """`about` is the ad a creative suggestion belongs to: its text may name no id at all.

    `numbers=False` leaves the number rule out. It is for first-pass text: checks.py has already judged its numbers,
    and allows figures derived from the records, which this stricter rule would refuse.
    """
    found = []
    request = bundle.request

    known = checks._numbers(facts) | {Fraction(0), Fraction(1), Fraction(2)}
    known |= {checks.round2(x) for x in known}
    unknown = sorted(float(x) for x in checks._numbers(_strip(text)) - known)
    if unknown and numbers:
        found.append(f"numbers not in the facts: {unknown[:5]}")

    ids = bundle.source_ids()
    bad = sorted({i for i in ID.findall(text) if i not in ids and i not in facts})
    if bad:
        found.append(f"ids outside the case or after as_of: {bad[:5]}")

    bad = sorted(d for d in set(ISO.findall(text)) if d not in facts)
    if bad:
        found.append(f"dates not in the facts: {bad[:4]}")
    seen = {(int(d[5:7]), int(d[8:10])) for d in ISO.findall(facts)} | _written_dates(facts)
    bad = sorted(_written_dates(text) - seen)
    if bad:
        found.append(f"written dates not in the facts (month, day): {bad[:4]}")

    edges = checks._stamps(facts) + [s[k] / 1000 for s in bundle.segments
                                     for k in ("segment_start_ms", "segment_end_ms")]
    bad = [s for s in checks._stamps(text) if not any(abs(s - e) <= 1.0 for e in edges)]
    if bad:
        found.append(f"timestamps not in the facts: {bad[:4]}")

    funded = {}
    for a in result.allocations:
        funded.setdefault(a.ad_id, set()).add(Fraction(a.amount))
    pairs = {}
    for p in result.pairs:
        pairs.setdefault(p.ad_id, []).append(p)
    fully_funded = {ad for ad, ps in pairs.items()
                    if all(any((a.ad_id, a.scope_id) == (p.ad_id, p.scope_id) for a in result.allocations)
                           for p in ps)}

    if about in pairs and about not in funded:
        for sentence in _sentences(text):
            named = set(AD.findall(sentence))
            if re.search(LIVE, sentence, re.I) and not NEGATION.search(sentence) and (not named or named == {about}):
                found.append(f"{about} has no allocation but the text says it can go live: {sentence[:120]}")

    for sentence in _sentences(text):
        for clause in _clauses(sentence):
            ads = sorted(set(AD.findall(clause)))
            for ad in ads:
                unfunded = ad in pairs and ad not in funded and not NEGATION.search(clause)
                testing = re.search(r"\b(test|trial|experiment|arm)\b", clause, re.I)
                if unfunded and (re.search(FUND + r"\s+(?:the\s+|only\s+)?" + ad + r"\b", clause, re.I)
                                 or (not testing and re.search(
                                     FUND + r"\s+(?:the\s+)?(?:[\w-]+\s+){0,3}\(?" + ad + r"\b", clause, re.I))
                                 or re.search(r"\b(?:allocat\w+|give|assign|spend|put)\b[^.]{0,30}?" + MONEY +
                                              r"\s+(?:to|for|on|behind)\s+" + ad + r"\b", clause, re.I)
                                 or re.search(ad + r"\b(?:\s*\([^)]*\))?\s+(?:" + CHOSEN + r")", clause, re.I)
                                 or re.search(ad + r"\b[^,.;]{0,40}" + LIVE, clause, re.I)):
                    found.append(f"{ad} is described as funded but has no allocation: {clause[:120]}")
                m = re.search(FUND + r"\s+" + ad + r"\b[^$.]{0,60}?" + MONEY, clause, re.I)
                if m and ad in funded and not NEGATION.search(clause[:m.end()]):
                    amounts = funded[ad] | {sum(funded[ad])}
                    if _number(m.group(1)) not in amounts:
                        found.append(f"{ad} is said to get ${m.group(1)}: {clause[:120]}")
                if ad in fully_funded and re.search(
                        ad + r"\b[^,.;]{0,50}\b(?:is|was|remains|stays)\s+(?:excluded|not funded|not booked|"
                             r"unfunded)\b", clause, re.I):
                    found.append(f"{ad} is funded but described as excluded or unfunded: {clause[:120]}")
            if len(ads) == 1 and ads[0] in pairs:
                ad, ps = ads[0], pairs[ads[0]]
                about_limit = re.search(r"\blimit\b|\bceiling\b|\brate\b", clause, re.I)
                meets = re.search(r"\b(meets?|within|satisf(?:y|ies)|passes|clears|under)\b", clause, re.I)
                fails = re.search(r"\b(exceeds?|fails?|breaches?|misses|over)\b[^.]{0,40}\b(limit|ceiling)\b",
                                  clause, re.I)
                if about_limit and meets and not NEGATION.search(clause) and not fails \
                        and not re.search(r"\b(null|pending|unknown)\b", clause, re.I):
                    if all(p.meets_limit is not True for p in ps):
                        found.append(f"{ad} is said to meet the limit and does not (or it is pending): {clause[:120]}")
                if fails and not NEGATION.search(clause) and all(p.meets_limit is True for p in ps):
                    found.append(f"{ad} is said to fail the limit and meets it: {clause[:120]}")
                if all(p.status == "pending" for p in ps) and re.search(r"\b(settled|confirmed)\b|\bzero\b", clause,
                                                                        re.I) and not NEGATION.search(clause):
                    if not re.search(r"pending", clause, re.I):
                        found.append(f"{ad} is pending but described as settled or zero: {clause[:120]}")

        left = result.unallocated
        for pattern in checks.UNALLOCATED_CLAIMS + [
                re.compile(r"(?:leav\w+|with)\s+" + MONEY + r"\s+(?:unallocated|unspent)", re.I),
                re.compile(MONEY + r"\s+(?:(?:is|remains|stays)\s+)?(?:unspent|left over)", re.I)]:
            for m in pattern.finditer(sentence):
                if _number(m.group(1)) != left and not NEGATION.search(sentence[:m.start()]):
                    found.append(f"unallocated is {float(left)}, text says {m.group(1)}: {sentence[:120]}")
        if left > 0 and re.search(r"\b(no (?:budget|money) (?:remains|is left)|nothing (?:is )?(?:left )?unallocated|"
                                  r"(?:entire|full|whole) budget (?:is )?(?:allocated|used)|budget is fully "
                                  r"allocated)\b", sentence, re.I):
            found.append(f"${float(left)} is unallocated but the text says none is: {sentence[:120]}")
        if not result.allocations and re.match(r"\s*(?:fund|book|reserve)\b(?!\s+(?:no|nothing))", sentence, re.I) \
                and not re.search(r"\b(test|trial|experiment)\b", sentence, re.I):
            found.append(f"nothing is funded but the text says to fund: {sentence[:120]}")
    return found


def excluded_ads(result) -> set:
    """Ads that a rule excludes in every scope they appear in."""
    pairs = {}
    for p in result.pairs:
        pairs.setdefault(p.ad_id, []).append(p.blocked == "excluded by rule")
    return {ad for ad, excluded in pairs.items() if all(excluded)}


# what a creative suggestion for an excluded ad says instead of proposing a change
EXCLUDED_NOTE = "is excluded by a rule and is not funded, so no change to it is proposed here."


def about_excluded(creative: list, comparisons: list, excluded: set) -> list:
    """Creative suggestions and proposed tests that are about an excluded ad: ("creative", index) or ("test", ad)."""
    found = [("creative", i) for i, item in enumerate(creative) if item.get("ad_variant_id") in excluded
             and item.get("proposed_change") != f"{item['ad_variant_id']} {EXCLUDED_NOTE}"]
    for c in comparisons:
        if c["status"] == "proposed":
            found += [("test", ad) for ad in sorted(excluded & set(AD.findall(" ".join(c["arms"]))))]
    return found
