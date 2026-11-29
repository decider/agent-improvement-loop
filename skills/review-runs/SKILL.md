---
name: review-runs
description: "Run the product on scenarios and read run records event by event. Every finding cites event seqs and a verbatim quote; no evidence, no finding."
---

# Review runs

**Result:** a findings list for each run. Each finding names the run, its
outcome state, the event seqs it rests on and a verbatim quote from them.

Use this at the start of a round, after a study to read surprising pairs, and
whenever a number needs explaining. The census
([failure-census](../failure-census/SKILL.md)) counts what this skill finds.

## 1. Run the product

- Reach the product only through `improveloop.boundary.Product.run(RunRequest)`,
  submitted through `improveloop.queue`. Do not loop over scenarios in a script.
  Run a baseline as an A/A study: `improveloop study run aa.yaml --project MODULE --root runs/`.
- Freeze and record the product revision, config (lever values), routes per role
  (`improveloop.models`) and limits before running.
- Review dev scenarios only. Never open held-out records; the held-out ledger in
  `improveloop.study` records any exposure, and an exposed case becomes dev.
- One smoke run checks the setup. It is never evidence for a comparison.

## 2. Read a record in this order

1. **Outcome state.** `stop_reason` fixes it: `known`, `censored`,
   `invalid_setup` or `unknown`. Label censored, invalid and unknown runs as
   such; they are not behavioural failures.
2. **Evidence.** If `evidence_complete` is false, read `missing_evidence`.
   Whatever depends on missing evidence stays unknown.
3. **Existing checks.** `product_checks` and appended check results
   (`improveloop.store.Store.checks(run_id)`). A check counts only if its
   `record_sha256` matches the record.
4. **Events from seq 0.** Follow the goal through messages, tool calls, tool
   results, handoffs and state changes to `end_state`.
5. **Each agent.** For multi-agent products, read `record.history(agent_id)` for
   every agent. Note which agent had which fact when, and what each handoff
   (`kind: handoff`, `data.to`) passed on or dropped.
6. **First divergence.** Find the earliest event after which success was no
   longer reachable. Name its boundary (see the reference).
7. **Contrast.** Read a successful run of the same scenario and find where the
   two first differ.

Details and signs for each boundary: [reading records](references/reading-records.md).

## 3. Write findings

```text
run_id / record_sha256 / outcome_state:
finding: one observable sentence
events: [seq, ...]
quote: "verbatim text from the cited event"
boundary: input | choice | tool call | tool result | handoff | post-processing | environment
cause class (choices only): missing input | saw it and chose worse | reasonable choice
competing explanation and confidence:
```

Rules:

- **No event seq, no finding.** A claim without a citation is a question.
- **Quote verbatim.** Paraphrase belongs in `finding`, never in `quote`.
- **Describe actions, not beliefs.** Write what an agent did and received.
  Reasoning text can suggest a mechanism; actions and state establish behaviour.
- **Unknown stays unknown.** Missing usage, missing reasoning text or a missing
  state field is reported as missing, never filled in.
- **Never edit a record.** Records are write-once. Graders append check results.

## 4. Model reviewers at scale

To read many records with a model, use the review packets in
`improveloop.grading`. The reviewer's model family must differ from every
product agent it reviews; an unknown family is a refusal. Check every quote
mechanically: it must appear verbatim in the cited event. Drop or flag findings
that fail the check. A reviewer's finding is a lead until a person or agent has
checked its evidence. Build a review packet with
`improveloop review --study STUDY --root runs/ --out review/`.

## 5. Hand on

Pass the findings, with run ids and the frozen cohort definition, to
[failure-census](../failure-census/SKILL.md). Keep raw records out of Git; cite
them by run id and hash.
