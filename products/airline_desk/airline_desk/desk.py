"""The airline desk: several agents inside one tau2 half-duplex agent.

tau2-bench executes every tool call itself, so the multi-agent structure lives
inside one ``HalfDuplexAgent``:

- ``state.active`` names the agent that holds the conversation.
- Each agent has its own system prompt (shared prompt + its prompt file +
  its team notes + tau2's domain policy) and sees only its subset of the
  airline tools plus one handoff tool per allowed handoff target.
- Handoff tools (``transfer_to_<agent>``) are handled here and are never
  returned to the orchestrator, so they never reach the environment.
- Every returned message carries ``raw_data["airline_desk"]``: which agent
  wrote it, the handoffs that happened before it in the same turn, any calls
  the desk blocked, and every model call it took. See ``airline_desk.trace``.
"""

from __future__ import annotations

import copy
import json
from typing import Any, Mapping, Optional, Protocol

from pydantic import BaseModel, ConfigDict

from tau2.agent.base.llm_config import LLMConfigMixin
from tau2.agent.base_agent import HalfDuplexAgent, ValidAgentInputMessage, is_valid_agent_history_message
from tau2.data_model.message import (
    APICompatibleMessage,
    AssistantMessage,
    Message,
    MultiToolMessage,
    SystemMessage,
    ToolMessage,
)

from .config import ConfigError, ResolvedConfig, Roster, flatten, resolve_config

DESK_KEY = "airline_desk"
TRACE_VERSION = 1
SCRIPTED_MODEL = "scripted"
FALLBACK_TEXT = "I'm sorry, I could not complete that request. Could you tell me again what you need?"


class DeskTool:
    """A tool schema as one desk agent sees it. Only ``openai_schema`` reaches the model."""

    def __init__(self, name: str, schema: dict[str, Any], *, handoff_target: str | None = None):
        self.name = name
        self._schema = schema
        self.handoff_target = handoff_target

    @property
    def openai_schema(self) -> dict[str, Any]:
        return copy.deepcopy(self._schema)

    @property
    def is_handoff(self) -> bool:
        return self.handoff_target is not None

    def __repr__(self) -> str:  # pragma: no cover - debugging aid
        return f"DeskTool({self.name!r})"


class DeskState(BaseModel):
    """Conversation state. ``messages`` include the desk's internal handoff calls."""

    model_config = ConfigDict(arbitrary_types_allowed=True)
    messages: list[APICompatibleMessage]
    active: str
    turn: int = 0


class Responder(Protocol):
    def __call__(self, *, desk: "AirlineDesk", agent_id: str, messages: list[Message],
                 tools: list[DeskTool]) -> AssistantMessage: ...


def _apply_description(schema: dict[str, Any], override: Mapping[str, Any] | None) -> dict[str, Any]:
    schema = copy.deepcopy(schema)
    if not override:
        return schema
    fn = schema["function"]
    if override.get("description") is not None:
        fn["description"] = override["description"]
    props = fn.get("parameters", {}).get("properties", {})
    for arg, text in (override.get("parameters") or {}).items():
        if arg not in props:
            raise ConfigError(f"tools.descriptions: {fn['name']} has no argument {arg!r}")
        props[arg]["description"] = text
    return schema


def _handoff_schema(name: str, title: str, description: str) -> dict[str, Any]:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": f"Hand the conversation to the {title}. {description}".strip(),
            "parameters": {
                "type": "object",
                "properties": {
                    "reason": {"type": "string", "description": "One sentence: why this agent should take over."}
                },
                "required": ["reason"],
            },
        },
    }


def _sum_or_none(values: list[float | None]) -> float | None:
    if any(v is None for v in values):
        return None
    return float(sum(values))  # type: ignore[arg-type]


def _sum_usage(usages: list[dict | None]) -> dict | None:
    if not usages or any(u is None for u in usages):
        return None
    out = {"prompt_tokens": 0, "completion_tokens": 0}
    for u in usages:
        if "prompt_tokens" not in u or "completion_tokens" not in u:  # type: ignore[operator]
            return None
        out["prompt_tokens"] += u["prompt_tokens"]  # type: ignore[index]
        out["completion_tokens"] += u["completion_tokens"]  # type: ignore[index]
    return out


