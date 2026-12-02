"""Setup reruns: what a setup fault is, and the findings that record each rerun.

A setup fault is a run that crashed before the product could grade it: stop reason ``error``,
incomplete evidence and no pass or fail on the primary check (``is_setup_fault``, the one
definition). It says nothing about the change under test, for example a provider account that ran
out of credits mid-study.

A pair is eligible for a setup rerun when at least one arm is a setup fault and the other arm is a
setup fault or completed (``pair_is_setup_fault``). A censored arm (a limit), an invalid setup
(``refused_before_start``), a run with no record and a completed pair are never eligible: errors
stay unknown unless a rerun is recorded.

Each rerun is a ``setup_rerun`` finding, written before anything is submitted. It names the pairs it
supersedes (with their run ids), the new pairs that take their place (same scenario and seed, a new
replicate), the reason, who and when, and the official verdict it reopens. Original runs stay in the
store and index; the verdict and summaries leave the superseded pairs out and count them apart.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ..checks import CheckResult
from ..records import OutcomeState, RunRecord, ScenarioRef, StopReason
from ..store import Store
from .evidence import passed, scenario_key

SETUP_RERUN = "setup_rerun"

PairKey = tuple[str, int | None, int]  # (scenario key, seed, replicate)


def is_setup_fault(record: RunRecord | None, primary: CheckResult | None) -> bool:
    """Whether a run crashed before the product could grade it: stop reason ``error``, incomplete evidence
    and no pass or fail on the primary check. The one definition of a setup fault."""
    return (record is not None and record.stop_reason is StopReason.error and not record.evidence_complete
            and passed(primary) is None)


def pair_is_setup_fault(control: RunRecord | None, treatment: RunRecord | None,
                        control_check: CheckResult | None, treatment_check: CheckResult | None) -> bool:
    """Whether a pair may be rerun: at least one arm is a setup fault and the other is a setup fault or
    completed. A censored or invalid arm, or a missing record, makes the pair ineligible."""
    arms = ((control, control_check), (treatment, treatment_check))
    if control is None or treatment is None:
        return False
    faults = [is_setup_fault(r, c) for r, c in arms]
    return any(faults) and all(f or (r is not None and r.outcome_state is OutcomeState.known)
                               for f, (r, _) in zip(faults, arms))


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RerunPair(_Strict):
    """One matched pair: scenario, seed, replicate and the run id of each arm."""

    scenario: ScenarioRef
    seed: int | None
    replicate: int
    run_ids: dict[str, str]

    @property
    def key(self) -> PairKey:
        return (scenario_key(self.scenario), self.seed, self.replicate)


class RerunLink(_Strict):
    superseded: RerunPair
    rerun: RerunPair


class SetupRerun(_Strict):
    """A recorded setup rerun. Logged once, before any of its runs is submitted."""

    id: str
    study_id: str
    reason: str = Field(min_length=1)
    reopens_sha256: str = Field(description="The official verdict this rerun reopens; the next official verdict "
                                "supersedes it.")
    design_sha256: str
    product_revision: str
    pairs: tuple[RerunLink, ...] = Field(min_length=1)
    by: str
    at: str

    def finding(self) -> dict[str, Any]:
        return {"kind": SETUP_RERUN, **self.model_dump(mode="json")}


def setup_reruns(store: Store, study_id: str, findings: Sequence[dict[str, Any]] | None = None) -> list[SetupRerun]:
    """The study's setup reruns, in log order."""
    rows = store.findings() if findings is None else findings
    return [SetupRerun.model_validate({k: v for k, v in f.items() if k != "kind"})
            for f in rows if f.get("kind") == SETUP_RERUN and f.get("study_id") == study_id]


def superseded_keys(reruns: Iterable[SetupRerun]) -> set[PairKey]:
    """Every pair some setup rerun replaced (originals, and reruns that were rerun again)."""
    return {link.superseded.key for r in reruns for link in r.pairs}


def rerun_pairs(reruns: Iterable[SetupRerun]) -> dict[PairKey, RerunPair]:
    """Every pair a setup rerun added, by key (including ones a later rerun superseded)."""
    return {link.rerun.key: link.rerun for r in reruns for link in r.pairs}
