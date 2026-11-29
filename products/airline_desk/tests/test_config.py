"""Every config key takes effect, and bad config is refused before any model call."""

from __future__ import annotations

import json

import pytest

from airline_desk import AirlineDesk, ConfigError, create_airline_desk, resolve_config
from airline_desk.config import PROMPTS_DIR


def test_default_config_reads_prompt_files():
    cfg = resolve_config()
    assert cfg.prompts["triage"] == (PROMPTS_DIR / "triage.md").read_text().strip()
    assert cfg.prompt_sources["booking"] == "booking.md"
    assert cfg.roster.entry == "triage"
    assert set(cfg.roster.agents) == {"triage", "flight_info", "booking", "services", "refunds", "faq"}
    assert cfg.max_handoffs_per_turn == 4


def test_prompt_override_by_file_and_inline(stub_tools):
    by_file = AirlineDesk(stub_tools, "POLICY", config={"prompts.triage": "triage_seeded_misroute.md"})
    assert (PROMPTS_DIR / "triage_seeded_misroute.md").read_text().strip() in by_file.system_prompts["triage"]
    inline = AirlineDesk(stub_tools, "POLICY", config={"prompts.refunds": "Only say hello."})
    assert "Only say hello." in inline.system_prompts["refunds"]
    assert inline.config.prompt_sources["refunds"] == "inline"
    default = AirlineDesk(stub_tools, "POLICY")
    assert default.system_prompts["refunds"] != inline.system_prompts["refunds"]
    assert default.system_prompts["triage"] == inline.system_prompts["triage"]


def test_shared_prompt_override_reaches_every_agent(stub_tools):
    desk = AirlineDesk(stub_tools, "POLICY", config={"prompts.shared": "SHARED-MARKER"})
    assert all("SHARED-MARKER" in p for p in desk.system_prompts.values())


def test_values_with_paths_are_never_read_as_files():
    cfg = resolve_config({"prompts.faq": "../levers.yaml"})
    assert cfg.prompts["faq"] == "../levers.yaml"
    assert cfg.prompt_sources["faq"] == "inline"


def test_nested_and_flat_config_are_equal():
    nested = resolve_config({"prompts": {"triage": "triage_seeded_fixed.md"}, "agent": {"temperature": 0.2}})
    flat = resolve_config({"prompts.triage": "triage_seeded_fixed.md", "agent.temperature": 0.2})
    assert nested.fingerprint() == flat.fingerprint()
    assert nested.fingerprint() != resolve_config().fingerprint()


@pytest.mark.parametrize("config, message", [
    ({"prompts.nobody": "x"}, "unknown config keys"),
    ({"model.desk": "x"}, "unknown config keys"),
    ({"prompts.triage": "missing_file.md"}, "not found"),
    ({"handoffs": "missing.yaml"}, "not found"),
    ({"handoffs": "../handoffs.yaml"}, "file name"),
    ({"agent.temperature": "hot"}, "number"),
    ({"agent.max_output_tokens": 0}, "positive"),
    ({"agent.max_handoffs_per_turn": 0}, "positive"),
    ({"tools.descriptions": "missing.yaml"}, "not found"),
    ({"tools.descriptions": {"cancel_reservation": 3}}, "text or a mapping"),
])
def test_bad_config_is_refused(config, message):
    with pytest.raises(ConfigError, match=message):
        resolve_config(config)


def test_alternate_handoff_file_changes_the_graph(stub_tools):
    hub = AirlineDesk(stub_tools, "POLICY", config={"handoffs": "handoffs_hub.yaml"})
    default = AirlineDesk(stub_tools, "POLICY")
    assert [t.name for t in hub.tools_for("booking") if t.is_handoff] == ["transfer_to_triage"]
    assert len([t for t in default.tools_for("booking") if t.is_handoff]) == 3


