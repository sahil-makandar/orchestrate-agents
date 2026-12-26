# Edge cases

Counts are over the 500 scored requests (eligible scopes, records visible at `as_of`). 0 means the data has none today and the handling is defensive.
**Basis:** `data` = shown by samples, the output contract or the question text. `assumed` = our choice, not established by the data.
Each entry has a test `test_eNN_*` in `tests/test_edge_cases.py`.

| Id | Case | Count | Handling | Basis |
|---|---|---|---|---|
| E01 | Eligible scope with null cap | 73 | No scope cap; budget and ad limits still apply | agreed |
| E02 | Eligible scope capped at $0 | 20 | Pair listed, nothing funded | data |
| E03 | Every eligible cap is $0 | 0 | All unallocated | data |
| E04 | No eligible scope | 0 | No metrics, all unallocated, flagged | data |
| E05 | Eligible scope with no deliveries | 0 | Nothing to fund there | data |
| E06 | Budget 0 | 0 (1 sample) | No allocations, unallocated 0 | data |
| E07 | Several eligible scopes | 156 | One ranked list fills all of them | data |
| E08 | Same ad in several eligible scopes | 74 | One pair per (ad, scope) | data |
| E09 | Several deliveries of one ad in a scope | 10 | Spend, outcomes and counts pooled | agreed |
| E10 | Pooled deliveries with mixed status | 0 | Pair takes the worst status | **assumed** (could be `partial_window`) |
| E11 | Latest success report is pending | 31 cases | `pending`, value null, not funded | data |
| E12 | Pending then confirmed by the cutoff | ≥1 | Latest report wins | data |
| E13 | Report dated after `as_of` | 54 cases | Never enters the bundle | data |
| E14 | Several success snapshots visible | 114 | Latest wins by default; the reading overrides (2 cases where a later dashboard export is higher) | data |
| E15 | Two snapshots on the same day | 0 (schema forbids) | Higher report id | **assumed** |
| E16 | No success report by the cutoff | 0 eligible (42 ineligible) | `unavailable` | data |
| E17 | Zero outcomes | 10 | Cost undefined: null, `unavailable`. A count of 0 stays measured 0 | data |
| E18 | Secondary denominator 0 | 0 | `unavailable`, `meets_limit` null | data |
| E19 | Secondary pending | 12 | `pending`, not funded | data |
| E20 | Secondary report missing | 0 eligible | `unavailable`, not funded | data |
| E21 | Several secondary snapshots | 4 | Latest wins | data |
| E22 | Another secondary metric on the delivery | 1 case needs it | Ignored unless an `extra_secondary_limit` rule names it | data |
| E23 | Rate exactly at the limit | 21 pairs | Passes (exact comparison) | data |
| E24 | Fails but rounds to the limit | 0 | Fails; shown rounded | decided |
| E25 | Operator `>=` | 10 | Honoured | data |
| E26 | Exact half at the 3rd decimal | 34 pairs | Half to even, as Python `round` (samples: 5.125 -> 5.12). Inexact halves follow the float | data for exact halves, **assumed** otherwise |
| E27 | Fractional spend | 1034 deliveries | Exact fractions | data |
| E28 | Fractional budget, cap or limit | 0 | Allocation floors to whole dollars | **assumed** |
| E29 | Net value negative | 0 with a request value | Not funded | agreed |
| E30 | `net_value` with no value in the request | 16 (6 in the question, 10 in limit text) | `unavailable` until the reading supplies it | data |
| E31 | Incentive cost set | 10 | Subtracted per order | data |
| E32 | Several active limits for one ad and scope | 184 | Latest effective/reported wins, not the lowest | data |
| E33 | Two active limits on the same day | 0 | Higher limit id | **assumed** |
| E34 | Limit known but not yet effective | 68 | Visible to the model, inactive, choosing it fails the check | data |
| E35 | Limit reported after `as_of` | many | Never loaded | data |
| E36 | Limit $0 or capacity 0 | 17 | $0 ceiling | data |
| E37 | Capacity-only limit | 0 (none in the whole table) | No dollar cap, flagged | **assumed** |
| E38 | Dollar cap and capacity both given | 17 | Dollar cap; capacity never binds in this data (checked) | **assumed** |
| E39 | Limit for an ad with no delivery in the scope | 0 | Ignored | data |
| E40 | Indivisible block | 40 limit rows | Needs the reading; all or nothing | data |
| E41 | Budget smaller than a block | 0 | Block skipped | data |
| E42 | Tie for best primary value | 31 | Better secondary, then more outcomes, then lower ad id; flagged. Questions settle it by creative requirement | **assumed** default; reading decides |
| E43 | No pair passes | 1 | All unallocated | data |
| E44 | Peer ad inside a client scope | 0 | Excluded and flagged | data |
| E45 | Allocation to a peer ad | - | Hard check fails | data |
| E46 | Another campaign's ad in a client scope | 0 | Excluded and flagged | data |
| E47 | Deliveries in ineligible scopes | 332 | Not in metrics or allocations; visible to the model | data |
| E48 | Delivery dated after `as_of` | 0 | Not loaded | data |
| E49 | A/B arm with several deliveries | 14 | Pooled per arm | data |
| E50 | Comparison only in an ineligible scope | 4 | Not reported unless the reading asks | **assumed** |
| E51 | Comparison with one arm | 0 | Reported as is | **assumed** |
| E52 | Video segment with 0 playbacks | 0 | No rate computed | data |
| E53 | Ad with no media | 8 | Text-only, no media call | data |
| E54 | Carousel (several files) | 3 groups | One media call, newline-separated paths | data |
| E55 | Media file missing | 0 | Skipped and reported | - |
| E56 | Ad with no copy or CTA | 3 / 18 | Accepted | data |
| E57 | Curly quotes, dashes, Telugu/Hindi with zero-width joiners, emoji, multi-line copy | common | UTF-8 everywhere; JSON cells single-line | data |
| E58 | Missing brief | 0 | Brief is null | - |
| E59 | Deadline before `as_of` | 0 | Ignored for allocation | **assumed** |
| E60 | Order of allocations | - | Fill (rank) order, as in the samples | data |
| E61 | Delivery of an ad not in the catalog | 0 | Skipped and flagged | - |
| E62 | Delivery with zero spend | 0 | No division by zero | **assumed** |
| E63 | Projection from a block price | several | `floor(price × outcomes / spend)`, status `projected` | data (question text) |
| E64 | Reading cites an id it cannot see | - | Reading rejected | - |
| E65 | Proposed test cannot reach its sample | ≥0 | `fits_deadline` false | **assumed** |
| E66 | Text cites a timestamp with no measured window or described scene | - | Soft failure, text call retried once | - |

