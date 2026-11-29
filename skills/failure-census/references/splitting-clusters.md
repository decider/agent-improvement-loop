# Splitting clusters

A cluster is useful only if one fix could address all of it. Split whenever
members would need different interventions.

| Evidence to inspect | Useful distinctions |
|---|---|
| The fact the agent needed | Known false against unknown; absent against present but ignored |
| Where the fact went missing | Never available; available but not passed in; dropped at a handoff; truncated |
| Actor, tool and arguments | Wrong tool against right tool with wrong arguments; wrong object against right object without permission |
| Order of steps | Missing prerequisite step against right steps in the wrong order |
| What the agent received | Absent, stale, contradictory or conditional facts against current facts not followed |
| Code after the model | Good output rejected against bad output accepted |
| Who decided | Router chose wrong agent against specialist acted wrongly |

## How to split

1. List each member's quotes side by side.
2. Ask what the smallest fix would be for each member.
3. Group members that share a fix; give each group its own id under the parent
   (for example `handoff.dropped-constraint` and `handoff.wrong-recipient`).
4. Report each subgroup's count with its share of the cohort and its share of
   the parent cluster.

## Cautions

- An error message or tool name is a starting label, not a cause.
- Do not invent a parser for one study; improve the record or the review packet
  so the evidence is there next time.
- Keep explicit empty results (the tool said "none") apart from missing results.
- A constructed example is not evidence that a mechanism is common; count it in
  the cohort first.
