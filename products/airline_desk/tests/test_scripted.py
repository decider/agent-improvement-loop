"""Scripted mode: routing follows the prompt, replies are deterministic, nothing reaches a model."""

from __future__ import annotations

import pytest

from tau2.data_model.message import AssistantMessage, UserMessage

from airline_desk import DESK_KEY, AirlineDesk, resolve_config
from airline_desk.scripted import route, routing_rules
from airline_desk.scripted_user import ScriptedUser, script_for


def target_for(prompt_file: str, text: str) -> str | None:
    rules = routing_rules(resolve_config({"prompts.triage": prompt_file}).prompts["triage"])
    hit = route(rules, [UserMessage(role="user", content=text)])
    return hit[0] if hit else None


CANCEL = "Please cancel reservation Z7GOZK, I want a refund."


@pytest.mark.parametrize("prompt_file, expected", [
    ("triage.md", "transfer_to_booking"),
    ("triage_seeded_misroute.md", "transfer_to_refunds"),
    ("triage_seeded_fixed.md", "transfer_to_booking"),
    ("triage_seeded_placebo.md", "transfer_to_refunds"),
])
def test_cancellation_routing_per_triage_variant(prompt_file, expected):
    assert target_for(prompt_file, CANCEL) == expected


def test_placebo_routes_exactly_like_the_seeded_failure():
    misroute = routing_rules(resolve_config({"prompts.triage": "triage_seeded_misroute.md"}).prompts["triage"])
    placebo = routing_rules(resolve_config({"prompts.triage": "triage_seeded_placebo.md"}).prompts["triage"])
    assert misroute == placebo


@pytest.mark.parametrize("prompt_file", ["triage.md", "triage_seeded_misroute.md", "triage_seeded_fixed.md",
                                         "triage_seeded_placebo.md"])
def test_non_cancellation_routing_is_the_same_in_every_variant(prompt_file):
    assert target_for(prompt_file, "Change the passenger name on 3RK2T9") == "transfer_to_services"
    assert target_for(prompt_file, "I want to speak to a supervisor") == "transfer_to_human_agents"
    assert target_for(prompt_file, "hello there") is None


def _run_turns(desk: AirlineDesk, lines: list[str]) -> list[AssistantMessage]:
    state = desk.get_init_state([AssistantMessage(role="assistant", content="Hi! How can I help you today?")])
    out = []
    for line in lines:
        msg, state = desk.generate_next_message(UserMessage(role="user", content=line), state)
        out.append(msg)
    return out


def _fingerprint(messages: list[AssistantMessage]) -> list:
    return [(m.content, [(c.id, c.name, c.arguments) for c in m.tool_calls or []], m.raw_data, m.cost)
            for m in messages]


def test_scripted_desk_is_deterministic_and_free(stub_tools, no_model_calls):
    lines = ["I need to cancel reservation Z7GOZK, user olivia_gonzalez_2305.", "yes"]
    a = _run_turns(AirlineDesk(stub_tools, "POLICY", llm="scripted"), lines)
    b = _run_turns(AirlineDesk(stub_tools, "POLICY", llm="scripted"), lines)
    assert _fingerprint(a) == _fingerprint(b)
    assert all(m.cost == 0.0 for m in a)
    assert a[0].raw_data[DESK_KEY]["handoffs"][0]["to"] == "booking"
    assert a[0].tool_calls[0].name == "get_reservation_details"
    assert all(c["transport"] == "scripted" for m in a for c in m.raw_data[DESK_KEY]["calls"])


def test_scripted_mode_is_selected_by_the_model_string(stub_tools):
    from airline_desk.desk import llm_responder
    from airline_desk.scripted import scripted_responder

    assert AirlineDesk(stub_tools, "P", llm="scripted").responder is scripted_responder
    assert AirlineDesk(stub_tools, "P", llm="scripted/desk").responder is scripted_responder
    assert AirlineDesk(stub_tools, "P", llm="openai/x").responder is llm_responder


