"""Rules the desk enforces, tested with stub tools and recorded responders (no model)."""

from __future__ import annotations

import pytest
import yaml

from tau2.data_model.message import AssistantMessage, ToolCall, ToolMessage, UserMessage

from airline_desk import DESK_KEY, AirlineDesk, ConfigError
from airline_desk.config import PRODUCT_ROOT
from airline_desk.desk import FALLBACK_TEXT


class Recorder:
    """A responder that returns queued replies per agent and records what each call saw."""

    def __init__(self, replies: dict[str, list[AssistantMessage]] | None = None, default=None):
        self.replies = {k: list(v) for k, v in (replies or {}).items()}
        self.default = default
        self.seen: list[dict] = []

    def __call__(self, *, desk, agent_id, messages, tools):
        self.seen.append({"agent": agent_id, "tools": [t.name for t in tools], "system": messages[0].content})
        queue = self.replies.get(agent_id)
        if queue:
            return queue.pop(0)
        if self.default is not None:
            return self.default(agent_id, tools)
        raise AssertionError(f"no reply queued for {agent_id}")


def call(name, cid="c1", cost=0.01, **args):
    return AssistantMessage(role="assistant", content=None, cost=cost,
                            usage={"prompt_tokens": 10, "completion_tokens": 2},
                            tool_calls=[ToolCall(id=cid, name=name, arguments=args)])


def say(text, cost=0.01):
    return AssistantMessage(role="assistant", content=text, cost=cost,
                            usage={"prompt_tokens": 10, "completion_tokens": 2})


def user(text="hi"):
    return UserMessage(role="user", content=text)


def start(desk):
    greeting = AssistantMessage(role="assistant", content="Hi! How can I help you today?", cost=0.0)
    return desk.get_init_state([greeting])


def roster():
    return yaml.safe_load((PRODUCT_ROOT / "handoffs.yaml").read_text())


def test_each_agent_sees_only_its_tools_and_handoffs(stub_tools):
    desk = AirlineDesk(stub_tools, "POLICY")
    for agent_id, spec in roster()["agents"].items():
        names = [t.name for t in desk.tools_for(agent_id)]
        expected = spec["tools"] + [f"transfer_to_{h}" for h in spec["handoffs"]]
        assert names == expected, agent_id


def test_default_roster_covers_every_airline_tool(stub_tools):
    assert AirlineDesk(stub_tools, "POLICY").unassigned_tools == []


def test_model_is_offered_only_the_active_agents_tools(stub_tools):
    rec = Recorder({"triage": [call("transfer_to_booking", reason="cancel")], "booking": [say("Sure.")]})
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec)
    desk.generate_next_message(user("cancel please"), start(desk))
    assert [s["agent"] for s in rec.seen] == ["triage", "booking"]
    assert rec.seen[0]["tools"] == [t.name for t in desk.tools_for("triage")]
    assert rec.seen[1]["tools"] == [t.name for t in desk.tools_for("booking")]
    assert "Booking and Cancellation Agent" in rec.seen[1]["system"]
    assert "POLICY" in rec.seen[1]["system"]


def test_handoff_tools_never_reach_the_environment(stub_tools):
    rec = Recorder({
        "triage": [call("transfer_to_booking", cid="h1", reason="wants to cancel")],
        "booking": [call("get_reservation_details", cid="e1", reservation_id="ABC123")],
    })
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec)
    out, state = desk.generate_next_message(user("cancel ABC123"), start(desk))
    assert [c.name for c in out.tool_calls] == ["get_reservation_details"]
    assert state.active == "booking"
    info = out.raw_data[DESK_KEY]
    assert info["agent"] == "booking"
    assert info["handoffs"] == [{"from": "triage", "to": "booking", "reason": "wants to cancel",
                                 "tool": "transfer_to_booking", "tool_call_id": "h1"}]
    # the handoff stays in the desk's own history, answered by the desk
    internal = [m for m in state.messages if isinstance(m, ToolMessage) and m.id == "h1"]
    assert len(internal) == 1 and "Transferred" in internal[0].content


def test_calls_sent_with_a_handoff_are_dropped(stub_tools):
    mixed = AssistantMessage(role="assistant", content=None, cost=0.0, tool_calls=[
        ToolCall(id="x1", name="get_user_details", arguments={}),
        ToolCall(id="x2", name="transfer_to_refunds", arguments={"reason": "money"}),
    ])
    rec = Recorder({"triage": [mixed], "refunds": [say("Hello from refunds.")]})
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec)
    out, _ = desk.generate_next_message(user(), start(desk))
    assert out.tool_calls is None and out.content == "Hello from refunds."
    info = out.raw_data[DESK_KEY]
    assert [d["name"] for d in info["dropped_tool_calls"]] == ["get_user_details"]
    assert info["handoffs"][0]["to"] == "refunds"


