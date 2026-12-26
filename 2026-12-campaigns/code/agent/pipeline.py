"""One case from request to row: the orchestration of the steps.

1. `reading_call.read_case`: the reading call (+ one tool round) -> engine -> hard checks (<= 2 repairs).
2. `placement`: approval notes on the creative, when an ad limit says what may be shown; the engine runs again.
3. `prose_call.write_case`: the text call, code checks, claim check, template text for what fails.
4. `review`: the second pass over the row text (only when a reviewer is given).
5. Code's own wording last: the peer-target answer, the actual reason an ad got nothing, text about excluded ads.

`main.py` calls `run_case` with a `Router` for each case. Any fallback is recorded in the trace with its reason;
nothing falls back silently.
"""
from __future__ import annotations

import time
import traceback
from dataclasses import replace

from . import checks, engine, placement, review, rules, writer
from .data import Dataset
from .facts import prose_facts, records_text
from .llm import BudgetExceeded, LLMClient, LLMError, ProviderError
from .media import load_descriptions
from .reading_call import read_case
from .router import Router
from .prose_call import write_case

__all__ = ["Router", "read_case", "run_case", "write_case"]


def run_case(case_id: str, dataset: Dataset, router: Router, media: dict | None = None,
             checker: Router | None = None, final: bool = True, reviewer: LLMClient | None = None,
             claim_all: bool = False):
    """With final=False a ProviderError propagates, so the caller can queue the case for a later retry."""
    media = load_descriptions() if media is None else media
    started = time.monotonic()
    bundle = dataset.bundle(case_id)
    trace = {"case_id": case_id, "as_of": bundle.request.as_of, "evidence_ids": len(bundle.source_ids())}
    reading, result = read_case(bundle, router, media, trace, final)
    if placement.noted_pairs(bundle):
        try:
            verdicts = placement.check(router, bundle, media)
            trace["placement"] = verdicts
            trace["placement_flags"] = placement.apply(reading, verdicts, bundle)
            result = engine.run(bundle, reading)
        except ProviderError as error:
            if not final:
                raise
            trace.update(placement_error=str(error)[:300], placement_cause="provider")
        except (BudgetExceeded, LLMError) as error:  # InvalidResponse is an LLMError
            trace.update(placement_error=str(error)[:300], placement_cause="model")
    row = write_case(bundle, result, reading, router, media, trace, checker, final)
    # added after the text calls, so it is code's own wording and changes no cached request
    answer = rules.peer_target_answer(bundle)
    if answer:
        row["rationale"] = f"{row['rationale']} {answer}"
    if reviewer is not None:
        facts = prose_facts(bundle, result, reading, media) + "\n\n" + records_text(bundle, result)
        try:
            row = review.review(reviewer, bundle, result, reading, row, facts, trace, claim_all)
            if case_id in review.REPLACE_TEST and result.proposed:
                without = (prose_facts(bundle, replace(result, proposed=None), reading, media) + "\n\n"
                           + records_text(bundle, result))  # the old test must not count as a fact
                row = review.replace_test(reviewer, bundle, result, reading, row, without, trace)
        except Exception:  # the first-pass text stands, and the trace says why
            trace["review"] = dict(trace.get("review") or {}, status="error", error=traceback.format_exc()[-1500:])
    # last, so that no request to a model changes: the actual reason in place of the model's stock phrases
    reworded = writer.true_reasons(bundle, result, reading, row["rationale"])
    if reworded != row["rationale"]:
        trace["reworded"] = {"before": row["rationale"], "after": reworded}
        row["rationale"] = reworded
    row, replaced = writer.replace_excluded(bundle, result, row)
    if replaced:
        trace["excluded_text_replaced"] = replaced
    checked = checks.check_row(row, bundle, result, reading)
    trace.update(flags=result.flags, unapplied_notes=reading.unapplied_notes, notes=reading.notes,
                 hard_failures=[f"{f.check}: {f.message}" for f in checked if f.hard],
                 usage=router.client.usage_for(case_id), seconds=round(time.monotonic() - started, 1), row=row)
    return row, trace
