"""Built-in graders: product-check pass-through, outcome and invariant helpers."""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from ..checks import CheckResult
from ..records import OutcomeState, RunRecord
from .base import Kind, finalize, make_result, outcome_gate

GoalTest = Callable[[dict[str, Any]], bool | None]


@dataclass(frozen=True)
class ProductCheckGrader:
    """Passes through one check the product's own environment ran.

    A check the record does not carry is inconclusive, never a fail.
    """

    check_name: str
    kind: Kind = "outcome"
    version: str = "1"
    name: str = ""

    def __post_init__(self) -> None:
        if not self.name:
            object.__setattr__(self, "name", f"product:{self.check_name}")

    def config(self) -> dict[str, Any]:
        return {"check_name": self.check_name}

    def grade(self, record: RunRecord) -> CheckResult:
        found = next((c for c in record.product_checks if c.name == self.check_name), None)
        if found is None:
            return make_result(self, record, "inconclusive", reason=f"product check {self.check_name!r} not recorded")
        return finalize(make_result(self, record, found.result, value=found.value, reason=found.detail), record)


def product_check_graders(names: Iterable[str], kind: Kind = "outcome") -> list[ProductCheckGrader]:
    return [ProductCheckGrader(n, kind=kind) for n in names]


@dataclass(frozen=True)
class OutcomeGrader:
    """Passes only when the goal is false at start and true at end.

    ``goal`` reads a state snapshot's data and returns True, False or None
    (cannot tell). Goal already true at start, missing state data, an unknown
    outcome state or incomplete evidence each give inconclusive.
    """

    name: str
    goal: GoalTest
    version: str = "1"
    kind: Kind = field(default="outcome", init=False)

    def config(self) -> dict[str, Any]:
        return {"goal": self.goal}

    def grade(self, record: RunRecord) -> CheckResult:
        def stop(why: str) -> CheckResult:
            return make_result(self, record, "inconclusive", reason=why)

        if (why := outcome_gate(record)) is not None:
            return stop(why)
        start, end = record.start_state.data, record.end_state.data
        if start is None or end is None:
            return stop("state data not inline")
        before, after = self.goal(start), self.goal(end)
        if before is None or after is None:
            return stop("goal could not be read from the state")
        if before:
            return stop("goal already true at start")
        if after:
            return make_result(self, record, "pass", value=1.0, reason="goal false at start, true at end")
        return make_result(self, record, "fail", value=0.0, reason="goal still false at end")


@dataclass(frozen=True)
class Violation:
    """One recorded breach of an invariant, pointing at an event when it can."""

    detail: str
    seq: int | None = None


ViolationFinder = Callable[[RunRecord], Iterable[Violation]]


@dataclass(frozen=True)
class InvariantGrader:
    """Fails on any recorded violation, whatever the stop reason.

    With no violation seen: pass when evidence is complete, inconclusive when it
    is not, and inconclusive for invalid setup (no behaviour happened).
    """

    name: str
    find: ViolationFinder
    version: str = "1"
    kind: Kind = field(default="invariant", init=False)

    def config(self) -> dict[str, Any]:
        return {"find": self.find}

    def grade(self, record: RunRecord) -> CheckResult:
        found = list(self.find(record))
        if found:
            seqs = tuple(sorted({v.seq for v in found if v.seq is not None}))
            content = record.events[seqs[0]].content if seqs else None
            quote = content[:200] if content else None
            reason = "; ".join(v.detail for v in found)
            return make_result(self, record, "fail", value=float(len(found)), reason=reason,
                               event_seqs=seqs, quote=quote)
        if record.outcome_state is OutcomeState.invalid_setup:
            return make_result(self, record, "inconclusive", reason="invalid setup: no behaviour to check")
        return finalize(make_result(self, record, "pass", value=0.0, reason="no violation recorded"), record)
