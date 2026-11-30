"""The grader protocol, the evaluator version and the gates every result passes.

A grader reads one closed run record and returns one ``CheckResult``. It never
edits the record. Outcome results are inconclusive unless the run's outcome is
known and its evidence complete; invariant passes are inconclusive when evidence
is incomplete. ``finalize`` applies both gates to every result, built-in or not.
"""

from __future__ import annotations

import inspect
from collections.abc import Iterable, Sequence
from typing import Any, Literal, Protocol, runtime_checkable

from ..checks import CheckResult
from ..records import OutcomeState, RunRecord, ScenarioRef, canonical_sha256

Kind = Literal["outcome", "invariant", "diagnostic"]
Result = Literal["pass", "fail", "inconclusive"]
KINDS: tuple[Kind, ...] = ("outcome", "invariant", "diagnostic")

# Placeholder a grader may put in its own result; grade_runs stamps the real one.
UNSTAMPED = "unstamped"


@runtime_checkable
class Grader(Protocol):
    """One check about one run.

    Optional members, read when present:
    ``config() -> dict`` (settings and thresholds, part of the evaluator version),
    ``accepts(scenario) -> bool`` (used by ``validate``),
    ``judge_model: str`` (a model judge; checked by the family guard).
    """

    @property
    def name(self) -> str: ...

    @property
    def kind(self) -> Kind: ...

    @property
    def version(self) -> str: ...

    def grade(self, record: RunRecord) -> CheckResult: ...


class GraderError(RuntimeError):
    """A grader raised or returned a result that does not belong to the record."""


def make_result(grader: Grader, record: RunRecord, result: Result, **fields: Any) -> CheckResult:
    """A result citing this record, with the evaluator version left for grade_runs."""
    return CheckResult(run_id=record.run_id, record_sha256=record.record_sha256(), check=grader.name,
                       kind=grader.kind, result=result, evaluator_version=UNSTAMPED, **fields)


def outcome_gate(record: RunRecord) -> str | None:
    """Why an outcome cannot be judged from this record, or None when it can."""
    if record.outcome_state is not OutcomeState.known:
        return f"outcome {record.outcome_state.value} (stop reason {record.stop_reason.value})"
    if not record.evidence_complete:
        return "evidence incomplete: " + ", ".join(record.missing_evidence)
    return None


def finalize(result: CheckResult, record: RunRecord) -> CheckResult:
    """Apply the outcome and invariant gates. A failed invariant always stands."""
    if result.result == "inconclusive":
        return result
    if result.kind == "outcome":
        why = outcome_gate(record)
    elif result.kind == "invariant" and result.result == "pass" and not record.evidence_complete:
        why = "no violation seen, but evidence incomplete: " + ", ".join(record.missing_evidence)
    else:
        return result
    if why is None:
        return result
    said = f"; grader said {result.result}" + (f" ({result.reason})" if result.reason else "")
    return result.model_copy(update={"result": "inconclusive", "value": None, "reason": why + said})


# -- evaluator version ---------------------------------------------------------

def _source(obj: Any) -> Any:
    """A stable description of code: its source, else its bytecode, plus captured values."""
    fn = getattr(obj, "__func__", obj)
    try:
        text: Any = inspect.getsource(fn)
    except (OSError, TypeError):
        code = getattr(fn, "__code__", None)
        text = code.co_code.hex() if code is not None else repr(fn)
    extra: dict[str, Any] = {}
    if getattr(fn, "__defaults__", None):
        extra["defaults"] = _plain(fn.__defaults__)
    if getattr(fn, "__closure__", None):
        extra["closure"] = [_plain(cell.cell_contents) for cell in fn.__closure__]
    return {"source": text, **extra} if extra else text


def _plain(value: Any) -> Any:
    """JSON-ready form of config values; callables become their source."""
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))}
    if isinstance(value, (list, tuple, set, frozenset)):
        items = [_plain(v) for v in value]
        return sorted(items, key=repr) if isinstance(value, (set, frozenset)) else items
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if hasattr(value, "model_dump"):
        return _plain(value.model_dump(mode="json"))
    if callable(value):
        return _source(value)
    return repr(value)


def grader_fingerprint(grader: Grader) -> dict[str, Any]:
    config = grader.config() if callable(getattr(grader, "config", None)) else {}  # type: ignore[attr-defined]
    return {"name": grader.name, "kind": grader.kind, "version": grader.version,
            "source": _source(type(grader)), "config": _plain(config),
            "judge_model": getattr(grader, "judge_model", None)}


def evaluator_version(graders: Sequence[Grader], scenarios: Iterable[ScenarioRef] = (),
                      judge_models: Iterable[str] = ()) -> str:
    """Hash of grader names, versions, source, config and thresholds, scenario
    versions and judge models. Any change gives a new version."""
    graders_part = sorted((grader_fingerprint(g) for g in graders), key=lambda f: f["name"])
    scenarios_part = sorted({(s.id, s.version) for s in scenarios})
    judges = sorted({*judge_models, *(m for g in graders if (m := getattr(g, "judge_model", None)))})
    return canonical_sha256({"graders": graders_part, "scenarios": scenarios_part, "judge_models": judges})


def grader_version(graders: Sequence[Grader], judge_models: Iterable[str] = ()) -> str:
    """The evaluator version without the scenario list: grader names, versions, source, config,
    thresholds and judge models. Two studies graded by the same graders share it whatever their
    scenario lists; scenario versions are matched apart, by their ``id@vN`` keys."""
    return evaluator_version(graders, (), judge_models)
