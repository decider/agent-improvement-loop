---
name: write-hypothesis
description: "Hypothesis for one failure cluster. Smallest change on one allowed lever, the result that would disprove it; fix data or tool contracts, not prompt hints."
---

# Write a hypothesis

**Result:** a hypothesis card and a candidate branch. The card names one
cluster, its cause, one change on one lever, the predicted effect, the result
that would disprove it and the guardrails at risk. The branch changes only that
lever's paths or config keys.

Use it after [failure-census](../failure-census/SKILL.md). Hand the card to
[design-study](../design-study/SKILL.md).

## 1. Pick the cluster and its cause

Take one cluster or subgroup from the census, with its counts, quotes and cause
class. If the members need different fixes, split first. Write the mechanism in
one sentence: what the agent received, what it did, and why that failed.

## 2. Choose the lever

The allowed levers are the kinds in the levers file (`improveloop.levers`):

| Lever | Changes | Fits cause |
|---|---|---|
| `instructions` | Prompt and policy text | General policy gaps only |
| `context` | Which facts go in, and how they are laid out | (a) missing input |
| `tool_contract` | Tool names, descriptions, schemas, which tools are offered | (a) and (b) |
| `format` | Input encoding and output format | (a) and (b) |
| `post_processing` | Deterministic code after the model | (b), malformed output |
| `model_settings` | Effort, output budget, temperature (never the pinned model) | Truncation, variance |
| `orchestration` | Handoffs, routing, agent roster | Dropped handoffs, wrong agent |
| `cost` | Cache layout, input size | Cost guardrail, no behaviour change intended |

Class (c), reasonable choice, has no agent lever. Report it to the owner of the
scenario or grader instead. A fix that needs a protected path (grader, dataset,
held-out case, simulated user, budget, model pin, levers file) is not yours to
make; hand it to the owner with evidence.

More detail per lever: [lever guide](references/lever-guide.md).

## 3. Fix the data or the contract, not a hint

Prefer making the right action obvious over telling the agent about one case:

- Missing fact: have its owner supply it in context or in the tool result.
- Wrong tool: make names, descriptions and arguments say what each tool is for.
- Bad output slipping through: validate or repair it in code after the model.
- Dropped at handoff: pass the field in the handoff payload.

A case-specific prompt hint adds tokens to every request, overfits the dev
cases, and collides with other hints. Use `instructions` only for a general,
product-neutral rule, and still test it like any other change.

## 4. Make the smallest change

- One mechanism. It may touch several files if they serve one mechanism; say so.
- Work on its own branch from current main.
- Run `LeverManifest.check_change(changed_paths)`; it must return nothing.
  From the shell: `improveloop levers check --levers levers.yaml $(git diff --name-only main)`.
- Run the product's own tests. A failing test is a broken change, not a study.

## 5. Predict and name the disproof

Write these before any run:

- **Target:** which runs should change, and in which direction.
- **Unaffected:** which runs should not change (other clusters, successes).
- **At risk:** what could get worse: other clusters, cost, latency, steps.
- **Disproof:** the result that shows the hypothesis wrong. Example: "If the
  target cluster is not at least 5 matched pairs lower in treatment out of 30,
  or the class (b) quote pattern still appears in most target runs, reject."

## 6. Choose the cheapest valid test

- Changes after the model (`post_processing`) can often be tested by replay of
  saved outputs (`improveloop.boundary.Replayable`), with no model calls.
- Changes to what the model sees need fresh samples at the same starts.
- Long multi-step runs are the last resort; start at the failing state if the
  product can.

## Card

```text
cluster (counts, both denominators):
mechanism (one sentence, with cited events):
lever id and kind; changed paths or config keys; check_change result:
prediction: target / unaffected / at risk:
disproof:
cheapest valid test:
```
