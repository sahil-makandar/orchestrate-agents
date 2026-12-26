# Evaluation

Every case is reviewed from its trace and the dataset, without model calls. Evidence: brief, scope, records, nothing after `as_of`. Reasoning: metrics recomputed from the records, claim-checker result, test design, rules stated in the question, and literal checks on the row's own words (funded ads and amounts against the allocations, excluded ads said to go live, pending results called settled, suggestions or tests about an excluded ad). Decision: eligibility, caps, budget, secondary limit, block rules. `fail` = a hard check or stated rule broken; `flag` = needs a human look.

## Verdicts
| verdict | cases |
|---|---|
| pass | 408 |
| flag | 91 |
| fail | 1 |

| step | ok | flag | fail |
|---|---|---|---|
| evidence | 500 | 0 | 0 |
| reasoning | 408 | 91 | 1 |
| decision | 495 | 5 | 0 |

## Errors found by hand after the run
These were found by comparing rows with the raw records. Of them the automated verdicts below fail only case_293.

| case_id | verdict by hand | what is wrong | failing step |
|---|---|---|---|
| case_442 | fail | two-market bundle not booked (fixed bundles cannot be expressed) | decision |
| case_293 | fail | same bundle; the text also says $60 where $64 is allocated | decision |
| case_391 | probable fail | funds ad_220, whose description shows no shared meal table | decision |

Text-only faults are listed under Known limits in the README.

## Second pass over the text
After the first pass, code (`agent/textcheck.py`) reads every model-written field of every row and compares it with
what code decided: ads funded and not funded, the unallocated amount, the limit, pending results, ids, dates and
timestamps. It flagged 4 of the 491 rows that have model-written text. All four were real errors that both the
claim checker and this evaluator had passed, so a `pass` below does not mean the text was verified.

