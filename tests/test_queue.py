import sqlite3
import subprocess
import sys
import threading
from pathlib import Path

import pytest

from improveloop import (
    AgentInfo, Limits, ModelRoute, ProductRef, RunRecord, RunRequest, ScenarioRef, StopReason, Usage,
    canonical_sha256, snapshot,
)
from improveloop.queue import (
    Amounts, BudgetError, ClaimRejected, NoEvidence, Queue, QueueError, SourceChanged,
    SubmissionConflict, UnboundedCost, WorkerIdentity, current_worker, process_start_identity,
    source_sha256, worst_case,
)
from improveloop.store import IndexEntry, Store

SCENARIO = ScenarioRef(id="s1", version=1)
API = (ModelRoute(role="desk", transport="api", model="vendor/model-a"),)
SCRIPTED = (ModelRoute(role="desk", transport="scripted", model="scripted"),)


def request(run_id: str, *, cost: float | None = 1.0, steps: int | None = 10, routes=API, config=None) -> RunRequest:
    return RunRequest(run_id=run_id, scenario=SCENARIO, seed=0, config=config or {}, routes=routes,
                      limits=Limits(max_steps=steps, max_cost_usd=cost))


def index(run_id: str, study: str = "st") -> IndexEntry:
    return IndexEntry(run_id=run_id, study_id=study, arm="control", scenario=SCENARIO, seed=0)


def record(req: RunRequest, *, cost: float | None = 0.5, calls: int | None = 3, scenario=SCENARIO) -> RunRecord:
    return RunRecord(
        run_id=req.run_id, product=ProductRef(name="toy", revision="r"), scenario=scenario, seed=req.seed,
        config=dict(req.config), config_sha256=canonical_sha256(dict(req.config)),
        agents=(AgentInfo(agent_id="desk", role="desk", model="vendor/model-a"),),
        start_state=snapshot({"done": False}), end_state=snapshot({"done": True}), events=(),
        stop_reason=StopReason.completed, evidence_complete=True,
        usage=(Usage(role="desk", model="vendor/model-a", calls=calls, cost_usd=cost),))


@pytest.fixture
def source(tmp_path: Path) -> Path:
    src = tmp_path / "product"
    src.mkdir()
    (src / "agent.py").write_text("PROMPT = 'v1'\n")
    return src


@pytest.fixture
def q(tmp_path: Path) -> Queue:
    queue = Queue(tmp_path / "queue.sqlite")
    queue.create_campaign("c", max_usd=3.0, max_calls=100)
    return queue


def submit(q: Queue, source: Path, run_id: str, **kw) -> object:
    return q.submit(key=f"k-{run_id}", campaign="c", request=request(run_id, **kw), index=index(run_id),
                    source_dir=source)


def raw(q: Queue, sql: str) -> None:
    """Run SQL straight against the queue file, bypassing the Queue API."""
    cx = sqlite3.connect(q.path, isolation_level=None)
    try:
        cx.execute(sql)
    finally:
        cx.close()


def claim_and_start(q: Queue, worker: WorkerIdentity):
    job = q.claim(worker)
    assert job is not None
    return q.start(job.id, worker, job.claim_token)


# 1. SQLite store with campaigns, jobs and an append-only events table.

def test_events_are_append_only_and_jobs_never_deleted(q, source):
    job = submit(q, source, "r1")
    for sql in ("UPDATE events SET kind='x'", "DELETE FROM events", f"DELETE FROM jobs WHERE id='{job.id}'"):
        with pytest.raises(sqlite3.IntegrityError):
            raw(q, sql)
    assert [e["kind"] for e in q.events()] == ["campaign_created", "submitted"]


@pytest.mark.parametrize("sql", [
    "UPDATE jobs SET state='finished'",                      # queued -> finished skips steps
    "UPDATE jobs SET exposure='settled'",                    # none -> settled
    "UPDATE jobs SET state='bogus'",
])
def test_database_refuses_illegal_moves(q, source, sql):
    submit(q, source, "r1")
    with pytest.raises(sqlite3.IntegrityError):
        raw(q, sql)


def test_unknown_job_cannot_be_requeued_even_by_raw_sql(q, source):
    job = submit(q, source, "r1")
    w = current_worker()
    claim_and_start(q, w)
    q.fail_unknown(job.id, w, q.job(job.id).claim_token, error="boom")
    with pytest.raises(sqlite3.IntegrityError):
        raw(q, "UPDATE jobs SET state='queued'")


