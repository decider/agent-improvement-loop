"""Retrospective integration (2026-12-05): the combined change of a chain of promotions, measured head to head
on the root scenarios. Control reverts every changed key, treatment is the current product. Decided by the
A/B rule; its verdict never backs a promotion."""

import pytest
from pydantic import ValidationError

from improveloop.records import canonical_sha256
from improveloop.store import Store
from improveloop.study import PromotionRefused, StudyDesign, promote, verdict
from improveloop.study.integration import integration_problems
from improveloop.study.verdict import DECISION_RULE
from test_study_confirmation import ROOT, promoted_integration
from test_study_support import design, no_difference, run_study, treatment_wins


def promoted_chain(store):
    """st1 promoted, int1 bundles it and promotes, and a promotion record adopts rev2."""
    integ = promoted_integration(store)
    return promote(store, candidate_revision="rev2", scope="temperature", verdicts=[integ.sha256()],
                   current_revision="rev1", root_scenarios=ROOT, decider="test")


def retro(record, **over):
    base = dict(study_id="retro1", kind="integration", integrates=(), harm_margin=None, min_effect=0.5,
                retrospective=(record.sha256(),), parent_revision="rev2")
    base.update(over)
    return design(**base)


def problems(store, d, revision="rev2"):
    return integration_problems(store, d, revision=revision, grader_version=None, evaluator_version="e1")


# --- the design field -----------------------------------------------------------------------------------------

def test_retrospective_rules():
    sha = "a" * 64
    with pytest.raises(ValidationError, match="belong to integration designs only"):
        design(retrospective=(sha,))
    for over, msg in [({"integrates": ("st1",)}, "names promotions, not integrates"),
                      ({"harm_margin": 0.1}, "names promotions, not integrates"),
                      ({"min_effect": 0.0}, "declares min_effect > 0"),
                      ({"base_config": {}}, "base_config sets exactly the delta's keys"),
                      ({"retrospective": (sha, sha)}, "each promotion once")]:
        base = dict(study_id="r", kind="integration", integrates=(), harm_margin=None, min_effect=0.5,
                    retrospective=(sha,))
        with pytest.raises(ValidationError, match=msg):
            design(**{**base, **over})


def test_a_design_without_retrospective_hashes_as_before():
    d = design(study_id="int1", kind="integration")
    data = d.model_dump(mode="json")
    assert data.pop("retrospective") == [] and data.pop("confirms") is None and data.pop("reconfirms") is None
    data.pop("power")
    assert d.sha256() == canonical_sha256(data)


# --- refusals --------------------------------------------------------------------------------------------------

def test_a_valid_retrospective_has_no_problems(tmp_path):
    store = Store(tmp_path)
    assert problems(store, retro(promoted_chain(store))) == []


def test_the_promotions_must_exist_and_end_at_the_current_revision(tmp_path):
    store = Store(tmp_path)
    record = promoted_chain(store)
    [missing] = problems(store, retro(record, retrospective=("b" * 64,)))
    assert missing.startswith("retrospective bbbb") and "no promotion record" in missing
    [stale] = problems(store, retro(record), revision="rev3")
    assert stale == "the last promotion adopts rev2, not the current product revision rev3"


def test_the_promotions_must_chain(tmp_path):
    store = Store(tmp_path)
    first = promoted_chain(store)
    other = promote(store, candidate_revision="rev9", scope="again", verdicts=[verdict(store, "int1").sha256()],
                    current_revision="rev1", root_scenarios=ROOT, decider="test")
    found = problems(store, retro(first, retrospective=(first.sha256(), other.sha256())), revision="rev9")
    assert found == ["the promotions do not chain: one adopts rev2, the next was decided on rev1"]


def test_the_delta_is_the_promoted_change_and_the_control_reverts_it(tmp_path):
    store = Store(tmp_path)
    record = promoted_chain(store)
    [wrong] = problems(store, retro(record, delta={"agent.temperature": 0.2}))
    assert wrong.startswith("the delta is not the promoted change") and "['agent.temperature']" in wrong
    [same] = problems(store, retro(record, base_config={"agent.temperature": 0.0}))
    assert same == "base_config sets agent.temperature to its promoted value; the control must revert it"


# --- deciding --------------------------------------------------------------------------------------------------

def test_decided_by_the_ab_rule_and_never_backs_a_promotion(tmp_path):
    store = Store(tmp_path)
    d = retro(promoted_chain(store), seeds=tuple(range(8)))  # 16 pairs: enough for the power check
    aa = StudyDesign(**{**d.model_dump(), "study_id": "aa-retro1", "kind": "aa", "levers": (), "delta": {},
                        "retrospective": (), "min_effect": 0.0})
    run_study(store, aa, no_difference, revision="rev2")
    assert verdict(store, "aa-retro1").decision == "no_effect"
    run_study(store, d, treatment_wins, revision="rev2")
    v = verdict(store, "retro1")
    assert (v.decision, v.decision_rule, v.retrospective, v.harm_margin) == ("promote", DECISION_RULE,
                                                                             d.retrospective, None)
    with pytest.raises(PromotionRefused, match="needs a promote integration verdict"):
        promote(store, candidate_revision="rev3", scope="s", verdicts=[v.sha256()], current_revision="rev2",
                root_scenarios=ROOT, decider="test")
