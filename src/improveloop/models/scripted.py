"""The ``scripted`` transport: deterministic answers from a script, no network.

A script is a list of entries (YAML or JSON, a bare list or ``{entries: [...]}``):

    - match: "refund"          # optional regex searched in the last user message
      turn: 0                  # optional: number of earlier assistant messages
      text: "I can help with that."
      tool_calls: [{name: lookup, arguments: {id: 7}}]
      model_served: scripted-agent   # optional; default is the route's model
      usage: {input_tokens: 12, output_tokens: 6}   # optional; otherwise unknown

The first entry whose conditions all hold answers; an entry with no
conditions always applies. The choice depends only on the messages, so the
same conversation always gets the same answer. Cost is a known zero.
"""

from __future__ import annotations

import json
import re
from functools import lru_cache
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from ..boundary import ModelRoute
from .routes import ScriptedOptions, route_options
from .types import CallUsage, RawResult, Request, ToolCall, TransportError


class ScriptUsage(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input_tokens: int | None = Field(default=None, ge=0)
    output_tokens: int | None = Field(default=None, ge=0)
    cache_read_tokens: int | None = Field(default=None, ge=0)
    cache_write_tokens: int | None = Field(default=None, ge=0)


class ScriptToolCall(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    id: str | None = None
    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)


class ScriptEntry(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    match: str | None = None
    turn: int | None = Field(default=None, ge=0)
    text: str | None = None
    tool_calls: tuple[ScriptToolCall, ...] = ()
    model_served: str | None = None
    finish_reason: str | None = "stop"
    usage: ScriptUsage = ScriptUsage()

    def applies(self, last_user: str, turn: int) -> bool:
        if self.match is not None and not re.search(self.match, last_user):
            return False
        return self.turn is None or self.turn == turn


def parse_script(data: Any) -> tuple[ScriptEntry, ...]:
    if isinstance(data, dict) and set(data) == {"entries"}:
        data = data["entries"]
    if not isinstance(data, list) or not data:
        raise ValueError("a script is a non-empty list of entries")
    return tuple(ScriptEntry.model_validate(entry) for entry in data)


@lru_cache(maxsize=64)
def _load_script(path: str, mtime_ns: int) -> tuple[ScriptEntry, ...]:
    return parse_script(yaml.safe_load(Path(path).read_text(encoding="utf-8")))


def load_script(path: str | Path) -> tuple[ScriptEntry, ...]:
    p = Path(path)
    return _load_script(str(p.resolve()), p.stat().st_mtime_ns)


def _text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


class ScriptedTransport:
    def _entries(self, route: ModelRoute) -> tuple[ScriptEntry, ...]:
        opts = route_options(route)
        assert isinstance(opts, ScriptedOptions)
        try:
            return load_script(opts.script) if opts.script else parse_script(opts.responses)
        except (OSError, ValueError) as exc:
            raise TransportError(f"bad script: {exc}", sent=False, code="bad_script") from exc

    def count(self, route: ModelRoute, request: Request) -> int:  # pragma: no cover - estimate is the default
        raise ValueError("scripted routes count with the local estimate")

    def call(self, route: ModelRoute, request: Request) -> RawResult:
        entries = self._entries(route)
        users = [m for m in request.messages if m.get("role") == "user"]
        last_user = _text(users[-1].get("content")) if users else ""
        turn = sum(1 for m in request.messages if m.get("role") == "assistant")
        entry = next((e for e in entries if e.applies(last_user, turn)), None)
        if entry is None:
            raise TransportError(f"no script entry applies at turn {turn}", sent=False, code="script_no_match")
        parsed = None
        if request.response_format is not None and entry.text is not None:
            try:
                parsed = json.loads(entry.text)
            except ValueError:
                parsed = None
        return RawResult(
            text=entry.text,
            tool_calls=tuple(ToolCall(id=c.id or f"call_{i}", name=c.name, arguments=dict(c.arguments),
                                      raw_arguments=json.dumps(c.arguments, sort_keys=True))
                             for i, c in enumerate(entry.tool_calls)),
            model_served=entry.model_served or route.model,
            usage=CallUsage(calls=1, cost_usd=0.0, **entry.usage.model_dump()),
            finish_reason=entry.finish_reason,
            parsed=parsed,
            known_zero_cost=True,
        )
