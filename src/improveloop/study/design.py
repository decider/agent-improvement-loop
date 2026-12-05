"""Study design: the pre-registration, and the paired run requests it generates.

A design is hashed and written once with ``Store.put_design``; its hash is
also logged in the findings log. If the stored design later differs from the
registered hash, verdicts on the study are inconclusive.
"""

from __future__ import annotations

import re
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationInfo, model_validator

from ..boundary import Limits, ModelRoute, RunRequest
from ..levers import LeverManifest
from ..records import ScenarioRef, canonical_sha256
from ..store import IndexEntry, Store
from . import heldout
from .evidence import now, scenario_key

COST_PER_PAIR = "cost_per_pair"
REGISTERED = "design_registered"
ARMS = ("control", "treatment")
ALPHA = 0.05  # two-sided significance of the power check; a design's confidence may only be higher
POWER = 0.80  # chance of detecting min_effect; a design's power may only be higher
LEGACY = "legacy"  # validation context for designs stored before min_effect was required
# Fields added after designs were first stored: left out of the hash while at their default,
# so a design stored earlier keeps its registered hash.
_LATER_FIELDS: dict[str, Any] = {"power": POWER, "harm_margin": None, "integrates": [], "levers": [],
                                 "confirms": None, "retrospective": [], "reconfirms": None}


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class PrimaryMetric(_Strict):
    check: str = Field(description="Name of an outcome check.")
    denominator: Literal["known_pairs", "all_pairs"] = Field(
        default="known_pairs",
        description="known_pairs: pairs with both outcomes known. all_pairs: every pair except invalid setup, "
        "a censored or unknown outcome counted as not passing (zero-filled).",
    )


