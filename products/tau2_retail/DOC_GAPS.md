# Documentation gaps found while adopting tau2 retail

**Result:** a scripted A/A on 12 retail tasks ran end to end with `improveloop study run`:
`Decision: no_effect (interval includes zero)`, 12/12 pairs unchanged, $0 known cost, 0 unknown.
About 8 minutes from a fresh checkout to the first verdict, and about 15 minutes in total with tests and these notes.
Docs followed: `README.md`, `AGENTS.md`, `docs/interfaces.md`, `docs/guarantees.md`, `docs/levers-ci.md`,
`skills/adopt-into-product` and the study skills it links to. Each gap below says where it is, what was missing,
and what I did instead. Most important first.

1. **The study design YAML has no reference** (`skills/design-study/SKILL.md`, `references/design-template.md`).
   The template's fields (question, cohort, A/A tolerance, approver, ...) do not match `StudyDesign`. It does not say
   that `cost_per_pair` is a required guardrail, that `parent_scenarios` is required, that `kind` is `aa|ab|integration`,
   or that `primary.check` is a grader name such as `product:reward`.
   *Instead:* read `src/improveloop/study/design.py` and copied `examples/airline_desk/1-aa-weak.yaml`.
   *Status:* **Fixed:** `docs/study-design.md` documents every field, the required ones, `primary.check`, the three kinds and a minimal example (`tests/test_study_design_doc.py` validates it). The design-study template now matches `StudyDesign` and links the reference.
2. **`parent_revision` must equal `product.revision()` exactly, and no generic tool fills it in.** The only filler,
   `airline_desk.designs`, belongs to another product. A hand-written design also gets the default split `dev` for every
   scenario, because `ScenarioRef.split` defaults to `dev` and validation checks only the id and version. A held-out case
   would then be run and logged as dev, with no warning.
   *Instead:* wrote `tau2_retail/designs.py`, a copy of the airline filler. Suggest an `improveloop design fill` command.
   *Status:* **Fixed:** `improveloop.loop.fill_design` and `load_design_file(path, product)` fill `CURRENT` and each listed scenario's split and tags; `run_study` fills `CURRENT` too, so `improveloop study run` takes templates directly. A split that differs from the product's is refused before any run (`tests/test_loop.py`). `airline_desk.designs` and `tau2_retail.designs` now call the engine.
3. **The `--project` contract is not documented.** The skills say "Graders live in `improveloop.grading` conventions" and
   `study run --project MODULE`, but never describe `improveloop.loop.Project(product, graders, source_dir, roles)`.
   `roles` matters most: by default every pinned role (here `user`) must have a route that matches its pin, so a
   scripted user fails validation unless `roles=("agent",)`.
   *Instead:* read `src/improveloop/loop.py`, `grading/run.py::validate` and `airline_desk/project.py`.
   *Status:* **Fixed:** `docs/projects.md` (module exports, `Project` fields, why `roles` matters) and step 4 of the adopt skill.
4. **Nothing says how to get data for another tau2 domain.** `make setup-tau2` and `tau2_baseline.data` pin only airline
   files, and that module is protected. Retail also needs `multilingual/en/retail_tasks_en.json`, which airline does not.
   I found this only from an `error` record (`FileNotFoundError`), then by reading tau2's `pack.yaml`.
   *Instead:* wrote `tau2_retail/data.py` with its own pins, reusing the base helpers. I downloaded the files once to
   compute their sha256.
   *Status:* **Deferred** (no `tau2_baseline` refactor in this round): the "Wrapping another tau2 domain" section of `products/tau2_baseline/README.md` says how to find a domain's files and points here.
5. **`tau2_baseline` is fixed to airline, and its hooks cannot change the domain.** Its docstring says subclasses swap the
   agent through hooks, but `DOMAIN`, `SCENARIO_PREFIX` and the template path are module constants.
   *Instead:* overrode `_setup` (about 40 copied lines), `scenarios`, `_build_orchestrator` (swaps `config.domain`) and
   `_prepare_agent` (template path). I also rewrote the snapshot `ref` afterwards, because it named `airline/db.json`.
   Suggest a `domain` attribute on `Tau2Product`.
   *Status:* **Deferred** (a `domain` attribute on `Tau2Product` is a refactor): the same README section lists what had to be overridden.
