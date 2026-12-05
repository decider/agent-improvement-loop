"""Held-out confirmation of a promoted integration (2026-12-03): it runs the frozen candidate once on
unexposed held-out scenarios and borrows the integration's A/A, since an A/A there would spend them."""

import pytest
from pydantic import ValidationError

from improveloop import ScenarioRef, StopReason
from improveloop.loop import Project, run_study as loop_run_study
from improveloop.records import canonical_sha256
from improveloop.store import Store
from improveloop.study import (
    PromotionRefused, StudyDesign, check_power, confirm_promotion, confirmation_problems, confirmed_promotions,
    evidence_class, exposures, log_exposure, plan, promote, promotions, verdict,
)
from improveloop.study.power import design_required_pairs, required_integration_pairs, variance, variance_of
from improveloop.study.verdict import NO_HARM_RULE
from test_loop import design as toy_design
from test_study_support import S1, S2, aa_first, design, run_study, treatment_wins
from toy_project import SCENARIOS, ToyDesk, project

H1, H2 = (ScenarioRef(id=f"h{i}", version=1, split="heldout") for i in (1, 2))
ROOT = (S1, S2)


def treatment_loses(req, arm):
    return ("fail" if arm == "treatment" else "pass"), 0.01, StopReason.completed


def aa_fails(req, arm):  # an A/A whose arms differ: the harness is not trustworthy on its scenarios
    return ("pass" if arm == "treatment" else "fail"), 0.01, StopReason.completed


def promoted_integration(store):
    """A/A aa-int1, the promoted A/B st1, then the promoted no-harm integration int1 that bundles it."""
    d = design(study_id="int1", kind="integration")
    aa_first(store, d)
    run_study(store, design(), treatment_wins)
    assert verdict(store, "st1").decision == "promote"
    run_study(store, d, treatment_wins)
    v = verdict(store, "int1")
    assert v.decision == "promote" and v.power_baseline == "aa-int1"
    return v


def confirmation(**over):
    base = dict(study_id="conf1", kind="integration", confirms="int1", scenarios=(H1, H2), parent_scenarios=(H1, H2))
    base.update(over)
    return design(**base)


def problems(store, d, revision="rev1", grader_version=None, evaluator_version="e1"):
    return confirmation_problems(store, d, revision=revision, grader_version=grader_version,
                                 evaluator_version=evaluator_version)


# --- the design field -----------------------------------------------------------------------------------------

def test_confirms_belongs_to_integrations_and_names_another_study():
    with pytest.raises(ValidationError, match="confirms belongs to integration designs only"):
        design(confirms="int1")
    with pytest.raises(ValidationError, match="names another study"):
        confirmation(confirms="conf1")
    assert confirmation().sha256() != confirmation(confirms="int2").sha256()


def test_a_design_without_confirms_hashes_as_before():
    d = design(study_id="int1", kind="integration")
    data = d.model_dump(mode="json")
    assert data.pop("confirms") is None
    data.pop("retrospective"), data.pop("reconfirms")  # added later still, also left out at their defaults
    data.pop("power")  # at its default, left out as before
    assert d.sha256() == canonical_sha256(data)


# --- refusals --------------------------------------------------------------------------------------------------

