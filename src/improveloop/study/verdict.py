"""Verdicts: paired control-treatment evidence turned into one of five decisions.

Tests run in a fixed order and the first that applies decides:
inconclusive, preliminary, no_effect, reject, promote. Every verdict, whatever
its decision, is appended to the findings log.

The first verdict logged for a study is its verdict, and it is logged only once no
pair is pending: every planned run has a record or a terminal queue state. Before
that a verdict is interim (``interim=True``, logged as ``verdict_interim``), never
official and never citable. Recomputing the official verdict later logs a recheck
and returns it; a different result is a mismatch, never a replacement. The one way to a new
official verdict is a recorded setup rerun (``study.reruns``): its superseded pairs leave the
evidence (counted as ``superseded``), its rerun pairs take their place, and once they all have
records the next verdict is logged as official, naming the rerun and the verdict it supersedes. Below the known pairs the power check needs (``power.required_pairs``,
from the backing A/A), the decision is preliminary whatever the declared floor.
A ``pilot`` is capped at preliminary.

The decision rule (``DECISION_RULE``, since 2026-12-01): the matching A/A is a calibration
gate, not a hurdle. An A/B or integration verdict needs one, and an A/A whose interval excludes
zero blocks its scope, but the A/A sets no band on the A/B mean (the paired interval already
carries the noise). Promote when the interval's lower bound is above zero, the mean is at least
``min_effect`` and every guardrail passes; reject when a guardrail fails or the whole interval
lies below ``min_effect``; otherwise no_effect.

An integration with a ``harm_margin`` is a no-harm check (``NO_HARM_RULE``, since 2026-12-01): the A/B
proved the gain on its targets, so the integration only rules out harm across the parent cohort. After
the same inconclusive and preliminary tests (it still needs a matching A/A and the power check): reject
when a guardrail fails or the whole interval lies below zero; promote when the interval's lower bound is
above ``-harm_margin``; otherwise no_effect (a loss larger than ``harm_margin`` cannot be ruled out).

A held-out confirmation (an integration with ``confirms``, since 2026-12-03, ``study.confirmation``) is
decided by the same no-harm rule, but its A/A gate and power spread come from the A/A behind the integration
it confirms, never from an A/A on its held-out scenarios. Its registration checks run again here.
"""

from __future__ import annotations

import random
import sqlite3
import statistics
from collections.abc import Collection
from pathlib import Path
from collections.abc import Sequence
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict

from ..records import OutcomeState, RunRecord, canonical_sha256
from ..store import Store
from . import heldout
from .reconfirm import POOLED_BLOCK, reconfirm_problems
from .baseline import AA_BLOCK, FINDING, INTERIM, RECHECK, find_baseline, grader_version_of, official_heads, registered_at
from .confirmation import borrowed_baseline, confirmation_problems
from .design import ARMS, COST_PER_PAIR, StudyDesign, load_design
from .evidence import load_runs, now, numeric, one_revision, passed, pick_checks, run_cost, scenario_key
from .integration import integration_problems
from .power import design_required_pairs, variance_of
from .reruns import PairKey, SetupRerun, pair_is_setup_fault, rerun_pairs, setup_reruns, superseded_keys

Decision = Literal["inconclusive", "preliminary", "no_effect", "reject", "promote"]
DECISIONS: tuple[Decision, ...] = ("inconclusive", "preliminary", "no_effect", "reject", "promote")
PAIR_STATES = ("recovered", "regressed", "unchanged", "unknown", "censored", "invalid", "pending")
SUPERSEDED = "superseded"  # pairs a setup rerun replaced: kept in the store, counted apart, out of the evidence
INELIGIBLE_RERUN = "setup_rerun_of_ineligible_pair"  # a setup_rerun finding names a pair that was not a setup fault
START_MISMATCH = "start_state_mismatch"  # a pair whose arms began from different recorded states
NO_AA = "no_aa_baseline"  # no A/A logged before registration for this revision, graders, check and scenarios
PILOT_CAP = "pilot: capped at preliminary"
DECIDING_KINDS = ("ab", "integration")  # kinds whose verdict needs an A/A and the power check
# The rule that turns evidence into a decision. A verdict logged under another rule (or none: before
# 2026-12-01 an A/A noise band also had to be cleared) is rechecked on its evidence only.
DECISION_RULE = "aa-gate-v2"
NO_HARM_RULE = "no-harm-v1"  # integrations with a harm_margin, since 2026-12-01
NO_HARM_LOSS = "could not rule out a loss larger than harm_margin"


