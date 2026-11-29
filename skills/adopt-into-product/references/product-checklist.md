# Product checklist

Tick each before the first real study.

## Adapter

- [ ] `Product` implemented in an adapter; loop code imports nothing from the product.
- [ ] `revision()` changes whenever the code or prompts that run change.
- [ ] `run` never raises for ordinary failures; crash, refusal and limits map to stop reasons.
- [ ] Every agent listed with role and model; model `None` if unknown.
- [ ] Events numbered from 0 with no gaps; actors are agent ids, `user`, `environment` or `system`.
- [ ] Messages addressed to a specific agent set `data.to`.
- [ ] Start and end state snapshot every field a check reads.
- [ ] `evidence_complete` is honest; `missing_evidence` says what is missing.
- [ ] Usage numbers are counts or `None`; never zero for unknown.
- [ ] Product's own checks (if any) go in `product_checks`.
- [ ] Optional `Replayable` for code after the model.
- [ ] State too large to keep inline has a `ref` and a `state_change` diff event; graders read the event.
- [ ] A project module returns `Project(product, graders, source_dir, roles)`; every listed role has a route in each design.

## Levers file

- [ ] Loads with `load_levers` without error.
- [ ] Every editable prompt, context builder, tool description, format, post-processor and routing file belongs to a lever.
- [ ] Protected: graders, datasets, held-out cases, simulated users, mocks, budgets, safety gates, the levers file.
- [ ] Model pins set by the owner; no lever sets a pinned model.
- [ ] Owner approved the file.

## Scenarios and graders

- [ ] Scenarios come from real transcripts, with permission and personal data removed.
- [ ] Each has an id, a version, a split and tags.
- [ ] Dev and held-out split by family before outcomes were seen.
- [ ] Outcome checks deterministic where possible; invariants listed; diagnostics marked.
- [ ] Every model judge is outside the product agents' families and checked against hand labels.

## Runs

- [ ] Contract checks pass on scripted routes with no model calls.
- [ ] Baseline recorded at the sample floor, with spend, censored and unknown counts.
- [ ] A/A clean: `no_effect`, its interval includes zero.
- [ ] A free A/B, if wanted, has scripted participants that respond to the levers.
- [ ] Budget, deadline and promotion approver agreed with the person.
