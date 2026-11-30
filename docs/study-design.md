# Study design YAML

A study design is a YAML file that `improveloop study run DESIGN.yaml --project MODULE` reads as an
`improveloop.study.StudyDesign` (`src/improveloop/study/design.py`). Unknown fields are refused. The
design is hashed and written once before any run; a changed design needs a new `study_id`.

## A minimal design that validates

An A/A study on two scenarios with scripted routes. It makes no model call.
`tests/test_study_design_doc.py` loads this block and validates it.

```yaml
study_id: orders-aa-1
kind: aa
hypothesis: Running the unchanged product twice on the same cases gives the same results.
primary:
  check: product:reward
disproved_if: Any pair differs, or the interval excludes zero.
guardrails:
  - {metric: cost_per_pair, max_regression: 0.0}
sample_floor: 2
stop_rule: Every planned pair has run once; no early stop and no reruns.
scenarios:
  - {id: orders/1, version: 1}
  - {id: orders/2, version: 1}
parent_scenarios:
  - {id: orders/1, version: 1}
  - {id: orders/2, version: 1}
parent_revision: CURRENT
routes:
  - {role: agent, transport: scripted, model: scripted/oracle}
```

For an A/B, change `kind`, name one lever and its config change, and declare the smallest gain worth
finding:

```yaml
kind: ab
lever: instructions.agent            # a lever id from the product's levers file
delta: {prompts.agent: agent_v2.md}  # config keys of that lever, set in the treatment arm only
min_effect: 0.15                     # required: sizes the study (see Power below)
```

## Three kinds of study

| `kind` | What it is | Rules |
|---|---|---|
| `aa` | Control against control. Proves setup and grading are deterministic and sets the noise band. Run it first. | No `lever`, empty `delta`. |
| `ab` | Control against control plus one change. | One `lever` and a non-empty `delta`. Without a logged A/A (same product revision, evaluator version and primary check, sharing a scenario) the verdict is `inconclusive` with `no_aa_baseline`. |
| `integration` | The candidate retested on the current revision over the original scenarios, before promotion. | As `ab`, and `scenarios` must equal `parent_scenarios`. |

**A/A tolerance has no field.** An A/A fails when its paired interval excludes zero
(reason `aa_interval_excludes_zero`), which blocks A/B verdicts that share its scenarios. A clean
(`no_effect`) A/A covering every scenario of a later A/B sets the noise band: the larger edge of the
A/A interval. An A/B mean difference inside that band is `no_effect`.

## Fields

Required means the design is refused without it.

| Field | Required | Meaning |
|---|---|---|
| `study_id` | yes | Letters, digits, `_`, `.`, `-`; starts with a letter or digit. A new id for every changed design. |
| `kind` | no, default `ab` | `aa`, `ab`, `integration` or `pilot` (above). |
| `hypothesis` | yes | At least 10 characters: what the change does and why. |
| `lever` | for `ab` and `integration` | The one lever id changed. Must exist in the product's levers file. |
| `delta` | for `ab` and `integration` | Config the treatment arm changes. Every key must be a `config_keys` entry of `lever`; no key may set a pinned model. |
| `base_config` | no | Config both arms share. Control runs `base_config`; treatment runs `base_config` plus `delta`. |
| `primary.check` | yes | The name of a grader result the project's graders produce, for example `product:reward` (a product check passed through by `product_check_graders`) or the name of an `OutcomeGrader`. |
| `primary.denominator` | no, default `known_pairs` | `known_pairs`: pairs with both outcomes known. `all_pairs`: every pair except invalid setup, with censored or unknown outcomes counted as not passing. |
| `disproved_if` | yes | The result that would disprove the hypothesis, in words. |
| `min_effect` | for `ab` and `integration` | The smallest gain worth finding, above 0. It sizes the study (Power, above); an interval wholly below it is `reject`. |
| `power` | no, default 0.80 | Chance of detecting `min_effect`. May only be raised. |
| `guardrails` | yes | A list of `{metric, max_regression, higher_is_better}`. Must include `cost_per_pair` (run cost in USD; set `higher_is_better: false` to block cost rises). Other metrics are grader result names, such as `product:db_match` or an invariant's name. |
| `sample_floor` | yes | Matched pairs needed for a decision; fewer gives `preliminary`. The power check can only raise it. See the [sample floors](../skills/design-study/references/sample-floors.md). |
| `stop_rule` | yes | When the study stops, in words. Never "when it looks good". |
| `scenarios` | yes, at least one | `{id, version, split, tags}` per scenario. Unique. |
| `seeds` | no, default `[null]` | One run per seed per scenario per arm. Unique. |
| `replicates` | no, default 1 | Repeats of each (scenario, seed) per arm. |
| `parent_revision` | yes | The product revision the design was written against. `CURRENT` is filled with `product.revision()` when the study runs; any other value must equal it exactly. |
| `parent_scenarios` | yes, at least one | The original (root) scenario set the study descends from. For a first study, the same list as `scenarios`. |
| `routes` | no, but usually needed | One `{role, transport, model, options}` per role. Each role the project requires needs exactly one route, matching its pin (see [projects](projects.md)). `scripted` routes make no model call. |
| `limits` | no | `{max_steps, max_cost_usd, timeout_s}`, the same for both arms. A paid (non-scripted) route needs `max_cost_usd`. |
| `confidence` | no, default 0.95 | Level of the paired bootstrap interval; 1 minus the power check's alpha. At least 0.95 for `ab` and `integration`. |
| `bootstrap_samples` | no, default 2000 | At least 100. |
| `bootstrap_seed` | no, default 0 | Fixes the interval so a verdict can be recomputed. |

## Scenarios: split and tags come from the product

You may list a scenario by `id` and `version` only. When the study runs, the loop
(`improveloop.loop.fill_design`) fills the `split` and `tags` the product declares for it. A `split`
written in the design must match the product's: a held-out case labelled `dev`, or the reverse, is
refused before any run. Unknown scenario ids or versions are refused too.

## What `study run` refuses before any spend

- A field missing or invalid (above).
- A `lever` or `delta` key outside the levers file, or a delta that sets a pinned model.
- A scenario the product does not have, or a split that differs from the product's.
- A grader that does not accept a scenario; a role with no route, two routes, or a route off its pin.
- A `parent_revision` that is not the product's current revision.
- A paid route without `limits.max_cost_usd`, a paid design in a campaign with no `--max-usd`, or a
  summed worst case above what is left in the campaign.
- With `--changed-from GIT_REF`: a changed file that is protected or outside every lever.
- An `ab` or `integration` design with no matching A/A, an A/A whose interval excludes zero, a
  `min_effect` inside the A/A noise band, or fewer planned known pairs than the power check needs.
