"""Handoffs recorded on messages come back out as ordered events."""

from __future__ import annotations

from tau2.data_model.message import AssistantMessage, ToolMessage, UserMessage

from airline_desk import AirlineDesk
from airline_desk.trace import agent_of, handoff_path, iter_events, summary


def test_events_put_handoffs_before_the_message_they_led_to(stub_tools):
    desk = AirlineDesk(stub_tools, "POLICY", llm="scripted")
    greeting = AssistantMessage(role="assistant", content="Hi! How can I help you today?")
    state = desk.get_init_state([greeting])
    first = UserMessage(role="user", content="Please cancel reservation Z7GOZK.")
    out, state = desk.generate_next_message(first, state)
    result = ToolMessage(id=out.tool_calls[0].id, role="tool", content="{}", requestor="assistant")
    trajectory = [greeting, first, out, result]

    events = list(iter_events(trajectory))
    kinds = [(e["actor"], e["kind"]) for e in events]
    assert kinds == [
        ("triage", "message"),
        ("user", "message"),
        ("triage", "handoff"),
        ("booking", "tool_call"),
        ("environment", "tool_result"),
    ]
    handoff = events[2]
    assert handoff["data"] == {"from": "triage", "to": "booking", "tool": "transfer_to_booking"}
    assert events[1]["data"]["to"] == "triage"
    assert agent_of(greeting) == "triage" and agent_of(out) == "booking"
    assert handoff_path(trajectory) == ["triage", "booking"]
    assert summary(trajectory)["handoffs"] == 1
