"""Model routing and usage receipts.

    routes = load_routes("routes.yaml")
    client = ModelClient(UsageLedger("outputs/usage.jsonl"), load_prices("prices.yaml"), routes=routes)
    gen = client.generate("judge", [{"role": "user", "content": "..."}])
    client.ledger.totals()      # known sums plus the count of unknowns

Transports: ``api`` and ``local`` (LiteLLM, optional), ``scripted`` (no network,
zero cost) and ``cli`` (Claude Code or Codex; off unless enabled).
"""

from .client import ModelClient, estimate_tokens, generate
from .ledger import KnownTotal, UsageLedger, UsageTotals, record_usage, totals
from .prices import Price, PriceTable, load_prices, parse_prices
from .routes import (DEFAULT_ROLES, TRANSPORTS, RouteError, RouteTable, judge_route_allowed, judge_route_refusal,
                     load_routes, parse_routes, route_options)
from .types import (CallUsage, Generation, InputCount, ModelCallFailed, ModelError, ModelRefusal, Receipt, ToolCall,
                    TransportError)

__all__ = [
    "DEFAULT_ROLES", "TRANSPORTS",
    "CallUsage", "Generation", "InputCount", "KnownTotal", "ModelCallFailed", "ModelClient", "ModelError",
    "ModelRefusal", "Price", "PriceTable", "Receipt", "RouteError", "RouteTable", "ToolCall", "TransportError",
    "UsageLedger", "UsageTotals",
    "estimate_tokens", "generate", "judge_route_allowed", "judge_route_refusal", "load_prices", "load_routes",
    "parse_prices", "parse_routes", "record_usage", "route_options", "totals",
]
