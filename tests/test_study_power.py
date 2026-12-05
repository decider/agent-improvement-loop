"""The power check: every A/B and integration design is sized from a logged A/A before any spend."""

import json
import math

import pytest

from improveloop.cli import main
from improveloop.loop import Project, run_study
from improveloop.records import canonical_sha256
from improveloop.store import Store
from improveloop.study import StudyDesign, calibrate, load_design, verdict
from improveloop.study.design import ALPHA, POWER
from improveloop.study.power import (
    AA_HALF_WIDTH_SHARE, ASSUMED_SD, COST_HEADROOM, FLOOR_CONFIDENCE, aa_pairs_for_check, aa_size_hint,
    detectable_effect, discordance_upper, effect_sd, explicit_variance, pairs_needed, promoted_80, required_pairs,
    run_costs, sd_floor, sizing_sd, smallest_detectable, variance, variance_of,
)
from improveloop.grading import product_check_graders
from test_study_support import design as support_design, make_record, plan
from toy_project import SCENARIOS, project
from test_loop import design


def test_constants_are_the_owner_defaults():
    assert (ALPHA, POWER, FLOOR_CONFIDENCE, COST_HEADROOM, AA_HALF_WIDTH_SHARE) == (0.05, 0.80, 0.80, 3.0, 0.5)


def test_pairs_needed_follows_the_paired_normal_formula():
    # Round 1: sd about 0.53 per pair; 45 pairs detect about +0.22, and +0.22 needs about 46 pairs.
    assert pairs_needed(0.53, 0.22) == math.ceil(((1.959964 + 0.841621) * 0.53 / 0.22) ** 2)
    assert detectable_effect(0.53, 45) == pytest.approx(0.2213, abs=1e-3)
    assert pairs_needed(0.53, 0.10) > pairs_needed(0.53, 0.15) > pairs_needed(0.53, 0.20)
    assert pairs_needed(0.53, 0.1, power=0.9) > pairs_needed(0.53, 0.1)  # stricter power, more pairs
    assert pairs_needed(0.53, 0.0) is None


def test_a_quiet_aa_cannot_make_the_spread_near_zero():
    quiet = variance(pairs=12, discordant=0)
    assert quiet.sd_measured == 0.0 and quiet.sd == quiet.sd_floor == pytest.approx(0.236, abs=1e-3)
    assert pairs_needed(quiet.sd_measured, 0.1) == 2  # what a zero spread would claim
    assert pairs_needed(quiet.sd, 0.1) == 44  # the A/A spread alone
    assert sd_floor(0, 120) < sd_floor(0, 12) < sd_floor(0, 6)  # more quiet pairs, lower floor
    noisy = variance(pairs=48, discordant=14, mean=2 / 48)  # round 1's default A/A
    assert noisy.sd_measured == pytest.approx(0.544, abs=1e-3) and noisy.sd >= noisy.sd_measured


def test_sizing_uses_the_spread_a_true_effect_implies():
    quiet = variance(pairs=12, discordant=0)
    q = discordance_upper(0, 12)
    assert quiet.q_upper == pytest.approx(q) and quiet.sd == pytest.approx(q ** 0.5)
    for d in (0.1, 0.25, 0.3):
        s = (q + d - d * d) ** 0.5  # discordance about q + d under the effect
        assert effect_sd(q, d) == pytest.approx(s) and sizing_sd(quiet, d) == pytest.approx(s)
        assert required_pairs(quiet, d) == pairs_needed(s, d) > pairs_needed(quiet.sd, d)
    assert required_pairs(quiet, 0.3) == 24  # the demo's quiet 12-pair A/A: +0.3 needs 24 pairs, not 9
    noisy = variance(pairs=50, discordant=5, sd_measured=0.9)  # a measured spread above the effect spread wins
    assert sizing_sd(noisy, 0.05) == noisy.sd
    assert smallest_detectable(quiet, required_pairs(quiet, 0.3)) <= 0.3 < smallest_detectable(quiet, 20)


R2_AA = {"study_id": "r2-aa-targets", "kind": "aa", "decision": "no_effect", "denominator": "known_pairs",
         "n": 87, "discordant": 17, "mean_diff": 5 / 87, "diff_sd": None, "ci_low": -0.034, "ci_high": 0.149,
         "counts": {"recovered": 11, "regressed": 6, "unchanged": 70, "censored": 3, "pending": 0}}


