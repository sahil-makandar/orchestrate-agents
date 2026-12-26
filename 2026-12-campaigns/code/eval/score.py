"""Field-by-field scorer against sample_output.csv.

python code/eval/score.py                 # engine-only rows, dev split
python code/eval/score.py --rows out.csv  # score a generated file
python code/eval/score.py --split holdout --final
--split all prints totals only (no per-case detail), so holdout cases stay unexamined.
"""
from __future__ import annotations

import argparse
import csv
import json
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import engine, writer  # noqa: E402
from agent.data import DATASET, Dataset  # noqa: E402
from eval import split as split_module  # noqa: E402


def read_rows(path):
    with open(path, encoding="utf-8-sig", newline="") as handle:
        return {r["case_id"]: r for r in csv.DictReader(handle)}


def engine_rows(dataset, case_ids):
    rows = {}
    for case_id in case_ids:
        bundle = dataset.bundle(case_id)
        rows[case_id] = writer.build_row(bundle, engine.run(bundle))
    return rows


def _pair(item):
    return item.get("ad_variant_id"), (item.get("scope") or {}).get("scope_id")


def fields(row):
    """Flattens one row into {field name: comparable value}."""
    load = lambda c: json.loads(row[c])
    allocations = load("allocations_json")
    metrics = {_pair(m): m for m in load("decision_metrics_json")}
    comparisons = load("comparisons_json")
    analyzed = sorted((c["comparison_id"], tuple(c["arms"])) for c in comparisons if c["status"] == "analyzed")
    proposed = [c for c in comparisons if c["status"] == "proposed"]
    out = {
        "allocations": sorted((*_pair(a), float(a["allocation_usd"])) for a in allocations),
        "allocation_order": [_pair(a) for a in allocations],
        "unallocated": Fraction(row["unallocated_budget_usd"]),
        "metric_pairs": sorted(metrics),
        "analyzed_comparisons": analyzed,
        "proposed_test_count": len(proposed),
        "test_numbers": [(c.get("estimated_cost_usd"), c.get("available_for_test_usd"), c.get("fits_budget"),
                          c.get("fits_deadline")) for c in proposed if "estimated_cost_usd" in c],
        "creative_count": len(load("creative_recommendations_json")),
        "evidence_ids": {e["source_id"] for e in load("evidence_refs_json")},
    }
    per_metric = {}
    for key, m in metrics.items():
        item = {"spend_usd": m.get("spend_usd"), "qualifying_outcomes": m.get("qualifying_outcomes")}
        for block in ("primary", "secondary"):
            for name, value in m[block].items():
                if name not in ("numerator", "denominator"):
                    item[f"{block}.{name}"] = value
        per_metric[key] = item
    out["metrics"] = per_metric
    return out


METRIC_FIELDS = ["spend_usd", "qualifying_outcomes", "primary.name", "primary.value", "primary.unit",
                 "primary.status", "secondary.name", "secondary.value", "secondary.unit", "secondary.status",
                 "secondary.operator", "secondary.limit", "secondary.meets_limit"]
EXACT = ["allocations", "unallocated", "metric_pairs", "analyzed_comparisons", "proposed_test_count",
         "test_numbers"]


def score(expected: dict, produced: dict, case_ids):
    totals = {name: [0, 0] for name in EXACT + ["allocation_order", "creative_present"] + METRIC_FIELDS}
    evidence = {"hit": 0, "expected": 0, "produced": 0}
    detail = {}

    def tally(case_id, name, ok, note=""):
        totals[name][0] += bool(ok)
        totals[name][1] += 1
        if not ok:
            detail.setdefault(case_id, []).append(f"{name} {note}".strip())

    for case_id in case_ids:
        want = fields(expected[case_id])
        if case_id not in produced:
            detail[case_id] = ["no row produced"]
            for name in EXACT:
                totals[name][1] += 1
            continue
        got = fields(produced[case_id])
        for name in EXACT:
            tally(case_id, name, want[name] == got[name], f"expected {want[name]} got {got[name]}")
        tally(case_id, "allocation_order", want["allocation_order"] == got["allocation_order"])
        tally(case_id, "creative_present", bool(want["creative_count"]) == bool(got["creative_count"]))
        for key, item in want["metrics"].items():
            mine = got["metrics"].get(key, {})
            for name in METRIC_FIELDS:
                if name in ("spend_usd", "qualifying_outcomes") and item.get(name) is None:
                    continue
                tally(case_id, name, name in mine and mine[name] == item.get(name),
                      f"{key} expected {item.get(name)} got {mine.get(name)}")
        evidence["hit"] += len(want["evidence_ids"] & got["evidence_ids"])
        evidence["expected"] += len(want["evidence_ids"])
        evidence["produced"] += len(got["evidence_ids"])
    return totals, evidence, detail


def all_exact(detail_for_case):
    return not [d for d in detail_for_case if d.split()[0] not in ("allocation_order", "creative_present")]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--rows", help="generated CSV to score; default runs the engine with default rules")
    parser.add_argument("--split", choices=["dev", "holdout", "all"], default="dev")
    parser.add_argument("--final", action="store_true", help="required to see holdout results")
    args = parser.parse_args()
    if args.split == "holdout" and not args.final:
        parser.error("holdout is scored once, at the end: pass --final")
    split = split_module.load()
    case_ids = split["dev"] + split["holdout"] if args.split == "all" else split[args.split]
    expected = read_rows(Path(args.dataset) / "sample_output.csv")
    produced = read_rows(args.rows) if args.rows else engine_rows(Dataset(args.dataset), case_ids)
    totals, evidence, detail = score(expected, produced, case_ids)
    print(f"split={args.split} cases={len(case_ids)}")
    for name, (hit, total) in totals.items():
        print(f"  {name:24s} {hit}/{total}")
    print(f"  evidence_ids             recall {evidence['hit']}/{evidence['expected']} "
          f"precision {evidence['hit']}/{evidence['produced']}")
    exact = sum(all_exact(detail.get(c, [])) for c in case_ids)
    print(f"  cases with every exact field right: {exact}/{len(case_ids)}")
    if args.split != "all":
        for case_id, notes in detail.items():
            print(f"  {case_id}: " + " | ".join(n[:200] for n in notes[:4]))


if __name__ == "__main__":
    main()
