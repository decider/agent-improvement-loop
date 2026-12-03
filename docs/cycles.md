# Two cycles on the airline desk

**Result.** Two full cycles ran on real models. On the same 24 tasks the desk's pass rate went from **43% to 56%** in cycle 1 and from **53% to 66%** in cycle 2. Cycle 2's control re-measured the cycle-1 desk on fresh seeds, which put it at 53% rather than 56%. Each step is a paired comparison of two arms on the same tasks and seeds:

| Cycle | Kept | Pass rate, all 24 tasks | Mean paired reward (95% interval) |
|---|---|---|---|
| 1 | 1 of 3 fixes | 62/143 → 79/140 | +0.122 (+0.036, +0.209) |
| 2 | 3 of 3 fixes | 76/143 → 95/144 | +0.126 (+0.042, +0.210) |
| Both | 4 of 6 | 43% → 66% | +0.248 (about +0.13, +0.37), the sum of the two |

The two cycles ran on separate seeds, so their variances add; the combined interval is the normal approximation of that sum, not a separate study. No study compared the original desk with the final one head to head. Cycles 1 and 2 cost 32.64 and 21.55 USD; the project so far cost 97.16 USD, plus 5 runs of unknown cost (at most 0.30 USD).

Desk agents `openai/gpt-4.1-mini`, customer `openai/gpt-4.1-2025-04-14` (pinned). Store `runs/round-2`, designs in `examples/airline_desk/cycle-1/` and `examples/airline_desk/cycle-2/`. Rules: `aa-gate-v2` for A/Bs, `no-harm-v1` for integration.

## Cycle 1

### The cycle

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

Cycle 1 cost 32.64 USD with no unknown costs, including the held-out check.

### Held-out check

- **Result.** No loss larger than 0.10 on unseen tasks; the gain is not proven there (the interval includes zero). Pass rate 44/99 → 49/96, with 15 pairs recovered and 9 regressed.
- **The mechanism replicates.** Tasks 2 and 27 are compensation requests that should get no certificate: 1/9 → 9/9 and 5/9 → 7/9.
- **Not explained.** Tasks 22 and 24, booking changes the Refunds agent never handles, fell from 2/9 to 0/9 each. Probably noise, but nobody has read those runs.
- **How.** Run from branch `frozen-c1`, whose desk files match the promoted revision. Each held-out task's first exposure is this study, so the verdict's evidence class is `heldout`. The confirmation is appended to the promotion record.

### What the loop caught

- **A fix that looked real was noise.** Round 2 measured experiment 1 at +0.140. On fresh seeds it was +0.052 with an interval including zero. It is not integrated.
- **A fix that moved its target made things worse.** Experiment 2 cut wrong amounts (9 → 4 of 32 runs), but forbidden basic-economy changes rose and reward fell. It was a pilot, so it could never be promoted.
- **A big win on two tasks was checked for harm on all 24.** Experiment 3's +0.67 on tasks 5 and 38 held up on the whole cohort, with 27 pairs recovered and 10 regressed.

### What went wrong on the way

- **The old A/A noise band double-counted noise.** It blocked round 2's +0.140 although the interval excluded zero. The A/A is now a calibration gate only (`aa-gate-v2`).
- **Integration as a second gain test was unaffordable.** A fix on 2 of 24 tasks adds about +0.05 across all 24, which needs about 1,200 pairs. The owner chose a no-harm check instead (`no-harm-v1`).
- **The provider account ran out of credits mid-study.** 46 pairs crashed in both arms before grading, all in tasks 37–48, so the first verdict was `preliminary`. After a top-up, `improveloop study rerun` reran exactly those pairs under a recorded reason; the new official verdict names the one it supersedes.

### Limits

- No task in the cohort expects an allowed certificate, so "allowed compensation is still paid" is untested.

### The new desk's errors

See `examples/airline_desk/cycle-1/census/README.md`: a census of both integration arms, the errors the fix removed, and the top 3 left for a next cycle.

## Cycle 2

