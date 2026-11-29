"""A model judge with a family guard, a forced JSON verdict and an offline mode.

The judge answers one rubric about one run. It must return exactly
``{"passed": bool, "why": str, "quote": str}``; anything else is inconclusive,
never repaired. It refuses to grade a run when any serving model shares its
family or has an unknown family. Inside ``offline()`` every judge call raises,
so deterministic grading can never spend.
"""

from __future__ import annotations

import contextvars
import json
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from typing import Any, Protocol

from ..checks import CheckResult
from ..families import same_family
from ..records import RunRecord
from .base import Kind, Result, finalize, make_result, outcome_gate

_OFFLINE: contextvars.ContextVar[bool] = contextvars.ContextVar("improveloop_judges_offline", default=False)


class JudgeOffline(RuntimeError):
    """A judge was called inside ``offline()``."""


class JudgeRefused(RuntimeError):
    """The family guard refused this judge for this run."""


@contextmanager
def offline() -> Iterator[None]:
    """Forbid every judge call inside this block."""
    token = _OFFLINE.set(True)
    try:
        yield
    finally:
        _OFFLINE.reset(token)


def is_offline() -> bool:
    return _OFFLINE.get()


@dataclass(frozen=True)
class JudgeReply:
    """What a provider returns. Unknown usage stays None, never zero."""

    text: str
    cost_usd: float | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None


class JudgeProvider(Protocol):
    def __call__(self, model: str, messages: list[dict[str, str]]) -> JudgeReply: ...


def transcript(record: RunRecord) -> str:
    """The run as text: one line per event that has content."""
    return "\n".join(f"[{e.seq}] {e.actor} {e.kind}: {e.content}" for e in record.events if e.content)


def generator_models(record: RunRecord) -> list[str | None]:
    """Every model that served the run; an agent with no recorded model counts as unknown."""
    models: list[str | None] = [a.model for a in record.agents]
    models += [u.model for u in record.usage]
    return models or [None]


def guard(judge_model: str, record: RunRecord) -> None:
    """Refuse unless every serving model is known to be of another family."""
    for model in generator_models(record):
        same = same_family(judge_model, model)
        if same is not False:
            what = "the same family as" if same else "an unknown family relation to"
            raise JudgeRefused(f"judge {judge_model} has {what} generator {model} in run {record.run_id}")


SYSTEM = (
    "You are a strict grader. Judge the run against the rubric and nothing else. "
    'Reply with one JSON object and nothing else: {"passed": true|false, "why": "<one sentence>", '
    '"quote": "<a short exact substring copied from the run>"}.'
)


def parse_verdict(text: str) -> dict[str, Any] | None:
    """The verdict if the reply is exactly a valid verdict object, else None. No repair."""
    try:
        value = json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(value, dict) or set(value) != {"passed", "why", "quote"}:
        return None
    if type(value["passed"]) is not bool or not isinstance(value["why"], str) or not isinstance(value["quote"], str):
        return None
    return value


@dataclass(frozen=True)
class ModelJudge:
    """One rubric judged by one model through an injected provider."""

    name: str
    rubric: str
    judge_model: str
    provider: JudgeProvider = field(compare=False)
    kind: Kind = "diagnostic"
    strict: bool = True
    view: Callable[[RunRecord], str] = transcript
    version: str = "1"

    def config(self) -> dict[str, Any]:
        return {"rubric": self.rubric, "strict": self.strict, "view": self.view, "system": SYSTEM}

    def grade(self, record: RunRecord) -> CheckResult:
        if self.kind == "outcome" and (why := outcome_gate(record)) is not None:
            return make_result(self, record, "inconclusive", reason=why)  # no spend on an unjudgeable outcome
        guard(self.judge_model, record)
        if is_offline():
            raise JudgeOffline(f"{self.name} needs model {self.judge_model}, and judges are offline")
        text = self.view(record)
        messages = [{"role": "system", "content": SYSTEM},
                    {"role": "user", "content": f"Run:\n{text}\n\nRubric: {self.rubric}"}]
        reply = self.provider(self.judge_model, messages)
        common: dict[str, Any] = {"judge_model": self.judge_model, "cost_usd": reply.cost_usd}
        verdict = parse_verdict(reply.text)
        if verdict is None:
            return make_result(self, record, "inconclusive", reason="judge reply was not a valid verdict", **common)
        quote = verdict["quote"].strip()
        found = bool(quote) and quote in text
        if self.strict and not found:
            return make_result(self, record, "inconclusive", reason="quote not found in the run", **common)
        result: Result = "pass" if verdict["passed"] else "fail"
        seqs = tuple(e.seq for e in record.events if found and e.content and quote in e.content)
        why = verdict["why"] if found else f"{verdict['why']} (quote not found in the run)"
        out = make_result(self, record, result, value=1.0 if verdict["passed"] else 0.0, reason=why,
                          quote=quote if found else None, event_seqs=seqs, **common)
        return finalize(out, record)
