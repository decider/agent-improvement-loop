"""Confirming A/A after a failed one (since 2026-12-05).

A failed A/A (its interval excludes zero) blocks every study on its scenarios and revision. Most often the
harness is at fault; sometimes it is the false alarm the A/A's own alpha allows. To tell them apart:

1. Investigate the failed A/A and record what was checked: ``record_investigation`` (finding
   ``aa_investigation``). It is refused unless the study's official verdict is a failed A/A.
2. Register one fresh A/A with ``reconfirms: <failed A/A>`` on the same revision and primary check, over
   the same scenarios or a superset, after the investigation. A failed A/A is reconfirmed at most once.
3. Its verdict passes only if its own interval includes zero and so does the interval of both A/As'
   pairs pooled. Otherwise it fails like any A/A (``aa_interval_excludes_zero``) and the block stays.

A passing confirmation lifts the failed A/A's block (``baseline.find_baseline``); the failed A/A stays in
the log, is no longer used for sizing, and both verdicts are reported.
"""

from __future__ import annotations

from typing import Any

from ..store import Store
from .baseline import AA_BLOCK, official_heads
from .design import StudyDesign
from .evidence import now, scenario_key

INVESTIGATION = "aa_investigation"
POOLED_BLOCK = "pooled_aa_interval_excludes_zero"


class InvestigationRefused(ValueError):
    pass


def _failed_aa(store: Store, study_id: str) -> dict[str, Any] | None:
    found = official_heads(store).get(study_id)
    if found is None:
        return None
    v = found[1]["verdict"]
    return v if v["kind"] == "aa" and AA_BLOCK in v["reasons"] else None


def record_investigation(store: Store, study_id: str, *, by: str, finding: str, at: str | None = None) -> dict:
    """Record what was checked after a failed A/A. Needed before a confirming A/A can register."""
    if not finding or len(finding.strip()) < 20:
        raise InvestigationRefused("an investigation records what was checked and found (at least 20 characters)")
    if _failed_aa(store, study_id) is None:
        raise InvestigationRefused(f"{study_id} has no official failed A/A verdict to investigate")
    entry = {"kind": INVESTIGATION, "study_id": study_id, "by": by, "finding": finding.strip(), "at": at or now()}
    store.add_finding(entry)
    return entry


def investigations(store: Store, study_id: str, *, before: int | None = None) -> list[dict]:
    found = store.findings()
    if before is not None:
        found = found[:before]
    return [f for f in found if f.get("kind") == INVESTIGATION and f.get("study_id") == study_id]


def reconfirm_problems(store: Store, design: StudyDesign, *, revision: str | None,
                       before: int | None = None) -> list[str]:
    """Refusals for a confirming A/A; empty for every other design. ``before`` is the design's registration
    position (None: not registered yet, so everything logged so far counts)."""
    if design.reconfirms is None:
        return []
    target = design.reconfirms
    failed = _failed_aa(store, target)
    if failed is None:
        return [f"reconfirms {target}: its official verdict is not a failed A/A"]
    problems = []
    if failed["product_revision"] != revision:
        problems.append(f"reconfirms {target}: it ran product revision {failed['product_revision']}, not {revision}")
    if failed["primary_check"] != design.primary.check:
        problems.append(f"reconfirms {target}: its primary check is {failed['primary_check']}, not "
                        f"{design.primary.check}")
    mine = {scenario_key(s) for s in design.scenarios}
    if not set(failed["scenarios"]) <= mine:
        problems.append(f"reconfirms {target}: it must cover the failed A/A's scenarios")
    if not investigations(store, target, before=before):
        problems.append(f"reconfirms {target}: record an investigation of it first (record_investigation)")
    others = {f["study_id"] for f in store.findings() if f.get("kind") == "design_registered"} - {design.study_id}
    for sid in sorted(others):
        try:
            data = store.get_design(sid).get("design", {})
        except (OSError, ValueError):
            continue
        if data.get("reconfirms") == target:
            problems.append(f"reconfirms {target}: {sid} already reconfirms it; a failed A/A is reconfirmed once")
    return problems

