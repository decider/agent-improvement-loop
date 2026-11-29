"""Full tau2 airline runs in scripted mode: real environment and grader, no model call.

Needs TAU2_DATA_DIR (tau2-bench's data folder); skips without it.
"""

from __future__ import annotations

import pytest

from airline_desk import AGENT_NAME, SCRIPTED_USER_NAME, register, run_task
from airline_desk.trace import handoff_path, iter_events, summary


def reward(task_id: str, config=None) -> float:
    return run_task(task_id, config=config).reward_info.reward


@pytest.mark.parametrize("task_id, specialist", [("19", "booking"), ("40", "services")])
def test_default_desk_solves_two_tasks_through_a_handoff(airline_data, no_model_calls, task_id, specialist):
    run = run_task(task_id)
    assert run.reward_info.reward == 1.0
    assert handoff_path(run.messages) == ["triage", specialist]
    kinds = [e["kind"] for e in iter_events(run.messages)]
    assert "handoff" in kinds and "tool_call" in kinds and "tool_result" in kinds


def test_seeded_failure_fix_and_placebo(airline_data, no_model_calls):
    seeded = {"prompts.triage": "triage_seeded_misroute.md"}
    fixed = {"prompts.triage": "triage_seeded_fixed.md"}
    placebo = {"prompts.triage": "triage_seeded_placebo.md"}
    assert reward("19", seeded) == 0.0
    assert reward("19", fixed) == 1.0
    assert reward("19", placebo) == 0.0
    # the weak spot is specific: the passenger task is unaffected in every arm
    assert reward("40", seeded) == reward("40", fixed) == reward("40", placebo) == 1.0
    stats = summary(run_task("19", config=seeded).messages)
    assert stats["cap_reached_turns"] >= 1 and stats["path"][:3] == ["triage", "refunds", "triage"]


def test_scripted_runs_are_deterministic(airline_data, no_model_calls):
    def shape(run):
        return [(m.role, m.content, [(c.name, c.arguments) for c in (getattr(m, "tool_calls", None) or [])],
                 getattr(m, "raw_data", None)) for m in run.messages]

    assert shape(run_task("19", seed=1)) == shape(run_task("19", seed=2))


def test_registration_is_idempotent_and_builds_through_tau2(airline_data, no_model_calls):
    from tau2.registry import registry
    from tau2.runner import build_agent, build_environment

    register()
    register()
    assert AGENT_NAME in registry.get_agents()
    assert SCRIPTED_USER_NAME in registry.get_users()
    env = build_environment("airline")
    agent = build_agent(AGENT_NAME, env, llm="scripted", llm_args={"desk_config": {"agent.max_handoffs_per_turn": 2}})
    assert agent.config.max_handoffs_per_turn == 2
    assert agent.unassigned_tools == []
