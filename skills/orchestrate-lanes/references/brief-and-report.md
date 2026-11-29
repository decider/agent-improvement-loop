# Lane brief and lane report

## Brief

```text
lane: <id>
goal: one or two sentences
decision it changes:
inputs: revisions, run ids, design ids, files to read first
allowed paths (this lane is the only writer):
do not touch: protected paths, other lanes' paths, shared interfaces
cheapest valid test:
budget: model spend reservation, run count, wall-clock deadline
done when: observable condition (tests pass, design written, study decided)
standing rules from the person (dated):
report: format below, delivered by <channel>
```

## Report

```text
lane: <id>; branch and commit(s)
done: what changed or was learned, including negative results
evidence: files, tests run and their outcome, run ids, record hashes
not done: each item and why (blocked, out of scope, out of budget, failed)
open questions for the lead:
spend: known total, count of unknown costs, reservations still open
next step:
```

## Lessons that produced these rules

| What went wrong | Rule |
|---|---|
| Two lanes edited one shared file and their work conflicted | One writer per file; one file per lane for reports |
| A lane reported a cost from the wrong source, ten times too high | The lead checks a number at its source before repeating it |
| A correction reached only some lanes | Write corrections into every affected brief the same turn |
| A comparison with one run per arm was read as a result | State the sample floor in the brief; below it a result is a lead |
| A lane built a side tool beside the maintained engine | Missing capability goes into the engine module, in its own small change |
| A draft run that skipped most tests was reported as passing | Report which checks ran; missing evidence is never "pass" |
| The lead did deep work and stopped answering lanes | The lead routes, answers and integrates; long work goes to a lane |
| A script was edited while a background copy was running it | Never edit what a running job uses; copy it first |
