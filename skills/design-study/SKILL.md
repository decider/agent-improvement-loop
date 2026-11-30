---
name: design-study
description: "Pre-register a matched comparison before running: matched starts, one change, A/A first, power from min_effect, guardrails including cost, held-out cases."
---

# Design a study

**Result:** a pre-registered design, written once to
`studies/<study_id>/design.json` (`improveloop.store.Store.put_design`) before
any arm runs. Anyone can later check the verdict against it.

Use it after [write-hypothesis](../write-hypothesis/SKILL.md). Write the design
as YAML (`improveloop.study.StudyDesign`); every field, the required ones and a
minimal example are in the [study design reference](../../docs/study-design.md).
`improveloop study run DESIGN.yaml` fills `parent_revision: CURRENT` and each
scenario's split and tags from the product, validates the design before any
spend and refuses on any problem.

## What the design fixes

1. **Question and decision.** The question, the hypothesis card, and the decision
   the result will change.
2. **Arms.** Control is current main at a named revision. Treatment is control
   plus one change (branch and diff hash). Nothing else differs.
3. **Matched starts.** Each treatment run pairs with a control run on the same
   scenario version, seed, start state, routes, limits and config apart from the
   lever. Interleave or randomise run order so load and time of day are shared.
4. **Primary metric and min_effect.** One metric that tests the mechanism:
   `primary.check` names a grader result (for example `product:reward`), with
   its denominator. `min_effect` (required for `ab` and `integration`) is the
   smallest gain worth finding; it sizes the study (see Power below).
5. **Guardrails.** Other outcome checks and invariants, cost per run, latency and
   steps, each with a tolerance (`max_regression`). `cost_per_pair` is
   required. Hard invariants (safety, data integrity, permissions) block
   promotion whatever the gains. Cost is reported as a known total plus a count
   of unknowns.
6. **A/A first.** Run control against control (`kind: aa`) over the A/B's
   scenarios or a superset, with the same graders and primary check, and decide
   it before registering the A/B: later A/As do not count. Tolerance has no
   field: an A/A fails when its paired interval excludes zero, and a clean A/A
   sets the noise band and the per-pair spread for later A/Bs. A failed A/A
   means grading or setup is not deterministic, or the arms are not matched.
   Fix before A/B.
7. **Sample floor and expansion.** See below. Declare the expansion rule and its
   ceiling now.
8. **Held-out cases.** Reserved `heldout` scenarios run once per frozen
   candidate, after the dev decision. Record each exposure in the held-out
   ledger. A held-out case used to guide an edit becomes dev.
9. **Graders.** Evaluator version (hash of grader code, thresholds, scenarios,
   judge models). Each judge model's family differs from every product agent's
   family; an unknown family is refused. A model judge has been checked against
   hand labels.
10. **Limits and budget.** Per-run limits identical across arms. A total budget
    covering A/A, both arms, expansion, held-out runs, judges and a reserve for
    unknown costs. It must fit the person's remaining allowance.
11. **Stopping rule and analysis.** When to stop (completion or the declared
    expansion rule, never "when it looks good"), and the paired analysis.

Template: [design template](references/design-template.md).

## Power

`improveloop study run` refuses an `ab` or `integration` design that cannot
detect its `min_effect` at alpha 0.05 two-sided and power 0.80. It sizes with
the larger of the matching A/A's per-pair spread and the spread a true effect
implies (`s^2 = q + d - d^2`, `q` an upper bound on A/A discordance), and
counts the A/A noise band. No flag turns it off. Size it first:

1. `improveloop power --study AA --min-effect 0.1 0.15 0.2 --root runs/` prints
   the known pairs and cost for each effect, and the smallest effect a given
   number of pairs detects (`--pairs 45`). Before any A/A, give
   `--pass-rate` or `--discordance` instead.
2. If `min_effect` is inside the A/A band, no size works: run a larger A/A or
   pick a larger effect. Dilution counts: guardrail tasks that the change
   cannot help shrink the effect per pair.
3. Set `limits.max_cost_usd` to the value `power` suggests (3 x the A/A's 95th
   percentile run cost), so reservations fit a correctly sized study.
4. No A/A yet, or only a hunch? Run a `kind: pilot` design: it estimates the
   spread cheaply, but its verdict is capped at `preliminary`.

## Sample floors

Below the floor a result is a lead, not a result. The power check can only
raise the floor.

- Screen: at least 10 matched pairs per scenario on at least 3 scenarios, run as
  one batch.
- A promotion decision: at least 30 matched pairs in total, plus held-out runs.
- Same-seed repeats measure model variance; different scenarios test coverage.
  Repeats of one scenario are not new scenario families.

Detail and expansion rules: [sample floors](references/sample-floors.md).

## Analysis plan

- Compare pairs: report recovered, regressed, unchanged and unknown pairs.
- Report both denominators: all pairs, and pairs that reached the target stage.
- Censored runs stay censored, not failed. Report the censored count per arm; if
  it differs between arms, that difference is itself a finding.
- Invalid-setup runs are excluded from behaviour and listed.
- Metrics added after seeing results are labelled post hoc diagnostics.

## Rules

- One change per study.
- The design is write-once. A changed design is a new study id.
- The research agent does not edit graders, datasets, held-out cases or budgets
  to make a design fit.
- Hand the design to [run-study](../run-study/SKILL.md).
