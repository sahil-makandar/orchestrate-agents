# Are the Campaigns Working?

**HackerRank Orchestrate, December 2026. Rank about #128, score 76.4/100.**
Challenge: https://github.com/interviewstreet/hackerrank-orchestrate-december26

A client asks which ads to fund and how much to spend. This agent reads the campaign records available on that date,
interprets the question and the reporting rules, and returns a budget plan with its evidence.

## Design in short

- The model reads: which report counts, which limit applies, what the question adds.
- Code counts: every amount, cap and metric comes from exact arithmetic.
- A second model checks written claims, and two models must agree before an ad is excluded on an approval note.
- Every recorded model reply ships with the code, so the submitted file can be rebuilt byte for byte offline.

## What broke

The arithmetic held up. The failure path did not.

- When a quote behind an approval verdict could not be verified, the verdict became "cannot tell". The ad was flagged,
  but it could still be funded.
- An unexpected error in a case wrote the default plan for that row. The run summary recorded it, the row itself did not.
- Failed final checks were recorded too, but they did not hold the row back.

What I would change: treat an unresolved approval or a failed check as "do not spend", say so in the row, and test that
path end to end. The code here is as submitted, so none of this is fixed yet.

## Reproduce output.csv offline (no keys, no network)

```bash
python code/main.py --offline
```

Needs Python 3.10+ and HackerRank's `dataset/` folder (from the challenge link above) beside `code/`; nothing to install. It takes under a minute and
writes `output.csv` byte for byte as submitted, answering every model call from `replay_replies.json` (the recorded
replies of the submitted run and of the dev and holdout runs; add `--split dev --out dev.csv` or `--split holdout`
for those). A call with no recorded reply stops the run with an error; no model is ever called.

For each client request the agent reads the campaign records up to `as_of`, decides which ads to fund and how much,
and writes one row of `output.csv`.

**The model reads, code counts.** A model interprets the question, report definitions, limit wording and creatives,
and returns a structured *case reading* that cites a record for every choice. Code owns the cutoff, the arithmetic,
the caps, the allocation and the checks.

## Results of the submitted run

The rows are the run `full3` with a second pass over their text. `full3` is a replay of the 500-case live run `full2`
with three later fixes (which notes can exclude an ad, quotes that join two scenes, counting images). The second
pass rewrote or templated text in 4 rows, one of which (case_228) also has its proposed test replaced, and changed
nothing else. Last steps in code then replaced a stock reason in the rationale of 249 rows with the actual one, and the text about
excluded ads in 8 rows with template text.

| Measure | Result |
|---|---|
| Rows written | 500 of 500, no output contract failures |
| Sample cases, every exact field right | dev 26/26, holdout 11/11 (holdout scored once, on the run before the three fixes, which touch none of its cases). See the caveats below |
| Trap suite | 12/12, on scored cases we built against (see below) |
| Evaluator verdicts | 408 pass, 91 flag, 1 fail: case_293 states $60 where $64 is allocated (the hand check below found other wrong rows it does not fail) |
| Default fallbacks | 0 reading fallbacks, 3 template texts in the first pass, 0 provider failures |
| Second pass | 4 rows had text contradicting the decision or the records (two said the wrong ad was funded); all 4 fixed |
| Stock reasons | rationale of 249 rows reworded by code, no model call; nothing else changed |
| Excluded ads | creative suggestions and tests about them replaced by template text in 8 rows; text only |
| Model use | 2,028 model calls (4.06 per case): 2,026 answered and 2 whose reply was rejected (their tokens are counted); 5.61M tokens in, 2.67M out |
| Cost | $0 on free tiers; about $5.90 at the list prices in `evaluation/prices.json` |

What these scores do not show:

- **The holdout is not fully blind.** All 37 sample cases, holdout included, were read when the deterministic rules
  were written. The holdout therefore tests only the model's parts (reading the case, writing the text), not the
  rules (`decisions.md`).
- **"Every exact field" leaves some fields out.** Evidence ids are scored separately: on dev the agent cites 527 of
  the 533 ids in the worked plans, and 13 of the 540 ids it cites are not in them. Allocation order and whether a
  creative recommendation is present are also left out (each 10/11 on holdout).
- **The trap suite is not independent.** Its 12 cases are scored requests that we chose and wrote expectations for
  from the raw records (`eval_traps.md`), and the agent was built and fixed against them. It shows that known traps
  are handled, not how the agent does on unseen cases.

## Setup

Python 3.10 or later (developed on 3.12). Standard library only; there is nothing to install.

The code expects to sit beside the `dataset/` folder:

```text
2026-12-campaigns/
  .env          your keys (never committed)
  dataset/      supplied inputs
  code/         this code
  output.csv    written by the run
```

`.env` needs three keys, all from free tiers: `NVIDIA_API_KEY`, `GROQ_API_KEY`, `GEMINI_API_KEY`. The Gemini key is
only used to describe media, and those descriptions already ship in `media_descriptions.json`. `.env.example` in this
folder is the template. Per-case traces are not included; the evaluator writes them again.

