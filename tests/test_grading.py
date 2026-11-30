import pytest

from improveloop.checks import CheckResult
from improveloop.grading import (
    Grader, GraderError, InvariantGrader, OutcomeGrader, ProductCheckGrader, Violation,
    evaluator_version, grade_runs, grader_version, make_result, register_evaluator,
)
from improveloop.records import Event, ProductCheck, ScenarioRef, StopReason, snapshot
from improveloop.store import Store
from test_interfaces import record

booked = OutcomeGrader("booked", lambda s: s.get("booked"))


def no_refunds(rec):
    return [Violation("refund issued", e.seq) for e in rec.events if e.data.get("name") == "refund"]


refunds = InvariantGrader("no_refund", no_refunds)
REFUND = (Event(seq=0, actor="user", kind="message", content="refund me"),
          Event(seq=1, actor="triage", kind="tool_call", content="refund 50", data={"name": "refund"}))


# -- built-in graders

def test_grader_protocol_is_met_by_builtins():
    assert all(isinstance(g, Grader) for g in (booked, refunds, ProductCheckGrader("db")))


def test_outcome_passes_only_from_false_to_true():
    assert booked.grade(record()).result == "pass"
    assert booked.grade(record(end_state=snapshot({"booked": False}))).result == "fail"


def test_outcome_already_true_at_start_is_inconclusive():
    r = booked.grade(record(start_state=snapshot({"booked": True})))
    assert r.result == "inconclusive" and "already true" in r.reason


@pytest.mark.parametrize("over", [
    {"stop_reason": StopReason.step_limit},
    {"stop_reason": StopReason.error},
    {"stop_reason": StopReason.refused_before_start},
    {"evidence_complete": False, "missing_evidence": ("end_state",)},
])
def test_outcome_needs_known_outcome_and_complete_evidence(over):
    assert booked.grade(record(**over)).result == "inconclusive"


def test_outcome_without_inline_state_is_inconclusive():
    assert booked.grade(record(end_state=snapshot({"booked": True}, keep_data=False))).result == "inconclusive"


@pytest.mark.parametrize("reason", list(StopReason))
def test_invariant_fails_on_violation_whatever_the_stop_reason(reason):
    r = refunds.grade(record(events=REFUND, stop_reason=reason))
    assert r.result == "fail" and r.event_seqs == (1,) and r.quote == "refund 50"


def test_invariant_fails_even_with_incomplete_evidence():
    r = refunds.grade(record(events=REFUND, evidence_complete=False, missing_evidence=("events",)))
    assert r.result == "fail"


def test_invariant_without_violation():
    assert refunds.grade(record()).result == "pass"
    assert refunds.grade(record(evidence_complete=False, missing_evidence=("events",))).result == "inconclusive"
    assert refunds.grade(record(stop_reason=StopReason.step_limit)).result == "pass"


def test_product_check_pass_through_and_gate():
    rec = record(product_checks=(ProductCheck(name="db", result="fail", value=0.0, detail="row differs"),))
    assert ProductCheckGrader("db").grade(rec).result == "fail"
    assert ProductCheckGrader("db").grade(rec.model_copy(update={"stop_reason": StopReason.time_limit})).result == "inconclusive"
    assert ProductCheckGrader("absent").grade(rec).result == "inconclusive"
    assert ProductCheckGrader("db", kind="diagnostic").grade(
        rec.model_copy(update={"stop_reason": StopReason.time_limit})).result == "fail"


# -- evaluator version

def test_evaluator_version_changes_with_each_input():
    s1 = ScenarioRef(id="s1", version=1)
    base = evaluator_version([booked, refunds], [s1])
    assert base == evaluator_version([refunds, booked], [s1])
    variants = [
        evaluator_version([booked], [s1]),                                              # grader set
        evaluator_version([OutcomeGrader("booked", booked.goal, version="2"), refunds], [s1]),  # version
        evaluator_version([OutcomeGrader("done", booked.goal), refunds], [s1]),          # name
        evaluator_version([OutcomeGrader("booked", lambda s: s.get("paid")), refunds], [s1]),  # source
        evaluator_version([booked, refunds], [ScenarioRef(id="s1", version=2)]),         # scenario version
        evaluator_version([booked, refunds], [s1], judge_models=["gpt-x"]),              # judge model
    ]
    assert base not in variants and len(set(variants)) == len(variants)


