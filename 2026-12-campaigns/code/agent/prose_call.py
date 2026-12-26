"""Step 3 of a case: the text call and its claim check.

A model writes the rationale, comparison findings, decision rule and creative text from the FACTS block
(`facts.prose_facts`), using only numbers code computed. Code checks the row and sends failures back once. A
claim checker on a different model (`claims`) then judges every claim; rejected claims go back for one rewrite,
and any field that still fails is replaced by code's template text. Runs after the reading (`reading_call`) and
approval notes; `pipeline.run_case` then hands the row to the second pass (`review`).
"""
from __future__ import annotations

import json
import traceback

from . import checks, claims, grounding, rules, schema as schema_module, writer
from .data import Bundle
from .facts import prose_facts, records_text
from .llm import BudgetExceeded, InvalidResponse, LLMError, ProviderError
from .reading import Reading
from .reading_call import peer_target
from .router import CHAIN, MAX_TOKENS, PROSE_CHAIN, PROSE_EXTRA, Router, prompt, reply_validator

PROSE_VERSION = "prose-v5"


def text_fields(row: dict) -> dict:
    """Every piece of model-written text in a row, by the name the claim checker reports."""
    fields = {"rationale": row["rationale"]}
    for item in json.loads(row["comparisons_json"]):
        if item["status"] == "analyzed":
            fields[f"finding:{item['comparison_id']}"] = item.get("finding", "")
        elif item.get("decision_rule"):
            fields["decision_rule"] = item["decision_rule"]
    for index, item in enumerate(json.loads(row["creative_recommendations_json"])):
        parts = [item.get("element"), item.get("proposed_change"), item.get("reference"), item.get("reason")]
        fields[f"creative:{index}"] = " | ".join(str(x) for x in parts if x)
    return fields


def _template_creative(item: dict, bundle: Bundle) -> dict:
    """Code-made wording: no claim of its own. A reference survives only if a record contains it."""
    element = item.get("element") or "creative"
    out = {"ad_variant_id": item.get("ad_variant_id"), "element": element,
           "proposed_change": f"Test a change to the {element} against the current version."}
    if item.get("source_id"):
        out["source_id"] = item["source_id"]
        if item.get("reference") and grounding.quoted_in(item["reference"], item["source_id"], bundle):
            out["reference"] = item["reference"]
    return out


def templated(bundle: Bundle, result, reading: Reading, prose: dict, failed_fields) -> dict:
    """The row with code-made text in place of each failed field."""
    prose = dict(prose, findings=dict(prose.get("findings") or {}))
    for name in failed_fields:
        if name == "rationale":
            prose["rationale"] = None
        elif name.startswith("finding:"):
            prose["findings"].pop(name.split(":", 1)[1], None)
        elif name == "decision_rule":
            prose["decision_rule"] = None
            if result.proposed:
                result.proposed.pop("decision_rule", None)
    bad_creative = {int(n.split(":")[1]) for n in failed_fields if n.startswith("creative:")}
    if bad_creative:
        items = prose.get("creative")
        items = writer.creative_json(reading, {}) if items is None else items
        prose["creative"] = [_template_creative(c, bundle) if i in bad_creative else c for i, c in enumerate(items)]
    return writer.build_row(bundle, result, reading, prose)


def _write_once(bundle, result, reading, router, messages, facts, schema, comparison_ids, trace, broken=None):
    """One prose call plus the code checks. Returns (row, prose, problems, reply_text)."""
    case_id = bundle.request.case_id
    try:
        reply = router.call(messages, case_id=case_id, purpose="prose", prompt_version=PROSE_VERSION,
                            schema=schema, validate=reply_validator(schema), max_tokens=MAX_TOKENS,
                            extra_by_provider=PROSE_EXTRA, chain=PROSE_CHAIN if router.chain is CHAIN else None,
                            exclude=broken)
    except InvalidResponse as error:
        trace["prose_broken_model"] = error.model
        return None, None, [f"not usable JSON: {str(error)[:200]}"], error.text
    model, text = reply["value"], reply["text"]
    trace["prose_provider"], trace["prose_model"] = reply.get("provider"), reply.get("model")
    problems = schema_module.check(model, schema)
    if problems:
        return None, None, problems, text
    wants_creative = reading.creative or rules.asks_for_creative(bundle.request.question)
    prose = {"rationale": model["rationale"].strip(),
             "findings": {f["comparison_id"]: f for f in model["findings"] if f["comparison_id"] in comparison_ids},
             "decision_rule": model["decision_rule"] if result.proposed else None,
             "creative": [{k: v for k, v in c.items() if v is not None or k == "ad_variant_id"}
                          for c in model["creative"]] if wants_creative else []}
    if result.proposed and peer_target(prose["decision_rule"], bundle):
        prose["decision_rule"] = None
    row = writer.build_row(bundle, result, reading, prose)
    problems = [f"{f.check}: {f.message}" for f in checks.check_row(row, bundle, result, reading, media_text=facts)
                # these come from the reading, not from this text
                if f.check not in ("test_design", "question_rules")]
    return row, prose, problems, text


