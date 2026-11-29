import json
import subprocess

import pytest

from improveloop import ModelRoute
from improveloop.models import ModelCallFailed, ModelRefusal, Price, PriceTable, UsageLedger, generate
from improveloop.models import cli as cli_mod

CLAUDE_OUT = json.dumps({
    "type": "result", "subtype": "success", "is_error": False, "result": "Done.", "num_turns": 1,
    "usage": {"input_tokens": 10, "cache_creation_input_tokens": 20, "cache_read_input_tokens": 70, "output_tokens": 5},
    "modelUsage": {"claude-test-20990101": {"inputTokens": 10}}, "total_cost_usd": 0.5,
})
CODEX_OUT = "\n".join(json.dumps(e) for e in [
    {"type": "thread.started"},
    {"type": "item.completed", "item": {"type": "agent_message", "text": '{"ok": true}'}},
    {"type": "turn.completed", "usage": {"input_tokens": 100, "cached_input_tokens": 40, "output_tokens": 9}},
])

MESSAGES = [{"role": "system", "content": "Be brief."}, {"role": "user", "content": "Say done."}]


@pytest.fixture
def ledger(tmp_path):
    return UsageLedger(tmp_path / "usage.jsonl")


@pytest.fixture
def stub(monkeypatch):
    seen = {"calls": []}

    def run(cmd, **kwargs):
        seen["calls"].append({"cmd": cmd, **kwargs})
        system_file = next((cmd[i + 1] for i, a in enumerate(cmd) if a == "--system-prompt-file"), None)
        if system_file:
            with open(system_file, encoding="utf-8") as fh:
                seen["system"] = fh.read()
        out = seen.get("stdout", CLAUDE_OUT)
        return subprocess.CompletedProcess(cmd, seen.get("returncode", 0), stdout=out, stderr="boom")

    monkeypatch.setattr(cli_mod.subprocess, "run", run)
    monkeypatch.delenv(cli_mod.ENABLE_ENV, raising=False)
    return seen


CLAUDE = ModelRoute(role="reviewer", transport="cli", model="anthropic/claude-test")
CODEX = ModelRoute(role="reviewer", transport="cli", model="openai/gpt-test", options={"effort": "low"})


def test_cli_is_off_by_default(ledger, stub):
    with pytest.raises(ModelRefusal) as err:
        generate(CLAUDE, MESSAGES, ledger=ledger)
    assert err.value.code == "cli_disabled" and stub["calls"] == []
    assert ledger.receipts()[0].usage.calls == 0


def test_cli_env_switch_enables(ledger, stub, monkeypatch):
    monkeypatch.setenv(cli_mod.ENABLE_ENV, "1")
    assert generate(CLAUDE, MESSAGES, ledger=ledger).text == "Done."


def test_claude_command_usage_and_privacy(ledger, stub):
    prices = PriceTable({"claude-test-20990101": Price(input=1, output=5, cache_read=0.1, cache_write=1.25)})
    gen = generate(CLAUDE, MESSAGES, ledger=ledger, prices=prices, allow_cli=True)
    call = stub["calls"][0]
    cmd = call["cmd"]
    assert cmd[:2] == ["claude", "-p"] and "--output-format" in cmd and cmd[cmd.index("--model") + 1] == "claude-test"
    assert "--tools" in cmd and "--no-session-persistence" in cmd
    assert call["input"] == "Say done."                      # prompt on stdin
    assert "Be brief." not in " ".join(cmd) and stub["system"] == "Be brief."  # system text via a private file
    assert gen.model_served == "claude-test-20990101"
    assert gen.usage.calls is None                           # an invocation may make several requests
    assert (gen.usage.input_tokens, gen.usage.cache_read_tokens, gen.usage.cache_write_tokens,
            gen.usage.output_tokens) == (100, 70, 20, 5)
    assert gen.usage.cost_usd == pytest.approx((100 * 1 + 70 * (0.1 - 1) + 20 * (1.25 - 1) + 5 * 5) / 1e6)
    receipt = ledger.receipts()[0]
    assert receipt.detail["cli_quoted_cost_usd"] == 0.5 and receipt.usage.cost_usd != 0.5


def test_claude_schema_goes_to_json_schema_flag(ledger, stub):
    stub["stdout"] = json.dumps({"type": "result", "subtype": "success", "result": "",
                                 "structured_output": {"ok": True}, "usage": {}})
    gen = generate(CLAUDE, MESSAGES, response_format={"type": "object"}, ledger=ledger, allow_cli=True)
    cmd = stub["calls"][0]["cmd"]
    assert json.loads(cmd[cmd.index("--json-schema") + 1]) == {"type": "object"}
    assert gen.parsed == {"ok": True}
    assert gen.usage.input_tokens is None and gen.usage.cost_usd is None


def test_codex_command_and_usage(ledger, stub):
    stub["stdout"] = CODEX_OUT
    gen = generate(CODEX, MESSAGES, response_format={"type": "object"}, ledger=ledger, allow_cli=True)
    call = stub["calls"][0]
    cmd = call["cmd"]
    assert cmd[:3] == ["codex", "exec", "--json"] and cmd[-1] == "-" and "--output-schema" in cmd
    assert 'model_reasoning_effort="low"' in cmd and cmd[cmd.index("--model") + 1] == "gpt-test"
    assert call["input"] == "Be brief.\n\nSay done."
    assert gen.parsed == {"ok": True} and gen.model_served is None
    assert (gen.usage.input_tokens, gen.usage.cache_read_tokens, gen.usage.output_tokens) == (100, 40, 9)
    assert gen.usage.cache_write_tokens is None and gen.usage.cost_usd is None  # served model unknown


def test_cli_nonzero_exit_is_an_error_receipt(ledger, stub):
    stub["returncode"] = 2
    with pytest.raises(ModelCallFailed):
        generate(CLAUDE, MESSAGES, ledger=ledger, allow_cli=True)
    r = ledger.receipts()[0]
    assert r.status == "error" and r.error_type == "cli_failed" and r.usage.calls is None


def test_cli_failed_envelope_is_an_error(ledger, stub):
    stub["stdout"] = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True})
    with pytest.raises(ModelCallFailed):
        generate(CLAUDE, MESSAGES, ledger=ledger, allow_cli=True)


def test_cli_missing_binary_is_a_zero_call_refusal(ledger, monkeypatch):
    def run(cmd, **kwargs):
        raise FileNotFoundError(cmd[0])
    monkeypatch.setattr(cli_mod.subprocess, "run", run)
    with pytest.raises(ModelRefusal) as err:
        generate(CLAUDE, MESSAGES, ledger=ledger, allow_cli=True)
    assert err.value.code == "transport_unavailable"


def test_cli_refuses_function_tools(ledger, stub):
    tools = [{"type": "function", "function": {"name": "t", "parameters": {}}}]
    with pytest.raises(ModelRefusal) as err:
        generate(CLAUDE, MESSAGES, tools=tools, ledger=ledger, allow_cli=True)
    assert err.value.code == "tools_unsupported" and stub["calls"] == []


def test_multi_turn_prompt_is_a_labelled_transcript():
    system, prompt = cli_mod.render_prompt([
        {"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}])
    assert system == "" and prompt == "USER:\na\n\nASSISTANT:\nb\n\nUSER:\nc"