def rule_of(design: StudyDesign) -> str:
    """The decision rule a design's verdict is decided and recorded under."""
    return NO_HARM_RULE if design.no_harm else DECISION_RULE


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
    noise_band: float | None  # retired with DECISION_RULE aa-gate-v2: always None; older verdicts keep theirs
    guardrails: tuple[GuardrailResult, ...]
    scenarios: tuple[str, ...]
    evidence_class: Literal["heldout", "development"]
    sample_floor: int
    decided_at: str
    # Added with the power check; None in verdicts logged before it.
    grader_version: str | None = None
    min_effect: float | None = None
    power: float | None = None
    pairs_required: int | None = None  # known pairs the power check needs (None: not computed or unreachable)
    power_baseline: str | None = None  # the A/A study whose variance was used
    discordant: int | None = None  # pairs in the denominator whose arms differ
    diff_sd: float | None = None  # sample standard deviation of the per-pair differences
    interim: bool = False  # computed while pairs were pending: never logged as the study's verdict
    decision_rule: str | None = None  # DECISION_RULE when logged; None: the earlier rule with the A/A band
    # Added with the no-harm integration rule (2026-12-01); None and () in other verdicts.
    harm_margin: float | None = None
    integrates: tuple[str, ...] = ()
    # Added with setup reruns (2026-12-02); None unless the study has a recorded setup rerun.
    setup_rerun: str | None = None  # the latest setup rerun whose pairs this evidence includes
    supersedes_sha256: str | None = None  # the official verdict that rerun reopened, which this one supersedes
    # Added with held-out confirmation (2026-12-03): the promoted integration this study confirms on held-out
    # scenarios, whose A/A (``power_baseline``) it borrowed. None in every other verdict.
    confirms: str | None = None
    # Added with retrospective integrations (2026-12-05): the promotion records whose combined change this
    # study measured head to head. () in every other verdict. Such a verdict never backs a promotion.
    retrospective: tuple[str, ...] = ()
    # Added with confirming A/As (2026-12-05): the failed A/A this one reconfirms, and the interval of both
    # A/As' pairs pooled. None in every other verdict.
    reconfirms: str | None = None
    pooled_n: int | None = None
    pooled_ci_low: float | None = None
    pooled_ci_high: float | None = None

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
    ci: tuple[float, float] | None, min_effect: float, guardrails: Sequence[tuple[str, str]],
    power_floor: int | None = None, power_problem: str | None = None, harm_margin: float | None = None,
) -> tuple[Decision, list[str]]:
    """The fixed order of tests. Returns the decision and its reasons.

    An ``integration`` with ``harm_margin`` is decided by the no-harm rule (``_no_harm``) after the
    same inconclusive and preliminary tests.

    ``power_floor`` (known pairs the power check needs) raises the floor; ``power_problem``
    (no min_effect) makes it preliminary. A ``pilot`` never goes past preliminary. The A/A
    behind an A/B gates it through ``problems`` (``no_aa_baseline``, ``aa_blocks_scope``);
    it sets no band on the mean.
    """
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
    if power_problem:
        return "preliminary", [power_problem]
    if power_floor is not None and n < power_floor:
        return "preliminary", [f"{n} known pairs below the {power_floor} the power check needs"]
    if kind == "integration" and harm_margin is not None:
        return _no_harm(ci=ci, harm_margin=harm_margin, guardrails=guardrails)
    decision, why = _rule(kind=kind, mean=mean, ci=ci, min_effect=min_effect, guardrails=guardrails)
    if kind == "pilot":
        return "preliminary", [f"{PILOT_CAP} (the rule alone gives {decision})", *why]
    return decision, why


