"""Probe of scored cases: fixed-seed sample spread over objectives and campaigns, plus a report on a run.

python code/eval/probe.py                  # show the sample
python code/eval/probe.py --report RUN_ID  # summarise code/runs/RUN_ID
"""
from __future__ import annotations

import argparse
import collections
import json
import random
import sys
from pathlib import Path

CODE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE))
from agent.data import DATASET, Dataset  # noqa: E402
from eval.traps import EXPECTED  # noqa: E402

SEED, SIZE = 2026, 50
QUOTAS = {"net_value": 10, "max_confirmed_outcomes": 10, "cost_per_outcome": 30}


def select(dataset: Dataset) -> list:
    """Scored cases, never the trap cases the rules were tuned on. Least-used campaigns are taken first."""
    rng = random.Random(SEED)
    used, chosen = collections.Counter(), []
    for objective, quota in QUOTAS.items():
        pool = [c for c, r in dataset.requests.items()
                if r.source == "scored" and r.objective == objective and c not in EXPECTED]
        rng.shuffle(pool)
        for _ in range(min(quota, len(pool))):
            pick = min(pool, key=lambda c: used[dataset.requests[c].campaign_id])  # ties keep shuffled order
            pool.remove(pick)
            used[dataset.requests[pick].campaign_id] += 1
            chosen.append(pick)
    return chosen


def read_sample(dataset: Dataset, cases: list, count: int = 5) -> list:
    """Cases whose rationales are printed in full: chosen before any output exists, distinct campaigns."""
    rng = random.Random(SEED + 1)
    wanted = ["net_value", "max_confirmed_outcomes"] + ["cost_per_outcome"] * (count - 2)
    picked, campaigns = [], set()
    for objective in wanted:
        options = [c for c in cases if dataset.requests[c].objective == objective
                   and dataset.requests[c].campaign_id not in campaigns]
        choice = rng.choice(options)
        picked.append(choice)
        campaigns.add(dataset.requests[choice].campaign_id)
    return picked


def report(dataset: Dataset, run_id: str):
    run = CODE / "runs" / run_id
    summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
    traces = {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted((run / "traces").glob("*.json"))}
    calls = [json.loads(x) for x in (run / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    notes = collections.defaultdict(list)
    for case_id, t in traces.items():
        for note in t.get("unapplied_notes") or []:
            notes[note["rule_needed"]].append((case_id, note["quote"]))
    print("== unapplied_notes")
    for name, items in sorted(notes.items(), key=lambda kv: -len(kv[1])):
        cases = sorted({c for c, _ in items})
        print(f"{len(cases):3d} {name}: {cases[:4]} | \"{items[0][1][:150]}\"")
    print("cases with a counted note:", len({c for v in notes.values() for c, _ in v}), "of", len(traces))
    print("\n== status")
    for key in ("reading_status", "prose_status", "claims_status", "claim_checker_models", "reading_fallbacks",
                "prose_templates", "fallbacks_by_cause", "retry_queue", "claim_templated", "incomplete", "hard_failures", "call_errors"):
        print(f"{key}: {json.dumps(summary.get(key), ensure_ascii=False)[:900]}")
    rejected = collections.Counter()
    for t in traces.values():
        for round_ in t.get("rejections") or []:
            rejected.update(p.split(":")[0].replace("incomplete", "incomplete") + ":" + p.split(":")[1][:50]
                            if p.startswith("incomplete") else p[:60] for p in round_)
    print("\n== reading rejections (first 60 chars)")
    for text, n in rejected.most_common(15):
        print(f"{n:3d} {text}")
    verdicts = collections.Counter(c["verdict"] for t in traces.values() for k in t.get("claim_checks", [])
                                   for c in k["claims"])
    print("\n== claim verdicts:", dict(verdicts))
    live = [c for c in calls if (c["tokens_in"] or c["tokens_out"])]
    by = collections.defaultdict(lambda: [0, 0, 0])
    for c in live:
        entry = by[(c["purpose"], c["model"].split("/")[-1])]
        entry[0] += 1
        entry[1] += c["tokens_in"]
        entry[2] += c["tokens_out"]
    print("\n== calls by purpose and model (calls, tokens in, tokens out)")
    for key, value in sorted(by.items()):
        print(" ", key, value)
    n = len(traces)
    print(f"per case: calls={len(live) / n:.2f} max={max(t['usage']['calls'] for t in traces.values())} "
          f"in={sum(c['tokens_in'] for c in live) / n:.0f} out={sum(c['tokens_out'] for c in live) / n:.0f}")
    print(f"wall={summary['wall_seconds']}s cases/min={summary['cases_per_minute']} "
          f"first20={summary['cases_per_minute_first_20']} workers={summary['workers']} "
          f"cached_calls={summary['model_calls_cached']}")
    print("\n== rationales (chosen before the run)")
    for case_id in read_sample(dataset, list(select(dataset))):
        r = dataset.requests[case_id]
        t = traces.get(case_id)
        if not t:
            continue
        print(f"\n--- {case_id} {r.campaign_id} {r.objective} budget=${r.budget} claims={t.get('claims_status')}")
        print("Q:", r.question)
        print("allocations:", t["row"]["allocations_json"], "unallocated:", t["row"]["unallocated_budget_usd"])
        print("R:", t["row"]["rationale"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--report")
    parser.add_argument("--dataset", default=str(DATASET))
    args = parser.parse_args()
    dataset = Dataset(args.dataset)
    if args.report:
        report(dataset, args.report)
        return
    cases = select(dataset)
    print(" ".join(cases))
    print("objectives:", dict(collections.Counter(dataset.requests[c].objective for c in cases)))
    print("campaigns:", len({dataset.requests[c].campaign_id for c in cases}))
    print("read sample:", read_sample(dataset, cases))


if __name__ == "__main__":
    main()
