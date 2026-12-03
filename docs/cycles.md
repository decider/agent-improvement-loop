# Cycle 1 on the airline desk

**Result.** One full cycle ran on real models. It tested three fixes in parallel, dropped two and integrated one. On all 24 tasks the desk's pass rate rose from **62/143 (43%) to 79/140 (56%)**: +0.122 mean paired reward, interval +0.036 to +0.209 (`c1-integration`, `promote`). Cycle 2 did not run; the owner chose to stop after cycle 1 (2 December 2026).

Desk agents `openai/gpt-4.1-mini`, customer `openai/gpt-4.1-2025-04-14` (pinned). Store `runs/round-2`, designs in `examples/airline_desk/cycle-1/`. Rules: `aa-gate-v2` for A/Bs, `no-harm-v1` for integration.

## The cycle

| Step | Study | What happened | Decision | USD |
|---|---|---|---|---|
| Census | round 1 and round 2 A/As | The top 3 first blockers: a write the policy forbids, a wrong price or count, compensation the policy does not allow | n/a | n/a |
| Experiment 1 | `c1-e1-write-contracts-retest` | Tool contracts for the three write tools, 15 tasks, fresh seeds | `no_effect`, +0.052 (−0.017, +0.121) | 8.70 |
| Experiment 2 | `c1-e2-search-price-contract` | Pricing rules in the search tool contracts, 4 tasks (pilot) | harmful, −0.200 (−0.367, −0.033) | 1.87 |
| Experiment 3 | `c1-e3-refunds-prompt` | The Refunds agent's complete compensation conditions, tasks 5 and 38 | `promote`, +0.672 (+0.534, +0.793) | 3.11 |
| A/A gate | `c1-aa-parent` | 24 tasks, 96 pairs, two identical arms | `no_effect`, −0.011 (−0.121, +0.099): gate passes | 5.23 |
| Integration | `c1-integration` | Experiment 3 on all 24 tasks: a no-harm check (margin 0.10) | `promote`, +0.122 (+0.036, +0.209) | 7.66 |
| Integrate | promotion record | `prompts/refunds.md` rewritten; desk revision `090b5143` → `bb6ee8e9` | kept | 0 |
| Held-out check | `c1-heldout` | The frozen candidate on 11 held-out tasks never run before; calibration borrowed from `c1-aa-parent` | `promote` (no harm), +0.062 (−0.042, +0.156) | 6.07 |

Cycle 1 cost 32.64 USD with no unknown costs, including the held-out check; the whole project so far cost 75.61 USD.

## Held-out check

- **Result.** No loss larger than 0.10 on unseen tasks; the gain is not proven there (the interval includes zero). Pass rate 44/99 → 49/96, with 15 pairs recovered and 9 regressed.
- **The mechanism replicates.** Tasks 2 and 27 are compensation requests that should get no certificate: 1/9 → 9/9 and 5/9 → 7/9.
- **Not explained.** Tasks 22 and 24, booking changes the Refunds agent never handles, fell from 2/9 to 0/9 each. Probably noise, but nobody has read those runs.
- **How.** Run from tag `c1-heldout-frozen` (the branch `frozen-c1` in the registered design), whose desk files match the promoted revision. Each held-out task's first exposure is this study, so the verdict's evidence class is `heldout`. The confirmation is appended to the promotion record.

## What the loop caught

- **A fix that looked real was noise.** Round 2 measured experiment 1 at +0.140. On fresh seeds it was +0.052 with an interval including zero. It is not integrated.
- **A fix that moved its target made things worse.** Experiment 2 cut wrong amounts (9 → 4 of 32 runs), but forbidden basic-economy changes rose and reward fell. It was a pilot, so it could never be promoted.
- **A big win on two tasks was checked for harm on all 24.** Experiment 3's +0.67 on tasks 5 and 38 held up on the whole cohort, with 27 pairs recovered and 10 regressed.

## What went wrong on the way

- **The old A/A noise band double-counted noise.** It blocked round 2's +0.140 although the interval excluded zero. The A/A is now a calibration gate only (`aa-gate-v2`).
- **Integration as a second gain test was unaffordable.** A fix on 2 of 24 tasks adds about +0.05 across all 24, which needs about 1,200 pairs. The owner chose a no-harm check instead (`no-harm-v1`).
- **The provider account ran out of credits mid-study.** 46 pairs crashed in both arms before grading, all in tasks 37–48, so the first verdict was `preliminary`. After a top-up, `improveloop study rerun` reran exactly those pairs under a recorded reason; the new official verdict names the one it supersedes.

## Limits

- No task in the cohort expects an allowed certificate, so "allowed compensation is still paid" is untested.
- One cycle shows the loop end to end; it does not show that repeated cycles keep improving the desk.

## The new desk's errors

See `examples/airline_desk/cycle-1/census/README.md`: a census of both integration arms, the errors the fix removed, and the top 3 left for a next cycle.
