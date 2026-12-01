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

The first rule that applies wins, in this order. The matching A/A is a gate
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
promoted.

## 2. Check staleness

A result is stale for promotion when any of these changed since the design:

- **Main moved.** The control revision is no longer current main.
- **Evaluator changed.** A check result's `evaluator_version` or
  `record_sha256` no longer matches. Regrading old runs is labelled as such and
  is not new behavioural evidence.
- **Overlap.** Another promoted change touched the same lever or files.

## 3. Integration test on current main

Rebase the candidate on current main. Rerun `check_change` and the product's
tests. Then run a smaller matched comparison: control is current main,
treatment is current main plus the change, on the target cases plus regression
cases. If another recent promotion could interact, include a combined arm. A
change that wins alone but fails here is not promoted.

## 4. Held-out confirmation

Run the frozen candidate once on the reserved held-out scenarios. Record each
exposure in the held-out ledger. Keep failed confirmations. If a held-out result
guides another edit, those cases become dev and new held-out cases are needed.

## 5. Promotion record and approval

A person decides promotion, unless they delegated it in writing (who, when,
scope); quote the delegation in the record. The record holds: study id,
decision, candidate and main revisions tested, design hash, metric and
guardrail tables with both denominators, integration and held-out results,
spend (known total plus unknown count), approver and date.
Write it with `improveloop.study.promote(...)`; it refuses unless an integration
verdict on the current revision decided promote.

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
