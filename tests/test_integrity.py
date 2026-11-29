from improveloop import AgentInfo, Event, StateSnapshot, snapshot
from improveloop.integrity import check_record
from test_study_support import make_record


def test_snapshot_data_must_hash_to_its_sha256():
    good = make_record("r1")
    assert check_record(good) == []
    forged = good.model_copy(update={"start_state": StateSnapshot(sha256=snapshot({"done": True}).sha256,
                                                                    data={"done": False})})
    assert check_record(forged) == ["start_state.data does not hash to start_state.sha256"]
    # A snapshot without inline data cannot be checked here and is not flagged.
    by_ref = good.model_copy(update={"end_state": StateSnapshot(sha256="0" * 64, ref="state/end.json")})
    assert check_record(by_ref) == []


def test_history_lists_what_an_agent_produced_or_received():
    record = make_record("r1").model_copy(update={
        "agents": (AgentInfo(agent_id="desk", role="desk"), AgentInfo(agent_id="billing", role="billing")),
        "events": (Event(seq=0, actor="user", kind="message", content="Refund please."),
                   Event(seq=1, actor="desk", kind="handoff", data={"to": "billing"}),
                   Event(seq=2, actor="billing", kind="tool_call", content="refund()"),
                   Event(seq=3, actor="environment", kind="tool_result", data={"to": "billing"}),
                   Event(seq=4, actor="desk", kind="message", data={"to": "user"}, content="Done.")),
    })
    assert [e.seq for e in record.history("billing")] == [1, 2, 3]
    assert [e.seq for e in record.history("desk")] == [1, 4]
    assert [e.seq for e in record.history("user")] == [0, 4]
    assert record.history("nobody") == []
