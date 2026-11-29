import socket
import sys
import types

import pytest

from improveloop import ModelRoute
from improveloop.models import (CallUsage, Generation, ModelCallFailed, ModelClient, ModelRefusal, Price, PriceTable,
                                UsageLedger, generate)


@pytest.fixture(autouse=True)
def no_network(monkeypatch):
    def refuse(*a, **k):
        raise AssertionError("tests must not open network connections")
    monkeypatch.setattr(socket, "create_connection", refuse)
    monkeypatch.setattr(socket.socket, "connect", refuse)


@pytest.fixture
def ledger(tmp_path):
    return UsageLedger(tmp_path / "usage.jsonl")


def scripted(responses, role="product.agent", **opts):
    return ModelRoute(role=role, transport="scripted", model="scripted-agent", options={"responses": responses, **opts})


USER = [{"role": "user", "content": "please refund order 7"}]


# -- scripted -------------------------------------------------------------

def test_scripted_returns_text_tools_and_known_zero_cost(ledger):
    route = scripted([{"text": "Looking it up.", "tool_calls": [{"name": "lookup", "arguments": {"id": 7}}],
                       "usage": {"input_tokens": 10, "output_tokens": 4}}])
    gen = generate(route, USER, ledger=ledger)
    assert isinstance(gen, Generation)
    assert gen.text == "Looking it up." and gen.model_served == "scripted-agent"
    assert gen.tool_calls[0].name == "lookup" and gen.tool_calls[0].arguments == {"id": 7}
    assert gen.usage == CallUsage(calls=1, input_tokens=10, output_tokens=4, cost_usd=0.0)
    [receipt] = ledger.receipts()
    assert receipt.status == "ok" and receipt.receipt_id == gen.receipt_id and receipt.usage.cost_usd == 0.0


def test_scripted_unobserved_tokens_are_none_not_zero(ledger):
    gen = generate(scripted([{"text": "hi"}]), USER, ledger=ledger)
    assert gen.usage.input_tokens is None and gen.usage.output_tokens is None and gen.usage.cache_read_tokens is None


def test_scripted_is_deterministic_by_match_and_turn(ledger):
    route = scripted([
        {"match": "refund", "turn": 1, "text": "second turn refund"},
        {"match": "refund", "text": "first refund"},
        {"text": "default"},
    ])
    assert generate(route, USER, ledger=ledger).text == "first refund"
    assert generate(route, USER, ledger=ledger).text == "first refund"
    later = [*USER, {"role": "assistant", "content": "x"}, {"role": "user", "content": "refund still?"}]
    assert generate(route, later, ledger=ledger).text == "second turn refund"
    assert generate(route, [{"role": "user", "content": "hello"}], ledger=ledger).text == "default"


def test_scripted_no_match_is_a_zero_call_refusal(ledger):
    with pytest.raises(ModelRefusal) as err:
        generate(scripted([{"match": "never", "text": "x"}]), USER, ledger=ledger)
    assert err.value.code == "script_no_match"
    assert ledger.receipts()[0].usage.calls == 0


def test_scripted_from_file_and_response_format(ledger, tmp_path):
    script = tmp_path / "s.yaml"
    script.write_text('entries:\n  - text: \'{"verdict": "pass"}\'\n')
    route = ModelRoute(role="judge", transport="scripted", model="scripted-judge", options={"script": str(script)})
    gen = generate(route, USER, response_format={"type": "object"}, ledger=ledger)
    assert gen.parsed == {"verdict": "pass"}


def test_ledger_is_required():
    with pytest.raises(TypeError):
        generate(scripted([{"text": "hi"}]), USER)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        ModelClient(None)  # type: ignore[arg-type]


# -- input limit ----------------------------------------------------------

def test_over_limit_refuses_with_zero_calls_and_does_not_trim(ledger):
    calls = []

    class Spy:
        def call(self, route, request):
            calls.append(request)
            raise AssertionError("must not be called")

    client = ModelClient(ledger, transports={"scripted": Spy()})
    long = [{"role": "user", "content": "x" * 400}]
    with pytest.raises(ModelRefusal) as err:
        client.generate(scripted([{"text": "hi"}], input_limit=50), long)
    assert err.value.code == "input_over_limit" and calls == []
    [receipt] = ledger.receipts()
    assert receipt.status == "refused" and receipt.usage.calls == 0 and receipt.usage.cost_usd == 0.0
    assert receipt.input_count.status == "over_limit" and receipt.input_count.tokens > 50
    assert receipt.input_count.method == "estimate"
    assert long[0]["content"] == "x" * 400