| case_id | what the first pass wrote | what the submitted row has |
|---|---|---|
| case_127 | "Fund ad_197 ... at $145"; the money goes to ad_196 | rationale rewritten; finding replaced by template |
| case_246 | "Fund ad_207 ... with the full $125"; the money goes to ad_206 | rationale, finding and creative line rewritten |
| case_228 | the excluded ad_199 "can go live today" | creative line rewritten |
| case_232 | a pending cohort "has zero settled fulfilled orders" | creative line replaced by template |
| case_228 | the proposed test is built on the excluded ad_199 | replaced by a template test on the funded ad_198 (the model's replacement was rejected) |

A flagged row's fields also go to the claim checker (Nemotron 3.5 Super VL, thinking off). A failing field is
rewritten once, checked again by code and the same checker, and replaced by template text if it still fails. Only text differs from the
first pass, except case_228's proposed test arms; a script compared all 500 rows and found allocations, unallocated
amounts, metrics, other comparison arms, test numbers and evidence identical.

**What was not done.** The plan was to send all 500 rows to Super VL. It refused most requests (146 of 164 in about
8 minutes, after the request pace was raised), so only flagged rows were sent. On the 50 probe cases, sending every
row changed 6 of them: with the first rewrite prompt, 5 got worse (good text replaced by bare template); with the
final one they were small deletions of filler, one of which removed a statement the question does support. Those
changes are not in the submitted rows. 10 randomly chosen unchanged rationales were re-read against the decisions
with no error found. Errors the code check cannot see, such as a wrong reason, do remain (the next section fixes one kind).

**A second attempt, not shipped.** The claim checker was then run over the flagged rows at a lower pace and stopped
after 33 of 91. No claim was found contradicted. It would have changed 14 rows: 5 small edits, and 11 fields
replaced by bare template text, 10 of them creative suggestions rejected for their stated reasoning. That was worse
than what it replaced, so none of it is in the submitted rows. It did mark the "only placement" sentence in case_64
as unsupported; a search of all 500 rows for that sentence is how the "only placement" rows of the next section were found.

## Stock reasons replaced by code
The writing model often copied a phrase from the facts, "no room left under the scope cap, its ad limit or the budget",
which lists every constraint instead of the one that applied, and in some rows names one that did not. In 30 rows it
also called the funded ad the only placement that meets the limit when another did too. Code (`true_reasons` in
`agent/writer.py`) now runs after all model steps, with no model call: it states the reason from the decision (scope
cap, ad limit, budget, one-booking rule, excluding rule) and changes a false "the only" to "a". The "only" sentences
with a second condition that makes them true are left alone.

The rationale changed in 249 rows (247 for the stock reason, 30 for "the only", 28 for both). A script compared all
500 rows and found allocations, unallocated amounts, metrics, creative fields, comparisons and evidence identical. The
stated reasons about money going to higher-ranked spend, a $0 cap or a $0 ad limit were checked against the final
allocations with none contradicted, and 10 corrected rationales were read against the records.

## Text checks added to the evaluator
Four literal checks on each row's own words (`evaluation/text_checks.py`). On the rows as they stood before this step
they failed 9: case_293 ($60 stated, $64 allocated) and eight rows with a creative suggestion or proposed test about
an excluded ad (case_71, 127, 228, 241, 246, 435, 536, 595). The go-live and pending checks found nothing on the 500
rows; unit tests show each can fail on a planted sentence.

Code then replaced the text of those eight rows with template text, with no model call, and removed the mention of the
replaced test from the rationale of case_127 and case_536. A script compared all 500 rows: nothing else changed.
case_293 is left as it is and fails.

## Sample field scores
Holdout: split per group with seed 2026, scored once after the full run.

| field | engine only, dev | agent, dev | agent, holdout |
|---|---|---|---|
| allocations | 26/26 | 26/26 | 11/11 |
| unallocated | 26/26 | 26/26 | 11/11 |
| metric_pairs | 26/26 | 26/26 | 11/11 |
| analyzed_comparisons | 26/26 | 26/26 | 11/11 |
| proposed_test_count | 21/26 | 26/26 | 11/11 |
| test_numbers | 24/26 | 26/26 | 11/11 |
| allocation_order | 26/26 | 26/26 | 10/11 |
| creative_present | 21/26 | 26/26 | 10/11 |
| spend_usd | 191/191 | 191/191 | 75/75 |
| qualifying_outcomes | 191/191 | 191/191 | 75/75 |
| primary.name | 191/191 | 191/191 | 79/79 |
| primary.value | 191/191 | 191/191 | 79/79 |
| primary.unit | 191/191 | 191/191 | 79/79 |
| primary.status | 191/191 | 191/191 | 79/79 |
| secondary.name | 191/191 | 191/191 | 79/79 |
| secondary.value | 191/191 | 191/191 | 79/79 |
| secondary.unit | 191/191 | 191/191 | 79/79 |
| secondary.status | 191/191 | 191/191 | 79/79 |
| secondary.operator | 191/191 | 191/191 | 79/79 |
| secondary.limit | 191/191 | 191/191 | 79/79 |
| secondary.meets_limit | 191/191 | 191/191 | 79/79 |
| evidence ids found | 507/533 | 527/533 | 215/219 |
| evidence ids correct | 507/507 | 527/540 | 215/225 |
| cases with every exact field right | 21/26 | 26/26 | 11/11 |

## Model choices, measured
From data collected while building.

**Agent against engine-only** (default rules, no model), cases with every exact field right:

| set | engine only | agent |
|---|---|---|
| dev samples | 21/26 | 26/26 |
| holdout samples | 9/11 | 11/11 |
| trap suite | 7/12 | 12/12 |

**Claim checker**, tried on 9 rationales whose truth was known (5 with an error, 4 without):

| checker | errors caught, of 5 | clean texts passed, of 4 |
|---|---|---|
| MiniMax M3.1 Flash | 4 | 4 |
| gpt-oss-120b, low effort | 2 | 3 |
| gpt-oss-120b, medium effort | 3 | only the one failed at low effort was re-run; it passed |
| Nemotron 3.5 Super VL, thinking off | 2 | 4 |
| Nemotron 3.5 Super VL, thinking on | 3 (one empty reply) | 4 |
| Nemotron 3.5 Lightning | 1 | 4 |
| Nemotron 3 Ultra | 1 | 4 |

gpt-oss (medium) was put first; MiniMax was dropped when it became unavailable. In the submitted run the chain moved
past gpt-oss and Super VL often: Lightning did 473 of 556 checks, gpt-oss 24, Super VL 59. So most texts were
checked by one of the two weakest checkers on this set. Thinking on took Super VL 30 to 117 seconds a call against
a median of 6 with it off, too slow for the second pass.

**NVIDIA rate probes** (Nemotron 3 Ultra, free tier):

| probe | accepted |
|---|---|
| 4 long requests at once, two rounds | 8 of 8 |
| 6 at once, two rounds | 8 of 12 |
| 8 at once, two rounds | 10 of 16 |
| 30 short requests a minute, 60 s | 11 of 30 |
| 12 short requests a minute, 90 s | 9 of 18 |

Ultra was then paced at 10 requests a minute, other NVIDIA models at 18, with at most 6 in flight.

**Models set aside.** Mistral Large and MiniMax M3.1 Flash returned `DEGRADED` on 2026-12-13. Lightning gave unusable
JSON in 14 of 34 text-writing replies (41%), against 3 of 599 as claim checker, so it does not write text.

## Trap suite (scored cases, expectations from raw records)
| case | result | detail |
|---|---|---|
| case_50 | pass |  |
| case_62 | pass |  |
| case_164 | pass |  |
| case_59 | pass |  |
| case_38 | pass |  |
| case_54 | pass |  |
| case_83 | pass |  |
| case_43 | pass |  |
| case_72 | pass |  |
| case_37 | pass |  |
| case_121 | pass |  |
| case_99 | pass |  |

## Fallbacks by cause
| cause | count | cases:stage |
|---|---|---|
| provider | 0 |  |
| model | 3 | case_442:text, case_470:text, case_643:text |

Queued for retry after a provider failure: 0.

## One verdict per scored case
| case_id | verdict | evidence | reasoning | decision | reason and failing step |
|---|---|---|---|---|---|
| case_36 | pass | ok | ok | ok | all checks passed |
| case_37 | pass | ok | ok | ok | all checks passed |
| case_38 | pass | ok | ok | ok | all checks passed |
| case_41 | pass | ok | ok | ok | all checks passed |
| case_43 | pass | ok | ok | ok | all checks passed |
| case_44 | pass | ok | ok | ok | all checks passed |
| case_46 | pass | ok | ok | ok | all checks passed |
| case_47 | pass | ok | ok | ok | all checks passed |
| case_48 | pass | ok | ok | ok | all checks passed |
| case_49 | pass | ok | ok | ok | all checks passed |
| case_50 | pass | ok | ok | ok | all checks passed |
| case_52 | flag | ok | flag | flag | [reasoning] approval note: ad_167 in scope_191: the description cannot settle the approval note; [reasoning] approval note: ad_71 in scope_191: the description cannot settle the approval note; [decision] ad_71 is funded and its description cannot settle ad-limit_703 |
| case_54 | pass | ok | ok | ok | all checks passed |
| case_55 | flag | ok | flag | ok | [reasoning] rule not applied: test_only_if_zero_settled_outcomes (case_55) |
| case_57 | pass | ok | ok | ok | all checks passed |
| case_58 | pass | ok | ok | ok | all checks passed |
| case_59 | pass | ok | ok | ok | all checks passed |
| case_60 | pass | ok | ok | ok | all checks passed |
| case_61 | pass | ok | ok | ok | all checks passed |
| case_62 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale'] |
| case_63 | pass | ok | ok | ok | all checks passed |
| case_64 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break |
| case_65 | pass | ok | ok | ok | all checks passed |
| case_67 | pass | ok | ok | ok | all checks passed |
| case_68 | flag | ok | flag | ok | [reasoning] rule not applied: missing_reference_delivery (case_68) |
| case_70 | pass | ok | ok | ok | all checks passed |
| case_71 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale']; [reasoning] approval note: ad_200 in scope_1094: a side-by-side look did not confirm the exclusion |
| case_72 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_73 | pass | ok | ok | ok | all checks passed |
| case_74 | pass | ok | ok | ok | all checks passed |
| case_75 | pass | ok | ok | ok | all checks passed |
| case_76 | pass | ok | ok | ok | all checks passed |
| case_77 | pass | ok | ok | ok | all checks passed |
| case_78 | pass | ok | ok | ok | all checks passed |
| case_80 | pass | ok | ok | ok | all checks passed |
| case_81 | pass | ok | ok | ok | all checks passed |
| case_82 | pass | ok | ok | ok | all checks passed |
| case_83 | pass | ok | ok | ok | all checks passed |
| case_85 | pass | ok | ok | ok | all checks passed |
| case_86 | pass | ok | ok | ok | all checks passed |
| case_87 | pass | ok | ok | ok | all checks passed |
| case_88 | pass | ok | ok | ok | all checks passed |
| case_89 | pass | ok | ok | ok | all checks passed |
| case_90 | pass | ok | ok | ok | all checks passed |
| case_91 | flag | ok | flag | ok | [reasoning] rule not applied: insufficient_budget_for_test (case_91); [reasoning] rule not applied: tight_review_timeline (campaign_13) |
| case_93 | pass | ok | ok | ok | all checks passed |
| case_94 | pass | ok | ok | ok | all checks passed |
| case_99 | pass | ok | ok | ok | all checks passed |
| case_100 | pass | ok | ok | ok | all checks passed |
| case_101 | pass | ok | ok | ok | all checks passed |
| case_102 | pass | ok | ok | ok | all checks passed |
| case_103 | pass | ok | ok | ok | all checks passed |
| case_106 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_107 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_109 | pass | ok | ok | ok | all checks passed |
| case_111 | pass | ok | ok | ok | all checks passed |
| case_112 | pass | ok | ok | ok | all checks passed |
| case_113 | pass | ok | ok | ok | all checks passed |
| case_114 | pass | ok | ok | ok | all checks passed |
| case_115 | pass | ok | ok | ok | all checks passed |
| case_116 | pass | ok | ok | ok | all checks passed |
| case_117 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale'] |
| case_118 | pass | ok | ok | ok | all checks passed |
| case_119 | pass | ok | ok | ok | all checks passed |
| case_121 | pass | ok | ok | ok | all checks passed |
| case_122 | pass | ok | ok | ok | all checks passed |
| case_123 | pass | ok | ok | ok | all checks passed |
| case_124 | pass | ok | ok | ok | all checks passed |
| case_126 | pass | ok | ok | ok | all checks passed |
| case_127 | pass | ok | ok | ok | all checks passed |
| case_128 | pass | ok | ok | ok | all checks passed |
| case_129 | pass | ok | ok | ok | all checks passed |
| case_131 | flag | ok | flag | ok | [reasoning] rule not applied: reference_delivery_missing (case_131); [reasoning] the question mentions a test and none is proposed |
| case_132 | pass | ok | ok | ok | all checks passed |
| case_133 | pass | ok | ok | ok | all checks passed |
| case_134 | pass | ok | ok | ok | all checks passed |
| case_135 | pass | ok | ok | ok | all checks passed |
| case_138 | pass | ok | ok | ok | all checks passed |
| case_139 | pass | ok | ok | ok | all checks passed |
| case_140 | pass | ok | ok | ok | all checks passed |
| case_141 | pass | ok | ok | ok | all checks passed |
| case_142 | pass | ok | ok | ok | all checks passed |
| case_143 | pass | ok | ok | ok | all checks passed |
| case_145 | pass | ok | ok | ok | all checks passed |
| case_147 | pass | ok | ok | ok | all checks passed |
| case_148 | flag | ok | flag | ok | [reasoning] rule not applied: capacity_non_transferable (ad-limit_181) |
| case_149 | pass | ok | ok | ok | all checks passed |
| case_150 | pass | ok | ok | ok | all checks passed |
| case_151 | pass | ok | ok | ok | all checks passed |
| case_152 | pass | ok | ok | ok | all checks passed |
| case_153 | pass | ok | ok | ok | all checks passed |
| case_155 | pass | ok | ok | ok | all checks passed |
| case_156 | pass | ok | ok | ok | all checks passed |
| case_157 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break |
| case_158 | pass | ok | ok | ok | all checks passed |
| case_160 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_161 | pass | ok | ok | ok | all checks passed |
| case_162 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break; [reasoning] approval note: ad_76 in scope_1146: the description cannot settle the approval note; [reasoning] approval note: ad_76: the reading excluded it on the note, the per-ad check says cannot_tell |
| case_164 | pass | ok | ok | ok | all checks passed |
| case_165 | pass | ok | ok | ok | all checks passed |
| case_166 | pass | ok | ok | ok | all checks passed |
| case_168 | pass | ok | ok | ok | all checks passed |
| case_169 | pass | ok | ok | ok | all checks passed |
| case_170 | flag | ok | flag | ok | [reasoning] rule not applied: missing_reference_delivery (case_170); [reasoning] the question mentions a test and none is proposed |
| case_171 | pass | ok | ok | ok | all checks passed |
| case_172 | pass | ok | ok | ok | all checks passed |
| case_173 | pass | ok | ok | ok | all checks passed |
| case_175 | pass | ok | ok | ok | all checks passed |
| case_176 | flag | ok | flag | ok | [reasoning] rule not applied: missing_reference_delivery (case_176); [reasoning] the question mentions a test and none is proposed |
| case_177 | pass | ok | ok | ok | all checks passed |
| case_178 | pass | ok | ok | ok | all checks passed |
| case_179 | pass | ok | ok | ok | all checks passed |
| case_180 | pass | ok | ok | ok | all checks passed |
| case_182 | flag | ok | flag | ok | [reasoning] rule not applied: test_media_minimum_conflict (case_182) |
| case_183 | pass | ok | ok | ok | all checks passed |
| case_184 | pass | ok | ok | ok | all checks passed |
| case_188 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['creative:0'] |
| case_189 | pass | ok | ok | ok | all checks passed |
| case_190 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_191 | pass | ok | ok | ok | all checks passed |
| case_192 | flag | ok | flag | flag | [reasoning] approval note: ad_201 in scope_1161: the description cannot settle the approval note; [decision] ad_201 is funded and its description cannot settle ad-limit_826 |
| case_193 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_195 | pass | ok | ok | ok | all checks passed |
| case_196 | pass | ok | ok | ok | all checks passed |
| case_197 | pass | ok | ok | ok | all checks passed |
| case_198 | pass | ok | ok | ok | all checks passed |
| case_199 | pass | ok | ok | ok | all checks passed |
| case_200 | pass | ok | ok | ok | all checks passed |
| case_201 | pass | ok | ok | ok | all checks passed |
| case_202 | pass | ok | ok | ok | all checks passed |
| case_205 | pass | ok | ok | ok | all checks passed |
| case_207 | pass | ok | ok | ok | all checks passed |
| case_208 | pass | ok | ok | ok | all checks passed |
| case_209 | pass | ok | ok | ok | all checks passed |
| case_210 | pass | ok | ok | ok | all checks passed |
| case_211 | pass | ok | ok | ok | all checks passed |
| case_212 | pass | ok | ok | ok | all checks passed |
| case_213 | pass | ok | ok | ok | all checks passed |
| case_214 | pass | ok | ok | ok | all checks passed |
| case_215 | pass | ok | ok | ok | all checks passed |
| case_216 | flag | ok | flag | ok | [reasoning] rule not applied: placement_requires_samsung_presents_visible (ad-limit_784) |
| case_217 | pass | ok | ok | ok | all checks passed |
| case_218 | pass | ok | ok | ok | all checks passed |
| case_219 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_221 | pass | ok | ok | ok | all checks passed |
| case_222 | pass | ok | ok | ok | all checks passed |
| case_224 | pass | ok | ok | ok | all checks passed |
| case_225 | pass | ok | ok | ok | all checks passed |
| case_226 | pass | ok | ok | ok | all checks passed |
| case_227 | pass | ok | ok | ok | all checks passed |
| case_228 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale'] |
| case_229 | flag | ok | flag | ok | [reasoning] rule not applied: reference_delivery_missing (case_229); [reasoning] the question mentions a test and none is proposed |
| case_231 | pass | ok | ok | ok | all checks passed |
| case_232 | pass | ok | ok | ok | all checks passed |
| case_233 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale']; [reasoning] rule not applied: min_test_budget_per_arm (case_233) |
| case_234 | pass | ok | ok | ok | all checks passed |
| case_235 | pass | ok | ok | ok | all checks passed |
| case_236 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_237 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break; [reasoning] approval note: ad_21 in scope_1181: the description cannot settle the approval note; [reasoning] approval note: ad_21: the reading excluded it on the note, the per-ad check says cannot_tell |
| case_238 | pass | ok | ok | ok | all checks passed |
| case_240 | pass | ok | ok | ok | all checks passed |
| case_241 | flag | ok | flag | ok | [reasoning] rule not applied: handoff_creative_compliance (ad-limit_880) |
| case_242 | pass | ok | ok | ok | all checks passed |
| case_243 | pass | ok | ok | ok | all checks passed |
| case_244 | pass | ok | ok | ok | all checks passed |
| case_245 | pass | ok | ok | ok | all checks passed |
| case_246 | pass | ok | ok | ok | all checks passed |
| case_247 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale'] |
| case_249 | pass | ok | ok | ok | all checks passed |
| case_250 | pass | ok | ok | ok | all checks passed |
| case_251 | pass | ok | ok | ok | all checks passed |
| case_253 | pass | ok | ok | ok | all checks passed |
| case_254 | pass | ok | ok | ok | all checks passed |
| case_255 | pass | ok | ok | ok | all checks passed |
| case_256 | pass | ok | ok | ok | all checks passed |
| case_257 | pass | ok | ok | ok | all checks passed |
| case_258 | pass | ok | ok | ok | all checks passed |
| case_260 | pass | ok | ok | ok | all checks passed |
| case_261 | pass | ok | ok | ok | all checks passed |
| case_263 | pass | ok | ok | ok | all checks passed |
| case_264 | pass | ok | ok | ok | all checks passed |
| case_265 | pass | ok | ok | ok | all checks passed |
| case_266 | pass | ok | ok | ok | all checks passed |
| case_267 | pass | ok | ok | ok | all checks passed |
| case_268 | flag | ok | flag | flag | [reasoning] approval note: ad_203 in scope_1196: the description cannot settle the approval note; [decision] ad_203 is funded and its description cannot settle ad-limit_832 |
| case_270 | pass | ok | ok | ok | all checks passed |
| case_272 | pass | ok | ok | ok | all checks passed |
| case_273 | pass | ok | ok | ok | all checks passed |
| case_274 | pass | ok | ok | ok | all checks passed |
| case_275 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['creative:1']; [reasoning] the question mentions a test and none is proposed |
| case_276 | pass | ok | ok | ok | all checks passed |
| case_277 | pass | ok | ok | ok | all checks passed |
| case_281 | pass | ok | ok | ok | all checks passed |
| case_282 | pass | ok | ok | ok | all checks passed |
| case_283 | flag | ok | flag | ok | [reasoning] rule not applied: reference_delivery_not_found (case_283); [reasoning] the question mentions a test and none is proposed |
| case_285 | pass | ok | ok | ok | all checks passed |
| case_287 | pass | ok | ok | ok | all checks passed |
| case_288 | pass | ok | ok | ok | all checks passed |
| case_289 | pass | ok | ok | ok | all checks passed |
| case_290 | pass | ok | ok | ok | all checks passed |
| case_291 | pass | ok | ok | ok | all checks passed |
| case_293 | fail | ok | fail | ok | [reasoning] text: ad_12 is said to get $60; allocations_json has $64 |
| case_294 | pass | ok | ok | ok | all checks passed |
| case_295 | pass | ok | ok | ok | all checks passed |
| case_296 | pass | ok | ok | ok | all checks passed |
| case_297 | pass | ok | ok | ok | all checks passed |
| case_298 | pass | ok | ok | ok | all checks passed |
| case_299 | pass | ok | ok | ok | all checks passed |
| case_300 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_302 | pass | ok | ok | ok | all checks passed |
| case_303 | pass | ok | ok | ok | all checks passed |
| case_304 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break |
| case_305 | pass | ok | ok | ok | all checks passed |
| case_306 | pass | ok | ok | ok | all checks passed |
| case_307 | pass | ok | ok | ok | all checks passed |
| case_308 | pass | ok | ok | ok | all checks passed |
| case_309 | pass | ok | ok | ok | all checks passed |
| case_311 | pass | ok | ok | ok | all checks passed |
| case_312 | pass | ok | ok | ok | all checks passed |
| case_313 | pass | ok | ok | ok | all checks passed |
| case_314 | pass | ok | ok | ok | all checks passed |
| case_315 | pass | ok | ok | ok | all checks passed |
| case_316 | pass | ok | ok | ok | all checks passed |
| case_317 | pass | ok | ok | ok | all checks passed |
| case_318 | pass | ok | ok | ok | all checks passed |
| case_319 | pass | ok | ok | ok | all checks passed |
| case_320 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_322 | pass | ok | ok | ok | all checks passed |
| case_323 | pass | ok | ok | ok | all checks passed |
| case_325 | pass | ok | ok | ok | all checks passed |
| case_326 | pass | ok | ok | ok | all checks passed |
| case_327 | pass | ok | ok | ok | all checks passed |
| case_328 | pass | ok | ok | ok | all checks passed |
| case_329 | pass | ok | ok | ok | all checks passed |
| case_330 | flag | ok | flag | ok | [reasoning] rule not applied: exclude_planning_attribution_from_funding (outcome-report_3397) |
| case_331 | flag | ok | flag | ok | [reasoning] rule not applied: define_engagement_target (case_331); [reasoning] rule not applied: resolve_reference_delivery (case_331); [reasoning] the question mentions a test and none is proposed |
| case_332 | pass | ok | ok | ok | all checks passed |
| case_333 | pass | ok | ok | ok | all checks passed |
| case_334 | flag | ok | flag | ok | [reasoning] rule not applied: planning_deck_misattribution (outcome-report_3404) |
| case_335 | pass | ok | ok | ok | all checks passed |
| case_336 | pass | ok | ok | ok | all checks passed |
| case_337 | pass | ok | ok | ok | all checks passed |
| case_339 | pass | ok | ok | ok | all checks passed |
| case_340 | pass | ok | ok | ok | all checks passed |
| case_342 | pass | ok | ok | ok | all checks passed |
| case_343 | pass | ok | ok | ok | all checks passed |
| case_346 | pass | ok | ok | ok | all checks passed |
| case_347 | pass | ok | ok | ok | all checks passed |
| case_348 | pass | ok | ok | ok | all checks passed |
| case_349 | pass | ok | ok | ok | all checks passed |
| case_350 | pass | ok | ok | ok | all checks passed |
| case_351 | pass | ok | ok | ok | all checks passed |
| case_352 | flag | ok | flag | ok | [reasoning] rule not applied: test_min_spend_per_arm (case_352) |
| case_353 | pass | ok | ok | ok | all checks passed |
| case_354 | pass | ok | ok | ok | all checks passed |
| case_355 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_358 | pass | ok | ok | ok | all checks passed |
| case_359 | flag | ok | flag | ok | [reasoning] rule not applied: reference_delivery_missing (case_359); [reasoning] the question mentions a test and none is proposed |
| case_360 | pass | ok | ok | ok | all checks passed |
| case_361 | pass | ok | ok | ok | all checks passed |
| case_362 | pass | ok | ok | ok | all checks passed |
| case_364 | pass | ok | ok | ok | all checks passed |
| case_365 | pass | ok | ok | ok | all checks passed |
| case_366 | flag | ok | flag | ok | [reasoning] rule not applied: conditional_test_recommendation (case_366) |
| case_367 | pass | ok | ok | ok | all checks passed |
| case_370 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale'] |
| case_371 | flag | ok | flag | ok | [reasoning] rule not applied: missing_reference_delivery (case_371); [reasoning] the question mentions a test and none is proposed |
| case_372 | pass | ok | ok | ok | all checks passed |
| case_374 | flag | ok | flag | ok | [reasoning] rule not applied: test_budget_minimum (case_374) |
| case_375 | pass | ok | ok | ok | all checks passed |
| case_376 | pass | ok | ok | ok | all checks passed |
| case_377 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_378 | pass | ok | ok | ok | all checks passed |
| case_379 | pass | ok | ok | ok | all checks passed |
| case_380 | pass | ok | ok | ok | all checks passed |
| case_382 | pass | ok | ok | ok | all checks passed |
| case_383 | pass | ok | ok | ok | all checks passed |
| case_384 | flag | ok | flag | ok | [reasoning] rule not applied: missing_reference_delivery (case_384); [reasoning] the question mentions a test and none is proposed |
| case_385 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale'] |
| case_386 | pass | ok | ok | ok | all checks passed |
| case_387 | pass | ok | ok | ok | all checks passed |
| case_388 | pass | ok | ok | ok | all checks passed |
| case_389 | pass | ok | ok | ok | all checks passed |
| case_390 | pass | ok | ok | ok | all checks passed |
| case_391 | flag | ok | flag | flag | [reasoning] approval note: ad_220 in scope_1275: the description cannot settle the approval note; [decision] ad_220 is funded and its description cannot settle ad-limit_940 |
| case_392 | pass | ok | ok | ok | all checks passed |
| case_393 | pass | ok | ok | ok | all checks passed |
| case_394 | flag | ok | flag | ok | [reasoning] approval note: ad_192 in scope_896: the description cannot settle the approval note |
| case_395 | pass | ok | ok | ok | all checks passed |
| case_396 | pass | ok | ok | ok | all checks passed |
| case_397 | flag | ok | flag | ok | [reasoning] rule not applied: creative_compliance_gate (ad-limit_873) |
| case_398 | pass | ok | ok | ok | all checks passed |
| case_399 | pass | ok | ok | ok | all checks passed |
| case_400 | pass | ok | ok | ok | all checks passed |
| case_401 | pass | ok | ok | ok | all checks passed |
| case_402 | pass | ok | ok | ok | all checks passed |
| case_404 | pass | ok | ok | ok | all checks passed |
| case_406 | pass | ok | ok | ok | all checks passed |
| case_407 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break |
| case_408 | pass | ok | ok | ok | all checks passed |
| case_409 | pass | ok | ok | ok | all checks passed |
| case_411 | pass | ok | ok | ok | all checks passed |
| case_412 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_413 | flag | ok | flag | ok | [reasoning] rule not applied: exclude_partial_data_benchmark (outcome-report_4715) |
| case_414 | flag | ok | flag | ok | [reasoning] rule not applied: test_budget_floor (case_414) |
| case_415 | pass | ok | ok | ok | all checks passed |
| case_416 | pass | ok | ok | ok | all checks passed |
| case_417 | pass | ok | ok | ok | all checks passed |
| case_418 | pass | ok | ok | ok | all checks passed |
| case_419 | pass | ok | ok | ok | all checks passed |
| case_421 | pass | ok | ok | ok | all checks passed |
| case_422 | pass | ok | ok | ok | all checks passed |
| case_423 | pass | ok | ok | ok | all checks passed |
| case_424 | pass | ok | ok | ok | all checks passed |
| case_425 | pass | ok | ok | ok | all checks passed |
| case_426 | pass | ok | ok | ok | all checks passed |
| case_427 | pass | ok | ok | ok | all checks passed |
| case_429 | pass | ok | ok | ok | all checks passed |
| case_430 | pass | ok | ok | ok | all checks passed |
| case_431 | pass | ok | ok | ok | all checks passed |
| case_432 | flag | ok | flag | ok | [reasoning] rule not applied: conditional_creative_test (case_432) |
| case_433 | flag | ok | flag | ok | [reasoning] rule not applied: mutually_exclusive_test_slots (ad-limit_698) |
| case_434 | pass | ok | ok | ok | all checks passed |
| case_435 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['creative:0', 'finding:ab-test_435', 'rationale'] |
| case_436 | pass | ok | ok | ok | all checks passed |
| case_437 | flag | ok | flag | ok | [reasoning] rule not applied: decision_before_secondary_settlement (case_437) |
| case_438 | pass | ok | ok | ok | all checks passed |
| case_440 | pass | ok | ok | ok | all checks passed |
| case_441 | pass | ok | ok | ok | all checks passed |
| case_442 | flag | ok | flag | ok | [reasoning] template text: prose: numbers not found in computed values or records: [5.56, 15.0, 17.0, 36.0, 100.0] |
| case_443 | pass | ok | ok | ok | all checks passed |
| case_444 | pass | ok | ok | ok | all checks passed |
| case_446 | pass | ok | ok | ok | all checks passed |
| case_447 | pass | ok | ok | ok | all checks passed |
| case_448 | pass | ok | ok | ok | all checks passed |
| case_449 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_450 | pass | ok | ok | ok | all checks passed |
| case_451 | pass | ok | ok | ok | all checks passed |
| case_452 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break |
| case_453 | pass | ok | ok | ok | all checks passed |
| case_454 | pass | ok | ok | ok | all checks passed |
| case_455 | flag | ok | flag | ok | [reasoning] rule not applied: language_requirement_overrides_performance (ad-limit_921) |
| case_456 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale'] |
| case_457 | flag | ok | flag | flag | [reasoning] approval note: ad_167 in scope_189: the description cannot settle the approval note; [reasoning] approval note: ad_71 in scope_189: the description cannot settle the approval note; [decision] ad_167 is funded and its description cannot settle ad-limit_706 |
| case_458 | pass | ok | ok | ok | all checks passed |
| case_459 | pass | ok | ok | ok | all checks passed |
| case_460 | pass | ok | ok | ok | all checks passed |
| case_461 | pass | ok | ok | ok | all checks passed |
| case_462 | pass | ok | ok | ok | all checks passed |
| case_463 | pass | ok | ok | ok | all checks passed |
| case_464 | pass | ok | ok | ok | all checks passed |
| case_465 | pass | ok | ok | ok | all checks passed |
| case_466 | pass | ok | ok | ok | all checks passed |
| case_467 | pass | ok | ok | ok | all checks passed |
| case_468 | pass | ok | ok | ok | all checks passed |
| case_469 | pass | ok | ok | ok | all checks passed |
| case_470 | flag | ok | flag | ok | [reasoning] template text: prose: numbers not found in computed values or records: [5.25, 6.5, 35.25, 44.0] |
| case_471 | pass | ok | ok | ok | all checks passed |
| case_472 | pass | ok | ok | ok | all checks passed |
| case_473 | pass | ok | ok | ok | all checks passed |
| case_474 | pass | ok | ok | ok | all checks passed |
| case_477 | pass | ok | ok | ok | all checks passed |
| case_479 | pass | ok | ok | ok | all checks passed |
| case_480 | pass | ok | ok | ok | all checks passed |
| case_481 | pass | ok | ok | ok | all checks passed |
| case_482 | pass | ok | ok | ok | all checks passed |
| case_483 | pass | ok | ok | ok | all checks passed |
| case_484 | pass | ok | ok | ok | all checks passed |
| case_485 | pass | ok | ok | ok | all checks passed |
| case_486 | pass | ok | ok | ok | all checks passed |
| case_487 | pass | ok | ok | ok | all checks passed |
| case_488 | pass | ok | ok | ok | all checks passed |
| case_490 | flag | ok | flag | ok | [reasoning] rule not applied: test_budget_floor_per_arm (case_490) |
| case_491 | pass | ok | ok | ok | all checks passed |
| case_492 | pass | ok | ok | ok | all checks passed |
| case_494 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_495 | pass | ok | ok | ok | all checks passed |
| case_497 | pass | ok | ok | ok | all checks passed |
| case_498 | pass | ok | ok | ok | all checks passed |
| case_499 | pass | ok | ok | ok | all checks passed |
| case_500 | pass | ok | ok | ok | all checks passed |
| case_501 | pass | ok | ok | ok | all checks passed |
| case_502 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['rationale'] |
| case_503 | pass | ok | ok | ok | all checks passed |
| case_505 | pass | ok | ok | ok | all checks passed |
| case_507 | pass | ok | ok | ok | all checks passed |
| case_510 | pass | ok | ok | ok | all checks passed |
| case_512 | flag | ok | flag | ok | [reasoning] rule not applied: prefer_delivery_level_over_planning_attribution (case_512) |
| case_513 | flag | ok | flag | ok | [reasoning] approval note: ad_101 in scope_1323: the description cannot settle the approval note |
| case_514 | pass | ok | ok | ok | all checks passed |
| case_515 | pass | ok | ok | ok | all checks passed |
| case_516 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break |
| case_517 | pass | ok | ok | ok | all checks passed |
| case_518 | pass | ok | ok | ok | all checks passed |
| case_519 | pass | ok | ok | ok | all checks passed |
| case_520 | pass | ok | ok | ok | all checks passed |
| case_521 | pass | ok | ok | ok | all checks passed |
| case_522 | pass | ok | ok | ok | all checks passed |
| case_523 | pass | ok | ok | ok | all checks passed |
| case_525 | pass | ok | ok | ok | all checks passed |
| case_526 | pass | ok | ok | ok | all checks passed |
| case_528 | pass | ok | ok | ok | all checks passed |
| case_529 | pass | ok | ok | ok | all checks passed |
| case_531 | pass | ok | ok | ok | all checks passed |
| case_532 | pass | ok | ok | ok | all checks passed |
| case_533 | pass | ok | ok | ok | all checks passed |
| case_534 | pass | ok | ok | ok | all checks passed |
| case_535 | pass | ok | ok | ok | all checks passed |
| case_536 | flag | ok | flag | ok | [reasoning] rule not applied: single_element_attribution (ab-test_536) |
| case_537 | flag | ok | flag | ok | [reasoning] rule not applied: ignore_planning_attribution (outcome-report_3849) |
| case_538 | pass | ok | ok | ok | all checks passed |
| case_539 | pass | ok | ok | ok | all checks passed |
| case_541 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_542 | pass | ok | ok | ok | all checks passed |
| case_543 | pass | ok | ok | ok | all checks passed |
| case_544 | pass | ok | ok | ok | all checks passed |
| case_545 | pass | ok | ok | ok | all checks passed |
| case_546 | pass | ok | ok | ok | all checks passed |
| case_547 | pass | ok | ok | ok | all checks passed |
| case_548 | pass | ok | ok | ok | all checks passed |
| case_550 | pass | ok | ok | ok | all checks passed |
| case_551 | pass | ok | ok | ok | all checks passed |
| case_552 | pass | ok | ok | ok | all checks passed |
| case_553 | pass | ok | ok | ok | all checks passed |
| case_554 | pass | ok | ok | ok | all checks passed |
| case_555 | pass | ok | ok | ok | all checks passed |
| case_556 | pass | ok | ok | ok | all checks passed |
| case_557 | pass | ok | ok | ok | all checks passed |
| case_559 | pass | ok | ok | ok | all checks passed |
| case_561 | pass | ok | ok | ok | all checks passed |
| case_562 | pass | ok | ok | ok | all checks passed |
| case_565 | pass | ok | ok | ok | all checks passed |
| case_567 | pass | ok | ok | ok | all checks passed |
| case_568 | pass | ok | ok | ok | all checks passed |
| case_569 | pass | ok | ok | ok | all checks passed |
| case_570 | pass | ok | ok | ok | all checks passed |
| case_571 | flag | ok | flag | ok | [reasoning] rule not applied: test_only_if_zero_settled_claims (case_571) |
| case_572 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break |
| case_573 | pass | ok | ok | ok | all checks passed |
| case_574 | pass | ok | ok | ok | all checks passed |
| case_575 | pass | ok | ok | ok | all checks passed |
| case_576 | pass | ok | ok | ok | all checks passed |
| case_577 | pass | ok | ok | ok | all checks passed |
| case_578 | pass | ok | ok | ok | all checks passed |
| case_579 | pass | ok | ok | ok | all checks passed |
| case_580 | pass | ok | ok | ok | all checks passed |
| case_581 | flag | ok | flag | ok | [reasoning] tie on the primary metric, settled by the default tie-break |
| case_582 | pass | ok | ok | ok | all checks passed |
| case_584 | pass | ok | ok | ok | all checks passed |
| case_585 | pass | ok | ok | ok | all checks passed |
| case_586 | pass | ok | ok | ok | all checks passed |
| case_587 | pass | ok | ok | ok | all checks passed |
| case_588 | pass | ok | ok | ok | all checks passed |
| case_589 | pass | ok | ok | ok | all checks passed |
| case_590 | pass | ok | ok | ok | all checks passed |
| case_591 | pass | ok | ok | ok | all checks passed |
| case_592 | pass | ok | ok | ok | all checks passed |
| case_593 | pass | ok | ok | ok | all checks passed |
| case_595 | pass | ok | ok | ok | all checks passed |
| case_596 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_597 | pass | ok | ok | ok | all checks passed |
| case_598 | pass | ok | ok | ok | all checks passed |
| case_599 | flag | ok | flag | ok | [reasoning] rule not applied: placement_requirement_override (case_599) |
| case_600 | pass | ok | ok | ok | all checks passed |
| case_601 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_602 | pass | ok | ok | ok | all checks passed |
| case_603 | pass | ok | ok | ok | all checks passed |
| case_604 | pass | ok | ok | ok | all checks passed |
| case_605 | pass | ok | ok | ok | all checks passed |
| case_606 | pass | ok | ok | ok | all checks passed |
| case_607 | pass | ok | ok | ok | all checks passed |
| case_608 | pass | ok | ok | ok | all checks passed |
| case_609 | pass | ok | ok | ok | all checks passed |
| case_610 | pass | ok | ok | ok | all checks passed |
| case_611 | pass | ok | ok | ok | all checks passed |
| case_612 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['creative:0'] |
| case_613 | pass | ok | ok | ok | all checks passed |
| case_614 | pass | ok | ok | ok | all checks passed |
| case_617 | pass | ok | ok | ok | all checks passed |
| case_618 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_619 | pass | ok | ok | ok | all checks passed |
| case_620 | pass | ok | ok | ok | all checks passed |
| case_621 | pass | ok | ok | ok | all checks passed |
| case_622 | pass | ok | ok | ok | all checks passed |
| case_624 | pass | ok | ok | ok | all checks passed |
| case_625 | flag | ok | flag | ok | [reasoning] the question mentions a test and none is proposed |
| case_626 | pass | ok | ok | ok | all checks passed |
| case_627 | pass | ok | ok | ok | all checks passed |
| case_628 | pass | ok | ok | ok | all checks passed |
| case_629 | pass | ok | ok | ok | all checks passed |
| case_631 | pass | ok | ok | ok | all checks passed |
| case_632 | pass | ok | ok | ok | all checks passed |
| case_634 | pass | ok | ok | ok | all checks passed |
| case_635 | pass | ok | ok | ok | all checks passed |
| case_638 | pass | ok | ok | ok | all checks passed |
| case_639 | flag | ok | flag | ok | [reasoning] rule not applied: creative_address_validation (case_639) |
| case_640 | pass | ok | ok | ok | all checks passed |
| case_641 | flag | ok | flag | ok | [reasoning] claim checker rejected text, template used for ['creative:0'] |
| case_642 | flag | ok | flag | ok | [reasoning] rule not applied: pending_audit_worst_case_passes (case_642) |
| case_643 | flag | ok | flag | ok | [reasoning] template text: prose: numbers not found in computed values or records: [3.0]; [reasoning] rule not applied: worst_case_secondary_limit (case_643) |
