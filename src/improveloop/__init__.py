"""improveloop: a self-improvement loop for agent and multi-agent systems."""

from .boundary import BOUNDARY_VERSION, Limits, ModelRoute, Product, Replayable, RunRequest
from .levers import LEVERS_VERSION, Lever, LeverManifest, load_levers
from .records import (
    RUN_RECORD_VERSION,
    AgentInfo,
    Event,
    OutcomeState,
    ProductCheck,
    ProductRef,
    RunRecord,
    ScenarioRef,
    StateSnapshot,
    StopReason,
    Usage,
    canonical_sha256,
    known_total,
    outcome_state,
    snapshot,
)

__all__ = [
    "BOUNDARY_VERSION", "LEVERS_VERSION", "RUN_RECORD_VERSION",
    "AgentInfo", "Event", "Lever", "LeverManifest", "Limits", "ModelRoute", "OutcomeState",
    "Product", "ProductCheck", "ProductRef", "Replayable", "RunRecord", "RunRequest",
    "ScenarioRef", "StateSnapshot", "StopReason", "Usage",
    "canonical_sha256", "known_total", "load_levers", "outcome_state", "snapshot",
]
