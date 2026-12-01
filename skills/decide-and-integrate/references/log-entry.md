# Findings log entry

One entry per study in `findings.jsonl` (`Store.add_finding`). The log is
append-only: corrections are new entries that cite the one they correct.

```text
date:
study_id; design hash; round id
question:
cluster targeted (counts, both denominators):
change: lever id, candidate revision, diff hash
decision: inconclusive | preliminary | no_effect | reject | promote
evidence:
  pairs: recovered / regressed / unchanged / unknown
  primary metric per arm, with denominators
  guardrails per arm against tolerance
  censored / invalid / unknown counts per arm
  integration (no-harm) on main revision X: studies integrated, harm_margin,
    interval, decision (if promoted)
  held-out result (if run)
spend: known total, count of unknown costs
approver: person, or written delegation quoted (promote only)
limitations: what this does not show
next step: the next hypothesis, state or owner hand-off
```

Write it in plain language. Lead with the decision. Keep raw records out of the
entry; cite run ids and hashes.
