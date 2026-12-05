"""Which logged verdicts count: each study's official verdict, and the A/A behind an A/B.

- **The first verdict logged for a study is its verdict.** Recomputing it later is a
  recheck: it is logged apart (``verdict_recheck``) and a different result is a mismatch,
  never a replacement. The one exception is a recorded setup rerun (``setup_rerun``, see
  ``study.reruns``): once its pairs have records, a new official verdict that names the rerun
  and the verdict it supersedes (``supersedes_sha256``) becomes the study's verdict. The
  earlier one stays in the log. ``official_heads`` follows that chain; nothing else moves it.
- **An A/A backs a later study** (A/B, integration or pilot) only when its first verdict was
  logged before that study's design was registered, on the same product revision and primary
  check, graded by the same graders, and its scenarios, at their versions, cover every
  scenario of the later study. An A/A whose interval excludes zero blocks every later
  study that shares a scenario with it: the harness is not trustworthy there.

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
from .reruns import SETUP_RERUN

FINDING = "verdict"
RECHECK = "verdict_recheck"
INTERIM = "verdict_interim"  # a verdict computed while pairs were pending: never official
REGISTERED = "design_registered"
EVALUATOR = "evaluator_registered"  # written by improveloop.grading.run.register_evaluator
AA_BLOCK = "aa_interval_excludes_zero"


def first_verdicts(store: Store) -> dict[str, tuple[int, dict[str, Any]]]:
    """Each study's first logged official verdict finding, with its position in the findings log.
    A setup rerun may since have superseded it; ``official_heads`` gives the verdict that counts."""
    out: dict[str, tuple[int, dict[str, Any]]] = {}
    for pos, f in enumerate(store.findings()):
        if f.get("kind") == FINDING and not f["verdict"].get("interim", False):
            out.setdefault(f["verdict"]["study_id"], (pos, f))
    return out


def official_heads(store: Store, *, before: int | None = None,
                   findings: list[dict[str, Any]] | None = None) -> dict[str, tuple[int, dict[str, Any]]]:
    """Each study's official verdict finding, with its position in the findings log: the first
    official verdict, or the latest verdict in its setup-rerun chain. A later verdict replaces the
    current one only when it names a ``setup_rerun`` logged before it, for this study, that reopened
    exactly the current one (``supersedes_sha256 == reopens_sha256 ==`` the current sha256).
    With ``before``, only findings before that position count (the heads as they stood then)."""
    rows = store.findings() if findings is None else findings
    rows = rows if before is None else rows[:before]
    out: dict[str, tuple[int, dict[str, Any]]] = {}
    reruns: dict[tuple[Any, Any], dict[str, Any]] = {}
    for pos, f in enumerate(rows):
        if f.get("kind") == SETUP_RERUN:
            reruns.setdefault((f.get("study_id"), f.get("id")), f)
            continue
        if f.get("kind") != FINDING or f["verdict"].get("interim", False):
            continue
        v = f["verdict"]
        sid = v["study_id"]
        head = out.get(sid)
        if head is None:
            out[sid] = (pos, f)
            continue
        rerun = reruns.get((sid, v.get("setup_rerun")))
        if rerun is not None and v.get("supersedes_sha256") == head[1]["verdict_sha256"] == rerun.get("reopens_sha256"):
            out[sid] = (pos, f)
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


@dataclass(frozen=True)
class Baseline:
    """The A/As that may back a study, in log order."""

    covering: list[dict[str, Any]] = field(default_factory=list)  # official verdicts covering every scenario
    blocking: list[str] = field(default_factory=list)  # A/As on shared scenarios whose interval excludes zero

    @property
    def aa(self) -> dict[str, Any] | None:
        """The A/A whose spread sizes the study: the latest covering no_effect A/A, else the latest.
        It is a calibration gate, not a hurdle: it sets no band on the study's mean."""
        settled = [v for v in self.covering if v["decision"] == "no_effect"]
        return (settled or self.covering or [None])[-1]


def find_baseline(store: Store, *, revision: str | None, check: str, scenarios: Collection[str],
                  evaluator_version: str | None, grader_version: str | None, before: int | None) -> Baseline:
    """The A/As that may back a study on ``scenarios`` (``id@vN`` keys), counting only official
    verdicts as they stood before position ``before`` (the study's registration; None: all of them)."""
    findings = store.findings()
    registry = {f["evaluator_version"]: f.get("grader_version") for f in findings if f.get("kind") == EVALUATOR}
    mine = set(scenarios)
    covering: list[dict[str, Any]] = []
    blocking: list[str] = []
    heads = sorted(official_heads(store, before=before, findings=findings).values(), key=lambda pf: pf[0])
    # A failed A/A whose confirming A/A passed (``study.reconfirm``) no longer blocks or sizes.
    lifted = {f["verdict"].get("reconfirms") for _, f in heads
              if f["verdict"]["kind"] == "aa" and f["verdict"].get("reconfirms")
              and f["verdict"]["decision"] == "no_effect"}
    for _, f in heads:
        v = f["verdict"]
        if v["kind"] != "aa" or v["product_revision"] != revision or v["primary_check"] != check:
            continue
        if v["study_id"] in lifted:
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
