"""DeskProduct: the multi-agent airline desk on tau2's airline tasks, behind the product boundary.

It reuses ``tau2_baseline.Tau2Product`` for everything that is not the agent:
the pinned tau2 data and scenarios (same ids, same held-out split), routes
and the user model pin, limits, the start and end database capture, tau2's
grading as product checks, and the judge-family refusal. It replaces the agent
(the desk, configured by its config keys), the scripted participants, the
events (each desk handoff is a ``handoff`` event) and the agent usage (every
model call inside a turn counts).

Rules this module adds (each has a test in ``tests/test_product.py``):

- Config keys are the desk's levers (``prompts.*``, ``handoffs``,
  ``tools.descriptions``, ``agent.*``); a bad value is refused before any
  model call.
- ``agents`` lists every desk agent in the roster the run used, all with the
  agent route's model.
- A handoff recorded in ``raw_data["airline_desk"]`` becomes a ``handoff``
  event from the old agent with ``data.to`` the new one, before the message it
  led to.
- Agent usage sums every model call the desk made; one unknown value makes the
  sum unknown. A scripted desk made no call: zero.

Protected: this file turns the desk's runs into records.
"""

from __future__ import annotations

import hashlib
import importlib
import sys
from pathlib import Path
from typing import Any

from improveloop import AgentInfo, LeverManifest, RunRequest, Usage, canonical_sha256
from tau2_baseline import convert, data
from tau2_baseline.product import Tau2Product, _register_agent, _register_user, files_sha256
from tau2_baseline.routes import RolePlan, SetupRefusal, plan_routes

from .config import ConfigError, ResolvedConfig, resolve_config

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
AGENT_SCRIPTS = ("desk",)  # scripted/desk: the rule-based responder in scripted.py
USER_SCRIPTS = ("user",)   # scripted/user: the fixed lines in data/scripted_users.yaml
DESK_FILES = ("prompts/*", "handoffs*.yaml", "tool_descriptions/*")
DESK_KEY = "airline_desk"


def _desk_info(message: Any) -> dict | None:
    raw = getattr(message, "raw_data", None)
    info = raw.get(DESK_KEY) if isinstance(raw, dict) else None
    return info if isinstance(info, dict) else None


def desk_usage(messages: list, *, model: str, scripted: bool) -> Usage:
    """Usage of every model call the desk made, from each message's desk trace.

    A count, token total or cost is None when any call's value is unknown; a
    0.0 cost for a call that used tokens (LiteLLM's answer for a model it cannot
    price) is unknown. A scripted desk made no model call.
    """
    if scripted:
        return Usage(role="agent", model=model, calls=0, input_tokens=0, output_tokens=0, cache_read_tokens=0,
                     cost_usd=0.0)
    calls: list[dict] = []
    raws: list[Any] = []
    for m in convert._flatten(messages):
        info = _desk_info(m) if getattr(m, "role", None) == "assistant" else None
        if info is None:
            continue  # tau2's fixed greeting: no model call
        calls += [c for c in info.get("calls") or [] if c.get("transport") != "scripted"]
        raws += list((m.raw_data or {}).get("llm_raw") or [])
    inputs, outputs, costs = [], [], []
    for call in calls:
        u = call.get("usage") if isinstance(call.get("usage"), dict) else {}
        tin, tout = u.get("prompt_tokens"), u.get("completion_tokens")
        inputs.append(tin if isinstance(tin, int) else None)
        outputs.append(tout if isinstance(tout, int) else None)
        cost = call.get("cost")
        if cost == 0.0 and ((tin or 0) + (tout or 0)) > 0:
            cost = None
        costs.append(float(cost) if isinstance(cost, (int, float)) else None)
    cached = [convert._cache_read(raw) for raw in raws] if len(raws) == len(calls) else [None]
    return Usage(role="agent", model=model, calls=len(calls), input_tokens=convert._sum_or_none(inputs),
                 output_tokens=convert._sum_or_none(outputs), cache_read_tokens=convert._sum_or_none(cached),
                 cost_usd=convert._sum_or_none(costs))


def desk_events(messages: list, entry: str) -> list[dict]:
    """Ordered events (without seq). Messages and tool calls carry the desk agent
    that made them; each handoff is its own event before the message it led to."""
    from .trace import agent_of, desk_events as trace_events

    events: list[dict] = []
    active = entry
    caller: dict[str, str] = {}  # tool call id -> desk agent
    for m in convert._flatten(messages):
        role = getattr(m, "role", None)
        if role == "assistant":
            events += list(trace_events(m, active))
            active = agent_of(m, entry)
            info = _desk_info(m) or {}
            model_call = any(c.get("transport") != "scripted" for c in info.get("calls") or [])
            for c in getattr(m, "tool_calls", None) or []:
                caller[c.id] = active
            for e in convert.events_from_messages([m], agent_id=active):
                if e["kind"] == "message":
                    e["data"]["model_call"] = model_call
                events.append(e)
        elif role == "tool":
            events += convert.events_from_messages([m], agent_id=caller.get(m.id, active))
        else:
            events += convert.events_from_messages([m], agent_id=active)
    return events


