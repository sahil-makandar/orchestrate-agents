"""Step 1 of a case: the reading call.

The model reads the question and the evidence and returns a case reading (which snapshot counts, which limit
applies, rules the question adds). It may ask once for more evidence (a tool round). Code turns the reply into a
`Reading`, drops what changes nothing, runs the engine and the hard checks, and sends failures back to the model at
most twice. After that the default rules are used, with the reason in the trace. Next step: `pipeline.run_case`
applies approval notes (`placement`) and then `prose_call.write_case`.
"""
from __future__ import annotations

import re
import traceback

from . import checks, engine, grounding, reading as reading_module, rules, schema as schema_module, tools, writer
from .data import Bundle
from .llm import BudgetExceeded, InvalidResponse, LLMError, ProviderError
from .reading import Reading
from .router import MAX_TOKENS, Router, prompt, reply_validator

READING_VERSION = "reading-v3"
MAX_REPAIRS = 2
INCOMPLETE = "incomplete: "
COMPLETENESS = {"creative", "test_design", "question_rules"}  # something missing or unusable that default rules would not supply either
READING_EXTRA = {"groq": {"reasoning_effort": "low"}}


def to_reading(model: dict, bundle: Bundle) -> Reading:
    """Model reply -> engine Reading. A null means "keep the default", so the key is dropped."""
    clean = lambda item: {k: v for k, v in item.items() if v is not None}
    data = {"snapshots": [clean(x) for x in model.get("snapshots") or []],
            "limits": [clean(x) for x in model.get("limits") or []],
            "value_per_outcome": [clean(x) for x in model.get("value_per_outcome") or []],
            "incentive_per_outcome": model.get("incentive_per_outcome"), "projection": model.get("projection"),
            "rules": [{"type": r.get("type"), "source_id": r.get("source_id"), "reason": r.get("reason"),
                       "params": clean({k: r.get(k) for k in
                                        ("count", "ad_id", "scope_id", "metric", "operator", "limit_pct")})}
                      for r in model.get("rules") or []],
            "creative": [clean(x) for x in model.get("creative") or []],
            "focus_records": model.get("focus_records") or [], "peers": model.get("peers") or [],
            "unapplied_notes": [], "notes": list(model.get("notes") or [])}
    for note in model.get("unapplied_notes") or []:  # counted only when the quote is really in that record
        if isinstance(note, dict) and grounding.quoted_in(note.get("quote", ""), note.get("source_id"), bundle):
            data["unapplied_notes"].append(note)
        else:
            data["notes"].append(f"unverified unapplied note: {note}")
    if model.get("proposed_test"):
        design = dict(clean(model["proposed_test"]), wanted=True)
        specs = [a for a in design.get("arms") or [] if isinstance(a, dict)]
        if specs:
            design.update(arm_specs=specs, arms=[rules.arm_label(a) for a in specs])
        data["comparisons"] = {"proposed": design}
    cap = model.get("shared_cap")
    if cap:
        data["rules"].append({"type": "shared_cap", "source_id": cap.get("source_id"), "reason": cap.get("reason"),
                              "params": {"usd": cap.get("usd"), "ad_ids": cap.get("ad_ids")}})
    reading = Reading.from_dict(data)
    also = [c for c in model.get("also_compare") or [] if c != schema_module.NONE]
    if also:
        default = [c["comparison_id"] for c in engine.analyzed_comparisons(bundle, Reading())]
        reading.analyzed = sorted(set(default) | set(also))
    return reading


