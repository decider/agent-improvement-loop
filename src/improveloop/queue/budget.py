"""Money and model-call amounts: worst-case reservations and settled usage.

``None`` means not known or not bounded. It is never read as zero: an unknown
amount counts as unbounded against a ceiling.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from ..boundary import RunRequest
from ..records import RunRecord

EPSILON = 1e-9  # float slack when comparing dollar sums


@dataclass(frozen=True)
class Amounts:
    usd: float | None
    calls: int | None

    @property
    def complete(self) -> bool:
        return self.usd is not None and self.calls is not None

    def as_dict(self) -> dict[str, float | int | None]:
        return {"usd": self.usd, "calls": self.calls}

    @classmethod
    def from_dict(cls, value: dict[str, float | int | None]) -> "Amounts":
        usd, calls = value.get("usd"), value.get("calls")
        return cls(usd=None if usd is None else float(usd), calls=None if calls is None else int(calls))


ZERO = Amounts(0.0, 0)


class UnboundedCost(ValueError):
    """A paid route has no spend limit, so its worst case cannot be reserved."""


def is_paid(request: RunRequest) -> bool:
    """Every route except ``scripted`` may reach a model and is treated as paid."""
    return any(route.transport != "scripted" for route in request.routes)


def worst_case(request: RunRequest) -> Amounts:
    """The most a run may spend, from its limits.

    USD is ``limits.max_cost_usd``. Calls assume at most one call per paid role
    per step (``max_steps`` times the paid routes); without ``max_steps`` the
    call count is unbounded (None). Scripted-only runs reserve zero.
    """
    if not is_paid(request):
        return ZERO
    if request.limits.max_cost_usd is None:
        raise UnboundedCost(f"run {request.run_id} has a paid route but no limits.max_cost_usd")
    paid_routes = sum(route.transport != "scripted" for route in request.routes)
    steps = request.limits.max_steps
    return Amounts(usd=float(request.limits.max_cost_usd), calls=None if steps is None else steps * paid_routes)


def usage_of(record: RunRecord, *, paid: bool) -> Amounts:
    """Total metered usage (cost and calls) in a record; None where any entry is unknown.

    A paid run that reports no usage at all is unknown, not free.
    """
    if not record.usage:
        return Amounts(None, None) if paid else ZERO
    costs = [u.cost_usd for u in record.usage]
    calls = [u.calls for u in record.usage]
    return Amounts(usd=None if None in costs else float(sum(c for c in costs if c is not None)),
                   calls=None if None in calls else sum(c for c in calls if c is not None))


def _total(a: float | int | None, b: float | int | None) -> float:
    return math.inf if a is None or b is None else float(a) + float(b)


def fits(committed: Amounts, extra: Amounts, max_usd: float | None, max_calls: int | None) -> bool:
    """Whether committed plus extra stays within both ceilings (a None ceiling is no limit)."""
    usd_ok = max_usd is None or _total(committed.usd, extra.usd) <= max_usd + EPSILON
    calls_ok = max_calls is None or _total(committed.calls, extra.calls) <= max_calls
    return usd_ok and calls_ok
