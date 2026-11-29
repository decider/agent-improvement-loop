"""The run record: the one closed record a product returns for each run.

Frozen interface (version 1). Graders never edit a record; they append check
results that cite the record's ``record_sha256``. A value that was not observed
is ``None`` (unknown), never zero.
"""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

RUN_RECORD_VERSION = 1


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class StopReason(str, Enum):
    """Why a run stopped. A closed set; the reason fixes the outcome state."""

    completed = "completed"            # the product reached its own end
    step_limit = "step_limit"          # hit the run's step limit
    cost_limit = "cost_limit"          # hit the run's spend limit
    time_limit = "time_limit"          # hit the run's wall-clock limit
    operator_stop = "operator_stop"    # a person or the loop stopped it
    refused_before_start = "refused_before_start"  # setup refused before any model call
    error = "error"                    # the product crashed mid-run
    unknown = "unknown"                # the reason was not recorded


class OutcomeState(str, Enum):
    known = "known"
    censored = "censored"
    invalid_setup = "invalid_setup"
    unknown = "unknown"


OUTCOME_STATE: dict[StopReason, OutcomeState] = {
    StopReason.completed: OutcomeState.known,
    StopReason.step_limit: OutcomeState.censored,
    StopReason.cost_limit: OutcomeState.censored,
    StopReason.time_limit: OutcomeState.censored,
    StopReason.operator_stop: OutcomeState.censored,
    StopReason.refused_before_start: OutcomeState.invalid_setup,
    StopReason.error: OutcomeState.unknown,
    StopReason.unknown: OutcomeState.unknown,
}


def outcome_state(reason: StopReason) -> OutcomeState:
    """Censored runs are not failures; invalid setup is not behaviour."""
    return OUTCOME_STATE[reason]


class ProductRef(_Strict):
    name: str
    revision: str = Field(description="Code revision or content hash of the product as run.")


class ScenarioRef(_Strict):
    id: str
    version: int = Field(ge=1)
    split: Literal["dev", "heldout"] = "dev"
    tags: tuple[str, ...] = ()


class StateSnapshot(_Strict):
    """A snapshot of every field a check reads. ``data`` may be omitted when large;
    ``sha256`` is always the hash of the canonical JSON of the full state."""

    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    data: dict[str, Any] | None = None
    ref: str | None = Field(default=None, description="Path or URI of the full state when data is omitted.")


class AgentInfo(_Strict):
    agent_id: str
    role: str
    model: str | None = Field(default=None, description="Model that served this agent; None if unknown.")


EventKind = Literal["message", "tool_call", "tool_result", "handoff", "state_change", "error", "note"]


class Event(_Strict):
    seq: int = Field(ge=0, description="Contiguous from 0.")
    actor: str = Field(description="An agent_id, 'user', 'environment' or 'system'.")
    kind: EventKind
    content: str | None = None
    data: dict[str, Any] = Field(default_factory=dict)
    at: str | None = Field(default=None, description="ISO-8601 time if known.")


class Usage(_Strict):
    """One model's usage in the run. Every number is a count or None (unknown)."""

    role: str
    model: str | None
    calls: int | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cost_usd: float | None = None


CheckResult = Literal["pass", "fail", "inconclusive"]


class ProductCheck(_Strict):
    """A check the product's own environment ran (for example a database match)."""

    name: str
    result: CheckResult
    value: float | None = None
    detail: str | None = None


class RunRecord(_Strict):
    schema_version: Literal[1] = RUN_RECORD_VERSION
    run_id: str
    product: ProductRef
    scenario: ScenarioRef
    seed: int | None = None
    config: dict[str, Any] = Field(default_factory=dict, description="Lever values used for this run.")
    config_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    agents: tuple[AgentInfo, ...]
    start_state: StateSnapshot
    end_state: StateSnapshot
    events: tuple[Event, ...]
    stop_reason: StopReason
    evidence_complete: bool
    missing_evidence: tuple[str, ...] = Field(default=(), description="What is missing when evidence_complete is false.")
    usage: tuple[Usage, ...] = ()
    product_checks: tuple[ProductCheck, ...] = ()
    started_at: str | None = None
    ended_at: str | None = None

    @model_validator(mode="after")
    def _consistent(self) -> "RunRecord":
        if [e.seq for e in self.events] != list(range(len(self.events))):
            raise ValueError("events must be numbered 0..n-1 in order")
        actors = {a.agent_id for a in self.agents} | {"user", "environment", "system"}
        unknown = sorted({e.actor for e in self.events} - actors)
        if unknown:
            raise ValueError(f"events name unknown actors: {unknown}")
        if self.evidence_complete and self.missing_evidence:
            raise ValueError("evidence_complete is true but missing_evidence is not empty")
        if not self.evidence_complete and not self.missing_evidence:
            raise ValueError("say what is missing when evidence_complete is false")
        if self.config_sha256 != canonical_sha256(self.config):
            raise ValueError("config_sha256 does not match config")
        return self

    @property
    def outcome_state(self) -> OutcomeState:
        return outcome_state(self.stop_reason)

    def history(self, agent_id: str) -> list[Event]:
        """Events this agent produced or received (messages, tool calls and results)."""
        return [e for e in self.events if e.actor == agent_id or e.data.get("to") == agent_id]

    def record_sha256(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


def canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def snapshot(state: dict[str, Any], *, keep_data: bool = True, ref: str | None = None) -> StateSnapshot:
    return StateSnapshot(sha256=canonical_sha256(state), data=state if keep_data else None, ref=ref)


def known_total(values: list[float | int | None]) -> tuple[float, int]:
    """Sum of known values and the count of unknowns. Unknown is never zero."""
    known = [v for v in values if v is not None]
    return float(sum(known)), len(values) - len(known)
