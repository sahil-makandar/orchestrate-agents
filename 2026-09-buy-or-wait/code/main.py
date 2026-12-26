#!/usr/bin/env python3
"""Buy or Wait? -- entry point.

Usage:
    python code/main.py [--dataset DIR] [--out FILE] [--config FILE] [--no-llm] [--limit N]

Defaults write the final predictions to <repo root>/output.csv (README.md:
"Write the final predictions to output.csv in the repository root" --
dataset/output.csv is only the blank reference template and is never
written to).

Setup:
    pip install -r code/requirements.txt
    cp .env.example .env              # then fill in ANTHROPIC_API_KEY
                                       # optional; omit the key, delete .env,
                                       # or pass --no-llm to run fully
                                       # deterministically instead (blank
                                       # image-only amounts fall back to a
                                       # same-category median)
    python code/main.py
"""
from __future__ import annotations

import argparse
import csv
import sys
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
REPO_ROOT = THIS_DIR.parent
sys.path.insert(0, str(THIS_DIR))

from boa.env import load_dotenv_if_present  # noqa: E402

load_dotenv_if_present()

from boa.config import default_policy_path, load_policy  # noqa: E402
from boa.decide import decide  # noqa: E402
from boa.evidence.apply import resolve_blank_amounts  # noqa: E402
from boa.explain import explain  # noqa: E402
from boa.loading import load_dataset  # noqa: E402
from boa.money import annotate_home_amounts, fmt_plan_amount, fmt_safe_amount  # noqa: E402
from boa.validate import validate_rows  # noqa: E402

OUTPUT_COLUMNS = [
    "request_id",
    "amount_safe_to_pay",
    "affordability_status",
    "recommended_payment_method",
    "payment_plan",
    "earliest_date_for_full_payment",
    "spending_changes_needed",
    "decision_explanation",
]


def format_plan(payments) -> str:
    if not payments:
        return "none"
    return "|".join(f"{d.isoformat()}:{fmt_plan_amount(a)}" for d, a in payments)


def format_changes(changes) -> str:
    if not changes:
        return "none"
    parts = []
    for c in changes:
        if c.kind == "stop":
            parts.append(f"stop:{c.event_id}")
        else:
            parts.append(f"reduce_to:{c.event_id}:{fmt_plan_amount(c.new_amount)}")
    return "|".join(parts)


def build_rows(dataset, policy, on_progress=None) -> list[dict]:
    rows = []
    total = len(dataset.requests)
    for i, request in enumerate(dataset.requests, 1):
        profile = dataset.profiles[request.user_id]
        d = decide(request, profile, dataset, policy)
        exp = explain(d, request, profile)
        rows.append(
            {
                "request_id": request.request_id,
                "amount_safe_to_pay": fmt_safe_amount(d.amount_safe_to_pay),
                "affordability_status": d.affordability_status,
                "recommended_payment_method": d.recommended_payment_method,
                "payment_plan": format_plan(d.payments),
                "earliest_date_for_full_payment": (
                    d.earliest_date_for_full_payment.isoformat()
                    if d.earliest_date_for_full_payment
                    else ""
                ),
                "spending_changes_needed": format_changes(d.changes),
                "decision_explanation": exp,
            }
        )
        if on_progress:
            on_progress(i, total)
    return rows


def build_image_resolver(dataset, policy, ledger):
    from boa.evidence.images import make_image_resolver

    return make_image_resolver(dataset, policy, ledger=ledger)