## Run it live

```bash
python code/main.py
```

This calls the models with your keys, so its rows can differ from the submitted ones. The second pass is on by
default.

Every model call is cached in `code/.cache/` and logged in `code/runs/<run-id>/calls.jsonl`, so re-running after an
interruption resumes. The cache is not part of the submission.

| Other commands | What it does |
|---|---|
| `python code/main.py --no-model --out engine.csv` | Default rules only, no model |
| `python code/main.py --no-review --out first.csv` | First pass only |
| `python code/main.py --claim-check-all --out all.csv` | Second pass sends every row to the claim checker |
| `python code/main.py --recorded-first-pass --out second.csv` | First pass from the recorded replies, second pass live |
| `python code/main.py --split dev --out dev.csv` | Sample cases (`dev`, `traps`, `holdout`, `probe`) |
| `python code/evaluation/main.py --run <run-id>` | Writes `evaluation.md`, `usage_report.md` and the traces |
| `python -m unittest discover -s code/tests -t code` | Unit tests, no network or keys |

## Where things are

| Path | What it holds |
|---|---|
| `main.py` | Command line: runs every case, writes `output.csv` and the run log |
| `agent/pipeline.py` | One case from request to row: calls the steps below in order (`run_case`) |
| `agent/reading_call.py` | The reading call, its repair loop and the fallback to default rules |
| `agent/prose_call.py` | The text call, its checks, the claim-check rewrite and template text |
| `agent/facts.py` | The FACTS block the text models are given, built by code |
| `agent/router.py` | Model ids, the model chains, and the router that falls through them |
| `agent/claims.py`, `agent/placement.py`, `agent/review.py` | Claim checker, approval-note check, second pass |
| `agent/data.py`, `engine.py`, `checks.py`, `writer.py` | Records up to `as_of`, the arithmetic, hard checks, the row |
| `agent/reading.py`, `schema.py`, `grounding.py`, `rules.py`, `tools.py` | What a reading may say, and how it is checked |
| `agent/llm.py`, `offline.py`, `media.py` | Provider clients and cache, offline replay, the one-time media pass |
| `evaluation/` | The submitted evaluator: `main.py` writes `evaluation.md`, `usage_report.md` and the traces |
| `eval/` | Development tools the evaluator reuses: field scorer, dev/holdout split, trap suite, probe sample |
| `tests/` | Unit tests, no network or keys |

**Where the model decides and where code checks.** A model decides in four places: the reading
(`reading_call.py`), the approval-note verdicts (`placement.py`), the text (`prose_call.py`, `review.py`) and the
claim verdicts on that text (`claims.py`). Code checks each reply before it is used (`reading.py`, `grounding.py`,
`checks.py`, `textcheck.py`), and every number in the JSON columns comes from `engine.py`.

## How a case is handled

1. **Evidence** (`agent/data.py`). Everything visible at `as_of`: scopes, deliveries, every report snapshot, limits
   with their wording, comparisons, video segments. Nothing later ever enters.
2. **Reading call** (`agent/reading_call.py`). The model says which snapshot counts, which limit applies, and any
   rule the question adds. It can ask once for more evidence (creative, video segments, comparison, peer). Record
   text is wrapped as data.
3. **Engine** (`agent/engine.py`). Exact fractions; limits are compared unrounded.
4. **Hard checks** (`agent/checks.py`). Failures go back to the model, at most twice, then default rules. Rules the
   question states (block projection, whole or single bookings, a shared cap) must be applied by the reading.
5. **Approval notes** (`agent/placement.py`). When a current ad limit says what may be shown, each ad is checked
   against it from its copy, button and description, judging only the footage that played. Two models must agree,
   with quotes, to exclude an ad; a note that accepts exactly one image is counted by code. A cleared crop can only
   flag. If every ad is rejected they are compared side by side.
6. **Text call** (`agent/prose_call.py`, facts from `agent/facts.py`), then a **claim checker** on another model
   (`agent/claims.py`). A rejected claim is rewritten once, then replaced by
   template text. Questions asking whether a peer can set a target get a fixed sentence from code.
7. **Second pass** (`agent/review.py`). Code (`agent/textcheck.py`) compares every model-written field with what code
   decided: funded and unfunded ads, amounts, the limit, pending results, ids, dates, timestamps. A flagged row also
   goes to the claim checker (Super VL); a failing field is rewritten once, checked again, and otherwise templated.
   Only rationale, findings, creative text and decision rules can change. The one exception is a row listed in
   `review_cases.json` (case_228), whose test was built on an excluded ad and is replaced, arms included.
8. **Stock reasons** (`true_reasons` in `agent/writer.py`), no model call. In the rationale, "no room left under the
   scope cap, its ad limit or the budget" becomes the constraint that applied, and a false "the only placement that
   meets the limit" becomes "a placement".
