"""Approval notes on current ad limits ("the still must show ...") checked ad by ad.

One call per ad and placement, from the ad's copy, button and cached media description; no media calls. For a video
only the scenes that actually played in that scope are offered. A verdict counts only when both quotes (the note's
condition and the creative detail) are found word for word. Anything else is `cannot_tell`: the ad is flagged,
never excluded.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import schema as schema_module, tools
from .data import Bundle
from .llm import InvalidResponse
from .media import parse_json
from .reading import Reading

PROMPT = Path(__file__).with_name("prompts") / "placement_v2.txt"
VERSION = "placement-v2"
COMPARE_PROMPT = Path(__file__).with_name("prompts") / "placement_compare_v1.txt"
COMPARE_VERSION = "placement-compare-v1"
VERDICTS = ["meets", "does_not_meet", "cannot_tell", "no_condition"]
# a note that clears keeping only part of the image: a text description cannot say what the crop removes
CROP = re.compile(r"top \d+% of (its|the) height", re.I)
UNCROPPABLE = re.compile(r"must run in full", re.I)
ONE_IMAGE = re.compile(r"accepts exactly one image", re.I)
# wording that marks a limit reason as an approval condition on what may be shown
NOTE = re.compile(
    r"trafficking handoff|same placement sign-off|must (show|explicitly use)|artwork must|only cleared render|"
    r"paid unit accepts|placement (is for|requires)|slot (requires|needs|is cleared)|is cleared only|Talent window|"
    r"cleared for this|only approved presentation|Inventory confirmed|Swipe inventory|consideration page uses|"
    r"This (awareness placement|direct-booking flight)|Provider-monitoring follow-up only|mobile video clearance|"
    r"can safely show|pickup card must", re.I)


def noted_pairs(bundle: Bundle) -> dict:
    """(scope_id, ad_id) -> the limit whose note applies. An ad without its own takes its scope's note."""
    eligible = bundle.eligible_scopes()
    pairs = sorted({(d.scope_id, d.ad_id) for d in bundle.deliveries if d.scope_id in eligible
                    and d.ad_id in bundle.ads and bundle.ads[d.ad_id].source == "campaign"})
    own = {}
    for pair in pairs:
        limit = bundle.active_limits(*pair)[-1:]
        if limit and NOTE.search(limit[0].reason):
            own[pair] = limit[0]
    by_scope = {scope: limit for (scope, _), limit in own.items()}
    return {pair: own.get(pair) or by_scope[pair[0]] for pair in pairs if pair[0] in by_scope}


def creative_text(bundle: Bundle, media: dict, scope_id: str, ad_id: str) -> str:
    """What the viewer got: copy, button and the described attachment, limited to the footage that played."""
    ad = bundle.ads[ad_id]
    lines = [f"ad copy: {ad.copy or '(none)'}", f"button: {ad.cta or '(none)'}"]
    record = media.get(ad.media_path)
    if not ad.media_path:
        return "\n".join(lines + ["attachment: none (text only)"])
    if not record:
        return "\n".join(lines + ["attachment: present, not described"])
    description = record["description"]
    if record["kind"] != "video":
        lines.append(f"attachment: {len(description.get('slides', []))} image(s)")
        for slide in description.get("slides", []):
            parts = [slide.get("visual"), slide.get("camera_framing"), slide.get("setting"),
                     slide.get("product_visibility"), "text shown: " + "; ".join(slide.get("on_screen_text") or [])]
            lines.append(f"image {slide.get('index')}: " + " | ".join(str(x) for x in parts if x))
        return "\n".join(lines)
    deliveries = {d.delivery_id for d in bundle.deliveries if (d.scope_id, d.ad_id) == (scope_id, ad_id)}
    windows = sorted({(s["segment_start_ms"] / 1000, s["segment_end_ms"] / 1000) for s in bundle.segments
                      if s["delivery_id"] in deliveries})
    start, end = (windows[0][0], windows[-1][1]) if windows else (0.0, float(record.get("duration_s") or 1e9))
    lines.append(f"attachment: video, {record.get('duration_s', 0):.1f}s long; played here: "
                 + (f"{start:.1f}s to {end:.1f}s" if windows else "no playback windows recorded, whole file"))
    seconds = lambda stamp: int(stamp.split(":")[0]) * 60 + float(stamp.split(":")[1])
    for scene in description.get("scenes", []):
        if windows and (seconds(scene["end"]) <= start or seconds(scene["start"]) >= end):
            continue  # this scene never reached the viewer
        parts = [scene.get("visual"), scene.get("camera_framing"), scene.get("setting"), scene.get("people"),
                 scene.get("product_visibility"), "text shown: " + "; ".join(scene.get("on_screen_text") or []),
                 "spoken: " + str(scene.get("speech") or "")]
        lines.append(f"played scene {scene['start']}-{scene['end']}: " + " | ".join(str(x) for x in parts if x))
    return "\n".join(lines)


