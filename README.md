# agent-improvement-loop

A loop that improves an agent or multi-agent system: run it, find its failure modes, test fixes in matched comparisons, and keep only the changes that hold up.

**Status:** the three interfaces below are frozen at version 1. The engine, the skills and two example products (an airline desk and a τ²-bench retail wrapper) run end to end.

## Result: two cycles on a multi-agent airline desk

On a support desk of six agents (triage plus five specialists) running τ²-bench airline tasks on real models, two cycles of the loop raised the pass rate on 24 tasks from **43% to 66%**. Each cycle kept only the fixes that held up in a paired comparison on all 24 tasks:

| Cycle | Pass rate, all 24 tasks | Mean paired reward (95% interval) | Fixes kept |
|---|---|---|---|
| 1 | 43% → 56% | +0.122 (+0.036, +0.209) | 1 of 3 |
| 2 | 53% → 66% | +0.126 (+0.042, +0.210) | 3 of 3 |

Cycle 2's control re-measured the cycle-1 desk on fresh seeds at 53%. Added up, the two cycles gain about +0.25 reward (interval about +0.13 to +0.37). December 2026; desk agents on `gpt-4.1-mini`, the simulated customer on `gpt-4.1`; 54.19 USD for both cycles.

| Fix tested | Evidence | Decision |
|---|---|---|
| Refunds agent gets the policy's full compensation conditions | +0.672 on its 2 target tasks; +0.122 on all 24 | kept (cycle 1) |
| Write tools state the rules they do not check | +0.140 in an earlier round; +0.052 on fresh seeds, interval includes zero | dropped: the earlier gain was noise |
| Search tools state how prices add up | wrong prices fell, but reward fell by 0.200 | dropped: harmful |
| Booking agent gets a cancellation procedure | +0.485 on its 3 target tasks | kept (cycle 2) |
| Shared prompt says what each change rule covers | +0.392 on its 3 target tasks | kept (cycle 2) |
| Reservation tool says how to read the 24-hour test | +0.529 on its 2 target tasks | kept (cycle 2) |

Cycle 2's three fixes together: +0.126 on all 24 tasks, and runs that cancel a reservation the policy forbids fell from 44 to 17 of 144. Every change is to the desk's own prompts and tool descriptions; τ²-bench's policy, tasks, tools and graders are unchanged.

**Held-out check (cycle 1).** On 11 tasks the loop had never run, the cycle-1 fix did no measurable harm: +0.062, interval −0.042 to +0.156, which rules out a loss larger than 0.10. The gain itself is not proven there, since the interval includes zero. On held-out task 2, a compensation request, the pass rate went from 1/9 to 9/9. Cycle 2 has no held-out check: every usable held-out task was exposed in cycle 1.

Every number comes from a pre-registered, power-checked comparison of two arms on the same tasks and seeds. Write-up, with what is not explained: `docs/cycles.md`. Results page: `docs/results-page/index.html`.

## Try it

```sh
make setup-tau2 && make demo   # free: no API key, no model call; about eight minutes
```

The demo runs the whole loop on the example airline desk with a scripted desk and scripted customers on 12 τ²-bench airline tasks, 2 seeds each. The desk starts with a seeded weak triage prompt that sends cancellations to an agent that cannot cancel. Three pre-registered studies run through the budgeted queue, are graded by τ²-bench's own checks and decided:

| Study | Change | Decision |
|---|---|---|
| A/A | none | `no_effect` (24/24 pairs unchanged; the calibration gate the A/Bs need) |
| A/B | weak prompt → real fix | `promote` (the 4 cancellation tasks recovered on both seeds, none regressed) |
| A/B | weak prompt → placebo (friendlier tone, same routing) | `no_effect` |

It prints each verdict and per-arm summary, and writes a review packet to `runs/demo/review/`. The A/Bs pass the power check because their `min_effect: 0.3`, just below the fix's +0.33, needs 21 known pairs of the 24. The scripted arms are deterministic, so the second seed repeats the first: this demonstrates the mechanics, not evidence.

**With real models** (paid, 29 November 2026): on the desk with a seeded roster bug, the A/A gave `no_effect`, the real fix gave `promote` (+0.19 mean paired difference, interval +0.06 to +0.32, 10 recovered and 1 regressed over 48 pairs) and the placebo gave `no_effect`. About 4.5 USD per 96-run study. Results, what went wrong on the way and the designs: `docs/acceptance.md` and `examples/airline_desk/README.md`.

## Every comparison is power-checked

An A/B or integration study declares `min_effect`, the smallest gain worth having. It promotes when the paired interval's lower bound is above zero, the mean is at least `min_effect` and every guardrail passes. The matching A/A is a calibration gate: it must exist, and one whose interval excludes zero blocks its scope, but it sets no band on the A/B mean. Before any spend, `improveloop study run` reads that A/A, computes the known pairs needed for the lower bound to clear zero at a true gain of `min_effect` (alpha 0.05 two-sided, power 0.80) and refuses a study too small, giving the pairs and cost it needs. No flag turns this off; a `pilot` may be underpowered but never decides. `improveloop power` and `improveloop calibrate` size and check studies for free. Details: `docs/study-design.md` (Power).

Integration is a no-harm check (since 1 December 2026): the A/B proves the gain on its target cases, and an integration bundles promoted A/Bs and runs them on the whole original cohort. It promotes when the interval's lower bound is above `-harm_margin`, the largest loss accepted. Details: `docs/study-design.md` (Integration).

