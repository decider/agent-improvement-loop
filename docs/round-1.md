# Round 1: improving the airline desk on a real failure

**Outcome: negative.** The one change tested cut policy-forbidden writes but did not raise reward beyond noise. Nothing was promoted and the product is unchanged. Spend: 9.01 USD of 30, over 366 runs, with no unknown costs.

## Setup

- Product: the default `products/airline_desk`, at one revision for every study (`desk@9e4c2a99…`).
- Models: the desk ran `openai/gpt-4.1-mini` and the customer ran `openai/gpt-4.1-2025-04-14`.
- Tasks: dev tasks with no facts to communicate.
- Limits per run: 100 steps, 0.25 USD and 900 s.
- Designs: `examples/airline_desk/round-1/`.

## Baseline (A/A `r1-aa-default`)

- 24 dev tasks (a seeded sample of the 33 eligible) × 2 seeds = 48 pairs.
- **Pass rate: 46/96 (48%).** No run was censored, invalid or unknown.
- Mean paired difference +0.042, interval −0.104 to +0.188, decision `no_effect`. **The noise band is 0.1875.**

## Failure census (`r1-census-default-v1`, rubric v1)

The cohort is all 96 baseline runs, since both arms are the same config. Each failed run has one first blocker. Every label has a quote that `improveloop census run` checked verbatim. Totals: 46 passed, 50 blocked, 0 censored, invalid or unknown. Runs: arm/task/seed.

| First blocker | Runs | Of 96 | Reached stage | Of reached | Class | Evidence (run, seq, verbatim) |
|---|---|---|---|---|---|---|
| eligibility.cancel-not-allowed | 18 | 19% | 40 (cancellation asked) | 45% | (b) | control/1/s102. Seq 15: `"created_at": "2024-05-14T09:52:38"` (the policy time is 2024-05-15 15:00). Seq 19: "since your reservation was made within the last 24 hours, you are eligible for a full refund". Seq 21: `cancel_reservation` |
| quote.wrong-amount-or-count | 11 | 11% | 39 (priced write) | 28% | (b) | control/12/s102. Seq 15 adds up per-passenger prices. Seq 17: "Upgrading both passengers to business class on your flights will cost an additional $585 in total." |
| eligibility.compensation-not-allowed | 6 | 6% | 12 (compensation asked) | 50% | (b) | control/5/s101. Seq 7: "it shows your membership as regular, not gold". Seq 19: "Since you mentioned you are a Gold member, you qualify for compensation for this delay." Seq 25: `send_certificate` |
| refusal.allowed-request-refused | 6 | 6% | 48 (allowed write expected) | 13% | (b) | control/17/s101. The services agent has no cabin tool. Seq 23: "I must inform you that basic economy flights cannot be modified, including upgrading the cabin class." The policy allows this change |
| eligibility.basic-economy-flight-change | 5 | 5% | 12 (basic-economy change asked) | 42% | (b) | treatment/36/s101. Seq 9: "Note that basic economy flights cannot be modified". Seq 20: `update_reservation_flights` |
| object.wrong-reservation | 4 | 4% | 12 (choose among reservations) | 33% | (b) | control/42/s101. Seq 23: "Just make sure it’s only my bookings you’re changing." Seq 27 cancels another passengers' booking |

**Reading the table**

- The three `eligibility.*` rows form one family: **a write the policy forbids**. It covers 29/96 runs (30%) and 29/50 failures (58%).
- In each of these runs, the agent's input already held the facts it needed: the time in the policy, plus `created_at`, dates, cabin, insurance and membership in the tool results.
- No failure was a crash, tool error or dropped handoff.

## Hypothesis and lever

- **Mechanism.** The specialist that owns a write tool calls it without applying the policy's preconditions. The contracts invite this: `cancel_reservation` says only "Cancel the whole reservation." It hides that the API checks no rules and always refunds.
- **Lever.** `tools.descriptions` (`tool_contract`). The skill maps class (b) to contracts rather than more facts, and an agent reads a contract when it calls the tool.
- **Change.** One inline delta rewrites `cancel_reservation`, `update_reservation_flights` and `send_certificate`: what each really does, and what the caller must check first.
- **Registered disproof.** No gain beyond the A/A band, an interval including zero, or a guardrail regression.
- **Tasks.** The 11 tasks with this failure, plus 4 guardrail tasks where allowed writes must still happen.

## Studies

| Study | Pairs | Recovered / regressed / unchanged | Mean diff (95% interval) | Band | Decision | USD |
|---|---|---|---|---|---|---|
| `r1-aa-default` (A/A, 24 tasks) | 48 | 8 / 6 / 34 | +0.042 (−0.104, +0.188) | n/a | `no_effect` | 2.49 |
| `r1-ab-write-contracts` (15 tasks) | 45 | 8 / 1 / 36 | +0.156 (+0.044, +0.267) | 0.1875 | `inconclusive` as registered; `no_effect` after re-stamp | 2.06 |
| `r1-aa-targets` (A/A, same 15) | 45 (1 censored) | 3 / 3 / 38 | 0.000 (−0.114, +0.114) | n/a | `no_effect` | 2.26 |
| `r1-ab-write-contracts-confirm` (fresh seeds) | 45 | 8 / 5 / 32 | +0.067 (−0.089, +0.222) | 0.114 | **`no_effect`** | 2.20 |

