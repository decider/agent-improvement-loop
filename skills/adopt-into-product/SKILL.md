---
name: adopt-into-product
description: "Wrap a new product for the loop: implement the Product interface, write the levers file and protected paths, capture scenarios from real transcripts, baseline, A/A."
---

# Adopt into a product

**Result:** a product the loop can run and improve. It has a `Product`
implementation, a validated levers file with protected paths, first scenarios
taken from real transcripts and split into dev and held-out, graders, a
recorded baseline, a clean A/A check and a first study designed.

Do this once per product, before [improve-loop](../improve-loop/SKILL.md).
Checklist: [product checklist](references/product-checklist.md). Contract for
the project module, installing, testing and large state:
[projects](../../docs/projects.md). Worked example of a second domain:
`products/tau2_retail/`.

## 1. Implement the Product interface

Implement `improveloop.boundary.Product` in an adapter beside the product, not
inside loop code. The loop never imports product internals.

- `name` and `revision()`: a stable name, and the code revision or content hash
  of the product as it will run.
- `levers()`: the loaded levers file (step 2).
- `scenarios()`: `ScenarioRef`s with id, version, split and tags.
- `run(RunRequest) -> RunRecord`: one scenario, one closed record. It never
  raises for ordinary failures:
  - a crash returns `stop_reason: error`;
  - a refusal before any model call (bad config, missing key) returns
    `refused_before_start`;
  - a limit returns `step_limit`, `cost_limit` or `time_limit`.
- The record lists every agent with its role and serving model (`None` if
  unknown), numbers events from 0, snapshots every state field a check reads,
  and reports usage with `None` for anything not observed. Never write zero for
  unknown.
- State too large to keep inline: keep a `ref` plus one `state_change` event
  with the diff, and grade over that event ([projects](../../docs/projects.md)).
- Install the package beside the loop:
  `uv pip install --python .venv --no-deps -e products/<your_product>`.
- Optional: `Replayable.replay(request, saved_outputs)` reruns saved model
  outputs through the product's own code with no model calls. It makes tests of
  code after the model nearly free.

## 2. Write the levers file

Write `levers.yaml` (see `examples/levers.example.yaml`) and load it with
`improveloop.levers.load_levers`:

- `levers`: each with an id, a kind, a description, and the paths or config
  keys it changes.
- `protected`: at least graders and datasets; also held-out cases, simulated
  users, mocks, budgets, safety gates and the levers file itself.
- `model_pins`: role to model, set by the owner. No lever may change a pin.

The product owner approves this file. After that it is protected: the research
agent never edits it or any protected path.

## 3. Capture first scenarios from real transcripts

Turn real conversations or tasks into scenarios, with permission and with
personal data removed. Include ordinary successes, known failures and edge
cases. Split dev and held-out by scenario family, before anyone looks at
outcomes, and never move a case from held-out to dev without recording it.
Detail: [scenarios from transcripts](references/scenarios-from-transcripts.md).

## 4. Write graders

- Outcome checks first, deterministic where possible (compare `end_state` with
  the expected state).
- Invariants: things that must never happen (wrong data changed, policy broken).
- Diagnostics: informative only; never decide promotion.
- Model judges only where no deterministic check works. A judge's family must
  differ from every product agent's family; check each judge against hand labels.

Build graders from `improveloop.grading` (`product_check_graders`,
`OutcomeGrader`, `InvariantGrader`). Their result names are what designs cite,
for example `product:reward`. Graders are protected once agreed.

Expose the product and graders as a project module for `study run --project`:
`project()` returning `improveloop.loop.Project(product, graders, source_dir,
roles)`. `roles` lists the roles every design must route; by default every
pinned role, each on its pinned model. A scripted user for a pinned role needs
`roles` without that role, and the product must check that route itself. Every
listed role still needs a route. Detail: [projects](../../docs/projects.md).

## 5. Test the adapter with no model calls

Use the product's own scripted participants (scripted routes make no model
call) to check: every record validates; `config_sha256` matches; a tiny step
limit gives `step_limit`; a missing key gives `refused_before_start`; a forced
crash gives `error`; usage is `None` when not reported. Put the tests in
`products/<your_product>/tests/`, modelled on `products/tau2_baseline/tests/`
(its `conftest.py` skips without data and fails on any model call) and
`products/airline_desk/tests/`. `make test-products` runs them.

## 6. Baseline and A/A

- Baseline: run current main on the dev cohort through the queue, at the sample
  floor ([design-study](../design-study/SKILL.md)). Record spend, censored and
  unknown counts.
- A/A: two control arms on matched starts. There is no tolerance field: the
  A/A fails when its paired interval excludes zero, and a clean A/A gives the
  per-pair spread that sizes A/Bs. A failure means grading or setup is not
  deterministic. Fix it before any real study.
- A free A/B needs scripted participants that respond to the levers, as the
  airline desk's scripted mode does. Scripted agents that ignore config give
  identical arms, so they can only run an A/A.

## 7. First round

Review the baseline ([review-runs](../review-runs/SKILL.md)), take a census
([failure-census](../failure-census/SKILL.md)), write one hypothesis and design
the first study. Ask the person for the budget, the deadline and who approves
promotion; record any written delegation.
