"""DeskProduct behind the product boundary: config, agents, handoff events, refusals, usage.

Scripted runs go through the real tau2 airline environment and grader; the one
LLM-route test swaps the provider for an in-process fake. Nothing calls a
model or needs a key. Tests that run tasks skip without the pinned tau2 data.
"""

from __future__ import annotations

import json
import shutil

import pytest

from improveloop import Limits, ModelRoute, OutcomeState, RunRecord, RunRequest, StopReason, load_levers
from improveloop.grading import validate
from improveloop.loop import load_project

from tau2_baseline import data
from tau2_baseline.product import Tau2Product

from airline_desk.config import PRODUCT_ROOT, resolve_config
from airline_desk.product import DeskProduct, desk_usage

pinned = pytest.mark.skipif(not data.tau2_installed() or bool(data.problems(data.locate())),
                            reason="needs tau2 and the pinned data (make setup-tau2)")

DESK = ModelRoute(role="agent", transport="scripted", model="scripted/desk")
USER = ModelRoute(role="user", transport="scripted", model="scripted/user")
PIN = "openai/gpt-4.1-2025-04-14"
WEAK = {"prompts.triage": "triage_seeded_misroute.md"}
FIXED = {"prompts.triage": "triage_seeded_fixed.md"}
DESK_AGENTS = ["triage", "flight_info", "booking", "services", "refunds", "faq"]


@pytest.fixture(scope="module")
def product():
    return DeskProduct()


@pytest.fixture(scope="module")
def scenarios(product):
    return {s.id: s for s in product.scenarios()}


def request(scenarios, task, *, routes=(DESK, USER), config=None, run_id=None, **kw):
    return RunRequest(run_id=run_id or f"desk-{task}", scenario=scenarios[f"tau2-airline/{task}"], routes=routes,
                      config=config or {}, **kw)


def checks(record):
    return {c.name: c.result for c in record.product_checks}


@pytest.fixture(scope="module")
def runs(product, scenarios):
    import tau2.utils.llm_utils as llm_utils

    def refuse(*a, **k):
        raise AssertionError("a model call was attempted")

    saved, llm_utils.completion = llm_utils.completion, refuse
    try:
        return {name: product.run(request(scenarios, "19", config=config, run_id=f"desk-19-{name}"))
                for name, config in (("weak", WEAK), ("fixed", FIXED))}
    finally:
        llm_utils.completion = saved


# -- the boundary ----------------------------------------------------------------

@pinned
def test_same_scenarios_and_heldout_split_as_the_baseline(product):
    assert product.scenarios() == Tau2Product().scenarios()
    assert {s.split for s in product.scenarios()} == {"dev", "heldout"}


def test_levers_are_the_desk_levers_with_the_user_pinned(product):
    manifest = product.levers()
    assert manifest == load_levers(PRODUCT_ROOT / "levers.yaml") and manifest.product == "airline-desk"
    assert manifest.model_pins == {"user": PIN}
    for path in ("airline_desk/product.py", "airline_desk/project.py", "airline_desk/scripted.py"):
        assert manifest.is_protected(path), path


@pinned
def test_desk_config_reaches_the_desk_and_changes_the_outcome(runs):
    weak, fixed = runs["weak"], runs["fixed"]
    assert weak.config == WEAK and fixed.config == FIXED
    assert checks(weak)["reward"] == "fail" and checks(fixed)["reward"] == "pass"
    assert checks(fixed)["db_match"] == "pass"
    assert weak.start_state.sha256 == fixed.start_state.sha256  # matched starts
    for record in runs.values():
        RunRecord.model_validate_json(record.model_dump_json())


@pinned
def test_every_desk_agent_is_listed_with_the_serving_model(runs):
    for record in runs.values():
        assert [a.agent_id for a in record.agents] == DESK_AGENTS
        assert {a.model for a in record.agents} == {"scripted/desk"}
        assert record.agents[0].role == "Triage Agent"


@pinned
def test_handoffs_become_handoff_events_before_the_message_they_led_to(runs):
    events = runs["fixed"].events
    handoffs = [e for e in events if e.kind == "handoff"]
    assert [(e.actor, e.data["to"]) for e in handoffs] == [("triage", "booking")]
    first_booking = next(e for e in events if e.actor == "booking")
    assert handoffs[0].seq < first_booking.seq and first_booking.kind == "tool_call"
    assert any(e.kind == "tool_call" and e.content == "cancel_reservation" and e.actor == "booking" for e in events)
    results = [e for e in events if e.kind == "tool_result"]
    assert results and all(e.data["to"] == "booking" for e in results)  # results go to the agent that called
    assert all(not e.data.get("model_call") for e in events if e.kind == "message")  # scripted: no model call
    assert runs["fixed"].history("booking")