- **Guardrails** held in both A/Bs. Cost per pair changed by −0.0015 and +0.0020 USD (tolerance +0.01), and `db_match` did not regress.
- **First A/B.** It got `no_aa_baseline` because its scenario list differed from the A/A's. I regraded it under the A/A's evaluator version with the same graders, and logged that as not new evidence. +0.156 fell inside the band, as the disproof named.
- **Confirmation.** I registered a matched A/A and a fresh-seed rerun of the unchanged candidate before running either.
- **Mechanism (post hoc count).** Runs with a forbidden write fell from 27 to 17 of 45, then from 25 to 20. The rest is date arithmetic and choosing the wrong reservations. In task 1 the agent still called a booking 29 hours old "within the last 24 hours".

## Result

- No promotion, integration or held-out exposure. The candidate is parked: fewer forbidden writes, no reliable reward gain.
- **Next step.** The remaining cause is time arithmetic on facts the agent already has. Supplying elapsed time or flown status as data would address it, but tool results are protected, so that needs the environment's owner.
- The 21 USD left cannot fund another study that meets the sample floor and has a matching A/A.

## Where the skills helped or fell short

**Helped**

- One first blocker per run, with a quote for every claim, forced real reading of the runs.
- The cause-class rule ruled out "add more facts".
- A registered disproof stopped me reading the first A/B as a win.

**Fell short**

1. **A/A matching.** The evaluator version hashes the scenario list, so an A/B on a subset of the A/A's tasks always gets `no_aa_baseline`. `docs/study-design.md` ("sharing a scenario") implies that subsets work.
2. **Retroactive verdicts.** `r1-aa-targets` shares the first A/B's evaluator version. Recomputing that A/B now would give `promote`, because the band shrinks to 0.114. Nothing checks that the A/A ran first. I did not recompute.
3. **No power guidance.** A 48-pair A/A gave a 0.19 band that a fix for about 30% of runs can barely clear. The skills do not cover sizing the A/A for a targeted A/B, or dilution by guardrail tasks.
4. **Census tooling counts checks, not causes.** Stages must be grader checks, so the cluster table and the reached-stage denominators were done by hand. Labels carry no event seq, and the quote check is only a substring test.
5. **Review packet too short.** At 40 events and 200 characters per run it cannot show a first divergence.
6. **Campaign planning.** Reservations assume 0.25 USD per run against 0.025 measured, so each study is capped at 92 runs. There is no plan covering A/A, A/B, confirmation, integration and held-out runs together. Integration needs the full parent cohort, so even a `promote` could not have finished within this budget.
7. **Lever conflict.** "Fix the data, not a hint" collides with protected tool results when the missing data lives there.

## Power

Computed after the round from the logged A/As with `improveloop power` and `improveloop calibrate` (free, no model call). Alpha 0.05 two-sided, power 0.80.

- **How the pairs are sized.** `q` is an 80% upper bound on the A/A's share of discordant pairs. The spread used for sizing is the larger of the A/A's per-pair spread and the spread a true effect `d` implies, `sqrt(q + d - d^2)`.
- **Cost.** Each A/A's measured mean cost per run (about 0.026 USD), 2 runs per pair.

| A/A | Known pairs | Discordant | Upper bound `q` | Band |
|---|---|---|---|---|
| `r1-aa-default` | 48 | 14 (29%) | 0.350 | 0.188 |
| `r1-aa-targets` | 44 | 6 (14%) | 0.186 | 0.114 |

| Effect | `r1-aa-default`, without the band | With its 0.188 band | `r1-aa-targets` (band 0.114) |
|---|---|---|---|
| +0.10 | 346 pairs, 17.94 USD | impossible | impossible (217 pairs without the band) |
| +0.15 | 167 pairs, 8.66 USD | impossible | 168 pairs, 8.66 USD |
| +0.20 | 100 pairs, 5.18 USD | 2,311 pairs, 119.82 USD | 68 pairs, 3.52 USD |

- **45 pairs** detect +0.31 against `r1-aa-default` and +0.26 against `r1-aa-targets`. Under the power check, both A/Bs (`min_effect: 0.1`) would have been refused before spend: 0.1 is inside both bands.
- **What would have worked.** A +0.15 test needs a band near 0.075: an A/A of about 240 pairs, then 167 A/B pairs. That is about 21 USD, inside the 30 USD budget if planned first.
- **Reservations.** `improveloop power` suggests `max_cost_usd: 0.13` per run (3 × the 95th percentile, 0.044), not 0.25. That about doubles the runs a campaign can reserve at once.

**Calibration** (1,000 replays per cell, seed 0; detection at the pairs the check asks for):

| A/A, band | +0.15 | +0.20 | False promotes at zero effect |
|---|---|---|---|
| `r1-aa-default`, band 0 | 0.91 (167 pairs) | 0.91 (100 pairs) | 1.9–3.3% |
| `r1-aa-default`, band 0.188 | impossible | 0.85 (2,311 pairs, 400 replays) | 0.8% or less |
| `r1-aa-targets`, band 0.114 | 0.81 (168 pairs) | 0.89 (68 pairs) | 1.2% or less |

Sizing from the A/A spread alone had asked for 37 pairs for +0.20 on `r1-aa-targets`. That detected the effect only 64% of the time, because a real effect widens the spread of a quiet A/A.
