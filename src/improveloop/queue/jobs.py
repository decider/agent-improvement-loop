"""The job queue: campaigns with spend ceilings, jobs and an append-only event log in SQLite.

Job states:  queued -> dispatched -> running -> finished | cancelled, plus unknown.
Exposure:    none -> reserved -> inflight -> settled | unknown.

The database itself refuses illegal state and exposure moves and any edit or
delete of an event, so a bug elsewhere cannot rewrite history.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Literal

from ..boundary import RunRequest
from ..records import canonical_json, canonical_sha256
from ..store import IndexEntry, Store
from .budget import ZERO, Amounts, fits, is_paid, usage_of, worst_case
from .identity import IdentityOf, WorkerIdentity, process_start_identity
from .source import source_sha256

QUEUE_SCHEMA_VERSION = 1

JobState = Literal["queued", "dispatched", "running", "finished", "cancelled", "unknown"]
Exposure = Literal["none", "reserved", "inflight", "settled", "unknown"]
CeilingField = Literal["max_usd", "max_calls"]

STATE_MOVES = ("queued>dispatched", "queued>cancelled", "dispatched>running", "dispatched>cancelled",
               "dispatched>unknown", "running>finished", "running>unknown", "unknown>finished")
EXPOSURE_MOVES = ("none>reserved", "reserved>inflight", "reserved>settled", "reserved>unknown",
                  "inflight>settled", "inflight>unknown", "unknown>settled")


def _sql_list(items: tuple[str, ...]) -> str:
    return ",".join(f"'{item}'" for item in items)


SCHEMA = f"""
CREATE TABLE IF NOT EXISTS campaigns (
    name TEXT PRIMARY KEY, max_usd REAL CHECK (max_usd >= 0), max_calls INTEGER CHECK (max_calls >= 0),
    created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY, key TEXT NOT NULL UNIQUE, identity TEXT NOT NULL,
    campaign TEXT NOT NULL REFERENCES campaigns(name), run_id TEXT NOT NULL UNIQUE,
    request TEXT NOT NULL, idx TEXT NOT NULL, source_dir TEXT NOT NULL, source_sha256 TEXT NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('queued','dispatched','running','finished','cancelled','unknown')),
    exposure TEXT NOT NULL CHECK (exposure IN ('none','reserved','inflight','settled','unknown')),
    reservation TEXT NOT NULL, usage TEXT, record_sha256 TEXT, worker TEXT, claim_token TEXT,
    cancel_requested INTEGER NOT NULL DEFAULT 0, error TEXT, created REAL NOT NULL, updated REAL NOT NULL);
