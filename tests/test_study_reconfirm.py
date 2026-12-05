"""Confirming A/A (2026-12-05): after a failed A/A and a recorded investigation, one fresh A/A may lift the
block, but only if its own interval and the pooled interval of both A/As include zero."""

import pytest
from pydantic import ValidationError

from improveloop import StopReason
from improveloop.store import Store
from improveloop.study import verdict
from improveloop.study.baseline import AA_BLOCK, find_baseline
from improveloop.study.reconfirm import (
    POOLED_BLOCK, InvestigationRefused, record_investigation, reconfirm_problems,
)
from test_study_support import design, run_study


def outcome(plus=(), minus=()):
    """Seeds in ``plus``: treatment passes, control fails; in ``minus``: the reverse; else both fail."""
    def f(req, arm):
        if req.seed in plus:
            return ("pass" if arm == "treatment" else "fail"), 0.01, StopReason.completed
        if req.seed in minus:
            return ("fail" if arm == "treatment" else "pass"), 0.01, StopReason.completed
        return "fail", 0.01, StopReason.completed
    return f


def failed_aa(store):
    d = design(study_id="aa1", kind="aa", seeds=tuple(range(8)))  # 16 pairs, 4 of them +1
    run_study(store, d, outcome(plus=(0, 1)))
    v = verdict(store, "aa1")
    assert v.decision == "inconclusive" and AA_BLOCK in v.reasons
    return v


def fresh(**over):
    base = dict(study_id="aa2", kind="aa", seeds=tuple(range(100, 116)), reconfirms="aa1")
    base.update(over)
    return design(**base)


def blocking(store):
    version = verdict(store, "aa1").evaluator_version
    return find_baseline(store, revision="rev1", check="solved", scenarios=["s1@v1", "s2@v1"],
                         evaluator_version=version, grader_version=None, before=None)


def test_reconfirms_belongs_to_aa_designs():
    with pytest.raises(ValidationError, match="reconfirms belongs to A/A designs only"):
        design(reconfirms="aa1")
    with pytest.raises(ValidationError, match="names another study"):
        fresh(reconfirms="aa2")


def test_an_investigation_needs_a_failed_aa_and_a_finding(tmp_path):
    store = Store(tmp_path)
    with pytest.raises(InvestigationRefused, match="no official failed A/A"):
        record_investigation(store, "aa1", by="lead", finding="configs identical, censoring balanced")
    failed_aa(store)
    with pytest.raises(InvestigationRefused, match="at least 20 characters"):
        record_investigation(store, "aa1", by="lead", finding="ok")
    assert record_investigation(store, "aa1", by="lead", finding="configs identical, censoring balanced")["kind"]


def test_a_confirmation_is_refused_without_an_investigation_and_only_once(tmp_path):
    store = Store(tmp_path)
    failed_aa(store)
    assert reconfirm_problems(store, fresh(), revision="rev1") == [
        "reconfirms aa1: record an investigation of it first (record_investigation)"]
    record_investigation(store, "aa1", by="lead", finding="configs identical, censoring balanced")
    assert reconfirm_problems(store, fresh(), revision="rev1") == []
    run_study(store, fresh(), outcome(plus=(100, 104, 108, 112), minus=(101, 105, 109, 113)))
    [again] = reconfirm_problems(store, fresh(study_id="aa3"), revision="rev1")
    assert again == "reconfirms aa1: aa2 already reconfirms it; a failed A/A is reconfirmed once"


def test_a_passing_confirmation_lifts_the_block(tmp_path):
    store = Store(tmp_path)
    failed_aa(store)
    assert blocking(store).blocking == ["aa1"]
    record_investigation(store, "aa1", by="lead", finding="configs identical, censoring balanced")
    run_study(store, fresh(), outcome(plus=(100, 104, 108, 112), minus=(101, 105, 109, 113)))
    v = verdict(store, "aa2")
    assert v.decision == "no_effect" and v.reconfirms == "aa1" and v.pooled_n == 48
    assert v.pooled_ci_low <= 0 <= v.pooled_ci_high
    found = blocking(store)
    assert found.blocking == [] and [c["study_id"] for c in found.covering] == ["aa2"]


def test_the_block_stays_when_the_pooled_interval_excludes_zero(tmp_path):
    store = Store(tmp_path)
    failed_aa(store)
    record_investigation(store, "aa1", by="lead", finding="configs identical, censoring balanced")
    run_study(store, fresh(), outcome(plus=(100, 101, 102)))  # this one alone may pass; pooled it does not
    v = verdict(store, "aa2")
    assert v.decision == "inconclusive" and POOLED_BLOCK in v.reasons and AA_BLOCK in v.reasons
    assert set(blocking(store).blocking) == {"aa1", "aa2"}
