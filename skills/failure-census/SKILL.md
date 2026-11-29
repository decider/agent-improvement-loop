---
name: failure-census
description: "Failure census of a frozen cohort. One first blocker per run, both denominators, causes backed by verbatim quotes, three cause classes, split clusters."
---

# Failure census

**Result:** a frozen census table. For each cluster: its count over all runs,
its count over runs that reached its stage, its cause classes, representative
quotes and contrasting successes. Rows add up to the cohort size.

Use it after [review-runs](../review-runs/SKILL.md) and at the start of every
round. Store it through the failure census in `improveloop.study`.
Commands: `improveloop census register SPEC.yaml --root runs/`, then
`improveloop census run SPEC.yaml --root runs/ --causes CAUSES.yaml`.

## 1. Freeze the cohort

Before classifying, write down: product revision, scenario ids and versions,
seeds, config, routes, limits and the list of run ids. Do not add or drop runs
after seeing them. A cohort mixing revisions or starting states is labelled as
mixed; its rates are not a product rate.

## 2. Freeze the rubric

Write and version the rubric (rubric v1) before counting:

- the stages, in the order the product moves through them;
- the cluster definitions, each with an example and a counterexample;
- the first-blocker rule (earliest stage where the run went wrong);
- the counting unit (normally one run);
- the three cause classes below.

When several reviewers share the work, calibrate on three to five shared runs
first, including a success, and reconcile disagreements against the evidence.
Template: [rubric template](references/rubric-template.md).

## 3. Partition every run

Every run lands in exactly one row:

| Row | Source |
|---|---|
| Invalid setup | `stop_reason: refused_before_start` |
| Censored | step, cost or time limit; operator stop |
| Unknown | `error`, `unknown`, or evidence missing for the judgment |
| Success | Outcome checks pass |
| Failure, first blocker = cluster X | One cluster per failed run |

Only known failures get a first blocker. Later problems in the same run go in a
separate multi-label **downstream** view, which does not sum to 100%.

## 4. Report both denominators

For each cluster give the share of all runs and the share of runs that reached
its stage. Example: "handoff dropped the constraint: 9 of 60 runs (15%); 9 of 22
runs that reached a handoff (41%)." Show censored, invalid and unknown counts
beside the table.

## 5. Name the cause, with a verbatim quote

For each failure that is an agent's choice, assign one class and quote the
event that shows it:

- **(a) Missing input.** The needed fact was absent or misleading in what the
  agent received. Quote the input. Never assign (a) before reading the actual
  input of that run.
- **(b) Saw it and chose worse.** The fact was there; the agent acted against
  it. Quote both the fact and the action. More facts will not fix this; look at
  tool contracts, formats, post-processing or orchestration.
- **(c) Reasonable choice.** Given what it had, the choice was defensible. No
  agent change is due; the scenario or grader owner may need the evidence.

Failures that are not choices (tool error, crash, environment fault) are labelled
as such. Re-rate on new evidence and keep the correction with a new rubric
version; never overwrite the original label.

## 6. Split clusters

Split a cluster whenever its members would need different fixes. Common splits:
known false against unknown; absent fact against present but ignored; wrong
object against right object without permission; missing step against wrong
order; dropped at handoff against never known. See
[splitting clusters](references/splitting-clusters.md).

## 7. Hand on

Give [write-hypothesis](../write-hypothesis/SKILL.md) the table, two or three
representative failures per cluster with event citations, contrasting successes,
unknown counts and a ranking by frequency, likely recovery, impact and cost of
testing. Frequency is not the gain a fix will deliver.

## Rules

- Unknown is never zero and never a failure.
- Censored runs are not failures; invalid setup is not behaviour.
- No quote, no cause class.
- A model may help classify, but its family must differ from the product
  agents', and its labels are checked against the quotes.