9. **Excluded ads** (`replace_excluded` in `agent/writer.py`), no model call. A creative suggestion about an ad a rule
   excludes says that no change is proposed, and a proposed test on it moves to a funded ad, or to "a newly approved
   version" when nothing is funded.

A case is limited to 14 model calls and 60,000 input tokens. If a provider is down or rate limited, the case is
retried after the batch before any default is used.

## How comparisons are used

- Completed A/B tests are pooled per arm by code and reported with both metrics. The model only describes what the
  comparison isolates.
- A new test is proposed only when the question asks. It needs two arms that can actually be delivered; a what-if
  calculation is not a test. Code computes cost, budget fit and deadline fit from figures quoted in the records.
- A peer result is a benchmark only when goal, audience and measurement window all match. Code decides that.

## How the evaluator reviews decisions

`evaluation/main.py` uses no model. For each scored case it rebuilds the metrics from the dataset and the saved
reading, then reviews evidence, reasoning and decision, and records `pass`, `flag` or `fail` with the failing step.
`fail` means a hard check or a rule stated in the question was broken; `flag` means a person should look. It also
scores the sample cases field by field, runs the trap suite (`eval_traps.md`) and lists fallbacks by cause.

It also checks each row's own words (`evaluation/text_checks.py`): ads and dollar amounts presented as funded must
match `allocations_json`, an excluded ad must not be said to go live, a pending result must not be called settled or
zero, and no suggestion or test may be about an excluded ad. A failure of any is a `fail`. These are literal patterns,
so passing them does not verify a row. The hand-written parts of the reports are in `evaluation/notes_*.md`, which the
evaluator copies in.

## Nondeterminism and free-tier limits

- A fresh run (no cache) can differ: hosted models are not deterministic even at temperature 0, providers throttle
  or withdraw models, and a different model may answer when the first is unavailable. The traces record which did.
- Arithmetic, caps and checks are deterministic for a given reading.
- NVIDIA rate limits are per model and vary during the day; we measured as few as 6 accepted requests a minute on
  the largest model. Groq allows 8,000 tokens a minute. Requests are paced, retried with backoff, and a case that
  fails only because a provider is unavailable is retried after the batch.
- A first 500-case run takes several hours on free tiers. `full2` took 74 minutes because it reused cached replies
  from development runs, and `full3` took under 5. The cache is not shipped; the replies needed to repeat the submitted rows are.
- Replaying a finished run is not exact: calls that had failed then are tried again and can now answer. In `full3`
  this changed the text of case_237, case_379, case_455 and case_612; their allocations and metrics did not change.

## Known limits

### Rows known to be wrong

Found by checking rows against the records after the run. The evaluator does not fail them.

| Case | The row does | It should | Cause |
|---|---|---|---|
| case_442, case_293 | book one Boston ad for $64 | book the two-market bundle ($42 Seattle, $58 Boston, $20 left) | fixed booking bundles cannot be expressed |
| case_391 (probably) | fund ad_220 | fund ad_221: ad_220 shows no shared meal table | the two models did not agree |

### Text

- Text is only partly verified. Numbers, timestamps, some claims and the checker's verdicts are covered; a wrong
  reason can still pass. The first-pass claim checker passed four rows with plain errors, and the evaluator did not
  catch them either.
- The second pass sends only rows its code check flags to the claim checker. Sending all 500 was not possible: the
  free tier refused most requests on 2026-12-13.
- The template text for excluded ads drops some usable fixes the model had proposed for them (case_127 a typo,
  case_241 the cover the handoff requires).
- Some rationales still give a loose reason for funding an ad: case_155, case_544 and case_611 call it the only
  placement with room, though the other one simply ranked lower. Allocations and metrics are right.
- The number check rejects some correct derived figures, and the case then gets short template text (case_442,
  case_470, case_643).
- A creative suggestion or proposed test can cite footage that never played in that placement (case_456,
  case_612).
- A rejected creative suggestion is replaced by a generic "test a change" line (for example case_188, case_612).
- case_612's proposed headline adds a savings claim ("cut your bill") that the records do not state.
- case_455 does not quote the line of copy the question asks it to cite.
- case_413 does not say whether the reference extract is a usable benchmark, and case_330 does not say that the
  planning deck's count is only an attribution.
- The text does not always say what a cleared crop requires, even when the question asks (seen on case_52).
- An exclusion's stated reason can be wrong even when the exclusion is right (seen on case_305).

### Method

- Block projections and all-or-nothing bookings rely on the model reading them from the question; the evaluator
  marks the cases where it did not.
- Approval notes are judged from a text description of the creative, not the image. A detail the description leaves
  out is flagged, not judged, and where a note clears a crop nothing is excluded. When the two models disagree the
  ad is flagged and can still be funded.
- Which approval notes are checked depends on known wordings; a note phrased differently is not checked.
- The evaluator flags "test mentioned, none proposed" for questions that mention a test without asking for one.
- See `edge_cases.md` for every special case and which choices are assumptions.