class DeskProduct(Tau2Product):
    """The airline desk (``airline_desk.desk.AirlineDesk``) on tau2's airline tasks.

    Levers: the desk's config keys and files (``levers.yaml``). Routes: ``agent``
    (any LiteLLM model, or ``scripted/desk``) serves every desk agent; ``user``
    is the owner's pinned simulator model, or ``scripted/user``.
    """

    name = "airline-desk"
    package = "airline_desk"

    def __init__(self, *, root: str | Path | None = None, **kwargs: Any):
        super().__init__(root=root if root is not None else PRODUCT_ROOT, **kwargs)
        if not data.problems(self.data_dir):
            # Point tau2 at the pinned data and import it now, in one thread, rather
            # than racing the first import from several queue workers. Without the
            # data nothing is imported and every run is refused.
            if "tau2.utils.utils" not in sys.modules:
                data.prepare(self.data_dir)
            for module in ("tau2.registry", "tau2.runner.build", "tau2.runner.simulation",
                           "airline_desk.desk", "airline_desk.trace", "airline_desk.scripted_user"):
                importlib.import_module(module)

    def revision(self) -> str:
        """tau2 commit, the desk's own files (package, prompts, rosters, tool texts,
        levers), the shared baseline code it runs on, and the product settings."""
        settings = canonical_sha256({"communicate_scorer": self.communicate_scorer,
                                     "inline_state_limit": self.inline_state_limit})
        commit = data.installed_tau2_commit() or ("unknown" if data.tau2_installed() else "not-installed")
        desk = files_sha256(self.root, self.package, DESK_FILES)
        shared = files_sha256(Path(convert.__file__).resolve().parents[1])
        return f"tau2@{commit};desk@{desk[:16]};base@{shared[:16]};settings@{settings[:8]}"

    # -- hooks -------------------------------------------------------------------

    def _roster_agents(self, config: dict) -> list[tuple[str, str]]:
        try:
            roster = resolve_config(config).roster
        except ConfigError:
            roster = resolve_config({}).roster  # refused anyway; name the default desk
        return [(a, spec.title) for a, spec in roster.agents.items()]

    def _agents(self, request: RunRequest) -> tuple[AgentInfo, ...]:
        route = next((r for r in request.routes if r.role == "agent"), None)
        model = route.model if route else None
        return tuple(AgentInfo(agent_id=a, role=title, model=model) for a, title in self._roster_agents(request.config))

    def _plan(self, request: RunRequest, manifest: LeverManifest) -> dict[str, RolePlan]:
        # Desk config keys go to the desk, not to LiteLLM: the desk applies agent.* itself.
        return plan_routes(request.routes, {}, allowed_config=(), pins=manifest.model_pins,
                           check_keys=self.check_keys, agent_scripts=AGENT_SCRIPTS, user_scripts=USER_SCRIPTS)

    def _prepare_agent(self, request: RunRequest, plans: dict[str, RolePlan]) -> dict:
        allowed = {k for lever in self.levers().levers for k in lever.config_keys}
        try:
            resolved = resolve_config(request.config)
        except ConfigError as exc:
            raise SetupRefusal(f"desk config: {exc}") from exc
        outside = sorted(set(resolved.raw) - allowed)
        if outside:
            raise SetupRefusal(f"config keys {outside} are not levers of this product")
        return {"desk_config": resolved}

    def _participant_names(self, plans: dict[str, RolePlan], setup: dict) -> tuple[str, str]:
        resolved: ResolvedConfig = setup["desk_config"]

        def factory(tools, domain_policy, **kwargs):
            from .desk import AirlineDesk

            return AirlineDesk(tools=tools, domain_policy=domain_policy, llm=kwargs.get("llm") or "scripted",
                               llm_args=kwargs.get("llm_args"), config=resolved)

        digest = hashlib.sha256(resolved.fingerprint().encode()).hexdigest()[:16]
        agent = _register_agent(f"improveloop-desk-{digest}", factory)
        if plans["user"].scripted:
            from .scripted_user import ScriptedUser

            user = _register_user("improveloop-desk-scripted-user", ScriptedUser)
        else:
            from tau2.config import DEFAULT_USER_IMPLEMENTATION

            user = DEFAULT_USER_IMPLEMENTATION
        return agent, user

    def _build_orchestrator(self, config, task, request: RunRequest):
        try:
            return super()._build_orchestrator(config, task, request)
        except ConfigError as exc:  # the desk checks its roster and tool texts against the environment
            raise SetupRefusal(f"desk config: {exc}") from exc

    def _events(self, messages: list, setup: dict) -> list[dict]:
        return desk_events(messages, setup["desk_config"].roster.entry)

    def _usage(self, messages: list, plans: dict[str, RolePlan], setup: dict) -> list[Usage]:
        plan = plans["agent"]
        return [desk_usage(messages, model=plan.model, scripted=plan.scripted)]
