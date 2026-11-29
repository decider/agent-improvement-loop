# Choosing the next round

## Rank candidate clusters

Rank by four things, and write the ranking down with its evidence:

- **Frequency**, with both denominators: share of all runs and share of runs that
  reached the stage.
- **Likely recovery**: how many failing runs would fully succeed if the fix
  worked. Label this a guess; a first blocker can hide a second one.
- **Impact**: how bad the failure is for the product's users (a hard invariant
  breach outranks a slow answer).
- **Cost of the test**: replay with no model calls is cheapest; fresh samples
  cost more; long multi-step runs cost most.

A cluster's frequency is not the gain a fix will deliver.

## Continue the chain or return

Two good next moves:

- **Continue the chain.** A change let runs get further and exposed a new
  blocker. Save the reached state and study the next change there. Keep the
  parent change and any unconfirmed benefit explicit.
- **Return to an earlier state.** A more common blocker stops most runs before
  the interesting state, or repeated variants on the current branch teach
  little. Compare a new change against current main from that earlier state.

A study at a reached state proves nothing about the steps it skipped. Before
claiming the target is met, run the combined product from the original start.

## Recluster with a transition table

After each study, map each run's old first blocker to its new outcome:

| Old blocker | Unchanged | New downstream blocker | Partial recovery | Full recovery | Regression | Unknown |
|---|---|---|---|---|---|---|

Keep the original cohort size beside it. A downstream failure can become more
common simply because more runs now reach it; its share can rise while its
count falls.

## Keep an honest backlog

Keep a short list of open hypotheses: parent revision, parent state, evidence,
priority and status. If old rates are stale (main moved, scenarios changed),
run a small fresh baseline rather than trusting old ranks. Periodically rerun
the combined product from the original start; individually good changes may not
add up.

## Raise the challenge

When the target holds across root starts, reached states, fresh confirmation and
held-out cases, add a harder scenario. Change one difficulty dimension (longer
task, scarcer resource, more agents, noisier user), check it is achievable,
freeze it, baseline it, and resume the loop. Keep the solved scenarios as a
regression panel.
