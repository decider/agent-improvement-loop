"""Verdicts: paired control-treatment evidence turned into one of five decisions.

Tests run in a fixed order and the first that applies decides:
inconclusive, preliminary, no_effect, reject, promote. Every verdict, whatever
its decision, is appended to the findings log.
"""

from __future__ import annotations

import random
import statistics
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from ..records import OutcomeState, RunRecord, canonical_sha256
from ..store import Store
from . import heldout
from .design import ARMS, COST_PER_PAIR, StudyDesign, load_design
from .evidence import load_runs, now, numeric, one_revision, passed, pick_checks, run_cost, scenario_key

Decision = Literal["inconclusive", "preliminary", "no_effect", "reject", "promote"]
DECISIONS: tuple[Decision, ...] = ("inconclusive", "preliminary", "no_effect", "reject", "promote")
PAIR_STATES = ("recovered", "regressed", "unchanged", "unknown", "censored", "invalid", "pending")
FINDING = "verdict"
AA_BLOCK = "aa_interval_excludes_zero"
START_MISMATCH = "start_state_mismatch"  # a pair whose arms began from different recorded states
NO_AA = "no_aa_baseline"  # no logged A/A for this revision, evaluator version and primary check


class _Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class GuardrailResult(_Strict):
    metric: str
    mean_diff: float | None  # treatment minus control
    known_pairs: int
    unknown_pairs: int
    max_regression: float
    status: Literal["pass", "fail", "unknown"]


class Verdict(_Strict):
    study_id: str
    design_sha256: str
    kind: str
    decision: Decision
    reasons: tuple[str, ...]
    product_revision: str | None
    evaluator_version: str | None
    primary_check: str
    denominator: str
    counts: dict[str, int]
    n: int
    mean_diff: float | None
    ci_low: float | None
    ci_high: float | None
    confidence: float
    noise_band: float | None
    guardrails: tuple[GuardrailResult, ...]
    scenarios: tuple[str, ...]
    evidence_class: Literal["heldout", "development"]
    sample_floor: int
    decided_at: str

    def sha256(self) -> str:
        return canonical_sha256(self.model_dump(mode="json"))


def bootstrap_ci(diffs: Sequence[float], *, confidence: float, samples: int, seed: int) -> tuple[float, float] | None:
    """Percentile bootstrap interval of the mean, with a fixed seed."""
    if not diffs:
        return None
    rng, n = random.Random(seed), len(diffs)
    means = sorted(sum(rng.choices(diffs, k=n)) / n for _ in range(samples))
    tail = (1 - confidence) / 2
    return means[int(tail * (samples - 1))], means[int((1 - tail) * (samples - 1))]


def decide(
    *, kind: str, problems: Sequence[str], n: int, floor: int, mean: float | None,
    ci: tuple[float, float] | None, band: float, min_effect: float, guardrails: Sequence[tuple[str, str]],
) -> tuple[Decision, list[str]]:
    """The fixed order of tests. Returns the decision and its reasons."""
    reasons = list(problems)
    if mean is None or ci is None:
        reasons.append("no_pairs_in_denominator")
    if kind == "aa" and ci is not None and not ci[0] <= 0 <= ci[1]:
        reasons.append(AA_BLOCK)
    if kind != "aa":
        reasons += [f"guardrail_unknown:{m}" for m, s in guardrails if s == "unknown"]
    if reasons:
        return "inconclusive", reasons
    assert mean is not None and ci is not None
    if n < floor:
        return "preliminary", [f"{n} pairs below the floor of {floor}"]
    if kind == "aa" or ci[0] <= 0 <= ci[1] or abs(mean) <= band:
        return "no_effect", ["interval includes zero" if ci[0] <= 0 <= ci[1] else "inside the A/A noise band"]
    failed = [f"guardrail_failed:{m}" for m, s in guardrails if s == "fail"]
    if failed or mean < 0 or mean < min_effect:
        return "reject", failed + (["treatment worse"] if mean < 0 else []) + (
            ["below the minimum effect"] if 0 <= mean < min_effect else [])
    return "promote", ["beats control beyond the noise band; guardrails pass"]