def _rule(*, kind: str, mean: float, ci: tuple[float, float], min_effect: float,
          guardrails: Sequence[tuple[str, str]]) -> tuple[Decision, list[str]]:
    """no_effect if the interval includes zero; reject on a failed guardrail or an interval wholly
    below min_effect; promote if the lower bound is above zero and the mean reaches min_effect;
    otherwise no_effect (a gain smaller than the smallest one worth having)."""
    if kind == "aa" or ci[0] <= 0 <= ci[1]:
        return "no_effect", ["interval includes zero"]
    failed = [f"guardrail_failed:{m}" for m, s in guardrails if s == "fail"]
    worse, below = ci[1] < 0, 0 < ci[1] < min_effect
    if failed or worse or below:
        return "reject", failed + (["treatment worse"] if worse else []) + (
            ["the interval lies below the minimum effect"] if below else [])
    if mean < min_effect:
        return "no_effect", [f"the interval excludes zero but the mean {mean:+.3f} is below min_effect {min_effect:g}"]
    return "promote", ["the interval's lower bound is above zero and the mean reaches min_effect; guardrails pass"]


def _no_harm(*, ci: tuple[float, float], harm_margin: float,
             guardrails: Sequence[tuple[str, str]]) -> tuple[Decision, list[str]]:
    """reject if a guardrail fails or the whole interval lies below zero (the bundle hurts); promote if
    the interval's lower bound is above -harm_margin; otherwise no_effect."""
    failed = [f"guardrail_failed:{m}" for m, s in guardrails if s == "fail"]
    worse = ci[1] < 0
    if failed or worse:
        return "reject", failed + ([f"the bundle makes the primary metric worse: the whole interval lies below "
                                    f"zero (upper bound {ci[1]:+.3f})"] if worse else [])
    if ci[0] > -harm_margin:
        return "promote", [f"no loss larger than harm_margin {harm_margin:g}: the interval's lower bound "
                           f"{ci[0]:+.3f} is above {-harm_margin:+g}; guardrails pass"]
    return "no_effect", [f"{NO_HARM_LOSS} {harm_margin:g}: the interval's lower bound {ci[0]:+.3f} is at or below "
                         f"{-harm_margin:+g}"]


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


TERMINAL_JOB_STATES = ("finished", "cancelled", "unknown")


def terminal_runs(store: Store) -> set[str]:
    """Run ids whose queue job (``<root>/queue.sqlite3``, keyed by run id) reached a terminal state.
    Read-only; an absent queue gives an empty set."""
    path = Path(store.root) / "queue.sqlite3"
    if not path.is_file():
        return set()
    cx = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        marks = ",".join("?" * len(TERMINAL_JOB_STATES))
        rows = cx.execute(f"SELECT key FROM jobs WHERE state IN ({marks})", TERMINAL_JOB_STATES).fetchall()
    except sqlite3.Error:
        return set()
    finally:
        cx.close()
    return {r[0] for r in rows}


