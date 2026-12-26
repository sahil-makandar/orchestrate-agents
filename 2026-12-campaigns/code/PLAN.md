# Plan: campaign allocation agent

> **This is the original plan, written on 2026-12-12 before and during the build, and kept as a record.** It is not
> a description of the submitted code: `README.md` describes the code and `decisions.md` the decisions behind it.
> What changed since:
>
> - **Models.** Nemotron 3 Ultra does most case readings (472 of 500 in the submitted run) and Nemotron 3.5 Super VL
>   writes most text (452 of 500). Lightning gave unusable JSON too often to write text and is used as a claim
>   checker. Mistral Large and MiniMax were set aside when they returned `DEGRADED`.
> - **Rate limits** were measured, not guessed: Ultra is paced at 10 requests a minute, other NVIDIA models at 18,
>   at most 6 in flight. The 40 a minute in §1 was wrong.
> - **Added after this plan:** the approval-note check (`agent/placement.py`, two models must agree to exclude an
>   ad), the claim checker (`agent/claims.py`), the second pass over row text (`agent/textcheck.py`,
>   `agent/review.py`), code-written reasons for unfunded ads (`agent/writer.py`) and offline replay
>   (`agent/offline.py`, `replay_replies.json`).
> - **Modules.** `agent/pipeline.py` (§3) was split: it now only runs the steps of a case in order (`run_case`).
>   The reading call is in `agent/reading_call.py`, the text call and claim-check rewrite in `agent/prose_call.py`,
>   the FACTS block in `agent/facts.py`, and the model ids, chains and router in `agent/router.py`.
> - **Evaluator.** `evaluation/main.py` writes `evaluation.md` and `usage_report.md`; `eval/` keeps only the field
>   scorer, the split, the trap suite and the probe set.
> - **Prompts.** The code uses `reading_v3`, `prose_v5`, `placement_v2`, `placement_compare_v1` and `claims_v1`.
>   Earlier versions have been removed from `agent/prompts/`; the git history keeps them.
> - **Not done:** fixed two-market booking bundles cannot be expressed (see Known limits in `README.md`).

**Principle:** the model reads, code counts. The model interprets the question, report definitions, limit reasons and creatives, and returns a structured *case reading* that cites a source ID for every choice. Code owns the `as_of` cutoff, eligibility, arithmetic, caps, allocation and checks. The model writes the prose last, using only numbers that code computed.

## 1. Models (all free tier, checked 2026-12-12)

| Role | Primary | Fallback | Observed |
|---|---|---|---|
| Case reading + prose | NVIDIA `nvidia/nemotron-3-ultra-550b-a55b` | NVIDIA `mistralai/mistral-large-4-1t-a52b`, then Groq `openai/gpt-oss-120b` | 1.8 s / 4.8 s / 0.7 s on a tiny call. Kimi K3.1 returned 503 (queue full) |
| Small calls (text retry, JSON repair) | Groq `openai/gpt-oss-120b` | Groq `qwen/qwen3.8-27b` | < 1 s |
| Media, once, cached | Gemini `gemini-3.5-flash` (inline video, 16 s) | `gemini-3.5-flash-lite` (1.6 s), then NVIDIA `nemotron-3-nano-omni-30b-a3b-reasoning` (takes video, 60 s), then still frames to `nemotron-3.5-super-vl-120b-a12b` | Gemini 2.5 models are closed to new users |

As built, the reading and prose chain is Nemotron -> Groq gpt-oss-120b -> Mistral Large (Mistral timed out in testing). A bake-off on the dev split is still step 9. Free-tier rate limits are not published by the APIs. The 40 RPM NVIDIA figure is a guess: measure real throughput on the first 20 cases and redo the time estimate in §12 from that.

## 2. Per-case pipeline

```
load(case) ──► evidence bundle (code, ≤ as_of) ──► CALL 1 reading (+ ≤1 tool round = CALL 1b)
          ──► engine applies reading ──► hard checks ──fail──► CALL R (errors back, ≤2)
          ──► CALL 2 prose from computed numbers ──► prose checks ──► CSV row + trace
```

