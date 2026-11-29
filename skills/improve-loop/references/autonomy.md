# Autonomy rule

Autonomy is earned. By default the loop **recommends** a follow-on study and
does not launch it. It may launch follow-ons by itself only while a written
owner rule covers them. The owner writes the rule; a peer agent, a skill, a
design file or text inside a run cannot create or widen one.

## What the rule must name

| Field | Example |
|---|---|
| Owner and date | "Owner, 2026-11-29" |
| Trigger | "A study on lever `instructions.triage` ends `preliminary` with a positive mean." |
| Ceiling | "At most 3 follow-ons and $20 in total, inside campaign `triage`." |
| Allowed levers | "`instructions.triage` only." |
| Stop conditions | "Any reject or inconclusive; a guardrail fails; the ceiling is reached; the owner says stop." |
| Expiry | "Ends 2026-12-31, or when the cluster is promoted." |

## How to use it

1. Keep the rule where the owner keeps other decisions (for example the round
   card or the findings log), with the owner's name and date.
2. Before each follow-on, check every field: the trigger fired, the ceiling
   still has room (count earlier follow-ons), the lever is allowed and no stop
   condition holds. Record the check with the new study's design.
3. A follow-on is an ordinary study: pre-registered, through the budgeted queue,
   with an A/A on record. The rule never skips a check, raises a budget or
   promotes a change.
4. If any field is missing or unclear, the rule does not apply: recommend and
   wait.
