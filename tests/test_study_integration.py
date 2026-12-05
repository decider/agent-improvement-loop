"""Integration as a no-harm check (2026-12-01): the A/B proves the gain on its targets; integration
rules out a loss larger than harm_margin across the parent cohort and checks the winners together."""

import json
import math

import pytest
from pydantic import ValidationError

from improveloop import LeverManifest, StopReason
from improveloop.cli import main
from improveloop.loop import Project, run_study as loop_run_study
from improveloop.records import canonical_sha256
from improveloop.store import Store
from improveloop.study import StudyDesign, calibrate, compute_verdict, decide, load_design, plan, rechecks, verdict
from improveloop.study.integration import integration_problems, union_delta
from improveloop.study.power import (integration_pairs_needed, pairs_needed, required_integration_pairs, sizing_sd,
                                     variance, z_values)
from improveloop.study.verdict import DECISION_RULE, NO_HARM_LOSS, NO_HARM_RULE
from test_loop import design as toy_design
from test_study_support import S1, aa_first, design, grade, make_record, no_difference, run_study, treatment_wins
from toy_project import LEVERS, ToyDesk, project

GUARDS_PASS = [("cost_per_pair", "pass")]
H = 0.1


def _decide(ci, *, kind="integration", harm_margin=H, guardrails=GUARDS_PASS, n=50, floor=10, power_floor=None,
            problems=()):
    mean = (ci[0] + ci[1]) / 2
    return decide(kind=kind, problems=list(problems), n=n, floor=floor, mean=mean, ci=ci, min_effect=0.0,
                  guardrails=guardrails, power_floor=power_floor, harm_margin=harm_margin)


# --- the decision order ---------------------------------------------------------------------------------------

def test_no_harm_rule_promotes_an_interval_that_includes_zero_above_minus_harm_margin():
    decision, why = _decide((-0.05, 0.08))
    assert decision == "promote" and "lower bound -0.050 is above -0.1" in why[0]
    # The A/B rule on the same evidence finds no effect: the gain is proven by the A/B, not here.
    assert _decide((-0.05, 0.08), kind="ab", harm_margin=None)[0] == "no_effect"


def test_no_harm_rule_cannot_rule_out_a_larger_loss():
    decision, why = _decide((-0.15, 0.05))
    assert decision == "no_effect" and why[0].startswith(NO_HARM_LOSS) and "-0.150" in why[0]
    assert _decide((-0.1, 0.05))[0] == "no_effect"  # at the margin exactly: not ruled out


def test_no_harm_rule_rejects_a_bundle_that_hurts_or_a_failed_guardrail():
    decision, why = _decide((-0.04, -0.01))  # inside the margin, but the whole interval is below zero
    assert decision == "reject" and "makes the primary metric worse" in why[0]
    decision, why = _decide((0.0, 0.1), guardrails=[("cost_per_pair", "fail")])
    assert decision == "reject" and why == ["guardrail_failed:cost_per_pair"]


def test_no_harm_rule_keeps_the_inconclusive_and_preliminary_tests_first():
    assert _decide((0.0, 0.1), problems=["no_aa_baseline"]) == ("inconclusive", ["no_aa_baseline"])
    assert _decide((0.0, 0.1), problems=["aa_blocks_scope"])[0] == "inconclusive"
    assert _decide((0.0, 0.1), guardrails=[("cost_per_pair", "unknown")])[0] == "inconclusive"
    assert _decide((0.0, 0.1), n=5, floor=10) == ("preliminary", ["5 pairs below the floor of 10"])
    decision, why = _decide((0.0, 0.1), n=50, power_floor=80)
    assert decision == "preliminary" and "80 the power check needs" in why[0]


# --- design fields --------------------------------------------------------------------------------------------

def test_integration_design_needs_harm_margin_integrates_and_levers():
    ok = design(study_id="int1", kind="integration")
    assert ok.no_harm and ok.lever_ids == ("settings.agent",) and ok.integrates == ("st1",)
    base = ok.model_dump(mode="json")
    for change, message in [({"harm_margin": None}, "harm_margin > 0"), ({"harm_margin": 0.0}, "greater than 0"),
                            ({"integrates": []}, "integrates"), ({"integrates": ["st1", "st1"]}, "each once"),
                            ({"integrates": ["int1"]}, "each once"),
                            ({"levers": [], "lever": "settings.agent"}, "`levers`"),
                            ({"levers": ["settings.agent", "settings.agent"]}, "unique")]:
        with pytest.raises(ValidationError, match=message):
            StudyDesign.model_validate({**base, **change})


