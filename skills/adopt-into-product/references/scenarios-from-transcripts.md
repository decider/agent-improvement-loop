# Scenarios from real transcripts

Real transcripts show what users actually ask and where the product actually
fails. Invented cases tend to test what the author already expected.

## Choose transcripts

- Get permission to use them. Remove names, contact details, account numbers and
  anything else that identifies a person. Keep only what the scenario needs.
- Pick a mix: ordinary successes, known failures, rare but costly cases, and
  cases where a change should make no difference.
- Prefer several transcripts per kind of task over one of each; one case per
  family cannot tell variance from a real difference.

## Turn a transcript into a scenario

1. **Start state.** Every fact the environment holds at the start (records,
   accounts, inventory, permissions), as data the product can load.
2. **User.** The goal and the facts the user knows. For multi-turn cases, a
   simulated user script or policy. The simulated user is protected.
3. **Success.** Observable checks on the end state and, if needed, on events
   (for example "no record other than the target changed"). Decide them from
   the task, not from what the product happened to do.
4. **Invariants.** What must never happen in this scenario.
5. **Id, version, tags.** A new version whenever the scenario changes; old
   results keep the old version.

Check that each scenario is achievable: a person, or a scripted run, can reach
success with the product's tools.

## Split dev and held-out

- Split by family (kind of task), not by seed, so held-out tests transfer.
- Decide the split before anyone reviews outcomes, and record it.
- Held-out scenarios are protected. The research agent never opens them while
  editing a candidate. Each held-out run is recorded in the held-out ledger.

## Grow the set

When the census finds a failure no scenario covers, capture a new scenario from
the transcript that showed it, give it a version, and decide its split before
running it. Keep solved scenarios as regression cases.

## Benchmarks with fixed tasks

When the cases come from a benchmark rather than transcripts, keep its tasks as
scenarios and use its own train/test split if it has one (train is dev, test is
held out), decided before any run. If that split is not by family, keep it
anyway and tag each scenario with a `family:` tag, so reviews can still compare
families. `products/tau2_retail/` does this.
