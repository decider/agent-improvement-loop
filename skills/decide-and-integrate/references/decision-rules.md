# Decision rules

The five decisions are computed by `improveloop.study.verdict`. This page
explains them.

## Before reading results

Re-read the design: primary metric, minimum useful effect, guardrails and their
tolerances, hard invariants, floor, expansion rule, approver. Decide by those,
not by what looks interesting now.

## Order of checks

`improveloop.study.verdict` applies these in order to an A/B; the first that
applies wins. An integration uses the no-harm rule below.

1. **inconclusive.** Invalid setup, unmatched arms, the treatment did not reach
   the arms, the design changed after registration, an unknown guardrail, no
   matching A/A, or a failed A/A on the same scope (the harness is not
   trustworthy there). Fix the cause and register a new study.
2. **preliminary.** Fewer known pairs than the floor, or than the power check
   needs from the matching A/A (`pairs_required`), or any `pilot`. Register a
   new, larger study, or stop and log it.
3. **no_effect.** The interval includes zero.
4. **reject.** A guardrail failed (a hard invariant breach always counts), or
   the whole interval lies below `min_effect` (below zero: treatment worse; the
   data rule out a gain worth having).
5. **promote.** The interval's lower bound is above zero, the mean is at least
   `min_effect` and every guardrail passes. Promotion still needs the
   no-harm integration on current main, held-out confirmation and a person's
   approval.
6. **no_effect.** Otherwise: a positive gain below `min_effect`, the smallest
   gain worth having.

The A/A sets no band on the A/B mean: the paired interval already carries the
noise. Until 2026-12-01 the mean also had to clear the A/A interval's edge,
which counted the noise twice (round 2, `docs/round-2.md`).

## Integration: the no-harm rule

Since 2026-12-01 (`decision_rule: no-harm-v1`). The A/B proves the gain on its
targets; integration checks the bundled winners for harm on the whole parent
cohort and for interactions between them.

1. **inconclusive** and **preliminary** as above: it still needs a matching
   A/A for its scenarios and revision, a failed A/A blocks it, and fewer known
   pairs than the power check needs is preliminary. A study it `integrates`
   that is not a promoted A/B on this revision and grader version, or a delta
   that is not the union of theirs, is refused before spend and inconclusive
   at verdict time.
2. **reject.** A guardrail failed, or the whole interval lies below zero: the
   bundle hurts.
3. **promote.** The interval's lower bound is above `-harm_margin`, and every
   guardrail passes. The interval may include zero.
4. **no_effect.** Otherwise: "could not rule out a loss larger than
   harm_margin". Run a larger integration, or split the bundle to find the
   change that costs.

`min_effect` here is the diluted gain expected across the cohort (0 or more);
it sizes the study only: `n = ((1.96 + 0.84) * s / (harm_margin +
min_effect))^2`. `improveloop calibrate AA --harm-margin H` replays this rule:
a true loss of `harm_margin` passes about 2.5-4% of the time, a true gain of
`min_effect` about 85-90% at the planned pairs (`docs/study-design.md`).

Integrations registered before 2026-12-01 (no `harm_margin`) keep the A/B rule.

## Integrity

- Only an A/A whose verdict was logged before the A/B was registered backs it.
- The official verdict is logged only once no pair is pending; earlier results
  are interim and cannot be cited.
- The official verdict stands; a recheck that differs is a mismatch
  to report, never a replacement. Only a recorded setup rerun leads to a new
  official verdict, which names the verdict it supersedes.
- `improveloop calibrate AA` shows how often this rule promotes at zero effect
  and how often it detects a given effect at a given number of pairs. At a true
  effect of exactly `min_effect` the mean test passes about half the time.

## Reading the numbers

- Show individual pair outcomes when the sample is small, not only a mean.
- Censored runs are reported per arm, never as failures. A big difference in
  censoring between arms is a finding in itself (the change may make runs
  longer or costlier).
- Unknown outcomes and unknown costs are listed with counts; they never become
  zero or failure.
- A plan-level or step-level gain is not an end-to-end gain. Confirm on full
  runs before claiming outcome benefit.
- A single noncritical guardrail miss in a small pilot calls for inspection and
  more evidence, not automatic rejection; a hard invariant breach always rejects.

## Promising but not proven

Keep useful candidates with their status: "no observed benefit", "promising,
guardrail unresolved", "invalid setup", "validated for the stated scope". An
unchanged promising candidate can get a new, newly registered study; never
rewrite the earlier verdict.