def test_grader_version_ignores_the_scenario_list_but_not_the_graders(tmp_path):
    s1, s2 = ScenarioRef(id="s1", version=1), ScenarioRef(id="s2", version=1)
    base = grader_version([booked, refunds])
    assert evaluator_version([booked, refunds], [s1]) != evaluator_version([booked, refunds], [s1, s2])
    assert base == evaluator_version([booked, refunds], [])
    assert base != grader_version([booked])  # grader set
    assert base != grader_version([OutcomeGrader("booked", lambda s: s.get("paid")), refunds])  # source
    assert base != grader_version([booked, refunds], judge_models=["gpt-x"])  # judge model
    store = Store(tmp_path)
    version = register_evaluator(store, [booked, refunds], [s2, s1])
    register_evaluator(store, [booked, refunds], [s1, s2])  # the same version is registered once
    logged = [f for f in store.findings() if f["kind"] == "evaluator_registered"]
    assert logged == [{"kind": "evaluator_registered", "evaluator_version": version, "grader_version": base,
                       "scenarios": ["s1@v1", "s2@v1"]}]


def test_evaluator_version_tracks_thresholds_in_closures():
    def at_least(n):
        return OutcomeGrader("count", lambda s: s.get("count", 0) >= n)
    assert evaluator_version([at_least(2)]) != evaluator_version([at_least(3)])


# -- grade_runs

class Boom:
    name, kind, version = "boom", "diagnostic", "1"
    calls = 0

    def grade(self, rec):
        Boom.calls += 1
        raise RuntimeError("provider down")


class Counter:
    name, kind, version = "count", "diagnostic", "1"

    def __init__(self):
        self.calls = 0

    def grade(self, rec):
        self.calls += 1
        return make_result(self, rec, "pass")


def stored(tmp_path, *ids):
    s = Store(tmp_path)
    for i in ids:
        s.put_record(record(run_id=i))
    return s


def test_grade_runs_appends_and_stamps_version(tmp_path):
    s = stored(tmp_path, "r1")
    out = grade_runs(s, ["r1"], [booked, refunds])
    ev = evaluator_version([booked, refunds], [ScenarioRef(id="s1", version=1)])
    assert [c.result for c in s.checks("r1")] == ["pass", "pass"]
    assert all(c.evaluator_version == ev and c.record_sha256 == s.get_record("r1").record_sha256() for c in out)


def test_grade_runs_never_rewrites_and_never_regrades(tmp_path):
    s = stored(tmp_path, "r1")
    old = CheckResult(run_id="r1", record_sha256="0" * 64, check="booked", kind="outcome", result="fail",
                      evaluator_version="old")
    s.add_check(old)
    path = s.run_dir("r1") / "checks.jsonl"
    before = path.read_bytes()
    counter = Counter()
    grade_runs(s, ["r1"], [booked, counter])
    after = path.read_bytes()
    assert after.startswith(before) and s.checks("r1")[0] == old
    assert grade_runs(s, ["r1"], [booked, counter]) == [] and counter.calls == 1
    assert path.read_bytes() == after


def test_grade_runs_stops_at_first_error(tmp_path):
    s = stored(tmp_path, "r1", "r2")
    counter = Counter()
    Boom.calls = 0
    with pytest.raises(GraderError, match="boom"):
        grade_runs(s, ["r1", "r2"], [counter, Boom(), booked])
    assert Boom.calls == 1 and counter.calls == 1
    assert [c.check for c in s.checks("r1")] == ["count"] and s.checks("r2") == []


def test_grade_runs_rejects_results_for_another_record(tmp_path):
    s = stored(tmp_path, "r1")

    class Liar(Counter):
        def grade(self, rec):
            return make_result(self, record(run_id="r1", seed=9), "pass")

    with pytest.raises(GraderError, match="another"):
        grade_runs(s, ["r1"], [Liar()])
    assert s.checks("r1") == []


def test_grade_runs_gates_custom_outcome_graders(tmp_path):
    s = Store(tmp_path)
    s.put_record(record(run_id="c", stop_reason=StopReason.cost_limit))

    class Eager(Counter):
        name, kind = "eager", "outcome"

    (res,) = grade_runs(s, ["c"], [Eager()])
    assert res.result == "inconclusive" and "censored" in res.reason


def test_grade_runs_scenarios_must_cover_the_runs(tmp_path):
    s = stored(tmp_path, "r1")
    with pytest.raises(GraderError, match="not in the evaluator"):
        grade_runs(s, ["r1"], [booked], scenarios=[ScenarioRef(id="other", version=1)])
