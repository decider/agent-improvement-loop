"""Shared evidence rules: load records, refuse stale or pooled checks, read costs.

A check result counts only for the record it cites, the evaluator version being
judged and the product revision being judged. Anything else is refused, never
silently mixed in.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone

from ..checks import CheckResult
from ..records import RunRecord, ScenarioRef, known_total
from ..store import Store
from . import heldout


class StaleEvidence(ValueError):
    """Evidence from another evaluator version, product revision or record."""


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def scenario_key(scenario: ScenarioRef) -> str:
    return f"{scenario.id}@v{scenario.version}"


def load_runs(store: Store, run_ids: Iterable[str], *, purpose: str, by: str = "loop") -> dict[str, RunRecord]:
    """Records that exist, by run id. Reading a held-out record is logged."""
    out: dict[str, RunRecord] = {}
    for run_id in run_ids:
        if store.has_record(run_id):
            record = store.get_record(run_id)
            if record.scenario.split == "heldout":
                heldout.log_exposure(store, record.scenario, "read", run_ids=(run_id,), by=by, reason=purpose)
            out[run_id] = record
    return out


def one_revision(records: Iterable[RunRecord], expected: str | None = None) -> str | None:
    """The single product revision of these records; refuses to pool across revisions."""
    revisions = {r.product.revision for r in records}
    if len(revisions) > 1:
        raise StaleEvidence(f"records come from different product revisions {sorted(revisions)}; judge each apart")
    found = next(iter(revisions), None)
    if expected is not None and found is not None and found != expected:
        raise StaleEvidence(f"records ran product revision {found!r}, not {expected!r}")
    return found


def pick_checks(
    store: Store, records: Mapping[str, RunRecord], names: Iterable[str], evaluator_version: str | None = None
) -> tuple[str | None, dict[str, dict[str, CheckResult]]]:
    """One check result per (run, check name), all from one evaluator version.

    With no version named, the checks found must share one version. A run graded
    only by another version, a check citing another record, or two disagreeing
    results from the same version is refused.
    """
    wanted = set(names)
    found: dict[str, list[CheckResult]] = {}
    for run_id, record in records.items():
        digest = record.record_sha256()
        for c in store.checks(run_id):
            if c.check not in wanted:
                continue
            if c.record_sha256 != digest:
                raise StaleEvidence(f"check {c.check} on {run_id} cites another record")
            found.setdefault(run_id, []).append(c)
    versions = {c.evaluator_version for cs in found.values() for c in cs}
    if evaluator_version is None:
        if len(versions) > 1:
            raise StaleEvidence(f"checks from evaluator versions {sorted(versions)}; name one, do not pool")
        evaluator_version = next(iter(versions), None)
    picked: dict[str, dict[str, CheckResult]] = {}
    for run_id, cs in found.items():
        mine = [c for c in cs if c.evaluator_version == evaluator_version]
        stale = sorted({c.check for c in cs} - {c.check for c in mine})
        if stale:
            raise StaleEvidence(f"{run_id} has {stale} only from another evaluator version; regrade it")
        row: dict[str, CheckResult] = {}
        for c in mine:
            prior = row.get(c.check)
            if prior is not None and (prior.result, prior.value) != (c.result, c.value):
                raise StaleEvidence(f"{run_id} has disagreeing {c.check} results from {evaluator_version}")
            row[c.check] = c
        picked[run_id] = row
    return evaluator_version, picked


def passed(check: CheckResult | None) -> bool | None:
    """True or False for pass or fail; None when inconclusive or missing."""
    if check is None or check.result == "inconclusive":
        return None
    return check.result == "pass"


def numeric(check: CheckResult | None) -> float | None:
    """A check's value, else 1 or 0 for pass or fail, else None."""
    if check is None:
        return None
    if check.value is not None:
        return check.value
    p = passed(check)
    return None if p is None else float(p)


def run_cost(record: RunRecord) -> float | None:
    """Total model cost of a run; None if any part is unknown or nothing was reported."""
    costs = [u.cost_usd for u in record.usage]
    if not costs or any(c is None for c in costs):
        return None
    return float(sum(c for c in costs if c is not None))


def known_total_cost(records: Iterable[RunRecord]) -> tuple[float, int]:
    """Sum of known run costs and the count of runs whose cost is unknown."""
    return known_total([run_cost(r) for r in records])
