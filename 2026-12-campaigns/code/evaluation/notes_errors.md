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

