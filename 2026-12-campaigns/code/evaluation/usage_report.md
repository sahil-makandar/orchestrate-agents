# Token usage and cost

Run `review_final3`, the run that produced `output.csv`: 500 requests. Source: its `calls.jsonl`.

| provider | model | calls answered | of which from cache | failed attempts | tokens in | tokens out | estimate at list price |
|---|---|---|---|---|---|---|---|
| groq | openai/gpt-oss-120b | 25 | 25 | 0 | 53358 | 47118 | $0.0511 |
| nvidia | nvidia/nemotron-3-ultra-550b-a55b | 875 | 875 | 0 | 2827334 | 1722122 | $5.2023 |
| nvidia | nvidia/nemotron-3.5-lightning-30b-a3b | 474 | 474 | 0 | 1108764 | 270120 | $0.1095 |
| nvidia | nvidia/nemotron-3.5-super-vl-120b-a12b | 654 | 654 | 2 | 1616316 | 631183 | $0.5391 |
| **all** |  | 2028 | 2028 | 2 | 5605772 | 2670543 | $5.9020 |

| measure | total | per request |
|---|---|---|
| calls | 2028 | 4.06 |
| tokens in | 5605772 | 11212 |
| tokens out | 2670543 | 5341 |
| total tokens | 8276315 | 16553 |
| actual cost (free tiers) | $0.00 | $0.00 |
| estimate at list price | $5.90 | $0.01180 |

- *From cache*: an identical call made earlier in development was reused. Its tokens are counted, because the output depends on it.
- *Failed attempts* (rate limits, timeouts, unusable replies) returned no billable tokens except where a reply arrived and was rejected; those tokens are counted above.
- Prices are the assumed paid rates in `prices.json`, with their sources; they are not what was charged.

**One-time media descriptions** (not part of the run, shipped as `media_descriptions.json`): 78 Gemini calls, 198615 tokens in, 60418 out.

**Answered and rejected.** The "calls answered" column counts every call that returned tokens: 2,026 answered and
2 whose reply arrived but was rejected (case_232, a rewrite that came back unchanged; case_237, an empty placement
reply, both on Super VL). Those 2 are also the 2 failed attempts in the table, and their tokens are counted.

**How these rows were produced.** `review_final3` replays recorded replies, so it shows as cached; its tokens are
those of the calls the rows depend on. The first pass is the run `full3` (2,014 calls, 5,543,973 tokens in,
2,660,291 out). The second pass over the text added 14 calls, 61,799 tokens in and 10,252 out. Building and measuring
the second pass, including the claim check that was not shipped, took a further 144 answered calls (416,460 tokens in,
96,119 out) and 361 refused or timed-out requests, not counted above.

**The live run behind the first pass.** `full3` replays `full2`, the 500-case live run, so most of its calls come from
the cache. `full2` itself took 74 minutes: 2,017 answered calls (1,291 of them from earlier development runs),
5,559,448 tokens in, 2,708,048 out, 356 failed attempts, most of them rate limits.