class _Evidence:
    """What a study's stored data says before any decision: pairs, guardrails, problems.

    A pair with a missing record is pending, unless every missing run's job is terminal
    (``terminal``): then its outcome is unknown, and it no longer holds the verdict back.

    The pairs are the planned ones, with every pair a setup rerun superseded replaced by its rerun
    pair (``study.reruns``). Superseded pairs are counted as ``superseded`` and nothing else; one
    that was not a setup fault makes the verdict inconclusive. ``setup_faults`` lists the current
    pairs a setup rerun may replace."""

    def __init__(self, store: Store, study_id: str, evaluator_version: str | None,
                 terminal: Collection[str] = ()) -> None:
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

        # Pair runs by (scenario, seed, replicate); setup reruns swap superseded pairs for their reruns.
        reruns = setup_reruns(store, study_id)
        gone = superseded_keys(reruns)
        planned = {(scenario_key(s), seed, rep) for s in design.scenarios for seed in design.seeds
                   for rep in range(design.replicates)} | set(rerun_pairs(reruns))
        slots: dict[PairKey, dict[str, str]] = {key: {} for key in planned - gone}
        old: dict[PairKey, dict[str, str]] = {key: {} for key in planned & gone}
        for e in entries:
            key = (scenario_key(e.scenario), e.seed, e.replicate)
            if key in old and e.arm in ARMS:
                old[key].setdefault(e.arm, e.run_id)
                continue
            if key not in slots or e.arm not in ARMS:
                problems.append("unplanned_run")
                continue
            if slots[key].setdefault(e.arm, e.run_id) != e.run_id:
                problems.append("duplicate_run_in_pair")
            record = records.get(e.run_id)
            if record and (scenario_key(record.scenario), record.seed) != key[:2]:
                problems.append("record_does_not_match_index")

        counts = {**dict.fromkeys(PAIR_STATES, 0), SUPERSEDED: len(old)}
        for key in sorted(old, key=repr):  # each superseded pair must have been a setup fault
            ids = old[key]
            if not pair_is_setup_fault(records.get(ids.get("control", "")), records.get(ids.get("treatment", "")),
                                       checks.get(ids.get("control", ""), {}).get(design.primary.check),
                                       checks.get(ids.get("treatment", ""), {}).get(design.primary.check)):
                problems.append(INELIGIBLE_RERUN)
        setup_faults: list[tuple[PairKey, str, str]] = []
        outcomes: list[tuple[float, float]] = []  # (control, treatment) per pair in the denominator
        guard_diffs: dict[str, list[float]] = {g.metric: [] for g in design.guardrails}
        guard_unknown = dict.fromkeys(guard_diffs, 0)
        exposed = True
        for key in sorted(slots, key=repr):
            c_id, t_id = slots[key].get("control"), slots[key].get("treatment")
            c, t = records.get(c_id or ""), records.get(t_id or "")
            cc, tc = checks.get(c_id or "", {}), checks.get(t_id or "", {})
            cp, tp = passed(cc.get(design.primary.check)), passed(tc.get(design.primary.check))
            state = _pair_state(c, t, cp, tp)
            if state == "pending" and c_id and t_id and all(
                    r is not None or rid in terminal for rid, r in ((c_id, c), (t_id, t))):
                state = "unknown"  # a run ended without a record (a crash, a cancel): its outcome is unknown
            if c is not None and t is not None and c.start_state.sha256 != t.start_state.sha256:
                state = "invalid"  # unmatched starts: out of every denominator, and the verdict is inconclusive
                problems.append(START_MISMATCH)
            counts[state] += 1
            if c is None or t is None:
                continue
            if c_id and t_id and pair_is_setup_fault(c, t, cc.get(design.primary.check), tc.get(design.primary.check)):
                setup_faults.append((key, c_id, t_id))
            if _config_diff(c.config, t.config) != design.delta:
                exposed = False
            if state in ("recovered", "regressed", "unchanged"):
                outcomes.append((float(bool(cp)), float(bool(tp))))
            elif design.primary.denominator == "all_pairs" and state != "invalid":
                outcomes.append((float(bool(cp) and c.outcome_state is OutcomeState.known),
                                 float(bool(tp) and t.outcome_state is OutcomeState.known)))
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

        self.design, self.problems, self.records = design, problems, records
        self.reruns: list[SetupRerun] = reruns
        self.setup_faults = setup_faults
        self.revision, self.version, self.counts, self.outcomes = revision, version, counts, outcomes
        self.guardrails = []
        for g in design.guardrails:
            ds = guard_diffs[g.metric]
            mean_g = statistics.fmean(ds) if ds else None
            worse = None if mean_g is None else (-mean_g if g.higher_is_better else mean_g)
            status = "unknown" if worse is None else ("pass" if worse <= g.max_regression else "fail")
            self.guardrails.append(GuardrailResult(metric=g.metric, mean_diff=mean_g, known_pairs=len(ds),
                                                   unknown_pairs=guard_unknown[g.metric],
                                                   max_regression=g.max_regression, status=status))