## Unclear, not resolved by the data

Settled, so no longer open: E01 (null cap), E09 (pooling), E29 (no money-losing booking).

1. **E10** what a half-pending pool should report.
2. **E42** ties: 31 cases need the model to read the creative requirement. If the reading says nothing, the tie-break is a guess.
3. **E50** whether a comparison run entirely in an ineligible scope belongs in `comparisons_json`.
4. **E26** how inexact halves were rounded by the grader's generator.

## Model-side cases (`tests/test_model_edges.py`, test `test_mNN_*`)

| Id | Case | Handling |
|---|---|---|
| M01 | Malformed JSON | Error sent back, retried |
| M02 | Truncated JSON | Retried with a "be brief" note and a higher token limit |
| M03 | Still unusable after 2 retries | Default rules, case flagged with the reason |
| M04 | Id not in this case's bundle | Schema enum rejects it, retried |
| M05 | Report dated after `as_of` chosen | Not in the bundle, so not a valid id |
| M06 | Limit not yet effective chosen | Schema allows only active limits |
| M07 | Empty reply | Treated as unusable, retried |
| M08 | 429 / 503 | Exponential backoff, `Retry-After` honoured |
| M09 | Timeouts | Three attempts, then the next provider |
| M10 | Provider keeps failing | Skipped for 3 minutes after 3 failed calls |
| M11 | Every provider down | Default rules, flagged |
| M12 | Number not in the cited record or question | Rejected, retried |
| M13 | Override skips a newer report that has no disqualifying definition | Rejected, retried |
| M14 | Status contradicts the report (pending called confirmed) | Rejected, retried |
| M15 | Instructions planted in record text | Wrapped in `<data>` tags that cannot be closed; the schema has no field for amounts |
| M16 | Model asks for tools twice | One tool round only |
| M17 | Per-case call or token budget reached | Default rules, flagged |
| M18 | Prose invents a number | Retried once, then template text, flagged |
| M19 | Prose unusable once | Retried |

| M20 | Ad excluded with no stated requirement | Rejected, retried |
| M21 | Image or video ad excluded without looking at it | Rejected until `get_creative` is called |
| M22 | Invented test dates or durations | Dropped from the test, noted in the trace |
| M23 | Reading gives delivery days that the sample size contradicts | Code computes them |
| M24 | Override that changes nothing | Removed, so it is not cited |
| M25 | Prose needs a derived number | Code computes totals and differences into the facts |
| M26 | A known figure presented as "unallocated" | Soft failure, retried |
| M27 | A pre-cost value presented as "net value" | Soft failure, retried |
| M28 | Peer or engagement figure used as a test target | Decision rule replaced by the default |
| M29 | Scope closed by a $0 cap | Facts give the cap as the reason |

| M30 | Question asks for a projection, whole bookings or one booking and the reading skips it | Sent back with the question's words; flagged as a hard failure if still missing |
| M31 | Unapplied note that an existing rule type covers | Sent back naming the type; dropping the note does not satisfy it |

Not expressible: case_293 and its twin offer fixed bundle options with stated planned counts.

| M32 | Approval note: a creative must show something | One check per ad with two quotes; two models must agree to exclude; only played footage is judged |
| M33 | Approval note clears a crop of the image | Flag only: a description cannot say what the crop removes |
| M34 | Every ad in a placement rejected | One side-by-side look; only ads rejected again stay excluded |
| M35 | Value per outcome given for another objective | Dropped |

**Text is only partly checked.** Numbers, timestamps and two kinds of claim are verified. A sentence can still give a wrong reason or misread a status.

**Limit of M15:** planted text could still persuade the model to add a plausible rule (for example `exclude_ad` citing that record). Schema, grounding and hard checks do not catch a well-formed but unjustified rule.