@pinned
def test_the_seeded_loop_is_visible_in_the_weak_record(runs):
    events = runs["weak"].events
    path = [e.data["to"] for e in events if e.kind == "handoff"]
    assert path[:4] == ["refunds", "triage", "refunds", "triage"]
    assert not any(e.kind == "tool_call" and e.content == "cancel_reservation" for e in events)


@pinned
def test_scripted_usage_is_a_known_zero(runs):
    for record in runs.values():
        usage = {u.role: u for u in record.usage}
        assert usage["agent"].calls == 0 and usage["agent"].cost_usd == 0.0
        assert usage["user"].calls == 0 and usage["user"].cost_usd == 0.0


# -- refusals before any model call ------------------------------------------------

BAD_ROSTER = {"version": 1, "entry": "triage",
              "agents": {"triage": {"title": "Triage", "tools": ["fly_the_plane"], "handoffs": []}}}


@pinned
@pytest.mark.parametrize("change, message", [
    ({"config": {"not.a.lever": 1}}, "unknown config keys"),
    ({"config": {"prompts.triage": "no_such_prompt.md"}}, "prompt file not found"),
    ({"config": {"agent.max_handoffs_per_turn": 0}}, "max_handoffs_per_turn"),
    ({"config": {"handoffs": BAD_ROSTER}}, "does not have"),
    ({"routes": (ModelRoute(role="agent", transport="scripted", model="scripted/oracle"), USER)}, "scripted/desk"),
    ({"routes": (DESK, ModelRoute(role="user", transport="api", model="openai/gpt-4o"))}, "pinned"),
    ({"routes": (DESK,)}, "no route"),
])
def test_setup_problems_are_refused_before_any_model_call(product, scenarios, no_model_calls, change, message):
    record = product.run(request(scenarios, "19", **change))
    assert record.stop_reason == StopReason.refused_before_start
    assert record.outcome_state == OutcomeState.invalid_setup
    assert message in record.events[0].content, record.events[0].content
    listed = [a.agent_id for a in record.agents]
    assert listed == (["triage"] if "handoffs" in change.get("config", {}) else DESK_AGENTS)  # unresolvable: default desk