def test_under_limit_proceeds_and_records_count(ledger):
    gen = generate(scripted([{"text": "ok"}], input_limit=10_000), USER, ledger=ledger)
    assert gen.text == "ok"
    assert ledger.receipts()[0].input_count.status == "accepted"


def test_count_failure_refuses_with_zero_calls(ledger, monkeypatch):
    monkeypatch.setitem(sys.modules, "litellm", None)  # import fails
    route = ModelRoute(role="product.agent", transport="api", model="anthropic/claude-test", options={"input_limit": 100})
    with pytest.raises(ModelRefusal) as err:
        generate(route, USER, ledger=ledger)
    assert err.value.code == "count_failed"
    r = ledger.receipts()[0]
    assert r.usage.calls == 0 and r.input_count.status == "failed" and r.input_count.tokens is None


# -- LiteLLM (mocked) -----------------------------------------------------

def fake_litellm(monkeypatch, response=None, error=None, count=42):
    seen = {}

    def completion(**kwargs):
        seen["completion"] = kwargs
        if error:
            raise error
        return response

    def token_counter(**kwargs):
        seen["count"] = kwargs
        return count

    module = types.SimpleNamespace(completion=completion, token_counter=token_counter)
    monkeypatch.setitem(sys.modules, "litellm", module)
    return seen


def api_response(model="claude-test-20990101", usage=None, tool_args='{"id": 7}'):
    return {
        "model": model,
        "choices": [{"finish_reason": "tool_calls", "message": {
            "content": "Checking.",
            "tool_calls": [{"id": "t1", "function": {"name": "lookup", "arguments": tool_args}}]}}],
        "usage": usage if usage is not None else {
            "prompt_tokens": 1000, "completion_tokens": 200, "cache_read_input_tokens": 600,
            "cache_creation_input_tokens": 100},
    }


PRICES = PriceTable({"anthropic/claude-test-20990101": Price(input=3, output=15, cache_read=0.3, cache_write=3.75)})


def test_api_call_maps_response_usage_and_cost(ledger, monkeypatch):
    seen = fake_litellm(monkeypatch, api_response())
    route = ModelRoute(role="product.agent", transport="api", model="anthropic/claude-test",
                       options={"max_tokens": 256, "temperature": 0, "timeout_s": 30})
    tools = [{"type": "function", "function": {"name": "lookup", "parameters": {"type": "object"}}}]
    gen = generate(route, USER, tools=tools, ledger=ledger, prices=PRICES)
    kwargs = seen["completion"]
    assert kwargs["model"] == "anthropic/claude-test" and kwargs["max_tokens"] == 256
    assert kwargs["timeout"] == 30 and kwargs["tools"] == tools
    assert gen.model_served == "claude-test-20990101"
    assert gen.tool_calls[0].arguments == {"id": 7} and gen.finish_reason == "tool_calls"
    assert (gen.usage.input_tokens, gen.usage.output_tokens, gen.usage.cache_read_tokens,
            gen.usage.cache_write_tokens) == (1000, 200, 600, 100)
    expected = (1000 * 3 + 200 * 15 + 600 * (0.3 - 3) + 100 * (3.75 - 3)) / 1e6
    assert gen.usage.cost_usd == pytest.approx(expected)


def test_api_unreported_lanes_stay_none_and_cost_is_none(ledger, monkeypatch):
    fake_litellm(monkeypatch, api_response(usage={"prompt_tokens": 10}))
    route = ModelRoute(role="product.agent", transport="api", model="anthropic/claude-test")
    gen = generate(route, USER, ledger=ledger, prices=PRICES)
    assert gen.usage.output_tokens is None and gen.usage.cache_read_tokens is None
    assert gen.usage.cost_usd is None


def test_unpriced_model_cost_is_none(ledger, monkeypatch):
    fake_litellm(monkeypatch, api_response(model="unlisted-model"))
    gen = generate(ModelRoute(role="product.agent", transport="api", model="x/unlisted-model"), USER,
                   ledger=ledger, prices=PRICES)
    assert gen.usage.input_tokens == 1000 and gen.usage.cost_usd is None