def prune(reading: Reading, bundle: Bundle) -> list:
    """Removes what changes nothing or cannot be supported but is safe to omit. Returns notes for the trace."""
    notes = []

    def changes_snapshot(item):
        delivery = bundle.delivery(item["delivery_id"])
        outcome = item["kind"] == "outcome"
        name = bundle.request.success_event if outcome else bundle.request.secondary_metric
        same = [r for r in (delivery.outcomes if outcome else delivery.secondaries) if r.name == name]
        default = same[-1] if same else None
        if default is None:
            return True
        value = default.count if outcome else default.numerator
        natural = "confirmed" if value is not None else ("pending" if default.settles_on else "unavailable")
        return (item.get("use_report_id") not in (None, default.report_id)
                or item.get("status") not in (None, natural))

    verdicts = rules.peer_comparability(bundle)
    for peer in reading.peers:
        verdict = verdicts.get(peer.get("ad_id"), {"comparable": False, "differs": ["no peer delivery"]})
        if peer.get("use") == "benchmark" and not verdict["comparable"]:
            notes.append(f"{peer['ad_id']} is not comparable ({'; '.join(verdict['differs'])}): benchmark -> idea_only")
            peer.update(use="idea_only", reason="not comparable: " + "; ".join(verdict["differs"]))
    if bundle.request.objective != "net_value" and reading.value_per_outcome:
        notes.append(f"dropped value_per_outcome: the objective is {bundle.request.objective}")
        reading.value_per_outcome = []
    reading.snapshots = [s for s in reading.snapshots if changes_snapshot(s)]
    reading.limits = [x for x in reading.limits if x.get("use_limit_id") or x.get("indivisible")]
    design = reading.proposed
    if design:  # timing and sample fields the records do not state are dropped, not argued about
        for name in grounding.unsupported_test_fields(reading, bundle):
            notes.append(f"dropped unsupported proposed_test.{name}={design.pop(name)}")
        for key in ("varied", "held_fixed"):
            design[key] = [str(x).lstrip("/ ") for x in design.get(key) or []]
        if peer_target(design.get("decision_rule"), bundle):
            notes.append(f"dropped decision_rule that used a peer or engagement target: {design.pop('decision_rule')}")
    return notes


def peer_target(rule, bundle: Bundle) -> bool:
    """A test is decided on the client's own two metrics, never on a peer's figure or on engagement."""
    if not rule:
        return False
    peers = [a for a in bundle.ads.values() if a.source == "peer"]
    words = ["benchmark", "peer", "engagement"] + [a.brand for a in peers] + [a.ad_id for a in peers]
    words += [d.delivery_id for d in bundle.peer_deliveries]
    return any(re.search(rf"(?<![\w]){re.escape(w)}(?![\w])", rule, re.I) for w in words)


def creative_not_seen(reading: Reading, bundle: Bundle, fetched: set) -> list:
    """An ad with an image or video may be excluded for its creative only after the model looked at it."""
    limits = {x.limit_id for x in bundle.limits}
    return [f"rules[exclude_ad]: call get_creative for {ad_id} before excluding it"
            for rule in reading.rule("exclude_ad")
            for ad_id in [(rule.get("params") or {}).get("ad_id")]
            if bundle.ads[ad_id].media_path and ad_id not in fetched and rule.get("source_id") not in limits]


def evaluate_reading(model: dict, schema: dict, bundle: Bundle, fetched: set | None = None,
                     notes: list | None = None):
    """Returns (problems, reading, result, row). Problems are what goes back to the model."""
    problems = schema_module.check(model, schema)
    if problems:
        return problems, None, None, None
    reading = to_reading(model, bundle)
    problems = reading_module.validate(reading, bundle)
    if problems:
        return problems, None, None, None
    dropped = prune(reading, bundle)
    if notes is not None:
        notes.extend(dropped)
    problems = grounding.check(reading, bundle)
    if fetched is not None:
        problems += creative_not_seen(reading, bundle, fetched)
    if problems:
        return problems, None, None, None
    result = engine.run(bundle, reading)
    row = writer.build_row(bundle, result, reading)
    problems = [(INCOMPLETE if f.check in COMPLETENESS else "") + f"{f.check}: {f.message}"
                for f in checks.check_row(row, bundle, result, reading) if f.hard]
    return problems, reading, result, row


