"""Integrity checks on a run record that its frozen model cannot make itself.

``RunRecord`` is frozen at version 1, so checks added later live here. Workers
refuse to store a record with any problem: the job becomes unknown and the
problem is logged.
"""

from __future__ import annotations

from .records import RunRecord, canonical_sha256


def check_record(record: RunRecord) -> list[str]:
    """Problems with a record. An inline snapshot must hash to its stated sha256."""
    problems = []
    for name in ("start_state", "end_state"):
        snap = getattr(record, name)
        if snap.data is not None and canonical_sha256(snap.data) != snap.sha256:
            problems.append(f"{name}.data does not hash to {name}.sha256")
    return problems
