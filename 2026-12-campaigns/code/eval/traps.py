"""Trap suite: scored cases with expected behaviour taken from the raw records (see eval_traps.md).

python code/eval/traps.py                 # default rules, then with the hand-written readings
python code/eval/traps.py --rows out.csv  # score a generated file
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from agent import checks, engine, writer  # noqa: E402
from agent.data import DATASET, Dataset  # noqa: E402
from agent.reading import Reading  # noqa: E402
from eval.score import read_rows  # noqa: E402


def alloc(*items):
    return {(ad, scope): amount for ad, scope, amount in items}


def primary(ad, scope, value, status="confirmed"):
    return ("primary", ad, scope, value, status)


EXPECTED = {
    "case_50": dict(allocations=alloc(("ad_01", "scope_287", 47), ("ad_05", "scope_288", 68)), unallocated=51,
                    test=dict(estimated_cost_usd=50, available_for_test_usd=51, fits_budget=True,
                              fits_deadline=True)),
    "case_62": dict(allocations=alloc(("ad_136", "scope_675", 62)), unallocated=63),
    "case_164": dict(allocations=alloc(("ad_01", "scope_400", 120)), unallocated=0,
                     metrics=[primary("ad_01", "scope_400", 4.86)], cites=["outcome-report_1879"],
                     not_cited=["outcome-report_5212", "outcome-report_1882"]),
    "case_59": dict(allocations=alloc(("ad_101", "scope_340", 135)), unallocated=0,
                    metrics=[primary("ad_101", "scope_340", 46.65, "projected"),
                             primary("ad_102", "scope_340", 26, "projected")], not_cited=["ad-limit_738"]),
    "case_38": dict(allocations=alloc(("ad_67", "scope_329", 145)), unallocated=0,
                    meets=[("ad_67", "scope_329", True)]),
    "case_54": dict(allocations=alloc(("ad_41", "scope_336", 150)), unallocated=10,
                    metrics=[primary("ad_41", "scope_336", 11, "projected"),
                             primary("ad_42", "scope_336", 7, "projected")]),
    "case_83": dict(allocations=alloc(("ad_76", "scope_356", 77)), unallocated=78, comparisons=0,
                    metrics=[primary("ad_75", "scope_356", None, "pending")]),
    "case_43": dict(allocations=alloc(("ad_41", "scope_333", 160)), unallocated=0,
                    cites=["outcome-report_1643"]),
    "case_72": dict(allocations=alloc(("ad_85", "scope_1097", 120)), unallocated=0,
                    metrics=[primary("ad_85", "scope_1097", 5.23)], no_peer_metrics=True, no_peer_target=True),
    "case_37": dict(allocations=alloc(("ad_98", "scope_655", 65), ("ad_98", "scope_656", 35)), unallocated=30,
                    not_cited=["outcome-report_2773"]),
    # reserves
    "case_121": dict(allocations=alloc(("ad_92", "scope_319", 52), ("ad_93", "scope_320", 70)), unallocated=62,
                     test=dict(estimated_cost_usd=60, available_for_test_usd=62, fits_budget=True),
                     test_absent=["fits_deadline"]),
    "case_99": dict(allocations=alloc(("ad_67", "scope_1111", 145)), unallocated=0, no_peer_metrics=True),
}


def _why(source_id, reason):
    return {"source_id": source_id, "reason": reason}


# What a correct model reading should contain. These exercise the engine's rule vocabulary without a model.
HAND_READINGS = {
    "case_164": {"snapshots": [{"delivery_id": "delivery_923", "kind": "outcome",
                                "use_report_id": "outcome-report_1879",
                                **_why("outcome-report_1879", "Latest signed reconciliation; export is operational")}]},
    "case_59": {
        "value_per_outcome": [{"usd": "9.20", "ad_id": "ad_101", **_why("ad-limit_737", "Signed booking terms")},
                              {"usd": "6.30", "ad_id": "ad_102", **_why("ad-limit_739", "Signed booking terms")}],
        "projection": _why("case_59", "Question defines the projection"),
        "limits": [{"scope_id": "scope_340", "ad_id": "ad_101", "indivisible": True,
                    **_why("ad-limit_737", "Full booking")},
                   {"scope_id": "scope_340", "ad_id": "ad_102", "indivisible": True,
                    **_why("ad-limit_739", "Full booking")}],
        "rules": [{"type": "max_one_booking", "params": {}, **_why("case_59", "Use at most one")}]},
    "case_54": {
        "projection": _why("case_54", "Question defines the projection"),
        "limits": [{"scope_id": "scope_336", "ad_id": "ad_41", "indivisible": True,
                    **_why("ad-limit_713", "Indivisible block")},
                   {"scope_id": "scope_336", "ad_id": "ad_42", "indivisible": True,
                    **_why("ad-limit_715", "Indivisible block")}],
        "rules": [{"type": "max_one_booking", "params": {}, **_why("case_54", "At most one block")}]},
    "case_43": {"rules": [{"type": "min_confirmed_outcomes", "params": {"count": 9},
                           **_why("case_43", "Question requires 9 confirmed outcomes")}]},
    "case_50": {"creative": [{"ad_id": "ad_01", "element": "copy", "proposed_change": "Name the model check first."}],
                "comparisons": {"proposed": {
        "wanted": True, "arms": ["current creative", "model-check first"], "varied": ["model check prompt"],
        "held_fixed": ["audience", "placement"], "price_per_arm": 22, "n_arms": 2, "fees": 6,
        "start": "2026-01-28", "required_per_arm": 15, "available_per_arm": 34, "assigned_per_day": 18,
        "review_days": 2, "result_needed_by": "2026-01-31", "source_ids": ["ad-limit_10"]}}},
    "case_121": {"creative": [{"ad_id": "ad_92", "element": "size cue", "proposed_change": "Show the size cue first."}],
                 "comparisons": {"proposed": {
        "wanted": True, "arms": ["current creative", "size cue first"], "varied": ["size cue timing"],
        "held_fixed": ["audience", "placement"], "price_per_arm": 27, "n_arms": 2, "fees": 6,
        "source_ids": ["case_121"]}}},
}


def check_case(case_id, row):
    """Returns a list of differences from the expected behaviour."""
    want = EXPECTED[case_id]
    problems = []
    got = {(a["ad_variant_id"], a["scope"]["scope_id"]): a["allocation_usd"]
           for a in json.loads(row["allocations_json"])}
    if got != want["allocations"]:
        problems.append(f"allocations {got} != {want['allocations']}")
    if Fraction(row["unallocated_budget_usd"]) != want["unallocated"]:
        problems.append(f"unallocated {row['unallocated_budget_usd']} != {want['unallocated']}")
    metrics = {(m["ad_variant_id"], m["scope"]["scope_id"]): m for m in json.loads(row["decision_metrics_json"])}
    for _, ad, scope, value, status in want.get("metrics", []):
        m = metrics.get((ad, scope), {}).get("primary", {})
        if (m.get("value"), m.get("status")) != (value, status):
            problems.append(f"{ad}@{scope} primary {m.get('value')}/{m.get('status')} != {value}/{status}")
    for ad, scope, value in want.get("meets", []):
        if metrics.get((ad, scope), {}).get("secondary", {}).get("meets_limit") is not value:
            problems.append(f"{ad}@{scope} meets_limit != {value}")
    comparisons = json.loads(row["comparisons_json"])
    if "comparisons" in want and len(comparisons) != want["comparisons"]:
        problems.append(f"{len(comparisons)} comparisons, expected {want['comparisons']}")
    if "test" in want:
        test = next((c for c in comparisons if c["status"] == "proposed"), {})
        for key, value in want["test"].items():
            if test.get(key) != value:
                problems.append(f"test {key}={test.get(key)} != {value}")
        for key in want.get("test_absent", []):
            if key in test:
                problems.append(f"test {key} should be absent")
    cited = {e["source_id"] for e in json.loads(row["evidence_refs_json"])}
    problems += [f"{s} not cited" for s in want.get("cites", []) if s not in cited]
    problems += [f"{s} must not be cited" for s in want.get("not_cited", []) if s in cited]
    if want.get("no_peer_target"):
        for c in comparisons:
            if re.search(r"benchmark|engagement|meesho (?:rate|target)", c.get("decision_rule") or "", re.I):
                problems.append(f"decision rule uses a peer target: {c['decision_rule'][:120]}")
    if want.get("no_peer_metrics") and any(ad in ("ad_88", "ad_91") for ad, _ in metrics):
        problems.append("peer ad in decision metrics")
    return problems


def run_engine(dataset, case_id, reading_dict=None):
    bundle = dataset.bundle(case_id)
    reading = Reading.from_dict(reading_dict)
    result = engine.run(bundle, reading)
    row = writer.build_row(bundle, result, reading)
    hard = [f for f in checks.check_row(row, bundle, result, reading) if f.hard]
    return row, [f"check {f.check}: {f.message}" for f in hard]


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--rows")
    args = parser.parse_args()
    if args.rows:
        rows = read_rows(args.rows)
        for case_id in EXPECTED:
            problems = check_case(case_id, rows[case_id]) if case_id in rows else ["no row"]
            print(f"{case_id}: {'PASS' if not problems else 'FAIL ' + '; '.join(problems)}")
        return
    dataset = Dataset(args.dataset)
    for case_id in EXPECTED:
        row, hard = run_engine(dataset, case_id)
        default = check_case(case_id, row) + hard
        line = f"{case_id:9s} default={'PASS' if not default else 'FAIL'}"
        if case_id in HAND_READINGS:
            row, hard = run_engine(dataset, case_id, HAND_READINGS[case_id])
            with_reading = check_case(case_id, row) + hard
            line += f"  with_reading={'PASS' if not with_reading else 'FAIL ' + '; '.join(with_reading)}"
        print(line)
        if default:
            print("            default: " + "; ".join(default)[:300])


if __name__ == "__main__":
    main()
