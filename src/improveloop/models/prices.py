"""Price table: USD per million tokens, optional per model.

    version: 1
    models:
      anthropic/<model>: {input: 3.0, output: 15.0, cache_read: 0.3, cache_write: 3.75}
      ollama/<model>: {input: 0, output: 0}

A missing ``cache_read`` or ``cache_write`` rate means those tokens cost the
input rate. Cost is None when the model is unpriced or a token count the price
depends on is unknown.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field

from ..families import bare
from .types import CallUsage

PRICES_VERSION = 1
PER = 1_000_000


class Price(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input: float = Field(ge=0)
    output: float = Field(ge=0)
    cache_read: float | None = Field(default=None, ge=0)
    cache_write: float | None = Field(default=None, ge=0)

    def cost(self, usage: CallUsage) -> float | None:
        if usage.calls == 0:
            return 0.0
        # input_tokens includes the cache lanes; each lane adds only its difference from the input rate.
        terms = [
            (usage.input_tokens, self.input),
            (usage.output_tokens, self.output),
            (usage.cache_read_tokens, (self.cache_read if self.cache_read is not None else self.input) - self.input),
            (usage.cache_write_tokens, (self.cache_write if self.cache_write is not None else self.input) - self.input),
        ]
        total = 0.0
        for tokens, rate in terms:
            if rate == 0:
                continue
            if tokens is None:
                return None
            total += tokens * rate
        return total / PER


class PriceTable:
    def __init__(self, prices: dict[str, Price] | None = None):
        self.prices = dict(prices or {})
        by_bare: dict[str, list[Price]] = {}
        for name, price in self.prices.items():
            by_bare.setdefault(bare(name), []).append(price)
        # A bare name is a fallback only when it is unambiguous.
        self._bare = {k: v[0] for k, v in by_bare.items() if len(set(v)) == 1}

    def price_of(self, model: str | None) -> Price | None:
        if not model:
            return None
        return self.prices.get(model) or self._bare.get(bare(model))

    def cost(self, model: str | None, usage: CallUsage) -> float | None:
        price = self.price_of(model)
        if price is None:
            return 0.0 if usage.calls == 0 else None
        return price.cost(usage)


def parse_prices(data: Any) -> PriceTable:
    if not isinstance(data, dict) or data.get("version") != PRICES_VERSION or set(data) - {"version", "models"}:
        raise ValueError(f"a price file is a mapping with version {PRICES_VERSION} and 'models'")
    models = data.get("models") or {}
    if not isinstance(models, dict):
        raise ValueError("'models' must map model strings to prices")
    return PriceTable({name: Price.model_validate(body) for name, body in models.items()})


def load_prices(path: str | Path) -> PriceTable:
    return parse_prices(yaml.safe_load(Path(path).read_text(encoding="utf-8")))
