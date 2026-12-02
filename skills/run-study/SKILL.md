---
name: run-study
description: "Run a pre-registered study through the budgeted queue. Submit arms together, run in parallel, never relaunch on a timeout, capped runs are censored, unknown cost stays unknown."
---

# Run a study

**Result:** every pre-registered run has a closed record, or an explicit reason
it has none. Each record is indexed to its study and arm, graded, and has its
cost known or marked unknown. A short completion report goes to
[decide-and-integrate](../decide-and-integrate/SKILL.md).

## 1. Check before submitting

- The design exists and is frozen: `Store.get_design(study_id)` returns it, and
  its hash is recorded on the round card.
- The candidate revision matches the design. `check_change` is still empty.
- Budget: remaining allowance, minus pending reservations, minus a reserve for
  unknown costs, covers the design's total. If not, stop and ask the person;
  never shrink the sample to fit.
- Power: `improveloop study run` refuses an `ab` or `integration` design with no
  matching A/A or too few planned pairs, and says which A/A to run or how many
  pairs it needs and their cost. Fix the design (a new study id); never weaken
  `min_effect` after seeing the refusal just to get it through.
- Routes per role come from `improveloop.models` and are identical in both arms.

## 2. Run the A/A check first

Submit the A/A pairs, grade them and log the A/A verdict before registering
the A/B: A/A evidence counts only if its verdict was logged first. If the A/A
interval excludes zero (reason `aa_interval_excludes_zero`; there is no
separate tolerance field), stop: the study is invalid until grading or setup is
fixed. Do not run A/B on a pipeline that fails A/A. A clean A/A gives the
per-pair spread for later A/Bs (it sets no band on their mean); size the A/B
with `improveloop power --study AA`.

## 3. Submit all arms together

- Submit through `improveloop.queue`, never a private loop, pool or script.
  `improveloop study run DESIGN.yaml --project MODULE --root runs/ --campaign C --max-usd N`
  submits every arm, runs them in parallel, grades and decides.
- Give each job a stable submission key: study, arm, scenario, seed, replicate.
  Resubmitting the same key attaches to the same job; it never makes a second.
- Submit both arms in one batch, interleaved, so they share load and time.
- Let the queue run jobs in parallel within its ceiling. The queue owns
  concurrency, infrastructure retries, reservations and recovery.
- Index every run with an `IndexEntry` (study, arm, scenario, seed, replicate,
  kind: `aa`, `ab`, `heldout`, `integration` or `baseline`).

## 4. While it runs

- **Never relaunch on a timeout.** A client or polling timeout does not mean the
  job failed. Check the job's status by its submission key. Resubmitting with a
  new key would create a duplicate and bias the sample.
- **Capped runs are censored.** A run that hit `step_limit`, `cost_limit` or
  `time_limit` stays in the data as censored. Never replace it, never count it
  as a failure. If many runs are censored, the limits were wrong: that needs a
  new design, not a top-up.
- **Invalid setup is not behaviour.** A run with `refused_before_start` points to
  a setup fault. Fix it and rerun the whole affected matched set under a new
  submission key, recording why.
- **Errors stay unknown** until a recorded setup rerun. A crash (`error`) is an
  unknown outcome; keep it.
- **Setup rerun.** When a setup fault (an outage, credits run out) crashed runs
  before the product could grade them, fix it, then run
  `improveloop study rerun STUDY --project MODULE --root runs/ --reason TEXT`
  (`--dry-run` first: pairs and worst-case cost, nothing spent).
  - It reruns only pairs where a run has stop reason `error`, incomplete
    evidence and no grade, and the other arm crashed too or completed. Both arms
    rerun under a new replicate; the originals stay in the store and index.
  - Never for censored runs, invalid setup (its rule is above), completed
    runs, a run with no record, or a disappointing result. It needs an official
    verdict, no pending pair and the registered product revision.
  - The `setup_rerun` finding is written before submitting. The next official
    verdict names the rerun and the verdict it supersedes; rechecks use it.
- **Unknown cost stays unknown.** Keep `None`. Report the known total and the
  count of unknown costs. For the budget, treat unknown cost as reserved, never
  as zero.
- **No peeking.** Stop only by the declared stopping rule. Never buy replacement
  runs to undo a disappointing result. `improveloop study verdict` before every
  run has a record or an ended job prints an `INTERIM` result: a peek, never the
  study's verdict, and not citable.

More: [queue operations](references/queue-operations.md).

## 5. Grade

Graders in `improveloop.grading` append `CheckResult`s to each run; they never
edit records. Graders are protected paths: the research agent does not change
them during a study. Every model judge passes the family guard: its family
differs from every product agent's family, and an unknown family is refused.
`improveloop study run` grades with the project's graders after the runs finish.

If a grader defect is found mid-study, keep the original grades. Fixing the
grader is the owner's job; regrading with the new version is labelled as such
and is not new behavioural evidence.

## 6. Completion report

```text
study_id, design hash, revisions run
per arm: runs planned / known / censored / invalid / unknown / missing (with reasons) / superseded
A/A result: decision and interval (does it include zero?), half-width
spend: known total per arm, count of unknown costs, reservations still open
anomalies: duplicates, stuck jobs, setup fixes and setup reruns (id, reason, pairs), grader issues
```

Sample summaries in `improveloop.study` produce the numbers.
Print them with `improveloop summary STUDY --root runs/`.
