"""Check results: what graders append about a run record.

Frozen interface (version 1). A check result cites the record by hash and
names the evaluator version, so a score goes stale when either changes.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

CHECK_RESULT_VERSION = 1


class CheckResult(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    schema_version: Literal[1] = CHECK_RESULT_VERSION
    run_id: str
    record_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    check: str = Field(description="Grader name, unique within the evaluator.")
    kind: Literal["outcome", "invariant", "diagnostic"] = Field(
        description="outcome: goal reached; invariant: nothing forbidden happened; diagnostic: informative only."
    )
    result: Literal["pass", "fail", "inconclusive"]
    value: float | None = None
    evaluator_version: str = Field(description="Hash of grader code, config, thresholds, scenarios and judge models.")
    reason: str | None = None
    quote: str | None = Field(default=None, description="Verbatim evidence from the record, when the check cites some.")
    event_seqs: tuple[int, ...] = Field(default=(), description="Events in the record the result points at.")
    judge_model: str | None = Field(default=None, description="Set when a model judged; never the generator's family.")
    cost_usd: float | None = Field(default=None, description="Judge cost; None when unknown or when no model was used.")
