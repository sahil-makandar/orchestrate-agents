"""Reviews every scored case of a run from its trace and the dataset. No model calls.

python code/evaluation/main.py --run full1 [--rows output.csv] [--dev-rows f.csv] [--holdout-rows f.csv]

Writes evaluation.md, usage_report.md and traces/ next to this file. The hand-written parts of the two reports are
in notes_errors.md, notes_models.md and notes_usage.md (they describe the submitted run) and are copied in.

Verdict per case:
  fail  a hard check failed, or a rule stated in the question was not applied
  flag  the plan stands, but something needs a human look (fallback, replaced text, unapplied rule, tie)
  pass  none of the above
"""
from __future__ import annotations

import argparse
import collections
import csv
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
CODE = HERE.parent
sys.path.insert(0, str(CODE))
from agent import checks, engine, placement, rules, textcheck  # noqa: E402
from agent.facts import prose_facts, records_text  # noqa: E402
from agent.reading_call import prune, to_reading  # noqa: E402
from agent.data import DATASET, Dataset  # noqa: E402
from agent.media import load_descriptions  # noqa: E402
from agent.reading import Reading  # noqa: E402
from eval import score, split, traps  # noqa: E402
from evaluation import text_checks  # noqa: E402

STEPS = ("evidence", "reasoning", "decision")
# USD per million tokens (input, output): published paid rates used only for the estimate. Free tier actually used.
PRICES = json.loads((HERE / "prices.json").read_text(encoding="utf-8")) if (HERE / "prices.json").exists() else {}


def approval_notes(bundle, trace, allocations, media, add):
    """Every funded ad under an approval note needs a recorded verdict whose quotes are really there."""
    noted = placement.noted_pairs(bundle)
    if not noted:
        return
    if trace.get("placement_error"):
        add("reasoning", "flag", f"approval note check failed: {trace['placement_error'][:100]}")
    checked = {(v["scope_id"], v["ad_id"]): v for v in trace.get("placement") or []}
    for a in allocations:
        key = (a["scope"]["scope_id"], a["ad_variant_id"])
        if key not in noted:
            continue
        verdict = checked.get(key)
        if verdict is None:
            add("reasoning", "flag", f"approval note {noted[key].limit_id} applies to {key[1]} and was not checked")
            continue
        verdict = placement.verified(verdict, noted[key].reason, placement.creative_text(bundle, media, *key))
        if verdict["verdict"] == "does_not_meet":
            add("decision", "fail", f"{key[1]} is funded but does not meet {noted[key].limit_id}")
        elif verdict["verdict"] == "cannot_tell":
            add("decision", "flag", f"{key[1]} is funded and its description cannot settle {noted[key].limit_id}")
    for text in trace.get("placement_flags") or []:
        add("reasoning", "flag", f"approval note: {text}")


def notes(name):
    path = HERE / name
    return path.read_text(encoding="utf-8").strip("\n") if path.exists() else ""


def block(name):
    """A notes file as lines of a report, with the blank line after it."""
    return [notes(name), ""] if notes(name) else []


def text_faults(row, result):
    """The checks on the row's own words, against its allocations_json and what code decided."""
    excluded = textcheck.excluded_ads(result)
    status = {}
    for p in result.pairs:
        status.setdefault(p.ad_id, set()).add(p.status)
    found = text_checks.funding(row["rationale"], json.loads(row["allocations_json"]))
    found += text_checks.excluded_live(row, excluded)
    found += text_checks.pending_as_settled(row, {ad for ad, seen in status.items() if seen == {"pending"}})
    creative = json.loads(row["creative_recommendations_json"])
    for kind, item in textcheck.about_excluded(creative, json.loads(row["comparisons_json"]), excluded):
        found.append(f"creative suggestion is about the excluded {creative[item]['ad_variant_id']}" if kind == "creative"
                     else f"proposed test is about the excluded {item}")
    return found


def reading_of(trace, bundle):
    model = trace.get("reading")
    if not model or trace.get("reading_status") == "default_fallback":
        return Reading()
    reading = to_reading(model, bundle)
    prune(reading, bundle)
    placement.apply(reading, trace.get("placement") or [], bundle)
    if trace.get("incomplete") and any("test_design" in p for p in trace["incomplete"]):
        reading.proposed = None
    return reading