def llm_responder(*, desk: "AirlineDesk", agent_id: str, messages: list[Message],
                  tools: list[DeskTool]) -> AssistantMessage:
    """One model call through tau2's LiteLLM helper."""
    from tau2.utils.llm_utils import generate

    return generate(  # type: ignore[return-value]
        model=desk.llm,
        tools=tools,  # duck-typed: generate only reads .openai_schema
        messages=messages,
        call_name=f"airline_desk_{agent_id}",
        **desk.model_args,
    )


class AirlineDesk(LLMConfigMixin, HalfDuplexAgent[DeskState]):
    """A multi-agent airline desk presented to tau2 as one half-duplex agent."""

    def __init__(
        self,
        tools: list[Any],
        domain_policy: str,
        llm: str = SCRIPTED_MODEL,
        llm_args: Optional[dict] = None,
        config: Mapping[str, Any] | ResolvedConfig | None = None,
        responder: Responder | None = None,
    ):
        llm_args = dict(llm_args or {})
        llm_args.pop("desk_config", None)
        super().__init__(tools=tools, domain_policy=domain_policy, llm=llm, llm_args=llm_args)
        self.config = config if isinstance(config, ResolvedConfig) else resolve_config(config)
        self.roster: Roster = self.config.roster
        self.env_tools = {t.name: t for t in tools}
        self._validate_against_environment()
        self.toolsets = self._build_toolsets()
        self.system_prompts = {a: self._build_system_prompt(a) for a in self.roster.agents}
        if responder is None:
            if self.is_scripted:
                from .scripted import scripted_responder

                responder = scripted_responder
            else:
                responder = llm_responder
        self.responder: Responder = responder

    # ---- construction -------------------------------------------------

    @property
    def is_scripted(self) -> bool:
        return self.llm == SCRIPTED_MODEL or self.llm.startswith(SCRIPTED_MODEL + "/")

    @property
    def model_args(self) -> dict[str, Any]:
        args = dict(self.llm_args)
        if self.config.temperature is not None:
            args["temperature"] = self.config.temperature
        if self.config.max_output_tokens is not None:
            args["max_tokens"] = self.config.max_output_tokens
        return args

    def _validate_against_environment(self) -> None:
        env_names = set(self.env_tools)
        clash = sorted(env_names & self.roster.handoff_tool_names)
        if clash:
            raise ConfigError(f"handoff tool names clash with environment tools: {clash}")
        for spec in self.roster.agents.values():
            missing = sorted(set(spec.tools) - env_names)
            if missing:
                raise ConfigError(f"agent {spec.id} lists tools the environment does not have: {missing}")
        known = env_names | self.roster.handoff_tool_names
        unknown = sorted(set(self.config.tool_descriptions) - known)
        if unknown:
            raise ConfigError(f"tools.descriptions names unknown tools: {unknown}")

    def _build_toolsets(self) -> dict[str, list[DeskTool]]:
        overrides = self.config.tool_descriptions
        out: dict[str, list[DeskTool]] = {}
        for spec in self.roster.agents.values():
            tools = [
                DeskTool(name, _apply_description(self.env_tools[name].openai_schema, overrides.get(name)))
                for name in spec.tools
            ]
            for target in spec.handoffs:
                name = self.roster.handoff_tool(target)
                t = self.roster.agents[target]
                schema = _apply_description(_handoff_schema(name, t.title, t.handoff_description), overrides.get(name))
                tools.append(DeskTool(name, schema, handoff_target=target))
            out[spec.id] = tools
        return out

    def _build_system_prompt(self, agent_id: str) -> str:
        spec = self.roster.agents[agent_id]
        team = [f"You are the {spec.title} (desk agent id: {agent_id})."]
        if spec.handoffs:
            team.append("You can hand the conversation to:")
            for target in spec.handoffs:
                t = self.roster.agents[target]
                team.append(f"- {t.title}: call {self.roster.handoff_tool(target)}. {t.handoff_description}")
        else:
            team.append("You cannot hand the conversation to another agent.")
        return (
            "<instructions>\n"
            f"{self.config.prompts['shared']}\n\n{self.config.prompts[agent_id]}\n"
            "</instructions>\n"
            "<team>\n" + "\n".join(team) + "\n</team>\n"
            f"<policy>\n{self.domain_policy}\n</policy>"
        )

    def tools_for(self, agent_id: str, *, handoffs: bool = True) -> list[DeskTool]:
        return [t for t in self.toolsets[agent_id] if handoffs or not t.is_handoff]

    @property
    def unassigned_tools(self) -> list[str]:
        used = {name for spec in self.roster.agents.values() for name in spec.tools}
        return sorted(set(self.env_tools) - used)

    def describe(self) -> dict[str, Any]:
        """Agents, their tools and handoffs, and the config fingerprint (for run records)."""
        return {
            "entry": self.roster.entry,
            "fingerprint": self.config.fingerprint(),
            "prompt_sources": dict(self.config.prompt_sources),
            "handoffs_source": self.roster.source,
            "agents": {
                a: {
                    "title": s.title,
                    "tools": list(s.tools),
                    "handoffs": [self.roster.handoff_tool(t) for t in s.handoffs],
                }
                for a, s in self.roster.agents.items()
            },
        }

    # ---- tau2 agent protocol -------------------------------------------

    def get_init_state(self, message_history: Optional[list[Message]] = None) -> DeskState:
        history = list(message_history or [])
        assert all(is_valid_agent_history_message(m) for m in history), (
            "Message history must contain only AssistantMessage, UserMessage, or ToolMessage to Agent."
        )
        active = self.roster.entry
        for m in reversed(history):
            info = (m.raw_data or {}).get(DESK_KEY) if isinstance(m, AssistantMessage) else None
            if isinstance(info, dict) and info.get("agent") in self.roster.agents:
                active = info["agent"]
                break
        return DeskState(messages=history, active=active)

    def generate_next_message(
        self, message: ValidAgentInputMessage, state: DeskState
    ) -> tuple[AssistantMessage, DeskState]:
        if isinstance(message, MultiToolMessage):
            state.messages.extend(message.tool_messages)
        elif message is not None:
            state.messages.append(message)
        state.turn += 1
        cap = self.config.max_handoffs_per_turn
        trace: dict[str, Any] = {
            "version": TRACE_VERSION,
            "agent": None,
            "start_agent": state.active,
            "handoffs": [],
            "refused_handoffs": [],
            "blocked_tool_calls": [],
            "dropped_tool_calls": [],
            "handoff_cap_reached": False,
            "fallback": False,
            "calls": [],
        }
        raws: list[dict] = []
        costs: list[float | None] = []
        usages: list[dict | None] = []
        times: list[float | None] = []
        internal = 0

        while True:
            agent_id = state.active
            spec = self.roster.agents[agent_id]
            allow_handoffs = internal < cap
            if not allow_handoffs:
                trace["handoff_cap_reached"] = True
            tools = self.tools_for(agent_id, handoffs=allow_handoffs)
            prompt = [SystemMessage(role="system", content=self.system_prompts[agent_id])]
            reply = self.responder(desk=self, agent_id=agent_id, messages=prompt + list(state.messages), tools=tools)
            costs.append(reply.cost)
            usages.append(reply.usage)
            times.append(reply.generation_time_seconds)
            if reply.raw_data is not None:
                raws.append(reply.raw_data)
            trace["calls"].append({
                "agent": agent_id,
                "model": self.llm,
                "transport": "scripted" if self.is_scripted else "litellm",
                "cost": reply.cost,
                "usage": reply.usage,
                "handoffs_offered": allow_handoffs,
            })

            calls = list(reply.tool_calls or [])
            for i, call in enumerate(calls):
                if not call.id:
                    call.id = f"desk_{state.turn}_{len(trace['calls'])}_{i}"
            handoff_calls = [c for c in calls if c.name in self.roster.handoff_tool_names]

            if handoff_calls:
                first = handoff_calls[0]
                for c in calls:
                    if c is not first:
                        trace["dropped_tool_calls"].append({"agent": agent_id, "name": c.name, "arguments": c.arguments,
                                                            "why": "sent together with a handoff"})
                target = self.roster.handoff_target(first.name)
                reason = str(first.arguments.get("reason", "")) if isinstance(first.arguments, dict) else ""
                internal += 1
                state.messages.append(AssistantMessage(role="assistant", content=None, tool_calls=[first]))
                if allow_handoffs and target in spec.handoffs:
                    t = self.roster.agents[target]
                    trace["handoffs"].append({"from": agent_id, "to": target, "reason": reason,
                                              "tool": first.name, "tool_call_id": first.id})
                    state.messages.append(ToolMessage(
                        id=first.id, role="tool", requestor="assistant",
                        content=f"Transferred from the {spec.title} to the {t.title}. Reason: {reason}"))
                    state.active = target
                else:
                    why = "handoffs are closed for this turn" if not allow_handoffs else (
                        f"{agent_id} may not hand off to {target}")
                    trace["refused_handoffs"].append({"from": agent_id, "to": target, "reason": reason,
                                                      "tool": first.name, "why": why})
                    state.messages.append(ToolMessage(
                        id=first.id, role="tool", requestor="assistant", error=True,
                        content=f"Handoff refused: {why}. Answer the customer or use your own tools."))
                if internal > cap:
                    return self._finish(state, self._fallback(), agent_id, trace, raws, costs, usages, times,
                                        fallback=True)
                continue

            allowed = set(spec.tools)
            blocked = [c for c in calls if c.name not in allowed]
            kept = [c for c in calls if c.name in allowed]
            if blocked:
                for c in blocked:
                    trace["blocked_tool_calls"].append({"agent": agent_id, "name": c.name, "arguments": c.arguments})
                if not kept:
                    internal += 1
                    state.messages.append(AssistantMessage(role="assistant", content=None, tool_calls=blocked))
                    for c in blocked:
                        state.messages.append(ToolMessage(
                            id=c.id, role="tool", requestor="assistant", error=True,
                            content=f"Tool {c.name} is not available to the {spec.title}."))
                    if internal > cap:
                        return self._finish(state, self._fallback(), agent_id, trace, raws, costs, usages, times,
                                        fallback=True)
                    continue
                reply.tool_calls = kept
            return self._finish(state, reply, agent_id, trace, raws, costs, usages, times)

    # ---- helpers ---------------------------------------------------------

    @staticmethod
    def _fallback() -> AssistantMessage:
        return AssistantMessage(role="assistant", content=FALLBACK_TEXT, cost=0.0)

    def _finish(self, state: DeskState, reply: AssistantMessage, agent_id: str, trace: dict, raws: list,
                costs: list, usages: list, times: list, fallback: bool = False) -> tuple[AssistantMessage, DeskState]:
        trace["fallback"] = fallback
        trace["agent"] = agent_id
        raw: dict[str, Any] = {DESK_KEY: trace}
        if raws:
            raw["llm_raw"] = raws
        out = AssistantMessage(
            role="assistant",
            content=reply.content,
            tool_calls=reply.tool_calls or None,
            cost=_sum_or_none(costs),
            usage=_sum_usage(usages),
            raw_data=raw,
            generation_time_seconds=_sum_or_none(times),
        )
        state.messages.append(out)
        return out, state


