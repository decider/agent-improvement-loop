# Interfaces (version 1, frozen)

Three main interfaces separate the product from the loop. Lanes build against them. Changing one needs the lead's agreement and a version bump, plus regenerated schemas (`make schemas`).

## 1. Product boundary (`improveloop.boundary`)

A product implements `Product`:

| Member | Returns | Notes |
|---|---|---|
| `name` | str | Stable product name |
| `revision()` | str | Code revision or content hash of the product as it will run |
| `levers()` | `LeverManifest` | The product's levers file |
| `scenarios()` | list of `ScenarioRef` | `id`, `version`, `split` (`dev` or `heldout`), `tags` |
| `run(RunRequest)` | `RunRecord` | One scenario, one closed record. Never raises for ordinary failures |

`RunRequest` carries `run_id`, `scenario`, `seed`, `config` (lever values), `routes` (one `ModelRoute` per role: `api`, `local`, `cli` or `scripted`) and `limits` (`max_steps`, `max_cost_usd`, `timeout_s`).

Optional: `Replayable.replay(request, saved_outputs)` re-runs with recorded model outputs and makes no model calls.

Rules for `run`:

- A crash returns `stop_reason: error`. It is not raised to the loop.
- A refusal before any model call (bad config, missing key) returns `refused_before_start`. It counts as invalid setup, not behaviour.
- Hitting a limit returns `step_limit`, `cost_limit` or `time_limit`. The run is censored, not failed.

## 2. Run record (`improveloop.records`, `schemas/run_record.schema.json`)

One closed, immutable record per run. Graders never edit it; they append check results that cite `record_sha256()`.

| Field | Meaning |
|---|---|
| `run_id`, `product`, `scenario`, `seed` | Identity |
| `config`, `config_sha256` | Lever values used, and the hash of their canonical JSON (checked) |
| `agents` | Each agent's id, role and serving model (`None` if unknown) |
| `start_state`, `end_state` | Snapshots of every field a check reads: a sha256 always, the data inline or by `ref` |
| `events` | Ordered from 0 with no gaps. Each event has an actor (an agent id, `user`, `environment` or `system`) and a kind (`message`, `tool_call`, `tool_result`, `handoff`, `state_change`, `error` or `note`). A message to a specific agent sets `data.to` |
| `stop_reason` | A closed set. It fixes the outcome state: `known`, `censored`, `invalid_setup` or `unknown` |
| `evidence_complete`, `missing_evidence` | Whether the record has everything a check needs; if not, what is missing |
| `usage` | Per role and model: calls, tokens and cost, each a number or `None` (unknown, never zero) |
| `product_checks` | Checks the product's own environment ran, for example τ²-bench's database match: `pass`, `fail` or `inconclusive` |

## 3. Levers file (`improveloop.levers`, `schemas/levers.schema.json`)

A product ships `levers.yaml`:

- `levers`: each has an `id`, a `kind` (`instructions`, `context`, `tool_contract`, `format`, `post_processing`, `model_settings`, `cost`, `orchestration` or `other`), a description, and the `paths` (globs) and/or `config_keys` it changes.
- `protected`: globs the research agent must not edit. At least graders and datasets; usually also held-out cases, simulated users, mocks, budgets and the levers file itself.
- `model_pins`: role to model, set by the owner. No lever may set a pinned model.

`LeverManifest.check_change(paths)` lists protected paths touched and paths outside every lever. CI uses it to reject research changes while a study is open.

Example: `examples/levers.example.yaml`.

## Shared pieces (version 1, frozen)

- **Check results** (`improveloop.checks.CheckResult`): what graders append about a run. Each cites `record_sha256` and `evaluator_version`, has a kind (`outcome`, `invariant` or `diagnostic`) and a result (`pass`, `fail` or `inconclusive`), and may carry a verbatim `quote` and `event_seqs`. A model judge also records `judge_model`.
- **Store layout** (`improveloop.store.Store`): `runs/<run_id>/record.json` (write once), `runs/<run_id>/checks.jsonl` (append only), `studies/<study_id>/design.json` (write once), `studies/<study_id>/index.jsonl` (append only, one `IndexEntry` per run: study, arm, scenario, seed, replicate, kind) and `findings.jsonl` (append only).
- **Model families** (`improveloop.families`): `family_of(model)` and `same_family(a, b)`. An unknown model has family `None`; the judge guard refuses it.
