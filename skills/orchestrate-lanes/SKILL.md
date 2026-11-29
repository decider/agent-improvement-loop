---
name: orchestrate-lanes
description: "Orchestrate parallel studies or build lanes with sub-agents or sibling sessions. One lead, self-contained briefs, shared budget, reports that list what was not done."
---

# Orchestrate lanes

**Result:** several studies or build lanes run in parallel under one lead, one
budget and one queue. Every lane returns a report with evidence and a list of
what it did not do. The lead integrates, decides what goes to the person and
keeps the shared record current.

Use it only when work really needs several agents. Skills and loop steps do not
each need their own agent.

## Rules

1. **One lead.** The lead owns the person's goal, priorities, the shared budget,
   integration and every question to the person. Lanes do not promote, merge or
   change budgets.
2. **Self-contained briefs.** A lane gets a written brief, never a long
   conversation. Template: [brief and report](references/brief-and-report.md).
3. **One writer per file.** Each lane owns named paths in its own worktree,
   branch or sibling session. Lanes commit locally; the lead integrates.
4. **Protected paths stay protected.** No lane edits graders, datasets, held-out
   cases, simulated users, budgets, model pins or the levers file.
5. **Shared budget, one queue.** All runs go through `improveloop.queue` on one
   ledger. Each lane gets a reservation. Unknown costs stay reserved.
6. **Reports list what was not done**, and why. A report is a lead until the
   lead has checked its evidence.
7. **Unknown is never zero.** Spend, counts and outcomes a lane did not observe
   are reported as unknown.

## Choose the work for each lane

- Run in parallel only what is independent: studies on different clusters or
  levers, build lanes on separate modules.
- A study whose hypothesis depends on another study's result waits for that
  decision, not for an early score.
- Two studies on the same lever or files will interact. Run them in sequence,
  or plan a combined integration test before promoting either.
- Add a lane when there is ready, independent work and budget for it. There is
  no fixed number.

## Write the brief

Each brief states: the goal, the decision it changes, inputs (exact revisions,
run ids, design ids), allowed paths, paths not to touch, budget and deadline,
the cheapest valid test, what "done" looks like, and the report format. Write
the person's standing rules and corrections into the brief, with dates, so a
replacement lane can continue.

## Run the lanes

- **Sub-agents in one session:** use the host's task tools and separate
  worktrees. Exchange file paths, commit ids and run ids, not pasted output.
- **Sibling sessions:** use one shared coordination file or branch with one file
  per lane for briefs and reports. The lead reads reports and answers decisions.
- Check a lane's live status before waking or redispatching it. A timeout does
  not mean a lane, a commit or a job failed; check the commit or job id first.
- Carry every correction from the person to every affected lane, in writing,
  the same turn.
- Keep helper cost in proportion: one bounded question, a stop condition, and
  close the lane once it reports.
- Before promising work will continue after this turn ends, confirm something
  that outlives the turn is running it (a queue job, a scheduled session), and
  say what it is.

## Integrate

1. Read each report; check its evidence (diffs, tests, run ids, records).
2. Merge lane branches in dependency order; run the full test suite after each.
3. For studies, apply [decide-and-integrate](../decide-and-integrate/SKILL.md)
   to each; run combined integration tests where changes could interact.
4. Collect every "not done" item into the shared record with an owner or a
   decision to drop it.
5. Report to the person: what landed, what did not, spend (known plus unknown),
   and decisions they need to make.