def write_case(bundle: Bundle, result, reading: Reading, router: Router, media: dict, trace: dict,
               checker: Router | None = None, final: bool = True):
    """Returns the final row. Template text is used, and recorded, when the model's text does not hold up."""
    comparison_ids = [c["comparison_id"] for c in result.analyzed]
    schema = schema_module.prose_schema(bundle, comparison_ids)
    facts = prose_facts(bundle, result, reading, media) + "\n\n" + records_text(bundle, result)
    messages = [{"role": "system", "content": prompt("prose_v5")}, {"role": "user", "content": facts}]
    row, prose, reason, cause = None, None, None, "model"
    try:
        for attempt in range(2):
            row, prose, problems, text = _write_once(bundle, result, reading, router, messages, facts, schema,
                                                     comparison_ids, trace, trace.get("prose_broken_model"))
            if not problems:
                trace["prose_status"] = "ok" if attempt == 0 else "repaired"
                break
            reason, row = "; ".join(problems[:4]), None
            trace.setdefault("prose_rejections", []).append(problems[:6])
            messages += [{"role": "assistant", "content": text or "(empty reply)"},
                         {"role": "user", "content": "Rejected:\n- " + "\n- ".join(problems[:8]) +
                          "\nRewrite using only numbers and timestamps from FACTS. Return the full JSON."}]
    except ProviderError as error:
        if not final:
            raise
        reason, cause = str(error)[:300], "provider"
    except (BudgetExceeded, LLMError) as error:
        reason = str(error)[:300]
    except Exception as error:
        trace["internal_error"] = traceback.format_exc()[-1500:]
        reason = f"internal error: {error!r}"
    if row is None:
        trace["prose_status"] = "template"
        trace["prose_fallback_reason"], trace["prose_fallback_cause"] = reason, cause
        trace["claims_status"] = "template_text"
        return writer.build_row(bundle, result, reading)
    if checker is None:
        trace["claims_status"] = "not_run"
        return row
    return _check_claims(bundle, result, reading, router, checker, messages, text, row, prose, facts, schema,
                         comparison_ids, trace, final)


def _check_claims(bundle, result, reading, router, checker, messages, text, row, prose, facts, schema,
                  comparison_ids, trace, final=True):
    """Claim check; one rewrite with the list of failures; then template text for what still fails."""
    case_id = bundle.request.case_id
    log = trace.setdefault("claim_checks", [])

    def check(candidate):
        found = claims.check(checker, case_id, facts, text_fields(candidate), avoid=trace.get("prose_provider"),
                             exclude=trace.get("prose_model"))
        log.append(found)
        return claims.failed(found)

    try:
        bad = check(row)
    except ProviderError as error:
        if not final:
            raise
        trace.update(claims_status="unchecked", claims_error=str(error)[:300], claims_cause="provider")
        return row
    except (BudgetExceeded, LLMError, InvalidResponse) as error:
        trace.update(claims_status="unchecked", claims_error=str(error)[:300])
        return row
    if not bad:
        trace["claims_status"] = "passed"
        return row
    listed = "\n".join(f"- [{c['field']}] \"{c['claim']}\" is {c['verdict']}; fact: {c['fact']}" for c in bad[:8])
    messages = messages + [{"role": "assistant", "content": text},
                           {"role": "user", "content": "A fact checker rejected these claims:\n" + listed +
                            "\nCorrect or remove each one. Keep the rest. Return the full JSON."}]
    try:
        second_row, second_prose, problems, _ = _write_once(bundle, result, reading, router, messages, facts, schema,
                                                            comparison_ids, trace)
        if not problems:
            still = check(second_row)
            if not still:
                trace["claims_status"] = "passed_after_retry"
                return second_row
            row, prose, bad = second_row, second_prose, still
        else:
            trace.setdefault("prose_rejections", []).append(problems[:6])
    except ProviderError as error:
        if not final:
            raise
        trace.update(claims_error=str(error)[:300], claims_cause="provider")
    except (BudgetExceeded, LLMError, InvalidResponse) as error:
        trace["claims_error"] = str(error)[:300]
    names = sorted({c["field"] for c in bad})
    trace.update(claims_status="template_fields", claims_templated=names)
    return templated(bundle, result, reading, prose, names)
