"""Workers that claim queued jobs, run them through the product boundary, store the
records and settle the budget.

A product that raises (or returns a record that does not match the request)
leaves its job unknown with the error logged. Nothing is retried automatically:
an operator reconciles the job with completion evidence or leaves it unknown.
"""

from __future__ import annotations

import logging
import threading
import time
from dataclasses import dataclass

from .boundary import Product
from .integrity import check_record
from .queue import (
    CancelledBeforeStart,
    QueueError,
    Queue,
    SourceChanged,
    WorkerIdentity,
    current_worker,
    is_paid,
    usage_of,
)
from .records import RunRecord
from .store import Store

log = logging.getLogger(__name__)


@dataclass(frozen=True)
class Outcome:
    """What happened to one claimed job."""

    job_id: str
    run_id: str
    state: str
    exposure: str
    error: str | None = None


class Worker:
    """One worker. Several may share a queue, store and product, each in its own thread."""

    def __init__(self, queue: Queue, store: Store, product: Product, *, campaign: str | None = None,
                 worker_id: str | None = None, store_lock: threading.Lock | None = None):
        self.queue, self.store, self.product, self.campaign = queue, store, product, campaign
        self.identity: WorkerIdentity = current_worker(worker_id, identity_of=queue.identity_of)
        self.store_lock = store_lock or threading.Lock()

    def _outcome(self, job_id: str, error: str | None = None) -> Outcome:
        job = self.queue.job(job_id)
        return Outcome(job.id, job.run_id, job.state, job.exposure, error or job.error)

    def run_once(self) -> Outcome | None:
        """Claim, run and settle one job. Returns None when no queued job fits the budget."""
        job = self.queue.claim(self.identity, campaign=self.campaign)
        if job is None:
            return None
        token = job.claim_token or ""
        try:
            job = self.queue.start(job.id, self.identity, token)
        except (SourceChanged, CancelledBeforeStart) as exc:
            log.warning("job %s not started: %s", job.id, exc)
            return self._outcome(job.id, str(exc))
        try:
            record = self.product.run(job.request)
            if not isinstance(record, RunRecord):
                raise TypeError(f"product returned {type(record).__name__}, not RunRecord")
            if record.run_id != job.run_id or record.scenario != job.request.scenario:
                raise ValueError(f"record {record.run_id} does not match request {job.run_id}")
            if problems := check_record(record):
                raise ValueError(f"record {record.run_id} fails integrity checks: {'; '.join(problems)}")
            with self.store_lock:
                self.store.put_record(record)
                if job.run_id not in {e.run_id for e in self.store.index(job.index.study_id)}:
                    self.store.add_index(job.index)  # plan() may have written it already
        except Exception as exc:  # noqa: BLE001 - any failure leaves the job unknown, never retried
            error = f"{type(exc).__name__}: {exc}"
            log.error("job %s (run %s) is unknown: %s", job.id, job.run_id, error)
            self.queue.fail_unknown(job.id, self.identity, token, error=error)
            return self._outcome(job.id, error)
        try:
            self.queue.finish(job.id, self.identity, token, record_sha256=record.record_sha256(),
                              usage=usage_of(record, paid=is_paid(job.request)))
        except QueueError as exc:  # the claim was lost meanwhile; the stored record is the evidence
            log.error("job %s finished but could not settle: %s", job.id, exc)
            return self._outcome(job.id, str(exc))
        return self._outcome(job.id)

    def run_until_idle(self, *, poll_s: float = 0.05) -> list[Outcome]:
        """Run jobs until none fits and no other worker holds one that could free budget.

        A job held by a worker process that has died is marked unknown (``Queue.reconcile_lost``)
        rather than waited on forever; it keeps its reservation and is never requeued."""
        outcomes: list[Outcome] = []
        while True:
            outcome = self.run_once()
            if outcome is not None:
                outcomes.append(outcome)
            elif self.queue.active_count(campaign=self.campaign) == 0:
                return outcomes
            elif self.queue.reconcile_lost():
                continue
            else:
                time.sleep(poll_s)


def run_workers(queue: Queue, store: Store, product: Product, *, workers: int = 1,
                campaign: str | None = None, poll_s: float = 0.05) -> list[Outcome]:
    """Run ``workers`` threads until the queue is idle; return every outcome."""
    if workers < 1:
        raise ValueError("workers must be at least 1")
    lock = threading.Lock()
    results: list[Outcome] = []
    errors: list[BaseException] = []

    def loop(n: int) -> None:
        try:
            worker = Worker(queue, store, product, campaign=campaign, store_lock=lock)
            results.extend(worker.run_until_idle(poll_s=poll_s))
        except BaseException as exc:  # surfaced after join
            errors.append(exc)

    threads = [threading.Thread(target=loop, args=(n,), name=f"improveloop-worker-{n}") for n in range(workers)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    if errors:
        raise errors[0]
    return results
