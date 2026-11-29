"""End-to-end runs through the real tau2 airline environment, orchestrator and graders.

Scripted participants make no model call; the one LLM-route test replaces the
provider with an in-process fake, so nothing here costs money or needs a key.
"""

import pytest
from conftest import needs_tau2

from improveloop import Limits, ModelRoute, OutcomeState, RunRecord, RunRequest, StopReason
from improveloop.store import Store
from tau2_baseline import Tau2Product
from tau2_baseline.product import scenario_id

pytestmark = needs_tau2

USER = ModelRoute(role="user", transport="scripted", model="scripted/user")
PIN = "openai/gpt-4.1-2025-04-14"


def agent(script="oracle"):
    return ModelRoute(role="agent", transport="scripted", model=f"scripted/{script}")


@pytest.fixture(scope="module")
def product():
    return Tau2Product()


@pytest.fixture(scope="module")
def scenarios(product):
    return {s.id: s for s in product.scenarios()}


def request(scenarios, task, *, routes=None, run_id=None, **kw):
    return RunRequest(run_id=run_id or f"t-{task}", scenario=scenarios[scenario_id(task)],
                      routes=routes or (agent(), USER), **kw)


def checks(record):
    return {c.name: c.result for c in record.product_checks}


@pytest.fixture(scope="module")
def oracle_records(product, scenarios):
    import litellm
    import tau2.utils.llm_utils as llm_utils

    def refuse(*a, **k):
        raise AssertionError("a model call was attempted")

    saved = (litellm.completion, llm_utils.completion)
    litellm.completion = llm_utils.completion = refuse
    try:
        return {t: product.run(request(scenarios, t, seed=0)) for t in ("8", "11")}
    finally:
        litellm.completion, llm_utils.completion = saved


# -- scripted runs ---------------------------------------------------------------

@pytest.mark.parametrize("task", ["8", "11"])
def test_scripted_oracle_runs_end_to_end_for_free(oracle_records, task):
    record = oracle_records[task]
    assert record.stop_reason == StopReason.completed and record.outcome_state == OutcomeState.known
    assert record.evidence_complete and record.missing_evidence == ()
    assert checks(record)["reward"] == "pass" and checks(record)["db_match"] == "pass"
    assert record.agents[0].model == "scripted/oracle"
    assert all(u.calls == 0 and u.cost_usd == 0.0 for u in record.usage)
    assert [e.seq for e in record.events] == list(range(len(record.events)))


def test_record_round_trips_the_schema_and_the_store(oracle_records, tmp_path):
    record = oracle_records["8"]
    again = RunRecord.model_validate_json(record.model_dump_json())
    assert again.record_sha256() == record.record_sha256()
    store = Store(tmp_path)
    store.put_record(record)
    assert store.get_record(record.run_id).record_sha256() == record.record_sha256()


def test_state_change_is_recorded_and_large_states_are_hashed(oracle_records):
    record = oracle_records["8"]  # books a reservation
    change = [e for e in record.events if e.kind == "state_change"]
    assert len(change) == 1 and change[0].actor == "environment"
    paths = [c["path"] for c in change[0].data["changes"]]
    assert any(p.startswith("reservations/") for p in paths)
    assert record.start_state.sha256 != record.end_state.sha256
    assert change[0].data["start_sha256"] == record.start_state.sha256
    assert change[0].data["end_sha256"] == record.end_state.sha256
    assert record.start_state.data is None and record.start_state.ref


def test_tool_calls_and_results_pair_up(oracle_records):
    events = oracle_records["8"].events
    calls = [e.data["call_id"] for e in events if e.kind == "tool_call"]
    results = [e.data["call_id"] for e in events if e.kind == "tool_result"]
    assert calls and calls == results
    assert oracle_records["8"].history("agent")  # agent sends and receives events


def test_noop_agent_fails_a_task_that_needs_a_booking(product, scenarios, no_model_calls):
    record = product.run(request(scenarios, "8", routes=(agent("noop"), USER)))
    assert record.stop_reason == StopReason.completed
    assert checks(record)["db_match"] == "fail" and checks(record)["reward"] == "fail"


def test_small_states_are_kept_inline(scenarios, no_model_calls):
    record = Tau2Product(inline_state_limit=10**9).run(request(scenarios, "0"))
    assert record.start_state.data is not None and record.end_state.data is not None


# -- limits are censored, not failed --------------------------------------------------

def test_step_limit_is_censored(product, scenarios, no_model_calls):
    record = product.run(request(scenarios, "8", limits=Limits(max_steps=3)))
    assert record.stop_reason == StopReason.step_limit and record.outcome_state == OutcomeState.censored
    assert checks(record) and set(checks(record).values()) == {"inconclusive"}


def test_time_limit_is_censored(product, scenarios, no_model_calls):
    record = product.run(request(scenarios, "8", limits=Limits(timeout_s=1e-6)))
    assert record.stop_reason == StopReason.time_limit


def test_cost_limit_stops_the_run(product, scenarios, no_model_calls, monkeypatch):
    import tau2_baseline.convert as convert

    monkeypatch.setattr(convert, "known_cost", lambda messages: (5.0, False))
    record = product.run(request(scenarios, "8", limits=Limits(max_cost_usd=1.0)))
    assert record.stop_reason == StopReason.cost_limit and record.evidence_complete


def test_unknown_cost_under_a_cost_limit_stops_and_says_so(product, scenarios, no_model_calls, monkeypatch):
    import tau2_baseline.convert as convert

    monkeypatch.setattr(convert, "known_cost", lambda messages: (0.0, True))
    record = product.run(request(scenarios, "8", limits=Limits(max_cost_usd=1.0)))
    assert record.stop_reason == StopReason.cost_limit
    assert any("cost was unknown" in m for m in record.missing_evidence)


