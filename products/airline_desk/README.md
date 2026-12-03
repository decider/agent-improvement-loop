# Airline desk

A multi-agent airline support desk that runs as one tau2-bench agent in the airline domain. A triage agent routes each customer to one of five specialists; each specialist sees only its own airline tools. tau2-bench supplies the simulated customer, the stateful database, the policy and the grading.

The roles and handoff graph follow OpenAI's customer-service agents demo. See `NOTICE`.

## How it works

tau2-bench executes every tool call itself, so the desk is one `HalfDuplexAgent` (`airline_desk.desk.AirlineDesk`) that holds the multi-agent structure inside:

- `state.active` names the agent that holds the conversation. It starts at the roster's `entry` (triage).
- Each agent's system prompt is `prompts/shared.md` + its own prompt file + a generated team section (who it can hand off to) + tau2's airline policy.
- Each agent is offered only its tools from `handoffs.yaml`, plus one handoff tool `transfer_to_<agent>` per allowed target.
- When the model calls a handoff tool, the desk answers it internally, switches the active agent and calls the model again in the same turn. Handoff calls are never returned to tau2, so they never reach the environment.
- Rules the desk enforces: a handoff to an agent not in the caller's list is refused; an environment tool outside the active agent's subset is blocked; calls sent together with a handoff are dropped; after `agent.max_handoffs_per_turn` internal steps the active agent must answer without handoff tools, and one more internal step gives a fixed fallback reply.
- Cost and token usage of all model calls in a turn are summed onto the returned message. If any call's cost is unknown, the sum is unknown (`None`).

### Tool mapping

tau2's airline domain has 14 tools. The demo's tools are mapped to their nearest tau2 tools; the demo's seat map has no tau2 counterpart, so its seat agent becomes passenger and baggage services.

