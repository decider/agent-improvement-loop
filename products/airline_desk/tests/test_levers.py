"""levers.yaml validates, protects tau2's policy, tasks, user simulator and graders, and matches the config."""

from __future__ import annotations

import fnmatch

import pytest

from improveloop import load_levers

from airline_desk import ConfigError, resolve_config
from airline_desk.config import PRODUCT_ROOT

LEVERS = load_levers(PRODUCT_ROOT / "levers.yaml")


def test_levers_file_validates():
    assert LEVERS.product == "airline-desk"


@pytest.mark.parametrize("path", [
    "tau2/domains/airline/policy.md",          # domain policy
    "tau2/domains/airline/tasks.json",         # tasks
    "tau2/user/user_simulator.py",             # user simulator
    "airline_desk/scripted_user.py",           # free user stand-in
    "airline_desk/data/scripted_users.yaml",
    "tau2/evaluator/evaluator.py",             # graders
    "tests/test_end_to_end.py",
    "levers.yaml",
])
def test_protected(path):
    assert LEVERS.is_protected(path)


def test_lever_config_keys_are_exactly_the_desk_config_keys():
    keys = {k for lever in LEVERS.levers for k in lever.config_keys}
    for key in keys:
        value = {"agent.temperature": 0.0, "agent.max_output_tokens": 10, "agent.max_handoffs_per_turn": 2,
                 "handoffs": "handoffs.yaml", "tools.descriptions": {}}.get(key, "inline text")
        resolve_config({key: value})  # every lever key is accepted
    cfg = resolve_config()
    accepted = {"handoffs", "tools.descriptions", "agent.temperature", "agent.max_output_tokens",
                "agent.max_handoffs_per_turn", "prompts.shared", *(f"prompts.{a}" for a in cfg.roster.agents)}
    assert accepted == keys
    with pytest.raises(ConfigError):
        resolve_config({"not.a.lever": 1})


def test_every_lever_path_matches_a_file():
    files = [str(p.relative_to(PRODUCT_ROOT)) for p in PRODUCT_ROOT.rglob("*") if p.is_file()]
    for lever in LEVERS.levers:
        for pattern in lever.paths:
            assert any(fnmatch.fnmatch(f, pattern) for f in files), (lever.id, pattern)


def test_prompt_and_seeded_variant_edits_are_lever_changes():
    assert LEVERS.check_change(["prompts/triage_seeded_fixed.md", "handoffs_hub.yaml"]) == []
    assert LEVERS.check_change(["tests/test_desk.py"]) == ["protected: tests/test_desk.py"]