def review(dataset, case_id, row, trace, media):
    """Returns {step: [(level, reason)]} with level 'fail' or 'flag'."""
    found = {step: [] for step in STEPS}
    add = lambda step, level, reason: found[step].append((level, reason))
    if row is None or trace is None:
        add("evidence", "fail", "no row or no trace for this case")
        return found
    bundle = dataset.bundle(case_id)
    request = bundle.request
    reading = reading_of(trace, bundle)
    result = engine.run(bundle, reading)

    # evidence: right brief, scope and records, nothing after as_of
    if not bundle.brief:
        add("evidence", "fail", "no campaign brief")
    refs = [e["source_id"] for e in json.loads(row["evidence_refs_json"])]
    visible = bundle.source_ids()  # only this case's records, cut at as_of
    outside = [r for r in refs if r not in visible]
    if outside:
        add("evidence", "fail", f"cites records outside the case or after {request.as_of}: {outside[:3]}")
    used = {i for p in result.pairs for i in p.outcome_report_ids + p.secondary_report_ids}
    if used - set(refs):
        add("evidence", "flag", f"reports used but not cited: {sorted(used - set(refs))[:3]}")

    # reasoning: metrics from the right records, claim checker, test design, rules in the question
    # the same computed facts the text was written from, so derived figures in it are recognised
    facts = prose_facts(bundle, result, reading, media) + records_text(bundle, result)
    failures = checks.check_row(row, bundle, result, reading, media_text=facts)
    for f in failures:
        step = "decision" if f.check in ("allocation", "eligibility", "caps", "funding", "budget") else (
            "evidence" if f.check == "citations" else "reasoning")
        add(step, "fail" if f.hard else "flag", f"{f.check}: {f.message[:160]}")
    for fault in text_faults(row, result):
        add("reasoning", "fail", f"text: {fault}")
    status = trace.get("claims_status")
    if status == "unchecked":
        add("reasoning", "flag", "text was not claim-checked")
    elif status == "template_fields":
        add("reasoning", "flag", f"claim checker rejected text, template used for {trace.get('claims_templated')}")
    elif status == "template_text":
        add("reasoning", "flag", f"template text: {str(trace.get('prose_fallback_reason'))[:100]}")
    if trace.get("reading_status") == "default_fallback":
        add("reasoning", "flag", f"default rules only: {str(trace.get('reading_fallback_reason'))[:120]}")
    for note in trace.get("unapplied_notes") or []:
        add("reasoning", "flag", f"rule not applied: {note.get('rule_needed')} ({note.get('source_id')})")
    if request.objective == "net_value" and result.pairs and all(p.value is None for p in result.pairs):
        add("reasoning", "flag", "no value per outcome was established")
    if "tie_in_ranking" in result.flags:
        add("reasoning", "flag", "tie on the primary metric, settled by the default tie-break")
    comparisons = json.loads(row["comparisons_json"])
    if not rules.PROJECTION.search(request.question) and rules.asks_for_creative(request.question):
        tested = any(c["status"] == "proposed" for c in comparisons)
        if re.search(r"\btest\b|experiment", request.question, re.I) and not tested:
            add("reasoning", "flag", "the question mentions a test and none is proposed")

    # decision: eligibility, caps, budget and secondary limit come from the hard checks above; block rules here
    allocations = json.loads(row["allocations_json"])
    if rules.ONE_BOOKING.search(request.question) and len(allocations) > 1:
        add("decision", "fail", "the question allows one booking and several were made")
    approval_notes(bundle, trace, allocations, media, add)
    stated = rules.shared_cap(request.question, request.as_of)
    if stated:
        total = sum(a["allocation_usd"] for a in allocations if a["ad_variant_id"] in stated[1])
        if total > stated[0]:
            add("decision", "fail", f"shared cap ${float(stated[0]):g} exceeded: ${total} across {stated[1]}")
    if rules.INDIVISIBLE.search(request.question):
        for a in allocations:
            limit = bundle.active_limits(a["scope"]["scope_id"], a["ad_variant_id"])[-1:]
            price = limit[0].max_spend if limit else None
            if price is not None and a["allocation_usd"] != price:
                add("decision", "fail", f"partial block: ${a['allocation_usd']} of ${float(price):g} for "
                                        f"{a['ad_variant_id']}")
    return found