## Running the loop in cycles

One cycle:

1. **Baseline.** Run the product on a fixed cohort of scenarios as an A/A study: two identical arms. It is the calibration gate the later studies need, and its records are what you study.
2. **Census.** Give every failed run one first blocker, backed by a quote from the record. Rank the clusters.
3. **Hypotheses.** Take the top few clusters. For each, write the smallest change on one lever that should fix it, and the result that would prove it wrong.
4. **Experiments, in parallel.** Each hypothesis becomes its own pre-registered A/B on the cases it targets, sized by the power check, in its own budget campaign so studies cannot take each other's jobs.
5. **Integrate.** Bundle only the promoted changes in one integration study on the whole cohort, a no-harm check. If it passes, write them into the product. Log the losers with their numbers, so nobody retries them blind.
6. **Rerun.** The product has changed, so the next cycle starts from a fresh census. The integration's treatment arm already is that rerun; the next cycle's A/Bs need an A/A on the new revision.

Run the experiments of one cycle at the same time, and cycles one after another. `docs/cycles.md` shows two full cycles on the airline desk with the real numbers: six fixes tested, two dropped, four integrated, and the pass rate up from 43% to 66% on all 24 tasks.

## Speeding up iteration with checkpoints

Not built in this repository; this is how to add it.

A failure often happens late in a run. Replaying the whole run to test a fix spends most of the budget on turns that are not in question, and every earlier turn adds noise. A checkpoint lets both arms start just before the failure.

**How it works.** The census already finds the event where each failed run first goes wrong. Save the run's state at the last settled point before that event. Run both arms of each pair from that same checkpoint: control continues with the current product, treatment with the change. Forks are short, and both arms share everything before the checkpoint, so most of the noise goes away. You need fewer pairs and pay less per pair.

**What is product-specific.** Saving and restoring state. A conversation agent can replay the transcript up to the checkpoint and rebuild tool state by replaying the recorded tool calls. A simulation can snapshot its state. A coding agent can snapshot its file system. The product implements this, behind the boundary.

**What keeps forks honest** (these rules belong in the loop, whatever the product):

- Take checkpoints only at settled points: no action half-finished, all evidence written.
- Bind each checkpoint to its source run, product revision and event. Refuse to resume it on a changed product unless the change is declared compatible.
- Start both arms of a pair from the same checkpoint.
- Count only what happens after the checkpoint. A fork must not inherit its source run's outcome.
- Record how often full runs reach the checkpointed state, so a fix for a rare moment is not oversold.
- **Confirm at full length before promoting.** A fix that wins from the checkpoint can still lose over a whole run, because earlier turns change what the agent sees. Forks find and screen fixes cheaply; a full-length study decides.

**When it pays off.** Most for long, expensive runs: multi-agent simulations, long tool-use sessions, anything where failures appear minutes or hours in. For short conversations, such as the airline desk's one-minute runs, forks save little money but still help reproduce one exact failure many times.

## How it fits together

- **Your product** (the agent system) stays separate. It plugs in through one small interface, the product boundary.
- **The loop** runs scenarios through that boundary, reads the run records, finds failure modes, and compares a control and a treatment from the same starting states.
- **Skills** tell a coding agent how to run each step of the loop.
- **The example** is an airline support desk with several agents, built on τ²-bench and OpenAI's customer-service agents demo.

## The three interfaces

| Interface | File | What it is |
|---|---|---|
| Product boundary | `src/improveloop/boundary.py` | `Product.run(RunRequest) -> RunRecord`, plus the levers file and scenario list |
| Run record | `src/improveloop/records.py`, `schemas/run_record.schema.json` | One closed record per run: start and end state, ordered events, agents, stop reason, usage with unknowns kept unknown |
| Levers file | `src/improveloop/levers.py`, `schemas/levers.schema.json` | What the loop may change in the product, and what it must not touch |

Details: `docs/interfaces.md`.

## Add your own product

Follow the `adopt-into-product` skill. The references it uses:

- `docs/projects.md`: the `--project` module contract (`Project(product, graders, source_dir, roles)`), installing a product package, product tests and state too large to keep inline.
- `docs/study-design.md`: every field of the study design YAML, with a minimal example. `improveloop study run` fills `parent_revision: CURRENT` from the product.
- `products/tau2_retail/`: a second τ²-bench domain wrapped from the docs, with its free A/A.

A free A/B needs scripted participants that respond to the levers, as the airline desk's scripted mode does. Scripted agents that ignore config give identical arms, so they can only run an A/A.

## Develop

```sh
make setup   # Python 3.12 virtual environment with uv
make test
```

## What the loop guarantees

`docs/guarantees.md` lists 44 guarantees (unknown is never zero, a judge never grades its own model family, A/A before A/B, power checks, pre-registration, held-out tracking and so on), each with the code and the test that enforce it, or the skill that covers it when only a person can.

## Credits

- The example product runs on [τ²-bench](https://github.com/sierra-research/tau2-bench) (Sierra, MIT) and adapts the agent roster and prompts of [OpenAI's customer-service agents demo](https://github.com/openai/openai-cs-agents-demo) (MIT); see `products/airline_desk/NOTICE`.
- The evidence rules draw on established practice: pre-registration, A/A tests and guardrail metrics from online experimentation; error analysis with one first blocker per failure from evals practice; interval reporting for model evaluations; and held-out sets with exposure tracking from reusable-holdout work.

Licence: MIT.
