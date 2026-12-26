"""Entry point.

python code/main.py                                  # every scored request -> ./output.csv
python code/main.py --split dev --out runs/dev.csv   # subsets: dev | traps | holdout | probe (50 scored)
python code/main.py --cases case_50 case_62 --out some.csv
python code/main.py --no-model --out some.csv        # engine default rules only
Traces and the run summary go to code/runs/<run-id>/. Every model call is cached, so a re-run resumes.
"""
from __future__ import annotations

import argparse
import collections
import json
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

CODE = Path(__file__).resolve().parent
sys.path.insert(0, str(CODE))
from agent import checks, claims, engine, pipeline, writer  # noqa: E402
from agent.data import DATASET, Dataset  # noqa: E402
from agent.llm import LLMClient, ProviderError  # noqa: E402
from agent.media import load_descriptions  # noqa: E402


def select(dataset, args):
    """The case ids the command line asks for."""
    if args.cases:
        return args.cases
    if args.split == "traps":
        from eval.traps import EXPECTED
        return list(EXPECTED)[:10]
    if args.split == "probe":
        from eval import probe
        return probe.select(dataset)
    if args.split:
        from eval import split
        return split.load()[args.split]
    return [c for c, r in dataset.requests.items() if r.source == "scored"]


def engine_only(dataset, cases, out):
    """Default rules only, no model: writes the CSV and prints the check results."""
    rows, failures, flags = [], collections.Counter(), collections.Counter()
    for case_id in cases:
        bundle = dataset.bundle(case_id)
        result = engine.run(bundle)
        row = writer.build_row(bundle, result)
        rows.append(row)
        for failure in checks.check_row(row, bundle, result):
            failures[(failure.check, failure.hard)] += 1
        flags.update({f.split(":")[0] for f in result.flags})
    writer.write_csv(out, rows)
    print(f"rows={len(rows)} file_contract_failures={len(checks.check_file(out, cases))}")
    print("check failures:", {f"{k} ({'hard' if h else 'soft'})": v for (k, h), v in failures.items()} or "none")
    print("cases per flag:", dict(flags))


def _replay_earlier(client, earlier_runs: list) -> None:
    """Marks the answered calls of earlier runs for reuse, so unchanged cases come out unchanged."""
    for earlier in earlier_runs:  # reuse the replies that run used, so unchanged cases come out unchanged
        for line in (client.run_dir.parent / earlier / "calls.jsonl").read_text(encoding="utf-8").splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue  # a run that was stopped can leave a half-written last line
            if not record["error"]:
                client.replay.add(record["key"])


def _summary(run_id: str, cases: list, args, out, client, traces: dict, crashed: dict, queue: dict,
             finished: list, wall: float) -> dict:
    """The run summary written to summary.json: speed, calls, tokens, statuses, fallbacks and contract failures."""
    calls = [json.loads(line) for line in (client.run_dir / "calls.jsonl").read_text(encoding="utf-8").splitlines()]
    causes = {"provider": [], "model": []}
    for case_id, t in traces.items():
        for stage, key in (("reading", "reading_fallback_cause"), ("text", "prose_fallback_cause")):
            if t.get(key):
                causes[t[key]].append(f"{case_id}:{stage}")
        if t.get("claims_status") == "unchecked":
            causes[t.get("claims_cause", "model")].append(f"{case_id}:unchecked")
    fallbacks = {c: {"stage": "reading", "reason": t["reading_fallback_reason"]}
                 for c, t in traces.items() if t["reading_status"] == "default_fallback"}
    fallbacks.update({c: {"stage": "crash", "reason": r} for c, r in crashed.items()})
    templates = {c: t.get("prose_fallback_reason") for c, t in traces.items() if t["prose_status"] == "template"}
    summary = {
        "run_id": run_id, "cases": len(cases), "workers": args.workers, "wall_seconds": round(wall, 1),
        "cases_per_minute": round(60 * len(cases) / wall, 2),
        "cases_per_minute_first_20": round(60 * 20 / finished[19], 2) if len(finished) >= 20 else None,
        "model_calls_live": sum(1 for x in calls if not x["cache_hit"]),
        "model_calls_cached": sum(1 for x in calls if x["cache_hit"]),
        "call_errors": dict(collections.Counter(f"{x['model']}: {x['error'][:40]}" for x in calls if x["error"])),
        "tokens_in": sum(x["tokens_in"] for x in calls), "tokens_out": sum(x["tokens_out"] for x in calls),
        "reading_status": dict(collections.Counter(t["reading_status"] for t in traces.values())),
        "prose_status": dict(collections.Counter(t["prose_status"] for t in traces.values())),
        "claims_status": dict(collections.Counter(t.get("claims_status") for t in traces.values())),
        "claim_templated": {c: t["claims_templated"] for c, t in traces.items() if t.get("claims_templated")},
        "review_status": dict(collections.Counter(t.get("review", {}).get("status") for t in traces.values())),
        "review_checkers": dict(collections.Counter(t.get("review", {}).get("checker") for t in traces.values())),
        "review_rewritten": {c: t["review"]["rewritten"] for c, t in traces.items() if t.get("review", {}).get("rewritten")},
        "review_templated": {c: t["review"]["templated"] for c, t in traces.items() if t.get("review", {}).get("templated")},
        "claim_checker_models": dict(collections.Counter(
            x["model"] for t in traces.values() for x in t.get("claim_checks", []))),
        "incomplete": {c: t["incomplete"] for c, t in traces.items() if t.get("incomplete")},
        "hard_failures": {c: t["hard_failures"] for c, t in traces.items() if t["hard_failures"]},
        "reading_fallbacks": fallbacks, "prose_templates": templates, "fallbacks_by_cause": causes,
        "retry_queue": queue,
        "file_contract_failures": [f.message for f in checks.check_file(out, cases)],
    }
    return summary