# 2. Ceilings: lowered by ordinary calls; raised only by compare-and-set plus authorization.

def test_ceilings_can_be_lowered_but_not_raised_by_ordinary_calls(q):
    assert q.lower_ceilings("c", max_usd=2.0).max_usd == 2.0
    with pytest.raises(BudgetError):
        q.lower_ceilings("c", max_usd=5.0)
    with pytest.raises(QueueError):
        q.create_campaign("c", max_usd=50.0)
    assert q.campaign("c").max_usd == 2.0


def test_raising_a_ceiling_needs_compare_and_set_and_a_recorded_note(q):
    with pytest.raises(BudgetError):
        q.raise_ceiling("c", "max_usd", expected=3.0, new=9.0, authorization=" ")
    with pytest.raises(BudgetError):  # stale expected value
        q.raise_ceiling("c", "max_usd", expected=2.0, new=9.0, authorization="owner approved")
    with pytest.raises(BudgetError):  # not a raise
        q.raise_ceiling("c", "max_usd", expected=3.0, new=1.0, authorization="owner approved")
    assert q.raise_ceiling("c", "max_usd", expected=3.0, new=9.0, authorization="owner approved").max_usd == 9.0
    raised = [e for e in q.events(campaign="c") if e["kind"] == "ceiling_raised"]
    assert raised[0]["payload"] == {"field": "max_usd", "before": 3.0, "after": 9.0, "authorization": "owner approved"}


# 3. Idempotent submission.

def test_same_key_same_inputs_is_a_no_op(q, source):
    first = submit(q, source, "r1")
    again = submit(q, source, "r1")
    assert again.id == first.id and again.request == request("r1") and again.index == index("r1")
    assert [e["kind"] for e in q.events(job_id=first.id)] == ["submitted"]
    assert len(q.jobs()) == 1


def test_same_key_different_inputs_is_an_error(q, source):
    submit(q, source, "r1")
    with pytest.raises(SubmissionConflict):
        q.submit(key="k-r1", campaign="c", request=request("r1", config={"x": 1}), index=index("r1"), source_dir=source)
    (source / "agent.py").write_text("PROMPT = 'v2'\n")
    with pytest.raises(SubmissionConflict):  # the pinned source is an input too
        submit(q, source, "r1")


def test_index_entry_must_match_the_request(q, source):
    with pytest.raises(QueueError):
        q.submit(key="k", campaign="c", request=request("r1"), index=index("r2"), source_dir=source)


# 4. States and exposure.

def test_happy_path_moves_state_and_exposure_in_order(q, source):
    job = submit(q, source, "r1")
    assert (job.state, job.exposure) == ("queued", "none")
    w = current_worker()
    claimed = q.claim(w)
    assert (claimed.state, claimed.exposure, claimed.worker) == ("dispatched", "reserved", w)
    running = q.start(claimed.id, w, claimed.claim_token)
    assert (running.state, running.exposure) == ("running", "inflight")
    done = q.finish(job.id, w, claimed.claim_token, record_sha256="0" * 64, usage=Amounts(0.5, 3))
    assert (done.state, done.exposure, done.usage) == ("finished", "settled", Amounts(0.5, 3))
    with pytest.raises(QueueError):
        q.finish(job.id, w, claimed.claim_token, record_sha256="0" * 64, usage=Amounts(0.5, 3))


def test_cancel_queued_and_cancel_before_start(q, source):
    a, b = submit(q, source, "a"), submit(q, source, "b")
    assert q.cancel(a.id, reason="not needed").state == "cancelled"
    w = current_worker()
    claimed = q.claim(w)
    assert claimed.id == b.id
    q.cancel(b.id, reason="stop")
    with pytest.raises(QueueError):
        q.start(b.id, w, claimed.claim_token)
    assert (q.job(b.id).state, q.job(b.id).exposure) == ("cancelled", "settled")


# 5. Worst-case reservation at claim; ceilings never exceeded.

def test_worst_case_rules():
    assert worst_case(request("r", routes=SCRIPTED, cost=None, steps=None)) == Amounts(0.0, 0)
    assert worst_case(request("r", cost=2.0, steps=4)) == Amounts(2.0, 4)
    assert worst_case(request("r", steps=None)) == Amounts(1.0, None)
    with pytest.raises(UnboundedCost):
        worst_case(request("r", cost=None))