def test_sizing_has_no_band_term():
    """Round 2's A/A (interval -0.034 to +0.149): the band rule made 0.15 need 774,347 pairs and 0.20 need
    109. Sized for the lower bound alone, they need 126 and 78."""
    var = variance_of(R2_AA)
    assert "band" not in var.model_fields
    for d, want in ((0.15, 126), (0.20, 78)):
        assert required_pairs(var, d) == pairs_needed(sizing_sd(var, d), d) == want
    with pytest.raises(TypeError):
        pairs_needed(0.5, 0.15, band=0.12)  # type: ignore[call-arg]


def test_superseded_pairs_do_not_lower_the_known_share():
    """A setup rerun replaces crashed pairs; the replaced pairs are out of the evidence, not unknown."""
    counts = {"recovered": 10, "regressed": 9, "unchanged": 72, "unknown": 3, "censored": 2, "superseded": 41}
    var = variance_of({**R2_AA, "n": 91, "discordant": 19, "counts": counts})
    assert var.known_share == pytest.approx(91 / 96)


def test_a_true_effect_of_min_effect_meets_the_mean_test_about_half_the_time():
    sd, d = 0.6, 0.15
    n = pairs_needed(sd, d)
    za, zp = 1.959964, 0.841621
    assert promoted_80(sd, d, n) == pytest.approx(d + zp * sd / math.sqrt(n))
    assert promoted_80(sd, d, n) == pytest.approx(d * (1 + zp / (za + zp)), rel=0.02)  # about 1.3 x min_effect


def test_aa_sizing_hint_targets_half_of_min_effect():
    """Round 2's A/A spread (0.483): a half-width of 0.075 (min_effect 0.15) needs about 160 A/A pairs."""
    var = variance_of(R2_AA)
    assert aa_pairs_for_check(var.sd, 0.15) == math.ceil((1.959964 * var.sd / 0.075) ** 2) == 160
    assert aa_pairs_for_check(var.sd, 0.20) < aa_pairs_for_check(var.sd, 0.15)
    assert aa_size_hint(0.15) == aa_pairs_for_check(ASSUMED_SD, 0.15) == 171
    assert aa_pairs_for_check(0.5, 0.0) is None


def _ab(**over):
    return support_design(**over).model_dump(mode="json")


def test_ab_designs_must_declare_min_effect_and_integrations_a_harm_margin():
    with pytest.raises(ValueError, match="min_effect > 0"):
        StudyDesign.model_validate(_ab(kind="ab", min_effect=0.0))
    # An integration's min_effect is the diluted gain it expects across the cohort: 0 sizes for no gain.
    integ = _ab(study_id="int1", kind="integration", min_effect=0.0)
    assert StudyDesign.model_validate(integ).min_effect == 0.0
    with pytest.raises(ValueError, match="harm_margin > 0"):
        StudyDesign.model_validate({**integ, "harm_margin": None})
    assert StudyDesign.model_validate(_ab(kind="pilot", min_effect=0.0)).kind == "pilot"
    assert support_design(kind="aa", min_effect=0.0).kind == "aa"


def test_a_design_may_only_make_alpha_and_power_stricter():
    with pytest.raises(ValueError):
        StudyDesign.model_validate(_ab(power=0.7))
    with pytest.raises(ValueError, match="confidence may only be stricter"):
        StudyDesign.model_validate(_ab(confidence=0.9))
    assert StudyDesign.model_validate(_ab(power=0.9, confidence=0.99)).power == 0.9


def test_designs_stored_before_the_power_field_keep_their_hash(tmp_path):
    d = support_design()
    data = d.model_dump(mode="json")
    for later in ("power", "harm_margin", "integrates", "levers", "confirms", "retrospective", "reconfirms"):  # fields added later, at their defaults
        data.pop(later)
    assert d.sha256() == canonical_sha256(data)
    assert support_design(power=0.9).sha256() != d.sha256()
    store = Store(tmp_path)  # a design stored by an older version, with no min_effect
    legacy = {**data, "min_effect": 0.0}
    store.put_design("st1", {"sha256": canonical_sha256(legacy), "design": legacy})
    store.add_finding({"kind": "design_registered", "study_id": "st1", "design_sha256": canonical_sha256(legacy)})
    loaded, problems = load_design(store, "st1")
    assert loaded.min_effect == 0.0 and problems == []


def _aa(root, p=None, **kw):
    r = run_study(p or project(), design("aa-1", kind="aa", **kw), root=root)
    assert r.problems == [] and r.verdict.decision == "no_effect", r.text()
    return r


def test_no_matching_aa_is_refused_before_any_run(tmp_path):
    r = run_study(project(), design("fix-1"), root=tmp_path)
    assert r.ran == 0 and not Store(tmp_path).findings()
    assert any(p.startswith("no matching A/A") and "kind: aa" in p and "toy-rev-1" in p for p in r.problems), r.problems