def test_inline_roster_is_validated():
    roster = {"entry": "a", "agents": {"a": {"tools": [], "handoffs": ["b"]}}}
    with pytest.raises(ConfigError, match="unknown agent"):
        resolve_config({"handoffs": roster})
    with pytest.raises(ConfigError, match="itself"):
        resolve_config({"handoffs": {"agents": {"a": {"handoffs": ["a"]}}}})
    with pytest.raises(ConfigError, match="entry"):
        resolve_config({"handoffs": {"entry": "z", "agents": {"a": {}}}})


def test_model_settings_reach_the_model_args(stub_tools):
    desk = AirlineDesk(stub_tools, "POLICY", llm="openai/some-model", llm_args={"temperature": 0.9, "seed": 1},
                       config={"agent.temperature": 0.0, "agent.max_output_tokens": 256})
    assert desk.model_args == {"temperature": 0.0, "seed": 1, "max_tokens": 256}
    plain = AirlineDesk(stub_tools, "POLICY", llm="openai/some-model", llm_args={"temperature": 0.9})
    assert plain.model_args == {"temperature": 0.9}


def test_tool_description_overrides(stub_tools):
    desk = AirlineDesk(stub_tools, "POLICY", config={"tools.descriptions": {
        "cancel_reservation": {"description": "NEW DESC", "parameters": {"reservation_id": "NEW ARG"}},
        "transfer_to_booking": "HANDOFF DESC",
    }})
    cancel = next(t for t in desk.tools_for("booking") if t.name == "cancel_reservation").openai_schema["function"]
    assert cancel["description"] == "NEW DESC"
    assert cancel["parameters"]["properties"]["reservation_id"]["description"] == "NEW ARG"
    handoff = next(t for t in desk.tools_for("triage") if t.name == "transfer_to_booking").openai_schema
    assert handoff["function"]["description"] == "HANDOFF DESC"
    original = next(t for t in stub_tools if t.name == "cancel_reservation").openai_schema
    assert original["function"]["description"] != "NEW DESC"


def test_tool_description_file(stub_tools):
    desk = AirlineDesk(stub_tools, "POLICY", config={"tools.descriptions": "example.yaml"})
    cancel = next(t for t in desk.tools_for("booking") if t.name == "cancel_reservation").openai_schema
    assert cancel["function"]["description"].startswith("Cancel the whole reservation and refund")


def test_tool_description_for_unknown_tool_or_argument_is_refused(stub_tools):
    with pytest.raises(ConfigError, match="unknown tools"):
        AirlineDesk(stub_tools, "POLICY", config={"tools.descriptions": {"fly_plane": "x"}})
    with pytest.raises(ConfigError, match="no argument"):
        AirlineDesk(stub_tools, "POLICY", config={"tools.descriptions": {
            "cancel_reservation": {"parameters": {"nope": "x"}}}})


def test_factory_config_sources_and_precedence(stub_tools, tmp_path, monkeypatch):
    path = tmp_path / "desk.yaml"
    path.write_text("prompts:\n  faq: FROM-ENV\n  booking: FROM-ENV\n  refunds: FROM-ENV\n")
    monkeypatch.setenv("AIRLINE_DESK_CONFIG", str(path))
    desk = create_airline_desk(
        stub_tools, "POLICY", llm="scripted",
        llm_args={"temperature": 0.5, "desk_config": {"prompts.booking": "FROM-ARGS", "prompts.refunds": "FROM-ARGS"}},
        config={"prompts": {"refunds": "FROM-KWARG"}},
    )
    assert desk.config.prompts["faq"] == "FROM-ENV"
    assert desk.config.prompts["booking"] == "FROM-ARGS"
    assert desk.config.prompts["refunds"] == "FROM-KWARG"
    assert "desk_config" not in desk.llm_args
    assert desk.llm_args == {"temperature": 0.5}


def test_factory_accepts_desk_config_as_json_text(stub_tools, monkeypatch):
    monkeypatch.delenv("AIRLINE_DESK_CONFIG", raising=False)
    desk = create_airline_desk(stub_tools, "POLICY", llm="scripted",
                               llm_args={"desk_config": json.dumps({"agent.max_handoffs_per_turn": 2})})
    assert desk.config.max_handoffs_per_turn == 2
