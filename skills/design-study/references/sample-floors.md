# Sample floors and expansion

Runs are usually cheap next to the cost of a wrong decision. Sample enough to
see the spread from the start, and decide in advance how far you will go.

## Floors

| Purpose | Floor |
|---|---|
| Smoke test | 1 run. Checks setup only; never evidence |
| A/A check | At least 10 pairs across at least 2 scenarios |
| Screen | At least 10 matched pairs per scenario on at least 3 scenarios |
| Promotion | At least 30 matched pairs in total, plus held-out confirmation |

The floor is a minimum, not a confidence guarantee. The power check computes
the real need from the A/A spread and `min_effect`, and refuses a design below
it; a verdict with fewer known pairs than it needs is `preliminary`.

Round 1 shows the scale: an A/A with 29% of pairs discordant needs about 100
pairs for +0.20, 167 for +0.15 and 346 for +0.10. The A/A sets no band, but to
be a useful calibration check its interval half-width should be at most
`min_effect / 2`; the half-width shrinks with the square root of the A/A's
pairs, so that often needs a larger A/A than the 10-pair floor
(`improveloop power` prints the size; see `docs/study-design.md`, Power).

## Expansion

Declare before running:

- **Condition:** for example "treatment leads by fewer than the minimum useful
  effect, or a guardrail is within tolerance but close".
- **Size:** pairs added to both arms (for example +20 pairs).
- **Ceiling:** the most pairs in total.

Example: a 10-pair screen shows the target cluster falling from 6 to 1 while
another check drops from 10 to 9. Keep the candidate as promising with an
unsure trade-off. Expand to 30 pairs, adding fresh matched pairs to both arms,
and report the expansion cohort beside the screen.

Rules:

- Expand complete matched sets, both arms together.
- Never rerun only the disappointing arm or only failed runs.
- Stop at the ceiling. If still unclear, the decision is inconclusive.
- Never add favourable runs and call the pooled result confirmation.

## Repeats and coverage

- Repeat from fresh copies of the same start. Continuing a good run is a
  continuation, not a repeat.
- Same seed in both arms pairs the start, not the model's sampling.
- New scenario families test transfer; new seeds of a tuned scenario do not.
