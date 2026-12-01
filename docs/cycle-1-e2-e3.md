# Cycle 1, experiments 2 and 3

**Result.** Experiment 3 (compensation) got `promote`: +0.67 reward, interval +0.53 to +0.79. Experiment 2 (wrong prices) ran as a pilot and made reward worse: −0.20, `preliminary` (the rule alone gives `reject`). Spend: 4.99 USD of 14, no unknown costs. Nothing is integrated.

Store `runs/round-2`; A/A `r2-aa-targets` (band 0.149); designs in `examples/airline_desk/cycle-1/`; seeds 701–708 and 801–829.

## Experiment 3: compensation the policy does not allow

**Error.** In the A/A, tasks 5 and 38 are the only tasks where the customer asks for compensation. In 17 of their 24 runs, Refunds sent a delay certificate although nothing was changed or cancelled (task 5: 8/12, 2 of them censored; task 38: 9/12). The policy pays for a delay only after "changing or cancelling the reservation".

- control/5/s505, seq 17: "According to our policy, for delayed flights where the customer is a Gold member, we can offer a compensation"; `send_certificate` at seq 26.

**Hypothesis and lever.** Class (b). Step 2 of `refunds.md` lists the checks as "the reservation, the flight status and the customer's membership", which leaves out the change-or-cancel condition. Experiment 1 owns the `send_certificate` contract, so the lever is `instructions.specialists`: an inline `prompts.refunds` whose step 2 gives the policy's conditions, each checked from tool results.

**Power.** `min_effect` 0.20 needs 226 runs. Within 7 USD that allows a cap of 0.030 per run, which 5 of 12 A/A runs on task 5 exceeded. I registered 0.25 before running (53 known pairs) and planned 2 tasks × 29 seeds = 58 pairs, capped at 0.060 per run (worst case 6.96 USD).

**Decision: `promote`.**

- 58 known pairs: 40 recovered, 1 regressed, 17 unchanged, 0 censored.
- Pass rate: control 17/58, treatment 56/58.
- Mean paired difference +0.672, interval +0.534 to +0.793.
- Guardrails passed: `db_match` +0.672; cost per pair +0.0033 USD (tolerance 0.01).
- Forbidden certificates (declared diagnostic): 41/58 runs → 2/58. Cost 3.11 USD.

**Owed before promotion:**

- Integration on the 24-task parent cohort, and held-out runs.
- A check that allowed compensation is still paid (none of the 15 tasks expects a certificate).
- A combined arm with experiment 1 if it promotes, since it covers the same rule.
- A third scenario (the screen floor asks for 3).

## Experiment 2: wrong price or count before a write

**Error re-check.** Round 1 found this error on tasks 8, 10, 12, 17, 33 and 34, none of which is among the 15. In the A/A, 14 of the 48 runs on tasks 15, 16, 31 and 37 state a wrong amount before a flight write (treatment/15/s505, seq 27: "The new total price for the Economy class flights is $102"; true price $207).

But the error was the first blocker in only 1 of 180 runs: control/15/s506, seq 21 chose EWR–CLT–PHL "for $230". No reward A/B within 7 USD could detect a fix. I registered a pilot (capped at `preliminary`) with a declared diagnostic: wrong amounts before each write.

**Hypothesis and lever.** `tools.descriptions` on the two search tools only: prices are per passenger and per flight, a pair's legs add up, and how a change is priced. Size: 4 tasks × 8 seeds = 32 pairs, capped at 0.060 per run. This is unpowered, since 0.20 needs 109 pairs.

**Decision: `preliminary`** (the rule alone gives `reject`: treatment worse, `db_match` guardrail failed).

- 30 known pairs: 1 recovered, 7 regressed, 22 unchanged, 2 censored (1 per arm).
- Pass rate: control 20/31, treatment 13/31.
- Mean −0.200, interval −0.367 to −0.033.
- Cost per pair +0.0016 USD (passed); cost 1.87 USD.

**Post hoc reading.** The mechanism moved, but reward fell:

- Runs with a wrong amount fell from 9 to 4 of 32.
- Forbidden basic-economy changes on task 31 rose from 2/8 to 6/8. treatment/31/s701, seq 23: "This change will save you $87 per passenger".
- The cheapest itinerary on task 16 was chosen in 3/8 runs, against 7/8 in control.

**Next step.** Park it. A proper test needs an A/A on round 1's tasks with this error, and a contract without the change-pricing sentence.

## Spend

`c1-e2-search-price-contract` (campaign cycle1-e2, ceiling 7): 1.87 USD. `c1-e3-refunds-prompt` (cycle1-e3, ceiling 7): 3.11 USD. Total 4.99 USD; no unknown costs.