def test_harm_margin_integrates_and_levers_belong_to_integrations_only():
    ab = design().model_dump(mode="json")
    for change in ({"harm_margin": 0.1}, {"integrates": ["x"]}):
        with pytest.raises(ValidationError, match="integration designs only"):
            StudyDesign.model_validate({**ab, **change})
    with pytest.raises(ValidationError, match="one `lever`"):
        StudyDesign.model_validate({**ab, "lever": None, "levers": ["settings.agent"]})
    with pytest.raises(ValidationError, match="one `lever`"):
        StudyDesign.model_validate({**ab, "kind": "pilot", "levers": ["a", "b"]})


TWO = LeverManifest(product="toy", levers=(
    {"id": "settings.agent", "kind": "model_settings", "description": "Agent sampling settings.",
     "config_keys": ("agent.temperature",)},
    {"id": "instructions.agent", "kind": "instructions", "description": "Agent prompt text.",
     "config_keys": ("prompt.agent",)},
), protected=("graders/*",), model_pins={"agent": "m"})


def test_check_levers_spans_every_named_lever():
    both = design(study_id="int1", kind="integration", levers=("settings.agent", "instructions.agent"),
                  delta={"agent.temperature": 0.0, "prompt.agent": "v2"})
    assert both.check_levers(TWO) == []
    stray = both.model_copy(update={"delta": {"agent.temperature": 0.0, "prompt.agent": "v2", "tools": "x"}})
    assert stray.check_levers(TWO) == ["tools is not a config key of settings.agent or instructions.agent"]
    unused = both.model_copy(update={"delta": {"agent.temperature": 0.0}})
    assert unused.check_levers(TWO) == ["lever instructions.agent is named but no delta key sets it"]
    unknown = both.model_copy(update={"levers": ("settings.agent", "instructions.agent", "nope")})
    assert "unknown lever nope" in unknown.check_levers(TWO)
    pinned = both.model_copy(update={"delta": {"agent.temperature": 0.0, "prompt.agent": "v2", "model.agent": "x"}})
    assert "model.agent sets a pinned model" in pinned.check_levers(TWO)
    # An A/B keeps the single-lever rule: a key of another lever is outside it.
    assert design(delta={"prompt.agent": "v2"}).check_levers(TWO) == ["prompt.agent is not a config key of settings.agent"]


def test_integration_designs_stored_before_the_no_harm_rule_still_load_and_keep_their_hash(tmp_path):
    store = Store(tmp_path)
    legacy = design().model_dump(mode="json")
    for later in ("power", "harm_margin", "integrates", "levers", "confirms", "retrospective", "reconfirms"):
        legacy.pop(later)
    legacy.update(study_id="old-int", kind="integration")  # one `lever`, no harm_margin, no integrates
    digest = canonical_sha256(legacy)
    store.put_design("old-int", {"sha256": digest, "design": legacy})
    store.add_finding({"kind": "design_registered", "study_id": "old-int", "design_sha256": digest})
    loaded, problems = load_design(store, "old-int")
    assert problems == [] and loaded.lever == "settings.agent" and not loaded.no_harm
    assert loaded.sha256() == digest


# --- registration checks --------------------------------------------------------------------------------------

def _promoted_ab(store, study_id="st1", delta=None, outcome=treatment_wins):
    d = design(study_id=study_id, delta=delta or {"agent.temperature": 0.0})
    run_study(store, d, outcome)
    return verdict(store, study_id)


def _problems(store, d, revision="rev1"):
    return integration_problems(store, d, revision=revision, grader_version=None, evaluator_version="e1")