| Agent (demo role) | tau2 tools | Hands off to |
|---|---|---|
| `triage` (Triage) | get_user_details, get_reservation_details, transfer_to_human_agents | all five specialists |
| `flight_info` (Flight Information) | get_flight_status, search_direct_flight, search_onestop_flight, list_all_airports, get_reservation_details | booking, triage |
| `booking` (Booking and Cancellation) | get_user_details, get_reservation_details, search_direct_flight, search_onestop_flight, list_all_airports, book_reservation, update_reservation_flights, cancel_reservation, calculate | services, refunds, triage |
| `services` (Seat and Special Services) | get_user_details, get_reservation_details, update_reservation_passengers, update_reservation_baggages, calculate | refunds, triage |
| `refunds` (Refunds and Compensation) | get_user_details, get_reservation_details, get_flight_status, send_certificate, calculate | faq, triage |
| `faq` (FAQ) | list_all_airports, calculate (policy answers come from the policy in its prompt; the demo's FAQ lookup has no tau2 counterpart) | triage |

Every airline tool is assigned to at least one agent (`AirlineDesk.unassigned_tools` is empty). `transfer_to_human_agents` is a real tau2 tool and passes through to the environment like any other.

## How handoffs are recorded

Every assistant message the desk returns has `raw_data["airline_desk"]`, which tau2 saves with the trajectory:

- `agent`: the desk agent that wrote this message; `start_agent`: the agent active when the turn began.
- `handoffs`: list of `{from, to, reason, tool, tool_call_id}`. They happened, in order, before this message in the same turn.
- `refused_handoffs`, `blocked_tool_calls`, `dropped_tool_calls`: what the desk stopped, with the agent and arguments.
- `handoff_cap_reached`, `fallback`: whether the cap or the fallback reply was used.
- `calls`: one entry per model call in the turn: agent, model, transport (`litellm` or `scripted`), cost, usage.

Raw provider responses, when there are any, are under `raw_data["llm_raw"]`. tau2's fixed greeting has no desk data; treat it as written by the entry agent.

`airline_desk.trace` reads this back: `iter_events(messages)` yields events shaped like `improveloop.records.Event` without `seq` (`actor`, `kind`, `content`, `data`, `at`), with each handoff as its own `handoff` event (`actor` = from, `data` = `{from, to, tool}`) placed before the message it led to; refusals and blocked calls become `note` events. `handoff_path(messages)` and `summary(messages)` give the agent path and counts.

## Config keys (levers)

All levers are config keys, so a study changes config, not files. Config is a flat mapping of dotted keys; nested dicts are flattened.

| Key | Value | Default |
|---|---|---|
| `prompts.<agent>` | a file name in `prompts/` (`*.md`), or inline text | `<agent>.md` |
| `prompts.shared` | as above | `shared.md` |
| `handoffs` | a roster file in this folder (`*.yaml`), or an inline roster mapping | `handoffs.yaml` (`handoffs_hub.yaml` is a strict hub variant) |
| `tools.descriptions` | mapping of tool name to description, or to `{description, parameters: {arg: text}}`; or a file name in `tool_descriptions/` | `desk.yaml` (since cycle 2; a config that sets the key replaces it whole) |
| `agent.temperature` | number | the caller's `llm_args` |
| `agent.max_output_tokens` | positive integer, sent as `max_tokens` | none |
| `agent.max_handoffs_per_turn` | positive integer | 4 |

Unknown keys, missing files and bad values raise `ConfigError` before any model call. A value with a slash is never read as a file. `levers.yaml` lists these keys and protects tau2's policy, tasks, database and tools, both user simulators, the graders, the tests and itself. `ResolvedConfig.fingerprint()` hashes everything that shapes behaviour, for `Product.revision()`.

Ways to pass config: `create_airline_desk(..., config={...})` or `run_task(..., config={...})` in Python; `--agent-llm-args '{"desk_config": {...}}'` on the tau2 command line (the key is removed before the model call); or a JSON or YAML file named by `AIRLINE_DESK_CONFIG`. Later sources win: file, then `desk_config`, then `config`.

## As an improveloop Product

`airline_desk.product.DeskProduct` runs the desk on tau2's airline tasks behind the product boundary. It subclasses `tau2_baseline.Tau2Product`, so the pinned data, scenario ids, held-out split, routes, limits, state capture, grading and the judge-family refusal are the baseline's. What changes:

| Piece | Desk behaviour |
|---|---|
| Levers | this folder's `levers.yaml`; the run config's keys go to the desk (`prompts.*`, `handoffs`, `tools.descriptions`, `agent.*`). Bad values are refused before any model call |
| Routes | `agent` serves every desk agent: any LiteLLM model, or `scripted/desk`. `user` is the owner's pin (`openai/gpt-4.1-2025-04-14`) or `scripted/user` |
| `agents` | one entry per desk agent in the roster the run used, all with the agent route's model |
| Events | each desk handoff is a `handoff` event (actor = from, `data.to` = to) before the message it led to; messages and tool calls carry the desk agent that made them; refused or blocked calls are `note` events |
| Usage | the agent row sums every model call inside each turn, handoff calls included; one unknown value makes the total unknown. Scripted: zero |
| Revision | tau2 commit + hashes of this package, `prompts/`, rosters, `tool_descriptions/`, `levers.yaml` and the shared baseline code |

`airline_desk.project.project()` is the loop project: `DeskProduct`, the graders `product:reward` (primary) and `product:db_match`, and this folder as the source directory (the root `levers.yaml` paths are relative to). Use it as `improveloop study run DESIGN.yaml --project airline_desk.project`. Designs name the product revision, so the examples say `parent_revision: CURRENT` and `python -m airline_desk.designs TEMPLATE... --out DIR` fills it in.

## Scripted mode (free)

`scripted/desk` (or `llm="scripted"`) replaces the model with a deterministic rule-based responder (`airline_desk/scripted.py`). It ignores the policy and exists to test the plumbing and the seeded failure for free. A *flow* is one part of the request (cancel reservations, change flights, book a trip, rename a passenger, set checked bags). On its turn an agent runs the triggered flows it has the tools for; else, if its prompt has `## Routing` rules (triage), routes by them; else hands an unfinished part to a colleague it may reach who has the tools, or back to triage; else reports what is done. Because routing is read from the prompt, a prompt change changes scripted routing too. Booking amounts come from the environment's own search results. Cost is a known 0.

`airline_desk/scripted_user.py` is a free stand-in for tau2's user simulator. It says fixed lines from `airline_desk/data/scripted_users.yaml` for 12 tasks, answers "yes or no" questions with a fixed yes where the script says so, then sends tau2's stop token. The lines carry the ids and details the scripted desk needs; only the cancellation tasks say "cancel".

| Tasks | Work | Path with the default or fixed triage prompt |
|---|---|---|
| 19, 39, 42 | cancel one, three or two reservations | triage → booking |
| 29 | cancel a reservation and book a new trip | triage → booking |
| 8 | book a trip for two | triage → booking |
| 15, 16 | change flights | triage → booking |
| 21, 33 | change flights, then checked bags | triage → booking → services |
| 17 | change flights, passenger and bags | triage → booking → services |
| 12 | checked bags | triage → services |
| 40 | rename a passenger | triage → services |

## Run

Python 3.12, from `agent-improvement-loop/`:

```sh
make setup-tau2          # tau2 at the pinned commit, both products, the pinned data
make demo                # the whole loop on the scripted desk, free

# tasks 19 and 40, free (optionally pass a config as JSON)
.venv/bin/python -m airline_desk demo
.venv/bin/python -m airline_desk demo '{"prompts.triage": "triage_seeded_misroute.md"}'

# tau2's own CLI, with the desk registered first
.venv/bin/python -m airline_desk tau2 run --domain airline --agent airline_desk \
  --agent-llm scripted --user airline_desk_scripted_user --task-ids 19 40
```

`python -m airline_desk` uses the pinned data from `make setup-tau2` unless `TAU2_DATA_DIR` is set. tau2 has no plugin hook, so plain `tau2 run --agent airline_desk` only works after `airline_desk.register()` has run in the same process; `python -m airline_desk tau2 ...` does that. Do not pass `--workers` to tau2. A run with a real model and tau2's user simulator makes paid, networked calls; the paid acceptance designs are in `examples/airline_desk/paid/`.

Python entry points:

- `airline_desk.register()`: adds agent `airline_desk` and user `airline_desk_scripted_user` to tau2's registry (idempotent).
- `airline_desk.create_airline_desk(tools, domain_policy, llm=..., llm_args=..., config=...)`: the tau2 factory.
- `airline_desk.run_task(task_id, config=..., agent_llm="scripted", user="scripted" | "simulator", user_llm=..., seed=..., max_steps=..., evaluation="env")`: one task in process; returns tau2's `SimulationRun`.
- `AirlineDesk.describe()`: agents, tools, handoffs, prompt sources and the config fingerprint.

## Seeded failure for the acceptance test

The default desk is the realistic one. Three alternate triage prompts give the loop a known weak spot to find and fix, all selected by `prompts.triage`:

| Arm | Config | What it does | Scripted result (12 tasks) |
|---|---|---|---|
| Seeded failure | `{"prompts.triage": "triage_seeded_misroute.md"}` | Says refunds owns "everything about money going back", and routes cancel and refund requests to the Refunds and Compensation Agent, which has no `cancel_reservation`. Refunds hands back to triage, triage sends it back, until the handoff cap ends the turn without a cancellation. | 8/12: tasks 19, 29, 39, 42 fail |
| Real fix | `{"prompts.triage": "triage_seeded_fixed.md"}` | The seeded prompt plus one rule and one sentence: cancellations always go to Booking and Cancellation, even when the customer asks for a refund. | 12/12 |
| Placebo | `{"prompts.triage": "triage_seeded_placebo.md"}` | The seeded prompt with friendlier tone instructions; routing rules unchanged. | 8/12, the same four fail |

What a run review should find: on cancellation tasks, `handoff` events cycling triage → refunds → triage, `handoff_cap_reached` true, no `cancel_reservation` call, and the database check failing. With a real model the loop can also appear as the refunds agent telling the customer it cannot cancel. Non-cancellation tasks are unaffected, so the failure is specific.

### A seed that real models do not ignore

With a real model (gpt-4.1-mini) the triage-prompt seed above barely bites: the model routes cancellations to booking anyway. The paid acceptance test therefore uses a structural seed selected by `handoffs`:

| Arm | Config | What it does |
|---|---|---|
| Seeded failure | `{"handoffs": "handoffs_seeded_broken.yaml"}` | A roster edit dropped `update_reservation_flights` and `cancel_reservation`, so no agent can change or cancel a reservation |
| Real fix | `{"handoffs": "handoffs.yaml"}` | The normal roster |
| Placebo | `{"handoffs": "handoffs_seeded_placebo.yaml"}` | Reworded descriptions and sorted lists, the same two tools missing |

A third, weaker seed is kept for reference: `tools.descriptions: seeded_details_misleading.yaml` calls `get_reservation_details` deprecated; real models kept calling it. Results for all three: `docs/acceptance.md`.

## Tests

```sh
.venv/bin/python -m pytest products/airline_desk/tests     # or: make test-products
```

Unit tests use stub tools and need no tau2 data. End-to-end tests run the real airline environment and grader in scripted mode, with LiteLLM patched to fail if called; they skip without the pinned data. `tests/test_loop_demo.py` runs the three demo designs (about eight minutes).

## Dependencies

`tau2` (tau2-bench at commit 768f3d8, which brings `litellm`, `loguru`, `docstring-parser` and the rest), `tau2-baseline` (shared product code), `improveloop`, `pydantic` and `PyYAML`. Install editable (`make setup-tau2` does): the desk reads `prompts/` and the rosters from this folder.