def build_message_extractor(dataset, policy, ledger):
    from boa.evidence.messages import make_message_extractor

    return make_message_extractor(dataset, policy, ledger=ledger)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--dataset", default=str(REPO_ROOT / "dataset"), help="dataset/ directory")
    ap.add_argument("--out", default=str(REPO_ROOT / "output.csv"), help="output CSV path")
    ap.add_argument("--config", default=str(default_policy_path()), help="policy.yaml path")
    ap.add_argument("--no-llm", action="store_true", help="skip image/message LLM evidence entirely")
    ap.add_argument("--limit", type=int, default=None, help="only process the first N requests (debug)")
    ap.add_argument("--quiet", action="store_true", help="suppress progress output")
    ap.add_argument("--usage-report", default=None, help="write a token-usage report to this path")
    ap.add_argument("--debug-facts", action="store_true", help="print every extracted message fact and how it was applied")
    args = ap.parse_args(argv)

    policy = load_policy(args.config)
    dataset = load_dataset(args.dataset)

    from boa.evidence.usage import UsageLedger

    ledger = UsageLedger()

    image_resolver = None
    message_extractor = None
    if not args.no_llm and policy.get("llm", {}).get("enabled", True):
        try:
            image_resolver = build_image_resolver(dataset, policy, ledger)
        except Exception as ex:  # missing key, missing package, network, etc.
            print(f"warning: LLM image resolver unavailable ({ex}); using deterministic fallback", file=sys.stderr)
        try:
            message_extractor = build_message_extractor(dataset, policy, ledger)
        except Exception as ex:
            print(f"warning: LLM message extractor unavailable ({ex}); skipping message evidence", file=sys.stderr)

    resolve_blank_amounts(dataset, policy, image_resolver=image_resolver)

    message_notes = {}
    if message_extractor is not None:
        from boa.evidence.apply import apply_message_facts

        facts = []
        for i, m in enumerate(dataset.messages, 1):
            fact = message_extractor(m)
            if fact is not None:
                facts.append(fact)
            if not args.quiet and (i % 50 == 0 or i == len(dataset.messages)):
                print(f"  ... {i}/{len(dataset.messages)} messages classified", file=sys.stderr)
        message_notes = apply_message_facts(dataset, facts, policy)
        if args.debug_facts:
            print(f"\n{len(facts)} message fact(s) extracted (of {len(dataset.messages)} messages):", file=sys.stderr)
            for f in facts:
                note = message_notes.get(f.message_id, "")
                hint = f" category/hint={f.category!r}" if f.category else ""
                print(
                    f"  {f.message_id} user={f.user_id} kind={f.kind} "
                    f"confidence={f.confidence}{hint} -> {note}",
                    file=sys.stderr,
                )
            print(file=sys.stderr)

    annotate_home_amounts(dataset)

    if args.limit:
        dataset.requests = dataset.requests[: args.limit]

    def progress(i, total):
        if not args.quiet and (i % 25 == 0 or i == total):
            print(f"  ... {i}/{total} requests decided", file=sys.stderr)

    rows = build_rows(dataset, policy, on_progress=progress)

    errs = validate_rows(rows, dataset.requests, dataset.options)
    if errs:
        print(f"VALIDATION: {len(errs)} issue(s) found:", file=sys.stderr)
        for e in errs[:50]:
            print("  -", e, file=sys.stderr)
        if len(errs) > 50:
            print(f"  ... and {len(errs) - 50} more", file=sys.stderr)

    out_path = Path(args.out)
    out_path.parent.mkdir(parents=True, exist_ok=True)
    with open(out_path, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=OUTPUT_COLUMNS)
        w.writeheader()
        for row in rows:
            w.writerow(row)
    print(f"Wrote {len(rows)} rows to {out_path}")

    if message_notes:
        kinds = {}
        for note in message_notes.values():
            key = note.split(" ")[0] if note != "no_impact" else "no_impact"
            kinds[key] = kinds.get(key, 0) + 1
        print(f"Message evidence applied: {dict(sorted(kinds.items()))}", file=sys.stderr)

    if args.usage_report:
        from boa.evidence.usage import write_usage_report

        write_usage_report(ledger, policy, len(rows), args.usage_report)
        print(f"Wrote usage report to {args.usage_report}")

    return 1 if errs else 0


if __name__ == "__main__":
    raise SystemExit(main())
