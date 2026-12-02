import json

import pytest

from improveloop import StopReason, snapshot
from improveloop.store import Store
from improveloop.study import (DECISIONS, Guardrail, PrimaryMetric, StaleEvidence, bootstrap_ci, compute_verdict, decide,
                               official_verdicts, plan, rechecks, verdict)
from improveloop.study.design import COST_PER_PAIR
from test_study_support import S2, aa_first, design, grade, make_record, no_difference, run_study, treatment_wins


def test_clear_win_is_promoted_with_counts_and_interval(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    run_study(store, design(), treatment_wins)
    v = verdict(store, "st1", at="2026-01-01T00:00:00+00:00")
    assert v.decision == "promote"
    assert v.counts["recovered"] == 6 and v.n == 6 and v.mean_diff == 1.0
    assert (v.ci_low, v.ci_high) == (1.0, 1.0)
    assert (v.product_revision, v.evaluator_version) == ("rev1", "e1")
    assert v.guardrails[0].metric == COST_PER_PAIR and v.guardrails[0].status == "pass"


def test_every_decision_appends_a_finding(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    run_study(store, design(sample_floor=50), treatment_wins)
    v = verdict(store, "st1")
    assert v.decision == "preliminary"
    logged = [f for f in store.findings() if f["kind"] == "verdict"]
    assert logged[-1]["verdict_sha256"] == v.sha256() and logged[-1]["verdict"]["decision"] == "preliminary"


def test_no_difference_is_no_effect(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    run_study(store, design(), no_difference)
    v = verdict(store, "st1")
    assert v.decision == "no_effect" and v.counts["unchanged"] == 6


def test_harm_is_rejected(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    run_study(store, design(), lambda req, arm: ("fail" if arm == "treatment" else "pass", 0.01, StopReason.completed))
    v = verdict(store, "st1")
    assert v.decision == "reject" and v.counts["regressed"] == 6


def test_cost_guardrail_failure_rejects(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    run_study(store, design(), lambda req, arm: ("pass" if arm == "treatment" else "fail",
                                                 0.5 if arm == "treatment" else 0.01, StopReason.completed))
    v = verdict(store, "st1")
    assert v.decision == "reject" and "guardrail_failed:cost_per_pair" in v.reasons


def test_unknown_cost_is_never_zero(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(), lambda req, arm: ("pass" if arm == "treatment" else "fail", None, StopReason.completed))
    v = verdict(store, "st1")
    assert v.guardrails[0].status == "unknown" and v.guardrails[0].unknown_pairs == 6
    assert v.decision == "inconclusive"


def test_censored_invalid_and_unknown_pairs_are_counted_apart(tmp_path):
    store = Store(tmp_path)

    def outcome(req, arm):
        if req.seed == 1 and arm == "treatment":
            return "pass", 0.01, StopReason.step_limit
        if req.seed == 2 and arm == "control":
            return "pass", 0.01, StopReason.refused_before_start
        if req.scenario == S2 and req.seed == 0:
            return "inconclusive", 0.01, StopReason.completed
        return treatment_wins(req, arm)

    run_study(store, design(), outcome)
    v = verdict(store, "st1")
    assert v.counts == {"recovered": 1, "regressed": 0, "unchanged": 0, "unknown": 1, "censored": 2,
                        "invalid": 2, "pending": 0, "superseded": 0}
    assert sum(v.counts.values()) == 6 and v.n == 1


def test_all_pairs_denominator_zero_fills_censored(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(primary=PrimaryMetric(check="solved", denominator="all_pairs")),
              lambda req, arm: ("pass", 0.01, StopReason.step_limit if arm == "treatment" and req.seed == 0
                                else StopReason.completed))
    v = verdict(store, "st1")
    assert v.n == 6 and v.mean_diff == pytest.approx(-2 / 6)


def test_all_pairs_denominator_excludes_invalid_setup(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(primary=PrimaryMetric(check="solved", denominator="all_pairs")),
              lambda req, arm: ("pass", 0.01, StopReason.refused_before_start if arm == "control" and req.seed == 0
                                else StopReason.completed))
    v = verdict(store, "st1")
    assert v.counts["invalid"] == 2 and v.n == 4 and v.mean_diff == 0.0


def test_pending_pairs_are_counted(tmp_path):
    store = Store(tmp_path)
    plan(store, design())
    v = verdict(store, "st1")
    assert v.counts["pending"] == 6 and v.decision == "inconclusive"


def test_treatment_not_exposed_is_inconclusive(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(), treatment_wins, config_of=lambda req: design().base_config)
    v = verdict(store, "st1")
    assert v.decision == "inconclusive" and "treatment_not_exposed" in v.reasons


def test_extra_config_difference_is_not_exposure(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(), treatment_wins,
              config_of=lambda req: {**req.config, "extra": 1} if "--treatment--" in req.run_id else req.config)
    assert "treatment_not_exposed" in verdict(store, "st1").reasons


SEEDS = tuple(range(10))


def _small_win(req, arm):  # treatment wins 2 seeds in 10 (a fifth of pairs), loses none
    win = req.seed % 10 in (0, 1) and arm == "treatment"
    return ("pass" if win else "fail"), 0.01, StopReason.completed


def _noisy_aa(store):
    """An A/A whose 20 pairs differ 6 times by chance, mostly toward treatment: its interval
    includes zero, but its upper edge (the old noise band) is wide."""
    flips = {0: "treatment", 1: "control", 2: "treatment"}
    run_study(store, design(study_id="aa1", kind="aa", seeds=SEEDS),
              lambda req, arm: ("pass" if flips.get(req.seed) == arm else "fail", 0.01, StopReason.completed))
    aa = verdict(store, "aa1")
    assert aa.decision == "no_effect" and aa.ci_low < 0 < aa.ci_high
    return aa


def _quarter_win(req, arm):  # treatment wins 1 seed in 4, loses none: a gain of +0.25
    win = req.seed % 4 == 0 and arm == "treatment"
    return ("pass" if win else "fail"), 0.01, StopReason.completed


def test_the_aa_sets_no_band_on_the_ab_mean(tmp_path):
    """Round 2: an interval excluding zero with the mean at min_effect was no_effect, because the mean
    sat inside the A/A's interval edge. The A/A is a calibration gate now, not a hurdle."""
    store = Store(tmp_path)
    aa = _noisy_aa(store)
    seeds = tuple(range(40))  # 80 pairs; +0.25 needs 74 against this A/A
    run_study(store, design(seeds=seeds, min_effect=0.25, sample_floor=1), _quarter_win)
    v = verdict(store, "st1")
    assert v.mean_diff == pytest.approx(0.25) and v.ci_low > 0
    assert v.mean_diff <= max(abs(aa.ci_low), abs(aa.ci_high))  # inside the old band: it would have been no_effect
    assert v.noise_band is None and v.pairs_required is not None and v.n >= v.pairs_required
    assert v.decision == "promote" and v.power_baseline == "aa1"
    assert v.decision_rule == "aa-gate-v2"


def test_a_gain_below_min_effect_is_no_effect_even_when_the_interval_excludes_zero(tmp_path):
    store = Store(tmp_path)
    _noisy_aa(store)
    seeds = tuple(range(40))
    run_study(store, design(seeds=seeds, min_effect=0.26, sample_floor=1), _quarter_win)
    v = verdict(store, "st1")
    assert v.ci_low > 0 and v.ci_high >= 0.26 and v.mean_diff < 0.26
    assert v.decision == "no_effect" and "below min_effect 0.26" in v.reasons[0]


def test_aa_interval_excluding_zero_blocks_the_scope(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(study_id="aa1", kind="aa"), treatment_wins)  # a broken A/A: arms differ
    aa = verdict(store, "aa1")
    assert aa.decision == "inconclusive" and "aa_interval_excludes_zero" in aa.reasons
    run_study(store, design(), treatment_wins)
    v = verdict(store, "st1")
    assert v.decision == "inconclusive" and "aa_blocks_scope" in v.reasons


def test_ab_without_a_logged_aa_is_inconclusive(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(), treatment_wins)
    v = verdict(store, "st1")
    assert v.decision == "inconclusive" and "no_aa_baseline" in v.reasons
    aa_first(store, design())  # logged after the A/B was registered: it does not count
    again = verdict(store, "st1")
    assert again == v and rechecks(store, "st1")[-1].matches
    late = Store(tmp_path / "ordered")
    aa_first(late, design())  # logged before the A/B is registered: it counts
    run_study(late, design(), treatment_wins)
    assert verdict(late, "st1").decision == "promote"


def test_aa_logged_after_the_ab_was_registered_does_not_count(tmp_path):
    """A clean A/A logged after the A/B's registration cannot back it, and a later blocking A/A
    cannot block it either."""
    store = Store(tmp_path)
    run_study(store, design(), treatment_wins)
    first = verdict(store, "st1")
    assert first.decision == "inconclusive" and "no_aa_baseline" in first.reasons
    aa_first(store, design(study_id="aa2"))
    assert compute_verdict(store, "st1").decision == "inconclusive"  # aa2 is ignored
    run_study(store, design(study_id="aa3", kind="aa"), treatment_wins)  # a broken A/A, also too late
    assert "aa_interval_excludes_zero" in verdict(store, "aa3").reasons
    assert "aa_blocks_scope" not in compute_verdict(store, "st1").reasons
    assert verdict(store, "st1") == first and rechecks(store, "st1")[-1].matches


def _record_all(store, requests, skip=()):
    for req in requests:
        if req.run_id in skip:
            continue
        arm = "treatment" if "--treatment--" in req.run_id else "control"
        rec = make_record(req.run_id, scenario=req.scenario, seed=req.seed, config=req.config)
        store.put_record(rec)
        grade(store, rec, "solved", "pass" if arm == "treatment" else "fail")


def test_a_verdict_with_pending_pairs_is_interim_and_never_official(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    requests = plan(store, design())
    early = verdict(store, "st1")  # before any run: every pair pending
    assert early.interim and early.counts["pending"] == 6 and early.decision == "inconclusive"
    assert "st1" not in official_verdicts(store)
    kinds = [(f["kind"], f.get("verdict", {}).get("study_id")) for f in store.findings()]
    assert ("verdict", "st1") not in kinds and ("verdict_interim", "st1") in kinds
    _record_all(store, requests)
    final = verdict(store, "st1")
    assert not final.interim and final.decision == "promote" and official_verdicts(store)["st1"] == final
    assert rechecks(store, "st1") == []  # the interim result was never official, so nothing to recheck


def test_runs_that_ended_without_a_record_are_unknown_not_pending(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    requests = plan(store, design())
    crashed = requests[1].run_id
    _record_all(store, requests, skip={crashed})
    assert verdict(store, "st1").interim  # its job may still run
    v = verdict(store, "st1", terminal={crashed})  # its job ended (a crash) without a record
    assert not v.interim and v.counts["pending"] == 0 and v.counts["unknown"] == 1
    assert official_verdicts(store)["st1"] == v


def test_the_official_verdict_stands_and_a_different_recompute_is_a_mismatch(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    _record_all(store, plan(store, design()))
    official = verdict(store, "st1")
    assert official.decision == "promote"
    path = store.study_dir("st1") / "design.json"
    stored = json.loads(path.read_text())
    stored["design"]["sample_floor"] = 1
    path.write_text(json.dumps(stored))  # an edit behind the store's back
    assert compute_verdict(store, "st1").decision == "inconclusive"
    assert verdict(store, "st1") == official  # never silently replaced
    check = rechecks(store, "st1")[-1]
    assert not check.matches and check.mismatch["decision"] == {"official": "promote", "recomputed": "inconclusive"}
    assert [f["kind"] for f in store.findings()].count("verdict") == 2  # the A/A's and the A/B's official verdicts


def test_verdict_below_the_power_requirement_is_preliminary(tmp_path):
    store = Store(tmp_path)
    aa = aa_first(store, design())  # 6 quiet pairs: sd floor sqrt(1/8)
    assert aa.discordant == 0 and aa.diff_sd == 0.0

    def censor_half(req, arm):  # three pairs end censored: 3 known pairs remain
        if req.seed in (1, 2) and req.scenario == S2 or (req.seed == 0 and req.scenario != S2 and arm == "control"):
            return "pass", 0.01, StopReason.step_limit
        return treatment_wins(req, arm)

    run_study(store, design(sample_floor=1), censor_half)
    v = verdict(store, "st1")
    assert v.n == 3 and v.pairs_required == 4 and v.decision == "preliminary"
    assert v.reasons == ("3 known pairs below the 4 the power check needs",)


def test_a_wide_aa_no_longer_rules_out_a_min_effect(tmp_path):
    """Under the band rule, min_effect 0.2 sat inside this A/A's band: preliminary however many pairs.
    Now it only needs enough pairs."""
    store = Store(tmp_path)
    aa = _noisy_aa(store)
    assert max(abs(aa.ci_low), abs(aa.ci_high)) >= 0.2
    assert aa.noise_band is None  # an A/A's own verdict sets no band on itself
    run_study(store, design(seeds=SEEDS, min_effect=0.2, sample_floor=1), treatment_wins)
    v = verdict(store, "st1")
    assert v.pairs_required is not None and v.n < v.pairs_required
    assert v.decision == "preliminary" and v.reasons == (f"20 known pairs below the {v.pairs_required} the power check needs",)


def test_pilot_needs_no_aa_and_is_capped_at_preliminary(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(kind="pilot", min_effect=0.0, sample_floor=1), treatment_wins)
    v = verdict(store, "st1")
    assert v.kind == "pilot" and v.decision == "preliminary" and v.mean_diff == 1.0
    assert v.reasons[0] == "pilot: capped at preliminary (the rule alone gives promote)"
    assert {e.kind for e in store.index("st1")} == {"ab"}  # the index schema is frozen: a pilot is indexed as an A/B


def test_aa_for_another_primary_check_is_no_baseline(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design(primary=PrimaryMetric(check="other")))
    run_study(store, design(), treatment_wins)
    assert "no_aa_baseline" in verdict(store, "st1").reasons


def test_pair_with_unmatched_start_states_is_invalid_and_inconclusive(tmp_path):
    store = Store(tmp_path)
    aa_first(store, design())
    for req in plan(store, design()):
        arm = "treatment" if "--treatment--" in req.run_id else "control"
        rec = make_record(req.run_id, scenario=req.scenario, seed=req.seed, config=req.config)
        if arm == "treatment" and req.scenario == S2 and req.seed == 0:
            rec = rec.model_copy(update={"start_state": snapshot({"done": False, "extra": 1})})
        store.put_record(rec)
        grade(store, rec, "solved", "pass" if arm == "treatment" else "fail")
    v = verdict(store, "st1")
    assert v.counts["invalid"] == 1 and v.counts["recovered"] == 5 and v.n == 5
    assert v.decision == "inconclusive" and "start_state_mismatch" in v.reasons


def test_mixed_product_revisions_are_refused(tmp_path):
    store = Store(tmp_path)
    requests = plan(store, design())
    for i, req in enumerate(requests):
        rec = make_record(req.run_id, scenario=req.scenario, seed=req.seed, config=req.config,
                          revision="rev1" if i % 2 else "rev2")
        store.put_record(rec)
        grade(store, rec, "solved", "pass")
    with pytest.raises(StaleEvidence, match="different product revisions"):
        verdict(store, "st1")


def test_runs_from_another_revision_than_the_design_are_refused(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(), treatment_wins, revision="rev2")
    with pytest.raises(StaleEvidence, match="not 'rev1'"):
        verdict(store, "st1")


def test_mixed_evaluator_versions_are_refused(tmp_path):
    store = Store(tmp_path)
    records = run_study(store, design(), treatment_wins)
    grade(store, records[0], "solved", "pass", version="e2")
    with pytest.raises(StaleEvidence, match="do not pool"):
        verdict(store, "st1")
    with pytest.raises(StaleEvidence, match="regrade"):
        verdict(store, "st1", evaluator_version="e2")
    assert verdict(store, "st1", evaluator_version="e1").evaluator_version == "e1"


def test_check_citing_another_record_is_refused(tmp_path):
    store = Store(tmp_path)
    records = run_study(store, design(), treatment_wins)
    from improveloop.checks import CheckResult
    store.add_check(CheckResult(run_id=records[0].run_id, record_sha256="a" * 64, check="solved", kind="outcome",
                                result="pass", evaluator_version="e1"))
    with pytest.raises(StaleEvidence, match="another record"):
        verdict(store, "st1")


def test_primary_check_must_be_an_outcome(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(primary=PrimaryMetric(check="tone")), treatment_wins)
    for e in store.index("st1"):
        grade(store, store.get_record(e.run_id), "tone", "pass", kind="diagnostic")
    assert "primary_check_is_not_an_outcome" in verdict(store, "st1").reasons


def test_check_guardrail(tmp_path):
    store = Store(tmp_path)
    d = design(guardrails=(Guardrail(metric=COST_PER_PAIR, higher_is_better=False, max_regression=1.0),
                           Guardrail(metric="no_leak", max_regression=0.0)))
    aa_first(store, d)
    records = run_study(store, d, treatment_wins)
    for r in records:
        grade(store, r, "no_leak", "fail" if "--treatment--" in r.run_id else "pass", kind="invariant")
    v = verdict(store, "st1")
    assert v.decision == "reject" and "guardrail_failed:no_leak" in v.reasons


def test_decisions_follow_a_fixed_order():
    assert DECISIONS == ("inconclusive", "preliminary", "no_effect", "reject", "promote")
    base = dict(kind="ab", problems=[], n=10, floor=5, mean=0.5, ci=(0.2, 0.8), min_effect=0.1,
                guardrails=[("cost_per_pair", "pass")])
    assert decide(**base)[0] == "promote"
    assert decide(**{**base, "guardrails": [("cost_per_pair", "fail")]})[0] == "reject"
    assert decide(**{**base, "min_effect": 0.5})[0] == "promote"  # the mean reaches min_effect
    assert decide(**{**base, "min_effect": 0.6})[0] == "no_effect"  # positive, but the mean is below min_effect
    assert decide(**{**base, "min_effect": 0.9})[0] == "reject"  # the whole interval lies below it
    assert decide(**{**base, "mean": -0.5, "ci": (-0.8, -0.2)})[0] == "reject"  # treatment worse
    assert decide(**{**base, "power_floor": 11})[0] == "preliminary"
    assert decide(**{**base, "power_problem": "no min_effect declared"})[0] == "preliminary"
    assert decide(**{**base, "kind": "pilot"})[0] == "preliminary"
    assert decide(**{**base, "kind": "pilot", "problems": ["treatment_not_exposed"]})[0] == "inconclusive"
    assert decide(**{**base, "ci": (-0.1, 0.8)})[0] == "no_effect"
    assert decide(**{**base, "ci": (0.0, 0.8)})[0] == "no_effect"  # the lower bound must be above zero
    assert decide(**{**base, "n": 3, "ci": (-0.1, 0.8)})[0] == "preliminary"
    assert decide(**{**base, "n": 3, "problems": ["treatment_not_exposed"]})[0] == "inconclusive"
    assert decide(**{**base, "guardrails": [("cost_per_pair", "unknown")]})[0] == "inconclusive"


def test_round_2_numbers_under_the_rule():
    """Round 2's A/B: +0.140, interval +0.070 to +0.219, 114 known pairs. At its registered min_effect
    0.20 it stays no_effect (now because the mean is below 0.20, not because of a band); a design
    with min_effect 0.10 would promote it."""
    r2 = dict(kind="ab", problems=[], n=114, floor=60, mean=0.140, ci=(0.070, 0.219),
              guardrails=[("cost_per_pair", "pass"), ("product:db_match", "pass")], power_floor=109)
    decision, reasons = decide(**r2, min_effect=0.20)
    assert decision == "no_effect" and "below min_effect 0.2" in reasons[0]
    assert decide(**r2, min_effect=0.10)[0] == "promote"


def _log_as_band_rule(path, **evidence):
    """A store whose st1 verdict was logged by the band rule (no decision_rule field), optionally
    with different evidence."""
    store = Store(path)
    aa_first(store, design())
    _record_all(store, plan(store, design()))
    fresh = compute_verdict(store, "st1")
    old = {k: x for k, x in fresh.model_dump(mode="json").items() if k != "decision_rule"}
    old.update(decision="no_effect", reasons=["inside the A/A noise band"], noise_band=1.0, **evidence)
    store.add_finding({"kind": "verdict", "verdict_sha256": "0" * 64, "verdict": old})
    return store


def test_a_verdict_logged_under_the_band_rule_is_rechecked_on_its_evidence(tmp_path):
    store = _log_as_band_rule(tmp_path / "same")
    assert verdict(store, "st1").decision == "no_effect"  # the logged decision stands
    check = rechecks(store, "st1")[-1]
    assert check.rule_changed and check.matches and check.recomputed["decision"] == "promote"
    other = _log_as_band_rule(tmp_path / "other", n=5)  # evidence that differs is still a mismatch
    verdict(other, "st1")
    check = rechecks(other, "st1")[-1]
    assert check.rule_changed and not check.matches and set(check.mismatch) == {"n"}


def test_study_verdict_cli_reports_a_rule_change_without_a_mismatch(tmp_path, capsys):
    from improveloop.cli import main
    store = _log_as_band_rule(tmp_path)
    assert main(["study", "verdict", "st1", "--root", str(store.root)]) == 0
    out = capsys.readouterr().out
    assert "st1: no_effect" in out and "earlier decision rule" in out and "current rule gives promote" in out
    assert "MISMATCH" not in out


def test_bootstrap_interval_depends_on_its_seed():
    diffs = [1.0, 0.0, -1.0, 1.0, 1.0, 0.0, 0.0, -1.0, 1.0, 0.0]
    intervals = {bootstrap_ci(diffs, confidence=0.9, samples=100, seed=s) for s in range(10)}
    assert len(intervals) > 1  # the seed is used
    for s in range(10):  # and the same seed always gives the same interval
        assert bootstrap_ci(diffs, confidence=0.9, samples=100, seed=s) == bootstrap_ci(
            diffs, confidence=0.9, samples=100, seed=s)


def test_bootstrap_is_deterministic():
    diffs = [1.0, 0.0, -1.0, 1.0, 1.0, 0.0]
    a = bootstrap_ci(diffs, confidence=0.95, samples=1000, seed=3)
    assert a == bootstrap_ci(diffs, confidence=0.95, samples=1000, seed=3)
    assert a[0] <= sum(diffs) / len(diffs) <= a[1]
    assert bootstrap_ci([], confidence=0.95, samples=1000, seed=3) is None