def verdict(found):
    levels = [level for step in STEPS for level, _ in found[step]]
    return "fail" if "fail" in levels else ("flag" if levels else "pass")


def table(header, rows):
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c).replace("|", "/").replace("\n", " ") for c in r) + " |" for r in rows]
    return "\n".join(out)


def sample_tables(dataset, dev_rows, holdout_rows):
    groups = split.load()
    expected = score.read_rows(Path(dataset.root) / "sample_output.csv")
    columns, scores = [], []
    for name, rows_path, ids in (("engine only, dev", None, groups["dev"]), ("agent, dev", dev_rows, groups["dev"]),
                                 ("agent, holdout", holdout_rows, groups["holdout"])):
        if name != "engine only, dev" and not rows_path:
            continue
        produced = score.read_rows(rows_path) if rows_path else score.engine_rows(dataset, ids)
        totals, evidence, detail = score.score(expected, produced, ids)
        cells = {k: f"{hit}/{total}" for k, (hit, total) in totals.items()}
        cells["evidence ids found"] = f"{evidence['hit']}/{evidence['expected']}"
        cells["evidence ids correct"] = f"{evidence['hit']}/{evidence['produced']}"
        cells["cases with every exact field right"] = f"{sum(score.all_exact(detail.get(c, [])) for c in ids)}/{len(ids)}"
        columns.append(name)
        scores.append(cells)
    return table(["field"] + columns, [[k] + [s.get(k, "") for s in scores] for k in scores[0]])


