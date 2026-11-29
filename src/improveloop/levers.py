"""The levers file: what the loop may change in a product, and what it must not.

Frozen interface (version 1). A product ships ``levers.yaml``. The research
agent may edit only paths and config keys listed under ``levers``; CI fails a
change that touches ``protected`` paths while a study is open.
"""

from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

LEVERS_VERSION = 1

LeverKind = Literal[
    "instructions",      # prompt and policy text
    "context",           # which facts go in and how they are laid out
    "tool_contract",     # tool descriptions, schemas, which tools are offered
    "format",            # input encoding and output format
    "post_processing",   # deterministic code after the model
    "model_settings",    # effort, output budget, temperature (not the pinned model)
    "cost",              # cache layout, input size
    "orchestration",     # handoffs, routing, agent roster
    "other",
]


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class Lever(_Strict):
    id: str = Field(pattern=r"^[a-z][a-z0-9_.-]*$")
    kind: LeverKind
    description: str = Field(min_length=10)
    paths: tuple[str, ...] = Field(default=(), description="Glob patterns, relative to the product root.")
    config_keys: tuple[str, ...] = Field(default=(), description="Keys in the run config this lever sets.")

    @model_validator(mode="after")
    def _targets(self) -> "Lever":
        if not self.paths and not self.config_keys:
            raise ValueError(f"lever {self.id} names no paths and no config keys")
        return self


class LeverManifest(_Strict):
    version: Literal[1] = LEVERS_VERSION
    product: str
    levers: tuple[Lever, ...]
    protected: tuple[str, ...] = Field(
        description="Globs the research agent must not edit: graders, datasets, held-out cases, "
        "simulated users, mocks, budgets, model pins, safety gates."
    )
    model_pins: dict[str, str] = Field(default_factory=dict, description="Role -> model, set by the owner only.")

    @model_validator(mode="after")
    def _no_overlap(self) -> "LeverManifest":
        ids = [lever.id for lever in self.levers]
        if len(ids) != len(set(ids)):
            raise ValueError("lever ids must be unique")
        if not self.protected:
            raise ValueError("protected must list at least the graders and datasets")
        for lever in self.levers:
            for path in lever.paths:
                hit = [p for p in self.protected if _overlaps(path, p)]
                if hit:
                    raise ValueError(f"lever {lever.id} path {path!r} overlaps protected {hit}")
            pinned = [k for k in lever.config_keys if k.startswith("model.") and k[6:] in self.model_pins]
            if pinned:
                raise ValueError(f"lever {lever.id} sets pinned models {pinned}")
        return self

    def is_protected(self, path: str) -> bool:
        return any(fnmatch.fnmatch(path, p) for p in self.protected)

    def lever_for(self, path: str) -> Lever | None:
        return next((lv for lv in self.levers if any(fnmatch.fnmatch(path, p) for p in lv.paths)), None)

    def check_change(self, changed_paths: list[str]) -> list[str]:
        """Problems with a research change: protected paths touched, or paths outside every lever."""
        problems = [f"protected: {p}" for p in changed_paths if self.is_protected(p)]
        problems += [f"not a lever: {p}" for p in changed_paths if not self.is_protected(p) and self.lever_for(p) is None]
        return problems


def _overlaps(a: str, b: str) -> bool:
    return fnmatch.fnmatch(a, b) or fnmatch.fnmatch(b, a) or a.rstrip("*/") == b.rstrip("*/")


def load_levers(path: str | Path) -> LeverManifest:
    return LeverManifest.model_validate(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
