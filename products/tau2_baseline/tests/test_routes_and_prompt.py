import pytest
from conftest import needs_tau2

from improveloop import ModelRoute
from tau2_baseline.agent import TemplateError, check_template, render
from tau2_baseline.routes import SetupRefusal, check_config, plan_routes
from tau2_baseline.scripted import opening_line

PIN = "openai/gpt-4.1-2025-04-14"
ALLOWED = {"agent.temperature", "agent.max_tokens", "agent.reasoning_effort"}
SCRIPTED_AGENT = ModelRoute(role="agent", transport="scripted", model="scripted/oracle")
SCRIPTED_USER = ModelRoute(role="user", transport="scripted", model="scripted/user")


def plan(routes, config=None, **kw):
    return plan_routes(routes, config or {}, allowed_config=ALLOWED, pins={"user": PIN}, **kw)


# -- routes ----------------------------------------------------------------------

def test_scripted_routes_need_no_key(no_keys_env):
    plans = plan([SCRIPTED_AGENT, SCRIPTED_USER])
    assert plans["agent"].script == "oracle" and plans["user"].script == "user"


@pytest.fixture
def no_keys_env(monkeypatch):
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_BASE"):
        monkeypatch.delenv(key, raising=False)


@pytest.mark.parametrize("routes, message", [
    ([SCRIPTED_AGENT], "no route"),
    ([SCRIPTED_AGENT, SCRIPTED_USER, ModelRoute(role="judge", transport="scripted", model="scripted/user")], "unknown role"),
    ([SCRIPTED_AGENT, SCRIPTED_AGENT, SCRIPTED_USER], "two routes"),
    ([ModelRoute(role="agent", transport="cli", model="x"), SCRIPTED_USER], "cli"),
    ([ModelRoute(role="agent", transport="scripted", model="scripted/genius"), SCRIPTED_USER], "scripted agent"),
    ([ModelRoute(role="agent", transport="scripted", model="oracle"), SCRIPTED_USER], "scripted agent"),
    ([SCRIPTED_AGENT, ModelRoute(role="user", transport="api", model="openai/gpt-4.1-mini")], "pinned"),
])
def test_bad_routes_are_refused(routes, message):
    with pytest.raises(SetupRefusal, match=message):
        plan(routes, check_keys=False)


@needs_tau2
def test_missing_api_key_is_refused(no_keys_env):
    routes = [ModelRoute(role="agent", transport="api", model="anthropic/claude-haiku-4-5"), SCRIPTED_USER]
    with pytest.raises(SetupRefusal, match="ANTHROPIC_API_KEY"):
        plan(routes)


@needs_tau2
def test_local_route_needs_an_endpoint_not_a_key(no_keys_env):
    bare = [ModelRoute(role="agent", transport="local", model="ollama/qwen3:8b"), SCRIPTED_USER]
    with pytest.raises(SetupRefusal, match="OLLAMA_API_BASE"):
        plan(bare)
    served = [ModelRoute(role="agent", transport="local", model="ollama/qwen3:8b",
                         options={"api_base": "http://localhost:11434"}), SCRIPTED_USER]
    args = plan(served)["agent"].llm_args
    assert args["api_base"] == "http://localhost:11434" and args["api_key"] == "local"


@needs_tau2
def test_lever_values_reach_only_the_agent(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-not-used")
    routes = [ModelRoute(role="agent", transport="api", model="openai/gpt-4.1-mini"),
              ModelRoute(role="user", transport="api", model=PIN)]
    plans = plan(routes, {"agent.temperature": 0.5, "agent.max_tokens": 512})
    assert plans["agent"].llm_args == {"temperature": 0.5, "max_tokens": 512}
    assert plans["user"].llm_args == {"temperature": 0.0}


@pytest.mark.parametrize("config, message", [
    ({"user.temperature": 0.3}, "not a lever"),
    ({"agent.policy": "x"}, "not a lever"),
    ({"agent.temperature": "hot"}, "needs"),
    ({"agent.max_tokens": True}, "needs"),
    ({"agent.temperature": 3}, "between"),
    ({"agent.max_tokens": 0}, "positive"),
])
def test_bad_lever_values_are_refused(config, message):
    with pytest.raises(SetupRefusal, match=message):
        check_config(config, ALLOWED)


def test_lever_keys_must_be_in_the_levers_file():
    with pytest.raises(SetupRefusal, match="not a lever"):
        check_config({"agent.temperature": 0.1}, allowed=set())


# -- prompt template -------------------------------------------------------------

def test_template_needs_exactly_one_policy_placeholder():
    with pytest.raises(TemplateError):
        check_template("no placeholder")
    with pytest.raises(TemplateError):
        check_template("{domain_policy} {domain_policy}")
    assert render("<p>{domain_policy}</p>", "use {braces} freely") == "<p>use {braces} freely</p>"


@needs_tau2
def test_default_template_is_tau2s_own_prompt():
    from conftest import PRODUCT_ROOT
    from tau2.agent.llm_agent import LLMAgent
    from tau2_baseline.agent import load_template

    policy = "# Policy\nNever do {anything} odd."
    builtin = LLMAgent(tools=[], domain_policy=policy, llm="none").system_prompt
    assert render(load_template(PRODUCT_ROOT), policy) == builtin


def test_scripted_user_opens_with_reason_and_known_facts():
    rendered = ("Instructions:\n\tDomain: airline\n\tReason for call:\n\t\tCancel trip ABC.\n\t\tIt is urgent.\n"
                "\tKnown info:\n\t\tYou are Sam.\n\tTask instructions:\n\t\tBe firm.")
    assert opening_line(rendered) == "Cancel trip ABC. It is urgent. You are Sam."
    assert opening_line(None)