def image_count_verdict(bundle: Bundle, limit, media: dict, ad_id: str) -> dict | None:
    """A note that accepts exactly one image is decided by counting the attached images, without a model."""
    stated = ONE_IMAGE.search(limit.reason)
    record = media.get(bundle.ads[ad_id].media_path)
    if not stated or not record or record["kind"] == "video":
        return None
    count = len(record["description"].get("slides", []))
    if count <= 1:
        return None
    return {"verdict": "does_not_meet", "note_quote": stated.group(0), "creative_quote": f"attachment: {count} image(s)",
            "reason": f"{count} images are attached and the paid unit accepts exactly one", "model": "code",
            "counted": True}


def schema() -> dict:
    fields = {"verdict": {"type": "string", "enum": VERDICTS}, "note_quote": {"type": "string"},
              "creative_quote": {"type": "string"}, "reason": {"type": "string"}}
    return {"type": "object", "additionalProperties": False, "required": list(fields), "properties": fields}


def messages(bundle: Bundle, limit, creative: str) -> list:
    request = bundle.request
    text = "\n".join(["QUESTION", tools.data("question", request.case_id, request.question), "", "APPROVAL NOTE",
                      tools.data("limit_reason", limit.limit_id, limit.reason), "", "CREATIVE",
                      tools.data("creative", "served", creative)])
    return [{"role": "system", "content": PROMPT.read_text(encoding="utf-8")}, {"role": "user", "content": text}]


def _flat(text) -> str:
    return " ".join(re.findall(r"\w+", str(text).lower()))


def _found(quote, source) -> bool:
    """Every part of the quote is word for word in the source. Models often join two lines of it into one quote."""
    parts = re.split(r"\n|\||\.\.\.|…|;|(?=\b(?:ad copy|button|attachment|text shown)\s*:)"
                     r"|(?=\bplayed scene\b)|(?=\bimage \d+\s*:)", str(quote))
    parts = [p for p in (_flat(x) for x in parts) if p]
    flat = _flat(source)
    return bool(parts) and len("".join(parts)) >= 4 and all(p in flat for p in parts)


def verified(value: dict, note: str, creative: str) -> dict:
    """A yes or no stands only when both quotes are really there."""
    out = dict(value)
    if out["verdict"] in ("meets", "does_not_meet"):
        for key, source in (("note_quote", note), ("creative_quote", creative)):
            if not _found(out.get(key), source):
                out.update(verdict="cannot_tell", unverified=f"{key} not found in the source")
                break
    return out


def crop_cleared(bundle: Bundle, limit) -> bool:
    return bool(CROP.search(limit.reason)) and not UNCROPPABLE.search(bundle.request.question)


def compare_schema(ad_ids) -> dict:
    fields = {"ad_id": {"type": "string", "enum": sorted(set(ad_ids))},
              "verdict": {"type": "string", "enum": ["meets", "does_not_meet", "cannot_tell"]},
              "note_quote": {"type": "string"}, "creative_quote": {"type": "string"}, "reason": {"type": "string"}}
    ad = {"type": "object", "additionalProperties": False, "required": list(fields), "properties": fields}
    return {"type": "object", "additionalProperties": False, "required": ["ads"],
            "properties": {"ads": {"type": "array", "items": ad}}}


def compare_messages(bundle: Bundle, noted: dict, media: dict, scope_id: str, ad_ids: list) -> list:
    request = bundle.request
    lines = ["QUESTION", tools.data("question", request.case_id, request.question), "", "APPROVAL NOTE"]
    notes = {noted[(scope_id, a)].limit_id: noted[(scope_id, a)].reason for a in ad_ids}
    lines += [tools.data("limit_reason", limit_id, reason) for limit_id, reason in notes.items()]
    for ad_id in ad_ids:
        lines += ["", f"AD {ad_id}", tools.data("creative", ad_id, creative_text(bundle, media, scope_id, ad_id))]
    return [{"role": "system", "content": COMPARE_PROMPT.read_text(encoding="utf-8")},
            {"role": "user", "content": "\n".join(lines)}]