def test_environment_tool_outside_the_agents_subset_is_blocked(stub_tools):
    rec = Recorder({"faq": [call("cancel_reservation", cid="b1", reservation_id="ABC123"), say("I cannot do that.")],
                    "triage": [call("transfer_to_faq", reason="question")]})
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec)
    out, _ = desk.generate_next_message(user(), start(desk))
    assert out.tool_calls is None
    assert out.raw_data[DESK_KEY]["blocked_tool_calls"][0]["name"] == "cancel_reservation"


def test_blocked_calls_are_stripped_and_allowed_ones_kept(stub_tools):
    mixed = AssistantMessage(role="assistant", content=None, cost=0.0, tool_calls=[
        ToolCall(id="k1", name="get_user_details", arguments={}),
        ToolCall(id="k2", name="send_certificate", arguments={}),
    ])
    desk = AirlineDesk(stub_tools, "POLICY", responder=Recorder({"triage": [mixed]}))
    out, _ = desk.generate_next_message(user(), start(desk))
    assert [c.name for c in out.tool_calls] == ["get_user_details"]


def test_environment_transfer_to_human_passes_through(stub_tools):
    desk = AirlineDesk(stub_tools, "POLICY",
                       responder=Recorder({"triage": [call("transfer_to_human_agents", summary="wants a human")]}))
    out, state = desk.generate_next_message(user("human please"), start(desk))
    assert [c.name for c in out.tool_calls] == ["transfer_to_human_agents"]
    assert out.raw_data[DESK_KEY]["handoffs"] == []
    assert state.active == "triage"


def test_handoff_to_an_agent_not_allowed_is_refused(stub_tools):
    rec = Recorder({"faq": [call("transfer_to_booking", reason="skip triage"), say("Back to you.")]})
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec)
    state = start(desk)
    state.active = "faq"
    out, state = desk.generate_next_message(user(), state)
    info = out.raw_data[DESK_KEY]
    assert info["handoffs"] == [] and info["refused_handoffs"][0]["to"] == "booking"
    assert state.active == "faq"


def test_handoff_cap_closes_handoffs_then_falls_back(stub_tools):
    def ping_pong(agent_id, tools):
        target = "booking" if agent_id == "triage" else "triage"
        return call(f"transfer_to_{target}", reason="loop")

    rec = Recorder(default=ping_pong)
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec, config={"agent.max_handoffs_per_turn": 3})
    out, _ = desk.generate_next_message(user(), start(desk))
    info = out.raw_data[DESK_KEY]
    assert len(info["handoffs"]) == 3
    assert info["handoff_cap_reached"] and info["fallback"]
    assert out.content == FALLBACK_TEXT and out.tool_calls is None
    assert len(rec.seen) == 4  # 3 handoffs, then 1 attempt with handoffs closed (refused), then fallback
    assert not any(n.startswith("transfer_to_") and n != "transfer_to_human_agents" for n in rec.seen[3]["tools"])


def test_cap_reached_agent_can_still_answer(stub_tools):
    rec = Recorder({"triage": [call("transfer_to_booking", reason="x")], "booking": [say("Answer without handoffs.")]})
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec, config={"agent.max_handoffs_per_turn": 1})
    out, _ = desk.generate_next_message(user(), start(desk))
    assert out.content == "Answer without handoffs."
    assert out.raw_data[DESK_KEY]["handoff_cap_reached"] and not out.raw_data[DESK_KEY]["fallback"]


def test_cost_and_usage_are_summed_and_unknown_stays_unknown(stub_tools):
    rec = Recorder({"triage": [call("transfer_to_booking", cost=0.25, reason="x")], "booking": [say("ok", cost=0.5)]})
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec)
    out, _ = desk.generate_next_message(user(), start(desk))
    assert out.cost == pytest.approx(0.75)
    assert out.usage == {"prompt_tokens": 20, "completion_tokens": 4}
    assert len(out.raw_data[DESK_KEY]["calls"]) == 2

    unknown = say("ok", cost=None)
    unknown.usage = None
    rec2 = Recorder({"triage": [call("transfer_to_booking", reason="x")], "booking": [unknown]})
    desk2 = AirlineDesk(stub_tools, "POLICY", responder=rec2)
    out2, _ = desk2.generate_next_message(user(), start(desk2))
    assert out2.cost is None and out2.usage is None


