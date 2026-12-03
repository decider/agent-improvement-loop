---
name: decide-and-integrate
description: "Decide a finished study with one of five decisions, retest on current main, check staleness, write the promotion record and log every result, negative ones too."
---

# Decide and integrate

**Result:** one decision per study, written to the findings log. A promoted
change is also retested on current main, confirmed on held-out cases, approved
by a person (or a written delegation) and recorded with a promotion record.

Use it after [run-study](../run-study/SKILL.md). Verdicts, promotion records,
the held-out ledger and the findings log live in `improveloop.study`.

## 1. Apply the pre-registered rule

Read the design first, then the results. Choose exactly one decision:

| Decision | When |
|---|---|
| **inconclusive** | Setup was invalid, arms were not matched, the treatment did not reach the arms (`treatment_not_exposed`), the design changed after registration, a guardrail is unknown, or an A/A on the same scope failed. No behavioural claim; fix and register a new study |
| **preliminary** | Fewer known pairs than the sample floor or than the power check needs, or a `pilot` (always capped here). "Preliminary, not a result": register a new, larger study, or stop |
| **no_effect** | The interval includes zero |
| **reject** | A guardrail failed, or the whole interval lies below `min_effect` (below zero: treatment worse) |
| **promote** | The interval's lower bound is above zero, the mean is at least `min_effect` and every guardrail passes. Goes on to integration and held-out |
| **no_effect** | Otherwise: a gain, but smaller than the pre-registered `min_effect` |

The first rule that applies wins, in this order (an integration uses the
no-harm rule in section 3). The matching A/A is a gate
(it must exist, and one whose interval excludes zero blocks its scope); it sets
no band on the mean. `improveloop.study.verdict` computes it; never pick a
decision by hand.

Report the paired table (recovered, regressed, unchanged, unknown), both
denominators, censored counts per arm, guardrails, cost (known total plus
count of unknowns) and power (`pairs_required`, its A/A). Detail:
[decision rules](references/decision-rules.md).

**The official verdict stands.** It is logged once no pair is pending (every
run has a record or an ended job). Earlier, `improveloop study verdict` prints
an `INTERIM` result that is not logged as the verdict and cannot be cited.
Afterwards it rechecks the official verdict: a different result prints
`MISMATCH` and exits 1. Report a mismatch; never replace the verdict or cite a
later one. A verdict logged under an earlier rule (before 2026-12-01, with the
A/A band) keeps its decision; the recheck compares its evidence only. To use
the current rule, register a fresh study. Only official verdicts can be
promoted. The one exception: after a recorded setup rerun (run-study, section
4) the next official verdict supersedes the old one and names it; cite that one.

## 2. Check staleness

A result is stale for promotion when any of these changed since the design:

- **Main moved.** The control revision is no longer current main.
- **Evaluator changed.** A check result's `evaluator_version` or
  `record_sha256` no longer matches. Regrading old runs is labelled as such and
  is not new behavioural evidence.
- **Overlap.** Another promoted change touched the same lever or files.

## 3. Integration: a no-harm check on current main

Since 2026-12-01 the A/B proves the gain on its target cases; integration only
checks for harm on the whole parent cohort, and for interactions between
winners. Re-proving a diluted gain there would need about 1,200 pairs.

- Rebase on current main; rerun `check_change` and the product's tests.
- Register `kind: integration` on the original (root) scenarios: `integrates`
  lists the promoted A/Bs, `levers` names their levers, `delta` is exactly the
  union of their deltas, `harm_margin` is the largest loss you accept, and
  `min_effect` is the diluted gain you expect across the cohort (0 if none).
- `study run` refuses it before spend unless each listed study has an official
  `promote` A/B verdict on this revision and grader version, the delta is the
  union with no conflicting key, a matching A/A exists and the plan is powered
  (`improveloop power --study AA --harm-margin H --min-effect D`).
- Rule `no-harm-v1`, after the usual inconclusive and preliminary tests:
  **reject** if a guardrail fails or the whole interval is below zero;
  **promote** if the lower bound is above `-harm_margin`; otherwise
  **no_effect** ("could not rule out a loss larger than harm_margin").
- Bundle winners that could interact in one integration. A change that wins
  alone but fails here is not promoted. Detail:
  [decision rules](references/decision-rules.md#integration-the-no-harm-rule).

## 4. Held-out confirmation

Copy the promoted integration's design; change only these fields:
```yaml
confirms: orders-int-1   # integrates, levers, delta, base_config, primary as in it
scenarios: [{id: held-07, version: 1}]         # split heldout, never read or run
parent_scenarios: [{id: held-07, version: 1}]  # = scenarios; own study_id, harm_margin, min_effect
```
It borrows the integration's A/A (one on held-out cases would spend them), uses
`no-harm-v1` and is refused before spend otherwise. Keep failed confirmations; a
result that guides an edit makes those cases dev ([detail](../../docs/study-design.md#held-out-confirmation)).

## 5. Promotion record and approval

A person decides promotion, unless they delegated it in writing (who, when,
scope); quote the delegation in the record. The record holds: study id,
decision, candidate and main revisions tested, design hash, metric and
guardrail tables with both denominators, integration and held-out results,
spend (known total plus unknown count), approver and date.
Write it with `improveloop.study.promote(...)`; it needs a promote integration
verdict on the current revision, and records its A/B studies and any cited
held-out confirmation (add a later one with `confirm_promotion`).

Merge only after approval and by the repository's own rules. Keep accepted,
merged and deployed revisions distinct.

## 6. Log every result

Write a findings entry (`Store.add_finding`) for every study: promote, reject,
no_effect, inconclusive and preliminary. Negative results stop the next agent from
repeating them. Template: [findings log entry](references/log-entry.md).
Rejected code is not merged; its evidence is kept.

## 7. Repeat

Run a fresh census on the new main ([failure-census](../failure-census/SKILL.md))
and pick the next round with [improve-loop](../improve-loop/SKILL.md).
