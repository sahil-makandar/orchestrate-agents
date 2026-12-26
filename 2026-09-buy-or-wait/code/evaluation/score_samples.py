#!/usr/bin/env python3
"""Score the engine against dataset/sample_requests.csv (25 solved rows).

Usage: python code/evaluation/score_samples.py [--no-llm] [--verbose]

Prints per-field accuracy and a per-row diff table for any field mismatch,
so regressions during calibration are visible immediately. This is a
development/calibration tool, not part of the graded submission pipeline.
"""
from __future__ import annotations

import argparse
import csv
import sys
from decimal import Decimal
from pathlib import Path

THIS_DIR = Path(__file__).resolve().parent
CODE_DIR = THIS_DIR.parent
REPO_ROOT = CODE_DIR.parent
sys.path.insert(0, str(CODE_DIR))

from boa.env import load_dotenv_if_present  # noqa: E402

load_dotenv_if_present()

from boa.config import default_policy_path, load_policy  # noqa: E402
from boa.decide import decide  # noqa: E402
from boa.explain import explain  # noqa: E402
from boa.loading import Dataset, load_events, load_exchange_rates, load_images  # noqa: E402
from boa.loading import load_messages, load_payment_options, load_profiles, load_requests  # noqa: E402
from boa.money import annotate_home_amounts, fmt_plan_amount, fmt_safe_amount  # noqa: E402
from boa.evidence.apply import apply_message_facts, resolve_blank_amounts  # noqa: E402
from boa.evidence.usage import UsageLedger, write_usage_report  # noqa: E402
from main import build_image_resolver, build_message_extractor, format_changes, format_plan  # noqa: E402


def _scoped_image_resolver(dataset, policy, ledger, user_ids):
    """Only calls the real image resolver for the given user_ids -- when
    scoring just the 25 samples, the other 250 users' images are irrelevant
    to every field this script checks, so resolving them would spend real
    tokens on nothing that gets read. main.py (the real submission run)
    does NOT use this scoping -- it scores every user.
    """
    inner = build_image_resolver(dataset, policy, ledger)

    def resolve(image_ref, event):
        if event.user_id not in user_ids:
            return None
        return inner(image_ref, event)

    return resolve


def _scoped_message_extractor(dataset, policy, ledger, user_ids):
    inner = build_message_extractor(dataset, policy, ledger)

    def extract(message):
        if message.user_id not in user_ids:
            return None
        return inner(message)

    return extract


