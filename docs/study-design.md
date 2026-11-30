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

## Four kinds of study

| `kind` | What it is | Rules |
|---|---|---|
| `aa` | Control against control. Proves setup and grading are deterministic, sets the noise band and measures the per-pair spread that sizes later A/Bs. Run it first. | No `lever`, empty `delta`. |
| `ab` | Control against control plus one change. | One `lever`, a non-empty `delta` and `min_effect` > 0. Refused before spend without a matching A/A or with too few planned pairs (Power, below). |
| `integration` | The candidate retested on the current revision over the original scenarios, before promotion. | As `ab`, and `scenarios` must equal `parent_scenarios`. |
| `pilot` | A cheap first look at a change: estimates its spread and gives an early signal. | As `ab`, but `min_effect` is optional and no A/A or power check is needed. The verdict is capped at `preliminary`: a pilot never promotes or rejects. Indexed as `ab`. |

**The matching A/A.** An A/B or integration study is backed by an A/A whose official verdict was
logged before the A/B's design was registered. It must have the same product revision and primary
check and be graded by the same graders (grader code, config, thresholds and judge models). Its
scenarios, at their versions, must cover every A/B scenario, so an A/B on a subset of the A/A's
scenarios finds it. Without one the verdict is `inconclusive` with `no_aa_baseline`, and `study run`
refuses before spend.

**A/A tolerance has no field.** An A/A fails when its paired interval excludes zero (reason
`aa_interval_excludes_zero`), which blocks A/B verdicts that share its scenarios. A clean (`no_effect`)
matching A/A sets the noise band: the larger edge of the A/A interval. An A/B mean difference inside
that band is `no_effect`.

**Official and interim verdicts.** A study's official verdict is logged only when no pair is pending:
every planned run has a record, or its queue job ended (finished, cancelled or unknown) and the pair
counts as unknown. Before that, `study verdict` prints a result labelled `INTERIM`, logged apart
(`verdict_interim`), which promotion cannot cite. The official verdict stands: recomputing it later
logs a recheck, and a different result is reported as `MISMATCH` (exit 1), never a replacement.

## Power

Every `ab` and `integration` comparison is power-checked before any spend; no flag turns it off.

1. `min_effect` (`d`) is the smallest gain in the primary metric worth finding.
2. `q` is an 80% upper confidence bound (Wilson) on the matching A/A's discordance, the share of pairs
   whose arms differ.
3. The spread used for sizing, `s`, is the larger of the A/A's measured per-pair standard deviation
   (floored at `sqrt(q)`) and the spread a true effect of `d` implies. An effect adds about `d` to the
   discordance, so `s^2 = (q + d) - d^2`. Sizing from the A/A alone undercounts when it has few
   discordant pairs.
4. The known pairs needed at alpha 0.05 two-sided and power 0.80 are `n = ((1.96 + 0.84) * s / d)^2`.
   A noise band `b` also needs `n >= (0.84 * s / (d - b))^2`. When `d <= b`, no number of pairs is
   enough: run a larger A/A or raise `min_effect`.
5. `study run` refuses a design that plans fewer pairs than that, after the A/A's share of known
   pairs. The message gives the pairs needed, seeds to add and the cost from the A/A's measured cost
   per run.
6. At verdict time, fewer known pairs than needed gives `preliminary`, whatever `sample_floor` says.

Plan with `improveloop power --study AA --min-effect 0.1 0.15 0.2`, or give explicit numbers
(`--pass-rate`, `--discordance` or `--sd`). It prints:

- the pairs and cost for each effect;
- the smallest effect a given number of pairs detects (`--pairs 45`);
- a suggested `limits.max_cost_usd`: 3 times the A/A's 95th-percentile run cost. That keeps
  reservations near real spend, so a correctly sized study fits the campaign.

`improveloop calibrate AA` replays the decision rule on the A/A's own pairs with injected effects (free).
It reports the false-promote rate and the detection rate by effect and number of pairs.

The free demo's A/A has no discordant pair, so its sizing spread comes from the effect. With 2 seeds per
task (24 pairs), `min_effect: 0.3` needs 21 known pairs. The scripted arms are deterministic, so seed 1
repeats seed 0: the demo shows the mechanics, not evidence.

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
| `min_effect` | for `ab` and `integration` | The smallest gain worth finding, above 0. It sizes the study (Power, below); an interval wholly below it is `reject`. |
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