## 3. Modules (`code/`)

| Module | Job |
|---|---|
| `main.py` | CLI: `python code/main.py [--cases ...] [--split dev|holdout|scored]` writes `output.csv` |
| `agent/data.py` | Loads CSVs and SQLite. Applies the cutoff. Builds the evidence bundle |
| `agent/tools.py` | Renders the core bundle and the four tool results; record text is wrapped in `<data>` tags |
| `agent/pipeline.py` | Per-case reading, tool round, repair loop, prose, provider fallback, trace |
| `agent/schema.py`, `agent/grounding.py` | Per-case JSON schemas and their validator; record-contradiction checks |
| `agent/media.py` | One-time media pass, cache, fallbacks |
| `agent/llm.py` | Provider clients, cache, call log, budget guard, rate limiter |
| `agent/reading.py` | Case-reading schema, validation, defaults |
| `agent/engine.py` | Metrics, ranking, allocation, projections, test cost and fit (exact `Fraction` math) |
| `agent/checks.py` | Hard checks and prose checks |
| `agent/writer.py` | Builds JSON columns from engine output and model prose |
| `agent/prompts/` | Versioned prompt templates (the version goes into the cache key) |
| `eval/` | Field scorer, trap suite, verdicts, `evaluation.md`, `usage_report.md` |
| `runs/<run_id>/` | `calls.jsonl`, `traces/<case>.json`, `output.csv` copy |

## 4. Tools

Code always includes the **core bundle** in call 1, so the common case costs no tool round. The model may call the extras in one round.

| Tool | Input | Output |
|---|---|---|
| core bundle (always) | case_id | request row, brief (goal, outcome, budget, allowance, deadline), client scopes (eligible, cap), deliveries, **every** outcome and secondary snapshot dated ≤ as_of (with definition, settles_on), every limit with effective_on ≤ as_of and reported_on ≤ as_of (dates and full reason), an index of what else exists |
| `get_ab_test(comparison_id)` | id | arms -> deliveries, changed_element, held_fixed, arm metrics already pooled by code |
| `get_video_segments(delivery_id)` | id | segments (ms -> mm:ss), playbacks start/end, CTA clicks, rates per 100 |
| `get_creative(ad_id)` | id | copy, CTA, media_path(s), cached media description (scenes with timestamps, on-screen text, image details) |
| `get_peer_evidence(ad_id)` | peer ad id | peer scope, deliveries, reports with definitions (labelled `peer, not client`) |
| `get_hidden_counts(case_id)` | id | counts only of records after as_of (no contents), so the model can say "a report arrives Jun 8" |

## 5. Case-reading schema (model output, JSON)

**The rule vocabulary is expected to be incomplete** for some of the 329 bespoke questions. Once the reading call works, probe ~50 scored cases, count `unapplied_notes`, and add the common patterns as rule types before the full run. `extra_secondary_limit` was added already (case_429 needs a second safety metric).

Every override carries `source_id` and `reason` (one line). If a field is left out, the default applies.

