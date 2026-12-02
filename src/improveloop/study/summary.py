"""Sample summaries for one arm or a whole study, as JSON and plain text.

k/N counts only known outcomes; unknown, censored and invalid-setup runs are
counted apart. Runs from different product revisions are never one arm. Runs of a
pair a setup rerun superseded are left out of a study's arms and counted as
``superseded``, as in the verdict.
"""

from __future__ import annotations

import statistics
from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict

from ..records import OutcomeState
from ..store import Store
from .design import load_design
from .evidence import known_total_cost, load_runs, numeric, one_revision, passed, pick_checks, scenario_key
from .reruns import setup_reruns, superseded_keys

DEFAULT_FLOOR = 10


class SampleSummary(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    label: str
    product_revision: str | None
    evaluator_version: str | None
    check: str
    runs: int
    passed: int
    known: int
    unknown: int
    censored: int
    invalid_setup: int
    numeric_check: str | None
    numeric: dict[str, float] | None  # min, median, max, n
    cost_known_usd: float
    cost_unknown_runs: int
    floor: int
    warning: str | None
    superseded: int = 0  # runs left out because a setup rerun replaced their pair (they stay in the store)

    def text(self) -> str:
        lines = [f"{self.label}: {self.passed}/{self.known} passed {self.check} (known outcomes)",
                 f"  unknown {self.unknown}, censored {self.censored}, invalid setup {self.invalid_setup}, "
                 f"runs {self.runs}" + (f"; superseded by a setup rerun {self.superseded}, not counted"
                                         if self.superseded else "")]
        if self.numeric_check:
            span = ("no known values" if self.numeric is None else
                    f"min {self.numeric['min']:g} / median {self.numeric['median']:g} / max {self.numeric['max']:g}"
                    f" (n={self.numeric['n']:g})")
            lines.append(f"  {self.numeric_check}: {span}")
        lines.append(f"  cost: ${self.cost_known_usd:.4f} known, {self.cost_unknown_runs} runs with unknown cost")
        lines.append(f"  product {self.product_revision}, evaluator {self.evaluator_version}")
        if self.warning:
            lines.append(f"  {self.warning}")
        return "\n".join(lines)


def summarize_runs(
    store: Store, run_ids: Sequence[str], *, check: str, numeric_check: str | None = None,
    evaluator_version: str | None = None, floor: int = DEFAULT_FLOOR, label: str = "arm",
    superseded: int = 0,
) -> SampleSummary:
    records = load_runs(store, run_ids, purpose=f"summary {label}")
    revision = one_revision(records.values())
    names = [check] + ([numeric_check] if numeric_check else [])
    version, checks = pick_checks(store, records, names, evaluator_version)
    states = {"known": 0, "passed": 0, "unknown": len(run_ids) - len(records), "censored": 0, "invalid_setup": 0}
    for rid, record in records.items():
        result = passed(checks.get(rid, {}).get(check))
        if record.outcome_state is OutcomeState.censored:
            states["censored"] += 1
        elif record.outcome_state is OutcomeState.invalid_setup:
            states["invalid_setup"] += 1
        elif record.outcome_state is OutcomeState.unknown or result is None:
            states["unknown"] += 1
        else:
            states["known"] += 1
            states["passed"] += int(result)
    values = [v for rid in records if (v := numeric(checks.get(rid, {}).get(numeric_check or ""))) is not None]
    spread = ({"min": min(values), "median": statistics.median(values), "max": max(values), "n": len(values)}
              if values else None)
    cost, unknown_cost = known_total_cost(list(records.values()))
    unknown_cost += len(run_ids) - len(records)
    warning = (None if states["known"] >= floor else
               f"Preliminary, not a result: {states['known']} known outcomes; the floor is {floor}.")
    return SampleSummary(label=label, product_revision=revision, evaluator_version=version, check=check,
                         runs=len(run_ids), numeric_check=numeric_check, numeric=spread, cost_known_usd=cost,
                         cost_unknown_runs=unknown_cost, floor=floor, warning=warning, superseded=superseded,
                         **states)


def summarize_study(
    store: Store, study_id: str, *, check: str | None = None, numeric_check: str | None = None,
    evaluator_version: str | None = None,
) -> dict[str, SampleSummary]:
    """One summary per arm, with the design's primary check and sample floor by default. Runs of pairs a
    setup rerun superseded are left out and counted in ``superseded``."""
    design, _ = load_design(store, study_id)
    gone = superseded_keys(setup_reruns(store, study_id))
    arms: dict[str, list[str]] = {}
    dropped: dict[str, int] = {}
    for e in store.index(study_id):
        ids = arms.setdefault(e.arm, [])
        if (scenario_key(e.scenario), e.seed, e.replicate) in gone:
            dropped[e.arm] = dropped.get(e.arm, 0) + 1
        else:
            ids.append(e.run_id)
    return {arm: summarize_runs(store, ids, check=check or design.primary.check, numeric_check=numeric_check,
                                evaluator_version=evaluator_version, floor=design.sample_floor,
                                label=f"{study_id}/{arm}", superseded=dropped.get(arm, 0))
            for arm, ids in arms.items()}