def usage_report(run, cases):
    calls = [json.loads(x) for x in (run / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    answered = [c for c in calls if c["tokens_in"] or c["tokens_out"]]
    failed = collections.Counter((c["provider"], c["model"]) for c in calls if c["error"])
    by = collections.defaultdict(lambda: [0, 0, 0, 0])
    for c in answered:
        entry = by[(c["provider"], c["model"])]
        entry[0] += 1
        entry[1] += c["cache_hit"]
        entry[2] += c["tokens_in"]
        entry[3] += c["tokens_out"]
    rows, total, estimate, unpriced = [], [0, 0, 0, 0], 0.0, []
    for (provider, model), v in sorted(by.items()):
        price = PRICES.get(model)
        cost = (v[2] * price["input"] + v[3] * price["output"]) / 1e6 if price else None
        estimate += cost or 0
        if price is None:
            unpriced.append(model)
        total = [a + b for a, b in zip(total, v)]
        rows.append([provider, model, v[0], v[1], failed[(provider, model)], v[2], v[3],
                     "not listed" if cost is None else f"${cost:.4f}"])
    rows.append(["**all**", "", total[0], total[1], sum(failed.values()), total[2], total[3], f"${estimate:.4f}"])
    n = len(cases)
    text = ["# Token usage and cost", "",
            f"Run `{run.name}`, the run that produced `output.csv`: {n} requests. Source: its `calls.jsonl`.", "",
            table(["provider", "model", "calls answered", "of which from cache", "failed attempts", "tokens in",
                   "tokens out", "estimate at list price"], rows), "",
            table(["measure", "total", "per request"],
                  [["calls", total[0], f"{total[0] / n:.2f}"], ["tokens in", total[2], f"{total[2] / n:.0f}"],
                   ["tokens out", total[3], f"{total[3] / n:.0f}"],
                   ["total tokens", total[2] + total[3], f"{(total[2] + total[3]) / n:.0f}"],
                   ["actual cost (free tiers)", "$0.00", "$0.00"],
                   ["estimate at list price", f"${estimate:.2f}", f"${estimate / n:.5f}"]]), "",
            "- *From cache*: an identical call made earlier in development was reused. Its tokens are counted, "
            "because the output depends on it.",
            "- *Failed attempts* (rate limits, timeouts, unusable replies) returned no billable tokens except where "
            "a reply arrived and was rejected; those tokens are counted above.",
            "- Prices are the assumed paid rates in `prices.json`, with their sources; they are not what was charged."]
    if unpriced:
        text.append(f"- No list price found for: {', '.join(unpriced)}. The estimate leaves them out.")
    media = CODE / "runs" / "media" / "calls.jsonl"
    if media.exists():
        done = [json.loads(x) for x in media.read_text(encoding="utf-8").splitlines()]
        done = [c for c in done if not c["error"]]
        text += ["", f"**One-time media descriptions** (not part of the run, shipped as `media_descriptions.json`): "
                     f"{len(done)} Gemini calls, {sum(c['tokens_in'] for c in done)} tokens in, "
                     f"{sum(c['tokens_out'] for c in done)} out."]
    if notes("notes_usage.md"):
        text += ["", notes("notes_usage.md")]
    return "\n".join(text) + "\n"


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--run", required=True)
    parser.add_argument("--rows", default=str(CODE.parent / "output.csv"))
    parser.add_argument("--dev-rows")
    parser.add_argument("--holdout-rows")
    parser.add_argument("--dataset", default=str(DATASET))
    args = parser.parse_args()
    run = CODE / "runs" / args.run
    dataset = Dataset(args.dataset)
    media = load_descriptions()
    cases = [c for c, r in dataset.requests.items() if r.source == "scored"]
    with open(args.rows, encoding="utf-8", newline="") as handle:
        rows = {r["case_id"]: r for r in csv.DictReader(handle)}
    traces = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in (run / "traces").glob("*.json")}

    verdicts, counts, step_counts = [], collections.Counter(), collections.Counter()
    for case_id in cases:
        found = review(dataset, case_id, rows.get(case_id), traces.get(case_id), media)
        v = verdict(found)
        counts[v] += 1
        cells = []
        for step in STEPS:
            level = "fail" if any(x == "fail" for x, _ in found[step]) else ("flag" if found[step] else "ok")
            step_counts[(step, level)] += 1
            cells.append(level)
        reasons = "; ".join(f"[{step}] {reason}" for step in STEPS
                            for _, reason in sorted(found[step], key=lambda x: x[0]))
        verdicts.append([case_id, v, *cells, reasons or "all checks passed"])

    summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    trap_rows = [[c, "pass" if not (p := traps.check_case(c, rows[c])) else "fail", "; ".join(p)[:200]]
                 for c in traps.EXPECTED if c in rows]
    causes = summary.get("fallbacks_by_cause", {})
    text = ["# Evaluation", "",
            "Every case is reviewed from its trace and the dataset, without model calls. Evidence: brief, scope, "
            "records, nothing after `as_of`. Reasoning: metrics recomputed from the records, claim-checker result, "
            "test design, rules stated in the question, and literal checks on the row's own words (funded ads and "
            "amounts against the allocations, excluded ads said to go live, pending results called settled, "
            "suggestions or tests about an excluded ad). Decision: eligibility, caps, budget, secondary limit, block "
            "rules. `fail` = a hard check or stated rule broken; `flag` = needs a human look.", "",
            "## Verdicts", table(["verdict", "cases"], [[k, counts[k]] for k in ("pass", "flag", "fail")]), "",
            table(["step", "ok", "flag", "fail"],
                  [[s, step_counts[(s, "ok")], step_counts[(s, "flag")], step_counts[(s, "fail")]] for s in STEPS]), "",
            *block("notes_errors.md"),
            "## Sample field scores", "Holdout: split per group with seed 2026, scored once after the full run.", "",
            sample_tables(dataset, args.dev_rows, args.holdout_rows), "",
            *block("notes_models.md"),
            "## Trap suite (scored cases, expectations from raw records)", table(["case", "result", "detail"], trap_rows),
            "", "## Fallbacks by cause",
            table(["cause", "count", "cases:stage"],
                  [[k, len(v), ", ".join(v)[:600]] for k, v in causes.items()]), "",
            f"Queued for retry after a provider failure: {len(summary.get('retry_queue', {}))}.", "",
            "## One verdict per scored case",
            table(["case_id", "verdict", "evidence", "reasoning", "decision", "reason and failing step"], verdicts)]
    (HERE / "evaluation.md").write_text("\n".join(text) + "\n", encoding="utf-8", newline="\n")
    (HERE / "usage_report.md").write_text(usage_report(run, cases), encoding="utf-8", newline="\n")
    out = HERE / "traces"
    out.mkdir(exist_ok=True)
    for case_id in cases:
        if case_id in traces:
            body = json.dumps(traces[case_id], ensure_ascii=False, indent=1)
            body = re.sub(r"org_[0-9a-z]{10,}", "org_[redacted]", body)  # provider error text names the account
            (out / f"{case_id}.json").write_text(body, encoding="utf-8", newline="\n")
    print(dict(counts))


if __name__ == "__main__":
    main()
