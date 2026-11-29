# Round card

Fill the left column before any arm runs. Append results afterwards; never
rewrite what was registered. Link immutable evidence (run ids, record hashes,
study ids) instead of copying it.

| Field | Before dispatch | After |
|---|---|---|
| Identity | Round id, parent round, product revision on main, candidate revision | Revision actually run in each arm |
| Starting state | Root start or reached state; scenario ids and versions; how states were selected | States that failed to load, with reasons |
| Failure | Cluster from the census, counts with both denominators, representative events | Transition table (see next-round reference) |
| Hypothesis | One change on one lever, predicted effect, disconfirming result | Whether the prediction held |
| Comparison | Control, treatment, A/A plan, matched pairs, held-out reserve | Pairs completed per arm; censored and invalid counts |
| Measures | Primary metric with unit and denominator; guardrails with tolerances | Metric table; recovered, regressed, unchanged and unknown pairs |
| Limits | Per-run limits; total budget including expansion, held-out and judges; stopping rule | Spend: known total plus count of unknown costs |
| Decision rule | Minimum useful effect, guardrails, floor; who approves | Decision, approver or written delegation, date |
| Next | — | Next cluster or state, and why |

Record time spent on review, census, design, running and decision too, so the
loop's own throughput can improve. Do not add overlapping parallel durations.