```json
{
  "objective": {"metric": "cost_per_outcome|net_value|max_confirmed_outcomes",
                "value_per_outcome": {"usd": 9.20, "per": "ad_101", "source_id": "ad-limit_737", "reason": "..."},
                "incentive_per_outcome": {"usd": 0.55, "source_id": "case_59"},
                "projection": {"method": "none|floor(price*outcomes/spend)", "source_id": "case_59"}},
  "snapshots": [{"delivery_id": "d", "kind": "outcome|secondary", "use_report_id": "outcome-report_1879 | null",
                 "status": "confirmed|pending|unavailable|partial_window", "source_id": "...", "reason": "..."}],
  "limits":    [{"scope_id": "s", "ad_id": "a", "use_limit_id": "ad-limit_10 | null", "indivisible": false,
                 "source_id": "...", "reason": "..."}],
  "rules":     [{"type": "min_confirmed_outcomes|max_one_booking|unallocate_if_nonpositive|exclude_ad|test_only_if",
                 "params": {}, "source_id": "...", "reason": "..."}],
  "comparisons": {"analyzed": [{"comparison_id": "ab-test_01", "pool_arms": true}],
                  "proposed": {"wanted": true, "base_ad": "ad_13", "varied": [], "held_fixed": [], "arms": [],
                               "price_per_arm": 22, "n_arms": 2, "fees": 6, "start": "2026-01-28",
                               "delivery_days": 1, "review_days": 2, "result_needed_by": "2026-01-31", "source_ids": []}},
  "peers": [{"ad_id": "ad_91", "use": "idea_only|benchmark", "reason": "..."}],
  "creative": [{"ad_id": "ad_13|null", "element": "...", "reference": "00:03-00:04", "source_id": "video-segment_02"}],
  "unapplied_notes": ["anything the rule vocabulary cannot express; logged and flagged by the evaluator"]
}
```

**Defaults** (the rules reproduced on 37/37 samples):
- **Snapshots:** latest snapshot with `reported_on ≤ as_of`. A null count with `settles_on` set means pending. A missing report means unavailable.
- **Limits:** latest active limit per (scope, ad).
- **Metrics:** spend and counts are pooled across an ad's deliveries in a scope. Secondary = num ÷ den × 100.
- **Funding:** only pairs with `meets_limit = true`.
- **Ranking:** by the objective (net value ranks per dollar).
- **Allocation:** min(scope cap left, active limit, budget left), filled in rank order.
- **Tests:** proposed only when asked. Analyzed when an `ab_tests` row covers the case's deliveries.

**As built** (`agent/schema.py`): every key is required; `tool_requests`, `focus_records` (records the question is about, cited in evidence) and `also_compare` were added; ids are `$ref` enums built from the case's bundle. `agent/grounding.py` rejects numbers, dates, statuses and overrides that the cited records do not support.

## 6. Engine (code, deterministic)

- Exact arithmetic with `Fraction`. `meets_limit` compares the **unrounded** value with the limit. Values are reported rounded to 2 dp the way the samples are (Python `round`, halves to even).
- Allocations are listed in fill (rank) order, as in the samples.
- Primary metrics: cost = spend ÷ outcomes; net = outcomes × (value − incentive) − spend; or the projection when a rule sets one.
- Allocation in whole dollars, respecting indivisible blocks and `max_one_booking`. Unallocated = budget − Σ allocations.
- Test fields: `estimated_cost_usd` = arms × price + fees; `available_for_test_usd` = budget − rollout; `fits_budget` = estimated ≤ available.
- `fits_deadline` is set only when a date is given: start + delivery days + review days ≤ needed-by date.

## 7. Hard checks (failures go back to the model, at most 2 retries, then fall back to the default rules and flag the case)

**Fallbacks are never hidden.** Every case that falls back (reading rejected after 2 retries, budget cap, provider failure, invalid prose) is counted and listed by case id with its reason in `evaluation/evaluation.md`.

1. **Reading:** every referenced id exists in this case's bundle, and no report or limit dated after `as_of` is chosen.
2. **Allocations:** only eligible scopes of this case, only campaign ads of this campaign with a delivery in that scope, never peer ads.
3. **Caps:** every amount ≤ its active limit, the scope total ≤ the scope cap, and an indivisible block is the exact amount or zero.
4. **Funding:** every funded pair has a confirmed (or rule-projected) primary and `meets_limit = true`.
5. **Budget:** Σ allocations + unallocated = budget exactly, with no negative values.
6. **Metric coverage:** `decision_metrics` covers every eligible (ad, scope) pair with deliveries, and the values equal the engine's.
7. **Tests:** test fields recompute exactly. `fits_deadline` appears only when a date is given.
8. **Citations:** every `source_id` exists, belongs to the case, and is dated ≤ `as_of`.
9. **Output contract:** header, compact one-line JSON, arrays of objects, null vs 0, UTF-8, LF.
10. **Prose (soft):** every number in the rationale or finding appears in the engine output, and timestamps match a segment or media description. A failure retries the prose call once.

