import pytest
from pydantic import ValidationError

from improveloop import (
    AgentInfo, Event, LeverManifest, OutcomeState, ProductRef, RunRecord, RunRequest,
    ScenarioRef, StopReason, Usage, canonical_sha256, known_total, load_levers, outcome_state, snapshot,
)
from improveloop.schemas import main as schemas_main

EXAMPLE = "examples/levers.example.yaml"


def record(**over):
    base = dict(
        run_id="r1",
        product=ProductRef(name="toy", revision="abc"),
        scenario=ScenarioRef(id="s1", version=1),
        config={"agent.temperature": 0},
        config_sha256=canonical_sha256({"agent.temperature": 0}),
        agents=(AgentInfo(agent_id="triage", role="triage", model="m"),),
        start_state=snapshot({"booked": False}),
        end_state=snapshot({"booked": True}),
        events=(
            Event(seq=0, actor="user", kind="message", content="hi"),
            Event(seq=1, actor="triage", kind="tool_call", data={"name": "book"}),
        ),
        stop_reason=StopReason.completed,
        evidence_complete=True,
        usage=(Usage(role="desk", model="m", input_tokens=10, output_tokens=None, cost_usd=None),),
    )
    base.update(over)
    return RunRecord(**base)


def test_record_round_trip_and_hash_is_stable():
    r = record()
    again = RunRecord.model_validate_json(r.model_dump_json())
    assert again == r and again.record_sha256() == r.record_sha256()


def test_records_are_immutable():
    with pytest.raises(ValidationError):
        record().stop_reason = StopReason.error


@pytest.mark.parametrize("reason,state", [
    (StopReason.completed, OutcomeState.known),
    (StopReason.step_limit, OutcomeState.censored),
    (StopReason.cost_limit, OutcomeState.censored),
    (StopReason.operator_stop, OutcomeState.censored),
    (StopReason.refused_before_start, OutcomeState.invalid_setup),
    (StopReason.error, OutcomeState.unknown),
])
def test_stop_reason_fixes_outcome_state(reason, state):
    assert outcome_state(reason) is state


def test_every_stop_reason_has_an_outcome_state():
    assert all(outcome_state(r) for r in StopReason)


def test_events_must_be_contiguous():
    with pytest.raises(ValidationError, match="numbered"):
        record(events=(Event(seq=1, actor="user", kind="message"),))


def test_events_must_name_known_actors():
    with pytest.raises(ValidationError, match="unknown actors"):
        record(events=(Event(seq=0, actor="ghost", kind="message"),))


def test_incomplete_evidence_must_say_what_is_missing():
    with pytest.raises(ValidationError, match="missing"):
        record(evidence_complete=False)
    assert record(evidence_complete=False, missing_evidence=("end_state",)).missing_evidence


def test_config_hash_must_match():
    with pytest.raises(ValidationError, match="config_sha256"):
        record(config_sha256=canonical_sha256({"other": 1}))


def test_unknown_usage_is_never_zero():
    assert known_total([1.0, None, 2.0]) == (3.0, 1)
    assert record().usage[0].output_tokens is None


def test_unknown_fields_are_rejected():
    with pytest.raises(ValidationError):
        RunRequest(run_id="x", scenario=ScenarioRef(id="s", version=1), surprise=1)


def test_example_levers_file_loads():
    m = load_levers(EXAMPLE)
    assert m.is_protected("graders/db_check.py")
    assert m.lever_for("product/prompts/triage.md").id == "instructions.triage"
    assert m.check_change(["product/prompts/triage.md"]) == []
    assert m.check_change(["graders/x.py", "README.md"]) == ["protected: graders/x.py", "not a lever: README.md"]


def test_lever_may_not_overlap_protected():
    with pytest.raises(ValidationError, match="overlaps protected"):
        LeverManifest(product="p", protected=("graders/*",),
                      levers=({"id": "bad", "kind": "other", "description": "edits the graders", "paths": ("graders/x.py",)},))


def test_lever_may_not_set_a_pinned_model():
    with pytest.raises(ValidationError, match="pinned"):
        LeverManifest(product="p", protected=("graders/*",), model_pins={"desk": "m"},
                      levers=({"id": "swap", "kind": "model_settings", "description": "swaps the desk model",
                               "config_keys": ("model.desk",)},))


def test_schemas_are_current():
    assert schemas_main(["--check"]) == 0
