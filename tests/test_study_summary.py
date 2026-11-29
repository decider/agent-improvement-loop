import json

import pytest

from improveloop import StopReason
from improveloop.store import Store
from improveloop.study import StaleEvidence, summarize_runs, summarize_study
from test_study_support import design, grade, make_record, run_study, treatment_wins


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path)
    rows = [("a", "pass", StopReason.completed, 0.02, 3.0), ("b", "fail", StopReason.completed, None, 5.0),
            ("c", "pass", StopReason.completed, 0.01, 4.0), ("d", "pass", StopReason.time_limit, 0.03, None),
            ("e", "inconclusive", StopReason.completed, 0.01, None), ("f", "pass", StopReason.refused_before_start, 0.0, None)]
    for rid, result, stop, cost, turns in rows:
        rec = make_record(rid, stop=stop, cost=cost)
        s.put_record(rec)
        grade(s, rec, "solved", result)
        if turns is not None:
            grade(s, rec, "turns", "pass", kind="diagnostic", value=turns)
    return s


def test_summary_counts_known_outcomes_and_keeps_unknowns_apart(store):
    s = summarize_runs(store, ["a", "b", "c", "d", "e", "f", "missing"], check="solved", numeric_check="turns", floor=3)
    assert (s.passed, s.known, s.unknown, s.censored, s.invalid_setup, s.runs) == (2, 3, 2, 1, 1, 7)
    assert s.numeric == {"min": 3.0, "median": 4.0, "max": 5.0, "n": 3}
    assert s.cost_known_usd == pytest.approx(0.07) and s.cost_unknown_runs == 2  # b and the missing run
    assert s.warning is None
    data = json.loads(s.model_dump_json())
    assert data["passed"] == 2 and data["product_revision"] == "rev1"
    text = s.text()
    assert "2/3 passed solved" in text and "2 runs with unknown cost" in text


def test_below_the_floor_warns(store):
    s = summarize_runs(store, ["a", "b"], check="solved")
    assert s.warning == "Preliminary, not a result: 2 known outcomes; the floor is 10."
    assert s.warning in s.text()


def test_summary_refuses_mixed_product_revisions(store):
    rec = make_record("g", revision="rev2")
    store.put_record(rec)
    grade(store, rec, "solved", "pass")
    with pytest.raises(StaleEvidence, match="different product revisions"):
        summarize_runs(store, ["a", "g"], check="solved")


def test_summary_refuses_mixed_evaluator_versions(store):
    grade(store, store.get_record("b"), "solved", "pass", version="e2")
    with pytest.raises(StaleEvidence):
        summarize_runs(store, ["a", "b"], check="solved")


def test_study_summary_per_arm(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(), treatment_wins)
    arms = summarize_study(store, "st1")
    assert set(arms) == {"control", "treatment"}
    assert (arms["treatment"].passed, arms["treatment"].known, arms["control"].passed) == (6, 6, 0)
    assert arms["control"].floor == 4 and arms["control"].warning is None
