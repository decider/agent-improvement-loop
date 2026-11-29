# Reading run records

## Boundaries where a run can go wrong

Trace one run through these boundaries and name the first that failed.

| Boundary | What to compare | Signs |
|---|---|---|
| Input | What the agent needed against what it received (system text, context, earlier messages, tool results) | Fact absent, stale, contradictory or buried; wrong units; missing tool |
| Choice | Facts it had against the action it took | Right fact present, worse action taken; repeated loops; early stop |
| Tool call | Arguments against the tool contract | Wrong tool, wrong argument, malformed call, missing prerequisite call |
| Tool result | What the tool returned against what was true | Error, empty result, misleading success, result the agent could not parse |
| Handoff | What one agent knew against what the next received | Dropped goal, dropped constraint, wrong recipient, handoff loop |
| Post-processing | Model output against what code after the model did with it | Valid output rejected, invalid output accepted, silent truncation |
| Environment | Expected state change against `end_state` | State did not change, changed twice, changed the wrong object |

Use the earliest one. Later problems are downstream symptoms; note them
separately, they do not get their own first blocker.

## Multi-agent records

- Build a short timeline per agent from `record.history(agent_id)`.
- For each handoff, list what the sender knew that mattered and check the
  receiver's first messages for it.
- Check who decided. A specialist may act well on a bad routing decision; the
  failure belongs to the router.
- Look for agents waiting on each other, or two agents doing the same work.

## Pairs and contrasts

- Read a success and a failure from the same scenario and seed where possible.
  The first differing event is a strong candidate for the cause.
- Same seed does not guarantee the same model sample. Treat a pair as a
  contrast, not a controlled experiment.

## What a record cannot tell you

- Hidden model reasoning. Only exposed text is evidence, and only of what was
  written.
- Anything listed in `missing_evidence`.
- Whether a censored run would have succeeded with more steps, money or time.

Write these down as unknowns rather than guessing.

## Common mistakes

- Blaming the model before reading the exact input it received.
- Counting a limit hit as a failure.
- Citing a summary written by another reviewer instead of the event itself.
- Reading only failures; successes test the explanation.
