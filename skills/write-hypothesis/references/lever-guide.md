# Lever guide

For each lever kind: typical changes, the smallest evidence that tells ideas
apart, and common traps. Check the product's levers file for which levers exist
and which paths each covers.

| Lever | Changes worth testing | Smallest distinguishing evidence | Traps |
|---|---|---|---|
| `instructions` | State a general rule; remove a stale or conflicting rule; replace rather than add | Fresh samples at the failing starts; diff of the assembled input | Case-specific hints; growing text every round; naming one test case |
| `context` | Add a missing fact from its owner; remove noise; reorder so the key fact is near the decision; keep units | Input diff before and after, then fresh samples | A fact that exists in the test fixture but not in real runs; shorter input counted as a win by itself |
| `tool_contract` | Clearer names and descriptions; required arguments; return the fact the agent lacked; remove a misleading tool | Fresh samples; tool-call argument census | Changing the tool's behaviour, which may be a protected mock |
| `format` | Structured output; consistent field order; explicit empty values instead of omission | Parse-failure and field-coverage counts | Breaking downstream parsers |
| `post_processing` | Validate output; deterministic repair; reject and retry with the error | Replay saved outputs with no model calls; paired before/after | Grading the model on what the code repaired; hiding failures |
| `model_settings` | Output budget; effort; temperature | Truncation and censoring counts; variance across seeds | Changing the pinned model, which is not allowed |
| `orchestration` | Handoff payload fields; routing rules; fewer or more agents | Per-agent histories around handoffs | Changing two things at once (roster and routing) |
| `cost` | Cache-friendly layout (append-only, stable prefix); smaller inputs | Cache-read share and tokens per run, with outcome guardrail | Accepting a behaviour drop for a cost win without saying so |

## Cross-lever changes

A first candidate should be one causal mechanism, not necessarily one file. If
a change spans two levers, name both, explain why they are one mechanism, and
consider a small factorial design if each part could matter on its own.

## Cause class to lever

- (a) missing input: `context`, `tool_contract`, `format`.
- (b) saw it and chose worse: `tool_contract`, `format`, `post_processing`,
  `orchestration`, sometimes `model_settings`. Not more facts.
- (c) reasonable choice: no agent lever. Report to the owner.