def _pair_state(c: RunRecord | None, t: RunRecord | None, cp: bool | None, tp: bool | None) -> str:
    if c is None or t is None:
        return "pending"
    states = {c.outcome_state, t.outcome_state}
    if OutcomeState.invalid_setup in states:
        return "invalid"
    if OutcomeState.censored in states:
        return "censored"
    if OutcomeState.unknown in states or cp is None or tp is None:
        return "unknown"
    return "unchanged" if cp == tp else ("recovered" if tp else "regressed")


def _config_diff(control: dict[str, Any], treatment: dict[str, Any]) -> dict[str, Any]:
    missing = object()
    keys = set(control) | set(treatment)
    return {k: treatment.get(k, missing) for k in keys if control.get(k, missing) != treatment.get(k, missing)}


def _aa_findings(store: Store, design: StudyDesign, revision: str | None, version: str | None) -> list[dict[str, Any]]:
    mine = {scenario_key(s) for s in design.scenarios}
    return [f["verdict"] for f in store.findings()
            if f.get("kind") == FINDING and f["verdict"]["kind"] == "aa"
            and f["verdict"]["product_revision"] == revision and f["verdict"]["evaluator_version"] == version
            and f["verdict"]["primary_check"] == design.primary.check and mine & set(f["verdict"]["scenarios"])]


