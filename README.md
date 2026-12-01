# agent-improvement-loop

A loop that improves an agent or multi-agent system: run it, find its failure modes, test fixes in matched comparisons, and keep only the changes that hold up.

**Status:** the three interfaces below are frozen at version 1. The engine, the skills and two example products (an airline desk and a τ²-bench retail wrapper) run end to end.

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
