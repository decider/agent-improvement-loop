"""Failure census: one row per unit, naming its first blocker.

The spec (counting unit, cohort, ordered stages, rubric version) is hashed and
registered in the findings log before any row is counted. Rows add up to the
cohort. Censored, invalid-setup and unknown units are counted apart. A cause
label other than ``unknown`` must quote the record verbatim and cite its hash.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..records import OutcomeState, RunRecord, canonical_sha256
from ..store import Store
from .evidence import load_runs, now, one_revision, passed, pick_checks

REGISTERED = "census_registered"
RowStatus = Literal["passed", "blocked", "censored", "invalid_setup", "unknown"]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Stage(_Strict):
    """A stage passes when every one of its checks passes."""

    name: str
    checks: tuple[str, ...] = Field(min_length=1)


class CensusSpec(_Strict):
    census_id: str
    unit: str = Field(default="run", description="What one row counts, e.g. 'run'.")
    cohort: tuple[str, ...] = Field(min_length=1, description="Run ids, one per unit.")
    stages: tuple[Stage, ...] = Field(min_length=1, description="In pipeline order.")
    rubric_version: str
    evaluator_version: str

    @model_validator(mode="after")
    def _unique(self) -> "CensusSpec":
        if len(set(self.cohort)) != len(self.cohort):
            raise ValueError("cohort run ids must be unique")
        if len({s.name for s in self.stages}) != len(self.stages):
            raise ValueError("stage names must be unique")
        return self

    def sha256(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


class CauseLabel(_Strict):
    label: str
    quote: str | None = None
    record_sha256: str | None = None


class CauseRefused(ValueError):
    """A cause label without verbatim evidence from the record."""


class CensusRow(_Strict):
    spec_sha256: str
    unit_id: str
    record_sha256: str | None
    status: RowStatus
    first_blocker: str | None = None
    reached: tuple[str, ...] = ()
    cause: CauseLabel | None = None

    @model_validator(mode="after")
    def _blocker(self) -> "CensusRow":
        if (self.status == "blocked") != (self.first_blocker is not None):
            raise ValueError("a row names a first blocker exactly when it is blocked")
        return self


class Census(_Strict):
    spec: CensusSpec
    spec_sha256: str
    rows: tuple[CensusRow, ...]

    @model_validator(mode="after")
    def _adds_up(self) -> "Census":
        if self.spec_sha256 != self.spec.sha256():
            raise ValueError("spec changed after it was hashed")
        if any(r.spec_sha256 != self.spec_sha256 for r in self.rows):
            raise ValueError("a row was counted under another spec")
        if tuple(r.unit_id for r in self.rows) != self.spec.cohort:
            raise ValueError("rows must be exactly one per cohort unit")
        return self

    def counts(self) -> dict[str, Any]:
        statuses = [r.status for r in self.rows]
        out: dict[str, Any] = {s: statuses.count(s) for s in ("passed", "blocked", "censored", "invalid_setup", "unknown")}
        out["total"] = len(self.rows)
        out["blocked_by_stage"] = {s.name: sum(r.first_blocker == s.name for r in self.rows) for s in self.spec.stages}
        return out

    def stage_rates(self) -> list[dict[str, Any]]:
        """Blocked count per stage over all units, and over units that reached the stage."""
        total = len(self.rows)
        out = []
        for stage in self.spec.stages:
            blocked = sum(r.first_blocker == stage.name for r in self.rows)
            reached = sum(stage.name in r.reached for r in self.rows)
            out.append({"stage": stage.name, "blocked": blocked, "all_units": total,
                        "rate_of_all": blocked / total if total else None, "reached": reached,
                        "rate_of_reached": blocked / reached if reached else None})
        return out


def _strings(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [s for v in value.values() for s in _strings(v)]
    if isinstance(value, (list, tuple)):
        return [s for v in value for s in _strings(v)]
    return []


def label_cause(record: RunRecord | None, label: str, quote: str | None) -> CauseLabel:
    """A checked cause label. Refuses a non-unknown label whose quote is not in the record."""
    if label == "unknown":
        return CauseLabel(label=label, quote=quote, record_sha256=record.record_sha256() if record else None)
    if record is None:
        raise CauseRefused(f"label {label!r} needs a record to quote")
    if not quote or not quote.strip():
        raise CauseRefused(f"label {label!r} needs a verbatim quote from the record")
    if not any(quote in s for s in _strings(record.model_dump(mode="json"))):
        raise CauseRefused(f"label {label!r}: quote not found verbatim in record {record.run_id}")
    return CauseLabel(label=label, quote=quote, record_sha256=record.record_sha256())


def register_census(store: Store, spec: CensusSpec, *, at: str | None = None) -> str:
    """Hash the spec and log it before any row is counted. Idempotent."""
    digest = spec.sha256()
    if digest not in registered_specs(store):
        store.add_finding({"kind": REGISTERED, "census_id": spec.census_id, "spec_sha256": digest,
                           "spec": spec.model_dump(mode="json"), "at": at or now()})
    return digest


def registered_specs(store: Store) -> set[str]:
    return {f["spec_sha256"] for f in store.findings() if f.get("kind") == REGISTERED}


def run_census(
    store: Store, spec: CensusSpec, causes: Mapping[str, tuple[str, str | None]] | None = None,
    *, at: str | None = None,
) -> Census:
    """Count the cohort under a registered spec and log the census.

    ``causes`` maps a unit id to (label, verbatim quote); every label is checked.
    """
    digest = spec.sha256()
    if digest not in registered_specs(store):
        raise ValueError("register the census spec before counting rows")
    records = load_runs(store, spec.cohort, purpose=f"census {spec.census_id}")
    one_revision(records.values())
    names = [c for s in spec.stages for c in s.checks]
    _, checks = pick_checks(store, records, names, spec.evaluator_version)
    causes = causes or {}
    unknown_causes = set(causes) - set(spec.cohort)
    if unknown_causes:
        raise ValueError(f"causes name units outside the cohort: {sorted(unknown_causes)}")
    rows = []
    for unit in spec.cohort:
        record = records.get(unit)
        status: RowStatus = "unknown"
        blocker, reached = None, []
        if record is not None:
            state = record.outcome_state
            if state is OutcomeState.censored:
                status = "censored"
            elif state is OutcomeState.invalid_setup:
                status = "invalid_setup"
            elif state is OutcomeState.known:
                status = "passed"
                for stage in spec.stages:
                    reached.append(stage.name)
                    results = [passed(checks.get(unit, {}).get(c)) for c in stage.checks]
                    if False in results:
                        status, blocker = "blocked", stage.name
                        break
                    if None in results:
                        status = "unknown"
                        break
        cause = label_cause(record, *causes[unit]) if unit in causes else None
        rows.append(CensusRow(spec_sha256=digest, unit_id=unit, status=status, first_blocker=blocker,
                              reached=tuple(reached), cause=cause,
                              record_sha256=record.record_sha256() if record else None))
    census = Census(spec=spec, spec_sha256=digest, rows=tuple(rows))
    store.add_finding({"kind": "census", "census_id": spec.census_id, "spec_sha256": digest,
                       "counts": census.counts(), "stage_rates": census.stage_rates(), "at": at or now()})
    return census
