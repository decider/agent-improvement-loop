"""One call surface for every transport: ``generate(route, messages, ...)``.

Each call appends exactly one receipt to the usage ledger: ``ok``, ``refused``
(no model request was sent; zero calls) or ``error`` (a request was attempted;
usage unknown unless observed). Refusals and errors raise after the receipt is
written, so a caller can never lose track of spend.
"""

from __future__ import annotations

import json
import math
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Mapping

from ..boundary import ModelRoute
from ..records import canonical_json, canonical_sha256
from .cli import CliTransport
from .ledger import UsageLedger
from .litellm_transport import LiteLLMTransport
from .prices import PriceTable
from .routes import RouteError, RouteTable, count_method, route_options
from .scripted import ScriptedTransport
from .types import (CallUsage, Generation, InputCount, ModelCallFailed, ModelRefusal, RawResult, Receipt, Request,
                    TransportError)

CHARS_PER_TOKEN = 3  # Deliberately low, so the estimate errs towards refusing.


def estimate_tokens(request: Request) -> int:
    """A rough, conservative local count of everything sent: messages, tools and response format."""
    text = canonical_json({"messages": request.messages, "tools": request.tools,
                           "response_format": request.response_format})
    return math.ceil(len(text) / CHARS_PER_TOKEN)


def request_sha256(request: Request) -> str:
    return canonical_sha256({"messages": request.messages, "tools": request.tools,
                             "response_format": request.response_format})


def default_transports(allow_cli: bool | None) -> dict[str, Any]:
    litellm = LiteLLMTransport()
    return {"api": litellm, "local": litellm, "scripted": ScriptedTransport(), "cli": CliTransport(allow_cli)}


class ModelClient:
    """Routes, prices, a ledger and transports, behind one ``generate`` method."""

    def __init__(self, ledger: UsageLedger, prices: PriceTable | None = None, *, routes: RouteTable | None = None,
                 allow_cli: bool | None = None, transports: Mapping[str, Any] | None = None,
                 tags: Mapping[str, str] | None = None):
        if not isinstance(ledger, UsageLedger):
            raise TypeError("a ModelClient needs a UsageLedger: every call is recorded")
        self.ledger = ledger
        self.prices = prices or PriceTable()
        self.routes = routes
        self.transports = {**default_transports(allow_cli), **dict(transports or {})}
        self.tags = dict(tags or {})

    def route(self, role_or_route: ModelRoute | str) -> ModelRoute:
        if isinstance(role_or_route, ModelRoute):
            return role_or_route
        if self.routes is None:
            raise RouteError("pass a ModelRoute, or give the client a RouteTable to look roles up")
        return self.routes.get(role_or_route)

    def generate(self, route: ModelRoute | str, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
                 response_format: dict[str, Any] | None = None, *, tags: Mapping[str, str] | None = None) -> Generation:
        route = self.route(route)
        request = Request(messages=list(messages), tools=list(tools) if tools else None, response_format=response_format)
        started = time.monotonic()
        base: dict[str, Any] = dict(
            receipt_id=uuid.uuid4().hex, at=datetime.now(timezone.utc).isoformat(timespec="milliseconds"),
            role=route.role, transport=route.transport, model_requested=route.model,
            request_sha256=request_sha256(request), tags={**self.tags, **dict(tags or {})},
        )

        def refuse(code: str, message: str, *, input_count: InputCount | None = None, detail: dict | None = None):
            receipt = Receipt(**base, status="refused", refusal=code, error=message, usage=CallUsage.none_sent(),
                              input_count=input_count, duration_s=time.monotonic() - started, detail=detail or {})
            self.ledger.append(receipt)
            return ModelRefusal(f"{route.role}: refused ({code}): {message}", receipt)

        try:
            opts = route_options(route)
        except RouteError as exc:
            raise refuse("invalid_route", str(exc)) from exc
        transport = self.transports.get(route.transport)
        if transport is None:
            raise refuse("invalid_route", f"no transport registered for {route.transport!r}")

        input_count = None
        if opts.input_limit is not None:
            method = count_method(route)
            try:
                tokens = estimate_tokens(request) if method == "estimate" else transport.count(route, request)
            except Exception as exc:  # noqa: BLE001 - any count failure refuses
                failed = InputCount(method=method, tokens=None, limit=opts.input_limit, status="failed")  # type: ignore[arg-type]
                raise refuse("count_failed", f"{type(exc).__name__}: {exc}", input_count=failed) from exc
            status = "over_limit" if tokens > opts.input_limit else "accepted"
            input_count = InputCount(method=method, tokens=tokens, limit=opts.input_limit, status=status)  # type: ignore[arg-type]
            if status == "over_limit":
                raise refuse("input_over_limit", f"input counted at {tokens} tokens ({method}) exceeds the limit of "
                             f"{opts.input_limit}; the input was not trimmed", input_count=input_count)

        try:
            raw: RawResult = transport.call(route, request)
        except TransportError as exc:
            if not exc.sent:
                raise refuse(exc.code, str(exc), input_count=input_count, detail=exc.detail) from exc
            receipt = Receipt(**base, status="error", error=str(exc), error_type=exc.code, usage=CallUsage(),
                              input_count=input_count, duration_s=time.monotonic() - started, detail=exc.detail)
            self.ledger.append(receipt)
            raise ModelCallFailed(f"{route.role}: call failed: {exc}", receipt) from exc
        except Exception as exc:  # noqa: BLE001 - a transport bug must still leave a receipt
            receipt = Receipt(**base, status="error", error=f"{type(exc).__name__}: {exc}", error_type="unexpected",
                              usage=CallUsage(), input_count=input_count, duration_s=time.monotonic() - started)
            self.ledger.append(receipt)
            raise ModelCallFailed(f"{route.role}: call failed: {exc}", receipt) from exc

        cost = 0.0 if raw.known_zero_cost else self.prices.cost(raw.model_served, raw.usage)
        usage = raw.usage.model_copy(update={"cost_usd": cost})
        parsed = raw.parsed
        detail = dict(raw.detail)
        if response_format is not None and parsed is None and raw.text is not None:
            try:
                parsed = json.loads(raw.text)
            except ValueError:
                detail["parse_error"] = "text is not valid JSON"
        receipt = Receipt(**base, status="ok", model_served=raw.model_served, usage=usage, input_count=input_count,
                          duration_s=time.monotonic() - started, detail=detail)
        self.ledger.append(receipt)
        return Generation(role=route.role, transport=route.transport, model_requested=route.model,
                          model_served=raw.model_served, text=raw.text, tool_calls=raw.tool_calls, parsed=parsed,
                          finish_reason=raw.finish_reason, usage=usage, receipt_id=receipt.receipt_id)


def generate(route: ModelRoute, messages: list[dict[str, Any]], tools: list[dict[str, Any]] | None = None,
             response_format: dict[str, Any] | None = None, *, ledger: UsageLedger, prices: PriceTable | None = None,
             allow_cli: bool | None = None, tags: Mapping[str, str] | None = None) -> Generation:
    """One call through a fresh client. The ledger is required: every call leaves a receipt."""
    return ModelClient(ledger, prices, allow_cli=allow_cli).generate(route, messages, tools, response_format, tags=tags)
