"""Promotion records: who adopted which candidate, on what evidence.

Promotion needs a cited integration verdict that decided ``promote`` on the
current product revision over exactly the original (root) scenarios. Only each
study's official verdict can be cited: its first logged verdict, or the one a recorded
setup rerun put in its place; a later recomputation cannot. Since
2026-12-01 that integration is a no-harm check of promoted A/Bs; the record names
the A/B studies it integrated.

A held-out confirmation (since 2026-12-03, ``study.confirmation``) is optional. ``promote`` may cite one
beside the integration verdict, and the record then names it (``heldout_confirmation``). Promotion
records are write-once, so a confirmation that comes later is appended as its own finding
(``confirm_promotion``, kind ``promotion_confirmed``) that names the promotion and the verdict.
"""

from __future__ import annotations

from collections.abc import Sequence

from pydantic import BaseModel, ConfigDict, Field

from ..records import ScenarioRef
from ..store import Store
from ..records import canonical_sha256
from .evidence import now, scenario_key
from .baseline import official_heads
from .verdict import Verdict, logged_verdicts

FINDING = "promotion"
CONFIRMED = "promotion_confirmed"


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
    heldout_confirmation: str | None = None  # sha256 of a cited held-out confirmation verdict (since 2026-12-03)

    def sha256(self) -> str:
        """The record's id for later findings. A field added later is left out while it is unset."""
        data = self.model_dump(mode="json")
        if data.get("heldout_confirmation") is None:
            data.pop("heldout_confirmation")
        return canonical_sha256(data)


def _confirmation_problems(conf: Verdict, integration: Verdict) -> list[str]:
    """Why a verdict cannot stand as the held-out confirmation of this integration verdict."""
    problems = []
    if conf.confirms != integration.study_id:
        problems.append(f"{conf.study_id} confirms {conf.confirms}, not the cited integration {integration.study_id}")
    if conf.decision != "promote":
        problems.append(f"{conf.study_id} decided {conf.decision}; only a passing confirmation can be recorded "
                        "(a failed one stays in the findings log)")
    if conf.evidence_class != "heldout":
        problems.append(f"{conf.study_id} is development evidence: a run was not the first exposure of its "
                        "held-out case")
    if conf.product_revision != integration.product_revision:
        problems.append(f"{conf.study_id} ran product revision {conf.product_revision}, not "
                        f"{integration.product_revision}")
    return problems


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
               and logged[v].confirms is None and not logged[v].retrospective
               and logged[v].product_revision == current_revision
               and set(logged[v].scenarios) == root]
    if not passing or passing[-1].evaluator_version is None:
        raise PromotionRefused("needs a promote integration verdict on the current product revision "
                               "over the original (root) scenarios")
    confirmations = [v for v in verdicts if logged[v].confirms is not None]
    if len(confirmations) > 1:
        raise PromotionRefused(f"cite at most one held-out confirmation; got {len(confirmations)}")
    for sha in confirmations:
        if problems := _confirmation_problems(logged[sha], passing[-1]):
            raise PromotionRefused("the cited held-out confirmation does not confirm this promotion: "
                                   + "; ".join(problems))
    record = PromotionRecord(candidate_revision=candidate_revision, scope=scope, verdicts=tuple(verdicts),
                             product_revision=current_revision, evaluator_version=passing[-1].evaluator_version,
                             decider=decider, decided_at=at or now(), integrates=passing[-1].integrates,
                             heldout_confirmation=confirmations[0] if confirmations else None)
    store.add_finding({"kind": FINDING, "promotion": record.model_dump(mode="json")})
    return record


def promotions(store: Store) -> list[PromotionRecord]:
    return [PromotionRecord.model_validate(f["promotion"]) for f in store.findings() if f.get("kind") == FINDING]


class PromotionConfirmation(BaseModel):
    """A held-out confirmation appended to an existing promotion (finding kind ``promotion_confirmed``)."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    promotion_sha256: str  # PromotionRecord.sha256() of the confirmed promotion
    verdict_sha256: str  # the held-out confirmation's official verdict
    integration: str  # the integration study the promotion cited and the confirmation confirms
    confirmation: str  # the confirmation study id
    decider: str
    decided_at: str


def confirm_promotion(store: Store, *, promotion_sha256: str, verdict_sha256: str, decider: str,
                      at: str | None = None) -> PromotionConfirmation:
    """Append a passing held-out confirmation to an existing promotion, or refuse.

    The verdict must be the official verdict of a held-out confirmation (``confirms``) of the integration
    the promotion cited, decided ``promote``, held-out evidence, on the same product revision. A promotion
    is confirmed once: refused if its record already cites a confirmation or one was appended before."""
    records = {p.sha256(): p for p in promotions(store)}
    record = records.get(promotion_sha256)
    if record is None:
        raise PromotionRefused(f"no promotion record {promotion_sha256} in the findings log")
    if record.heldout_confirmation is not None or any(c.promotion_sha256 == promotion_sha256
                                                      for c in confirmed_promotions(store)):
        raise PromotionRefused("this promotion already records a held-out confirmation")
    official = {f["verdict_sha256"]: Verdict.model_validate(f["verdict"]) for _, f in official_heads(store).values()}
    conf = official.get(verdict_sha256)
    if conf is None or conf.confirms is None:
        raise PromotionRefused(f"{verdict_sha256} is not the official verdict of a held-out confirmation")
    logged = logged_verdicts(store)
    cited = [logged[v] for v in record.verdicts if v in logged and logged[v].kind == "integration"
             and logged[v].decision == "promote" and logged[v].confirms is None and not logged[v].retrospective
             and logged[v].product_revision == record.product_revision]
    if not cited:
        raise PromotionRefused("the promotion cites no promote integration verdict to confirm")
    if problems := _confirmation_problems(conf, cited[-1]):
        raise PromotionRefused("the verdict does not confirm this promotion: " + "; ".join(problems))
    entry = PromotionConfirmation(promotion_sha256=promotion_sha256, verdict_sha256=verdict_sha256,
                                  integration=cited[-1].study_id, confirmation=conf.study_id, decider=decider,
                                  decided_at=at or now())
    store.add_finding({"kind": CONFIRMED, "confirmation": entry.model_dump(mode="json")})
    return entry


def confirmed_promotions(store: Store) -> list[PromotionConfirmation]:
    return [PromotionConfirmation.model_validate(f["confirmation"]) for f in store.findings()
            if f.get("kind") == CONFIRMED]
