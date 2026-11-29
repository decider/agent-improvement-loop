# tau2_retail

τ²-bench's own text agent (`LLMAgent`) on the **retail** domain, as an improveloop `Product`. It reuses `tau2_baseline` (the airline wrapper) for routes, limits, scripted participants, state capture and tau2's grading, and replaces what that package fixes to airline.

- tau2-bench pinned to commit `768f3d8f…` (same as `tau2_baseline`); retail data pinned by sha256 in `tau2_retail/data.py`.
- 114 scenarios `tau2-retail/<task id>`, version 1. Split: tau2's own `train` is dev (74), `test` is held out (40). Each scenario has a `family:` tag, the write tools its reference actions use.
- Levers: the prompt template `tau2_retail/prompts/agent_system.md` (byte-identical to tau2's prompt) and agent sampling settings. Protected: data pins, the adapter, graders, designs, tests, the levers file. The user model is pinned.
- Graders (`tau2_retail/project.py`): `product:reward` (primary), `product:db_match`, and the invariant `catalogue_unchanged` (no product record may change).

## Set up

From `agent-improvement-loop/`, after `make setup-tau2`:

```sh
uv pip install --python .venv --no-deps -e products/tau2_retail
.venv/bin/python -m tau2_retail.data fetch     # about 3.4 MB of retail data, hash-checked
```

## Free A/A study (scripted, no key, about one minute)

```sh
.venv/bin/improveloop study run products/tau2_retail/studies/1-aa-scripted.yaml --project tau2_retail.project --root runs/retail --workers 1
.venv/bin/improveloop review --study retail-aa-scripted --root runs/retail --out runs/retail/review
```

`study run` fills `parent_revision: CURRENT` and each scenario's split and tags from the product.
`python -m tau2_retail.designs TEMPLATE --out DIR` writes the filled design if you want to keep it.

Expected: `Decision: no_effect (interval includes zero)`, 12/12 pairs unchanged. The scripted `oracle` agent replays each task's reference actions, so every run passes; the A/A proves setup and grading are deterministic, not that an agent is good. Scripted agents ignore the prompt lever, so a free A/B cannot show an effect.

## Test

```sh
.venv/bin/python -m pytest products/tau2_retail/tests
```

`DOC_GAPS.md` records where the loop's documentation was not enough to adopt this product.
