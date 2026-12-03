"""Desk configuration: every lever is a config key, resolved to plain data.

Config is a flat mapping of dotted keys (nested dicts are flattened):

    prompts.shared           file name in prompts/ or inline text
    prompts.<agent id>       file name in prompts/ or inline text
    handoffs                 file name in the product root, or an inline roster mapping
    tools.descriptions       mapping tool name -> description (or {description, parameters}),
                             or a file name in tool_descriptions/ (default desk.yaml)
    agent.temperature        float, sent to the model
    agent.max_output_tokens  int, sent to the model as max_tokens
    agent.max_handoffs_per_turn  int >= 1; after that many internal steps in one turn
                             the active agent must answer without handoff tools

Unknown keys, missing files and bad values raise ``ConfigError`` before any
model call, so a bad config is a setup refusal, not behaviour.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Mapping

import yaml

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
PROMPTS_DIR = PRODUCT_ROOT / "prompts"
TOOL_DESCRIPTIONS_DIR = PRODUCT_ROOT / "tool_descriptions"

DEFAULT_HANDOFFS = "handoffs.yaml"
DEFAULT_MAX_HANDOFFS_PER_TURN = 4
DEFAULT_TOOL_DESCRIPTIONS = "desk.yaml"  # tool_descriptions/desk.yaml; a config that sets the key replaces it

_PROMPT_FILE = re.compile(r"^[A-Za-z0-9_.-]+\.(md|txt)$")
_YAML_FILE = re.compile(r"^[A-Za-z0-9_.-]+\.ya?ml$")
_AGENT_ID = re.compile(r"^[a-z][a-z0-9_]*$")

# Keys whose value is itself a mapping; flattening stops there.
_MAPPING_KEYS = {"handoffs", "tools.descriptions"}
_SCALAR_KEYS = {"agent.temperature", "agent.max_output_tokens", "agent.max_handoffs_per_turn"}


class ConfigError(ValueError):
    """The config cannot be used. Raised before any model call."""


@dataclass(frozen=True)
class AgentSpec:
    id: str
    title: str
    handoff_description: str
    tools: tuple[str, ...]
    handoffs: tuple[str, ...]


@dataclass(frozen=True)
class Roster:
    entry: str
    handoff_prefix: str
    agents: dict[str, AgentSpec]
    source: str

    def handoff_tool(self, agent_id: str) -> str:
        return f"{self.handoff_prefix}{agent_id}"

    def handoff_target(self, tool_name: str) -> str | None:
        """The agent a handoff tool name points at, or None if it is not a handoff tool."""
        if tool_name.startswith(self.handoff_prefix):
            target = tool_name[len(self.handoff_prefix):]
            if target in self.agents:
                return target
        return None

    @property
    def handoff_tool_names(self) -> frozenset[str]:
        return frozenset(self.handoff_tool(a) for a in self.agents)


@dataclass(frozen=True)
class ResolvedConfig:
    """Everything the desk needs, with files read and defaults applied."""

    roster: Roster
    prompts: dict[str, str]                 # "shared" and every agent id -> text
    prompt_sources: dict[str, str]          # where each prompt came from (file name or "inline")
    tool_descriptions: dict[str, dict[str, Any]]  # tool -> {"description": str|None, "parameters": {arg: str}}
    temperature: float | None
    max_output_tokens: int | None
    max_handoffs_per_turn: int
    raw: dict[str, Any] = field(default_factory=dict)

    def fingerprint(self) -> str:
        """sha256 of everything that shapes the desk's behaviour (texts, roster, settings)."""
        payload = {
            "roster": {
                "entry": self.roster.entry,
                "prefix": self.roster.handoff_prefix,
                "agents": {k: vars(v) for k, v in sorted(self.roster.agents.items())},
            },
            "prompts": self.prompts,
            "tool_descriptions": self.tool_descriptions,
            "temperature": self.temperature,
            "max_output_tokens": self.max_output_tokens,
            "max_handoffs_per_turn": self.max_handoffs_per_turn,
        }
        blob = json.dumps(payload, sort_keys=True, separators=(",", ":"), default=list)
        return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def flatten(config: Mapping[str, Any] | None, prefix: str = "") -> dict[str, Any]:
    """Flatten nested dicts into dotted keys, stopping at mapping-valued keys."""
    out: dict[str, Any] = {}
    for key, value in (config or {}).items():
        if not isinstance(key, str) or not key:
            raise ConfigError(f"config keys must be non-empty strings, got {key!r}")
        full = f"{prefix}{key}"
        if isinstance(value, Mapping) and full not in _MAPPING_KEYS:
            out.update(flatten(value, prefix=f"{full}."))
        else:
            if full in out:
                raise ConfigError(f"config key {full!r} given twice")
            out[full] = value
    return out


def load_roster(value: Any = DEFAULT_HANDOFFS) -> Roster:
    if isinstance(value, Mapping):
        data, source = dict(value), "inline"
    elif isinstance(value, str) and _YAML_FILE.match(value):
        path = PRODUCT_ROOT / value
        if not path.is_file():
            raise ConfigError(f"handoffs file not found: {value}")
        data, source = yaml.safe_load(path.read_text(encoding="utf-8")), value
    else:
        raise ConfigError("handoffs must be a .yaml file name in the product root or an inline mapping")
    return parse_roster(data, source)