def read_case(bundle: Bundle, router: Router, media: dict, trace: dict, final: bool = True):
    """Returns (reading, result). Falls back to default rules, with the reason in the trace."""
    case_id = bundle.request.case_id
    schema = base_schema = schema_module.reading_schema(bundle)
    messages = [{"role": "system", "content": prompt("reading_v3")},
                {"role": "user", "content": tools.core_evidence(bundle, media)}]
    repairs, tool_round, reading = 0, False, None
    required = {}  # rule types the model itself said it could not apply, but the vocabulary covers

    def fallback(reason, cause="model"):
        trace["reading_status"] = "default_fallback"
        trace["reading_fallback_reason"], trace["reading_fallback_cause"] = reason, cause
        return Reading(), engine.run(bundle)

    while True:
        try:
            reply = router.call(messages, case_id=case_id, purpose="reading", prompt_version=READING_VERSION,
                                schema=schema, validate=reply_validator(schema), extra_by_provider=READING_EXTRA,
                                spread=False, max_attempts=5,
                                max_tokens=MAX_TOKENS if repairs == 0 else MAX_TOKENS + 2000)
            model, text = reply["value"], reply["text"]
            trace.setdefault("models", []).append(reply["model"])
            if model.get("tool_requests") and not tool_round:
                output, done = tools.run_tools(bundle, media, model["tool_requests"])
                tool_round = True
                trace["tool_calls"] = done
                messages += [{"role": "assistant", "content": text},
                             {"role": "user", "content": "TOOL RESULTS\n" + output +
                              "\n\nNow return the final JSON with tool_requests empty."}]
                continue
            model["tool_requests"] = []
            fetched = {i for name, i in trace.get("tool_calls", []) if name == "get_creative"}
            problems, reading, result, _ = evaluate_reading(model, schema, bundle, fetched,
                                                            trace.setdefault("dropped", []))
            if reading is not None:
                required.update(dict(rules.covered_notes(reading)))
                trace["covered_notes"] = sorted(required)
                problems += [INCOMPLETE + "question_rules: " + p for p in rules.missing_covered(reading, required)
                             if not any(p in q for q in problems)]
        except InvalidResponse as error:
            text = error.text
            problems = ["your reply was cut off before the JSON ended; answer more briefly" if error.truncated
                        else f"your reply was not usable JSON: {str(error)[:200]}"]
        except BudgetExceeded as error:
            return fallback(f"per-case budget reached: {error}")
        except ProviderError as error:
            if not final:
                raise  # the case goes to the retry queue
            return fallback(f"no provider answered: {str(error)[:300]}", "provider")
        except LLMError as error:
            return fallback(f"request failed: {str(error)[:300]}")
        except Exception as error:  # a reading must never crash a run; the traceback is kept
            trace["internal_error"] = traceback.format_exc()[-1500:]
            return fallback(f"internal error while applying the reading: {error!r}")
        if not problems:
            trace["reading_status"] = "ok" if repairs == 0 else f"repaired_{repairs}"
            trace["reading"] = model
            return reading, result
        trace.setdefault("rejections", []).append(problems[:8])
        if rules.shared_cap(bundle.request.question, bundle.request.as_of):
            # offered from the first retry, so the first request stays the same as before and comes from cache
            schema = schema_module.with_shared_cap(base_schema)
        if repairs >= MAX_REPAIRS:
            if reading is not None and all(p.startswith(INCOMPLETE) for p in problems):
                # the arithmetic is sound, so keep it; the gap stays visible as a flag and a hard failure
                if any("test_design" in p for p in problems):
                    reading.proposed = None
                    result = engine.run(bundle, reading)
                trace.update(reading_status=f"incomplete_after_{repairs}", incomplete=problems, reading=model)
                return reading, result
            return fallback("still rejected after 2 retries: " + "; ".join(problems[:4]))
        repairs += 1
        messages += [{"role": "assistant", "content": text or "(empty reply)"},
                     {"role": "user", "content": "Your reading was rejected:\n- " + "\n- ".join(problems[:10]) +
                      "\nReturn a corrected JSON object. Remove any override you cannot support."}]
