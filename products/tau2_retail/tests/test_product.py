"""Contract checks for the retail adapter with scripted routes: no model call, no key."""

import pytest
from conftest import PRODUCT_ROOT, needs_tau2

from improveloop import (Event, Limits, ModelRoute, OutcomeState, RunRecord, RunRequest, StopReason,
                         canonical_sha256)
from improveloop.grading import validate

pytestmark = needs_tau2

USER = ModelRoute(role="user", transport="scripted", model="scripted/user")


def agent(script="oracle"):
    return ModelRoute(role="agent", transport="scripted", model=f"scripted/{script}")


@pytest.fixture(scope="module")
def product():
    from tau2_retail import RetailProduct

    return RetailProduct()


@pytest.fixture(scope="module")
def scenarios(product):
    return {s.id: s for s in product.scenarios()}


def run(product, scenarios, task, *, routes=None, **kw):
    from tau2_retail.product import scenario_id

    req = RunRequest(run_id=f"t-{task}-{kw.pop('tag', 'x')}", scenario=scenarios[scenario_id(task)],
                     routes=routes or (agent(), USER), seed=0, **kw)
    record = product.run(req)
    RunRecord.model_validate(record.model_dump(mode="json"))  # round-trips the frozen schema
    return record


def checks(record):
    return {c.name: c.result for c in record.product_checks}


def test_levers_load_and_protect_graders_and_data(product):
    manifest = product.levers()
    assert manifest.check_change(["tau2_retail/prompts/agent_system.md"]) == []
    assert manifest.check_change(["tau2_retail/project.py"])  # graders
    assert manifest.check_change(["tau2_retail/data.py"])     # dataset pins
    assert manifest.model_pins["user"] == "openai/gpt-4.1-2025-04-14"


def test_scenarios_have_ids_versions_splits_and_families(product, scenarios):
    assert len(scenarios) == 114
    splits = {s.split for s in scenarios.values()}
    assert splits == {"dev", "heldout"}
    assert all(any(t.startswith("family:") for t in s.tags) for s in scenarios.values())


def test_oracle_passes_and_noop_fails(product, scenarios, no_model_calls):
    good = run(product, scenarios, "0", tag="oracle")
    bad = run(product, scenarios, "0", routes=(agent("noop"), USER), tag="noop")
    assert good.stop_reason is StopReason.completed and good.evidence_complete
    assert checks(good)["reward"] == "pass" and checks(good)["db_match"] == "pass"
    assert checks(bad)["reward"] == "fail"
    assert good.config_sha256 == canonical_sha256({})
    assert [e.seq for e in good.events] == list(range(len(good.events)))
    assert "retail/db.json" in (good.start_state.ref or "")
    assert good.start_state.sha256 == bad.start_state.sha256


def test_scripted_usage_is_known(product, scenarios, no_model_calls):
    record = run(product, scenarios, "24", tag="usage")
    agent_usage = next(u for u in record.usage if u.role == "agent")
    assert agent_usage.cost_usd == 0.0


def test_tiny_step_limit_is_censored(product, scenarios, no_model_calls):
    record = run(product, scenarios, "2", limits=Limits(max_steps=2), tag="steps")
    assert record.stop_reason is StopReason.step_limit
    assert record.outcome_state is OutcomeState.censored


def test_missing_key_is_refused_before_start(product, scenarios, no_keys, no_model_calls):
    api = ModelRoute(role="agent", transport="api", model="anthropic/claude-haiku-5-5")
    record = run(product, scenarios, "0", routes=(api, USER), tag="nokey")
    assert record.stop_reason is StopReason.refused_before_start


def test_airline_scenario_is_refused(product, no_model_calls):
    from improveloop import ScenarioRef

    req = RunRequest(run_id="t-airline", scenario=ScenarioRef(id="tau2-airline/8", version=1), routes=(agent(), USER))
    assert product.run(req).stop_reason is StopReason.refused_before_start


def test_forced_crash_is_an_error_record(product, scenarios, monkeypatch, no_model_calls):
    def boom(*a, **k):
        raise RuntimeError("forced crash")

    monkeypatch.setattr(type(product), "_build_orchestrator", boom)
    record = run(product, scenarios, "0", tag="crash")
    assert record.stop_reason is StopReason.error
    assert not record.evidence_complete


def test_project_validates_a_scripted_request(product, scenarios):
    from tau2_retail.project import project

    proj = project()
    assert proj.source_dir == PRODUCT_ROOT
    req = RunRequest(run_id="v", scenario=scenarios["tau2-retail/0"], routes=(agent(), USER))
    assert validate(proj.product, [req], proj.graders, roles=proj.roles) == []


def test_catalogue_invariant_fails_on_a_product_edit(product, scenarios, no_model_calls):
    from tau2_retail.project import catalogue_changes

    record = run(product, scenarios, "0", tag="inv")
    assert list(catalogue_changes(record)) == []
    events = list(record.events) + [Event(seq=len(record.events), actor="environment", kind="state_change",
                                          content="1 record(s) changed",
                                          data={"changes": [{"op": "update", "path": "products/123"}]})]
    tampered = record.model_copy(update={"events": tuple(events)})
    found = list(catalogue_changes(tampered))
    assert len(found) == 1 and found[0].seq == len(record.events)
