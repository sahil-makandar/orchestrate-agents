"""General rules code decides, so the model cannot argue them away.

1. Peer comparability: a peer result is a benchmark only when goal, audience and measurement window all match.
2. Creative requests: when the question asks for a creative change or brief, a recommendation is required.
3. Test designs: two arms that can actually be delivered. A what-if calculation on existing results is not a test.
"""
from __future__ import annotations

import re
from fractions import Fraction

from .data import Bundle


def _norm(text) -> str:
    return re.sub(r"\W+", " ", str(text or "").lower()).strip()


# ---------- peers ----------
def peer_comparability(bundle: Bundle) -> dict:
    """ad_id -> {"comparable": bool, "differs": [reasons]}. Comparable only if one delivery matches all three.

    goal:     the peer reports the client's success event
    audience: same audience description, region, placement, operating system and age band as an eligible scope
    window:   same secondary metric over the same number of days, delivered on a day the client also ran there
    """
    request = bundle.request
    eligible = bundle.eligible_scopes()
    client = [(d, eligible[d.scope_id]) for d in bundle.deliveries if d.scope_id in eligible]
    verdicts = {}
    for delivery in bundle.peer_deliveries:
        peer = bundle.peer_scopes[delivery.scope_id]
        differs = []
        if not any(r.name == request.success_event for r in delivery.outcomes):
            differs.append("goal: it does not report the client's success event")
        matched = [d for d, s in client if (_norm(s.audience), s.region, s.channel, s.os, s.age_band) ==
                   (_norm(peer.audience), peer.region, peer.channel, peer.os, peer.age_band)]
        if not matched:
            differs.append("audience: audience, region or placement differ from every eligible client scope")
        mine = {r.window_days for d in matched or [d for d, _ in client] for r in d.secondaries
                if r.name == request.secondary_metric}
        theirs = {r.window_days for r in delivery.secondaries if r.name == request.secondary_metric}
        if not theirs & mine:
            differs.append("measurement window: it has no matching secondary review window")
        elif matched and delivery.date not in {d.date for d in matched}:
            differs.append("measurement window: it ran on different dates")
        current = verdicts.get(delivery.ad_id)
        if current is None or (not current["comparable"] and len(differs) < len(current["differs"])):
            verdicts[delivery.ad_id] = {"comparable": not differs, "differs": differs}
    return verdicts


PEER_TARGET = re.compile(r"Can we use (.+?) to set an engagement target", re.I)


def peer_target_answer(bundle: Bundle) -> str | None:
    """One plain sentence answering "can we use <peer> to set a target?" from the comparability decision."""
    match = PEER_TARGET.search(bundle.request.question)
    if not match:
        return None
    brand = match.group(1).strip()
    verdicts = peer_comparability(bundle)
    mine = [verdicts[a.ad_id] for a in bundle.ads.values()
            if a.source == "peer" and a.brand.lower() == brand.lower() and a.ad_id in verdicts]
    if not mine:
        return f"No, do not set an engagement target from {brand}: there is no delivery of theirs to compare."
    if any(v["comparable"] for v in mine):
        return f"{brand} matches this campaign's goal, audience and measurement window, so it can serve as a reference."
    differs = [d.split(":")[0] for d in min(mine, key=lambda v: len(v["differs"]))["differs"]]
    listed = differs[0] if len(differs) == 1 else ", ".join(differs[:-1]) + " and " + differs[-1]
    return f"No, do not set an engagement target from {brand}: it differs from this campaign in {listed}."


# ---------- creative requests ----------
ASKS = [re.compile(p, re.I) for p in (
    r"\b(propose|recommend|design|suggest|draft|sketch|specify)\b[^.?!]{0,80}\b(edit|test|a/b|creative|opening|"
    r"follow-up|brief|line|wording|sentence|idea|rerun|comparison)\b",
    r"\btest slot\b|\bbuy the\b[^.?!]{0,60}\btest\b",
    r"\bhow would you test\b|\bwhat to test next\b|\bwould you change\b|\bchange the client could\b",
    r"\bneeds a brief\b|\bwhat should the ad say\b|\btestable sentence\b|\b(next|useful) (edit|test)\b|"
    r"\bclean next\b|\bwants a\b[^.?!]{0,60}\btest\b",
    r"\b(keep visible|must survive|survive a refresh|carry over|need to retain|must be retained|should stay|"
    r"must be displayed|cue belongs|bring into the opening)\b|\bwhat\b[^.?!]{0,40}\bretain\b",
)]
CONDITIONAL = re.compile(r"\bonly if\b|\bonly when\b", re.I)


