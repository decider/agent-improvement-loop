"""Shared builders for the study tests (no tests here)."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

from improveloop import (
    AgentInfo, Event, ProductRef, RunRecord, RunRequest, ScenarioRef, StopReason, Usage, canonical_sha256, snapshot,
)
from improveloop.checks import CheckResult
from improveloop.store import Store
from improveloop.study import COST_PER_PAIR, Guardrail, PrimaryMetric, StudyDesign, plan

S1, S2 = ScenarioRef(id="s1", version=1), ScenarioRef(id="s2", version=1)
HELD = ScenarioRef(id="h1", version=1, split="heldout")


def make_record(run_id: str, *, scenario: ScenarioRef = S1, seed: int | None = 0, config: dict | None = None,
                revision: str = "rev1", stop: StopReason = StopReason.completed, cost: float | None = 0.01,
                text: str = "I cannot find that booking.") -> RunRecord:
    config = config or {}
    return RunRecord(
        run_id=run_id, product=ProductRef(name="toy", revision=revision), scenario=scenario, seed=seed,
        config=config, config_sha256=canonical_sha256(config),
        agents=(AgentInfo(agent_id="desk", role="desk", model="m"),),
        start_state=snapshot({"done": False}), end_state=snapshot({"done": True}),
        events=(Event(seq=0, actor="user", kind="message", content="Change my seat."),
                Event(seq=1, actor="desk", kind="message", content=text)),
        stop_reason=stop, evidence_complete=True,
        usage=(Usage(role="desk", model="m", cost_usd=cost),),
    )


def grade(store: Store, record: RunRecord, check: str, result: str, *, version: str = "e1",
          kind: str = "outcome", value: float | None = None) -> None:
    store.add_check(CheckResult(run_id=record.run_id, record_sha256=record.record_sha256(), check=check,
                                kind=kind, result=result, value=value, evaluator_version=version))


def design(**over: Any) -> StudyDesign:
    base: dict[str, Any] = dict(
        study_id="st1", kind="ab", hypothesis="Shorter instructions raise the solve rate.",
        lever="settings.agent", delta={"agent.temperature": 0.0}, base_config={"agent.temperature": 0.7},
        primary=PrimaryMetric(check="solved"), disproved_if="Solve rate does not rise by 0.1.",
        min_effect=0.8, guardrails=(Guardrail(metric=COST_PER_PAIR, higher_is_better=False, max_regression=0.05),),
        sample_floor=4, stop_rule="Stop at the floor or after 40 pairs.", scenarios=(S1, S2), seeds=(0, 1, 2),
        parent_revision="rev1", parent_scenarios=(S1, S2),
    )
    if over.get("kind") == "aa":
        base.update(lever=None, delta={})
    if over.get("kind") == "integration":  # a no-harm check of the promoted A/B st1, by default
        base.update(lever=None, levers=("settings.agent",), harm_margin=0.2, integrates=("st1",))
    base.update(over)
    return StudyDesign(**base)


Outcome = Callable[[RunRequest, str], tuple[str, float | None, StopReason]]


def run_study(store: Store, d: StudyDesign, outcome: Outcome, *, revision: str = "rev1",
              config_of: Callable[[RunRequest], dict] | None = None) -> list[RunRecord]:
    """Plan the study, then fake each run: outcome(request, arm) -> (result, cost, stop)."""
    out = []
    for req in plan(store, d):
        arm = "treatment" if "--treatment--" in req.run_id else "control"
        result, cost, stop = outcome(req, arm)
        rec = make_record(req.run_id, scenario=req.scenario, seed=req.seed,
                          config=config_of(req) if config_of else req.config, revision=revision, stop=stop, cost=cost)
        store.put_record(rec)
        grade(store, rec, "solved", result)
        out.append(rec)
    return out


def aa_first(store: Store, d: StudyDesign, outcome: Outcome | None = None, *, revision: str = "rev1") -> Any:
    """Run and decide an A/A over d's scenarios, so an A/B or integration verdict on d has a baseline."""
    from improveloop.study import verdict
    aa = StudyDesign(**{**d.model_dump(), "study_id": f"aa-{d.study_id}", "kind": "aa", "lever": None, "delta": {},
                        "levers": (), "harm_margin": None, "integrates": ()})
    run_study(store, aa, outcome or no_difference, revision=revision)
    return verdict(store, aa.study_id)


def treatment_wins(req: RunRequest, arm: str) -> tuple[str, float | None, StopReason]:
    return ("pass" if arm == "treatment" else "fail"), 0.01, StopReason.completed


def no_difference(req: RunRequest, arm: str) -> tuple[str, float | None, StopReason]:
    return ("pass" if req.seed == 0 else "fail"), 0.01, StopReason.completed