def test_a_valid_confirmation_has_no_problems(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    assert problems(store, confirmation()) == []


def test_a_confirmation_runs_held_out_scenarios_only(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    [problem] = problems(store, confirmation(scenarios=(H1, S1), parent_scenarios=(H1, S1)))
    assert problem == "a held-out confirmation runs held-out scenarios only; s1@v1 are not split heldout"


def test_an_exposed_held_out_scenario_is_refused(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    log_exposure(store, H2, "read", by="analyst", reason="looked at the case")
    [problem] = problems(store, confirmation())
    assert problem.startswith("held-out scenarios h2@v1 were already exposed")
    run_study(store, design(study_id="other", scenarios=(H1,), sample_floor=1), treatment_wins)  # another study ran h1
    [problem] = problems(store, confirmation())
    assert "h1@v1, h2@v1 were already exposed" in problem


def test_the_frozen_candidate_must_match_the_integration(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    for change, name in [({"delta": {"agent.temperature": 0.3}}, "delta"),
                         ({"base_config": {"agent.temperature": 0.5}}, "base_config"),
                         ({"integrates": ("st2",)}, "integrates"),
                         ({"levers": ("other.lever",)}, "levers"),
                         ({"primary": {"check": "other"}}, "primary check")]:
        [problem] = problems(store, confirmation(**change))
        assert problem == f"confirms int1: the frozen candidate must match its registered design, but {name} differ"
    assert problems(store, confirmation(harm_margin=0.05, min_effect=0.1)) == []  # its own margin and sizing


def test_only_a_promoted_integration_can_be_confirmed(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    [missing, *_] = problems(store, confirmation(confirms="ghost"))
    assert missing == "confirms ghost: no official verdict is logged for it; only a promoted integration can be confirmed"
    ab = problems(store, confirmation(confirms="st1"))
    assert "confirms st1: its official verdict is promote (ab), not a promoted integration" in ab
    rejected = Store(tmp_path / "harm")
    d = design(study_id="int1", kind="integration")
    aa_first(rejected, d)
    run_study(rejected, design(), treatment_wins)
    verdict(rejected, "st1")
    run_study(rejected, d, treatment_loses)
    assert verdict(rejected, "int1").decision == "reject"
    assert "confirms int1: its official verdict is reject (integration), not a promoted integration" in problems(
        rejected, confirmation())


def test_a_confirmation_cannot_confirm_a_confirmation(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    run_study(store, confirmation(), treatment_wins)
    assert verdict(store, "conf1").decision == "promote"
    again = confirmation(study_id="conf2", confirms="conf1", scenarios=(ScenarioRef(id="h3", version=1, split="heldout"),),
                         parent_scenarios=(ScenarioRef(id="h3", version=1, split="heldout"),))
    assert "confirms conf1: its official verdict is a held-out confirmation, not a promoted integration" in problems(
        store, again)


def test_revision_and_graders_must_match(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    assert ("confirms int1: its verdict is on product revision rev1, not rev2; a confirmation runs the revision "
            "that was integrated") in problems(store, confirmation(), revision="rev2")
    graders = problems(store, confirmation(), grader_version="g9", evaluator_version="e9")
    assert graders == ["confirms int1: its verdict was graded by grader version unknown, not g9"]


def test_the_verdict_rechecks_a_hand_planned_confirmation(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    log_exposure(store, H1, "read", by="analyst", reason="peeked")
    run_study(store, confirmation(), treatment_wins)  # planned by hand, past run_study's checks
    v = verdict(store, "conf1")
    assert v.decision == "inconclusive" and v.evidence_class == "development"
    assert any(r.startswith("held-out scenarios h1@v1 were already exposed") for r in v.reasons)


# --- borrowed calibration --------------------------------------------------------------------------------------

def test_the_confirmation_borrows_the_integration_aa_and_is_heldout_evidence(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    d = confirmation()
    check = check_power(store, d, grader_version=None, evaluator_version="e1")
    assert check.problems == () and check.baseline == "aa-int1" and check.confirms == "int1"
    assert "borrowed from int1" in check.text()
    run_study(store, d, treatment_wins)
    v = verdict(store, "conf1")
    aa = verdict(store, "aa-int1")
    assert v.decision == "promote" and v.decision_rule == NO_HARM_RULE and v.reasons[0].startswith("no loss larger")
    assert (v.confirms, v.power_baseline, v.evidence_class) == ("int1", "aa-int1", "heldout")
    assert v.pairs_required == design_required_pairs(variance_of(aa.model_dump(mode="json")), d)


def test_power_is_sized_from_the_borrowed_aa(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    tight = confirmation(harm_margin=0.02, min_effect=0.0)
    check = check_power(store, tight, grader_version=None, evaluator_version="e1")
    need = required_integration_pairs(variance(pairs=6, discordant=0), 0.02, 0.0)
    assert check.required_pairs == need and check.baseline == "aa-int1"
    [problem] = check.problems
    assert problem.startswith("underpowered: ruling out a loss larger than harm_margin 0.02") and f"needs {need}" in problem
    run_study(store, tight, treatment_wins)  # planned by hand anyway: the verdict is preliminary
    v = verdict(store, "conf1")
    assert v.decision == "preliminary" and v.pairs_required == need


def test_a_blocking_or_missing_borrowed_aa_makes_the_confirmation_inconclusive(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    bad = design(study_id="aa-bad", kind="aa", scenarios=(S1,), parent_scenarios=(S1,))
    run_study(store, bad, aa_fails)
    assert "aa_interval_excludes_zero" in verdict(store, "aa-bad").reasons
    check = check_power(store, confirmation(), grader_version=None, evaluator_version="e1")
    assert any(p.startswith("borrowed calibration blocked: A/A aa-bad") for p in check.problems)
    run_study(store, confirmation(), treatment_wins)
    v = verdict(store, "conf1")
    assert v.decision == "inconclusive" and "aa_blocks_scope" in v.reasons

    missing = Store(tmp_path / "missing")
    promoted_integration(missing)
    head = verdict(missing, "int1")
    fake = head.model_copy(update={"study_id": "int2", "power_baseline": None})
    stored = missing.get_design("int1")
    missing.put_design("int2", {**stored, "design": {**stored["design"], "study_id": "int2"}})
    missing.add_finding({"kind": "verdict", "verdict_sha256": fake.sha256(), "verdict": fake.model_dump(mode="json")})
    d = confirmation(confirms="int2")
    assert check_power(missing, d, grader_version=None, evaluator_version="e1").problems[0].startswith(
        "no A/A to borrow")
    run_study(missing, d, treatment_wins)
    v = verdict(missing, "conf1")
    assert v.decision == "inconclusive" and "no_aa_baseline" in v.reasons
    assert "confirms int2: its verdict names no backing A/A (power_baseline) to borrow" in v.reasons


def test_decision_order_inconclusive_before_the_no_harm_rule(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    run_study(store, confirmation(), treatment_loses)
    assert verdict(store, "conf1").decision == "reject"  # the no-harm rule decides a clean confirmation
    other = Store(tmp_path / "exposed")
    promoted_integration(other)
    log_exposure(other, H1, "read")
    run_study(other, confirmation(), treatment_loses)
    v = verdict(other, "conf1")
    assert v.decision == "inconclusive"  # a refusal comes first, whatever the evidence says


def test_planning_twice_logs_one_exposure_per_scenario(tmp_path):
    store = Store(tmp_path)
    promoted_integration(store)
    d = confirmation()
    plan(store, d)
    plan(store, d)
    for h in (H1, H2):
        [row] = exposures(store, h)
        assert row["action"] == "run" and len(row["run_ids"]) == 6
    assert problems(store, d) == []  # its own planned runs do not count as an earlier exposure
    assert problems(store, confirmation(study_id="conf2")) != []  # another confirmation on them does
    run = next(iter(e.run_id for e in store.index("conf1")))
    assert evidence_class(store, H1 if "h1" in run else H2, run) == "heldout"


# --- run_study on the toy product ------------------------------------------------------------------------------

HELD = [ScenarioRef(id=f"held-{i}", version=1, split="heldout", tags=("refund",) if i < 2 else ()) for i in range(4)]


class HeldOutDesk(ToyDesk):
    def scenarios(self):
        return [*SCENARIOS, *HELD]


def held_project():
    base = project()
    return Project(product=HeldOutDesk(), graders=base.graders, source_dir=base.source_dir, roles=base.roles)


def toy_integration(study_id="int-1", **over):
    raw = {**toy_design(study_id).model_dump(mode="json"), "kind": "integration", "lever": None,
           "levers": ["instructions.triage"], "harm_margin": 0.1, "integrates": ["fix-1"]}
    raw.update(over)
    return StudyDesign.model_validate(raw)


def toy_confirmation(study_id="conf-1", scenarios=HELD, **over):
    refs = [s.model_dump(mode="json") for s in scenarios]
    return toy_integration(study_id, confirms="int-1", scenarios=refs, parent_scenarios=refs, **over)


def integrated(root):
    p = held_project()
    assert loop_run_study(p, toy_design("aa-1", kind="aa"), root=root).verdict.decision == "no_effect"
    assert loop_run_study(p, toy_design("fix-1"), root=root).verdict.decision == "promote"
    r = loop_run_study(p, toy_integration(), root=root)
    assert r.verdict.decision == "promote", r.text()
    return p, r.verdict


def test_run_study_refuses_a_bad_confirmation_before_any_run(tmp_path):
    p, _ = integrated(tmp_path)
    store = Store(tmp_path)
    before = len(store.findings())
    mixed = [*HELD[:2], SCENARIOS[0]]
    r = loop_run_study(p, toy_confirmation(scenarios=mixed), root=tmp_path)
    assert r.ran == 0 and len(store.findings()) == before
    assert "a held-out confirmation runs held-out scenarios only; case-0@v1 are not split heldout" in r.problems
    r = loop_run_study(p, toy_confirmation(delta={"prompt.variant": "placebo"}), root=tmp_path)
    assert r.ran == 0 and any("but delta differ" in x for x in r.problems)


def test_run_study_runs_a_confirmation_once_and_promotion_can_cite_it(tmp_path):
    p, integration_verdict = integrated(tmp_path)
    r = loop_run_study(p, toy_confirmation(), root=tmp_path)
    assert r.problems == [], r.problems
    v = r.verdict
    assert v.decision == "promote" and v.evidence_class == "heldout" and v.confirms == "int-1"
    assert v.power_baseline == "aa-1" == r.power.baseline and r.power.confirms == "int-1"
    assert v.pairs_required == required_integration_pairs(variance(pairs=30, discordant=0), 0.1, 0.3)
    store = Store(tmp_path)
    assert all([row["action"] for row in exposures(store, h)].count("run") == 1 for h in HELD)
    again = loop_run_study(p, toy_confirmation(), root=tmp_path)  # rerun: nothing new runs or is logged as a run
    assert again.problems == [] and again.ran == 0 and again.verdict == v
    assert all([row["action"] for row in exposures(store, h)].count("run") == 1 for h in HELD)
    # A second confirmation on the same held-out cases is refused: they are spent.
    r2 = loop_run_study(p, toy_confirmation("conf-2"), root=tmp_path)
    assert r2.ran == 0 and any("were already exposed" in x for x in r2.problems)

    rec = promote(store, candidate_revision="cand", scope="refunds", verdicts=[integration_verdict.sha256(), v.sha256()],
                  current_revision="toy-rev-1", root_scenarios=SCENARIOS, decider="lead")
    assert rec.heldout_confirmation == v.sha256() and promotions(store) == [rec]
    with pytest.raises(PromotionRefused, match="already records a held-out confirmation"):
        confirm_promotion(store, promotion_sha256=rec.sha256(), verdict_sha256=v.sha256(), decider="lead")


# --- promotion ----------------------------------------------------------------------------------------------------

def confirmed(store, outcome=treatment_wins):
    integ = promoted_integration(store)
    run_study(store, confirmation(), outcome)
    return integ, verdict(store, "conf1")


def test_promotion_may_cite_a_passing_confirmation_of_its_integration(tmp_path):
    store = Store(tmp_path)
    integ, conf = confirmed(store)
    rec = promote(store, candidate_revision="c", scope="s", verdicts=[integ.sha256(), conf.sha256()],
                  current_revision="rev1", root_scenarios=ROOT, decider="lead")
    assert rec.heldout_confirmation == conf.sha256() and rec.integrates == ("st1",)
    plain = promote(store, candidate_revision="c", scope="s", verdicts=[integ.sha256()], current_revision="rev1",
                    root_scenarios=ROOT, decider="lead")  # still optional
    assert plain.heldout_confirmation is None


def test_a_confirmation_is_not_the_integration_and_a_failed_one_cannot_be_cited(tmp_path):
    store = Store(tmp_path)
    integ, conf = confirmed(store)
    with pytest.raises(PromotionRefused, match="needs a promote integration verdict"):
        promote(store, candidate_revision="c", scope="s", verdicts=[conf.sha256()], current_revision="rev1",
                root_scenarios=(H1, H2), decider="lead")
    failed = Store(tmp_path / "failed")
    integ2, bad = confirmed(failed, outcome=treatment_loses)
    assert bad.decision == "reject"
    with pytest.raises(PromotionRefused, match="decided reject"):
        promote(failed, candidate_revision="c", scope="s", verdicts=[integ2.sha256(), bad.sha256()],
                current_revision="rev1", root_scenarios=ROOT, decider="lead")


def test_a_later_confirmation_is_appended_to_the_promotion(tmp_path):
    store = Store(tmp_path)
    integ = promoted_integration(store)
    rec = promote(store, candidate_revision="c", scope="s", verdicts=[integ.sha256()], current_revision="rev1",
                  root_scenarios=ROOT, decider="lead")
    run_study(store, confirmation(), treatment_wins)
    conf = verdict(store, "conf1")
    with pytest.raises(PromotionRefused, match="not the official verdict of a held-out confirmation"):
        confirm_promotion(store, promotion_sha256=rec.sha256(), verdict_sha256=integ.sha256(), decider="lead")
    with pytest.raises(PromotionRefused, match="no promotion record"):
        confirm_promotion(store, promotion_sha256="0" * 64, verdict_sha256=conf.sha256(), decider="lead")
    entry = confirm_promotion(store, promotion_sha256=rec.sha256(), verdict_sha256=conf.sha256(), decider="lead",
                              at="2026-12-03T00:00:00+00:00")
    assert (entry.integration, entry.confirmation) == ("int1", "conf1")
    assert confirmed_promotions(store) == [entry] and promotions(store) == [rec]  # the record itself is unchanged
    with pytest.raises(PromotionRefused, match="already records"):
        confirm_promotion(store, promotion_sha256=rec.sha256(), verdict_sha256=conf.sha256(), decider="lead")
