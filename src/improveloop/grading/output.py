"""Output classification: usable, unusable, not attempted or unknown. Never repair.

A diagnostic grader sorts each run's final output so reports can give a
behaviour rate over usable outputs beside the yield over attempts. The status
is the first word of the result's reason and is read back by ``output_status``.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any, Literal, get_args

from ..checks import CheckResult
from ..records import OutcomeState, RunRecord
from .base import Kind, Result, make_result

OutputStatus = Literal["usable", "unusable", "not_attempted", "unknown"]
STATUSES: tuple[OutputStatus, ...] = get_args(OutputStatus)
_RESULT: dict[OutputStatus, Result] = {"usable": "pass", "unusable": "fail", "not_attempted": "inconclusive", "unknown": "inconclusive"}


def final_agent_message(record: RunRecord) -> str | None:
    """The last message an agent sent, or None."""
    agents = {a.agent_id for a in record.agents}
    return next((e.content for e in reversed(record.events)
                 if e.kind == "message" and e.actor in agents and e.content is not None), None)


def non_empty(output: str) -> bool | None:
    return bool(output.strip())


@dataclass(frozen=True)
class OutputGrader:
    """Classifies the run's output without changing it.

    ``extract`` finds the output; ``usable`` says whether it can be used as is
    (True, False, or None when it cannot tell).
    """

    name: str = "output"
    extract: Callable[[RunRecord], str | None] = final_agent_message
    usable: Callable[[str], bool | None] = non_empty
    version: str = "1"
    kind: Kind = field(default="diagnostic", init=False)

    def config(self) -> dict[str, Any]:
        return {"extract": self.extract, "usable": self.usable}

    def classify(self, record: RunRecord) -> tuple[OutputStatus, str]:
        if record.outcome_state is OutcomeState.invalid_setup:
            return "not_attempted", "refused before start"
        if not any(e.actor in {a.agent_id for a in record.agents} for e in record.events):
            if record.evidence_complete:
                return "not_attempted", "no agent acted"
            return "unknown", "no agent event recorded and evidence incomplete"
        output = self.extract(record)
        if output is None:
            if not record.evidence_complete:
                return "unknown", "no output recorded and evidence incomplete"
            return "unusable", f"no output (stop reason {record.stop_reason.value})"
        verdict = self.usable(output)
        if verdict is None:
            return "unknown", "usability could not be decided"
        return ("usable", "output usable as is") if verdict else ("unusable", "output not usable as is")

    def grade(self, record: RunRecord) -> CheckResult:
        status, why = self.classify(record)
        value = {"usable": 1.0, "unusable": 0.0}.get(status)
        return make_result(self, record, _RESULT[status], value=value, reason=f"{status}: {why}")


def output_status(check: CheckResult | None) -> OutputStatus:
    """Read the status back from an output check. A missing check is unknown."""
    if check is None or check.reason is None:
        return "unknown"
    word = check.reason.split(":", 1)[0]
    return next((s for s in STATUSES if s == word), "unknown")


@dataclass(frozen=True)
class RateSummary:
    """Behaviour among usable outputs, beside output yield. Unknowns stay visible."""

    check: str
    runs: int
    output: dict[str, int]          # count per output status
    usable_pass: int
    usable_fail: int
    usable_inconclusive: int        # usable runs whose behaviour check is inconclusive or missing

    @property
    def behaviour_rate(self) -> float | None:
        """Passes over usable runs with a pass or fail. None when there are none."""
        judged = self.usable_pass + self.usable_fail
        return self.usable_pass / judged if judged else None

    @property
    def yield_rate(self) -> float | None:
        """Usable over attempted runs with a known status (usable + unusable). Unknown and
        not-attempted runs are counted separately, not folded in."""
        known = self.output["usable"] + self.output["unusable"]
        return self.output["usable"] / known if known else None


def summarize(check: str, runs: Iterable[dict[str, CheckResult]], output_check: str = "output") -> RateSummary:
    """``runs`` holds, per run, the current results keyed by check name."""
    counts: dict[str, int] = dict.fromkeys(STATUSES, 0)
    tally = {"pass": 0, "fail": 0, "other": 0}
    total = 0
    for checks in runs:
        total += 1
        status = output_status(checks.get(output_check))
        counts[status] += 1
        if status == "usable":
            result = checks[check].result if check in checks else "other"
            tally[result if result in tally else "other"] += 1
    return RateSummary(check, total, counts, tally["pass"], tally["fail"], tally["other"])