def test_underpowered_design_is_refused_with_pairs_needed_and_cost(tmp_path):
    _aa(tmp_path)
    before = len(Store(tmp_path).findings())
    r = run_study(project(), design("tiny-effect", min_effect=0.1), root=tmp_path)
    assert r.ran == 0 and len(Store(tmp_path).findings()) == before
    [problem] = r.problems
    need = required_pairs(variance(pairs=30, discordant=0), 0.1)
    assert f"needs {need} known pairs" in problem and "plans 30 pairs" in problem
    assert "Estimated cost: about $0.00" in problem and f"{math.ceil(need / 10)} seeds" in problem
    assert r.power.required_pairs == need and r.power.baseline == "aa-1"


def test_powered_design_runs_and_reports_its_power(tmp_path):
    _aa(tmp_path)
    r = run_study(project(), design("fix-1"), root=tmp_path)
    assert r.problems == [] and r.verdict.decision == "promote"
    need = required_pairs(variance(pairs=30, discordant=0), 0.3)
    assert r.verdict.pairs_required == r.power.required_pairs == need == 21 and "Power: min_effect 0.3" in r.text()


def test_an_ab_on_a_subset_of_the_aa_scenarios_finds_it(tmp_path):
    _aa(tmp_path)  # all ten scenarios, three seeds
    subset = design("fix-subset", min_effect=0.5).model_copy(update={"scenarios": tuple(SCENARIOS[:6]),
                                                                       "seeds": (0, 1)})
    subset = StudyDesign.model_validate(subset.model_dump(mode="json"))
    r = run_study(project(), subset, root=tmp_path)
    assert r.problems == [], r.problems
    aa = verdict(Store(tmp_path), "aa-1")
    assert r.verdict.evaluator_version != aa.evaluator_version  # the scenario lists differ ...
    assert r.verdict.grader_version == aa.grader_version  # ... the graders do not
    assert "no_aa_baseline" not in r.verdict.reasons and r.verdict.decision == "promote"
    assert r.verdict.power_baseline == "aa-1"


def test_an_aa_graded_by_other_graders_does_not_count(tmp_path):
    _aa(tmp_path)
    p = project()
    changed = Project(product=p.product, graders=tuple(product_check_graders(["resolved", "tone"])),
                      source_dir=p.source_dir, roles=p.roles)
    r = run_study(changed, design("fix-extra"), root=tmp_path)
    assert r.ran == 0 and any(x.startswith("no matching A/A") for x in r.problems)  # a new grader version
    assert run_study(p, design("fix-same"), root=tmp_path).problems == []


def test_a_pilot_needs_no_aa_and_never_decides(tmp_path):
    d = StudyDesign.model_validate({**design("pilot-1").model_dump(mode="json"), "kind": "pilot", "min_effect": 0.0})
    r = run_study(project(), d, root=tmp_path)
    assert r.problems == [] and r.ran == 60
    assert r.verdict.decision == "preliminary" and r.verdict.reasons[0].startswith("pilot: capped at preliminary")


def test_suggested_max_cost_is_three_times_the_aa_95th_percentile(tmp_path):
    store = Store(tmp_path)
    d = support_design(kind="aa", seeds=tuple(range(10)))
    for i, req in enumerate(plan(store, d)):
        store.put_record(make_record(req.run_id, scenario=req.scenario, seed=req.seed, config=req.config,
                                     cost=0.01 * (i + 1)))
    costs = run_costs(store, d.study_id)
    assert (costs.runs, costs.known, costs.unknown) == (40, 40, 0)
    assert costs.p95_usd == pytest.approx(0.38) and costs.suggested_max_cost_usd == pytest.approx(3 * 0.38)