def test_integration_of_promoted_abs_with_the_union_delta_is_accepted(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    _promoted_ab(store, "st1", {"agent.temperature": 0.0})
    _promoted_ab(store, "st2", {"prompt.agent": "v2"})
    d = design(study_id="int1", kind="integration", integrates=("st1", "st2"),
               levers=("settings.agent", "instructions.agent"), delta={"agent.temperature": 0.0, "prompt.agent": "v2"})
    assert _problems(store, d) == []


def test_an_unpromoted_or_missing_study_is_refused(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    flat = _promoted_ab(store, "st1", outcome=no_difference)
    assert flat.decision == "no_effect"
    [problem] = _problems(store, design(study_id="int1", kind="integration"))
    assert problem == "integrates st1: its official verdict is no_effect (ab), not a promoted A/B"
    [missing] = _problems(store, design(study_id="int1", kind="integration", integrates=("ghost",)))
    assert missing.startswith("integrates ghost: no official verdict is logged")


def test_a_study_on_another_revision_or_graders_is_refused(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    _promoted_ab(store)
    d = design(study_id="int1", kind="integration")
    [problem] = _problems(store, d, revision="rev2")
    assert "its verdict is on product revision rev1, not rev2" in problem
    [graders] = integration_problems(store, d, revision="rev1", grader_version="g9", evaluator_version="e9")
    assert "grader version unknown, not g9" in graders


def test_a_delta_that_differs_from_the_union_is_refused(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    _promoted_ab(store, "st1", {"agent.temperature": 0.0})
    _promoted_ab(store, "st2", {"prompt.agent": "v2"})
    two = dict(integrates=("st1", "st2"), levers=("settings.agent", "instructions.agent"))
    [short] = _problems(store, design(study_id="int1", kind="integration", delta={"agent.temperature": 0.0}, **two))
    assert short == "the delta is not the union of the integrated studies' deltas: missing ['prompt.agent']"
    [other] = _problems(store, design(study_id="int1", kind="integration", **two,
                                      delta={"agent.temperature": 0.3, "prompt.agent": "v2", "extra": 1}))
    assert "not in any of them ['extra']" in other and "different values for ['agent.temperature']" in other


def test_conflicting_keys_are_refused(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    _promoted_ab(store, "st1", {"agent.temperature": 0.0})
    _promoted_ab(store, "st2", {"agent.temperature": 0.2})
    [problem] = _problems(store, design(study_id="int1", kind="integration", integrates=("st1", "st2")))
    assert problem.startswith("conflicting deltas: st1 sets agent.temperature to 0.0 and st2 sets it to 0.2")
    assert union_delta({"a": {"k": 1}, "b": {"k": 1, "j": 2}}) == ({"k": 1, "j": 2}, [])


def test_the_verdict_rechecks_the_registration_of_an_integration_planned_by_hand(tmp_path):
    store = Store(tmp_path)
    d = design(study_id="int1", kind="integration")
    aa_first(store, d)
    run_study(store, d, treatment_wins)  # planned without run_study's checks; st1 never ran
    v = verdict(store, "int1")
    assert v.decision == "inconclusive" and any(r.startswith("integrates st1: no official verdict") for r in v.reasons)


# --- run_study on the toy product: refused before any run, then decided by the no-harm rule --------------------

def _toy_integration(study_id, integrates, delta=None, harm_margin=0.1, min_effect=0.3, lever="instructions.triage"):
    raw = {**toy_design(study_id).model_dump(mode="json"), "kind": "integration", "min_effect": min_effect,
           "lever": None, "levers": [lever], "harm_margin": harm_margin, "integrates": list(integrates)}
    if delta is not None:
        raw["delta"] = delta
    return StudyDesign.model_validate(raw)


def test_run_study_refuses_an_unpromoted_bundle_before_any_run(tmp_path):
    p = project()
    assert loop_run_study(p, toy_design("aa-1", kind="aa"), root=tmp_path).verdict.decision == "no_effect"
    placebo = loop_run_study(p, toy_design("placebo-1", delta={"prompt.variant": "placebo"}), root=tmp_path)
    assert placebo.verdict.decision == "no_effect"
    before = len(Store(tmp_path).findings())
    r = loop_run_study(p, _toy_integration("int-1", ["placebo-1"], {"prompt.variant": "placebo"}), root=tmp_path)
    assert r.ran == 0 and len(Store(tmp_path).findings()) == before
    assert r.problems == ["integrates placebo-1: its official verdict is no_effect (ab), not a promoted A/B"]


def test_run_study_refuses_an_underpowered_integration(tmp_path):
    p = project()
    loop_run_study(p, toy_design("aa-1", kind="aa"), root=tmp_path)
    assert loop_run_study(p, toy_design("fix-1"), root=tmp_path).verdict.decision == "promote"
    r = loop_run_study(p, _toy_integration("int-1", ["fix-1"], harm_margin=0.02, min_effect=0.0), root=tmp_path)
    [problem] = r.problems
    need = required_integration_pairs(variance(pairs=30, discordant=0), 0.02, 0.0)
    assert problem.startswith("underpowered: ruling out a loss larger than harm_margin 0.02 at an expected gain of 0 "
                              f"needs {need} known pairs") and "Plan at least" in problem


def test_run_study_decides_a_promoted_bundle_with_the_no_harm_rule_and_rechecks_it(tmp_path):
    p = project()
    loop_run_study(p, toy_design("aa-1", kind="aa"), root=tmp_path)
    assert loop_run_study(p, toy_design("fix-1"), root=tmp_path).verdict.decision == "promote"
    r = loop_run_study(p, _toy_integration("int-1", ["fix-1"]), root=tmp_path)
    assert r.problems == [], r.problems
    v = r.verdict
    assert v.decision == "promote" and v.decision_rule == NO_HARM_RULE
    assert (v.harm_margin, v.integrates) == (0.1, ("fix-1",))
    var = variance(pairs=30, discordant=0)
    assert v.pairs_required == r.power.required_pairs == required_integration_pairs(var, 0.1, 0.3)
    assert "Power (no-harm)" in r.text()
    store = Store(tmp_path)
    again = verdict(store, "int-1")
    check = rechecks(store, "int-1")[-1]
    assert again == v and check.matches and not check.rule_changed


def test_a_multi_lever_integration_runs_on_a_product_with_two_levers(tmp_path):
    class TwoLevers(ToyDesk):
        def levers(self):
            extra = {"id": "instructions.tone", "kind": "instructions", "description": "Tone of the replies.",
                     "config_keys": ("prompt.tone",)}
            return LeverManifest(product=LEVERS.product, levers=(*LEVERS.levers, extra), protected=LEVERS.protected)

    base = project()
    p = Project(product=TwoLevers(), graders=base.graders, source_dir=base.source_dir, roles=base.roles)
    loop_run_study(p, toy_design("aa-1", kind="aa"), root=tmp_path)
    assert loop_run_study(p, toy_design("fix-1"), root=tmp_path).verdict.decision == "promote"
    # The toy ignores tone, so the A/B would not promote; a hand-logged promote verdict stands in for it.
    tone = loop_run_study(p, toy_design("tone-1", lever="instructions.tone", delta={"prompt.tone": "warm"},
                                        min_effect=0.3), root=tmp_path).verdict
    store = Store(tmp_path)
    fake = tone.model_copy(update={"study_id": "tone-2", "decision": "promote"})  # with tone-1's design
    stored = store.get_design("tone-1")
    store.put_design("tone-2", {**stored, "design": {**stored["design"], "study_id": "tone-2"}})
    store.add_finding({"kind": "verdict", "verdict_sha256": fake.sha256(), "verdict": fake.model_dump(mode="json")})
    raw = {**_toy_integration("int-2", ["fix-1", "tone-2"]).model_dump(mode="json"),
           "levers": ["instructions.triage", "instructions.tone"],
           "delta": {"prompt.variant": "fixed", "prompt.tone": "warm"}}
    r = loop_run_study(p, StudyDesign.model_validate(raw), root=tmp_path)
    assert r.problems == [] and r.verdict.decision == "promote", r.text()
    stray = {**raw, "study_id": "int-3", "levers": ["instructions.triage"]}
    r = loop_run_study(p, StudyDesign.model_validate(stray), root=tmp_path)
    assert r.ran == 0 and "prompt.tone is not a config key of instructions.triage" in r.problems


def test_an_integration_still_needs_a_matching_aa(tmp_path):
    store = Store(tmp_path)
    targets = dict(scenarios=(S1,), seeds=tuple(range(6)))  # the A/A and the A/B cover the target case only
    aa_first(store, design(**targets))
    assert _promoted_ab_on(store, design(**targets)).decision == "promote"
    run_study(store, design(study_id="int1", kind="integration"), treatment_wins)  # the whole cohort: S1 and S2
    v = verdict(store, "int1")
    assert v.decision == "inconclusive" and "no_aa_baseline" in v.reasons


def _promoted_ab_on(store, d):
    run_study(store, d, treatment_wins)
    return verdict(store, d.study_id)


def test_legacy_integration_designs_keep_the_ab_rule(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())  # logged before the legacy integration was registered
    legacy = design().model_dump(mode="json")
    for later in ("power", "harm_margin", "integrates", "levers", "confirms", "retrospective", "reconfirms"):
        legacy.pop(later)
    legacy.update(study_id="old-int", kind="integration")
    digest = canonical_sha256(legacy)
    store.put_design("old-int", {"sha256": digest, "design": legacy})
    store.add_finding({"kind": "design_registered", "study_id": "old-int", "design_sha256": digest})
    d, _ = load_design(store, "old-int")
    for req, entry in d.planned():  # as an older version recorded it (re-planning would rewrite design.json)
        arm = "treatment" if "--treatment--" in req.run_id else "control"
        rec = make_record(req.run_id, scenario=req.scenario, seed=req.seed, config=req.config)
        store.add_index(entry)
        store.put_record(rec)
        grade(store, rec, "solved", no_difference(req, arm)[0])
    v = verdict(store, "old-int")
    assert v.decision_rule == DECISION_RULE and v.decision == "no_effect" and v.reasons == ("interval includes zero",)
    verdict(store, "old-int")
    assert rechecks(store, "old-int")[-1].matches


# --- power ----------------------------------------------------------------------------------------------------

def test_integration_sizing_follows_the_no_harm_formula():
    za, zp = z_values()
    assert integration_pairs_needed(0.5, 0.1, 0.05) == math.ceil(((za + zp) * 0.5 / 0.15) ** 2)
    assert integration_pairs_needed(0.5, 0.1, 0.0) == pairs_needed(0.5, 0.1)
    var = variance(pairs=120, discordant=36)
    need = required_integration_pairs(var, 0.1, 0.05)
    assert need == math.ceil(((za + zp) * sizing_sd(var, 0.05) / 0.15) ** 2)
    assert required_integration_pairs(var, 0.1, 0.0) > need > required_integration_pairs(var, 0.2, 0.05)


def test_an_integration_below_the_power_need_is_preliminary(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    _promoted_ab(store)
    run_study(store, design(study_id="int1", kind="integration", harm_margin=0.05, min_effect=0.0), treatment_wins)
    v = verdict(store, "int1")
    assert v.decision == "preliminary" and v.pairs_required > 6 and "the power check needs" in v.reasons[0]


def test_power_cli_prints_integration_sizing(tmp_path, capsys):
    assert main(["power", "--sd", "0.5", "--discordance", "0.25", "--harm-margin", "0.1", "--min-effect", "0",
                 "0.05", "--pairs", "100"]) == 0
    out = capsys.readouterr().out
    assert "Integration (no-harm check" in out
    assert f"harm_margin 0.1, expected gain 0 (sd 0.500): {integration_pairs_needed(0.5, 0.1, 0.0)} known pairs" in out
    assert "100 known pairs rule out a loss larger than" in out
    assert main(["--json", "power", "--sd", "0.5", "--harm-margin", "0.1"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["integration"][0]["min_effect"] == 0.0 and data["rows"] == []
    assert main(["power", "--sd", "0.5", "--harm-margin", "0"]) == 1


# --- calibration ----------------------------------------------------------------------------------------------

QUIET = [(False, True)] * 3 + [(True, False)] * 3 + [(True, True)] * 15 + [(False, False)] * 23


def test_calibration_of_the_no_harm_rule():
    """At the pairs the check asks for: a true loss of harm_margin passes about alpha/2 of the time, and a
    true gain of min_effect passes with at least the planned power."""
    var = variance(pairs=44, discordant=6)
    need = required_integration_pairs(var, 0.1, 0.05)
    result = calibrate(QUIET, effects=(-0.1, 0.0, 0.05), pair_counts=(need,), min_effect=0.05, harm_margin=0.1,
                       replays=300, bootstrap_samples=500, seed=1)
    rate = {c.effect: c.promote_rate for c in result.cells}
    assert result.integration_pairs == need and result.false_promote_rate == rate[-0.1] <= 0.05
    assert rate[0.05] >= 0.78 and rate[0.0] < rate[0.05]
    assert "False-pass rate at a true effect of -0.1 or lower" in result.text()


def test_calibrate_cli_replays_the_no_harm_rule(tmp_path, capsys):
    loop_run_study(project(), toy_design("aa-1", kind="aa"), root=tmp_path)
    assert main(["calibrate", "aa-1", "--root", str(tmp_path), "--harm-margin", "0.2", "--min-effect", "0",
                 "--effects", "-0.2", "0", "--pairs", "20", "--replays", "40", "--bootstrap-samples", "200"]) == 0
    assert "No-harm rule, harm_margin 0.2" in capsys.readouterr().out
