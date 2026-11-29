import pytest

from improveloop import LeverManifest, ModelRoute, RunRequest, ScenarioRef
from improveloop.grading import (
    JudgeReply, ModelJudge, OutcomeGrader, ValidationFailed, run_validated, validate,
)
from test_interfaces import record

S1 = ScenarioRef(id="s1", version=1)
booked = OutcomeGrader("booked", lambda s: s.get("booked"))


class ToyProduct:
    name = "toy"

    def __init__(self):
        self.runs = []

    def revision(self):
        return "abc"

    def levers(self):
        return LeverManifest(product="toy", protected=("graders/*",), model_pins={"desk": "anthropic/claude-x"},
                             levers=({"id": "prompt", "kind": "instructions", "description": "desk prompt text",
                                      "paths": ("prompts/*",)},))

    def scenarios(self):
        return [S1]

    def run(self, request):
        self.runs.append(request.run_id)
        return record(run_id=request.run_id)


def request(run_id="r1", scenario=S1, routes=(ModelRoute(role="desk", transport="api", model="anthropic/claude-x"),)):
    return RunRequest(run_id=run_id, scenario=scenario, routes=routes)


def judge(model):
    return ModelJudge(name="j", rubric="r", judge_model=model, provider=lambda m, msgs: JudgeReply("{}"))


def test_valid_setup_has_no_problems():
    assert validate(ToyProduct(), [request()], [booked, judge("openai/gpt-x")], allowed_judge_families={"openai"}) == []


@pytest.mark.parametrize("req,graders,kw,expect", [
    (request(scenario=ScenarioRef(id="nope", version=1)), [booked], {}, "does not exist"),
    (request(scenario=ScenarioRef(id="s1", version=2)), [booked], {}, "does not exist"),
    (request(routes=()), [booked], {}, "no route"),
    (request(routes=(ModelRoute(role="desk", transport="api", model="openai/gpt-x"),)), [booked], {}, "pinned"),
    (request(), [booked], {"roles": ["desk", "user_sim"]}, "'user_sim' has no route"),
    (request(), [booked, booked], {}, "more than once"),
    (request(), [judge("anthropic/claude-y")], {}, "share a family"),
    (request(), [judge("mystery-model")], {}, "unknown family"),
    (request(routes=(ModelRoute(role="desk", transport="local", model="mystery-model"),)),
     [judge("openai/gpt-x")], {"roles": []}, "share a family"),
    (request(), [judge("gemini/gemini-x")], {"allowed_judge_families": {"openai"}}, "not allowed"),
])
def test_validation_problems(req, graders, kw, expect):
    problems = validate(ToyProduct(), [req], graders, **kw)
    assert any(expect in p for p in problems), problems


def test_grader_may_refuse_a_scenario():
    class Picky:
        name, kind, version = "picky", "diagnostic", "1"

        def accepts(self, scenario):
            return "booking" in scenario.tags

        def grade(self, rec):
            raise AssertionError

    assert any("does not accept" in p for p in validate(ToyProduct(), [request()], [Picky()]))


def test_invalid_setup_refuses_every_run():
    product = ToyProduct()
    with pytest.raises(ValidationFailed) as err:
        run_validated(product, [request("ok"), request("bad", scenario=ScenarioRef(id="nope", version=1))], [booked])
    assert product.runs == [] and err.value.problems


def test_valid_setup_runs_and_stores(tmp_path):
    from improveloop.store import Store
    product, store = ToyProduct(), Store(tmp_path)
    run_validated(product, [request("a"), request("b")], [booked], store=store)
    assert product.runs == ["a", "b"] and store.has_record("b")
