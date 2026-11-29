"""Usage ledger: one JSONL receipt per call, refusal or failed call.

Totals keep unknowns apart: each metric reports the sum of known values and
the number of receipts where it was unknown.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Iterable

from pydantic import BaseModel, ConfigDict

from ..records import Usage, known_total
from .types import Receipt

METRICS = ("calls", "input_tokens", "output_tokens", "cache_read_tokens", "cache_write_tokens", "cost_usd")


class KnownTotal(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    known: float
    unknown: int


class UsageTotals(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    receipts: int
    ok: int
    refused: int
    errors: int
    metrics: dict[str, KnownTotal]


class UsageLedger:
    """Append-only JSONL file of receipts."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def append(self, receipt: Receipt) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        line = receipt.model_dump_json() + "\n"
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(line)
            fh.flush()
            os.fsync(fh.fileno())

    def receipts(self) -> list[Receipt]:
        if not self.path.exists():
            return []
        return [Receipt.model_validate_json(ln) for ln in self.path.read_text(encoding="utf-8").splitlines() if ln.strip()]

    def totals(self, *, role: str | None = None, model: str | None = None) -> UsageTotals:
        rows = [r for r in self.receipts()
                if (role is None or r.role == role) and (model is None or model in (r.model_served, r.model_requested))]
        return totals(rows)


def totals(receipts: Iterable[Receipt]) -> UsageTotals:
    rows = list(receipts)
    metrics = {}
    for name in METRICS:
        known, unknown = known_total([getattr(r.usage, name) for r in rows])
        metrics[name] = KnownTotal(known=known, unknown=unknown)
    return UsageTotals(receipts=len(rows), ok=sum(r.status == "ok" for r in rows),
                       refused=sum(r.status == "refused" for r in rows),
                       errors=sum(r.status == "error" for r in rows), metrics=metrics)


def record_usage(receipts: Iterable[Receipt]) -> tuple[Usage, ...]:
    """Run-record usage rows, one per (role, model served). A sum with any unknown part is unknown."""
    groups: dict[tuple[str, str | None], list[Receipt]] = {}
    for r in receipts:
        groups.setdefault((r.role, r.model_served), []).append(r)

    def total(rows: list[Receipt], name: str) -> float | None:
        values = [getattr(r.usage, name) for r in rows]
        return None if any(v is None for v in values) else sum(values)

    out = []
    for (role, model), rows in sorted(groups.items(), key=lambda kv: (kv[0][0], kv[0][1] or "")):
        ints = {n: total(rows, n) for n in ("calls", "input_tokens", "output_tokens", "cache_read_tokens")}
        out.append(Usage(role=role, model=model, cost_usd=total(rows, "cost_usd"),
                         **{k: (None if v is None else int(v)) for k, v in ints.items()}))
    return tuple(out)
