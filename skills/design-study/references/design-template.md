# Study design template

The design is a YAML file that `improveloop study run` validates as
`improveloop.study.StudyDesign`. Every field, its default and what is refused:
[study design reference](../../../docs/study-design.md). Write it once; a change
is a new study id.

```yaml
study_id: <product>-<kind>-<short-name>       # new id for every changed design
kind: ab                                      # aa | ab | integration | pilot
hypothesis: <what the change does and why, at least 10 characters>
lever: <lever id from levers.yaml>            # omit for an A/A; an integration uses levers: [...]
delta: {<config key of that lever>: <treatment value>}   # {} for an A/A
base_config: {}                               # config both arms share
primary:
  check: product:reward                       # a grader result name
  denominator: known_pairs                    # or all_pairs
disproved_if: <the result that would disprove it>
min_effect: 0.15                              # smallest gain worth finding; sizes the study (ab). integration: diluted gain, >= 0
# integration only: harm_margin: 0.05 (largest loss accepted), integrates: [<promoted A/B ids>], delta = their union
guardrails:
  - {metric: cost_per_pair, higher_is_better: false, max_regression: 0.0}   # required
  - {metric: <grader result name>, max_regression: 0.0}
sample_floor: 10                              # matched pairs for a decision
stop_rule: Every planned pair has run once; no early stop and no reruns.
seeds: [0]
replicates: 1
parent_revision: CURRENT                      # filled with product.revision() at run time
scenarios:                                    # split and tags are filled from the product
  - {id: <scenario id>, version: 1}
parent_scenarios:                             # the root set; for a first study, same as scenarios
  - {id: <scenario id>, version: 1}
routes:                                       # one per role the project requires
  - {role: agent, transport: scripted, model: scripted/oracle}
limits: {max_steps: 60}                       # add max_cost_usd for any paid route (`improveloop power` suggests one)
```

## Record beside the design

These are not design fields. Put them on the round card or in the hypothesis
card, and log them with the design hash:

- The question and the decision the result will change.
- Treatment branch, revision and diff hash; `levers check` result (empty).
- How start states were selected (root or reached state).
- Run order: interleaved or randomised, with the shuffle seed.
- A/A plan. Tolerance is not a field: an A/A fails when its interval excludes
  zero, which blocks A/Bs on its scenarios. It sets no band on the A/B mean.
  Size it with `improveloop power` (A/A pairs for a half-width of at most
  `min_effect / 2`).
- Power: the `improveloop power` output for this `min_effect` (pairs needed,
  per-pair sd, the gain promoted 80% of the time, estimated cost), and the
  planned pairs that meet it.
- Expansion rule: condition, pairs added to both arms, ceiling.
- Held-out scenarios, runs per candidate, and when they run.
- Graders: evaluator version, judge models and families, product agent families.
- Budget: A/A + arms + expansion + held-out + judges + unknown reserve = total,
  against the remaining allowance.
- Approver: a person, or a written delegation (who, when, scope).

## Checks before writing

- Every arm differs only in the lever.
- The total budget fits the remaining allowance, counting pending reservations
  and unknown costs as spent.
- No judge shares a family with a product agent; no family is unknown.
- Held-out scenarios have not been opened by the person or agent editing the
  candidate.
