"""Read the desk's handoffs back out of a tau2 trajectory.

Every assistant message the desk returns carries ``raw_data["airline_desk"]``:

    {
      "version": 1,
      "agent": "booking",            # desk agent that wrote this message
      "start_agent": "triage",       # agent active when the turn began
      "handoffs": [{"from": "triage", "to": "booking", "reason": "...",
                    "tool": "transfer_to_booking", "tool_call_id": "..."}],
      "refused_handoffs": [...],     # handoff calls the desk refused (not allowed, or cap reached)
      "blocked_tool_calls": [...],   # environment tools the agent called but does not have
      "dropped_tool_calls": [...],   # calls sent together with a handoff and not executed
      "handoff_cap_reached": false,  # the agent had to answer without handoff tools
      "fallback": false,             # the desk answered with its fixed fallback text
      "calls": [{"agent", "model", "transport", "cost", "usage", "handoffs_offered"}]
    }

The handoffs listed on a message happened, in order, before that message in
the same turn. ``iter_events`` turns a trajectory into events shaped like
``improveloop.records.Event`` without ``seq`` (the caller numbers them).
Messages with no desk data (tau2's fixed greeting) are attributed to the
entry agent.
"""

from __future__ import annotations

import json
from typing import Any, Iterator

from tau2.data_model.message import AssistantMessage, Message, MultiToolMessage, ToolMessage, UserMessage

DESK_KEY = "airline_desk"


def desk_info(message: Message) -> dict[str, Any] | None:
    raw = getattr(message, "raw_data", None)
    info = raw.get(DESK_KEY) if isinstance(raw, dict) else None
    return info if isinstance(info, dict) else None


def agent_of(message: Message, entry: str = "triage") -> str:
    info = desk_info(message)
    return str(info["agent"]) if info and info.get("agent") else entry


def handoffs_of(message: Message) -> list[dict[str, Any]]:
    info = desk_info(message)
    return list(info.get("handoffs", [])) if info else []


def handoff_path(messages: list[Message], entry: str = "triage") -> list[str]:
    """The sequence of active agents across the run, starting at the entry agent."""
    path = [entry]
    for m in messages:
        for h in handoffs_of(m):
            path.append(h["to"])
    return path


def desk_events(message: Message, last_agent: str) -> Iterator[dict[str, Any]]:
    """The desk's own events recorded on one message: each handoff, then refused,
    blocked and dropped calls as notes. They happened before the message itself."""
    info = desk_info(message) or {}
    at = getattr(message, "timestamp", None)
    for h in info.get("handoffs", []):
        yield {"actor": h["from"], "kind": "handoff", "content": h.get("reason") or None,
               "data": {"from": h["from"], "to": h["to"], "tool": h.get("tool")}, "at": at}
    for key in ("refused_handoffs", "blocked_tool_calls", "dropped_tool_calls"):
        for item in info.get(key, []):
            yield {"actor": item.get("agent") or item.get("from") or last_agent, "kind": "note",
                   "content": key, "data": dict(item), "at": at}


def iter_events(messages: list[Message], entry: str = "triage") -> Iterator[dict[str, Any]]:
    """Events (actor, kind, content, data, at) in trajectory order, with handoffs as their own events."""
    last_agent = entry
    for m in messages:
        at = getattr(m, "timestamp", None)
        if isinstance(m, AssistantMessage):
            yield from desk_events(m, last_agent)
            actor = agent_of(m, entry)
            last_agent = actor
            if m.tool_calls:
                for c in m.tool_calls:
                    yield {"actor": actor, "kind": "tool_call", "content": None,
                           "data": {"id": c.id, "name": c.name, "arguments": c.arguments}, "at": at}
            if m.content:
                yield {"actor": actor, "kind": "message", "content": m.content, "data": {"to": "user"}, "at": at}
        elif isinstance(m, UserMessage):
            if m.content:
                yield {"actor": "user", "kind": "message", "content": m.content, "data": {"to": last_agent}, "at": at}
        elif isinstance(m, (ToolMessage, MultiToolMessage)):
            for t in (m.tool_messages if isinstance(m, MultiToolMessage) else [m]):
                yield {"actor": "environment", "kind": "tool_result", "content": t.content,
                       "data": {"id": t.id, "error": t.error}, "at": getattr(t, "timestamp", at)}


def summary(messages: list[Message], entry: str = "triage") -> dict[str, Any]:
    """Counts a reviewer wants first: handoffs, refusals, blocked calls, cap hits."""
    infos = [desk_info(m) for m in messages if isinstance(m, AssistantMessage)]
    infos = [i for i in infos if i]
    return {
        "path": handoff_path(messages, entry),
        "handoffs": sum(len(i.get("handoffs", [])) for i in infos),
        "refused_handoffs": sum(len(i.get("refused_handoffs", [])) for i in infos),
        "blocked_tool_calls": sum(len(i.get("blocked_tool_calls", [])) for i in infos),
        "cap_reached_turns": sum(1 for i in infos if i.get("handoff_cap_reached")),
        "fallback_turns": sum(1 for i in infos if i.get("fallback")),
    }


def to_json(messages: list[Message], entry: str = "triage") -> str:
    return json.dumps(list(iter_events(messages, entry)), default=str, indent=2)
