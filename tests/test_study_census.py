import pytest
from pydantic import ValidationError

from improveloop import StopReason
from improveloop.store import Store
from improveloop.study import CauseRefused, CensusSpec, Stage, StaleEvidence, label_cause, register_census, run_census
from improveloop.study.census import Census
from test_study_support import grade, make_record


def spec(cohort=("a", "b", "c", "d", "e", "f")):
    return CensusSpec(census_id="c1", cohort=cohort, rubric_version="r1", evaluator_version="e1",
                      stages=(Stage(name="understood", checks=("intent",)), Stage(name="acted", checks=("tool_ok", "args_ok")),
                              Stage(name="solved", checks=("solved",))))


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path)
    plan = {  # run id -> (stop reason, {check: result})
        "a": (StopReason.completed, {"intent": "pass", "tool_ok": "pass", "args_ok": "pass", "solved": "pass"}),
        "b": (StopReason.completed, {"intent": "fail", "tool_ok": "fail"}),
        "c": (StopReason.completed, {"intent": "pass", "tool_ok": "pass", "args_ok": "fail", "solved": "fail"}),
        "d": (StopReason.step_limit, {"intent": "fail"}),
        "e": (StopReason.refused_before_start, {}),
        "f": (StopReason.completed, {"intent": "pass", "tool_ok": "inconclusive"}),
    }
    for rid, (stop, checks) in plan.items():
        rec = make_record(rid, stop=stop)
        s.put_record(rec)
        for name, result in checks.items():
            grade(s, rec, name, result)
    return s


def test_rows_add_up_and_name_one_first_blocker(store):
    register_census(store, spec())
    census = run_census(store, spec(), causes={"c": ("wrong_argument", "I cannot find that booking.")})
    rows = {r.unit_id: r for r in census.rows}
    assert rows["a"].status == "passed" and rows["b"].first_blocker == "understood"
    assert rows["c"].first_blocker == "acted"  # first failed stage, not the later one
    assert (rows["d"].status, rows["e"].status, rows["f"].status) == ("censored", "invalid_setup", "unknown")
    counts = census.counts()
    assert counts == {"passed": 1, "blocked": 2, "censored": 1, "invalid_setup": 1, "unknown": 1, "total": 6,
                      "blocked_by_stage": {"understood": 1, "acted": 1, "solved": 0}}
    acted = census.stage_rates()[1]
    assert (acted["blocked"], acted["all_units"], acted["reached"]) == (1, 6, 3)
    assert acted["rate_of_reached"] == pytest.approx(1 / 3)
    assert store.findings()[-1]["kind"] == "census"


def test_spec_must_be_registered_before_rows(store):
    with pytest.raises(ValueError, match="register"):
        run_census(store, spec())


def test_spec_changed_after_hashing_is_refused(store):
    register_census(store, spec())
    census = run_census(store, spec())
    changed = spec().model_copy(update={"rubric_version": "r2"})
    with pytest.raises(ValidationError, match="spec changed"):
        Census(spec=changed, spec_sha256=census.spec_sha256, rows=census.rows)


def test_rows_must_cover_the_cohort(store):
    register_census(store, spec())
    census = run_census(store, spec())
    with pytest.raises(ValidationError, match="one per cohort unit"):
        Census(spec=census.spec, spec_sha256=census.spec_sha256, rows=census.rows[:-1])


def test_missing_record_is_unknown(store):
    s = spec(cohort=("a", "ghost"))
    register_census(store, s)
    assert [r.status for r in run_census(store, s).rows] == ["passed", "unknown"]


def test_cause_label_needs_a_verbatim_quote(store):
    rec = store.get_record("b")
    label = label_cause(rec, "lookup_failed", "cannot find that booking")
    assert label.record_sha256 == rec.record_sha256()
    with pytest.raises(CauseRefused, match="not found verbatim"):
        label_cause(rec, "lookup_failed", "the booking was lost")
    with pytest.raises(CauseRefused, match="verbatim quote"):
        label_cause(rec, "lookup_failed", None)
    assert label_cause(rec, "unknown", None).label == "unknown"
    register_census(store, spec())
    with pytest.raises(CauseRefused):
        run_census(store, spec(), causes={"b": ("lookup_failed", "invented words")})


def test_census_refuses_other_evaluator_versions(store):
    grade(store, store.get_record("a"), "intent", "pass", version="e0")  # an old grade alongside
    register_census(store, spec())
    run_census(store, spec())  # named version e1: the old grade is ignored, a has e1 too
    only_old = make_record("g")
    store.put_record(only_old)
    grade(store, only_old, "intent", "pass", version="e0")
    s = spec(cohort=("a", "g"))
    register_census(store, s)
    with pytest.raises(StaleEvidence, match="regrade"):
        run_census(store, s)