def rerun_candidates(store: Store, study_id: str, *, evaluator_version: str | None = None,
                     terminal: Collection[str] | None = None) -> tuple[list[tuple[PairKey, str, str]], int]:
    """The study's current pairs a setup rerun may replace, as (pair key, control run id, treatment run
    id), and its count of pending pairs. Eligibility is ``reruns.pair_is_setup_fault``; a pair already
    superseded is never listed, its rerun pair is (if it too was a setup fault)."""
    ev = _Evidence(store, study_id, evaluator_version, terminal_runs(store) if terminal is None else terminal)
    return list(ev.setup_faults), ev.counts["pending"]


def paired_outcomes(store: Store, study_id: str, *, evaluator_version: str | None = None) -> list[tuple[bool, bool]]:
    """(control passed, treatment passed) for each pair in the study's denominator, as a verdict pairs them.
    Reads stored data only; logs nothing (apart from held-out reads)."""
    return [(bool(c), bool(t)) for c, t in _Evidence(store, study_id, evaluator_version).outcomes]


def compute_verdict(store: Store, study_id: str, *, evaluator_version: str | None = None,
                    at: str | None = None, terminal: Collection[str] | None = None) -> Verdict:
    """Judge a study from its stored design, index, records and checks, without logging the verdict.
    ``terminal`` lists run ids whose jobs ended (default: read from the store's queue); with pairs
    still pending the result is interim.

    Raises ``StaleEvidence`` rather than pool runs from other product revisions
    or checks from other evaluator versions.
    """
    ev = _Evidence(store, study_id, evaluator_version, terminal_runs(store) if terminal is None else terminal)
    design, problems, revision, version = ev.design, ev.problems, ev.revision, ev.version
    diffs = [t - c for c, t in ev.outcomes]
    grader_version = grader_version_of(store, version)

    required: int | None = None
    power_problem: str | None = None
    baseline_id: str | None = None
    before = registered_at(store, study_id)
    if design.confirms is not None:
        # A held-out confirmation borrows the confirmed integration's A/A: gate and spread both come from it.
        borrowed = borrowed_baseline(store, design, revision=revision, grader_version=grader_version,
                                     evaluator_version=version, before=before)
        problems += borrowed.problems
        if borrowed.aa is None:
            problems.append(NO_AA)
        if borrowed.blocking:
            problems.append("aa_blocks_scope")
        if borrowed.aa is not None:
            baseline_id = borrowed.aa["study_id"]
            required = design_required_pairs(variance_of(borrowed.aa), design)
            if required is None:
                power_problem = "no min_effect declared; power cannot be checked"
        problems += confirmation_problems(store, design, revision=revision, grader_version=grader_version,
                                          evaluator_version=version, before=before)
    elif design.kind != "aa":
        found = find_baseline(store, revision=revision, check=design.primary.check,
                              scenarios=[scenario_key(s) for s in design.scenarios], evaluator_version=version,
                              grader_version=grader_version, before=before)
        if not found.covering and design.kind in DECIDING_KINDS:
            problems.append(NO_AA)
        if found.blocking:
            problems.append("aa_blocks_scope")  # the calibration gate: the harness is not trustworthy here
        aa = found.aa
        if aa is not None:
            baseline_id = aa["study_id"]
            required = design_required_pairs(variance_of(aa), design)
            if design.kind in DECIDING_KINDS and required is None:
                power_problem = "no min_effect declared; power cannot be checked"
    # The registration checks of an integration, again at verdict time: a bundle of unpromoted or
    # mismatched studies is never decided.
    problems += integration_problems(store, design, revision=revision, grader_version=grader_version,
                                     evaluator_version=version)

    pooled: tuple[int, tuple[float, float] | None] | None = None
    if design.reconfirms is not None:
        # A confirming A/A: the failed A/A must have been investigated, and both A/As pooled must pass too.
        problems += reconfirm_problems(store, design, revision=revision, before=before)
        earlier = [t - c for c, t in _Evidence(store, design.reconfirms, version).outcomes]
        both = earlier + diffs
        pooled = (len(both), bootstrap_ci(both, confidence=design.confidence, samples=design.bootstrap_samples,
                                          seed=design.bootstrap_seed))
        if pooled[1] is not None and not pooled[1][0] <= 0 <= pooled[1][1]:
            problems += [AA_BLOCK, POOLED_BLOCK]

    mean = statistics.fmean(diffs) if diffs else None
    ci = bootstrap_ci(diffs, confidence=design.confidence, samples=design.bootstrap_samples, seed=design.bootstrap_seed)
    decision, reasons = decide(kind=design.kind, problems=sorted(set(problems)), n=len(diffs),
                               floor=design.sample_floor, mean=mean, ci=ci,
                               min_effect=design.min_effect, guardrails=[(g.metric, g.status) for g in ev.guardrails],
                               power_floor=required if design.kind in DECIDING_KINDS else None,
                               power_problem=power_problem, harm_margin=design.harm_margin)
    classes = {heldout.evidence_class(store, r.scenario, rid) for rid, r in ev.records.items()}
    return Verdict(
        study_id=study_id, design_sha256=design.sha256(), kind=design.kind, decision=decision,
        reasons=tuple(reasons), product_revision=revision, evaluator_version=version,
        primary_check=design.primary.check, denominator=design.primary.denominator, counts=ev.counts,
        n=len(diffs), mean_diff=mean, ci_low=ci[0] if ci else None, ci_high=ci[1] if ci else None,
        confidence=design.confidence, noise_band=None, guardrails=tuple(ev.guardrails),
        scenarios=tuple(scenario_key(s) for s in design.scenarios),
        evidence_class="heldout" if classes == {"heldout"} else "development",
        sample_floor=design.sample_floor, decided_at=at or now(),
        grader_version=grader_version, min_effect=design.min_effect, power=design.power,
        pairs_required=required, power_baseline=baseline_id, discordant=sum(1 for d in diffs if d),
        diff_sd=statistics.stdev(diffs) if len(diffs) > 1 else (0.0 if diffs else None),
        interim=ev.counts["pending"] > 0, decision_rule=rule_of(design),
        harm_margin=design.harm_margin, integrates=design.integrates,
        setup_rerun=ev.reruns[-1].id if ev.reruns else None,
        supersedes_sha256=ev.reruns[-1].reopens_sha256 if ev.reruns else None,
        confirms=design.confirms, retrospective=design.retrospective,
        reconfirms=design.reconfirms, pooled_n=pooled[0] if pooled else None,
        pooled_ci_low=pooled[1][0] if pooled and pooled[1] else None,
        pooled_ci_high=pooled[1][1] if pooled and pooled[1] else None,
    )


