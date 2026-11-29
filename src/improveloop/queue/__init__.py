"""Job queue, budget and worker identity for running products through the loop.

    queue = Queue(root / "queue.sqlite")
    queue.create_campaign("study-1", max_usd=30.0, max_calls=2000)
    queue.submit(key=..., campaign="study-1", request=req, index=entry, source_dir=product_dir)
    run_workers(queue, store, product, workers=4)          # improveloop.execute
"""

from .budget import ZERO, Amounts, UnboundedCost, is_paid, usage_of, worst_case
from .identity import WorkerIdentity, current_worker, process_start_identity
from .jobs import (
    BudgetError,
    Campaign,
    CancelledBeforeStart,
    ClaimRejected,
    Job,
    NoEvidence,
    Queue,
    QueueError,
    SourceChanged,
    SubmissionConflict,
)
from .source import source_sha256

__all__ = [
    "ZERO", "Amounts", "BudgetError", "Campaign", "CancelledBeforeStart", "ClaimRejected", "Job",
    "NoEvidence", "Queue", "QueueError", "SourceChanged", "SubmissionConflict", "UnboundedCost",
    "WorkerIdentity", "current_worker", "is_paid", "process_start_identity", "source_sha256",
    "usage_of", "worst_case",
]