def create_airline_desk(tools: list[Any], domain_policy: str, **kwargs: Any) -> AirlineDesk:
    """tau2 agent factory.

    Config sources, later ones win: the ``AIRLINE_DESK_CONFIG`` environment
    variable (path to a JSON or YAML file), ``llm_args["desk_config"]`` (so
    ``tau2 run --agent-llm-args '{"desk_config": {...}}'`` works), and the
    ``config`` keyword. ``--agent-llm scripted`` selects the free scripted mode.
    """
    import os

    import yaml

    config: dict[str, Any] = {}
    path = os.environ.get("AIRLINE_DESK_CONFIG")
    if path:
        with open(path, encoding="utf-8") as fh:
            config.update(flatten(yaml.safe_load(fh) or {}))
    llm_args = dict(kwargs.get("llm_args") or {})
    from_args = llm_args.pop("desk_config", None)
    if isinstance(from_args, str):
        from_args = json.loads(from_args)
    if from_args:
        config.update(flatten(from_args))
    if kwargs.get("config"):
        config.update(flatten(kwargs["config"]))
    return AirlineDesk(
        tools=tools,
        domain_policy=domain_policy,
        llm=kwargs.get("llm") or SCRIPTED_MODEL,
        llm_args=llm_args,
        config=config,
        responder=kwargs.get("responder"),
    )