def test_power_cli_from_a_study_and_from_numbers(tmp_path, capsys):
    _aa(tmp_path)
    assert main(["power", "--study", "aa-1", "--root", str(tmp_path), "--min-effect", "0.3", "--pairs", "30"]) == 0
    out = capsys.readouterr().out
    assert "min_effect 0.3 (sd 0.483): 21 known pairs, 42 runs, about $0.00" in out and "30 known pairs detect" in out
    assert "Suggested limits.max_cost_usd" in out
    assert "A/A as a calibration check (target half-width at most 0.5 x min_effect" in out
    assert "min_effect 0.3: half-width 0.150 needs about" in out
    assert main(["--json", "power", "--sd", "0.53", "--min-effect", "0.22", "--pairs", "45",
                 "--cost-per-run", "0.025"]) == 0
    data = json.loads(capsys.readouterr().out)
    assert data["rows"][0]["aa_pairs_for_check"] == aa_pairs_for_check(0.53, 0.22)
    need = required_pairs(explicit_variance(sd=0.53), 0.22)
    assert need == pairs_needed((0.53 ** 2 + 0.22 - 0.22 ** 2) ** 0.5, 0.22)
    assert data["rows"][0]["required_pairs"] == need
    assert data["rows"][0]["estimated_cost_usd"] == pytest.approx(2 * need * 0.025)
    assert data["detectable"]["45"] > 0.2213  # the effect's own spread raises it above the A/A-only answer
    assert main(["power", "--pass-rate", "0.5", "--min-effect", "0.1"]) == 0
    assert f"known pairs" in capsys.readouterr().out


def _synthetic_aa(n=120, discordance=0.3, pass_rate=0.5):
    """Pairs (control passed, treatment passed): half the discordant pairs each way."""
    k = round(n * discordance / 2)
    both_pass = round(n * pass_rate) - k
    return [(False, True)] * k + [(True, False)] * k + [(True, True)] * both_pass + [(False, False)] * (
        n - 2 * k - both_pass)


def test_calibration_keeps_false_promotes_low_and_reaches_power_at_the_required_pairs():
    """At the pairs the check asks for: the lower bound clears zero at least 80% of the time at a true
    effect of min_effect; the full rule (mean at least min_effect too) promotes about half the time
    there and at least 80% of the time at promoted_80; at zero effect it almost never promotes."""
    pairs = _synthetic_aa()
    var = variance(pairs=len(pairs), discordant=36)
    need = required_pairs(var, 0.15)
    big = round(promoted_80(sizing_sd(var, 0.15), 0.15, need), 3)
    result = calibrate(pairs, effects=(0.0, 0.15, big), pair_counts=(40, need), min_effect=0.15,
                       replays=400, bootstrap_samples=600, seed=7)
    cells = {(c.effect, c.pairs): c for c in result.cells}
    assert all(c.promote_rate <= 0.05 and c.lower_above_zero_rate <= 0.05
               for (e, _), c in cells.items() if e == 0.0), cells
    assert result.false_promote_rate <= 0.05
    assert cells[0.15, need].lower_above_zero_rate >= 0.80  # what the power check sizes
    assert 0.35 <= cells[0.15, need].promote_rate <= 0.65  # the mean test is a coin flip at exactly min_effect
    assert cells[big, need].promote_rate >= 0.80
    assert result.required_pairs["0.15"] == need
    again = calibrate(pairs, effects=(0.0, 0.15, big), pair_counts=(40, need), min_effect=0.15,
                      replays=400, bootstrap_samples=600, seed=7)
    assert again == result  # a fixed seed replays exactly


def test_calibration_reaches_power_on_a_quiet_aa_with_many_failing_pairs():
    """Round 1's targeted A/A: few discordant pairs, most both failing. Sizing from the A/A spread
    alone gave 37 pairs for +0.20 and detected it 64% of the time."""
    pairs = [(False, True)] * 3 + [(True, False)] * 3 + [(True, True)] * 15 + [(False, False)] * 23
    var = variance(pairs=44, discordant=6)
    assert pairs_needed(var.sd, 0.2) == 37
    need = required_pairs(var, 0.2)
    result = calibrate(pairs, effects=(0.0, 0.2), pair_counts=(need,), min_effect=0.2, replays=400,
                       bootstrap_samples=600, seed=3)
    assert result.false_promote_rate <= 0.05
    assert [c.lower_above_zero_rate for c in result.cells if c.effect == 0.2][0] >= 0.80


def test_calibration_promotes_only_gains_that_reach_min_effect():
    pairs = _synthetic_aa()
    small = calibrate(pairs, effects=(0.1,), pair_counts=(400,), min_effect=0.2, replays=200,
                      bootstrap_samples=300)
    cell = small.cells[0]
    assert cell.lower_above_zero_rate >= 0.8 and cell.promote_rate <= 0.05  # real, but below min_effect


def test_calibrate_cli_on_a_stored_aa(tmp_path, capsys):
    _aa(tmp_path)
    args = ["calibrate", "aa-1", "--root", str(tmp_path), "--effects", "0", "0.3", "--pairs", "10",
            "--replays", "50", "--bootstrap-samples", "200", "--min-effect", "0.3"]
    assert main(args) == 0
    out = capsys.readouterr().out
    assert "False-promote rate at zero effect: 0.0" in out and "30 A/A pairs" in out