def test_resume_picks_up_the_active_agent(stub_tools):
    rec = Recorder({"triage": [call("transfer_to_services", reason="bags")], "services": [say("Bags.")]})
    desk = AirlineDesk(stub_tools, "POLICY", responder=rec)
    out, state = desk.generate_next_message(user("bags"), start(desk))
    visible = [m for m in state.messages if not (isinstance(m, ToolMessage) or
                                                 (isinstance(m, AssistantMessage) and m.tool_calls and
                                                  m.tool_calls[0].name.startswith("transfer_to_")))]
    assert desk.get_init_state(visible).active == "services"
    assert desk.get_init_state([]).active == "triage"


def test_tool_multi_result_is_appended(stub_tools):
    from tau2.data_model.message import MultiToolMessage

    desk = AirlineDesk(stub_tools, "POLICY", responder=Recorder({"triage": [say("done")]}))
    state = start(desk)
    multi = MultiToolMessage(role="tool", tool_messages=[
        ToolMessage(id="a", role="tool", content="1", requestor="assistant"),
        ToolMessage(id="b", role="tool", content="2", requestor="assistant")])
    _, state = desk.generate_next_message(multi, state)
    assert [m.id for m in state.messages if isinstance(m, ToolMessage)] == ["a", "b"]


def test_roster_must_match_the_environment(stub_tools):
    with pytest.raises(ConfigError, match="does not have"):
        AirlineDesk(stub_tools[:3], "POLICY")
    clash = {"agents": {"human_agents": {"tools": ["calculate"]}, "a": {"handoffs": ["human_agents"]}},
             "entry": "a"}
    with pytest.raises(ConfigError, match="clash"):
        AirlineDesk(stub_tools, "POLICY", config={"handoffs": clash, "prompts.a": "A.", "prompts.human_agents": "H."})


def test_system_prompt_layout(stub_tools):
    desk = AirlineDesk(stub_tools, "THE POLICY TEXT")
    prompt = desk.system_prompts["refunds"]
    assert prompt.index("<instructions>") < prompt.index("Refunds and Compensation Agent") < prompt.index("<policy>")
    assert "transfer_to_faq" in prompt and "transfer_to_triage" in prompt and "transfer_to_booking" not in prompt
    assert prompt.rstrip().endswith("THE POLICY TEXT\n</policy>")


def test_llm_responder_uses_tau2_generate_with_the_agents_tools(stub_tools, monkeypatch):
    import tau2.utils.llm_utils as llm_utils

    seen = {}

    def fake_generate(model, messages, tools=None, call_name=None, **kwargs):
        seen.update(model=model, tools=[t.openai_schema["function"]["name"] for t in tools], call_name=call_name,
                    kwargs=kwargs, system=messages[0].content)
        return say("hello from the model", cost=0.002)

    monkeypatch.setattr(llm_utils, "generate", fake_generate)
    desk = AirlineDesk(stub_tools, "POLICY", llm="openai/any-model", llm_args={"temperature": 0.7},
                       config={"agent.temperature": 0.1})
    out, _ = desk.generate_next_message(user(), start(desk))
    assert out.content == "hello from the model"
    assert seen["model"] == "openai/any-model"
    assert seen["kwargs"] == {"temperature": 0.1}
    assert seen["tools"] == [t.name for t in desk.tools_for("triage")]
    assert seen["call_name"] == "airline_desk_triage"
    assert out.raw_data[DESK_KEY]["calls"][0]["transport"] == "litellm"


def test_desk_tools_work_through_tau2_generate(stub_tools, monkeypatch):
    """The real generate() accepts the desk's duck-typed tools; LiteLLM itself is stubbed."""
    import litellm

    import tau2.utils.llm_utils as llm_utils

    captured = {}

    def fake_completion(model, messages, tools=None, tool_choice=None, **kwargs):
        captured["tools"] = tools
        return litellm.ModelResponse(model="gpt-4o-mini", choices=[{
            "index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": "ok"}}],
            usage={"prompt_tokens": 5, "completion_tokens": 1, "total_tokens": 6})

    monkeypatch.setattr(llm_utils, "completion", fake_completion)
    desk = AirlineDesk(stub_tools, "POLICY", llm="openai/gpt-4o-mini")
    out, _ = desk.generate_next_message(user(), start(desk))
    assert out.content == "ok"
    assert [t["function"]["name"] for t in captured["tools"]] == [t.name for t in desk.tools_for("triage")]
