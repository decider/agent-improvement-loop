"""A tiny deterministic product for loop tests: a 'support desk' whose weak prompt
fails refund scenarios. Config key prompt.variant: weak | fixed | placebo."""

from __future__ import annotations

from pathlib import Path

from improveloop import (AgentInfo, Event, LeverManifest, ProductCheck, ProductRef, RunRecord, RunRequest,
                         ScenarioRef, StopReason, Usage, canonical_sha256, snapshot)
from improveloop.grading import product_check_graders
from improveloop.loop import Project

SCENARIOS = [ScenarioRef(id=f"case-{i}", version=1, tags=("refund",) if i < 4 else ()) for i in range(10)]
LEVERS = LeverManifest(
    product="toy-desk",
    levers=({"id": "instructions.triage", "kind": "instructions", "description": "Triage prompt variant.",
             "config_keys": ("prompt.variant",)},),
    protected=("graders/*", "datasets/*"),
)


class ToyDesk:
    name = "toy-desk"

    def revision(self) -> str:
        return "toy-rev-1"

    def levers(self) -> LeverManifest:
        return LEVERS

    def scenarios(self) -> list[ScenarioRef]:
        return list(SCENARIOS)

    def run(self, request: RunRequest) -> RunRecord:
        variant = request.config.get("prompt.variant", "weak")
        refund = "refund" in request.scenario.tags
        resolved = not refund or variant == "fixed"
        route = "refunds" if (refund and variant == "fixed") else "faq"
        return RunRecord(
            run_id=request.run_id, product=ProductRef(name=self.name, revision=self.revision()),
            scenario=request.scenario, seed=request.seed, config=request.config,
            config_sha256=canonical_sha256(request.config),
            agents=(AgentInfo(agent_id="triage", role="triage", model="scripted-desk"),),
            start_state=snapshot({"resolved": False}), end_state=snapshot({"resolved": resolved}),
            events=(Event(seq=0, actor="user", kind="message", content="I want a refund" if refund else "Hi"),
                    Event(seq=1, actor="triage", kind="handoff", data={"to": route})),
            stop_reason=StopReason.completed, evidence_complete=True,
            usage=(Usage(role="product.agent", model="scripted-desk", calls=1, cost_usd=0.0),),
            product_checks=(ProductCheck(name="resolved", result="pass" if resolved else "fail"),),
        )


def project() -> Project:
    return Project(product=ToyDesk(), graders=tuple(product_check_graders(["resolved"])),
                   source_dir=Path(__file__).resolve().parent, roles=())
