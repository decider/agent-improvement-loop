# Projects: plugging a product into `study run`

`improveloop study run DESIGN.yaml --project MODULE` runs a study on a **project**: a product plus
the graders that judge it. This page is the contract for that module, how to install a product
package, how to test it, and how to handle state too large to keep in a record.
Worked examples: `products/airline_desk/airline_desk/project.py` and
`products/tau2_retail/tau2_retail/project.py`.

## What `--project` loads

`improveloop.loop.load_project(spec)` accepts three forms:

| `--project` value | The module must export |
|---|---|
| `pkg.project:make` | `make()`, a callable returning an `improveloop.loop.Project` |
| `pkg.project` | `project()`, returning a `Project` (preferred) |
| `pkg.project` without `project()` | `product()` returning a `Product` and `graders()` returning graders. `source_dir` becomes the module's folder and `roles` stays `None`. |

The module must be importable: install the product package (below), or pass
`--project-path DIR` to put `DIR` on `sys.path` first.

## `Project` fields

| Field | Meaning |
|---|---|
| `product` | The `improveloop.boundary.Product` the loop runs. |
| `graders` | A tuple of graders. Their result names are what a design's `primary.check` and guardrails name, for example `product:reward` from `product_check_graders(["reward"])`. |
| `source_dir` | The folder the levers file's paths are relative to. The queue records a hash of this folder's files with each job, and `--changed-from` lists changes inside it only. |
| `roles` | The roles every run must route. `None` (default) means every role in the levers file's `model_pins`. |

### Why `roles` matters

Before any spend, each role in `roles` must have exactly one route in the design, and a pinned role's
route must use its pinned model. With the default (`None`), every pinned role needs a route that
matches its pin. So a design with a **scripted user** for a role pinned to a real model fails
validation, because `scripted/user` is not the pin.

If the product checks that role's route itself (for example, it accepts either the pinned model or
`scripted/user`, and refuses anything else with `refused_before_start`), set `roles` to the roles the
loop should check, such as `roles=("agent",)`. Every role you list still needs a route in every
design, scripted or not. `roles=()` checks no role; use it only for a product with no routed models.

## Install a product package

A product lives in its own package beside the loop, with a `pyproject.toml`. Install it into the
loop's environment without pulling its dependencies again:

```sh
uv pip install --python .venv --no-deps -e products/<your_product>
```

If it also needs data, fetch it with the product's own command (the tau2 products use
`python -m <package>.data fetch`, which downloads pinned files and checks their sha256).
`make setup-tau2` does both for the products in this repository.

## Test a product

Put tests in `products/<your_product>/tests/`. `make test-products` runs every such folder, one
pytest run each. Tests that need large data should skip when it is missing, as the tau2 products'
`conftest.py` files do with a `needs_tau2` mark. No test should call a model: use scripted routes,
and a fixture that fails the test if a provider is reached.

Models to copy:

- `products/tau2_baseline/tests/`: `conftest.py` (data check, `no_model_calls`, `no_keys`), record
  contract checks, stop reasons, refusals before start.
- `products/airline_desk/tests/`: the same for a multi-agent product, plus the whole demo through
  `improveloop study run` (`test_loop_demo.py`).
- `tests/toy_project.py`: the smallest possible project, for loop code only.

## A free A/B needs participants that respond to the levers

Arms differ only by the design's config `delta`. A scripted agent that ignores config gives the same
run in both arms, so a scripted A/B can only return `no_effect`. Scripted agents of that kind can only
run an A/A (which is still worth doing: it proves setup and grading are deterministic).

To try a change for free, build scripted participants whose behaviour depends on the levers, as the
airline desk's scripted mode does: its scripted agents route by the `## Routing` section of the
prompt they are given, so the weak and fixed triage prompts route differently
(`products/airline_desk/airline_desk/scripted.py`).
Otherwise an A/B needs real model routes, a budget and an approver.

## Large state: keep a `ref` and a diff event

A `StateSnapshot` always carries `sha256`, the hash of the full state, and either the data inline or a
`ref` saying where the full state lives. A snapshot kept only by `ref` is not rehashed when stored,
and graders cannot read its data.

When state is too large to keep inline:

1. Keep `start_state` and `end_state` with `data: null`, the `sha256` and a `ref` (for example the
   pinned data file plus the scenario's initial changes).
2. Add one `state_change` event, actor `environment`, whose `data.changes` lists every changed
   record (`op`, `path`, `before`, `after`), with the start and end hashes.
3. Write outcome and invariant graders over that event, not over `end_state.data`. `OutcomeGrader`
   reads snapshot data, so it cannot judge a ref-only state; write a small grader of kind `outcome`
   that reads the event instead. The loop still applies the evidence gate to it.

Examples: `tau2_baseline` keeps the database inline below 256 kB and always adds the `state_change`
event (`products/tau2_baseline/tau2_baseline/product.py`). The retail database is larger, so
`products/tau2_retail/tau2_retail/project.py` writes its invariant `catalogue_unchanged` over that
event.

## A product built on another product

If your product subclasses another package (as `tau2_retail` builds on `tau2_baseline`), the levers
check sees only your `source_dir`. Make `revision()` hash the base package's files too, so a change
there changes the revision and stale designs are refused.