IGNORED_IN_RECHECK = ("decided_at",)
# Fields the decision rule sets. A verdict logged under another rule is rechecked without them:
# its evidence must still match, and its decision stands.
RULE_FIELDS = ("decision", "reasons", "noise_band", "pairs_required", "decision_rule")


def rule_changed(official: dict[str, Any], recomputed: Verdict) -> bool:
    """Whether the logged verdict was decided under another rule than the current one."""
    return official.get("decision_rule") != recomputed.decision_rule


def mismatches(official: dict[str, Any], recomputed: Verdict) -> dict[str, dict[str, Any]]:
    """Fields where a recomputed verdict differs from the logged one. Only fields the logged
    verdict has are compared, so a verdict logged by an older version is not flagged for
    fields it never had; under a changed decision rule only the evidence is compared."""
    fresh = recomputed.model_dump(mode="json")
    counts = fresh.get("counts") or {}
    if isinstance(official.get("counts"), dict) and not counts.get(SUPERSEDED):
        # a count key added later (superseded) is not a mismatch while it is zero
        fresh["counts"] = {k: n for k, n in counts.items() if k in official["counts"] or k != SUPERSEDED}
    skip = set(IGNORED_IN_RECHECK) | (set(RULE_FIELDS) if rule_changed(official, recomputed) else set())
    return {k: {"official": v, "recomputed": fresh.get(k)} for k, v in official.items()
            if k not in skip and fresh.get(k) != v}


