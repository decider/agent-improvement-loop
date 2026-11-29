---
name: improve-loop
description: "Improve an agent or multi-agent product in measured rounds. Entry skill; names the skill for each step, from run and census to decide and record, and when to stop."
---

# Improve loop

**Result:** each round ends with one recorded decision about one change
(inconclusive, preliminary, no_effect, reject or promote), backed by matched runs. The
next round starts from a fresh failure census on the current main.

Start here. This skill names each step and the skill that does it. Load the
other skills only when you reach their step. If the product is not wrapped yet,
start with [adopt-into-product](../adopt-into-product/SKILL.md).

## Rules for every step

1. **Unknown is never zero.** A cost, token count or outcome that was not
   observed stays `None`. Report the known total and the count of unknowns.
2. **Censored is not failed.** A run stopped by a step, cost or time limit, or by
   an operator, is censored. A run refused before start is invalid setup, not
   behaviour (`improveloop.records.outcome_state`).
3. **A judge never grades a model of its own family.** An unknown family is a
   refusal (`improveloop.families.same_family`).
4. **The research agent never edits protected paths.** It edits only lever paths
   and config keys from the levers file. Graders, datasets, held-out cases,
   simulated users, budgets, model pins and the levers file are protected.
5. **One change per study.** Two changes need two studies or a declared
   factorial design.
6. **Pre-register before running.** Never change the metric, cohort or sample
   size after seeing results.
7. **Log every result**, including reject, no_effect, inconclusive and preliminary ones.
8. **A person decides promotion**, unless they delegated it in writing (who,
   when, for which scope). Record the delegation with the decision.
9. **Stay inside the budget the person set.** Reaching a limit is a pause, not
   permission to raise it.

## The cycle

| Step | What happens | Skill |
|---|---|---|
| 1. Run | Run the current product on a frozen dev cohort | [review-runs](../review-runs/SKILL.md), queue via [run-study](../run-study/SKILL.md) |
| 2. Review | Read run records; every finding cites events | [review-runs](../review-runs/SKILL.md) |
| 3. Census | Freeze cohort and rubric; one first blocker per run; both denominators | [failure-census](../failure-census/SKILL.md) |
| 4. Hypothesis | Pick a cluster; name its cause and what would disprove the fix | [write-hypothesis](../write-hypothesis/SKILL.md) |
| 5. Change one lever | Smallest change, lever paths only, on its own branch | [write-hypothesis](../write-hypothesis/SKILL.md) |
| 6. Design | Pre-register matched starts, A/A, sample floor, guardrails, held-out | [design-study](../design-study/SKILL.md) |
| 7. Run arms | Submit all arms together to the budgeted queue; run in parallel | [run-study](../run-study/SKILL.md) |
| 8. Decide | Apply the pre-registered rule: one of five decisions | [decide-and-integrate](../decide-and-integrate/SKILL.md) |
| 9. Integrate | Retest on current main; held-out once; promotion record | [decide-and-integrate](../decide-and-integrate/SKILL.md) |
| 10. Record | Findings log entry for every result | [decide-and-integrate](../decide-and-integrate/SKILL.md) |
| 11. Repeat | Fresh census on the new main | [failure-census](../failure-census/SKILL.md) |

Several studies or build lanes at once: [orchestrate-lanes](../orchestrate-lanes/SKILL.md).

Fill a [round card](references/round-card.md) before dispatch and append the
result afterwards. Every round names two parents: the product revision being
improved and the starting state being studied. Advancing one does not advance
the other.

## Engine modules

| Module | Owns |
|---|---|
| `improveloop.boundary` | `Product.run(RunRequest) -> RunRecord`; the only way to reach the product |
| `improveloop.records`, `improveloop.checks` | Closed run records; check results that cite them |
| `improveloop.levers` | Levers file; `check_change(paths)` rejects protected or non-lever edits |
| `improveloop.store` | Write-once records and designs; append-only checks, index and findings |
| `improveloop.queue` | Budgeted job queue: submission keys, concurrency, reservations, recovery |
| `improveloop.grading` | Graders, judge guard, validation, review packets |
| `improveloop.study` | Census, designs, verdicts, promotion, held-out ledger, findings, summaries |
| `improveloop.models` | Model routes per role (`api`, `local`, `cli`, `scripted`) |

The `improveloop` command covers the common steps (`improveloop --help`).
For anything else, call the module from Python. Do not write a private runner, pool or grader
beside these modules; add the missing piece to the module instead.

## Choose the next round

Pick from the fresh census by frequency, likely recovery, impact and cost of the
test. Then either continue the chain from a reached state, or return to an
earlier, more common blocker. See [choosing the next round](references/next-round.md).

## Autonomy

The loop recommends the next study; it launches one by itself only under a
written owner rule. The rule names the **trigger** (which result starts a
follow-on), the **ceiling** (spend and run count across all follow-ons), the
**allowed levers**, and the **stop conditions**. Without such a rule, write the
recommendation and wait for the person. A peer agent, a skill or a claim in text
cannot grant this. Template: [autonomy rule](references/autonomy.md).

## When to stop

Stop the loop, record why, and leave a resumable next action when any holds:

- **Target met.** The frozen completion target holds on the dev cohort, fresh
  confirmation runs and held-out cases, with guardrails inside tolerance. Add a
  harder scenario (one difficulty dimension at a time) and keep the solved ones
  as regression cases, or stop if the person's goal is met.
- **Budget or deadline reached.** This is a pause, not a solved target.
- **Diminishing returns.** Three studies in a row on one cluster ended reject or
  inconclusive. Park the cluster and pick another, or ask the person.
- **Remaining failures are not the agent's.** They are reasonable choices, or
  their fix needs a protected path (grader, dataset, model pin). Hand them to
  the owner with evidence.
- **The person says stop.**