class Guardrail(_Strict):
    metric: str = Field(description=f"A check name, or '{COST_PER_PAIR}' for the run cost in USD.")
    higher_is_better: bool = Field(
        default=True, description=f"Direction of better. Defaults to false for '{COST_PER_PAIR}' (lower cost is better)."
    )
    max_regression: float = Field(ge=0, description="Largest allowed mean paired worsening.")

    @model_validator(mode="before")
    @classmethod
    def _cost_default(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("metric") == COST_PER_PAIR and "higher_is_better" not in data:
            return {**data, "higher_is_better": False}
        return data


def guardrail_problems(design: "StudyDesign") -> list[str]:
    """Guardrails that point the wrong way. Checked before a new study is registered."""
    return [f"guardrail {COST_PER_PAIR} must have higher_is_better: false (lower cost is better)"
            for g in design.guardrails if g.metric == COST_PER_PAIR and g.higher_is_better]


class StudyDesign(_Strict):
    study_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
    kind: Literal["ab", "aa", "integration", "pilot"] = "ab"
    hypothesis: str = Field(min_length=10)
    lever: str | None = Field(default=None, description="The one lever changed by an ab or pilot; None for an A/A "
                              "and for an integration, which names its levers in `levers`.")
    levers: tuple[str, ...] = Field(default=(), description="integration only: every lever the bundled deltas change.")
    delta: dict[str, Any] = Field(default_factory=dict, description="Config the treatment changes.")
    base_config: dict[str, Any] = Field(default_factory=dict)
    primary: PrimaryMetric
    disproved_if: str = Field(min_length=5, description="The result that would disprove the hypothesis.")
    min_effect: float = Field(default=0.0, ge=0, description="ab: the smallest gain worth finding (> 0); it sizes "
                              "the study, and an interval wholly below it rejects. integration: the gain expected across "
                              "the parent cohort from the bundled winners (>= 0; 0 sizes for no gain); it sizes only.")
    harm_margin: float | None = Field(default=None, gt=0, description="integration only, required: the largest loss "
                                      "in the primary metric across the parent cohort we accept.")
    integrates: tuple[str, ...] = Field(default=(), description="integration only, required: the promoted A/B "
                                        "studies whose deltas this bundles.")
    confirms: str | None = Field(default=None, description="integration only: the promoted integration study this "
                                 "one confirms on reserved held-out scenarios, borrowing its A/A (since 2026-12-03).")
    retrospective: tuple[str, ...] = Field(default=(), description="integration only: promotion records (sha256), "
                                           "oldest first, whose combined change this study measures head to head. "
                                           "Control reverts every changed key (base_config), treatment is the current "
                                           "product. Decided by the A/B rule; never cited by a promotion (since "
                                           "2026-12-05).")
    reconfirms: str | None = Field(default=None, description="aa only: the failed A/A this fresh A/A reconfirms after "
                                   "a recorded investigation; it passes only if its own interval and the pooled "
                                   "interval of both include zero (since 2026-12-05).")
    power: float = Field(default=POWER, ge=POWER, lt=1, description="Chance of detecting min_effect. Only stricter.")
    guardrails: tuple[Guardrail, ...]
    sample_floor: int = Field(ge=1)
    stop_rule: str = Field(min_length=5)
    scenarios: tuple[ScenarioRef, ...] = Field(min_length=1)
    seeds: tuple[int | None, ...] = (None,)
    replicates: int = Field(default=1, ge=1)
    parent_revision: str
    parent_scenarios: tuple[ScenarioRef, ...] = Field(min_length=1, description="The original (root) scenario set.")
    routes: tuple[ModelRoute, ...] = ()
    limits: Limits = Limits()
    confidence: float = Field(default=0.95, gt=0, lt=1)
    bootstrap_samples: int = Field(default=2000, ge=100)
    bootstrap_seed: int = 0

    @model_validator(mode="after")
    def _rules(self, info: ValidationInfo) -> "StudyDesign":
        legacy = bool(info.context and info.context.get(LEGACY))
        if self.kind == "aa":
            if self.delta or self.lever or self.levers:
                raise ValueError("an A/A design changes nothing: no lever and an empty delta")
        elif not self.delta:
            raise ValueError("an A/B or pilot design names one lever and a non-empty delta; an integration names "
                             "its levers and a non-empty delta")
        elif self.kind == "integration":
            # Integration designs stored before 2026-12-01 named one `lever`, like an A/B.
            if not (self.levers or (legacy and self.lever)) or (self.levers and self.lever):
                raise ValueError("an integration design names its levers in `levers` (one or more), not `lever`")
        elif not self.lever or self.levers:
            raise ValueError("an A/B or pilot design names one `lever`; only an integration may name several")
        if len(set(self.levers)) != len(self.levers):
            raise ValueError("levers must be unique")
        if self.kind != "integration" and (self.harm_margin is not None or self.integrates or self.retrospective):
            raise ValueError("harm_margin, integrates and retrospective belong to integration designs only")
        if self.reconfirms is not None and (self.kind != "aa" or self.reconfirms == self.study_id):
            raise ValueError("reconfirms belongs to A/A designs only and names another study: the failed A/A "
                             "this one reconfirms")
        if self.retrospective:
            if self.integrates or self.confirms is not None or self.harm_margin is not None:
                raise ValueError("a retrospective integration names promotions, not integrates, confirms or "
                                 "harm_margin; it is decided by the A/B rule")
            if self.min_effect <= 0:
                raise ValueError("a retrospective integration declares min_effect > 0, the smallest combined "
                                 "gain worth confirming; it sizes the study")
            if set(self.base_config) != set(self.delta):
                raise ValueError("a retrospective integration's base_config sets exactly the delta's keys: the "
                                 "control reverts every key the promotions changed")
            if len(set(self.retrospective)) != len(self.retrospective):
                raise ValueError("retrospective lists each promotion once")
        if self.kind == "ab" and not legacy and self.min_effect <= 0:
            raise ValueError("an A/B design declares min_effect > 0, the smallest gain worth finding; it sizes "
                             "the study (use kind: pilot for an underpowered first look)")
        if self.kind == "integration" and not legacy and not self.retrospective:
            if self.harm_margin is None:
                raise ValueError("an integration design declares harm_margin > 0, the largest loss across the "
                                 "parent cohort it accepts")
            if not self.integrates:
                raise ValueError("an integration design lists in `integrates` the promoted A/B studies it bundles")
        if self.confirms is not None and (self.kind != "integration" or self.confirms == self.study_id):
            raise ValueError("confirms belongs to integration designs only and names another study: the promoted "
                             "integration this design confirms on held-out scenarios")
        if len(set(self.integrates)) != len(self.integrates) or self.study_id in self.integrates:
            raise ValueError("integrates lists other studies, each once")
        if self.kind in ("ab", "integration") and not legacy and self.confidence < 1 - ALPHA - 1e-12:
            raise ValueError(f"confidence may only be stricter than {1 - ALPHA:g} for an A/B or integration design")
        if COST_PER_PAIR not in {g.metric for g in self.guardrails}:
            raise ValueError(f"guardrails must include {COST_PER_PAIR}")
        keys = [scenario_key(s) for s in self.scenarios]
        if len(set(keys)) != len(keys) or len(set(self.seeds)) != len(self.seeds):
            raise ValueError("scenarios and seeds must be unique")
        if self.kind == "integration" and set(keys) != {scenario_key(s) for s in self.parent_scenarios}:
            raise ValueError("an integration design runs exactly the original (root) scenarios")
        return self

    @property
    def lever_ids(self) -> tuple[str, ...]:
        """The levers the delta may change: ``levers`` for an integration, else ``lever`` (none for an A/A)."""
        return self.levers or ((self.lever,) if self.lever else ())

    @property
    def no_harm(self) -> bool:
        """Whether the no-harm rule decides this study: an integration with a harm margin. An integration
        registered before 2026-12-01 has none and keeps the A/B rule it was registered under."""
        return self.kind == "integration" and self.harm_margin is not None

    def sha256(self) -> str:
        data = self.model_dump(mode="json")
        for key, default in _LATER_FIELDS.items():
            if data.get(key) == default:
                data.pop(key)
        return canonical_sha256(data)

    def arm_config(self, arm: str) -> dict[str, Any]:
        return dict(self.base_config) if arm == "control" else {**self.base_config, **self.delta}

    def check_levers(self, manifest: LeverManifest) -> list[str]:
        """Problems with the delta against a levers file: unknown levers, keys outside every named lever,
        a named lever the delta does not use (integration), pinned models."""
        if not self.lever_ids:
            return []
        known = {lv.id: lv for lv in manifest.levers}
        problems = [f"unknown lever {lid}" for lid in self.lever_ids if lid not in known]
        named = [known[lid] for lid in self.lever_ids if lid in known]
        if problems and not named:
            return problems
        names = " or ".join(lv.id for lv in named)
        problems += [f"{k} is not a config key of {names}" for k in self.delta
                     if not any(k in lv.config_keys for lv in named)]
        if len(self.lever_ids) > 1:
            problems += [f"lever {lv.id} is named but no delta key sets it" for lv in named
                         if not any(k in lv.config_keys for k in self.delta)]
        problems += [f"{k} sets a pinned model" for k in self.delta if k.startswith("model.") and k[6:] in manifest.model_pins]
        return problems

    @property
    def index_kind(self) -> Literal["ab", "aa", "integration"]:
        """The kind written to the index, whose schema is frozen: a pilot is indexed as an A/B."""
        return "ab" if self.kind == "pilot" else self.kind

    def run_id(self, arm: str, scenario: ScenarioRef, seed: int | None, replicate: int) -> str:
        sid = re.sub(r"[^A-Za-z0-9_.-]", "_", scenario.id)
        return f"{self.study_id}--{arm}--{sid}.v{scenario.version}--s{seed}--r{replicate}"

    def planned(self) -> list[tuple[RunRequest, IndexEntry]]:
        """Paired requests: same scenario, seed and replicate; configs differ only by the delta."""
        out = []
        for scenario in self.scenarios:
            for seed in self.seeds:
                for rep in range(self.replicates):
                    for arm in ARMS:
                        rid = self.run_id(arm, scenario, seed, rep)
                        out.append((
                            RunRequest(run_id=rid, scenario=scenario, seed=seed, config=self.arm_config(arm),
                                       routes=self.routes, limits=self.limits),
                            IndexEntry(run_id=rid, study_id=self.study_id, arm=arm, scenario=scenario,
                                       seed=seed, replicate=rep, kind=self.index_kind),
                        ))
        return out


def register(store: Store, design: StudyDesign, *, at: str | None = None) -> str:
    """Write the design once and log its hash. Same design again is a no-op."""
    digest = design.sha256()
    store.put_design(design.study_id, {"sha256": digest, "design": design.model_dump(mode="json")})
    if not registered_hashes(store, design.study_id):
        store.add_finding({"kind": REGISTERED, "study_id": design.study_id, "design_sha256": digest, "at": at or now()})
    return digest


def registered_hashes(store: Store, study_id: str) -> list[str]:
    return [f["design_sha256"] for f in store.findings() if f.get("kind") == REGISTERED and f["study_id"] == study_id]


def plan(store: Store, design: StudyDesign, *, manifest: LeverManifest | None = None,
         by: str = "loop", at: str | None = None) -> list[RunRequest]:
    """Register the design, append its index entries, log held-out runs and return the requests.

    Planning the same design again adds nothing: index entries and held-out exposures are logged once."""
    if manifest is not None and (problems := design.check_levers(manifest)):
        raise ValueError(f"design does not fit the levers file: {problems}")
    register(store, design, at=at)
    known = {e.run_id for e in store.index(design.study_id)}
    pairs = design.planned()
    for _, entry in pairs:
        if entry.run_id not in known:
            store.add_index(entry)
    for scenario in design.scenarios:
        ids = tuple(r.run_id for r, _ in pairs if r.scenario == scenario)
        if heldout.runs_logged(store, scenario, ids):
            continue  # planned before: its exposure is logged once, never twice
        heldout.log_exposure(store, scenario, "run", run_ids=ids, by=by, reason=f"study {design.study_id}", at=at)
    return [r for r, _ in pairs]


def load_design(store: Store, study_id: str) -> tuple[StudyDesign, list[str]]:
    """The stored design and any integrity problems (edited or unregistered)."""
    stored = store.get_design(study_id)
    design = StudyDesign.model_validate(stored["design"], context={LEGACY: True})
    problems = []
    registered = registered_hashes(store, study_id)
    if not registered:
        problems.append("design_not_registered")
    if design.sha256() != stored.get("sha256") or any(h != design.sha256() for h in registered):
        problems.append("design_edited")
    return design, problems
