# Buy or Wait?

**HackerRank Orchestrate, September 2026. Rank #340 of 3,062, score 60.5/100.**
Challenge: https://github.com/interviewstreet/hackerrank-orchestrate-september26

Can this person afford a purchase now, pay in parts, or should they wait? The engine projects 90 days of income and
bills, then recommends a payment plan and any spending changes.

## Design in short

- Code makes every decision: balances, forecasts, payment options and ranking.
- The model only pulls facts out of images and messages, into a fixed schema. It never sees a balance or picks an answer.

## What I learned

- This was predictable and easy to test, but too rigid. The model had no say in cases where judgement mattered.
- Replies were parsed, not schema-enforced at the API, and there was no proper retry with backoff.
- Spending changes were treated as a last resort when they should have been part of the main answer.
- My scorer did not cover every output column, so weak columns went unnoticed for too long.

## Setup

HackerRank's data is not included. Get `dataset/` from the challenge link above and put it beside `code/`.

```bash
python -m venv .venv
.venv\Scripts\activate        # Windows; use `source .venv/bin/activate` on macOS/Linux
pip install -r code/requirements.txt
cp .env.example .env          # then fill in ANTHROPIC_API_KEY
```

The engine runs on the Python 3.10+ standard library alone. `requirements.txt`
is optional: it upgrades the YAML/`.env` parsing from built-in fallbacks to
real libraries, and enables the LLM evidence layer. Without `ANTHROPIC_API_KEY`
set (or with `--no-llm`), the run is fully deterministic - blank image-only
amounts fall back to a same-category median instead of a vision call.

## Run

```bash
python code/main.py
```

Writes `output.csv` to this folder, one row per `request_id` in
`dataset/requests.csv`, in dataset order.

Useful flags:

| Flag | Effect |
|---|---|
| `--no-llm` | Skip the image/message LLM evidence layer entirely; fully deterministic |
| `--usage-report code/evaluation/usage_report.md` | Write the token/cost report for this run |
| `--debug-facts` | Print every extracted message fact and how it was applied |
| `--limit N` | Only process the first N requests (debugging) |
| `--dataset DIR` / `--out FILE` / `--config FILE` | Override default paths |

The final submission run was:

```bash
python code/main.py --usage-report code/evaluation/usage_report.md
```

## Verify

```bash
python code/evaluation/score_samples.py --no-llm   # per-field accuracy vs dataset/sample_requests.csv
python code/evaluation/test_edge_cases.py           # 36 adversarial probes (malformed inputs, degenerate cases)
```

## Layout

```text
code/
  main.py                    Entry point
  boa/
    loading.py                CSV loading into typed records
    money.py                  Decimal math, FX conversion, output number formatting
    recurrence.py              Recurring income/expense series detection
    forecast.py                Daily balance ledger over the 90-day horizon
    capacity.py                amount_safe_to_pay / earliest_date_for_full_payment
    options.py                 Payment-option filtering and materialization
    changes.py                 Spending-change candidate search
    decide.py                  Candidate generation + ranking -> Decision
    explain.py                 decision_explanation templates
    validate.py                Output-contract validation (hard-fails on violation)
    evidence/
      schema.py                 Typed fact schema (closed enum; the LLM's only surface)
      images.py                  Vision calls for blank-amount events
      messages.py                 Message classification calls
      apply.py                    Deterministic application of extracted facts
      usage.py                    Token-usage ledger + report writer
  config/policy.yaml          All tunable thresholds/vocabulary; no hardcoded IDs
  evaluation/
    score_samples.py          Sample-accuracy scorer
    test_edge_cases.py        Adversarial test suite
    usage_report.md              Token/cost report for the final submitted run
```
