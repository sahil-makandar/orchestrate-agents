# orchestrate-agents

Agents I built for [HackerRank Orchestrate](https://www.hackerrank.com/blog/behind-the-scenes-of-hackerrank-orchestrate/),
a 24-hour challenge: build an agent, then defend the design in a technical interview.

Each folder has the submitted code, how it works, and what I would change. I add new editions as I take part.

| Edition | Problem | Who decides | Rank | Score |
|---|---|---|---|---|
| [September 2026](2026-09-buy-or-wait/) | Can this person afford the purchase? | Code. The model only extracts facts | #340 of 3,062 | 60.5 |
| [October 2026](2026-10-ghost-data/) | Was this person's data really deleted? | The model, within strict limits. Code checks it | #19 of 4,090 | 83.8 |
| [December 2026](2026-12-campaigns/) | Which ads should get the budget? | The model reads, code does the maths | about #128 | 76.4 |

## What carried over

1. **Where the model decides matters more than which model it is.** September gave it too little room. October gave it
   one bounded decision with validators around it, and that was the strongest result.
2. **Design the failure path first.** December's design was sound, but an unresolved check could still end in a
   recommendation. It should have stopped there.
3. **Score every output field.** The ones you do not measure are the ones that slip.
4. **Keep a test set you never look at.** In October and December I looked at mine while building, so those scores are
   not clean, and the reports say so.

## Running the code

Each folder has its own README with setup steps. HackerRank's datasets are not included; every README links to the
official repository to get them.

## Contact

Mahaboobsab (Sahil) Makandar, AI Solutions Engineer

- Portfolio: https://makandar.dev
- LinkedIn: https://linkedin.com/in/mahaboobsab-makandar
