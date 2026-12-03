"""The held-out exposure ledger.

Every read or run of a held-out scenario is logged in the findings log. Runs
count as held-out evidence only when they belong to the scenario's first
exposure, and that exposure was a run. After that the scenario is development
evidence.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from ..records import ScenarioRef
from ..store import Store

EXPOSURE = "heldout_exposure"


def _key(scenario: ScenarioRef) -> str:
    return f"{scenario.id}@v{scenario.version}"


def log_exposure(
    store: Store, scenario: ScenarioRef, action: Literal["read", "run"], *,
    run_ids: tuple[str, ...] = (), by: str = "loop", reason: str = "", at: str | None = None,
) -> None:
    """Log one read or run of a held-out scenario. Dev scenarios are not logged."""
    if scenario.split != "heldout":
        return
    store.add_finding({
        "kind": EXPOSURE, "scenario": _key(scenario), "action": action, "run_ids": list(run_ids),
        "by": by, "reason": reason, "at": at or datetime.now(timezone.utc).isoformat(timespec="seconds"),
    })


def exposures(store: Store, scenario: ScenarioRef | None = None) -> list[dict[str, Any]]:
    rows = [f for f in store.findings() if f.get("kind") == EXPOSURE]
    return rows if scenario is None else [f for f in rows if f["scenario"] == _key(scenario)]


def is_exposed(store: Store, scenario: ScenarioRef) -> bool:
    return bool(exposures(store, scenario))


def runs_logged(store: Store, scenario: ScenarioRef, run_ids: tuple[str, ...]) -> bool:
    """Whether one logged run exposure of this scenario already holds every one of these run ids."""
    wanted = set(run_ids)
    return bool(wanted) and any(f["action"] == "run" and wanted <= set(f["run_ids"]) for f in exposures(store, scenario))


def first_run_by(store: Store, scenario: ScenarioRef, run_ids: set[str]) -> bool:
    """Whether the scenario's first exposure was a run of only these run ids (or it has none yet)."""
    rows = exposures(store, scenario)
    return not rows or (rows[0]["action"] == "run" and bool(rows[0]["run_ids"]) and set(rows[0]["run_ids"]) <= run_ids)


def evidence_class(store: Store, scenario: ScenarioRef, run_id: str) -> Literal["heldout", "development"]:
    """Held-out only if this run was part of the scenario's first exposure, a run."""
    if scenario.split != "heldout":
        return "development"
    rows = exposures(store, scenario)
    first = rows[0] if rows else None
    if first and first["action"] == "run" and run_id in first["run_ids"]:
        return "heldout"
    return "development"
