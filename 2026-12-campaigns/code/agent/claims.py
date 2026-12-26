"""Claim checker: a different model from the writer judges every factual claim in the text against the facts.

`fields` = {field name: text}. Returns {"claims": [...], "model": ...}; unsupported or contradicted claims
are what `failed` picks out.
"""
from __future__ import annotations

import re
from pathlib import Path

from . import schema as schema_module
from .router import GPT_OSS, LIGHTNING, NEMOTRON, SUPER_VL, reply_validator

PROMPT = Path(__file__).with_name("prompts") / "claims_v1.txt"
VERSION = "claims-v1"
# On 9 known texts (5 bad, 4 good): gpt-oss medium caught 3, Super VL 2, Lightning 1; none of the last two flagged a
# good one. MiniMax caught 4 but returned DEGRADED on 2026-12-13.
CHAIN = [GPT_OSS, SUPER_VL, LIGHTNING, NEMOTRON]
# Low effort caught 2 of 5 known-bad rationales, medium 3 of 5. Groq's free tier allows 8000 tokens a minute,
# so a request (facts plus this answer budget) must stay under that.
EXTRA = {"groq": {"reasoning_effort": "medium"}, "nvidia": {"chat_template_kwargs": {"enable_thinking": False}}}
MAX_TOKENS = 4000
VERDICTS = ["supported", "unsupported", "contradicted"]


def schema(fields) -> dict:
    claim = {"type": "object", "additionalProperties": False, "required": ["field", "claim", "verdict", "fact"],
             "properties": {"field": {"type": "string", "enum": sorted(fields)}, "claim": {"type": "string"},
                            "verdict": {"type": "string", "enum": VERDICTS}, "fact": {"type": "string"}}}
    return {"type": "object", "additionalProperties": False, "required": ["claims"],
            "properties": {"claims": {"type": "array", "items": claim}}}


def messages(facts: str, fields: dict) -> list:
    listed = "\n".join(f"[{name}] {text}" for name, text in fields.items())
    return [{"role": "system", "content": PROMPT.read_text(encoding="utf-8")},
            {"role": "user", "content": f"{facts}\n\nTEXT TO CHECK\n{listed}"}]


def check(router, case_id: str, facts: str, fields: dict, avoid: str | None = None,
          exclude: str | None = None) -> dict:
    """Raises ProviderError or LLMError when no model could check, BudgetExceeded when the case has no budget left."""
    wanted = schema(fields)
    parse = reply_validator(wanted)

    def validate(text):
        value = parse(text)
        problems = schema_module.check(value, wanted)
        if problems:
            raise ValueError("; ".join(problems[:3]))
        if not value["claims"] and any(str(t).strip() for t in fields.values()):
            raise ValueError("no claims returned for non-empty text")
        return value

    reply = router.call(messages(facts, fields), case_id=case_id, purpose="claims", prompt_version=VERSION,
                        schema=wanted, validate=validate, max_tokens=MAX_TOKENS, extra_by_provider=EXTRA, avoid=avoid, exclude=exclude)
    return {"model": reply["model"], "claims": reply["value"]["claims"]}


# "The plan would change if ..." is asked for in the text and is not a claim about the records. Checkers list it anyway.
CONDITIONAL = re.compile(r"\b(would|could|if)\b|\bfuture\b", re.I)


def failed(result: dict) -> list:
    """Contradicted claims, and unsupported ones that are not conditional or forward-looking."""
    return [c for c in result["claims"] if c["verdict"] == "contradicted"
            or (c["verdict"] == "unsupported" and not CONDITIONAL.search(c["claim"]))]