6. **A free A/B is impossible with the baseline's scripted agents, and no doc says so.** `scripted/oracle` and
   `scripted/noop` ignore the prompt lever, and arms may differ only by config. So a scripted A/B can only give
   `no_effect`. The airline desk built a lever-sensitive scripted desk for this; the adopt skill does not mention the need.
   *Instead:* stopped at A/A, and said so in the README.
   *Status:* **Fixed:** the adopt skill (step 6), its checklist, `README.md` and `docs/projects.md` say a free A/B needs lever-sensitive scripted participants.
7. **Step 5 points to the wrong models for tests.** It says to use `scripted` routes from `improveloop.models` and to copy
   `tests/toy_project.py`. tau2 products use their own scripted participants, which the product checks, and the useful
   model is `products/tau2_baseline/tests` (its `conftest.py` and no-call fixtures).
   *Instead:* modelled `tests/test_product.py` on the tau2_baseline tests.
   *Status:* **Fixed:** adopt skill step 5 now points at `products/tau2_baseline/tests` and `products/airline_desk/tests`.
8. **Large state is not covered.** The retail database (2.8 MB) is larger than the 256 kB inline limit, so start and end
   states are kept only by `ref` and are not rehashed (guarantee 10). An `OutcomeGrader` on `end_state` therefore cannot
   work. No doc warns about this.
   *Instead:* wrote the invariant over the `state_change` event's diff.
   *Status:* **Fixed:** "Large state" in `docs/projects.md`, the adopt skill (step 1) and its checklist.
9. **The scenario guidance assumes real transcripts.** It gives no path for a benchmark with fixed tasks and its own
   train/test split. "Split by family" is also unclear when the upstream split is not by family.
   *Instead:* used tau2's split (train is dev, test is held out), decided before any run, and tagged each scenario with
   a `family:` tag (the write tools it uses).
   *Status:* **Fixed:** "Benchmarks with fixed tasks" in `skills/adopt-into-product/references/scenarios-from-transcripts.md`.
10. **A/A "tolerance" has no field.** The adopt and design skills say an A/A fails "beyond tolerance", but `StudyDesign`
    has no tolerance; the verdict tests whether the interval excludes zero.
    *Instead:* wrote "any pair differs, or the interval excludes zero" in `disproved_if`.
    *Status:* **Fixed:** the adopt, design-study and run-study skills and `docs/study-design.md` say tolerance is the "interval includes zero" rule plus the A/A noise band, with no separate field. (The band was retired on 2026-12-01: the A/A is now a calibration gate only; see `docs/study-design.md`.)
11. **Installing a new product package is undocumented.**
    *Instead:* copied `uv pip install --python .venv --no-deps -e products/...` from the Makefile. `--project-path` is in
    `--help` only.
    *Status:* **Fixed:** "Install a product package" in `docs/projects.md` and adopt skill step 1; `make setup-tau2` now installs this product and fetches its data too.
12. **`make test` does not run product tests.** `AGENTS.md` says to run it before every commit. `test-products` lists
    only the two existing products.
    *Instead:* ran `pytest products/tau2_retail/tests` by hand.
    *Status:* **Fixed:** `make test-products` runs every `products/*/tests` folder (one pytest run each); tests that need tau2 data skip without it.
13. **A product built on a sibling product is outside the levers check.** Edits to `tau2_baseline` change retail runs, but
    `--changed-from` and `levers check` see only `source_dir`.
    *Instead:* `revision()` hashes `tau2_baseline`'s files too, so a change there at least changes the revision.
    *Status:* **Deferred** (needs the levers check to cover sibling packages): documented in `docs/projects.md` and the `tau2_baseline` README; hashing the base package in `revision()` remains the workaround.
14. **Stale text.** `run-study/references/queue-operations.md` says the queue's "exact API is still being built".
    `study run` already submits, runs, grades and decides.
    *Status:* **Fixed:** the queue-operations reference and the README status line no longer say the engine is being built.

**Follow-up:** each gap above now carries a status: fixed (with where) or deferred (with why).

**Next step:** a paid baseline at the sample floor needs a budget and an approver from the owner. Graders also need
review: `catalogue_unchanged` is my own choice of invariant.
