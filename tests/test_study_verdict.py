import pytest

from improveloop import StopReason, snapshot
from improveloop.store import Store
from improveloop.study import DECISIONS, Guardrail, PrimaryMetric, StaleEvidence, bootstrap_ci, decide, plan, verdict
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
                        "invalid": 2, "pending": 0}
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


def _small_win(req, arm):  # treatment wins 4 of 20 pairs, loses none
    win = req.seed in (0, 1) and arm == "treatment"
    return ("pass" if win else "fail"), 0.01, StopReason.completed


def test_aa_noise_band_turns_small_differences_into_no_effect(tmp_path):
    quiet = Store(tmp_path / "quiet_aa")
    quiet_aa = aa_first(quiet, design(seeds=SEEDS))  # an A/A with no differences: a band of 0
    assert quiet_aa.decision == "no_effect" and (quiet_aa.ci_low, quiet_aa.ci_high) == (0.0, 0.0)
    run_study(quiet, design(seeds=SEEDS), _small_win)
    assert verdict(quiet, "st1").decision == "promote"

    store = Store(tmp_path / "with_aa")
    flips = {0: "treatment", 1: "control", 2: "treatment"}  # A/A: 6 of 20 pairs differ by chance, both ways
    run_study(store, design(study_id="aa1", kind="aa", seeds=SEEDS),
              lambda req, arm: ("pass" if flips.get(req.seed) == arm else "fail", 0.01, StopReason.completed))
    aa = verdict(store, "aa1")
    assert aa.decision == "no_effect" and aa.ci_low < 0 < aa.ci_high
    run_study(store, design(seeds=SEEDS), _small_win)
    v = verdict(store, "st1")
    assert v.noise_band == pytest.approx(max(abs(aa.ci_low), abs(aa.ci_high)))
    assert v.ci_low > 0 and abs(v.mean_diff) <= v.noise_band
    assert v.decision == "no_effect" and v.reasons == ("inside the A/A noise band",)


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
    aa_first(store, design())  # an A/A for the same revision, evaluator version and primary check
    assert verdict(store, "st1").decision == "promote"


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
    base = dict(kind="ab", problems=[], n=10, floor=5, mean=0.5, ci=(0.2, 0.8), band=0.0, min_effect=0.1,
                guardrails=[("cost_per_pair", "pass")])
    assert decide(**base)[0] == "promote"
    assert decide(**{**base, "guardrails": [("cost_per_pair", "fail")]})[0] == "reject"
    assert decide(**{**base, "min_effect": 0.6})[0] == "reject"
    assert decide(**{**base, "band": 0.6})[0] == "no_effect"
    assert decide(**{**base, "ci": (-0.1, 0.8)})[0] == "no_effect"
    assert decide(**{**base, "n": 3, "ci": (-0.1, 0.8)})[0] == "preliminary"
    assert decide(**{**base, "n": 3, "problems": ["treatment_not_exposed"]})[0] == "inconclusive"
    assert decide(**{**base, "guardrails": [("cost_per_pair", "unknown")]})[0] == "inconclusive"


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
