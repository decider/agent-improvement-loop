import pytest

from improveloop.store import Store
from improveloop.study import (
    PromotionRefused, evidence_class, exposures, is_exposed, log_exposure, promote, promotions, summarize_runs,
    verdict,
)
from improveloop import StopReason
from test_study_support import HELD, S1, S2, aa_first, design, make_record, no_difference, run_study, treatment_wins

ROOT = (S1, S2)


def treatment_loses(req, arm):
    return ("fail" if arm == "treatment" else "pass"), 0.01, StopReason.completed


def integration(store, revision="rev1", outcome=treatment_wins, **over):
    """A/A, then the A/B st1 (promoted), then the no-harm integration int1 that bundles it."""
    d = design(study_id="int1", kind="integration", parent_revision=revision, **over)
    aa_first(store, d, revision=revision)
    ab = design(parent_revision=revision)
    run_study(store, ab, treatment_wins, revision=revision)
    assert verdict(store, "st1").decision == "promote"
    run_study(store, d, outcome, revision=revision)
    return verdict(store, "int1")


def test_promotion_records_the_decision(tmp_path):
    store = Store(tmp_path)
    v = integration(store)
    rec = promote(store, candidate_revision="cand9", scope="seat changes", verdicts=[v.sha256()],
                  current_revision="rev1", root_scenarios=ROOT, decider="lead", at="2026-01-02T00:00:00+00:00")
    assert (rec.product_revision, rec.evaluator_version, rec.decider) == ("rev1", "e1", "lead")
    assert rec.integrates == ("st1",) and v.decision_rule == "no-harm-v1"
    assert promotions(store) == [rec]


def test_promotion_needs_a_passing_integration_verdict(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    run_study(store, design(), treatment_wins)
    ab = verdict(store, "st1")
    assert ab.decision == "promote"
    with pytest.raises(PromotionRefused, match="integration"):
        promote(store, candidate_revision="c", scope="s", verdicts=[ab.sha256()], current_revision="rev1",
                root_scenarios=ROOT, decider="lead")
    harmful = integration(Store(tmp_path / "harm"), outcome=treatment_loses)
    assert harmful.decision == "reject"
    with pytest.raises(PromotionRefused, match="integration"):
        promote(Store(tmp_path / "harm"), candidate_revision="c", scope="s", verdicts=[harmful.sha256()],
                current_revision="rev1", root_scenarios=ROOT, decider="lead")


def test_promotion_needs_the_current_revision(tmp_path):
    store = Store(tmp_path)
    v = integration(store)
    with pytest.raises(PromotionRefused, match="current product revision"):
        promote(store, candidate_revision="c", scope="s", verdicts=[v.sha256()], current_revision="rev2",
                root_scenarios=ROOT, decider="lead")


def test_promotion_needs_the_root_scenarios(tmp_path):
    store = Store(tmp_path)
    v = integration(store)
    with pytest.raises(PromotionRefused, match="root"):
        promote(store, candidate_revision="c", scope="s", verdicts=[v.sha256()], current_revision="rev1",
                root_scenarios=(S1,), decider="lead")


def test_promotion_cites_logged_verdicts_only(tmp_path):
    with pytest.raises(PromotionRefused, match="logged"):
        promote(Store(tmp_path), candidate_revision="c", scope="s", verdicts=["f" * 64], current_revision="rev1",
                root_scenarios=ROOT, decider="lead")


def test_heldout_runs_and_reads_are_logged(tmp_path):
    store = Store(tmp_path)
    d = design(study_id="held1", scenarios=(HELD,), sample_floor=1)
    run_study(store, d, treatment_wins)
    rows = exposures(store, HELD)
    assert rows[0]["action"] == "run" and len(rows[0]["run_ids"]) == 6
    v = verdict(store, "held1")
    assert v.evidence_class == "heldout"
    assert [r["action"] for r in exposures(store, HELD)][1:] == ["read"] * 6
    assert not is_exposed(store, S1)  # dev scenarios are not logged


def test_an_exposed_heldout_scenario_becomes_development_evidence(tmp_path):
    store = Store(tmp_path)
    log_exposure(store, HELD, "read", by="analyst", reason="looked at the case")
    run_study(store, design(study_id="held2", scenarios=(HELD,), sample_floor=1), treatment_wins)
    assert verdict(store, "held2").evidence_class == "development"
    late = make_record("late", scenario=HELD)
    assert evidence_class(store, HELD, "late") == "development"
    assert evidence_class(store, S1, "anything") == "development"
    assert late.scenario.split == "heldout"


def test_a_read_before_any_run_spends_the_heldout_scenario(tmp_path):
    store = Store(tmp_path)
    rec = make_record("peek", scenario=HELD)
    store.put_record(rec)
    summarize_runs(store, ["peek"], check="solved")  # reading the record is the first exposure
    assert exposures(store, HELD)[0]["action"] == "read"
    assert evidence_class(store, HELD, "peek") == "development"


def test_a_second_study_on_a_used_heldout_scenario_is_development(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(study_id="held1", scenarios=(HELD,), sample_floor=1), treatment_wins)
    run_study(store, design(study_id="held3", scenarios=(HELD,), sample_floor=1), treatment_wins)
    assert verdict(store, "held1").evidence_class == "heldout"
    assert verdict(store, "held3").evidence_class == "development"


def test_promotion_cites_only_a_study_first_verdict(tmp_path):
    store = Store(tmp_path)
    first = integration(store, outcome=treatment_loses)
    assert first.decision == "reject"
    later = first.model_copy(update={"decision": "promote", "reasons": ("edited",)})
    store.add_finding({"kind": "verdict", "verdict_sha256": later.sha256(), "verdict": later.model_dump(mode="json")})
    with pytest.raises(PromotionRefused, match="first verdict"):
        promote(store, candidate_revision="c", scope="s", verdicts=[later.sha256()], current_revision="rev1",
                root_scenarios=ROOT, decider="lead")


def test_an_interim_verdict_cannot_be_cited(tmp_path):
    from improveloop.study import plan
    store = Store(tmp_path)
    d = design(study_id="int1", kind="integration")
    aa_first(store, d)
    plan(store, d)
    interim = verdict(store, "int1")
    assert interim.interim
    with pytest.raises(PromotionRefused, match="first verdict"):
        promote(store, candidate_revision="c", scope="s", verdicts=[interim.sha256()], current_revision="rev1",
                root_scenarios=ROOT, decider="lead")
