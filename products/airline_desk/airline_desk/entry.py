"""Entry points: tau2 registration, a Python run helper and the command line.

- ``register()`` adds the agent ``airline_desk`` and the free user
  ``airline_desk_scripted_user`` to tau2's registry (idempotent).
- ``run_task(task_id, ...)`` runs one tau2 airline task in this process and
  returns tau2's ``SimulationRun``.
- ``python -m airline_desk tau2 run --agent airline_desk ...`` registers, then
  hands the rest of the command line to tau2's own CLI.
- ``python -m airline_desk demo`` runs the scripted desk on two tasks for free.
"""

from __future__ import annotations

import sys
from typing import Any, Mapping

AGENT_NAME = "airline_desk"
SCRIPTED_USER_NAME = "airline_desk_scripted_user"
DEMO_TASKS = ("19", "40")


def register() -> None:
    from tau2.registry import registry

    from .desk import create_airline_desk
    from .scripted_user import ScriptedUser

    if registry.get_agent_factory(AGENT_NAME) is None:
        registry.register_agent_factory(create_airline_desk, AGENT_NAME)
    if SCRIPTED_USER_NAME not in registry.get_users():
        registry.register_user(ScriptedUser, SCRIPTED_USER_NAME)


def run_task(
    task_id: str,
    *,
    config: Mapping[str, Any] | None = None,
    agent_llm: str = "scripted",
    agent_llm_args: Mapping[str, Any] | None = None,
    user: str = "scripted",
    user_llm: str | None = None,
    user_llm_args: Mapping[str, Any] | None = None,
    seed: int = 0,
    max_steps: int = 60,
    max_errors: int = 10,
    evaluation: str = "env",
    task_split: str | None = None,
):
    """Run one airline task with the desk; return tau2's SimulationRun.

    ``user="scripted"`` uses the free scripted user (only tasks with a script
    talk); ``user="simulator"`` uses tau2's own user simulator with
    ``user_llm``. ``evaluation`` is a tau2 ``EvaluationType`` value; the
    default ``env`` checks the database only and makes no model call.
    """
    from tau2.evaluator.evaluator import EvaluationType
    from tau2.orchestrator.orchestrator import Orchestrator
    from tau2.runner import build_environment, build_user, get_tasks, run_simulation

    from .desk import create_airline_desk
    from .scripted_user import ScriptedUser

    register()
    task = next(t for t in get_tasks("airline", task_split_name=task_split) if t.id == str(task_id))
    env = build_environment("airline")
    agent = create_airline_desk(
        tools=env.get_tools(), domain_policy=env.get_policy(),
        llm=agent_llm, llm_args=dict(agent_llm_args or {}), config=dict(config or {}),
    )
    if user == "scripted":
        sim_user = ScriptedUser(instructions=str(task.user_scenario))
    elif user == "simulator":
        if not user_llm:
            raise ValueError("user='simulator' needs user_llm")
        sim_user = build_user("user_simulator", env, task, llm=user_llm, llm_args=dict(user_llm_args or {}))
    else:
        raise ValueError(f"unknown user {user!r}; use 'scripted' or 'simulator'")
    orchestrator = Orchestrator(
        domain="airline", agent=agent, user=sim_user, environment=env, task=task,
        max_steps=max_steps, max_errors=max_errors, seed=seed,
    )
    return run_simulation(orchestrator, evaluation_type=EvaluationType(evaluation))


def demo(config: Mapping[str, Any] | None = None, tasks: tuple[str, ...] = DEMO_TASKS) -> list[dict[str, Any]]:
    from .trace import summary

    out = []
    for task_id in tasks:
        run = run_task(task_id, config=config)
        out.append({
            "task": task_id,
            "reward": run.reward_info.reward if run.reward_info else None,
            "termination": str(run.termination_reason),
            **summary(run.messages),
        })
    return out


def _use_pinned_data() -> None:
    """Point tau2 at the pinned data that ``make setup-tau2`` fetched, unless TAU2_DATA_DIR is set."""
    import os

    if os.environ.get("TAU2_DATA_DIR") or "tau2.utils.utils" in sys.modules:
        return
    try:
        from tau2_baseline import data
    except ImportError:
        return
    if not data.problems(data.locate()):
        data.prepare()


def main(argv: list[str] | None = None) -> int:
    import json

    argv = list(sys.argv[1:] if argv is None else argv)
    _use_pinned_data()
    if argv[:1] == ["tau2"]:
        register()
        from tau2.cli import main as tau2_main

        sys.argv = ["tau2", *argv[1:]]
        return tau2_main() or 0
    if argv[:1] == ["demo"]:
        config = json.loads(argv[1]) if len(argv) > 1 else None
        for row in demo(config):
            print(json.dumps(row))
        return 0
    print("usage: python -m airline_desk tau2 <tau2 args...> | demo ['<config json>']", file=sys.stderr)
    return 2
