"""Value types for model calls: generations, usage, receipts and errors.

A value that was not observed is ``None`` (unknown), never zero. Zero means
zero was observed, for example a refusal that made no model call.

Token convention: ``input_tokens`` counts every prompt token, including cache
reads and cache writes. ``cache_read_tokens`` and ``cache_write_tokens`` are
parts of it, so totals add up without double counting.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field

RECEIPT_VERSION = 1


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class ToolCall(_Strict):
    id: str | None = None
    name: str
    arguments: dict[str, Any] | None = Field(default=None, description="Parsed arguments; None if they were not valid JSON.")
    raw_arguments: str | None = Field(default=None, description="The arguments exactly as the model sent them.")


class CallUsage(_Strict):
    """Usage of one generate() call. Each number is observed, or None."""

    calls: int | None = Field(default=None, description="Model requests sent; None when not observable (CLI, errors).")
    input_tokens: int | None = None
    output_tokens: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    cost_usd: float | None = None

    @classmethod
    def none_sent(cls) -> "CallUsage":
        """No request left this process: every count is a known zero."""
        return cls(calls=0, input_tokens=0, output_tokens=0, cache_read_tokens=0, cache_write_tokens=0, cost_usd=0.0)


class InputCount(_Strict):
    """The pre-generation input count for a route with an input limit."""

    method: Literal["litellm", "estimate"]
    tokens: int | None = Field(default=None, description="None when the count itself failed.")
    limit: int
    status: Literal["accepted", "over_limit", "failed"]


class Generation(_Strict):
    role: str
    transport: str
    model_requested: str
    model_served: str | None = Field(description="Model the provider reported; None when it did not say.")
    text: str | None = None
    tool_calls: tuple[ToolCall, ...] = ()
    parsed: Any = Field(default=None, description="Decoded JSON when a response_format was given and the text parsed.")
    finish_reason: str | None = None
    usage: CallUsage
    receipt_id: str


ReceiptStatus = Literal["ok", "refused", "error"]


class Receipt(_Strict):
    """One ledger line: a call, a refusal or a failed call. Holds no message content."""

    schema_version: Literal[1] = RECEIPT_VERSION
    receipt_id: str
    at: str = Field(description="ISO-8601 UTC time the call started.")
    role: str
    transport: str
    model_requested: str
    model_served: str | None = None
    status: ReceiptStatus
    refusal: str | None = Field(default=None, description="Refusal code when status is 'refused'.")
    error: str | None = None
    error_type: str | None = None
    usage: CallUsage
    input_count: InputCount | None = None
    request_sha256: str = Field(pattern=r"^[0-9a-f]{64}$", description="Hash of messages, tools and response format.")
    duration_s: float | None = None
    detail: dict[str, Any] = Field(default_factory=dict, description="Transport facts, e.g. a CLI's own cost quote.")
    tags: dict[str, str] = Field(default_factory=dict, description="Caller labels such as a run id.")


@dataclass(frozen=True)
class Request:
    messages: list[dict[str, Any]]
    tools: list[dict[str, Any]] | None = None
    response_format: dict[str, Any] | None = None


@dataclass(frozen=True)
class RawResult:
    """What a transport returns before pricing and receipts."""

    text: str | None
    tool_calls: tuple[ToolCall, ...] = ()
    model_served: str | None = None
    usage: CallUsage = field(default_factory=CallUsage)
    finish_reason: str | None = None
    parsed: Any = None
    detail: dict[str, Any] = field(default_factory=dict)
    known_zero_cost: bool = False


class ModelError(RuntimeError):
    """Base class. ``receipt`` is the ledger line written for the call."""

    def __init__(self, message: str, receipt: Receipt | None = None):
        super().__init__(message)
        self.receipt = receipt


class ModelRefusal(ModelError):
    """Refused before any model request; the receipt shows zero calls."""

    @property
    def code(self) -> str | None:
        return self.receipt.refusal if self.receipt else None


class ModelCallFailed(ModelError):
    """The request was attempted and failed; usage is unknown unless observed."""


class TransportError(Exception):
    """Raised by a transport. ``sent`` says whether a request may have reached a model."""

    def __init__(self, message: str, *, sent: bool, code: str = "transport_error", detail: dict[str, Any] | None = None):
        super().__init__(message)
        self.sent = sent
        self.code = code
        self.detail = detail or {}
