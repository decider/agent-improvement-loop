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
min_effect: 0.15                     # required: the smallest gain worth having (see Power below)
```

## Four kinds of study

| `kind` | What it is | Rules |
|---|---|---|
| `aa` | Control against control. The calibration gate: proves setup and grading are deterministic and measures the per-pair spread that sizes later A/Bs. Run it first. | No `lever`, empty `delta`. |
| `ab` | Control against control plus one change. | One `lever`, a non-empty `delta` and `min_effect` > 0. Refused before spend without a matching A/A or with too few planned pairs (Power, below). |
| `integration` | A no-harm check of promoted A/B winners, together, on the current revision over the original scenarios, before promotion (below). | `levers` (one or more), the union delta of the studies in `integrates`, `harm_margin` > 0 and `min_effect` >= 0; `scenarios` must equal `parent_scenarios`. Needs a matching A/A and the power check. With `confirms`, a held-out confirmation that borrows its A/A (below). With `retrospective`, a head-to-head measure of promotions already made (below). |
| `pilot` | A cheap first look at a change: estimates its spread and gives an early signal. | As `ab`, but `min_effect` is optional and no A/A or power check is needed. The verdict is capped at `preliminary`: a pilot never promotes or rejects. Indexed as `ab`. |

**The matching A/A.** An A/B or integration study is backed by an A/A whose official verdict was
logged before the A/B's design was registered. It must have the same product revision and primary
check and be graded by the same graders (grader code, config, thresholds and judge models). Its
scenarios, at their versions, must cover every A/B scenario, so an A/B on a subset of the A/A's
scenarios finds it. Without one the verdict is `inconclusive` with `no_aa_baseline`, and `study run`
refuses before spend.

**The A/A is a calibration gate, not a hurdle.** A/A tolerance has no field: an A/A fails when its
paired interval excludes zero (reason `aa_interval_excludes_zero`), which blocks A/B verdicts that share
its scenarios, because the harness is not trustworthy there. The A/A sets no band on the A/B mean: the
A/B's paired interval already carries the noise. (Until 2026-12-01 the mean also had to clear the A/A
interval's larger edge, which counted the noise twice; see `docs/round-2.md`.)

**The decision rule** for `ab` (integration has its own, below). The first that applies wins:

1. `inconclusive`: invalid setup, unmatched arms, treatment not exposed, unknown guardrail, no matching
   A/A, or a failed A/A on the scope.
2. `preliminary`: fewer known pairs than `sample_floor` or than the power check needs, or a `pilot`.
3. `no_effect`: the paired interval includes zero.
4. `reject`: a guardrail fails, or the whole interval lies below `min_effect` (below zero: treatment worse).
5. `promote`: the interval's lower bound is above zero, the mean is at least `min_effect`, and every
   guardrail passes.
6. Otherwise `no_effect`: a gain, but smaller than the pre-registered smallest gain worth having.

Verdicts record the rule as `decision_rule` (`aa-gate-v2`). A verdict logged under the earlier rule
keeps its decision; a recheck compares only its evidence (pairs, counts, interval, guardrails).

**Official and interim verdicts.** A study's official verdict is logged only when no pair is pending:
every planned run has a record, or its queue job ended (finished, cancelled or unknown) and the pair
counts as unknown. Before that, `study verdict` prints a result labelled `INTERIM`, logged apart
(`verdict_interim`), which promotion cannot cite. The official verdict stands: recomputing it later
logs a recheck, and a different result is reported as `MISMATCH` (exit 1), never a replacement.

**Setup reruns** (since 2026-12-02). The one way to a new official verdict. When a setup fault crashed
runs before the product could grade them (stop reason `error`, incomplete evidence, no grade on the
primary check), `improveloop study rerun STUDY --project MODULE --reason TEXT` reruns those pairs:

- Both arms of each pair, under a new replicate, with the same design, routes, limits and product
  revision. A pair with a censored or invalid arm, a completed pair and a run with no record never qualify.
- It needs an official verdict and no pending pair. It writes a `setup_rerun` finding first: the reason,
  who and when, the superseded and new pair keys with run ids, and the verdict it reopens.
- The verdict leaves superseded pairs out (count `superseded`); summaries do the same. Once every rerun
  pair has a record, the next verdict is official and records `setup_rerun` and `supersedes_sha256`.
  The earlier verdict stays in the log; rechecks, A/A lookups, integration and promotion use the latest.
- A rerun pair that crashes again for a setup fault may be rerun again, recorded the same way.

### Integration: a no-harm check

Since 2026-12-01 an integration does not re-prove the gain. The A/B proves it on its target cases; a fix
on 2 of 24 tasks adds only about +0.05 across all 24, so re-proving it there took about 1,200 pairs.
Integration checks two things on the whole parent cohort: that the bundle loses no more than
`harm_margin` elsewhere, and that the winners do not interfere with each other.

```yaml
kind: integration
levers: [instructions.agent, tools.lookup]          # every lever the bundled deltas change
integrates: [orders-ab-prompt, orders-ab-lookup]     # promoted A/B studies
delta: {prompts.agent: agent_v2.md, tools.lookup: v2}  # exactly the union of their deltas
harm_margin: 0.05   # the largest loss across the parent cohort we accept
min_effect: 0.03    # the diluted gain expected across the cohort; sizes the study only (0 is allowed)
```

- **Before any run** `study run` refuses an integration unless every study in `integrates` has an official
  `promote` A/B verdict on the same product revision and grader version, and its `delta` equals the union of
  their deltas. Two studies that set one key to different values cannot be bundled.
- **The rule** (`decision_rule: no-harm-v1`). The same `inconclusive` and `preliminary` tests come first: it
  needs a matching A/A for its scenarios and revision, and a failed A/A blocks it. Then:
  1. `reject`: a guardrail fails, or the whole interval lies below zero (the bundle hurts).
  2. `promote`: the interval's lower bound is above `-harm_margin` and every guardrail passes.
  3. Otherwise `no_effect`: "could not rule out a loss larger than harm_margin".
- **`min_effect`** here is the gain expected across the parent cohort from the bundled winners, diluted
  by the cases they do not touch. It sizes the study only. Use 0 when you expect no measurable gain: the
  conservative case, and the largest study.
- **Older integrations** (registered before 2026-12-01, one `lever`, no `harm_margin`) still load and keep the
  A/B rule they were registered under.
- Promotion (`improveloop.study.promote`) still needs an integration verdict that decided `promote`; its
  record names the A/B studies the integration bundled.

### Held-out confirmation

Since 2026-12-03. After an integration promotes, run its frozen candidate once on reserved held-out
scenarios: an integration design with `confirms` naming that integration.

```yaml
kind: integration
confirms: orders-int-1          # the integration whose official verdict decided promote
integrates: [orders-ab-prompt, orders-ab-lookup]   # same as orders-int-1
levers: [instructions.agent, tools.lookup]         # same as orders-int-1
delta: {prompts.agent: agent_v2.md, tools.lookup: v2}  # same delta and base_config as orders-int-1
scenarios: [{id: held-07, version: 1}, {id: held-11, version: 1}]  # held-out, never read or run
parent_scenarios: [{id: held-07, version: 1}, {id: held-11, version: 1}]  # equal to scenarios
harm_margin: 0.05   # its own margin
min_effect: 0.0     # its own expected gain; sizes the study only
```

- **The A/A is borrowed.** An A/A calibrates the harness (setup, grading, run-to-run spread), and the
  held-out cases share that harness. An A/A on the held-out cases would be their first exposure and turn
  the confirmation into development evidence. So the gate and the power spread come from the A/A named in
  the confirmed verdict's `power_baseline`. A missing A/A, or any A/A on the integration's scenarios whose
  interval excludes zero, makes it `inconclusive`.
- **Refused before spend, and inconclusive at verdict time:** a scenario not split `heldout`; a held-out
  scenario already read or run (its first exposure must be this study's run); `integrates`, `levers`,
  `delta`, `base_config` or primary check different from the confirmed integration's design; a confirmed
  study that is not an integration with an official `promote` verdict on the same revision and grader version.
- **The rule** is `no-harm-v1` with the confirmation's own `harm_margin` and `min_effect`; the power check
  sizes it from the borrowed spread. The verdict records `confirms` and the borrowed A/A in `power_baseline`.
- **Held-out evidence.** Planning logs one run exposure per scenario, once; planning again logs nothing new.
  The verdict's `evidence_class` is `heldout` when every run was its scenario's first exposure. A setup
  rerun's pairs are a second exposure, so they make it `development`.
- **Promotion.** `promote` may also cite the confirmation verdict (recorded as `heldout_confirmation`); it
  must confirm the cited integration, decide `promote` and be held-out evidence. It stays optional. A
  confirmation that comes after promotion is appended with `confirm_promotion` (finding
  `promotion_confirmed`); promotion records are write-once.

### Confirming A/A after a failed one

Since 2026-12-05. A failed A/A blocks every study on its scenarios and revision. Usually the harness is at
fault; sometimes it is the false alarm the A/A's own alpha allows (about 1 in 20). To tell them apart:

1. Investigate and record what was checked:
   `improveloop study investigate AA_STUDY --by NAME --finding "..."` (finding `aa_investigation`). Refused
   unless the study's official verdict is a failed A/A.
2. Register one fresh A/A with `reconfirms: AA_STUDY`, on fresh seeds, the same revision and primary check,
   over the failed A/A's scenarios or a superset. A failed A/A is reconfirmed at most once.
3. It passes only if its own interval includes zero **and** the interval of both A/As' pairs pooled does.
   A real asymmetry shows in the pooled pairs, so it keeps the block (`pooled_aa_interval_excludes_zero`).

A passing confirmation lifts the failed A/A's block; the failed A/A stays in the log, no longer sizes
studies, and both verdicts are reported. The verdict records `reconfirms`, `pooled_n` and the pooled interval.

### Retrospective integration

Since 2026-12-05. Each cycle's integration compares the product before and after that cycle. After several
cycles, measure the whole chain in one paired comparison: an integration design with `retrospective`
naming the promotion records, oldest first.

```yaml
kind: integration
retrospective: [<sha256 of promotion 1>, <sha256 of promotion 2>]   # PromotionRecord.sha256(), oldest first
levers: [instructions.agent, tools.lookup]
base_config: {prompts.agent: agent_v1.md, tools.lookup: v1}   # every changed key, as before the first promotion
delta: {prompts.agent: agent_v3.md, tools.lookup: v2}         # the latest promoted value of each key
min_effect: 0.15    # the smallest combined gain worth confirming; sizes the study
```

- **Refused before spend:** a promotion record that is not in the findings log; promotions that do not
  chain (each one's `candidate_revision` must be the next one's `product_revision`); a last promotion that
  does not adopt the current revision; a `delta` that is not the union of the integrated A/B deltas, later
  promotions winning; a `base_config` key left at its promoted value. `base_config` must set exactly the
  delta's keys. The loop cannot rebuild an earlier revision's config, so the design says where the control's
  values come from (a Git commit, for example).
- **The rule** is the A/B rule (`aa-gate-v2`): it needs a matching A/A on the current revision and the
  power check at `min_effect`, and promotes when the interval's lower bound is above zero and the mean
  reaches `min_effect`. No `harm_margin`, `integrates` or `confirms`.
- **It decides nothing in the product.** What it measures is already integrated, so `promote` refuses to
  cite its verdict. The verdict records `retrospective`.

## Power

Every `ab` and `integration` comparison is power-checked before any spend; no flag turns it off. The steps
below size an A/B; an integration is sized at the end of the list.

1. `min_effect` (`d`) is the smallest gain in the primary metric worth having.
2. `q` is an 80% upper confidence bound (Wilson) on the matching A/A's discordance, the share of pairs
   whose arms differ.
3. The spread used for sizing, `s`, is the larger of the A/A's measured per-pair standard deviation
   (floored at `sqrt(q)`) and the spread a true effect of `d` implies. An effect adds about `d` to the
   discordance, so `s^2 = (q + d) - d^2`. Sizing from the A/A alone undercounts when it has few
   discordant pairs.
4. The known pairs needed for the interval's lower bound to clear zero at alpha 0.05 two-sided and
   power 0.80, when the true effect is `d`, are `n = ((1.96 + 0.84) * s / d)^2`. There is no band term.
   Promote also needs the mean to reach `d`, so a true effect of exactly `d` is promoted about half the
   time; one of about `d + 0.84 * s / sqrt(n)`, roughly 1.3 times `d`, is promoted 80% of the time.
   Register `min_effect` below the gain you expect.
5. `study run` refuses a design that plans fewer pairs than that, after the A/A's share of known
   pairs. The message gives the pairs needed, seeds to add and the cost from the A/A's measured cost
   per run.
6. At verdict time, fewer known pairs than needed gives `preliminary`, whatever `sample_floor` says.
7. An integration needs the pairs for the interval's lower bound to clear `-harm_margin` with power 0.80
   when the true effect is `min_effect` (`d`, 0 or more), with the same spread `s` taken at `d`:
   `n = ((1.96 + 0.84) * s / (harm_margin + d))^2`. Steps 5 and 6 apply as for an A/B.
8. A held-out confirmation is sized as an integration, with the spread of the A/A it borrows from the
   integration it confirms.

Plan with `improveloop power --study AA --min-effect 0.1 0.15 0.2`, or give explicit numbers
(`--pass-rate`, `--discordance` or `--sd`). Add `--harm-margin 0.05 0.1` to size an integration; `--min-effect`
is then the diluted gain (default 0). It prints:

- the pairs and cost for each effect;
- the smallest effect a given number of pairs detects (`--pairs 45`);
- the gain promoted 80% of the time at that size;
- a suggested `limits.max_cost_usd`: 3 times the A/A's 95th-percentile run cost. That keeps
  reservations near real spend, so a correctly sized study fits the campaign;
- with `--harm-margin`, the integration's pairs and cost for each margin and gain, and the smallest loss a
  given number of pairs rules out;
- an A/A sizing hint: the A/A pairs that bring the A/A interval's half-width to at most `min_effect / 2`
  (`1.96 * s / sqrt(n)`, with `s` the A/A spread), and this A/A's own half-width. At that width a harness
  bias as large as `min_effect` shows as an A/A interval excluding zero about 97% of the time, and a bias
  of half of it about half the time. With no A/A yet, the refusal message gives the same size at an
  assumed spread of 0.5.

`improveloop calibrate AA` replays the decision rule on the A/A's own pairs with injected effects (free).
It reports the false-promote rate and, by effect and number of pairs, the promote rate and the share of
replays whose lower bound clears zero (the test the power check sizes).

**Calibration of the rule** (2026-12-01; 1,000 replays per cell, seed 0, 1,000 bootstrap samples; at the
pairs the check asks for):

| A/A | `min_effect`, pairs | False promotes at zero (lower bound > 0 alone) | Lower bound > 0 at `d` | Promote at `d` | Promote at 1.3 `d` |
|---|---|---|---|---|---|
| synthetic, 120 pairs, 30% discordant | 0.15, 162 | 0.000 (0.020) | 0.887 | 0.482 | 0.832 |
| synthetic, 120 pairs, 30% discordant | 0.20, 98 | 0.000 (0.021) | 0.904 | 0.483 | 0.841 |
| synthetic, 90 pairs, 10% discordant | 0.15, 86 | 0.000 (0.024) | 0.877 | 0.535 | 0.854 |
| synthetic, 90 pairs, 10% discordant | 0.20, 55 | 0.000 (0.026) | 0.896 | 0.571 | 0.814 |
| `r1-aa-default` (48 pairs, 14 discordant) | 0.15, 167 | 0.000 (0.033) | 0.913 | 0.479 | 0.821 |
| `r1-aa-default` | 0.20, 100 | 0.000 (0.021) | 0.907 | 0.524 | 0.861 |
| `r1-aa-targets` (44 pairs, 6 discordant) | 0.15, 110 | 0.000 (0.021) | 0.895 | 0.542 | 0.823 |
| `r1-aa-targets` | 0.20, 68 | 0.000 (0.019) | 0.896 | 0.499 | 0.849 |

- At zero effect the rule never promoted (the mean test alone rules it out); the lower-bound test alone
  fires 1.9-3.3% of the time, inside alpha/2 plus bootstrap error.
- At the required pairs the lower bound clears zero 88-91% of the time at a true effect of `min_effect`
  (planned: 80%; the discordance upper bound makes the sizing conservative).
- The full rule promotes a true effect of exactly `min_effect` about half the time, and one of 1.3 times
  `min_effect` 81-86% of the time.
- Reproduce: `improveloop calibrate r1-aa-default --root ROUND1 --min-effect 0.15 --pairs 167 --effects 0
  0.15 0.195 --replays 1000`.

**Calibration of the no-harm rule** (2026-12-01; `improveloop calibrate AA --harm-margin H --min-effect D
--effects -H 0 D`; 1,000 replays per cell, seed 0, 1,000 bootstrap samples; at the pairs the check asks for):

| A/A | `harm_margin`, `min_effect`, pairs | Pass at a true loss of `harm_margin` (false pass) | Pass at 0 | Pass at `min_effect` |
|---|---|---|---|---|
| synthetic, 120 pairs, 36 discordant | 0.05, 0, 1056 | 0.025 | 0.829 | 0.829 |
| synthetic, 120 pairs, 36 discordant | 0.10, 0, 264 | 0.031 | 0.837 | 0.837 |
| synthetic, 120 pairs, 36 discordant | 0.10, 0.05, 134 | 0.025 | 0.584 | 0.886 |
| synthetic, 120 pairs, 36 discordant | 0.05, 0.05, 302 | 0.034 | 0.370 | 0.882 |
| synthetic, 90 pairs, 8 discordant | 0.10, 0, 93 | 0.025 | 0.880 | 0.880 |
| synthetic, 90 pairs, 8 discordant | 0.10, 0.05, 58 | 0.040 | 0.673 | 0.887 |
| 44 pairs, 6 discordant (the shape of `r1-aa-targets`) | 0.10, 0, 146 | 0.031 | 0.897 | 0.897 |
| 44 pairs, 6 discordant | 0.10, 0.05, 82 | 0.031 | 0.729 | 0.905 |

- A true loss of exactly `harm_margin` passes 2.5-4.0% of the time (planned: 2.5%). The excess comes from
  the percentile bootstrap at small sizes; rerun with 4,000 replays, the 58-pair cell gave 3.0% and 3.3%.
- A true effect of `min_effect` passes 83-91% of the time (planned: 80%; the discordance upper bound makes
  the sizing conservative).
- Sizing for a small diluted gain needs far fewer pairs than for none: 0.10 margin with a 0.05 gain needs
  about half the pairs of the same margin with no gain. If the true gain is smaller than `min_effect`, the
  pass rate falls (column "Pass at 0").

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
| `lever` | for `ab` and `pilot` | The one lever id changed. Must exist in the product's levers file. |
| `levers` | for `integration` | Every lever id the bundled deltas change (one or more, each used by a delta key). Only an integration may name several. |
| `delta` | for `ab`, `pilot` and `integration` | Config the treatment arm changes. Every key must be a `config_keys` entry of `lever` (of one of `levers` for an integration); no key may set a pinned model. An integration's delta is exactly the union of the deltas it `integrates`. |
| `base_config` | no | Config both arms share. Control runs `base_config`; treatment runs `base_config` plus `delta`. |
| `primary.check` | yes | The name of a grader result the project's graders produce, for example `product:reward` (a product check passed through by `product_check_graders`) or the name of an `OutcomeGrader`. |
| `primary.denominator` | no, default `known_pairs` | `known_pairs`: pairs with both outcomes known. `all_pairs`: every pair except invalid setup, with censored or unknown outcomes counted as not passing. |
| `disproved_if` | yes | The result that would disprove the hypothesis, in words. |
| `min_effect` | for `ab` | The smallest gain worth having, above 0. Promote needs the mean to reach it; an interval wholly below it is `reject`. It sizes the study (Power, below). For an `integration`: the diluted gain expected across the parent cohort, 0 or more; it sizes the study only. |
| `harm_margin` | for `integration` only | The largest loss in the primary metric across the parent cohort we accept, above 0. Promote needs the interval's lower bound above `-harm_margin`. |
| `integrates` | for `integration` only | The study ids of the promoted A/B studies whose deltas this bundles. |
| `confirms` | no, `integration` only | The promoted integration this study confirms on unexposed held-out scenarios, borrowing its A/A (Held-out confirmation, above). |
| `reconfirms` | no, `aa` only | The failed A/A this fresh A/A reconfirms after a recorded investigation; it passes only if its own and the pooled interval include zero (Confirming A/A, above). |
| `retrospective` | no, `integration` only | Promotion records, oldest first, whose combined change this study measures head to head; decided by the A/B rule, never cited by a promotion (Retrospective integration, above). |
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
- An `ab` or `integration` design with no matching A/A, an A/A whose interval excludes zero, or
  fewer planned known pairs than the power check needs.
- An `integration` whose `integrates` names a study without an official `promote` A/B verdict on the same
  revision and grader version, or whose `delta` is not the union of theirs (conflicting keys included).
- A held-out confirmation (`confirms`) with a scenario that is not split `heldout` or was already exposed, a
  candidate that differs from the confirmed integration's, a confirmed study that is not a promoted
  integration on this revision and grader version, or a borrowed A/A that is missing or blocking.
- A confirming A/A (`reconfirms`) whose target is not a failed A/A on this revision and primary check, that
  does not cover its scenarios, has no recorded investigation before it, or is the second for the same A/A.
- A retrospective integration (`retrospective`) whose promotions are missing, do not chain or do not end at
  the current revision, whose `delta` is not the latest promoted change, or whose control does not revert it.
