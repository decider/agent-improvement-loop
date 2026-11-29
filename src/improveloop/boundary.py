"""The product boundary: the only way the loop reaches a product.

Frozen interface (version 1). A product implements ``Product``. The loop never
imports product internals; it lists scenarios, asks for runs and reads run
records. Products that can re-run saved model outputs through their own
downstream code for free also implement ``Replayable``.
"""

from __future__ import annotations

from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from .levers import LeverManifest
from .records import RunRecord, ScenarioRef

BOUNDARY_VERSION = 1


class Limits(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    max_steps: int | None = Field(default=None, ge=1)
    max_cost_usd: float | None = Field(default=None, gt=0)
    timeout_s: float | None = Field(default=None, gt=0)


class ModelRoute(BaseModel):
    """How one role reaches a model. ``scripted`` makes no model call."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    role: str
    transport: Literal["api", "local", "cli", "scripted"]
    model: str = Field(description="Provider model string, e.g. 'anthropic/<model>' or 'ollama/<model>'.")
    options: dict[str, Any] = Field(default_factory=dict)


class RunRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    run_id: str
    scenario: ScenarioRef
    seed: int | None = None
    config: dict[str, Any] = Field(default_factory=dict, description="Lever values; keys from the levers file.")
    routes: tuple[ModelRoute, ...] = ()
    limits: Limits = Limits()


@runtime_checkable
class Product(Protocol):
    """What a product must offer the loop."""

    name: str

    def revision(self) -> str:
        """Code revision or content hash of the product as it will run."""

    def levers(self) -> LeverManifest:
        """The product's levers file."""

    def scenarios(self) -> list[ScenarioRef]:
        """Scenarios this product can run, dev and held-out."""

    def run(self, request: RunRequest) -> RunRecord:
        """Run one scenario and return its closed record. Must not raise for
        ordinary failures: a crash returns stop_reason 'error'; a setup refusal
        before any model call returns 'refused_before_start'."""


@runtime_checkable
class Replayable(Protocol):
    def replay(self, request: RunRequest, saved_outputs: list[dict[str, Any]]) -> RunRecord:
        """Re-run with recorded model outputs instead of model calls (no spend)."""