def test_paid_route_without_cost_limit_is_refused_at_submission(q, source):
    with pytest.raises(UnboundedCost):
        submit(q, source, "r1", cost=None)
    assert submit(q, source, "r2", cost=None, routes=SCRIPTED).reservation == Amounts(0.0, 0)


def test_reservation_larger_than_ceiling_is_refused_at_submission(q, source):
    with pytest.raises(BudgetError):
        submit(q, source, "big", cost=5.0)
    with pytest.raises(BudgetError):  # unbounded calls cannot fit a calls ceiling
        submit(q, source, "loose", steps=None)


def test_claims_stop_at_the_ceiling(q, source):
    for n in range(5):
        submit(q, source, f"r{n}")
    w = current_worker()
    claimed = [q.claim(w) for _ in range(5)]
    assert [j is not None for j in claimed] == [True, True, True, False, False]
    assert q.committed("c") == Amounts(3.0, 30)
    q.lower_ceilings("c", max_usd=1.0)  # lowering below what is committed blocks new claims only
    assert q.claim(w) is None


def test_concurrent_claims_never_exceed_the_ceiling(q, source):
    for n in range(20):
        submit(q, source, f"r{n}", cost=0.25, steps=2)
    w = current_worker()
    got: list = []

    def grab() -> None:
        while (job := q.claim(w)) is not None:
            got.append(job.id)

    threads = [threading.Thread(target=grab) for _ in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(got) == len(set(got)) == 12  # 12 * 0.25 = 3.0
    assert q.committed("c").usd == pytest.approx(3.0)


def test_settled_spend_frees_only_the_unused_part(q, source):
    for n in range(4):
        submit(q, source, f"r{n}")
    w = current_worker()
    job = claim_and_start(q, w)
    q.finish(job.id, w, job.claim_token, record_sha256="0" * 64, usage=Amounts(0.5, 3))
    assert q.committed("c") == Amounts(0.5, 3)
    assert [q.claim(w) is not None for _ in range(3)] == [True, True, False]


# 6. Claims are bound to pid plus process start identity.

def test_reused_pid_with_other_start_cannot_claim_or_act(q, source):
    submit(q, source, "r1")
    real = current_worker("w")
    impostor = WorkerIdentity(pid=real.pid, start=real.start + "-reused", worker_id="w")
    with pytest.raises(ClaimRejected):
        q.claim(impostor)
    job = q.claim(real)
    with pytest.raises(ClaimRejected):
        q.start(job.id, impostor, job.claim_token)
    with pytest.raises(ClaimRejected):
        q.start(job.id, real, "wrong-token")
    with pytest.raises(ClaimRejected):
        q.start(job.id, current_worker("other-worker"), job.claim_token)
    assert q.start(job.id, real, job.claim_token).state == "running"


def test_process_identity_distinguishes_dead_processes():
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    try:
        live = process_start_identity(child.pid)
        assert live is not None and live == process_start_identity(child.pid)
    finally:
        child.kill()
        child.wait()
    assert process_start_identity(child.pid) != live


# 7. A lost worker makes its job unknown; only an evidence-citing reconcile finishes it.

def test_lost_worker_job_becomes_unknown_keeps_reservation_and_is_not_requeued(q, source, tmp_path):
    job = submit(q, source, "r1")
    submit(q, source, "r2")
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
    gone = WorkerIdentity(pid=child.pid, start=process_start_identity(child.pid), worker_id="w")
    claimed = q.claim(gone)
    q.start(claimed.id, gone, claimed.claim_token)
    child.kill()
    child.wait()
    assert q.reconcile_lost() == [job.id]
    lost = q.job(job.id)
    assert (lost.state, lost.exposure) == ("unknown", "unknown")
    assert q.committed("c") == Amounts(1.0, 10)
    w = current_worker()
    nxt = q.claim(w)
    assert nxt.run_id == "r2" and q.claim(w) is None  # the lost job is never handed out again
    assert len(q.jobs()) == 2  # and never replaced
    with pytest.raises(QueueError):
        q.cancel(job.id, reason="give up")


def test_reconcile_needs_matching_stored_record_and_a_note(q, source, tmp_path):
    job = submit(q, source, "r1")
    w = current_worker()
    claim_and_start(q, w)
    q.fail_unknown(job.id, w, q.job(job.id).claim_token, error="lost")
    store = Store(tmp_path / "store")
    with pytest.raises(NoEvidence):
        q.reconcile(job.id, store, note="checked")
    store.put_record(record(request("r1"), scenario=ScenarioRef(id="other", version=1)))
    with pytest.raises(NoEvidence):
        q.reconcile(job.id, store, note="checked")


def test_reconcile_with_evidence_finishes_and_settles(q, source, tmp_path):
    job = submit(q, source, "r1")
    w = current_worker()
    claim_and_start(q, w)
    q.fail_unknown(job.id, w, q.job(job.id).claim_token, error="lost")
    store = Store(tmp_path / "store")
    rec = record(request("r1"))
    store.put_record(rec)
    with pytest.raises(QueueError):
        q.reconcile(job.id, store, note="")
    done = q.reconcile(job.id, store, note="record found after crash")
    assert (done.state, done.exposure, done.record_sha256) == ("finished", "settled", rec.record_sha256())
    event = [e for e in q.events(job_id=job.id) if e["kind"] == "reconciled"][0]["payload"]
    assert event["note"] == "record found after crash" and event["record_sha256"] == rec.record_sha256()
    assert [e.run_id for e in store.index("st")] == ["r1"]


# 8. Settlement only from complete usage; known spend never lowered.

def test_incomplete_usage_keeps_the_reservation(q, source):
    job = submit(q, source, "r1")
    w = current_worker()
    started = claim_and_start(q, w)
    done = q.finish(job.id, w, started.claim_token, record_sha256="0" * 64, usage=Amounts(0.4, None))
    assert (done.state, done.exposure) == ("finished", "unknown")
    assert q.committed("c") == Amounts(1.0, 10)
    with pytest.raises(BudgetError):
        q.settle(job.id, Amounts(None, 3), note="partial")
    with pytest.raises(BudgetError):  # 0.4 dollars were known; cannot drop to 0.1
        q.settle(job.id, Amounts(0.1, 3), note="lower")
    assert q.settle(job.id, Amounts(0.4, 3), note="provider invoice").exposure == "settled"
    assert q.committed("c") == Amounts(0.4, 3)
    with pytest.raises(BudgetError):
        q.settle(job.id, Amounts(0.3, 3), note="rewrite")


def test_unknown_usage_counts_more_when_more_is_known(q, source):
    job = submit(q, source, "r1")
    w = current_worker()
    started = claim_and_start(q, w)
    q.finish(job.id, w, started.claim_token, record_sha256="0" * 64, usage=Amounts(1.7, None))
    assert q.committed("c") == Amounts(1.7, 10)


def test_spend_above_the_reservation_is_logged_and_counted(q, source):
    job = submit(q, source, "r1")
    w = current_worker()
    started = claim_and_start(q, w)
    q.finish(job.id, w, started.claim_token, record_sha256="0" * 64, usage=Amounts(1.5, 3))
    assert [e["payload"] for e in q.events(job_id=job.id) if e["kind"] == "overrun"] == [
        {"usd": {"reserved": 1.0, "used": 1.5}}]
    assert q.committed("c") == Amounts(1.5, 3)


# 9. Pinned source hash.

def test_worker_refuses_when_source_changed(q, source):
    job = submit(q, source, "r1")
    (source / "agent.py").write_text("PROMPT = 'edited'\n")
    w = current_worker()
    claimed = q.claim(w)
    with pytest.raises(SourceChanged):
        q.start(claimed.id, w, claimed.claim_token)
    after = q.job(job.id)
    assert (after.state, after.exposure, after.usage) == ("cancelled", "settled", Amounts(0.0, 0))
    assert q.committed("c") == Amounts(0.0, 0)


def test_source_hash_tracks_content_and_names_not_caches(source):
    first = source_sha256(source)
    (source / "__pycache__").mkdir()
    (source / "__pycache__" / "agent.cpython-312.pyc").write_bytes(b"\0")
    assert source_sha256(source) == first
    (source / "agent.py").rename(source / "agent2.py")
    renamed = source_sha256(source)
    assert renamed != first
    (source / "agent2.py").write_text("PROMPT = 'v2'\n")
    assert source_sha256(source) != renamed
    with pytest.raises(ValueError):
        source_sha256(source / "missing")
