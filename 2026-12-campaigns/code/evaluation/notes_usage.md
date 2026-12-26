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