**Result.** All three fixes promoted on their target tasks, and together they raised the pass rate on all 24 tasks from **76/143 (53%) to 95/144 (66%)**: +0.126, interval +0.042 to +0.210 (`c2-integration`, `promote`). Desk revision `bb6ee8e9` → `e6fbdfb0`. Cost 21.55 USD.

The hypotheses came from the cycle-1 census (`examples/airline_desk/cycle-2/hypotheses.md`). Its top error was the Booking agent cancelling reservations the policy does not let it cancel (37 of 61 failures).

| Step | Study | What happened | Decision | USD |
|---|---|---|---|---|
| A/A gate | `c2-aa-parent` | 24 tasks, two identical arms on the cycle-1 desk; 91 known pairs | `no_effect`, +0.011 (−0.088, +0.110): gate passes | 4.77 |
| x1 | `c2-x1-booking-cancel-gate` | The Booking agent gets a cancellation procedure: the tool always refunds in full, a flown trip cannot be cancelled, and one of four conditions must hold. Tasks 9, 37, 47 | `promote`, +0.485 (+0.338, +0.618); pass 8/68 → 42/69 | 3.16 |
| x2 | `c2-x2-shared-change-scope` | The shared prompt says what each change rule covers: the cabin applies to the whole reservation, basic economy can change cabin but not flights. Tasks 12, 17, 31 | `promote`, +0.392 (+0.255, +0.549); pass 11/55 → 31/53 | 3.70 |
| x3 | `c2-x3-created-at-contract` | The `get_reservation_details` description says what `created_at` is and where the 24-hour line falls, and to trust it over the customer's word. Tasks 1, 48 | `promote`, +0.529 (+0.412, +0.647); pass 19/68 → 55/68 | 2.64 |
| Integration | `c2-integration` | x1 + x2 + x3 on all 24 tasks, 6 fresh seeds: a no-harm check (margin 0.10) | `promote`, +0.126 (+0.042, +0.210); 30 pairs recovered, 12 regressed | 7.29 |
| Integrate | promotion record | `prompts/booking.md` and `prompts/shared.md` rewritten; `tool_descriptions/desk.yaml` now loads by default | kept | 0 |

**The target error fell.** Runs that cancel a reservation the task's reference solution does not cancel fell from 44/144 to 17/144 across all 24 tasks (`examples/airline_desk/cycle-2/forbidden_cancels.py`, free). Per task, in the integration: task 1 0/6 → 6/6, task 47 1/6 → 6/6, task 48 1/6 → 6/6, task 9 0/6 → 4/6, task 10 1/6 → 4/6.

### What the loop caught

- **A crash left half the A/A unknown.** The provider credits ran out again; 41 pairs crashed before any model reply. A setup rerun replaced them on the record, so the gate sized the A/Bs on 91 known pairs, not 52.
- **The power check refused all three A/Bs once.** Before the rerun it counted the crashed pairs as unknown, and the designs were too small for that share. No money was spent. After the rerun, power sizing still counted the replaced pairs as unknown; that was a bug, fixed with a test.
- **A resumed study waited 90 minutes** on 5 jobs whose workers had been stopped, because nothing called the queue's lost-worker check. Workers now call it. Those 5 runs stay unknown; they are not rerun or counted.

### What is not explained

- **Task 38 fell from 6/6 to 3/6** in the integration. In the failed runs the Refunds agent sends a 50 USD certificate for a delay with no change or cancellation, which its prompt forbids. Its prompt did not change; the new shared paragraph comes before it. It could be noise (3 runs) or an interaction; nobody has tested it.
- **Task 17 is still 0 of 19** in both arms of x2. x2's gain came from tasks 12 (3 → 15 of 19) and 31 (8 → 16 of 19).
- Tasks 16 (6 → 4) and 33 (2 → 0) also lost passes. Nobody has read those runs.

### Limits

- **No held-out check.** The 11 held-out tasks with no OpenAI-graded communication step were all exposed by `c1-heldout`, so there is no unseen task left to confirm cycle 2 on.
- **Every fix is in the agents' instructions.** The changes are 2 prompts and 1 tool description; τ²-bench's policy, tasks, tools and graders are protected and unchanged.
- The combined gain over both cycles is a sum of two paired estimates, not one head-to-head study of the original and final desks.
