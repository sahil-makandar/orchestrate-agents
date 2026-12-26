"""Shared token-usage ledger for the evidence layer's LLM calls.

One UsageLedger instance is created per run and passed to both the image
resolver and the message extractor, so main.py can write a single
evaluation/usage_report.md covering every model call in that run.
"""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass
class UsageRecord:
    kind: str  # "image" | "message"
    model: str
    input_tokens: int
    output_tokens: int
    ref_id: str  # event_id or message_id, for traceability


@dataclass
class UsageLedger:
    records: list = field(default_factory=list)

    def record(self, kind: str, model: str, input_tokens: int, output_tokens: int, ref_id: str) -> None:
        self.records.append(UsageRecord(kind, model, input_tokens, output_tokens, ref_id))

    def by_model(self) -> dict:
        out: dict[str, dict] = {}
        for r in self.records:
            m = out.setdefault(r.model, {"calls": 0, "input_tokens": 0, "output_tokens": 0})
            m["calls"] += 1
            m["input_tokens"] += r.input_tokens
            m["output_tokens"] += r.output_tokens
        return out

    def totals(self) -> dict:
        calls = len(self.records)
        input_tokens = sum(r.input_tokens for r in self.records)
        output_tokens = sum(r.output_tokens for r in self.records)
        return {"calls": calls, "input_tokens": input_tokens, "output_tokens": output_tokens}


def _cost(model_stats: dict, pricing: dict) -> float:
    rates = pricing.get(model_stats["_model"], {})
    in_rate = float(rates.get("input", 0))
    out_rate = float(rates.get("output", 0))
    return (model_stats["input_tokens"] / 1_000_000) * in_rate + (
        model_stats["output_tokens"] / 1_000_000
    ) * out_rate


def write_usage_report(ledger: UsageLedger, policy: dict, n_requests: int, path) -> None:
    """Writes evaluation/usage_report.md summarizing THIS run's LLM calls,
    per problem_statement.md's Token Usage and Cost
    Analysis section: providers/models, calls, input/output tokens, totals
    and per-request averages, estimated cost (per-model and overall).
    """
    pricing = policy.get("llm", {}).get("pricing_per_mtok", {})
    by_model = ledger.by_model()
    totals = ledger.totals()
    total_cost = 0.0

    lines = []
    lines.append("# Token Usage and Cost Report")
    lines.append("")
    lines.append(f"Run covered **{n_requests}** requests from `dataset/requests.csv`.")
    lines.append("")
    lines.append("Provider: **Anthropic** (Claude API, `anthropic` Python SDK).")
    lines.append("")
    lines.append("## Per-model usage")
    lines.append("")
    lines.append("| Model | Calls | Input tokens | Output tokens | Est. cost (USD) |")
    lines.append("|---|---:|---:|---:|---:|")
    if not by_model:
        lines.append("| _(no LLM calls in this run -- ran with `--no-llm` or no ANTHROPIC_API_KEY)_ | 0 | 0 | 0 | $0.00 |")
    for model, stats in sorted(by_model.items()):
        stats = dict(stats, _model=model)
        cost = _cost(stats, pricing)
        total_cost += cost
        lines.append(
            f"| {model} | {stats['calls']} | {stats['input_tokens']:,} | "
            f"{stats['output_tokens']:,} | ${cost:,.4f} |"
        )
    lines.append("")
    lines.append("## Overall totals")
    lines.append("")
    lines.append(f"- Model calls: **{totals['calls']}**")
    lines.append(f"- Input tokens: **{totals['input_tokens']:,}**")
    lines.append(f"- Output tokens: **{totals['output_tokens']:,}**")
    lines.append(f"- Total tokens: **{totals['input_tokens'] + totals['output_tokens']:,}**")
    if n_requests:
        lines.append(
            f"- Average tokens per request: **{(totals['input_tokens'] + totals['output_tokens']) / n_requests:,.1f}**"
        )
    lines.append(f"- Estimated total cost: **${total_cost:,.4f}**")
    if n_requests:
        lines.append(f"- Estimated cost per request: **${total_cost / n_requests:,.6f}**")
    lines.append("")
    lines.append("## Notes")
    lines.append("")
    lines.append(
        "- Image calls resolve the 16 blank-amount financial_events.csv rows from their linked "
        "image (dataset/images.csv). Message calls classify each of the 215 rows in "
        "dataset/messages.csv into one typed fact (boa/evidence/schema.py); most classify as "
        "`no_impact` and never change the ledger."
    )
    lines.append(
        "- Evidence responses are cached under `llm.cache_dir`; cached records keep their original "
        "model and token counts so an interrupted run can resume while the final report still "
        "reflects the model work used to produce the output."
    )
    lines.append(
        "- Every call runs at `output_config.effort: \"low\"` (single-field extraction / "
        "classification does not benefit from higher effort)."
    )
    lines.append(
        "- Pricing is Anthropic's first-party per-token rate at the time of this submission "
        "(config/policy.yaml -> llm.pricing_per_mtok); it is not fetched live."
    )
    lines.append(
        "- Running with `--no-llm`, or without `ANTHROPIC_API_KEY` set, produces a fully "
        "deterministic run with zero model calls (see README.md)."
    )
    lines.append("")

    parent = os.path.dirname(path)
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write("\n".join(lines))