def _side_by_side(router, bundle: Bundle, media: dict, found: list):
    """When every ad in a placement was rejected, look once more at all of them together.

    Only an ad this call also rejects stays excluded. No usable answer means nothing is confirmed.
    """
    noted = noted_pairs(bundle)
    for scope_id in sorted({v["scope_id"] for v in found}):
        group = [v for v in found if v["scope_id"] == scope_id]
        if not all(v["verdict"] == "does_not_meet" and not v.get("counted") for v in group):
            continue
        ad_ids = [v["ad_id"] for v in group]
        wanted = compare_schema(ad_ids)

        def validate(text):
            value = parse_json(text)
            problems = schema_module.check(value, wanted)
            if problems:
                raise ValueError("; ".join(problems[:3]))
            return value

        reply, broken = None, None
        for _ in range(2):
            try:
                reply = router.call(compare_messages(bundle, noted, media, scope_id, ad_ids),
                                    case_id=bundle.request.case_id, purpose="placement", prompt_version=COMPARE_VERSION,
                                    schema=wanted, validate=validate, max_tokens=12000, spread=False, max_attempts=5,
                                    exclude=broken, extra_by_provider={"groq": {"reasoning_effort": "medium"}})
                break
            except InvalidResponse as error:
                broken = error.model
        answers = {a["ad_id"]: a for a in (reply["value"]["ads"] if reply else [])}
        for v in group:
            answer = answers.get(v["ad_id"], {"verdict": "cannot_tell", "note_quote": "", "creative_quote": "",
                                              "reason": "no usable side-by-side answer"})
            again = verified(answer, noted[(scope_id, v["ad_id"])].reason,
                             creative_text(bundle, media, scope_id, v["ad_id"]))
            v["compared"] = {"verdict": again["verdict"], "reason": again.get("reason"),
                             "model": reply and reply["model"]}
            if again["verdict"] != "does_not_meet":
                v.update(verdict=again["verdict"], overturned=True, note_quote=again.get("note_quote", ""),
                         creative_quote=again.get("creative_quote", ""), reason=again.get("reason", ""))


def check(router, bundle: Bundle, media: dict) -> list:
    """One verdict per noted (scope, ad). Raises ProviderError / LLMError / BudgetExceeded like any call."""
    wanted = schema()

    def validate(text):
        value = parse_json(text)
        problems = schema_module.check(value, wanted)
        if problems:
            raise ValueError("; ".join(problems[:3]))
        return value

    def ask(request, broken=None):
        return router.call(request, case_id=bundle.request.case_id, purpose="placement", prompt_version=VERSION,
                           schema=wanted, validate=validate, max_tokens=6000, spread=False, max_attempts=5,
                           exclude=broken, extra_by_provider={"groq": {"reasoning_effort": "medium"}})

    found = []
    for (scope_id, ad_id), limit in noted_pairs(bundle).items():
        counted = image_count_verdict(bundle, limit, media, ad_id)
        if counted:
            found.append(dict(counted, scope_id=scope_id, ad_id=ad_id, limit_id=limit.limit_id))
            continue
        creative = creative_text(bundle, media, scope_id, ad_id)
        request = messages(bundle, limit, creative)
        try:
            reply = ask(request)
        except InvalidResponse as error:  # unusable reply: one more try on a different model
            reply = ask(request, error.model)
        verdict = dict(verified(reply["value"], limit.reason, creative), model=reply["model"])
        if verdict["verdict"] == "does_not_meet" and crop_cleared(bundle, limit):
            verdict.update(verdict="cannot_tell", crop_cleared=True)  # it can only be flagged
        if verdict["verdict"] == "does_not_meet":  # an exclusion needs a second model to agree
            try:
                other = ask(request, reply["model"])
            except InvalidResponse:
                other = None
            second = verified(other["value"], limit.reason, creative) if other else {"verdict": "cannot_tell"}
            verdict["second_opinion"] = {"verdict": second["verdict"], "model": other and other["model"],
                                         "reason": second.get("reason")}
            if second["verdict"] != "does_not_meet":
                verdict.update(verdict="cannot_tell", disputed=True)
        found.append(dict(verdict, scope_id=scope_id, ad_id=ad_id, limit_id=limit.limit_id))
    _side_by_side(router, bundle, media, found)
    return found


def apply(reading: Reading, verdicts: list, bundle: Bundle) -> list:
    """Puts the verdicts into the reading. Returns flags: ads that could not be judged and disagreements.

    The per-ad check decides what an approval note rules out, so it replaces any exclusion the reading itself
    took from those notes. Exclusions the reading took from the question stay.
    """
    if not verdicts:
        return []
    notes = {limit.limit_id for limit in bundle.limits if NOTE.search(limit.reason)}
    earlier = {(r.get("params") or {}).get("ad_id") for r in reading.rules
               if r.get("type") == "exclude_ad" and r.get("source_id") in notes}
    reading.rules = [r for r in reading.rules
                     if not (r.get("type") == "exclude_ad" and r.get("source_id") in notes)]
    flags = []
    for v in verdicts:
        if v["verdict"] == "does_not_meet":
            reading.rules.append({"type": "exclude_ad", "source_id": v["limit_id"],
                                  "reason": f"approval note: {v['reason']}",
                                  "params": {"ad_id": v["ad_id"], "scope_id": v["scope_id"]}})
        else:
            if v.get("overturned"):
                flags.append(f"{v['ad_id']} in {v['scope_id']}: a side-by-side look did not confirm the exclusion")
            if v["verdict"] == "cannot_tell":
                flags.append(f"{v['ad_id']} in {v['scope_id']}: the description cannot settle the approval note")
            if v["ad_id"] in earlier:
                flags.append(f"{v['ad_id']}: the reading excluded it on the note, the per-ad check says {v['verdict']}")
    reading.placement = verdicts
    return flags
