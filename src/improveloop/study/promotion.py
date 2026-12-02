"""Promotion records: who adopted which candidate, on what evidence.

Promotion needs a cited integration verdict that decided ``promote`` on the
current product revision over exactly the original (root) scenarios. Only each
study's official verdict can be cited: its first logged verdict, or the one a recorded
setup rerun put in its place; a later recomputation cannot. Since
2026-12-01 that integration is a no-harm check of promoted A/Bs; the record names
the A/B studies it integrated.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from ..records import ScenarioRef
from ..store import Store
from .evidence import now, scenario_key
from .baseline import official_heads
from .verdict import Verdict

FINDING = "promotion"


class PromotionRefused(ValueError):
    pass


class PromotionRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    candidate_revision: str
    scope: str
    verdicts: tuple[str, ...] = Field(min_length=1, description="sha256 of each cited verdict.")
    product_revision: str
    evaluator_version: str
    decider: str
    decided_at: str
    integrates: tuple[str, ...] = ()  # the promoted A/B studies the cited integration bundled (since 2026-12-01)


def promote(
    store: Store, *, candidate_revision: str, scope: str, verdicts: Sequence[str], current_revision: str,
    root_scenarios: Sequence[ScenarioRef], decider: str, at: str | None = None,
) -> PromotionRecord:
    """Record a promotion in the findings log, or refuse it."""
    logged = {f["verdict_sha256"]: Verdict.model_validate(f["verdict"]) for _, f in official_heads(store).values()}
    missing = [v for v in verdicts if v not in logged]
    if missing or not verdicts:
        raise PromotionRefused(f"cite logged verdicts only, each study's official verdict (its first verdict, or the "
                               f"one a setup rerun put in its place); not found: {missing}")
    root = {scenario_key(s) for s in root_scenarios}
    passing = [logged[v] for v in verdicts if logged[v].kind == "integration" and logged[v].decision == "promote"
               and logged[v].product_revision == current_revision and set(logged[v].scenarios) == root]
    if not passing or passing[-1].evaluator_version is None:
        raise PromotionRefused("needs a promote integration verdict on the current product revision "
                               "over the original (root) scenarios")
    record = PromotionRecord(candidate_revision=candidate_revision, scope=scope, verdicts=tuple(verdicts),
                             product_revision=current_revision, evaluator_version=passing[-1].evaluator_version,
                             decider=decider, decided_at=at or now(), integrates=passing[-1].integrates)
    store.add_finding({"kind": FINDING, "promotion": record.model_dump(mode="json")})
    return record


def promotions(store: Store) -> list[PromotionRecord]:
    return [PromotionRecord.model_validate(f["promotion"]) for f in store.findings() if f.get("kind") == FINDING]
