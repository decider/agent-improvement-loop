"""Turn a RunRequest's routes and lever values into tau2 participant settings.

Every check here runs before any model call. A failed check is a setup
refusal (``refused_before_start``), never a behaviour result.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

from .scripted import AGENT_SCRIPTS, USER_SCRIPTS, script_name

ROLES = ("agent", "user")

# Lever config keys -> (accepted Python types, LiteLLM argument name).
# tests/test_levers_and_scenarios.py checks these match levers.yaml exactly.
CONFIG_KEYS: dict[str, tuple[tuple[type, ...], str]] = {
    "agent.temperature": ((int, float), "temperature"),
    "agent.max_tokens": ((int,), "max_tokens"),
    "agent.reasoning_effort": ((str,), "reasoning_effort"),
}

# tau2's own defaults for text runs (temperature 0 for agent and user).
DEFAULT_AGENT_ARGS: dict[str, Any] = {"temperature": 0.0}
DEFAULT_USER_ARGS: dict[str, Any] = {"temperature": 0.0}


class SetupRefusal(ValueError):
    """The run cannot start as requested. No model has been called."""


@dataclass(frozen=True)
class RolePlan:
    role: str
    transport: str
    model: str
    llm_args: dict[str, Any] = field(default_factory=dict)

    @property
    def scripted(self) -> bool:
        return self.transport == "scripted"

    @property
    def script(self) -> str | None:
        return script_name(self.model) if self.scripted else None


def check_config(config: dict[str, Any], allowed: Iterable[str]) -> dict[str, Any]:
    """Validate lever values; return the LiteLLM arguments they set for the agent."""
    allowed = set(allowed)
    args: dict[str, Any] = {}
    for key, value in config.items():
        if key not in allowed or key not in CONFIG_KEYS:
            raise SetupRefusal(f"config key {key!r} is not a lever of this product")
        types, arg = CONFIG_KEYS[key]
        if isinstance(value, bool) or not isinstance(value, types):
            raise SetupRefusal(f"config key {key!r} needs {'/'.join(t.__name__ for t in types)}, got {value!r}")
        if key == "agent.temperature" and not 0 <= value <= 2:
            raise SetupRefusal("agent.temperature must be between 0 and 2")
        if key == "agent.max_tokens" and value < 1:
            raise SetupRefusal("agent.max_tokens must be positive")
        args[arg] = value
    return args


def missing_keys(model: str, transport: str, options: dict[str, Any]) -> list[str]:
    """Credentials or endpoints LiteLLM needs for this model and cannot find. Offline."""
    import litellm

    found = litellm.validate_environment(model=model)
    out = []
    for key in found.get("missing_keys") or []:
        if key.endswith("_API_BASE") and options.get("api_base"):
            continue
        if key.endswith("_KEY") and (options.get("api_key") or transport == "local"):
            continue  # a local server takes any key; one is filled in below
        out.append(key)
    return out


def plan_routes(routes, config: dict[str, Any], *, allowed_config: Iterable[str], pins: dict[str, str],
                check_keys: bool = True, agent_scripts: Iterable[str] = AGENT_SCRIPTS,
                user_scripts: Iterable[str] = USER_SCRIPTS) -> dict[str, RolePlan]:
    """One plan per role. ``agent_scripts`` and ``user_scripts`` name the scripted
    participants a product offers (``scripted/<name>``); other names are refused."""
    by_role: dict[str, Any] = {}
    for route in routes:
        if route.role not in ROLES:
            raise SetupRefusal(f"unknown role {route.role!r}; this product has roles {ROLES}")
        if route.role in by_role:
            raise SetupRefusal(f"two routes for role {route.role!r}")
        by_role[route.role] = route
    missing = [r for r in ROLES if r not in by_role]
    if missing:
        raise SetupRefusal(f"no route for role(s) {missing}")

    agent_args = check_config(config, allowed_config)
    plans: dict[str, RolePlan] = {}
    for role in ROLES:
        route = by_role[role]
        if route.transport == "cli":
            raise SetupRefusal("the cli transport is not supported by this product; use api, local or scripted")
        if route.transport == "scripted":
            name = script_name(route.model)
            known = tuple(agent_scripts) if role == "agent" else tuple(user_scripts)
            if not route.model.startswith("scripted/") or name not in known:
                raise SetupRefusal(f"scripted {role} model must be one of {[f'scripted/{k}' for k in known]}, got {route.model!r}")
            plans[role] = RolePlan(role, "scripted", route.model)
            continue
        pinned = pins.get(role)
        if pinned is not None and route.model != pinned:
            raise SetupRefusal(f"role {role!r} is pinned to {pinned!r} by the owner; route asks for {route.model!r}")
        options = dict(route.options)
        if check_keys:
            lacking = missing_keys(route.model, route.transport, options)
            if lacking:
                raise SetupRefusal(f"{role} model {route.model!r} needs {lacking} (not set)")
        if route.transport == "local" and not options.get("api_key"):
            options["api_key"] = "local"
        base = dict(DEFAULT_AGENT_ARGS if role == "agent" else DEFAULT_USER_ARGS)
        args = {**base, **options, **(agent_args if role == "agent" else {})}
        plans[role] = RolePlan(role, route.transport, route.model, args)
    return plans
