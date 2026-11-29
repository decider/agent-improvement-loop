"""The ``api`` and ``local`` transports, through LiteLLM (an optional dependency).

LiteLLM is imported only when a call or count needs it. ``local`` is the same
code with a model string such as ``ollama/<model>`` or an explicit ``api_base``.
"""

from __future__ import annotations

import importlib
import json
from typing import Any

from ..boundary import ModelRoute
from .routes import LiteLLMOptions, route_options
from .types import CallUsage, RawResult, Request, ToolCall, TransportError


def import_litellm() -> Any:
    try:
        return importlib.import_module("litellm")
    except ImportError as exc:
        raise TransportError("LiteLLM is not installed; install the 'litellm' extra",
                             sent=False, code="transport_unavailable") from exc


def _get(obj: Any, name: str) -> Any:
    if obj is None:
        return None
    if isinstance(obj, dict):
        return obj.get(name)
    return getattr(obj, name, None)


def _count(value: Any) -> int | None:
    return value if type(value) is int and value >= 0 else None


def openai_response_format(response_format: dict[str, Any] | None) -> dict[str, Any] | None:
    """Accept a bare JSON Schema or an OpenAI-style response_format."""
    if response_format is None or response_format.get("type") in ("json_schema", "json_object", "text"):
        return response_format
    return {"type": "json_schema", "json_schema": {"name": "response", "schema": response_format, "strict": True}}


def usage_from(raw: Any) -> CallUsage:
    """Read LiteLLM's OpenAI-shaped usage. A lane the provider did not report stays None."""
    prompt = _count(_get(raw, "prompt_tokens"))
    output = _count(_get(raw, "completion_tokens"))
    cache_read = _count(_get(raw, "cache_read_input_tokens"))
    if cache_read is None:
        cache_read = _count(_get(_get(raw, "prompt_tokens_details"), "cached_tokens"))
    cache_write = _count(_get(raw, "cache_creation_input_tokens"))
    return CallUsage(calls=1, input_tokens=prompt, output_tokens=output,
                     cache_read_tokens=cache_read, cache_write_tokens=cache_write)


def tool_calls_from(message: Any) -> tuple[ToolCall, ...]:
    calls = []
    for call in _get(message, "tool_calls") or []:
        function = _get(call, "function")
        raw = _get(function, "arguments")
        if isinstance(raw, dict):
            args, raw_text = raw, json.dumps(raw, sort_keys=True)
        else:
            raw_text = raw if isinstance(raw, str) else None
            try:
                args = json.loads(raw_text) if raw_text else {}
                args = args if isinstance(args, dict) else None
            except ValueError:
                args = None
        calls.append(ToolCall(id=_get(call, "id"), name=str(_get(function, "name") or ""), arguments=args,
                              raw_arguments=raw_text))
    return tuple(calls)


class LiteLLMTransport:
    def _options(self, route: ModelRoute) -> LiteLLMOptions:
        opts = route_options(route)
        assert isinstance(opts, LiteLLMOptions)
        return opts

    def count(self, route: ModelRoute, request: Request) -> int:
        litellm = import_litellm()
        tokens = litellm.token_counter(model=route.model, messages=request.messages, tools=request.tools)
        if type(tokens) is not int or tokens < 0:
            raise ValueError(f"LiteLLM returned an invalid token count: {tokens!r}")
        return tokens

    def call(self, route: ModelRoute, request: Request) -> RawResult:
        litellm = import_litellm()
        opts = self._options(route)
        kwargs: dict[str, Any] = {"model": route.model, "messages": request.messages}
        if request.tools:
            kwargs["tools"] = request.tools
        if request.response_format is not None:
            kwargs["response_format"] = openai_response_format(request.response_format)
        for key, arg in (("max_tokens", "max_tokens"), ("temperature", "temperature"), ("top_p", "top_p"),
                         ("timeout_s", "timeout"), ("api_base", "api_base")):
            value = getattr(opts, key)
            if value is not None:
                kwargs[arg] = value
        kwargs.update(opts.extra)
        try:
            response = litellm.completion(**kwargs)
        except Exception as exc:
            raise TransportError(f"{type(exc).__name__}: {exc}", sent=True, code="provider_error") from exc
        choices = _get(response, "choices") or []
        if not choices:
            raise TransportError("provider returned no choices", sent=True, code="empty_response")
        message = _get(choices[0], "message")
        content = _get(message, "content")
        return RawResult(
            text=content if isinstance(content, str) else None,
            tool_calls=tool_calls_from(message),
            model_served=_get(response, "model") or None,
            usage=usage_from(_get(response, "usage")),
            finish_reason=_get(choices[0], "finish_reason"),
        )
