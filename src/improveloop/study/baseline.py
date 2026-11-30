"""Which logged verdicts count: each study's first verdict, and the A/A behind an A/B.

- **The first verdict logged for a study is its verdict.** Recomputing it later is a
  recheck: it is logged apart (``verdict_recheck``) and a different result is a mismatch,
  never a replacement.
- **An A/A backs a later study** (A/B, integration or pilot) only when its first verdict was
  logged before that study's design was registered, on the same product revision and primary
  check, graded by the same graders, and its scenarios, at their versions, cover every
  scenario of the later study.

"Same graders" means the same grader version (grader code, config, thresholds and judge
models; ``improveloop.grading.grader_version``), read from the ``evaluator_registered``
findings that ``grade_runs`` writes. The evaluator version itself also hashes the scenario
list, so it differs between an A/A and an A/B on a subset; equal evaluator versions still
match when no registration exists (older stores).
"""

from __future__ import annotations

from collections.abc import Collection
from dataclasses import dataclass, field
from typing import Any

from ..store import Store

FINDING = "verdict"
RECHECK = "verdict_recheck"
INTERIM = "verdict_interim"  # a verdict computed while pairs were pending: never official
REGISTERED = "design_registered"
EVALUATOR = "evaluator_registered"  # written by improveloop.grading.run.register_evaluator
AA_BLOCK = "aa_interval_excludes_zero"


def first_verdicts(store: Store) -> dict[str, tuple[int, dict[str, Any]]]:
    """Each study's first logged verdict finding, with its position in the findings log."""
    out: dict[str, tuple[int, dict[str, Any]]] = {}
    for pos, f in enumerate(store.findings()):
        if f.get("kind") == FINDING and not f["verdict"].get("interim", False):
            out.setdefault(f["verdict"]["study_id"], (pos, f))
    return out


def registered_at(store: Store, study_id: str) -> int | None:
    """Position of the study's design registration in the findings log, or None if not registered."""
    for pos, f in enumerate(store.findings()):
        if f.get("kind") == REGISTERED and f.get("study_id") == study_id:
            return pos
    return None


def grader_version_of(store: Store, evaluator_version: str | None) -> str | None:
    """The grader version an evaluator version was registered with, or None."""
    if evaluator_version is None:
        return None
    for f in store.findings():
        if f.get("kind") == EVALUATOR and f.get("evaluator_version") == evaluator_version:
            return f.get("grader_version")
    return None


def aa_band(v: dict[str, Any]) -> float:
    """The noise band an A/A verdict sets: the larger edge of its interval if it decided no_effect, else 0."""
    if v.get("kind") != "aa" or v.get("decision") != "no_effect" or v.get("ci_low") is None:
        return 0.0
    return max(abs(v["ci_low"]), abs(v["ci_high"]))


@dataclass(frozen=True)
class Baseline:
    """The A/As that may back a study, in log order."""

    covering: list[dict[str, Any]] = field(default_factory=list)  # first verdicts covering every scenario
    blocking: list[str] = field(default_factory=list)  # A/As on shared scenarios whose interval excludes zero

    @property
    def aa(self) -> dict[str, Any] | None:
        """The A/A that sets the band and the variance: the latest covering no_effect A/A, else the latest."""
        settled = [v for v in self.covering if v["decision"] == "no_effect"]
        return (settled or self.covering or [None])[-1]

    @property
    def band(self) -> float:
        return aa_band(self.aa) if self.aa else 0.0


def find_baseline(store: Store, *, revision: str | None, check: str, scenarios: Collection[str],
                  evaluator_version: str | None, grader_version: str | None, before: int | None) -> Baseline:
    """The A/As that may back a study on ``scenarios`` (``id@vN`` keys), counting only first
    verdicts logged before position ``before`` (the study's registration; None: all of them)."""
    findings = store.findings()
    limit = len(findings) if before is None else before
    registry = {f["evaluator_version"]: f.get("grader_version") for f in findings if f.get("kind") == EVALUATOR}
    mine = set(scenarios)
    covering: list[dict[str, Any]] = []
    blocking: list[str] = []
    for pos, f in sorted(first_verdicts(store).values(), key=lambda pf: pf[0]):
        v = f["verdict"]
        if v["kind"] != "aa" or pos >= limit or v["product_revision"] != revision or v["primary_check"] != check:
            continue
        theirs_gv = v.get("grader_version") or registry.get(v["evaluator_version"])
        same = ((grader_version is not None and theirs_gv == grader_version)
                or (evaluator_version is not None and v["evaluator_version"] == evaluator_version))
        if not same:
            continue
        theirs = set(v["scenarios"])
        if AA_BLOCK in v["reasons"] and mine & theirs:
            blocking.append(v["study_id"])
        if mine <= theirs:
            covering.append(v)
    return Baseline(covering=covering, blocking=blocking)