def load_sample_dataset(dataset_dir: Path) -> tuple[Dataset, list[dict]]:
    """Loads the full Dataset (profiles/events/etc. cover all 275 users) but
    swaps in sample_requests.csv rows as the request set, and returns the
    raw ground-truth rows for comparison."""
    d = dataset_dir
    profiles = load_profiles(d / "financial_profiles.csv")
    events = load_events(d / "financial_events.csv")
    rates = load_exchange_rates(d / "exchange_rates.csv")
    options = load_payment_options(d / "request_payment_options.csv")
    messages = load_messages(d / "messages.csv")
    images = load_images(d / "images.csv")
    requests = load_requests(d / "sample_requests.csv")  # only reads the input columns
    dataset = Dataset(
        profiles=profiles, events=events, rates=rates, requests=requests,
        options=options, messages=messages, images=images,
    )
    with open(d / "sample_requests.csv", encoding="utf-8-sig", newline="") as f:
        gt_rows = list(csv.DictReader(f))
    return dataset, gt_rows


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dataset", default=str(REPO_ROOT / "dataset"))
    ap.add_argument("--config", default=str(default_policy_path()))
    ap.add_argument("--no-llm", action="store_true")
    ap.add_argument("--verbose", action="store_true")
    ap.add_argument("--usage-report", default=None, help="write a token-usage report to this path")
    args = ap.parse_args(argv)

    policy = load_policy(args.config)
    dataset, gt_rows = load_sample_dataset(Path(args.dataset))
    sample_user_ids = {r.user_id for r in dataset.requests}

    ledger = UsageLedger()
    image_resolver = None
    message_extractor = None
    if not args.no_llm:
        try:
            image_resolver = _scoped_image_resolver(dataset, policy, ledger, sample_user_ids)
        except Exception as ex:
            print(f"warning: no image resolver ({ex}); using fallback", file=sys.stderr)
        try:
            message_extractor = _scoped_message_extractor(dataset, policy, ledger, sample_user_ids)
        except Exception as ex:
            print(f"warning: no message extractor ({ex}); skipping message evidence", file=sys.stderr)

    resolve_blank_amounts(dataset, policy, image_resolver=image_resolver)

    if message_extractor is not None:
        facts = [f for m in dataset.messages if (f := message_extractor(m)) is not None]
        applied_notes = apply_message_facts(dataset, facts, policy)
        if args.verbose:
            print(f"\n{len(facts)} message fact(s) extracted (scoped to sample users):")
            for f in facts:
                note = applied_notes.get(f.message_id, "")
                hint = f" category/hint={f.category!r}" if f.category else ""
                print(
                    f"  {f.message_id} user={f.user_id} kind={f.kind} "
                    f"confidence={f.confidence}{hint} -> {note}"
                )
            print()

    annotate_home_amounts(dataset)

    fields = [
        "amount_safe_to_pay", "affordability_status", "recommended_payment_method",
        "payment_plan", "earliest_date_for_full_payment", "spending_changes_needed",
    ]
    hits = {f: 0 for f in fields}
    abs_errs = []
    rel_errs = []
    n = len(dataset.requests)

    for request, gt in zip(dataset.requests, gt_rows):
        profile = dataset.profiles[request.user_id]
        d = decide(request, profile, dataset, policy)
        got = {
            "amount_safe_to_pay": fmt_safe_amount(d.amount_safe_to_pay),
            "affordability_status": d.affordability_status,
            "recommended_payment_method": d.recommended_payment_method,
            "payment_plan": format_plan(d.payments),
            "earliest_date_for_full_payment": (
                d.earliest_date_for_full_payment.isoformat() if d.earliest_date_for_full_payment else ""
            ),
            "spending_changes_needed": format_changes(d.changes),
        }
        safe_gt = Decimal(gt["amount_safe_to_pay"])
        safe_got = d.amount_safe_to_pay
        abs_err = abs(safe_got - safe_gt)
        abs_errs.append(abs_err)
        rel_errs.append(float(abs_err) / max(1.0, float(safe_gt)))

        row_mismatch = []
        for f in fields:
            if f == "amount_safe_to_pay":
                if abs_err < Decimal("0.02"):
                    hits[f] += 1
                else:
                    row_mismatch.append(f)
            elif got[f] == gt[f]:
                hits[f] += 1
            else:
                row_mismatch.append(f)

        if row_mismatch and args.verbose:
            print(f"-- {request.request_id} mismatch: {row_mismatch}")
            for f in row_mismatch:
                print(f"     {f:32s} exp={gt[f]!r}")
                print(f"     {'':32s} got={got[f]!r}")

    print()
    print(f"Scored {n} sample rows (--no-llm={args.no_llm})")
    for f in fields:
        print(f"  {f:32s} {hits[f]:2d}/{n}  ({100*hits[f]/n:5.1f}%)")
    print(f"  amount_safe_to_pay mean abs err   {sum(abs_errs)/n:.2f}")
    print(f"  amount_safe_to_pay mean rel err   {100*sum(rel_errs)/n:.1f}%")

    if ledger.records:
        t = ledger.totals()
        print()
        print(
            f"LLM spend this run: {t['calls']} calls, "
            f"{t['input_tokens']:,} in / {t['output_tokens']:,} out tokens "
            f"(scoped to the {len(sample_user_ids)} sample users only)"
        )
        for model, stats in sorted(ledger.by_model().items()):
            print(f"  {model}: {stats['calls']} calls")

    if args.usage_report:
        write_usage_report(ledger, policy, n, args.usage_report)
        print(f"Wrote usage report to {args.usage_report}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
