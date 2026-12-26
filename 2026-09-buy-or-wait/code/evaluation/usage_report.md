# Token Usage and Cost Report

Run covered **250** requests from `dataset/requests.csv`.

Provider: **Anthropic** (Claude API, `anthropic` Python SDK).

## Per-model usage

| Model | Calls | Input tokens | Output tokens | Est. cost (USD) |
|---|---:|---:|---:|---:|
| claude-opus-5 | 16 | 30,537 | 342 | $0.1612 |
| claude-sonnet-5 | 215 | 321,858 | 18,164 | $0.8254 |

## Overall totals

- Model calls: **231**
- Input tokens: **352,395**
- Output tokens: **18,506**
- Total tokens: **370,901**
- Average tokens per request: **1,483.6**
- Estimated total cost: **$0.9866**
- Estimated cost per request: **$0.003946**

## Notes

- Image calls resolve the 16 blank-amount financial_events.csv rows from their linked image (dataset/images.csv). Message calls classify each of the 215 rows in dataset/messages.csv into one typed fact (boa/evidence/schema.py); most classify as `no_impact` and never change the ledger.
- Evidence responses are cached under `llm.cache_dir`; cached records keep their original model and token counts so an interrupted run can resume while the final report still reflects the model work used to produce the output.
- Every call runs at `output_config.effort: "low"` (single-field extraction / classification does not benefit from higher effort).
- Pricing is Anthropic's first-party per-token rate at the time of this submission (config/policy.yaml -> llm.pricing_per_mtok); it is not fetched live.
- Running with `--no-llm`, or without `ANTHROPIC_API_KEY` set, produces a fully deterministic run with zero model calls (see README.md).