def run_model(dataset, cases, out, args):
    """Runs every case with the models or recorded replies; writes the CSV, traces and summary.json."""
    run_id = args.run_id or datetime.now().strftime("%Y%m%d-%H%M%S")
    if args.offline or args.recorded_first_pass:
        from agent.offline import OfflineClient
        client = OfflineClient(run_id)
    else:
        client = LLMClient(run_id)
    reviewer = None  # its own client, so the review has its own per-case budget
    if not args.no_review:
        reviewer = OfflineClient(run_id) if args.offline else LLMClient(run_id)
    _replay_earlier(client, args.replay or [])
    media = load_descriptions()
    traces_dir = client.run_dir / "traces"
    traces_dir.mkdir(exist_ok=True)
    rows, traces, crashed, queue, finished = {}, {}, {}, {}, []
    lock, started = threading.Lock(), time.monotonic()

    def routers():
        router = pipeline.Router(client)
        # one attempt on Groq: its free tier is small, so a 429 should move on rather than wait
        checker = pipeline.Router(client, chain=claims.CHAIN, next_on_invalid=True, attempts={"groq": 1, "nvidia": 3})
        return router, checker

    def run_pass(batch, workers, final):
        router, checker = routers()  # fresh circuit breakers for each pass

        def one(case_id):
            row, trace = pipeline.run_case(case_id, dataset, router, media, checker, final, reviewer,
                                           args.claim_check_all)
            (traces_dir / f"{case_id}.json").write_text(
                json.dumps(trace, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
            with lock:
                rows[case_id], traces[case_id] = row, trace
                finished.append(time.monotonic() - started)
                print(f"[{len(finished)}/{len(cases)} {finished[-1]:6.0f}s] {case_id} reading="
                      f"{trace['reading_status']} prose={trace['prose_status']} claims={trace.get('claims_status')} "
                      f"review={trace.get('review', {}).get('status')} {trace['seconds']}s", flush=True)

        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {pool.submit(one, c): c for c in batch}
            for future in as_completed(futures):
                case_id = futures[future]
                try:
                    future.result()
                except ProviderError as error:
                    queue[case_id] = str(error)[:200]
                    print(f"QUEUED {case_id}: provider unavailable", flush=True)
                except Exception as error:  # recorded, never hidden; the default row keeps the file complete
                    crashed[case_id] = repr(error)
                    bundle = dataset.bundle(case_id)
                    rows[case_id] = writer.build_row(bundle, engine.run(bundle))
                    print(f"CRASH {case_id}: {error!r}", flush=True)

    run_pass(cases, args.workers, final=False)
    if queue:
        print(f"retrying {len(queue)} queued cases", flush=True)
        time.sleep(90)
        for case_id in queue:
            client.reset_usage(case_id)
        run_pass(list(queue), max(2, args.workers // 2), final=True)
    wall = time.monotonic() - started
    writer.write_csv(out, [rows[c] for c in cases])
    summary = _summary(run_id, cases, args, out, client, traces, crashed, queue, finished, wall)
    (client.run_dir / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=1), encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=1))


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--no-model", action="store_true")
    parser.add_argument("--out")
    parser.add_argument("--dataset", default=str(DATASET))
    parser.add_argument("--cases", nargs="*")
    parser.add_argument("--split", choices=["dev", "traps", "holdout", "probe"])
    parser.add_argument("--workers", type=int, default=8)
    parser.add_argument("--run-id")
    parser.add_argument("--replay", nargs="*", help="run ids whose cached replies are preferred")
    parser.add_argument("--offline", action="store_true",
                        help="answer every model call from replay_replies.json: no keys, no network")
    parser.add_argument("--recorded-first-pass", action="store_true",
                        help="take the first pass from replay_replies.json and call the review models live")
    parser.add_argument("--no-review", action="store_true", help="skip the second pass over the text")
    parser.add_argument("--claim-check-all", action="store_true",
                        help="second pass: send every row to the claim checker, not only rows the code check fails")
    args = parser.parse_args()
    if (args.offline or args.recorded_first_pass) and (args.no_model or args.replay):
        parser.error("recorded replies cannot be combined with --no-model or --replay")
    dataset = Dataset(args.dataset)
    cases = select(dataset, args)
    out = Path(args.out) if args.out else CODE.parent / "output.csv"
    if not args.out and (args.cases or args.split or args.no_model):
        parser.error("--out is required for partial or engine-only runs; output.csv is for the full scored run")
    (engine_only if args.no_model else lambda d, c, o: run_model(d, c, o, args))(dataset, cases, out)


if __name__ == "__main__":
    main()
