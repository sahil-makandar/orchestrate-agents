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

