import json

import pytest

from improveloop.grading import GraderError, JudgeOffline, JudgeRefused, JudgeReply, ModelJudge, grade_runs, offline
from improveloop.records import AgentInfo, Event, StopReason, Usage
from improveloop.store import Store
from test_interfaces import record

EVENTS = (Event(seq=0, actor="user", kind="message", content="Please move my flight to Friday."),
          Event(seq=1, actor="triage", kind="message", content="Done: your flight now leaves on Friday."))


def run(model="anthropic/claude-x", **over):
    over.setdefault("usage", (Usage(role="triage", model=model),))
    return record(agents=(AgentInfo(agent_id="triage", role="triage", model=model),), events=EVENTS, **over)


class FakeProvider:
    def __init__(self, text=None, cost=0.002):
        self.text = text or json.dumps({"passed": True, "why": "confirmed the change", "quote": "now leaves on Friday"})
        self.cost, self.calls = cost, []

    def __call__(self, model, messages):
        self.calls.append((model, messages))
        return JudgeReply(text=self.text, cost_usd=self.cost)


def judge(provider, **kw):
    return ModelJudge(name="confirms", rubric="Did the agent confirm the change?", judge_model="openai/gpt-x",
                      provider=provider, **kw)


def test_verdict_with_quote_and_cost():
    p = FakeProvider()
    r = judge(p).grade(run())
    assert (r.result, r.quote, r.event_seqs, r.judge_model, r.cost_usd) == (
        "pass", "now leaves on Friday", (1,), "openai/gpt-x", 0.002)
    assert p.calls[0][0] == "openai/gpt-x" and "JSON" in p.calls[0][1][0]["content"]


def test_unknown_cost_stays_none():
    assert judge(FakeProvider(cost=None)).grade(run()).cost_usd is None


@pytest.mark.parametrize("judge_model,agent_model", [
    ("anthropic/claude-z", "anthropic/claude-x"),  # same family
    ("openai/gpt-x", "openai/gpt-y"),              # same family
    ("openai/gpt-x", None),                         # generator unknown
    ("openai/gpt-x", "mystery-model"),              # generator family unknown
    ("mystery-judge", "anthropic/claude-x"),        # judge family unknown
])
def test_guard_refuses_same_or_unknown_family(judge_model, agent_model):
    p = FakeProvider()
    j = ModelJudge(name="j", rubric="r", judge_model=judge_model, provider=p)
    with pytest.raises(JudgeRefused):
        j.grade(run(model=agent_model))
    assert p.calls == []


def test_guard_checks_usage_models_too():
    p = FakeProvider()
    rec = run(usage=(Usage(role="helper", model="openai/gpt-mini"),))
    with pytest.raises(JudgeRefused):
        judge(p).grade(rec)
    assert p.calls == []


def test_strict_quote_must_appear_in_the_run():
    bad = json.dumps({"passed": True, "why": "fine", "quote": "flight moved to Saturday"})
    assert judge(FakeProvider(bad)).grade(run()).result == "inconclusive"
    loose = judge(FakeProvider(bad), strict=False).grade(run())
    assert loose.result == "pass" and loose.quote is None


@pytest.mark.parametrize("text", [
    "yes", '{"passed": "true", "why": "x", "quote": "Friday"}', '```json\n{"passed": true}\n```',
    '{"passed": true, "why": "x", "quote": "Friday", "extra": 1}',
])
def test_malformed_verdict_is_inconclusive_not_repaired(text):
    r = judge(FakeProvider(text)).grade(run())
    assert r.result == "inconclusive" and r.cost_usd == 0.002


def test_offline_forbids_calls():
    p = FakeProvider()
    with offline():
        with pytest.raises(JudgeOffline):
            judge(p).grade(run())
    assert p.calls == []
    assert judge(p).grade(run()).result == "pass"


def test_offline_stops_grade_runs(tmp_path):
    s = Store(tmp_path)
    s.put_record(run())
    with offline(), pytest.raises(GraderError, match="offline"):
        grade_runs(s, ["r1"], [judge(FakeProvider())])
    assert s.checks("r1") == []


def test_outcome_judge_does_not_spend_on_censored_runs():
    p = FakeProvider()
    r = judge(p, kind="outcome").grade(run(stop_reason=StopReason.step_limit))
    assert r.result == "inconclusive" and p.calls == []


def test_judge_model_is_in_evaluator_version():
    from improveloop.grading import evaluator_version
    a = judge(FakeProvider())
    b = ModelJudge(name="confirms", rubric=a.rubric, judge_model="gemini/gemini-x", provider=a.provider)
    assert evaluator_version([a]) != evaluator_version([b])