# -- failures return records, never raise ------------------------------------------

def test_crash_mid_run_returns_an_error_record(product, scenarios, no_model_calls, monkeypatch):
    from tau2.orchestrator.orchestrator import Orchestrator

    def boom(self):
        raise RuntimeError("simulated provider outage")

    monkeypatch.setattr(Orchestrator, "step", boom)
    record = product.run(request(scenarios, "8"))
    assert record.stop_reason == StopReason.error and record.outcome_state == OutcomeState.unknown
    assert not record.evidence_complete
    assert any(e.kind == "error" and "simulated provider outage" in e.content for e in record.events)
    assert record.product_checks == ()


def test_grading_failure_keeps_the_conversation(product, scenarios, no_model_calls, monkeypatch):
    import tau2.runner.simulation as simulation

    def broken(**kwargs):
        raise RuntimeError("grader broke")

    monkeypatch.setattr(simulation, "evaluate_simulation", broken)
    record = product.run(request(scenarios, "8"))
    assert record.stop_reason == StopReason.completed and record.product_checks == ()
    assert any("grading failed" in m for m in record.missing_evidence)
    assert any(e.kind == "tool_call" for e in record.events)


@pytest.mark.parametrize("change, message", [
    ({"routes": (ModelRoute(role="agent", transport="api", model="anthropic/claude-haiku-4-5"), USER)}, "ANTHROPIC_API_KEY"),
    ({"config": {"agent.temperature": "hot"}}, "agent.temperature"),
    ({"config": {"user.temperature": 0.1}}, "not a lever"),
    ({"routes": (agent(), ModelRoute(role="user", transport="api", model="openai/gpt-4o"))}, "pinned"),
])
def test_setup_problems_are_refused_before_any_model_call(product, scenarios, no_model_calls, no_keys, change, message):
    record = product.run(request(scenarios, "8", **change))
    assert record.stop_reason == StopReason.refused_before_start
    assert record.outcome_state == OutcomeState.invalid_setup
    assert message in record.events[0].content and not record.evidence_complete


def test_unknown_scenario_or_version_is_refused(product, scenarios, no_model_calls):
    bad_id = scenarios[scenario_id("8")].model_copy(update={"id": "tau2-airline/999"})
    bad_version = scenarios[scenario_id("8")].model_copy(update={"version": 2})
    for scenario in (bad_id, bad_version):
        record = product.run(RunRequest(run_id="bad", scenario=scenario, routes=(agent(), USER)))
        assert record.stop_reason == StopReason.refused_before_start


def test_all_scripted_runs_cannot_use_the_model_grader(scenarios, no_model_calls):
    record = Tau2Product(communicate_scorer="semantic").run(request(scenarios, "11"))
    assert record.stop_reason == StopReason.refused_before_start


def test_missing_grader_key_is_refused_when_a_task_needs_it(scenarios, no_model_calls, no_keys, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-not-used")
    routes = (ModelRoute(role="agent", transport="api", model="anthropic/claude-haiku-4-5"), USER)
    record = Tau2Product().run(request(scenarios, "11", routes=routes))  # task 11 has a fact to communicate
    assert record.stop_reason == StopReason.refused_before_start
    assert "communicate grader" in record.events[0].content


# -- an LLM route with an in-process fake provider -------------------------------

def fake_completion(**kwargs):
    import litellm

    texts = [m.get("content") or "" for m in kwargs["messages"]]
    if kwargs.get("tools"):  # the agent
        content = "Could you tell me your user id?"
    else:  # the user simulator: answer once, then end
        content = "###STOP###" if any("user id" in t for t in texts[-1:]) and len(texts) > 4 else "I want to book a flight."
    return litellm.ModelResponse(
        model="fake-unpriced-model",
        choices=[{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
        usage={"prompt_tokens": 40, "completion_tokens": 8, "total_tokens": 48},
    )


def test_llm_route_records_calls_and_keeps_unpriced_cost_unknown(scenarios, monkeypatch):
    import tau2.utils.llm_utils as llm_utils

    monkeypatch.setenv("OPENAI_API_KEY", "test-not-used")
    monkeypatch.setattr(llm_utils, "completion", fake_completion)
    routes = (ModelRoute(role="agent", transport="api", model="openai/gpt-4.1-mini"),
              ModelRoute(role="user", transport="api", model=PIN))
    record = Tau2Product().run(request(scenarios, "8", routes=routes, seed=1,
                                       config={"agent.temperature": 0.2}, limits=Limits(max_steps=12)))
    assert record.stop_reason in (StopReason.completed, StopReason.step_limit)
    usage = {u.role: u for u in record.usage}
    assert usage["agent"].calls >= 1 and usage["agent"].input_tokens == 40 * usage["agent"].calls
    assert usage["agent"].cost_usd is None  # LiteLLM could not price it; 0.0 would be a lie
    assert usage["user"].calls >= 1 and usage["user"].model == PIN
    assert any(e.data.get("model_call") for e in record.events if e.kind == "message")
    assert "communicate_grader" not in usage  # task 8 has no fact to communicate


def test_semantic_grader_never_judges_its_own_family(scenarios, no_model_calls, no_keys, monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-not-used")
    routes = (ModelRoute(role="agent", transport="api", model="openai/gpt-4.1-mini"), USER)
    record = Tau2Product().run(request(scenarios, "11", routes=routes))  # task 11 has a fact to communicate
    assert record.stop_reason == StopReason.refused_before_start
    assert "same or an unknown family" in record.events[0].content
