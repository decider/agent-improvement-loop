# tau2_baseline

τ²-bench's own text agent (`LLMAgent`) on the airline domain, as an improveloop `Product`. It is the baseline the loop improves on.

- tau2-bench is pinned to commit `768f3d8fe8528b4f32a5096f9ed008ae50f48ead` (v2.0.0, MIT).
- Runs go through tau2's own builder, orchestrator and graders. Only the agent's prompt template and sampling settings are levers (`levers.yaml`).
- Each run returns one closed `RunRecord`: events from the message list, start and end database hashes with a record-level diff, the stop reason, tau2's checks and usage with unknowns kept unknown.

## Set up

```sh
cd agent-improvement-loop
make setup
uv pip install --python .venv "tau2 @ git+https://github.com/sierra-research/tau2-bench@768f3d8fe8528b4f32a5096f9ed008ae50f48ead"
uv pip install --python .venv --no-deps -e products/tau2_baseline
.venv/bin/python -m tau2_baseline.data fetch    # about 7 MB of pinned task data, hash-checked
```

A pip install of tau2 has no `data/` folder. `tau2_baseline.data` downloads the six files an airline text run reads from the pinned commit, checks their sha256, and sets `TAU2_DATA_DIR` before tau2 is imported. The default folder is `~/.cache/improveloop/tau2-768f3d8fe852/data`. Set `TAU2_DATA_DIR` to use another.

## Run for free

```sh
.venv/bin/python -m tau2_baseline.demo --store runs/demo
```

Scripted participants make no model call and need no key. The `oracle` agent replays each task's reference actions, so it should pass; the `noop` agent apologises and should fail tasks that change the database.

## Run with models (costs money)

```sh
export ANTHROPIC_API_KEY=...   # the agent
export OPENAI_API_KEY=...      # the user simulator and the communicate judge
.venv/bin/python -m tau2_baseline.baseline --agent-model anthropic/claude-haiku-5-5 \
    --tasks 1,3,5,8,11 --max-cost 0.50 --store runs/tau2-baseline
```

The user simulator uses the owner's pinned model, `openai/gpt-4.1-2025-04-14`. Tasks with facts to communicate are graded by tau2's pinned semantic judge (`gpt-5.5`), which also needs the OpenAI key. A run with a missing key is refused before any model call. So is a run whose agent is from the same model family as that judge (or an unknown family): a judge never grades its own family, so pick an agent from another family, as above.

## Routes

| Role | Transport | Model string |
|---|---|---|
| `agent` | `api` | any LiteLLM model, such as `anthropic/<model>` or `openai/<model>` |
| `agent` | `local` | a LiteLLM local model, such as `ollama/<model>`, with `options.api_base` |
| `agent` | `scripted` | `scripted/oracle` or `scripted/noop` |
| `user` | `api` | the pinned model only |
| `user` | `scripted` | `scripted/user` |

`cli` is not supported. Route `options` pass through to LiteLLM.

## Mapping

| tau2 | RunRecord |
|---|---|
| `user_stop`, `agent_stop`, `too_many_errors`, `agent_error` | `completed` (the agent's own outcome) |
| `max_steps`, `timeout` | `step_limit`, `time_limit` |
| spend over `limits.max_cost_usd`, or unknown spend under a limit | `cost_limit` (tau2 has no spend limit; this product adds one) |
| `user_error`, `infrastructure_error`, `context_window_exceeded`, `unexpected_error`, a crash | `error` |
| reward, `db_check`, action, communicate, environment and NL checks | `product_checks`; `inconclusive` when the run did not complete |
| message `cost` and `usage` | `usage`; a missing value, or a 0.0 cost for a call that used tokens (LiteLLM's answer for an unpriced model), is `None` |

## Wrapping another tau2 domain

This package is fixed to airline: `DOMAIN`, `SCENARIO_PREFIX`, the template path and the pinned data
files are module constants, not hooks. To wrap another domain, write a separate product that
subclasses `Tau2Product`. `products/tau2_retail/` is the worked example. It had to override or add:

- **Data pins** (`tau2_retail/data.py`): its own list of pinned files with sha256, reusing this
  package's download and check helpers. Retail also reads `multilingual/en/retail_tasks_en.json`;
  read the domain's entry in tau2's `pack.yaml` to find every file it needs.
- **`scenarios()`**: its own ids (`tau2-retail/<task id>`), splits and tags.
- **`_setup`**: about 40 lines copied, to read the domain's tasks and refuse scenarios of other domains.
- **`_build_orchestrator`**: sets `config.domain` to the new domain.
- **`_prepare_agent`**: reads its own prompt template path.
- **The snapshot `ref`**: rewritten after `run`, because this package names `airline/db.json`.
- **`revision()`**: hashes this package's files too, since its code also runs; the levers check sees
  only the new product's `source_dir`.
- **Its own levers file, project module and tests.**

A `domain` attribute on `Tau2Product` would remove most of this; it is deferred.

## Test

```sh
.venv/bin/python -m pytest products/tau2_baseline/tests
```

Tests that need tau2 or the pinned data skip without them. No test calls a model; the one LLM-route test swaps the provider for an in-process fake.