@pinned
@pytest.mark.parametrize("model", ["openai/gpt-4.1-mini", "ollama/some-local-model"])
def test_semantic_grader_never_judges_its_own_or_an_unknown_family(product, scenarios, no_model_calls, model,
                                                                   monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-not-used")
    routes = (ModelRoute(role="agent", transport="api", model=model, options={"api_base": "http://localhost:1"}), USER)
    record = DeskProduct(check_keys=False).run(request(scenarios, "11", routes=routes))  # task 11 has a fact
    assert record.stop_reason == StopReason.refused_before_start
    assert "same or an unknown family" in record.events[0].content


@pinned
def test_a_roster_variant_changes_the_listed_agents(product, scenarios, no_model_calls):
    roster = {"version": 1, "entry": "triage", "agents": {
        "triage": {"title": "Triage Agent", "tools": ["get_user_details"], "handoffs": ["booking"]},
        "booking": {"title": "Booking Agent", "tools": ["cancel_reservation", "get_reservation_details"],
                    "handoffs": ["triage"]}}}
    assert [a.agent_id for a in product._agents(request(scenarios, "19", config={"handoffs": roster}))] == \
        ["triage", "booking"]


# -- usage: every desk call counts, unknown stays unknown ----------------------------

def _desk_message(calls, raws=None):
    from tau2.data_model.message import AssistantMessage

    raw = {"airline_desk": {"agent": "booking", "handoffs": [], "calls": calls}}
    if raws is not None:
        raw["llm_raw"] = raws
    return AssistantMessage(role="assistant", content="ok", raw_data=raw)


def _call(cost, tin=100, tout=10):
    return {"agent": "triage", "model": "m", "transport": "litellm", "cost": cost,
            "usage": None if tin is None else {"prompt_tokens": tin, "completion_tokens": tout}}


def test_desk_usage_counts_every_call_in_a_turn():
    raws = [{"usage": {"cache_read_input_tokens": 5}}] * 3
    msgs = [_desk_message([_call(0.01), _call(0.02)], raws[:2]), _desk_message([_call(0.03)], raws[2:])]
    u = desk_usage(msgs, model="m", scripted=False)
    assert (u.calls, u.input_tokens, u.output_tokens, u.cache_read_tokens) == (3, 300, 30, 15)
    assert u.cost_usd == pytest.approx(0.06)


@pytest.mark.parametrize("bad", [_call(None), _call(0.0), _call(0.01, tin=None)])
def test_desk_usage_keeps_unknown_unknown(bad):
    u = desk_usage([_desk_message([_call(0.01), bad])], model="m", scripted=False)
    assert u.calls == 2
    assert u.cost_usd is None or u.input_tokens is None
    if bad["usage"] is not None:
        assert u.cost_usd is None  # missing cost, or 0.0 for a call that used tokens
    assert u.cache_read_tokens is None  # no raw responses: unknown, not zero


def test_scripted_desk_usage_is_zero():
    u = desk_usage([], model="scripted/desk", scripted=True)
    assert (u.calls, u.cost_usd, u.input_tokens) == (0, 0.0, 0)


def _fake_completion(**kwargs):
    import litellm

    names = [t["function"]["name"] for t in kwargs.get("tools") or []]
    texts = [m.get("content") or "" for m in kwargs["messages"]]
    usage = {"prompt_tokens": 40, "completion_tokens": 8, "total_tokens": 48}
    if "transfer_to_booking" in names and not any("Transferred from" in t for t in texts):
        message = {"role": "assistant", "content": None, "tool_calls": [{
            "id": f"t{len(texts)}", "type": "function",
            "function": {"name": "transfer_to_booking", "arguments": json.dumps({"reason": "a booking"})}}]}
    elif names:  # a desk agent
        message = {"role": "assistant", "content": "Could you tell me your user id?"}
    else:  # the user simulator: ask once, then end
        message = {"role": "assistant", "content": "###STOP###" if len(texts) > 4 else "I want to book a flight."}
    return litellm.ModelResponse(model="fake-unpriced-model", usage=usage,
                                 choices=[{"index": 0, "finish_reason": "stop", "message": message}])


@pinned
def test_llm_route_counts_calls_inside_a_turn_and_keeps_unpriced_cost_unknown(scenarios, monkeypatch):
    import tau2.utils.llm_utils as llm_utils

    monkeypatch.setenv("OPENAI_API_KEY", "test-not-used")
    monkeypatch.setattr(llm_utils, "completion", _fake_completion)
    routes = (ModelRoute(role="agent", transport="api", model="openai/gpt-4.1-mini"),
              ModelRoute(role="user", transport="api", model=PIN))
    record = DeskProduct().run(request(scenarios, "8", routes=routes, config={"agent.temperature": 0.2},
                                       limits=Limits(max_steps=12)))
    assert record.stop_reason in (StopReason.completed, StopReason.step_limit), record.events[0].content
    usage = {u.role: u for u in record.usage}
    replies = [e for e in record.events if e.kind == "message" and e.actor in DESK_AGENTS and e.data.get("model_call")]
    assert usage["agent"].calls > len(replies)  # the handoff call is counted too
    assert usage["agent"].input_tokens == 40 * usage["agent"].calls
    assert usage["agent"].cost_usd is None  # unpriced, not free
    assert {a.model for a in record.agents} == {"openai/gpt-4.1-mini"}
    assert [(e.actor, e.data["to"]) for e in record.events if e.kind == "handoff"][0] == ("triage", "booking")


# -- revision and project ------------------------------------------------------------

def test_revision_covers_prompts_and_rosters(tmp_path):
    root = tmp_path / "desk"
    shutil.copytree(PRODUCT_ROOT, root, ignore=shutil.ignore_patterns("__pycache__", "tests", "*.egg-info"))
    before = DeskProduct(root=root).revision()
    (root / "prompts" / "triage.md").write_text("changed")
    after_prompt = DeskProduct(root=root).revision()
    (root / "handoffs_hub.yaml").write_text("changed: true\n")
    assert len({before, after_prompt, DeskProduct(root=root).revision()}) == 3


@pinned
def test_project_plugs_into_the_loop():
    project = load_project("airline_desk.project")
    assert isinstance(project.product, DeskProduct)
    assert [g.name for g in project.graders] == ["product:reward", "product:db_match"]
    assert project.source_dir == PRODUCT_ROOT
    scenario = next(s for s in project.product.scenarios() if s.id == "tau2-airline/19")
    ok = RunRequest(run_id="r", scenario=scenario, routes=(DESK, USER))
    assert validate(project.product, [ok], project.graders, roles=project.roles) == []
    no_agent = RunRequest(run_id="r", scenario=scenario, routes=(USER,))
    assert validate(project.product, [no_agent], project.graders, roles=project.roles)


def test_every_lever_config_key_is_accepted_by_the_desk():
    keys = {k for lever in load_levers(PRODUCT_ROOT / "levers.yaml").levers for k in lever.config_keys}
    assert {f"prompts.{a}" for a in resolve_config().roster.agents} <= keys