CREATE TABLE IF NOT EXISTS events (
    seq INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, campaign TEXT, job TEXT,
    kind TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TRIGGER IF NOT EXISTS events_no_update BEFORE UPDATE ON events
    BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS events_no_delete BEFORE DELETE ON events
    BEGIN SELECT RAISE(ABORT, 'events are append-only'); END;
CREATE TRIGGER IF NOT EXISTS jobs_no_delete BEFORE DELETE ON jobs
    BEGIN SELECT RAISE(ABORT, 'jobs are never deleted'); END;
CREATE TRIGGER IF NOT EXISTS job_state_moves BEFORE UPDATE OF state ON jobs
    WHEN NEW.state != OLD.state AND (OLD.state || '>' || NEW.state) NOT IN ({_sql_list(STATE_MOVES)})
    BEGIN SELECT RAISE(ABORT, 'illegal job state move'); END;
CREATE TRIGGER IF NOT EXISTS job_exposure_moves BEFORE UPDATE OF exposure ON jobs
    WHEN NEW.exposure != OLD.exposure AND (OLD.exposure || '>' || NEW.exposure) NOT IN ({_sql_list(EXPOSURE_MOVES)})
    BEGIN SELECT RAISE(ABORT, 'illegal exposure move'); END;
"""


class QueueError(ValueError):
    """A queue rule refused the operation."""


class SubmissionConflict(QueueError):
    """The submission key was used before with different inputs."""


class BudgetError(QueueError):
    """A ceiling rule refused the operation."""


class ClaimRejected(QueueError):
    """The caller does not hold this job's claim, or its process identity is not live."""


class SourceChanged(QueueError):
    """The product source no longer matches the hash pinned at submission."""


class CancelledBeforeStart(QueueError):
    """The job was cancelled after it was claimed and before it started."""


class NoEvidence(QueueError):
    """A reconcile found no stored record that proves the run completed."""


@dataclass(frozen=True)
class Campaign:
    name: str
    max_usd: float | None
    max_calls: int | None


@dataclass(frozen=True)
class Job:
    id: str
    key: str
    campaign: str
    state: JobState
    exposure: Exposure
    request: RunRequest
    index: IndexEntry
    source_dir: str
    source_sha256: str
    reservation: Amounts
    usage: Amounts | None
    record_sha256: str | None
    worker: WorkerIdentity | None
    claim_token: str | None
    cancel_requested: bool
    error: str | None

    @property
    def run_id(self) -> str:
        return self.request.run_id


def _job(row: sqlite3.Row) -> Job:
    worker = json.loads(row["worker"]) if row["worker"] else None
    return Job(
        id=row["id"], key=row["key"], campaign=row["campaign"], state=row["state"], exposure=row["exposure"],
        request=RunRequest.model_validate_json(row["request"]), index=IndexEntry.model_validate_json(row["idx"]),
        source_dir=row["source_dir"], source_sha256=row["source_sha256"],
        reservation=Amounts.from_dict(json.loads(row["reservation"])),
        usage=Amounts.from_dict(json.loads(row["usage"])) if row["usage"] else None,
        record_sha256=row["record_sha256"], worker=WorkerIdentity(**worker) if worker else None,
        claim_token=row["claim_token"], cancel_requested=bool(row["cancel_requested"]), error=row["error"])


def _held(row: sqlite3.Row) -> Amounts:
    """What a job counts against its campaign: settled usage, or its reservation while
    exposure is open. Unknown exposure keeps the reservation (or more, if more is known)."""
    exposure = row["exposure"]
    if exposure == "none":
        return ZERO
    usage = Amounts.from_dict(json.loads(row["usage"])) if row["usage"] else None
    if exposure == "settled":
        assert usage is not None and usage.complete
        return usage
    reserved = Amounts.from_dict(json.loads(row["reservation"]))
    if exposure in {"reserved", "inflight"} or usage is None:
        return reserved

    def most(r: float | int | None, u: float | int | None) -> float | int | None:
        return r if u is None else None if r is None else max(r, u)
    usd, calls = most(reserved.usd, usage.usd), most(reserved.calls, usage.calls)
    return Amounts(None if usd is None else float(usd), None if calls is None else int(calls))


def _check_not_lowered(previous: Amounts | None, new: Amounts) -> None:
    if previous is None:
        return
    for name in ("usd", "calls"):
        old, now = getattr(previous, name), getattr(new, name)
        if old is not None and (now is None or now < old):
            raise BudgetError(f"known spend cannot be lowered or forgotten ({name}: {old} -> {now})")


class Queue:
    """A durable job queue in one SQLite file. Safe to share across threads and processes."""

    def __init__(self, path: str | Path, *, identity_of: IdentityOf = process_start_identity,
                 clock: Callable[[], float] = time.time):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.identity_of = identity_of
        self.clock = clock
        cx = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        try:
            cx.execute("PRAGMA journal_mode=WAL")
            cx.executescript(SCHEMA)
            version = cx.execute("PRAGMA user_version").fetchone()[0]
            if version not in (0, QUEUE_SCHEMA_VERSION):
                raise QueueError(f"unsupported queue schema version {version}")
            cx.execute(f"PRAGMA user_version={QUEUE_SCHEMA_VERSION}")
        finally:
            cx.close()

    # -- plumbing
    @contextmanager
    def _tx(self) -> Iterator[sqlite3.Connection]:
        cx = sqlite3.connect(self.path, timeout=30, isolation_level=None)
        cx.row_factory = sqlite3.Row
        try:
            cx.execute("PRAGMA foreign_keys=ON")
            cx.execute("BEGIN IMMEDIATE")
            try:
                yield cx
                cx.execute("COMMIT")
            except BaseException:
                cx.execute("ROLLBACK")
                raise
        except sqlite3.IntegrityError as exc:
            raise QueueError(str(exc)) from exc
        finally:
            cx.close()

    def _event(self, cx: sqlite3.Connection, kind: str, payload: dict[str, Any], *,
               job: str | None = None, campaign: str | None = None) -> None:
        cx.execute("INSERT INTO events(at,campaign,job,kind,payload) VALUES(?,?,?,?,?)",
                   (self.clock(), campaign, job, kind, canonical_json(payload)))

    def _row(self, cx: sqlite3.Connection, job_id: str) -> sqlite3.Row:
        row = cx.execute("SELECT * FROM jobs WHERE id=?", (job_id,)).fetchone()
        if row is None:
            raise QueueError(f"unknown job {job_id}")
        return row

    def _update(self, cx: sqlite3.Connection, job_id: str, **fields: Any) -> None:
        fields["updated"] = self.clock()
        names = ",".join(f"{name}=?" for name in fields)
        cx.execute(f"UPDATE jobs SET {names} WHERE id=?", (*fields.values(), job_id))

    def _campaign_row(self, cx: sqlite3.Connection, name: str) -> sqlite3.Row:
        row = cx.execute("SELECT * FROM campaigns WHERE name=?", (name,)).fetchone()
        if row is None:
            raise QueueError(f"unknown campaign {name}")
        return row

    def _committed(self, cx: sqlite3.Connection, campaign: str) -> Amounts:
        usd: float | None = 0.0
        calls: int | None = 0
        for row in cx.execute("SELECT exposure,reservation,usage FROM jobs WHERE campaign=?", (campaign,)):
            held = _held(row)
            usd = None if usd is None or held.usd is None else usd + held.usd
            calls = None if calls is None or held.calls is None else calls + held.calls
        return Amounts(usd, calls)

    def _live(self, worker: WorkerIdentity) -> bool:
        return self.identity_of(worker.pid) == worker.start

    def _owned(self, cx: sqlite3.Connection, job_id: str, worker: WorkerIdentity, token: str) -> sqlite3.Row:
        row = self._row(cx, job_id)
        stored = json.loads(row["worker"]) if row["worker"] else None
        if (stored != worker.as_dict() or not secrets.compare_digest(row["claim_token"] or "", token)
                or not self._live(worker)):
            raise ClaimRejected(f"job {job_id} is not claimed by this live worker")
        return row

    # -- campaigns and ceilings
    def create_campaign(self, name: str, *, max_usd: float | None = None, max_calls: int | None = None) -> Campaign:
        """Create a campaign. ``None`` means no ceiling. Re-creating with the same ceilings is a no-op."""
        if not name:
            raise QueueError("campaign name must be nonempty")
        with self._tx() as cx:
            row = cx.execute("SELECT * FROM campaigns WHERE name=?", (name,)).fetchone()
            if row is not None:
                if (row["max_usd"], row["max_calls"]) != (max_usd, max_calls):
                    raise QueueError(f"campaign {name} exists with other ceilings; lower or raise them instead")
            else:
                cx.execute("INSERT INTO campaigns(name,max_usd,max_calls,created) VALUES(?,?,?,?)",
                           (name, max_usd, max_calls, self.clock()))
                self._event(cx, "campaign_created", {"max_usd": max_usd, "max_calls": max_calls}, campaign=name)
        return self.campaign(name)

    def campaign(self, name: str) -> Campaign:
        with self._tx() as cx:
            row = self._campaign_row(cx, name)
        return Campaign(row["name"], row["max_usd"], row["max_calls"])

    def lower_ceilings(self, name: str, *, max_usd: float | None = None, max_calls: int | None = None) -> Campaign:
        """Lower one or both ceilings (an argument left as None is unchanged). Never raises one."""
        with self._tx() as cx:
            row = self._campaign_row(cx, name)
            for field, new in (("max_usd", max_usd), ("max_calls", max_calls)):
                if new is None or new == row[field]:
                    continue
                if row[field] is not None and new > row[field]:
                    raise BudgetError(f"{field} can only be lowered here ({row[field]} -> {new}); use raise_ceiling")
                cx.execute(f"UPDATE campaigns SET {field}=? WHERE name=?", (new, name))
                self._event(cx, "ceiling_lowered", {"field": field, "before": row[field], "after": new}, campaign=name)
        return self.campaign(name)

    def raise_ceiling(self, name: str, field: CeilingField, *, expected: float | int | None,
                      new: float | int | None, authorization: str) -> Campaign:
        """Raise a ceiling (``new=None`` removes it) by compare-and-set on its current value.
        The authorization note is recorded in the event log."""
        if field not in ("max_usd", "max_calls"):
            raise QueueError(f"unknown ceiling {field}")
        if not isinstance(authorization, str) or not authorization.strip():
            raise BudgetError("raising a ceiling needs an authorization note")
        with self._tx() as cx:
            current = self._campaign_row(cx, name)[field]
            if current != expected:
                raise BudgetError(f"{field} is {current}, not the expected {expected}; it changed since authorization")
            if current is None or (new is not None and new <= current):
                raise BudgetError(f"{field} {current} -> {new} is not a raise; use lower_ceilings")
            cx.execute(f"UPDATE campaigns SET {field}=? WHERE name=?", (new, name))
            self._event(cx, "ceiling_raised", {"field": field, "before": current, "after": new,
                                               "authorization": authorization}, campaign=name)
        return self.campaign(name)

    def committed(self, campaign: str) -> Amounts:
        """Open reservations plus settled spend. None means unbounded."""
        with self._tx() as cx:
            self._campaign_row(cx, campaign)
            return self._committed(cx, campaign)

    # -- submission
    def submit(self, *, key: str, campaign: str, request: RunRequest, index: IndexEntry,
               source_dir: str | Path) -> Job:
        """Queue one run. The same key with the same inputs returns the existing job unchanged;
        the same key with different inputs raises SubmissionConflict."""
        if not key:
            raise QueueError("submission key must be nonempty")
        if (index.run_id, index.scenario, index.seed) != (request.run_id, request.scenario, request.seed):
            raise QueueError("index entry run_id, scenario and seed must match the request")
        reservation = worst_case(request)
        source = str(Path(source_dir).resolve())
        pinned = source_sha256(source)
        identity = canonical_sha256({"campaign": campaign, "request": request.model_dump(mode="json"),
                                     "index": index.model_dump(mode="json"), "source_dir": source,
                                     "source_sha256": pinned})
        with self._tx() as cx:
            old = cx.execute("SELECT * FROM jobs WHERE key=?", (key,)).fetchone()
            if old is not None:
                if old["identity"] != identity:
                    raise SubmissionConflict(f"submission key {key} was used with different inputs")
                return _job(old)
            limits = self._campaign_row(cx, campaign)
            if not fits(ZERO, reservation, limits["max_usd"], limits["max_calls"]):
                raise BudgetError(f"worst case {reservation} exceeds the campaign ceilings on its own")
            job_id, now = uuid.uuid4().hex, self.clock()
            cx.execute("""INSERT INTO jobs(id,key,identity,campaign,run_id,request,idx,source_dir,source_sha256,
                state,exposure,reservation,created,updated) VALUES(?,?,?,?,?,?,?,?,?,'queued','none',?,?,?)""",
                       (job_id, key, identity, campaign, request.run_id, request.model_dump_json(),
                        index.model_dump_json(), source, pinned, canonical_json(reservation.as_dict()), now, now))
            self._event(cx, "submitted", {"key": key, "run_id": request.run_id, "source_sha256": pinned,
                                          "reservation": reservation.as_dict()}, job=job_id, campaign=campaign)
            return _job(self._row(cx, job_id))

    # -- worker side
    def claim(self, worker: WorkerIdentity, *, campaign: str | None = None) -> Job | None:
        """Claim the oldest queued job that fits its campaign's ceilings, reserving its worst
        case in the same transaction. Returns None when nothing fits."""
        if not self._live(worker):
            raise ClaimRejected("worker process identity is not live")
        with self._tx() as cx:
            sql, args = "SELECT * FROM jobs WHERE state='queued' AND cancel_requested=0", []
            if campaign is not None:
                sql, args = sql + " AND campaign=?", [campaign]
            committed: dict[str, Amounts] = {}
            for row in cx.execute(sql + " ORDER BY created, rowid", args).fetchall():
                name = row["campaign"]
                if name not in committed:
                    committed[name] = self._committed(cx, name)
                limits = self._campaign_row(cx, name)
                reservation = Amounts.from_dict(json.loads(row["reservation"]))
                if not fits(committed[name], reservation, limits["max_usd"], limits["max_calls"]):
                    continue
                token = secrets.token_hex(16)
                self._update(cx, row["id"], state="dispatched", exposure="reserved",
                             worker=canonical_json(worker.as_dict()), claim_token=token)
                self._event(cx, "claimed", {"worker": worker.as_dict(), "reservation": reservation.as_dict()},
                            job=row["id"], campaign=name)
                return _job(self._row(cx, row["id"]))
        return None

    def start(self, job_id: str, worker: WorkerIdentity, token: str) -> Job:
        """Move a claimed job to running. Refuses (and releases the reservation, since nothing
        ran) when the source hash changed or the job was cancelled after the claim."""
        with self._tx() as cx:
            source_dir = self._row(cx, job_id)["source_dir"]
        try:
            found: str | None = source_sha256(source_dir)
        except (OSError, ValueError):
            found = None
        refusal: QueueError | None = None
        with self._tx() as cx:
            row = self._owned(cx, job_id, worker, token)
            if row["state"] != "dispatched":
                raise QueueError(f"job {job_id} is {row['state']}, not dispatched")
            if row["cancel_requested"] or found != row["source_sha256"]:
                if row["cancel_requested"]:
                    refusal, kind, detail = CancelledBeforeStart(f"job {job_id} was cancelled"), "cancelled_before_start", {}
                else:
                    refusal = SourceChanged(f"job {job_id}: source hash {found} != pinned {row['source_sha256']}")
                    kind, detail = "source_changed", {"pinned": row["source_sha256"], "found": found}
                self._update(cx, job_id, state="cancelled", exposure="settled",
                             usage=canonical_json(ZERO.as_dict()), error=str(refusal))
                self._event(cx, kind, detail, job=job_id, campaign=row["campaign"])
            else:
                self._update(cx, job_id, state="running", exposure="inflight")
                self._event(cx, "started", {"worker": worker.as_dict()}, job=job_id, campaign=row["campaign"])
            job = _job(self._row(cx, job_id))
        if refusal is not None:
            raise refusal
        return job

    def finish(self, job_id: str, worker: WorkerIdentity, token: str, *,
               record_sha256: str, usage: Amounts) -> Job:
        """Finish a running job. Exposure settles only when usage is complete; otherwise it
        stays unknown and the reservation keeps counting."""
        with self._tx() as cx:
            row = self._owned(cx, job_id, worker, token)
            if row["state"] != "running":
                raise QueueError(f"job {job_id} is {row['state']}, not running")
            reserved = Amounts.from_dict(json.loads(row["reservation"]))
            self._update(cx, job_id, state="finished", exposure="settled" if usage.complete else "unknown",
                         usage=canonical_json(usage.as_dict()), record_sha256=record_sha256)
            self._event(cx, "finished", {"record_sha256": record_sha256, "usage": usage.as_dict(),
                                         "settled": usage.complete}, job=job_id, campaign=row["campaign"])
            self._note_overrun(cx, row, reserved, usage)
            return _job(self._row(cx, job_id))

    def _note_overrun(self, cx: sqlite3.Connection, row: sqlite3.Row, reserved: Amounts, usage: Amounts) -> None:
        over = {name: {"reserved": getattr(reserved, name), "used": getattr(usage, name)}
                for name in ("usd", "calls")
                if getattr(reserved, name) is not None and getattr(usage, name) is not None
                and getattr(usage, name) > getattr(reserved, name)}
        if over:
            self._event(cx, "overrun", over, job=row["id"], campaign=row["campaign"])

    def fail_unknown(self, job_id: str, worker: WorkerIdentity, token: str, *, error: str) -> Job:
        """The worker could not finish the job normally. It becomes unknown, keeps its
        reservation and is never retried automatically."""
        with self._tx() as cx:
            row = self._owned(cx, job_id, worker, token)
            if row["state"] not in ("dispatched", "running"):
                raise QueueError(f"job {job_id} is {row['state']}")
            self._update(cx, job_id, state="unknown", exposure="unknown", error=error)
            self._event(cx, "worker_error", {"error": error}, job=job_id, campaign=row["campaign"])
            return _job(self._row(cx, job_id))

    # -- operator side
    def cancel(self, job_id: str, *, reason: str) -> Job:
        """Cancel a queued job, or ask a claimed job not to start. A running job runs to its end."""
        with self._tx() as cx:
            row = self._row(cx, job_id)
            if row["state"] == "queued":
                self._update(cx, job_id, state="cancelled", cancel_requested=1, error=reason)
                self._event(cx, "cancelled", {"reason": reason}, job=job_id, campaign=row["campaign"])
            elif row["state"] in ("dispatched", "running") and not row["cancel_requested"]:
                self._update(cx, job_id, cancel_requested=1)
                self._event(cx, "cancel_requested", {"reason": reason}, job=job_id, campaign=row["campaign"])
            elif row["state"] == "unknown":
                raise QueueError(f"job {job_id} is unknown; reconcile it with completion evidence")
            return _job(self._row(cx, job_id))

    def reconcile_lost(self) -> list[str]:
        """Mark claimed or running jobs whose worker process is gone as unknown. They keep their
        reservations and are never requeued or replaced."""
        with self._tx() as cx:
            rows = cx.execute("SELECT id,state,worker FROM jobs WHERE state IN ('dispatched','running')").fetchall()
        lost = [row for row in rows if not self._live(WorkerIdentity(**json.loads(row["worker"])))]
        marked = []
        with self._tx() as cx:
            for seen in lost:
                row = self._row(cx, seen["id"])
                if (row["state"], row["worker"]) != (seen["state"], seen["worker"]):
                    continue  # it moved on since we looked
                self._update(cx, row["id"], state="unknown", exposure="unknown", error="worker lost")
                self._event(cx, "worker_lost", {"worker": json.loads(row["worker"]), "was": row["state"]},
                            job=row["id"], campaign=row["campaign"])
                marked.append(row["id"])
        return marked

    def reconcile(self, job_id: str, store: Store, *, note: str) -> Job:
        """Move an unknown job to finished, citing a stored record with the job's run_id as
        completion evidence. Exposure settles only if that record's usage is complete."""
        if not isinstance(note, str) or not note.strip():
            raise QueueError("a reconcile needs a note")
        job = self.job(job_id)
        if job.state != "unknown":
            raise QueueError(f"job {job_id} is {job.state}, not unknown")
        if not store.has_record(job.run_id):
            raise NoEvidence(f"no stored record for run {job.run_id}")
        record = store.get_record(job.run_id)
        if record.run_id != job.run_id or record.scenario != job.request.scenario:
            raise NoEvidence(f"stored record does not match run {job.run_id}")
        if job.run_id not in {entry.run_id for entry in store.index(job.index.study_id)}:
            store.add_index(job.index)
        usage = usage_of(record, paid=is_paid(job.request))
        with self._tx() as cx:
            row = self._row(cx, job_id)
            if row["state"] != "unknown":
                raise QueueError(f"job {job_id} changed to {row['state']} during reconcile")
            previous = Amounts.from_dict(json.loads(row["usage"])) if row["usage"] else None
            merged = usage if previous is None else Amounts(
                usage.usd if usage.usd is not None else previous.usd,
                usage.calls if usage.calls is not None else previous.calls)
            _check_not_lowered(previous, merged)
            sha = record.record_sha256()
            self._update(cx, job_id, state="finished", exposure="settled" if merged.complete else "unknown",
                         usage=canonical_json(merged.as_dict()), record_sha256=sha)
            self._event(cx, "reconciled", {"note": note, "run_id": job.run_id, "record_sha256": sha,
                                           "usage": merged.as_dict(), "settled": merged.complete},
                        job=job_id, campaign=row["campaign"])
            self._note_overrun(cx, row, job.reservation, merged)
            return _job(self._row(cx, job_id))

    def settle(self, job_id: str, usage: Amounts, *, note: str) -> Job:
        """Settle a finished job whose usage was unknown, from complete usage only.
        Known spend can never be lowered; settled usage is immutable."""
        if not usage.complete:
            raise BudgetError("settlement needs complete usage; unknown is never zero")
        if not isinstance(note, str) or not note.strip():
            raise QueueError("a settlement needs a note")
        with self._tx() as cx:
            row = self._row(cx, job_id)
            previous = Amounts.from_dict(json.loads(row["usage"])) if row["usage"] else None
            if row["exposure"] == "settled":
                if previous != usage:
                    raise BudgetError("settled usage is immutable")
                return _job(row)
            if row["state"] != "finished" or row["exposure"] != "unknown":
                raise QueueError(f"job {job_id} is {row['state']}/{row['exposure']}; only finished unknown settles")
            _check_not_lowered(previous, usage)
            self._update(cx, job_id, exposure="settled", usage=canonical_json(usage.as_dict()))
            self._event(cx, "settled", {"note": note, "usage": usage.as_dict()}, job=job_id, campaign=row["campaign"])
            self._note_overrun(cx, row, Amounts.from_dict(json.loads(row["reservation"])), usage)
            return _job(self._row(cx, job_id))

    # -- reading
    def job(self, job_id: str) -> Job:
        with self._tx() as cx:
            return _job(self._row(cx, job_id))

    def jobs(self, *, campaign: str | None = None, state: JobState | None = None) -> list[Job]:
        sql, args = "SELECT * FROM jobs WHERE 1=1", []
        if campaign is not None:
            sql, args = sql + " AND campaign=?", [*args, campaign]
        if state is not None:
            sql, args = sql + " AND state=?", [*args, state]
        with self._tx() as cx:
            return [_job(row) for row in cx.execute(sql + " ORDER BY created, rowid", args)]

    def active_count(self, *, campaign: str | None = None) -> int:
        """Jobs claimed or running: work that may still free or use budget."""
        return sum(job.state in ("dispatched", "running") for job in self.jobs(campaign=campaign))

    def events(self, *, job_id: str | None = None, campaign: str | None = None) -> list[dict[str, Any]]:
        sql, args = "SELECT * FROM events WHERE 1=1", []
        if job_id is not None:
            sql, args = sql + " AND job=?", [*args, job_id]
        if campaign is not None:
            sql, args = sql + " AND campaign=?", [*args, campaign]
        with self._tx() as cx:
            return [dict(row, payload=json.loads(row["payload"])) for row in cx.execute(sql + " ORDER BY seq", args)]
