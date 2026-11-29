import pytest

from improveloop import ModelRoute, RunRequest, ScenarioRef
from improveloop.families import family_of
from improveloop.models import RouteError, judge_route_allowed, judge_route_refusal, load_routes, parse_routes, route_options

GOOD = """
version: 1
roles: [product.triage]
routes:
  product.agent:
    transport: api
    model: anthropic/claude-test
    options: {max_tokens: 512, input_limit: 1000}
  product.triage:
    transport: local
    model: ollama/llama3
  judge:
    transport: scripted
    model: scripted-judge
    options: {script: judge.yaml}
  reviewer:
    transport: cli
    model: gpt-test
    options: {tool: codex}
"""


def test_routes_file_loads_and_resolves_script_paths(tmp_path):
    path = tmp_path / "routes.yaml"
    path.write_text(GOOD)
    table = load_routes(path)
    assert [r.role for r in table.routes] == ["judge", "product.agent", "product.triage", "reviewer"]
    assert table.get("product.agent").options["input_limit"] == 1000
    assert table.get("judge").options["script"] == str(tmp_path / "judge.yaml")
    # The table feeds a RunRequest directly.
    req = RunRequest(run_id="r", scenario=ScenarioRef(id="s", version=1), routes=table.routes)
    assert len(req.routes) == 4


def _one(role="judge", **body):
    route = {"transport": "scripted", "model": "scripted-x", "options": {"responses": [{"text": "ok"}]}, **body}
    return {"version": 1, "routes": {role: route}}


def test_unknown_role_is_refused():
    with pytest.raises(RouteError, match="unknown role 'jduge'"):
        parse_routes(_one(role="jduge"))


def test_declared_role_is_accepted_and_bad_role_names_refused():
    assert "product.desk" in parse_routes({**_one(role="product.desk"), "roles": ["product.desk"]})
    with pytest.raises(RouteError, match="bad role names"):
        parse_routes({**_one(), "roles": ["Product Desk"]})


def test_unknown_transport_is_refused():
    with pytest.raises(RouteError, match="transport"):
        parse_routes(_one(transport="carrier-pigeon"))


def test_unknown_option_is_refused():
    with pytest.raises(RouteError, match="bad options"):
        parse_routes(_one(options={"responses": [{"text": "ok"}], "temprature": 0}))


def test_unknown_top_level_key_and_version_are_refused():
    with pytest.raises(RouteError, match="top-level"):
        parse_routes({**_one(), "extra": 1})
    with pytest.raises(RouteError, match="version"):
        parse_routes({**_one(), "version": 2})


def test_local_needs_a_local_model_and_api_refuses_one():
    with pytest.raises(RouteError, match="local model needs"):
        parse_routes(_one(transport="local", model="anthropic/claude-test", options={}))
    parse_routes(_one(transport="local", model="openai/my-model", options={"api_base": "http://127.0.0.1:8000"}))
    with pytest.raises(RouteError, match="use transport 'local'"):
        parse_routes(_one(transport="api", model="ollama/llama3", options={}))


def test_cli_tool_comes_from_family_or_must_be_given():
    route = ModelRoute(role="judge", transport="cli", model="claude-test")
    route_options(route)
    with pytest.raises(RouteError, match="options.tool"):
        route_options(ModelRoute(role="judge", transport="cli", model="mystery-model"))


def test_scripted_needs_exactly_one_source():
    with pytest.raises(RouteError):
        parse_routes(_one(options={}))


def test_duplicate_role_refused():
    from improveloop.models import RouteTable
    r = ModelRoute(role="judge", transport="scripted", model="scripted-x", options={"responses": [{"text": "a"}]})
    with pytest.raises(RouteError, match="two routes"):
        RouteTable([r, r])


@pytest.mark.parametrize("judge,generator,allowed", [
    ("openai/gpt-test", "anthropic/claude-test", True),
    ("anthropic/claude-other", "claude-test", False),          # same family
    ("mystery-model", "claude-test", False),                   # unknown judge
    ("openai/gpt-test", "mystery-model", False),               # unknown generator
    ("openai/gpt-test", None, False),
    ("scripted-judge", "ollama/llama3", True),
])
def test_judge_route_allowed(judge, generator, allowed):
    route = ModelRoute(role="judge", transport="api", model=judge)
    assert judge_route_allowed(route, generator) is allowed
    assert (judge_route_refusal(judge, generator) is None) is allowed


@pytest.mark.parametrize("model,family", [
    ("bedrock/anthropic.claude-x", "anthropic"),
    ("ollama/gemma2", "google"),
    ("ollama/codellama", "meta"),
    ("ollama/phi3", "microsoft"),
    ("ollama/qwq", "qwen"),
    ("cohere/command-r", "cohere"),
    ("ollama/devstral", "mistral"),
])
def test_extended_family_rows(model, family):
    assert family_of(model) == family