def test_bad_tool_arguments_are_kept_raw(ledger, monkeypatch):
    fake_litellm(monkeypatch, api_response(tool_args="{not json"))
    gen = generate(ModelRoute(role="product.agent", transport="api", model="anthropic/claude-test"), USER, ledger=ledger)
    assert gen.tool_calls[0].arguments is None and gen.tool_calls[0].raw_arguments == "{not json"


def test_provider_count_used_for_api_limit(ledger, monkeypatch):
    seen = fake_litellm(monkeypatch, api_response(), count=5000)
    route = ModelRoute(role="product.agent", transport="api", model="anthropic/claude-test", options={"input_limit": 4000})
    with pytest.raises(ModelRefusal):
        generate(route, USER, ledger=ledger)
    assert "completion" not in seen and seen["count"]["model"] == "anthropic/claude-test"
    assert ledger.receipts()[0].input_count.method == "litellm"


def test_provider_error_is_receipted_with_unknown_usage(ledger, monkeypatch):
    fake_litellm(monkeypatch, error=RuntimeError("rate limited"))
    with pytest.raises(ModelCallFailed) as err:
        generate(ModelRoute(role="product.agent", transport="api", model="anthropic/claude-test"), USER, ledger=ledger)
    r = ledger.receipts()[0]
    assert err.value.receipt == r
    assert r.status == "error" and "rate limited" in r.error
    assert r.usage == CallUsage()  # everything unknown, nothing zero


def test_missing_litellm_is_a_zero_call_refusal(ledger, monkeypatch):
    monkeypatch.setitem(sys.modules, "litellm", None)
    with pytest.raises(ModelRefusal) as err:
        generate(ModelRoute(role="product.agent", transport="api", model="anthropic/claude-test"), USER, ledger=ledger)
    assert err.value.code == "transport_unavailable" and ledger.receipts()[0].usage.calls == 0


def test_local_transport_passes_api_base(ledger, monkeypatch):
    seen = fake_litellm(monkeypatch, api_response(model="llama3", usage={"prompt_tokens": 5, "completion_tokens": 2}))
    route = ModelRoute(role="product.user", transport="local", model="ollama/llama3",
                       options={"api_base": "http://127.0.0.1:11434"})
    prices = PriceTable({"ollama/llama3": Price(input=0, output=0)})
    gen = generate(route, USER, ledger=ledger, prices=prices)
    assert seen["completion"]["api_base"] == "http://127.0.0.1:11434"
    assert gen.usage.cost_usd == 0.0  # zero-rate model; unknown cache lanes do not matter


def test_bare_schema_response_format_is_wrapped(ledger, monkeypatch):
    seen = fake_litellm(monkeypatch, api_response())
    generate(ModelRoute(role="judge", transport="api", model="anthropic/claude-test"), USER,
             response_format={"type": "object", "properties": {}}, ledger=ledger)
    rf = seen["completion"]["response_format"]
    assert rf["type"] == "json_schema" and rf["json_schema"]["schema"]["type"] == "object"


def test_invalid_direct_route_is_refused_and_receipted(ledger):
    bad = ModelRoute(role="judge", transport="scripted", model="scripted-x", options={"bogus": 1})
    with pytest.raises(ModelRefusal) as err:
        generate(bad, USER, ledger=ledger)
    assert err.value.code == "invalid_route" and len(ledger.receipts()) == 1


def test_client_looks_up_roles_and_adds_tags(ledger):
    from improveloop.models import parse_routes
    table = parse_routes({"version": 1, "routes": {"judge": {"transport": "scripted", "model": "scripted-j",
                                                             "options": {"responses": [{"text": "ok"}]}}}})
    client = ModelClient(ledger, routes=table, tags={"run_id": "r1"})
    client.generate("judge", USER, tags={"step": "3"})
    assert ledger.receipts()[0].tags == {"run_id": "r1", "step": "3"}


def test_receipts_hold_no_message_content(ledger):
    generate(scripted([{"text": "ok"}]), [{"role": "user", "content": "secret-content-123"}], ledger=ledger)
    assert "secret-content-123" not in ledger.path.read_text()