def asks_for_creative(question: str) -> bool:
    """True when some sentence asks for a creative change, brief or test. Conditional requests do not count."""
    return any(not CONDITIONAL.search(sentence) and any(p.search(sentence) for p in ASKS)
               for sentence in re.split(r"(?<=[.?!])\s+", question or ""))


# ---------- test designs ----------
ELEMENT = re.compile(r"copy|caption|line|sentence|word|headline|title|text|message|instruction|prompt|cue|opening|shot|"
                     r"scene|frame|framing|video|image|still|photo|visual|overlay|audio|voice|cta|button|offer|creative|"
                     r"format|attachment|demo|screen|cut|hook|thumbnail|layout|colou?r|background|product|cup|shown|"
                     r"sequence|edit|placement|audience|landing|destination|language|claim|check", re.I)
WHAT_IF = re.compile(r"what[- ]?if|hypothetical|scenario|recalculat|calculation|simulat|sensitivity|"
                     r"same (reviewed )?(sample|cohort)", re.I)


def arm_label(arm: dict) -> str:
    base = arm.get("ad_id") or "new creative"
    change = (arm.get("change") or "").strip()
    return f"{str(arm.get('label') or '').strip(' /')}: {base}" + (f" with {change}" if change else " as delivered")


def test_problems(design: dict | None, bundle: Bundle) -> list:
    """Problems with a proposed test. `arm_specs` (from the model) are checked arm by arm when present."""
    if not design:
        return []
    problems = []
    arms = [str(a).strip() for a in design.get("arms") or []]
    varied = [str(v) for v in design.get("varied") or []]
    if len(arms) != 2 or len({_norm(a) for a in arms}) != 2:
        problems.append("a test needs exactly two different arms")
    specs = design.get("arm_specs")
    if specs is not None:
        for spec in specs:
            ad = bundle.ads.get(spec.get("ad_id"))
            if spec.get("ad_id") and (ad is None or ad.source != "campaign"):
                problems.append(f"arm {spec.get('label')!r}: {spec.get('ad_id')} is not a client ad that can be run")
            if not spec.get("ad_id") and not (spec.get("change") or "").strip():
                problems.append(f"arm {spec.get('label')!r}: give a client ad id or describe the creative to make")
        if len({(s.get("ad_id"), _norm(s.get("change"))) for s in specs}) < 2:
            problems.append("the two arms would deliver the same creative")
    if not varied or not any(ELEMENT.search(v) for v in varied):
        problems.append(f"varied {varied} names nothing a viewer or delivery could differ in")
    if any(WHAT_IF.search(t) for t in arms + varied):
        problems.append("this is a what-if calculation on existing results, not a test that can be delivered")
    return problems


# ---------- rules the question states, which the reading must apply ----------
PROJECTION = re.compile(r"multiply by the qualifying outcomes|by multiplying its reservation price|project whole|"
                        r"round(ing)? (the projected count )?down", re.I)
INDIVISIBLE = re.compile(r"no partial blocks|one complete block|full-budget alternatives", re.I)
ONE_BOOKING = re.compile(r"at most one complete block|use at most one|book one complete block", re.I)


def _said(question: str, pattern) -> str:
    return " ".join(s for s in re.split(r"(?<=[.?!])\s+", question) if pattern.search(s))


def question_rule_problems(reading, bundle: Bundle) -> list:
    """The question asks for a projection, whole bookings or a single booking and the reading does not apply it."""
    question, case_id = bundle.request.question, bundle.request.case_id
    problems = []
    if PROJECTION.search(question) and not reading.projection:
        problems.append(f'the question says: "{_said(question, PROJECTION)}" Apply it: set projection to '
                        f'{{"source_id": "{case_id}", "reason": ...}}')
    if INDIVISIBLE.search(question):
        eligible = bundle.eligible_scopes()
        marked = {(x.get("scope_id"), x.get("ad_id")) for x in reading.limits if x.get("indivisible")}
        blocks = sorted({(d.scope_id, d.ad_id) for d in bundle.deliveries if d.scope_id in eligible
                         and any(x.max_spend is not None for x in bundle.active_limits(d.scope_id, d.ad_id)[-1:])})
        missing = [(s, a) for s, a in blocks if (s, a) not in marked]
        if missing:
            ids = ", ".join(f"{a} in {s} ({bundle.active_limits(s, a)[-1].limit_id})" for s, a in missing)
            problems.append(f'the question says: "{_said(question, INDIVISIBLE)}" Apply it: add a limits entry with '
                            f'indivisible=true, citing the limit, for: {ids}')
    if ONE_BOOKING.search(question) and not reading.rule("max_one_booking"):
        problems.append(f'the question says: "{_said(question, ONE_BOOKING)}" Apply it: add the rule max_one_booking '
                        f'with source_id "{case_id}"')
    return problems