class Recheck(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    study_id: str
    official_sha256: str
    matches: bool
    mismatch: dict[str, dict[str, Any]]
    recomputed: dict[str, Any]
    at: str
    rule_changed: bool = False  # logged under an earlier decision rule: evidence compared, decision stands


def open_rerun(store: Store, study_id: str) -> SetupRerun | None:
    """The study's latest setup rerun, if it reopened the current official verdict and no official
    verdict has yet taken its pairs in: its runs are still to come, or still to be judged."""
    reruns = setup_reruns(store, study_id)
    head = official_heads(store).get(study_id)
    if not reruns or head is None:
        return None
    latest = reruns[-1]
    if head[1]["verdict"].get("setup_rerun") == latest.id or latest.reopens_sha256 != head[1]["verdict_sha256"]:
        return None
    return latest


def verdict(store: Store, study_id: str, *, evaluator_version: str | None = None, at: str | None = None,
            terminal: Collection[str] | None = None) -> Verdict:
    """The study's verdict. The first call with no pending pair logs it as official; later calls
    recompute, log a recheck (``verdict_recheck``, with any mismatch) and return the official
    verdict unchanged. While pairs are pending the result is interim: logged as
    ``verdict_interim`` only, never official and never citable for promotion.

    After a recorded setup rerun that reopened the official verdict (``open_rerun``), the result is
    interim until every rerun pair has a record or an ended job; then it is logged as the new official
    verdict, naming the rerun (``setup_rerun``) and the verdict it supersedes (``supersedes_sha256``).
    The earlier official verdict stays in the log. Rechecks compare with the latest official verdict.

    Raises ``StaleEvidence`` rather than pool runs from other product revisions
    or checks from other evaluator versions.
    """
    fresh = compute_verdict(store, study_id, evaluator_version=evaluator_version, at=at, terminal=terminal)
    first = official_heads(store).get(study_id)
    reopened = open_rerun(store, study_id) if first is not None else None
    if first is None or reopened is not None:
        if fresh.interim:
            store.add_finding({"kind": INTERIM, "verdict_sha256": fresh.sha256(),
                               "verdict": fresh.model_dump(mode="json")})
            return fresh
        store.add_finding({"kind": FINDING, "verdict_sha256": fresh.sha256(), "verdict": fresh.model_dump(mode="json")})
        return fresh
    _, finding = first
    diff = mismatches(finding["verdict"], fresh)
    check = Recheck(study_id=study_id, official_sha256=finding["verdict_sha256"], matches=not diff, mismatch=diff,
                    recomputed=fresh.model_dump(mode="json"), at=at or now(),
                    rule_changed=rule_changed(finding["verdict"], fresh))
    store.add_finding({"kind": RECHECK, **check.model_dump(mode="json")})
    return Verdict.model_validate(finding["verdict"])


def rechecks(store: Store, study_id: str) -> list[Recheck]:
    return [Recheck.model_validate({k: v for k, v in f.items() if k != "kind"})
            for f in store.findings() if f.get("kind") == RECHECK and f.get("study_id") == study_id]


def official_verdicts(store: Store) -> dict[str, Verdict]:
    """Each study's verdict: its first logged one, or the latest in its setup-rerun chain."""
    return {sid: Verdict.model_validate(f["verdict"]) for sid, (_, f) in official_heads(store).items()}


def logged_verdicts(store: Store) -> dict[str, Verdict]:
    """Every logged verdict by its sha256, including later ones an older version logged for the same
    study. Use ``official_verdicts`` for each study's verdict."""
    return {f["verdict_sha256"]: Verdict.model_validate(f["verdict"]) for f in store.findings() if f.get("kind") == FINDING}
