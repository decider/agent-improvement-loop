"""SimulationRun conversion, tested on tau2 objects built in code (no recordings)."""

import pytest
from conftest import needs_tau2

from improveloop import StopReason, canonical_sha256
from tau2_baseline import convert

pytestmark = needs_tau2


@pytest.fixture
def m():
    from tau2.data_model import message, simulation, tasks

    class NS:
        pass

    ns = NS()
    for mod in (message, simulation, tasks):
        for name in dir(mod):
            if not name.startswith("_"):
                setattr(ns, name, getattr(mod, name))
    return ns


def priced(m, role, *, cost, prompt=100, completion=20, raw=None, **kw):
    cls = m.AssistantMessage if role == "assistant" else m.UserMessage
    return cls(role=role, cost=cost, usage={"prompt_tokens": prompt, "completion_tokens": completion},
               raw_data=raw if raw is not None else {"id": "x"}, **kw)


def conversation(m):
    call = m.ToolCall(id="c1", name="get_user_details", arguments={"user_id": "u1"}, requestor="assistant")
    return [
        m.AssistantMessage(role="assistant", content="Hi! How can I help you today?", cost=0.0),  # fixed greeting
        priced(m, "user", cost=0.01, content="Please cancel my trip."),
        priced(m, "assistant", cost=0.02, content=None, tool_calls=[call]),
        m.ToolMessage(id="c1", role="tool", content='{"user_id": "u1"}', requestor="assistant"),
        priced(m, "assistant", cost=0.03, content="Done."),
        priced(m, "user", cost=0.01, content="###STOP###"),
    ]


# -- stop reasons ----------------------------------------------------------------

def test_every_tau2_termination_reason_is_mapped(m):
    for reason in m.TerminationReason:
        assert reason.value in convert.STOP_REASONS, f"unmapped tau2 termination reason {reason.value}"


@pytest.mark.parametrize("reason, expected", [
    ("user_stop", StopReason.completed), ("agent_stop", StopReason.completed),
    ("too_many_errors", StopReason.completed), ("max_steps", StopReason.step_limit),
    ("timeout", StopReason.time_limit), ("user_error", StopReason.error),
    ("infrastructure_error", StopReason.error), ("never_seen_before", StopReason.unknown), (None, StopReason.unknown),
])
def test_stop_reason_mapping(m, reason, expected):
    assert convert.map_stop_reason(reason) == expected


def test_enum_values_map_like_strings_and_cost_stop_wins(m):
    assert convert.map_stop_reason(m.TerminationReason.USER_STOP) == StopReason.completed
    assert convert.map_stop_reason(m.TerminationReason.MAX_STEPS, cost_stop=True) == StopReason.cost_limit


# -- events --------------------------------------------------------------------

def test_events_follow_the_messages(m):
    events = convert.events_from_messages(conversation(m))
    kinds = [(e["actor"], e["kind"]) for e in events]
    assert kinds == [("agent", "message"), ("user", "message"), ("agent", "tool_call"),
                     ("environment", "tool_result"), ("agent", "message"), ("user", "message")]
    assert events[0]["data"] == {"to": "user", "model_call": False}
    assert events[1]["data"]["to"] == "agent" and events[1]["data"]["model_call"] is True
    assert events[2]["data"] == {"to": "environment", "tool": "get_user_details",
                                 "arguments": {"user_id": "u1"}, "call_id": "c1"}
    assert events[3]["data"]["to"] == "agent" and events[3]["data"]["call_id"] == "c1"
    assert events[3]["data"]["error"] is False


def test_text_and_tool_calls_in_one_message_become_message_then_calls(m):
    calls = [m.ToolCall(id=f"c{i}", name="calculate", arguments={"expression": "1+1"}) for i in range(2)]
    msg = m.AssistantMessage(role="assistant", content="Let me check.", tool_calls=calls)
    events = convert.events_from_messages([msg])
    assert [e["kind"] for e in events] == ["message", "tool_call", "tool_call"]


def test_multi_tool_messages_are_flattened_and_empty_messages_kept(m):
    results = [m.ToolMessage(id=f"c{i}", role="tool", content="ok", requestor="assistant", error=i == 1) for i in range(2)]
    multi = m.MultiToolMessage(role="tool", tool_messages=results)
    empty = m.AssistantMessage(role="assistant", content=None)
    events = convert.events_from_messages([multi, empty])
    assert [e["kind"] for e in events] == ["tool_result", "tool_result", "message"]
    assert events[1]["data"]["error"] is True
    assert events[2]["data"]["empty"] is True


# -- product checks ------------------------------------------------------------

def reward_info(m, *, reward=1.0, db=True):
    action = m.Action(action_id="cancel_1", requestor="assistant", name="cancel_reservation", arguments={"reservation_id": "R1"})
    return m.RewardInfo(
        reward=reward,
        db_check=m.DBCheck(db_match=db, db_reward=1.0 if db else 0.0),
        action_checks=[m.ActionCheck(action=action, action_match=db, action_reward=1.0 if db else 0.0)],
        communicate_checks=[m.CommunicateCheck(info="refund", met=True, justification="said it")],
        reward_basis=[m.RewardType.DB, m.RewardType.COMMUNICATE],
    )


