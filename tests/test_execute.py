import logging
import subprocess
import sys
import threading
import time
from collections import Counter
from pathlib import Path

import pytest

from improveloop import LeverManifest, RunRecord, RunRequest, ScenarioRef, StateSnapshot
from improveloop.execute import Worker, run_workers
from improveloop.queue import Amounts, Queue
from improveloop.store import Store
from test_queue import SCENARIO, index, record, request


class FakeProduct:
    """In-memory product. Config keys steer it: 'raise', 'wrong_run_id', 'cost' (None = unknown)."""

    name = "fake"

    def __init__(self, delay: float = 0.0):
        self.delay = delay
        self.calls: Counter[str] = Counter()
        self.lock = threading.Lock()
        self.active = 0
        self.peak = 0

    def revision(self) -> str:
        return "fake-1"

    def levers(self) -> LeverManifest:
        return LeverManifest(product=self.name, levers=(), protected=("graders/**",))

    def scenarios(self) -> list[ScenarioRef]:
        return [SCENARIO]

    def run(self, req: RunRequest) -> RunRecord:
        with self.lock:
            self.calls[req.run_id] += 1
            self.active += 1
            self.peak = max(self.peak, self.active)
        try:
            time.sleep(self.delay)
            if req.config.get("raise"):
                raise RuntimeError("product crashed")
            if req.config.get("wrong_run_id"):
                return record(request("someone-else"))
            if req.config.get("bad_snapshot"):
                forged = StateSnapshot(sha256="0" * 64, data={"done": True})
                return record(req).model_copy(update={"end_state": forged})
            return record(req, cost=req.config.get("cost", 0.5), calls=3)
        finally:
            with self.lock:
                self.active -= 1


@pytest.fixture
def env(tmp_path: Path):
    src = tmp_path / "product"
    src.mkdir()
    (src / "agent.py").write_text("PROMPT = 'v1'\n")
    queue = Queue(tmp_path / "queue.sqlite")
    queue.create_campaign("c", max_usd=100.0, max_calls=10_000)
    return queue, Store(tmp_path / "store"), src


def put(queue: Queue, src: Path, run_id: str, *, max_cost: float = 1.0, **config) -> str:
    req = request(run_id, cost=max_cost, config=config)
    return queue.submit(key=f"k-{run_id}", campaign="c", request=req, index=index(run_id), source_dir=src).id


def test_workers_run_store_index_and_settle(env):
    queue, store, src = env
    ids = [put(queue, src, f"r{n}") for n in range(8)]
    product = FakeProduct(delay=0.05)
    outcomes = run_workers(queue, store, product, workers=4)
    assert sorted(o.job_id for o in outcomes) == sorted(ids)
    assert {(o.state, o.exposure) for o in outcomes} == {("finished", "settled")}
    assert product.peak > 1  # really concurrent
    assert set(product.calls.values()) == {1}
    assert sorted(e.run_id for e in store.index("st")) == sorted(f"r{n}" for n in range(8))
    for job in queue.jobs():
        assert job.record_sha256 == store.get_record(job.run_id).record_sha256()
    assert queue.committed("c") == Amounts(4.0, 24)


def test_ceiling_limits_concurrency_and_leaves_unfit_jobs_queued(env):
    queue, store, src = env
    queue.lower_ceilings("c", max_usd=2.0)
    for n in range(5):
        put(queue, src, f"r{n}")  # reserves 1.0, spends 0.5
    product = FakeProduct(delay=0.05)
    outcomes = run_workers(queue, store, product, workers=4)
    assert product.peak <= 2
    # Two fit at once (2 x 1.0 reserved). After both settle at 0.5 each, one more fits
    # (1.0 + 1.0). After it settles, 1.5 is spent and a 1.0 worst case no longer fits.
    assert len(outcomes) == 3
    assert len(queue.jobs(state="queued")) == 2
    assert queue.committed("c").usd == pytest.approx(1.5)


def test_product_error_leaves_job_unknown_with_no_retry(env, caplog):
    queue, store, src = env
    bad = put(queue, src, "bad", **{"raise": True})
    put(queue, src, "good")
    product = FakeProduct()
    with caplog.at_level(logging.ERROR, logger="improveloop.execute"):
        run_workers(queue, store, product, workers=2)
    job = queue.job(bad)
    assert (job.state, job.exposure) == ("unknown", "unknown")
    assert "product crashed" in job.error and "product crashed" in caplog.text
    assert [e["payload"]["error"] for e in queue.events(job_id=bad) if e["kind"] == "worker_error"] == [
        "RuntimeError: product crashed"]
    assert product.calls["bad"] == 1 and not store.has_record("bad")
    assert queue.committed("c") == Amounts(1.5, 13)  # unknown keeps its 1.0 / 10 reservation
    run_workers(queue, store, product, workers=2)  # running again does not retry it
    assert product.calls["bad"] == 1