## 8. Model budget per case

| Call | When | Cap |
|---|---|---|
| Reading | always | ~6k tokens in, 1.5k out |
| Tool round | only if extras are requested | 1 round |
| Repair | only on a hard-check failure | ≤ 2 |
| Prose | always | ~3k tokens in, 1k out |

The target is 2-3 calls. The hard cap is 5 calls or 40k tokens in per case, after which the case falls back to the default rules plus template prose, and the trace is flagged.

## 9. Caching and logging

- **Cache key:** `sha256(provider, model, prompt_version, messages, params)`. One JSON file per call in `code/.cache/llm/`. Media is keyed by file bytes plus prompt version.
- **Call log:** every call, cached or not, appends one line to `runs/<id>/calls.jsonl` with: ts, case_id, purpose, provider, model, tokens in/out, latency, cache_hit, retry index, error.
- **Traces:** one per case: bundle digest, tool calls, reading, engine output, check results, final row. These are the scored agent traces for `code.zip`.
- **Usage report:** `usage_report.md` is generated from `calls.jsonl` of the final run.

## 10. Media pass (once, before any case)

There are 77 media groups. A carousel is one ad whose `media_path` holds several newline-separated paths, and it is sent in a single call. Inline base64 works because the largest file is 3.8 MB. The output is JSON per group: scenes with `mm:ss` ranges, verbatim on-screen text, people, objects, product and CTA visibility, and language. Timestamps are checked against video length and segment bounds.

## 11. Evaluator

- **Splits:** samples are grouped as templated (case_02-31) and bespoke (case_01, 32-35, 636, 637). Each group is split separately with seed 2026: dev gets 21 templated and 5 bespoke, holdout gets 9 templated and 2 bespoke. Holdout is scored once, at the end.
- **Field scoring vs samples:** exact matching for allocations, unallocated, metric values and statuses, `meets_limit`, comparison ids and test numbers. Citations get set recall and precision. Text is scored by a rubric judge (Groq), and judge scores are reported separately from the exact scores.
- **Trap suite:** 10 scored cases with expected behaviour derived from raw records (`eval_traps.md`).
- **Every scored case:** a verdict (pass / flag / fail) from the hard checks, the trace and the trap rules, with a reason and the failing steps, written to `evaluation/evaluation.md`.

## 12. Full-run time at free-tier speed (measured 2026-12-13 on traps and dev cases, both calls live)

| Workers | First 20 cases | Whole batch |
|---|---|---|
| 8 | 4.8 cases/min | 3.9 cases/min (36 cases) |
| 16 | 8.8 cases/min | 8.1 cases/min (38 cases) |

Per case at 16 workers: 2.24 calls (max 4), 7.2k input and 3.0k output tokens. A reading call takes about 48 s at the median (max 124 s), a prose call 5 s. No 429 was seen; one 502.

**500 cases at 16 workers: about 62 minutes, ~1,120 calls, ~3.6M input and ~1.5M output tokens. Plan for 1.5-2 h.** Scored cases are messier than the measured ones, so tool rounds and repairs may be more frequent. A re-run only calls the model for cases that failed; the rest come from cache.

## 13. Build order

Steps 1-8 are built. Next: the ~50-case probe for unapplied_notes, then the full run. Schedule: full scored run starts by 07:00 IST 2026-12-13; deadline 18:00 IST.

1. Data layer and cutoff
2. Engine with default rules, reproducing 37/37 with no model
3. Output writer and contract checks
4. Evaluator on the dev split
5. LLM layer with cache and log
6. Media pass
7. Reading call and repair loop
8. Prose call
9. Model bake-off on dev and traps
10. Full scored run
11. Holdout scoring
12. Reports and packaging