def parse_roster(data: Any, source: str = "inline") -> Roster:
    if not isinstance(data, Mapping):
        raise ConfigError("a handoffs roster must be a mapping")
    if data.get("version", 1) != 1:
        raise ConfigError(f"unsupported handoffs version {data.get('version')!r}")
    prefix = data.get("handoff_prefix", "transfer_to_")
    agents_raw = data.get("agents")
    if not isinstance(agents_raw, Mapping) or not agents_raw:
        raise ConfigError("handoffs roster needs a non-empty 'agents' mapping")
    agents: dict[str, AgentSpec] = {}
    for agent_id, spec in agents_raw.items():
        if not isinstance(agent_id, str) or not _AGENT_ID.match(agent_id):
            raise ConfigError(f"bad agent id {agent_id!r}")
        if not isinstance(spec, Mapping):
            raise ConfigError(f"agent {agent_id} must be a mapping")
        unknown = set(spec) - {"title", "handoff_description", "tools", "handoffs"}
        if unknown:
            raise ConfigError(f"agent {agent_id} has unknown fields {sorted(unknown)}")
        tools = tuple(spec.get("tools") or ())
        handoffs = tuple(spec.get("handoffs") or ())
        if len(set(tools)) != len(tools) or len(set(handoffs)) != len(handoffs):
            raise ConfigError(f"agent {agent_id} lists a tool or handoff twice")
        agents[agent_id] = AgentSpec(
            id=agent_id,
            title=str(spec.get("title") or agent_id),
            handoff_description=str(spec.get("handoff_description") or ""),
            tools=tools,
            handoffs=handoffs,
        )
    entry = data.get("entry", next(iter(agents)))
    if entry not in agents:
        raise ConfigError(f"entry agent {entry!r} is not in the roster")
    for spec in agents.values():
        for target in spec.handoffs:
            if target not in agents:
                raise ConfigError(f"agent {spec.id} hands off to unknown agent {target!r}")
            if target == spec.id:
                raise ConfigError(f"agent {spec.id} cannot hand off to itself")
    return Roster(entry=entry, handoff_prefix=str(prefix), agents=agents, source=source)


def _resolve_prompt(key: str, value: Any) -> tuple[str, str]:
    if not isinstance(value, str) or not value.strip():
        raise ConfigError(f"{key} must be a prompt file name or non-empty inline text")
    if _PROMPT_FILE.match(value):
        path = PROMPTS_DIR / value
        if not path.is_file():
            raise ConfigError(f"{key}: prompt file not found in prompts/: {value}")
        return path.read_text(encoding="utf-8").strip(), value
    return value.strip(), "inline"


def _resolve_tool_descriptions(value: Any) -> dict[str, dict[str, Any]]:
    if isinstance(value, str):
        if not _YAML_FILE.match(value):
            raise ConfigError("tools.descriptions must be a mapping or a .yaml file name in tool_descriptions/")
        path = TOOL_DESCRIPTIONS_DIR / value
        if not path.is_file():
            raise ConfigError(f"tools.descriptions file not found: {value}")
        value = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    if not isinstance(value, Mapping):
        raise ConfigError("tools.descriptions must be a mapping of tool name to description")
    out: dict[str, dict[str, Any]] = {}
    for name, item in value.items():
        if isinstance(item, str):
            out[str(name)] = {"description": item, "parameters": {}}
        elif isinstance(item, Mapping):
            extra = set(item) - {"description", "parameters"}
            if extra:
                raise ConfigError(f"tools.descriptions.{name} has unknown fields {sorted(extra)}")
            params = item.get("parameters") or {}
            if not isinstance(params, Mapping) or not all(isinstance(v, str) for v in params.values()):
                raise ConfigError(f"tools.descriptions.{name}.parameters must map argument names to text")
            desc = item.get("description")
            if desc is not None and not isinstance(desc, str):
                raise ConfigError(f"tools.descriptions.{name}.description must be text")
            out[str(name)] = {"description": desc, "parameters": dict(params)}
        else:
            raise ConfigError(f"tools.descriptions.{name} must be text or a mapping")
    return out


def resolve_config(config: Mapping[str, Any] | None = None) -> ResolvedConfig:
    flat = flatten(config)
    roster = load_roster(flat.get("handoffs", DEFAULT_HANDOFFS))
    allowed = _MAPPING_KEYS | _SCALAR_KEYS | {"prompts.shared"} | {f"prompts.{a}" for a in roster.agents}
    unknown = sorted(set(flat) - allowed)
    if unknown:
        raise ConfigError(f"unknown config keys {unknown}; allowed: {sorted(allowed)}")

    prompts: dict[str, str] = {}
    sources: dict[str, str] = {}
    for name in ["shared", *roster.agents]:
        key = f"prompts.{name}"
        prompts[name], sources[name] = _resolve_prompt(key, flat.get(key, f"{name}.md"))

    temperature = flat.get("agent.temperature")
    if temperature is not None and (isinstance(temperature, bool) or not isinstance(temperature, (int, float))):
        raise ConfigError("agent.temperature must be a number")
    max_tokens = flat.get("agent.max_output_tokens")
    if max_tokens is not None and (isinstance(max_tokens, bool) or not isinstance(max_tokens, int) or max_tokens < 1):
        raise ConfigError("agent.max_output_tokens must be a positive integer")
    max_handoffs = flat.get("agent.max_handoffs_per_turn", DEFAULT_MAX_HANDOFFS_PER_TURN)
    if isinstance(max_handoffs, bool) or not isinstance(max_handoffs, int) or max_handoffs < 1:
        raise ConfigError("agent.max_handoffs_per_turn must be a positive integer")

    descriptions = _resolve_tool_descriptions(flat.get("tools.descriptions", DEFAULT_TOOL_DESCRIPTIONS))
    return ResolvedConfig(
        roster=roster,
        prompts=prompts,
        prompt_sources=sources,
        tool_descriptions=descriptions,
        temperature=None if temperature is None else float(temperature),
        max_output_tokens=max_tokens,
        max_handoffs_per_turn=max_handoffs,
        raw=flat,
    )