def verdict(store: Store, study_id: str, *, evaluator_version: str | None = None, at: str | None = None) -> Verdict:
    """Judge a study from its stored design, index, records and checks, and log the verdict.

    Raises ``StaleEvidence`` rather than pool runs from other product revisions
    or checks from other evaluator versions.
    """
    design, problems = load_design(store, study_id)
    entries = store.index(study_id)
    records = load_runs(store, [e.run_id for e in entries], purpose=f"verdict {study_id}")
    revision = one_revision(records.values(), expected=design.parent_revision)
    names = [design.primary.check] + [g.metric for g in design.guardrails if g.metric != COST_PER_PAIR]
    version, checks = pick_checks(store, records, names, evaluator_version)
    wrong_kind = {c.check for row in checks.values() for c in row.values()
                  if c.check == design.primary.check and c.kind != "outcome"}
    if wrong_kind:
        problems.append("primary_check_is_not_an_outcome")

    # Pair runs by (scenario, seed, replicate).
    planned = {(scenario_key(s), seed, rep) for s in design.scenarios for seed in design.seeds
               for rep in range(design.replicates)}
    slots: dict[tuple[str, int | None, int], dict[str, str]] = {key: {} for key in planned}
    for e in entries:
        key = (scenario_key(e.scenario), e.seed, e.replicate)
        if key not in slots or e.arm not in ARMS:
            problems.append("unplanned_run")
            continue
        if slots[key].setdefault(e.arm, e.run_id) != e.run_id:
            problems.append("duplicate_run_in_pair")
        record = records.get(e.run_id)
        if record and (scenario_key(record.scenario), record.seed) != key[:2]:
            problems.append("record_does_not_match_index")

    counts = dict.fromkeys(PAIR_STATES, 0)
    diffs: list[float] = []
    guard_diffs: dict[str, list[float]] = {g.metric: [] for g in design.guardrails}
    guard_unknown = dict.fromkeys(guard_diffs, 0)
    exposed = True
    for key in sorted(slots, key=repr):
        c_id, t_id = slots[key].get("control"), slots[key].get("treatment")
        c, t = records.get(c_id or ""), records.get(t_id or "")
        cc, tc = checks.get(c_id or "", {}), checks.get(t_id or "", {})
        cp, tp = passed(cc.get(design.primary.check)), passed(tc.get(design.primary.check))
        state = _pair_state(c, t, cp, tp)
        if c is not None and t is not None and c.start_state.sha256 != t.start_state.sha256:
            state = "invalid"  # unmatched starts: out of every denominator, and the verdict is inconclusive
            problems.append(START_MISMATCH)
        counts[state] += 1
        if c is None or t is None:
            continue
        if _config_diff(c.config, t.config) != design.delta:
            exposed = False
        if state in ("recovered", "regressed", "unchanged"):
            diffs.append(float(bool(tp)) - float(bool(cp)))
        elif design.primary.denominator == "all_pairs" and state != "invalid":
            diffs.append(float(bool(tp) and t.outcome_state is OutcomeState.known)
                         - float(bool(cp) and c.outcome_state is OutcomeState.known))
        if state == "invalid":
            continue
        for g in design.guardrails:
            cv, tv = ((run_cost(c), run_cost(t)) if g.metric == COST_PER_PAIR
                      else (numeric(cc.get(g.metric)), numeric(tc.get(g.metric))))
            if cv is None or tv is None:
                guard_unknown[g.metric] += 1
            else:
                guard_diffs[g.metric].append(tv - cv)
    if not exposed:
        problems.append("treatment_not_exposed")

    guardrails = []
    for g in design.guardrails:
        ds = guard_diffs[g.metric]
        mean_g = statistics.fmean(ds) if ds else None
        worse = None if mean_g is None else (-mean_g if g.higher_is_better else mean_g)
        status = "unknown" if worse is None else ("pass" if worse <= g.max_regression else "fail")
        guardrails.append(GuardrailResult(metric=g.metric, mean_diff=mean_g, known_pairs=len(ds),
                                          unknown_pairs=guard_unknown[g.metric], max_regression=g.max_regression,
                                          status=status))

    band: float | None = None
    if design.kind != "aa":
        aas = _aa_findings(store, design, revision, version)
        if not aas:
            problems.append(NO_AA)
        if any(AA_BLOCK in a["reasons"] for a in aas):
            problems.append("aa_blocks_scope")
        mine = {scenario_key(s) for s in design.scenarios}
        settled = [a for a in aas if a["decision"] == "no_effect" and mine <= set(a["scenarios"])]
        if settled:
            band = max(abs(settled[-1]["ci_low"]), abs(settled[-1]["ci_high"]))

    mean = statistics.fmean(diffs) if diffs else None
    ci = bootstrap_ci(diffs, confidence=design.confidence, samples=design.bootstrap_samples, seed=design.bootstrap_seed)
    decision, reasons = decide(kind=design.kind, problems=sorted(set(problems)), n=len(diffs),
                               floor=design.sample_floor, mean=mean, ci=ci, band=band or 0.0,
                               min_effect=design.min_effect, guardrails=[(g.metric, g.status) for g in guardrails])
    classes = {heldout.evidence_class(store, r.scenario, rid) for rid, r in records.items()}
    result = Verdict(
        study_id=study_id, design_sha256=design.sha256(), kind=design.kind, decision=decision,
        reasons=tuple(reasons), product_revision=revision, evaluator_version=version,
        primary_check=design.primary.check, denominator=design.primary.denominator, counts=counts,
        n=len(diffs), mean_diff=mean, ci_low=ci[0] if ci else None, ci_high=ci[1] if ci else None,
        confidence=design.confidence, noise_band=band, guardrails=tuple(guardrails),
        scenarios=tuple(scenario_key(s) for s in design.scenarios),
        evidence_class="heldout" if classes == {"heldout"} else "development",
        sample_floor=design.sample_floor, decided_at=at or now(),
    )
    store.add_finding({"kind": FINDING, "verdict_sha256": result.sha256(), "verdict": result.model_dump(mode="json")})
    return result


def logged_verdicts(store: Store) -> dict[str, Verdict]:
    return {f["verdict_sha256"]: Verdict.model_validate(f["verdict"]) for f in store.findings() if f.get("kind") == FINDING}