def test_mismatched_record_is_not_stored_and_job_is_unknown(env):
    queue, store, src = env
    job_id = put(queue, src, "r1", wrong_run_id=True)
    run_workers(queue, store, FakeProduct())
    assert queue.job(job_id).state == "unknown"
    assert not store.has_record("someone-else")


def test_record_whose_snapshot_does_not_hash_to_its_data_is_refused(env):
    queue, store, src = env
    job_id = put(queue, src, "r1", bad_snapshot=True)
    run_workers(queue, store, FakeProduct())
    job = queue.job(job_id)
    assert job.state == "unknown" and "end_state.data does not hash" in job.error
    assert not store.has_record("r1")


def test_unknown_usage_finishes_without_settling(env):
    queue, store, src = env
    job_id = put(queue, src, "r1", cost=None)
    req = queue.job(job_id).request
    assert req.limits.max_cost_usd == 1.0 and req.config == {"cost": None}
    run_workers(queue, store, FakeProduct())
    job = queue.job(job_id)
    assert (job.state, job.exposure, job.usage) == ("finished", "unknown", Amounts(None, 3))
    assert queue.committed("c") == Amounts(1.0, 10)


def test_changed_source_is_refused_before_the_product_runs(env):
    queue, store, src = env
    job_id = put(queue, src, "r1")
    (src / "agent.py").write_text("PROMPT = 'edited'\n")
    product = FakeProduct()
    [outcome] = run_workers(queue, store, product)
    assert (outcome.state, outcome.exposure) == ("cancelled", "settled")
    assert "source hash" in outcome.error and product.calls["r1"] == 0
    assert queue.job(job_id).state == "cancelled"


CRASHING_WORKER = """
import os, sys
sys.path.insert(0, sys.argv[3])
from improveloop.execute import Worker
from improveloop.queue import Queue
from improveloop.store import Store
from test_execute import FakeProduct

class DiesBeforeSettling(Queue):
    def finish(self, *args, **kwargs):
        os._exit(17)  # the process dies after the record is stored, before settlement

Worker(DiesBeforeSettling(sys.argv[1]), Store(sys.argv[2]), FakeProduct()).run_once()
"""


def test_crashed_worker_process_is_reconciled_only_from_stored_evidence(env, tmp_path):
    queue, store, src = env
    job_id = put(queue, src, "r1")
    tests_dir = str(Path(__file__).parent)
    done = subprocess.run([sys.executable, "-c", CRASHING_WORKER, str(queue.path), str(store.root), tests_dir],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 17, done.stderr
    assert queue.job(job_id).state == "running"
    assert queue.reconcile_lost() == [job_id]
    assert (queue.job(job_id).state, queue.job(job_id).exposure) == ("unknown", "unknown")
    assert run_workers(queue, store, FakeProduct()) == []  # never requeued
    job = queue.reconcile(job_id, store, note="record present; worker died before settling")
    assert (job.state, job.exposure, job.usage) == ("finished", "settled", Amounts(0.5, 3))
    assert [e.run_id for e in store.index("st")] == ["r1"]  # appended once, by the crashed worker


def test_run_workers_does_not_wait_on_a_dead_workers_job(env, tmp_path):
    queue, store, src = env
    job_id = put(queue, src, "r1")
    tests_dir = str(Path(__file__).parent)
    done = subprocess.run([sys.executable, "-c", CRASHING_WORKER, str(queue.path), str(store.root), tests_dir],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 17, done.stderr
    put(queue, src, "r2")
    outcomes = run_workers(queue, store, FakeProduct(), workers=2)  # returns instead of waiting on r1
    assert [o.run_id for o in outcomes] == ["r2"]
    assert queue.job(job_id).state == "unknown"


def test_worker_returns_none_when_idle(env):
    queue, store, _ = env
    assert Worker(queue, store, FakeProduct()).run_once() is None
    with pytest.raises(ValueError):
        run_workers(queue, store, FakeProduct(), workers=0)
