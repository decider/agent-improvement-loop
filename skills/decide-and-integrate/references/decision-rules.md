# Decision rules

The five decisions are computed by `improveloop.study.verdict`. This page
explains them.

## Before reading results

Re-read the design: primary metric, minimum useful effect, guardrails and their
tolerances, hard invariants, floor, expansion rule, approver. Decide by those,
not by what looks interesting now.

## Order of checks

`improveloop.study.verdict` applies these in order; the first that applies wins.

1. **inconclusive.** Invalid setup, unmatched arms, the treatment did not reach
   the arms, the design changed after registration, an unknown guardrail, or a
   failed A/A on the same scope. Fix the cause and register a new study.
2. **preliminary.** Fewer known pairs than the floor, or than the power check
   needs from the matching A/A (`pairs_required`), `min_effect` inside the A/A
   noise band, or any `pilot`. Register a new, larger study, or stop and log it.
3. **no_effect.** The interval includes zero, or the mean is inside the A/A
   noise band.
4. **reject.** A guardrail failed (a hard invariant breach always counts), the
   mean is below zero, or the whole interval lies below `min_effect` (the data
   rule out a gain worth having).
5. **promote.** Otherwise: a real, useful gain with every guardrail holding.
   Promotion still needs the integration test on current main, held-out
   confirmation and a person's approval.

## Integrity

- Only an A/A whose verdict was logged before the A/B was registered backs it.
- The official verdict is logged only once no pair is pending; earlier results
  are interim and cannot be cited.
- The official verdict stands; a recheck that differs is a mismatch
  to report, never a replacement.
- `improveloop calibrate AA` shows how often this rule promotes at zero effect
  and how often it detects a given effect at a given number of pairs.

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