def test_completed_runs_get_pass_and_fail(m):
    good = {c.name: c for c in convert.product_checks(reward_info(m), StopReason.completed, scorer="substring")}
    assert good["reward"].result == "pass" and good["db_match"].result == "pass"
    assert good["action:cancel_1"].result == "pass" and "diagnostic" in good["action:cancel_1"].detail
    assert good["communicate:0"].result == "pass" and "substring" in good["communicate:0"].detail
    bad = {c.name: c.result for c in convert.product_checks(reward_info(m, reward=0.0, db=False), StopReason.completed)}
    assert bad["reward"] == "fail" and bad["db_match"] == "fail"


@pytest.mark.parametrize("stop", [StopReason.step_limit, StopReason.cost_limit, StopReason.time_limit, StopReason.error])
def test_runs_that_did_not_complete_are_inconclusive_not_failed(m, stop):
    checks = convert.product_checks(reward_info(m, reward=0.0, db=False), stop)
    assert checks and all(c.result == "inconclusive" for c in checks)
    assert checks[0].value == 0.0  # tau2's number is kept, but it is not a verdict


def test_no_reward_info_means_no_checks(m):
    assert convert.product_checks(None, StopReason.completed) == []


# -- usage ---------------------------------------------------------------------

def test_usage_sums_known_values_and_skips_the_fixed_greeting(m):
    msgs = conversation(m)
    agent = convert.role_usage(msgs, role="agent", tau2_role="assistant", model="a", scripted=False)
    user = convert.role_usage(msgs, role="user", tau2_role="user", model="u", scripted=False)
    assert agent.calls == 2 and agent.input_tokens == 200 and agent.output_tokens == 40
    assert agent.cost_usd == pytest.approx(0.05)
    assert user.calls == 2 and user.cost_usd == pytest.approx(0.02)
    assert agent.cache_read_tokens is None  # never reported, so unknown


def test_missing_cost_or_tokens_is_unknown_never_zero(m):
    no_cost = [priced(m, "assistant", cost=0.02), priced(m, "assistant", cost=None)]
    assert convert.role_usage(no_cost, role="agent", tau2_role="assistant", model="a", scripted=False).cost_usd is None
    no_usage = [m.AssistantMessage(role="assistant", content="x", cost=0.01, raw_data={"id": "y"})]
    row = convert.role_usage(no_usage, role="agent", tau2_role="assistant", model="a", scripted=False)
    assert row.calls == 1 and row.input_tokens is None and row.output_tokens is None


def test_zero_cost_with_tokens_is_an_unpriced_model(m):
    msgs = [priced(m, "assistant", cost=0.0, prompt=50, completion=5)]
    row = convert.role_usage(msgs, role="agent", tau2_role="assistant", model="local/x", scripted=False)
    assert row.cost_usd is None and row.input_tokens == 50
    assert convert.known_cost(msgs) == (0.0, True)


def test_cache_reads_come_from_the_provider_response(m):
    msgs = [priced(m, "assistant", cost=0.01, raw={"usage": {"prompt_tokens_details": {"cached_tokens": 80}}}),
            priced(m, "assistant", cost=0.01, raw={"usage": {"cache_read_input_tokens": 20}})]
    row = convert.role_usage(msgs, role="agent", tau2_role="assistant", model="a", scripted=False)
    assert row.cache_read_tokens == 100


def test_scripted_roles_made_no_calls(m):
    row = convert.role_usage(conversation(m), role="agent", tau2_role="assistant", model="scripted/oracle", scripted=True)
    assert (row.calls, row.input_tokens, row.output_tokens, row.cost_usd) == (0, 0, 0, 0.0)


def test_known_cost_counts_only_model_calls(m):
    assert convert.known_cost(conversation(m)) == (pytest.approx(0.07), False)


# -- state ---------------------------------------------------------------------

def test_diff_state_finds_record_changes():
    before = {"users": {"u1": {"n": 1}, "u2": {"n": 2}}, "version": 1}
    after = {"users": {"u1": {"n": 1}, "u2": {"n": 3}, "u3": {"n": 0}}, "version": 2, "extra": True}
    changes = {(c["op"], c["path"]) for c in convert.diff_state(before, after)}
    assert changes == {("update", "users/u2"), ("add", "users/u3"), ("update", "version"), ("add", "extra")}
    assert convert.diff_state(after, after) == []
    assert {(c["op"], c["path"]) for c in convert.diff_state(after, before)} >= {("remove", "users/u3"), ("remove", "extra")}


def test_snapshot_inlines_small_state_and_hashes_large_state():
    state = {"a": list(range(100))}
    small = convert.state_snapshot(state, inline_limit=10_000, ref="r")
    large = convert.state_snapshot(state, inline_limit=10, ref="r")
    assert small.data == state and small.sha256 == canonical_sha256(state)
    assert large.data is None and large.ref == "r" and large.sha256 == canonical_sha256(state)
