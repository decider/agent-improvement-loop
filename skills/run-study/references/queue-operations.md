# Queue operations

The budgeted queue (`improveloop.queue`) is the only way studies run.
`improveloop study run` submits, runs, grades and decides through it; these are
the behaviours a study relies on.

## Submission keys

- One key per planned run: study, arm, scenario, seed, replicate.
- The same key always means the same job. Reusing it recovers the job, its
  record and its reservation.
- A planned rerun (after a setup fix) gets a new replicate number and a written
  reason. The original attempt stays in the index.
- `improveloop study rerun STUDY --reason TEXT` does this for runs that crashed
  before grading: replicate = highest for that scenario and seed + 1, new keys,
  same design, routes and limits. It logs a `setup_rerun` finding first.
- An interrupted rerun resumes under its recorded keys: run the same command
  again. It never makes a second set of jobs.

## Budget and reservations

- Every job reserves its maximum cost (its `max_cost_usd`, or a declared
  estimate) before it starts.
- Settled cost replaces the reservation. If cost is not reported, the
  reservation stays: unknown cost is never released as zero.
- Shared budgets: all lanes and studies draw on one ledger. A new study does not
  reset the allowance.
- If the remaining allowance cannot cover the next job, the queue holds it. That
  is a pause; ask the person before raising any limit.

## Recovery

- After any interruption, reconcile before submitting anything: list jobs by
  key, their status, records written and open reservations.
- A job with no record and no live process is checked by its key, not
  resubmitted under a new one.
- Do not kill processes by name pattern. Stop a specific job through the queue.

## Parallelism

- Independent matched sets run in parallel up to the queue's ceiling.
- Raise the ceiling only after measuring throughput and timeout causes on the
  real workload.
- Agent slots (lanes editing code) and run slots (jobs running the product) are
  separate limits.

## What to keep

Every record, including censored, invalid and errored runs. The index records
which arm and pair each run belongs to. Raw records stay out of Git; cite them
by run id and `record_sha256`.