def test_scripted_misroute_loops_until_the_cap(stub_tools, no_model_calls):
    desk = AirlineDesk(stub_tools, "POLICY", llm="scripted", config={"prompts.triage": "triage_seeded_misroute.md"})
    out = _run_turns(desk, ["Please cancel reservation Z7GOZK."])[0]
    info = out.raw_data[DESK_KEY]
    assert [h["to"] for h in info["handoffs"]] == ["refunds", "triage", "refunds", "triage"]
    assert info["handoff_cap_reached"] and out.tool_calls is None


def test_scripted_user_says_its_lines_then_stops():
    lines = script_for("... olivia_gonzalez_2305 ... crazy half-day trip to Texas ...")
    assert len(lines) == 2
    user = ScriptedUser(instructions="olivia_gonzalez_2305 / crazy half-day trip to Texas")
    state = user.get_init_state()
    said = []
    for _ in range(3):
        msg, state = user.generate_next_message(AssistantMessage(role="assistant", content="ok"), state)
        said.append(msg.content)
    assert said[:2] == lines and ScriptedUser.is_stop(UserMessage(role="user", content=said[2]))
    assert script_for("an unknown task") == []


def test_confirm_script_answers_yes_or_no_questions_and_says_lines_otherwise():
    user = ScriptedUser(instructions="none")
    user.lines, user.confirm = ["first", "second"], "Yes."
    state = user.get_init_state()
    said = []
    for agent_text in ["Hi", "Do you want X? Please answer yes or no.", "What else?", "Shall I? yes or no", "ok"]:
        msg, state = user.generate_next_message(AssistantMessage(role="assistant", content=agent_text), state)
        said.append(msg.content)
    assert said[:4] == ["first", "Yes.", "second", "Yes."]
    assert ScriptedUser.is_stop(UserMessage(role="user", content=said[4]))


def test_each_user_script_matches_only_its_own_task():
    from tau2.data_model.tasks import Task

    from tau2_baseline import data

    if data.problems(data.locate()):
        pytest.skip("needs the pinned tau2 data")
    from airline_desk.scripted_user import find_script, load_user_scripts

    rendered = {t["id"]: str(Task.model_validate(t).user_scenario) for t in data.read_tasks(data.locate())}
    scripted = {s["task"] for s in load_user_scripts()}
    assert len(scripted) >= 10
    for tid, text in rendered.items():
        script = find_script(text)
        assert (script["task"] if script else None) == (tid if tid in scripted else None), tid


SEEDED_TASKS = {"19", "29", "39", "42"}


def test_only_cancellation_lines_say_cancel():
    """The seeded and fixed triage prompts differ only on 'cancel'; other tasks must not say it."""
    from airline_desk.scripted_user import load_user_scripts

    for script in load_user_scripts():
        says_cancel = any("cancel" in line.lower() for line in script["lines"])
        assert says_cancel == (script["task"] in SEEDED_TASKS), script["task"]


def test_a_specialist_hands_a_part_it_cannot_do_to_a_colleague_who_can(stub_tools, no_model_calls):
    """Booking has no bag tool; with flights done and bags pending it hands off to services."""
    desk = AirlineDesk(stub_tools, "POLICY", llm="scripted")
    state = desk.get_init_state([AssistantMessage(role="assistant", content="Hi!")])
    state.active = "booking"
    from tau2.data_model.message import ToolCall, ToolMessage

    line = ("I want to change my flights on reservation ABC123 to economy: HAT001 on 2024-05-01. I also want "
            "2 checked bags in total, 0 of them paid. Please pay with gift_card_1.")
    done = [AssistantMessage(role="assistant", content=None, tool_calls=[
        ToolCall(id="u1", name="update_reservation_flights", arguments={"reservation_id": "ABC123"})]),
        ToolMessage(id="u1", role="tool", content="{}", requestor="assistant")]
    state.messages.append(UserMessage(role="user", content=line))
    state.messages.extend(done)
    out, _ = desk.generate_next_message(None, state)
    info = out.raw_data[DESK_KEY]
    assert info["handoffs"][0]["from"] == "booking" and info["handoffs"][0]["to"] == "services"
    assert out.tool_calls[0].name == "get_reservation_details"