# ---------- a cap shared by several ads, stated in the question ----------
SHARED = re.compile(r"The shared cap covers (ad_\d+) and (ad_\d+) together", re.I)
CAP_DATE = re.compile(r"shared cap published and effective on (\d{4}-\d\d-\d\d) (?:was|is) \$(\d+(?:\.\d+)?)", re.I)


def shared_cap(question: str, as_of: str):
    """(dollars, [ad ids]) for the latest stated shared cap effective by as_of, or None."""
    covers = SHARED.search(question)
    dated = [(day, Fraction(amount)) for day, amount in CAP_DATE.findall(question) if day <= as_of]
    if not covers or not dated:
        return None
    return max(dated)[1], list(covers.groups())


def shared_cap_problems(reading, bundle: Bundle) -> list:
    stated = shared_cap(bundle.request.question, bundle.request.as_of)
    if not stated:
        return []
    usd, ads = stated
    said = _said(bundle.request.question, re.compile(r"shared cap", re.I))
    applied = [r.get("params") or {} for r in reading.rule("shared_cap")]
    if any(Fraction(str(p.get("usd"))) == usd and set(p.get("ad_ids") or []) == set(ads) for p in applied):
        return []
    return [f'the question says: "{said}" Apply it: add the key "shared_cap": {{"usd": <the cap in force>, "ad_ids": '
            f'[<the ads it covers>], "source_id": "{bundle.request.case_id}", "reason": ...}}. The cap in force is the '
            f'latest one published and effective on or before {bundle.request.as_of}']


# ---------- unapplied notes the vocabulary already covers ----------
# (rule type to use, words in the note, is it already in the reading)
COVERED = [
    ("projection", r"project|multiply|round(ed|ing)? down", lambda r: bool(r.projection)),
    ("limits[].indivisible", r"indivisible|no partial|complete block|whole block",
     lambda r: any(x.get("indivisible") for x in r.limits)),
    ("shared_cap", r"shared cap|shared[ _](spend|budget|ceiling|limit)|cap enforcement",
     lambda r: bool(r.rule("shared_cap"))),
    ("rules: max_one_booking", r"at most one|only one (booking|block)|one booking", lambda r: bool(r.rule("max_one_booking"))),
    ("rules: exclude_ad", r"exclu|must (show|use|display|be shown)|placement (approval|requirement)|artwork|"
                          r"creative[ _](placement|requirement|clearance)", lambda r: bool(r.rule("exclude_ad"))),
    ("rules: min_confirmed_outcomes", r"(minimum|at least)[ _\w]*(confirmed|outcomes)",
     lambda r: bool(r.rule("min_confirmed_outcomes"))),
]


# wording about what an ad shows or says; an exclusion is only demanded for a note like this
ABOUT_AD = re.compile(r"creative|artwork|footage|video|image|\bstill\b|\bcover\b|caption|button|\bCTA\b|\bSKU\b|"
                      r"clearance|placement (approval|requirement)|must (show|use|display|be shown)", re.I)


def _about_ad(note, text: str) -> bool:
    """A note taken from a report or delivery is evidence about results, not a condition on an ad."""
    return str(note.get("source_id", "")).startswith(("ad-limit", "case_", "ad_")) and bool(ABOUT_AD.search(text))


def covered_notes(reading) -> list:
    """(rule type, note) for notes that one of the existing fields can express."""
    found = []
    for note in reading.unapplied_notes:
        text = f"{note.get('rule_needed', '')} {note.get('quote', '')}".replace("_", " ")
        for rule_type, words, _ in COVERED:
            if re.search(words, text, re.I) and (rule_type != "rules: exclude_ad" or _about_ad(note, text)):
                found.append((rule_type, note))
                break
    return found


def missing_covered(reading, required: dict) -> list:
    """`required` = {rule type: note} gathered over the repair rounds; dropping a note does not satisfy it."""
    problems = []
    for rule_type, _, present in COVERED:
        if rule_type in required and not present(reading):
            note = required[rule_type]
            problems.append(f'the rule you listed as unapplied ({note.get("rule_needed")}, {note.get("source_id")}: '
                            f'"{note.get("quote")}") is covered by the vocabulary. Apply it with {rule_type}, citing '
                            f'{note.get("source_id")}')
    return problems
