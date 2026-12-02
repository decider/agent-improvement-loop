"""Setup reruns: rerun, on the record, the pairs a setup fault crashed before grading."""

from __future__ import annotations

import json

import pytest

import improveloop.loop as loop_module
from improveloop import RunRecord, StopReason
from improveloop.checks import CheckResult
from improveloop.cli import main
from improveloop.loop import Project, rerun_setup_faults, run_study
from improveloop.queue import Queue
from improveloop.store import Store
from improveloop.study import (is_setup_fault, official_verdicts, open_rerun, pair_is_setup_fault, plan, rechecks,
                               setup_reruns, summarize_study, verdict)
from improveloop.study.baseline import FINDING
from test_loop import aa_first, design, paid
from toy_project import ToyDesk, project

CRASH = ("run crashed before the desk finished, so it did not grade it: RateLimitError",)
REASON = "The provider account ran out of credits mid-study; credits were topped up."


def _broken(record: RunRecord, stop: StopReason) -> RunRecord:
    """The record of a run that stopped for ``stop`` before the desk graded it."""
    data = record.model_dump(mode="json")
    data.update(stop_reason=stop.value, product_checks=[])
    if stop is StopReason.error:
        data.update(evidence_complete=False, missing_evidence=list(CRASH))
    return RunRecord.model_validate(data)


class FlakyDesk(ToyDesk):
    """The toy desk; runs that ``fault(request)`` picks stop for ``stop`` (default: a crash)."""

    def __init__(self, fault=lambda req: False, stop=StopReason.error, revision="toy-rev-1", on_run=None):
        self.fault, self.stop, self._revision, self.on_run = fault, stop, revision, on_run

    def revision(self):
        return self._revision

    def run(self, request):
        if self.on_run is not None:
            self.on_run(request)
        record = super().run(request)
        return _broken(record, self.stop) if self.fault(request) else record


def flaky(**kw) -> Project:
    p = project()
    return Project(product=FlakyDesk(**kw), graders=p.graders, source_dir=p.source_dir, roles=p.roles)


def out_of_credits(req):  # seeds 1 and 2 of every case crash in both arms, as when the account ran dry
    return req.seed in (1, 2) and "--r0" in req.run_id


def crashed_study(root, study_id="c1", fault=out_of_credits):
    aa_first(root)
    r = run_study(flaky(fault=fault), design(study_id), root=root)
    assert r.problems == [] and not r.verdict.interim
    return r


# -- what is eligible


def _record(stop=StopReason.completed, check="pass"):
    req = design("x").planned()[0][0]
    record = ToyDesk().run(req)
    record = record if stop is StopReason.completed else _broken(record, stop)
    graded = None if check is None else CheckResult(run_id=record.run_id, record_sha256=record.record_sha256(),
                                                    check="product:resolved", kind="outcome", result=check,
                                                    evaluator_version="e1")
    return record, graded


def test_only_a_crash_before_grading_is_a_setup_fault():
    assert is_setup_fault(*_record(StopReason.error, None))
    assert is_setup_fault(*_record(StopReason.error, "inconclusive"))
    assert not is_setup_fault(*_record(StopReason.error, "pass"))  # graded after all: a known outcome
    for stop in (StopReason.step_limit, StopReason.cost_limit, StopReason.time_limit, StopReason.refused_before_start,
                 StopReason.completed, StopReason.unknown):
        assert not is_setup_fault(*_record(stop, "inconclusive")), stop
    complete = _record(StopReason.completed, None)[0]
    errored_but_complete = RunRecord.model_validate({**complete.model_dump(mode="json"), "stop_reason": "error"})
    assert not is_setup_fault(errored_but_complete, None)  # evidence complete: not a crash before grading
    assert not is_setup_fault(None, None)


def test_a_pair_is_eligible_only_with_a_crash_and_no_censored_or_invalid_arm():
    crash, done = _record(StopReason.error, None), _record(StopReason.completed, "fail")
    assert pair_is_setup_fault(crash[0], crash[0], crash[1], crash[1])
    assert pair_is_setup_fault(done[0], crash[0], done[1], crash[1])  # one arm crashed: the pair reruns
    assert not pair_is_setup_fault(done[0], done[0], done[1], done[1])
    for stop in (StopReason.step_limit, StopReason.refused_before_start):
        other = _record(stop, None)
        assert not pair_is_setup_fault(other[0], crash[0], other[1], crash[1]), stop
    assert not pair_is_setup_fault(None, crash[0], None, crash[1])  # a run with no record is not eligible


# -- the rerun and the verdict after it


def test_rerun_replaces_crashed_pairs_and_logs_a_superseding_official_verdict(tmp_path, capsys):
    first = crashed_study(tmp_path)
    store = Store(tmp_path)
    old = first.verdict
    assert old.counts["unknown"] == 20 and old.decision == "preliminary" and old.setup_rerun is None
    seen: list[bool] = []

    def recorded_first(request):  # the setup_rerun finding exists before any rerun job runs
        seen.append(bool(setup_reruns(store, "c1")))

    r = rerun_setup_faults(flaky(on_run=recorded_first), "c1", root=tmp_path, reason=REASON, by="lead",
                           at="2026-12-02T10:00:00Z")
    assert r.problems == [] and r.ran == 40 and seen and all(seen)
    (entry,) = setup_reruns(store, "c1")
    assert entry.reason == REASON and entry.by == "lead" and entry.reopens_sha256 == old.sha256()
    assert len(entry.pairs) == 20 and all(l.rerun.replicate == 1 and l.superseded.replicate == 0 for l in entry.pairs)
    link = entry.pairs[0]
    assert link.superseded.run_ids["control"].endswith("--r0") and link.rerun.run_ids["treatment"].endswith("--r1")

    new = r.verdict
    assert not new.interim and new.decision == "promote", r.text()
    assert new.setup_rerun == entry.id and new.supersedes_sha256 == old.sha256()
    assert new.counts["superseded"] == 20 and new.counts["pending"] == 0 and new.counts["unknown"] == 0
    assert new.counts["recovered"] == 12 and new.n == 30
    assert official_verdicts(store)["c1"] == new
    logged = [f["verdict_sha256"] for f in store.findings() if f["kind"] == FINDING and f["verdict"]["study_id"] == "c1"]
    assert logged == [old.sha256(), new.sha256()]  # the earlier official verdict stays in the log

    index = store.index("c1")
    assert len(index) == 100 and all(store.has_record(e.run_id) for e in index)  # originals kept, write-once
    summaries = summarize_study(store, "c1")
    assert summaries["control"].superseded == 20 and summaries["control"].runs == 30
    assert summaries["treatment"].unknown == 0 and "superseded by a setup rerun 20" in summaries["treatment"].text()

    assert verdict(store, "c1") == new  # a recheck, against the latest official verdict
    check = rechecks(store, "c1")[-1]
    assert check.matches and check.official_sha256 == new.sha256()
    assert main(["study", "verdict", "c1", "--root", str(tmp_path)]) == 0
    assert "recomputed: matches" in capsys.readouterr().out


def test_both_arms_rerun_when_one_arm_crashed(tmp_path):
    crashed_study(tmp_path, fault=lambda req: req.seed == 1 and "--treatment--case-0." in req.run_id
                  and "--r0" in req.run_id)
    r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    assert r.problems == [] and r.ran == 2
    (link,) = r.rerun.pairs
    assert (link.superseded.scenario.id, link.superseded.seed) == ("case-0", 1)
    assert set(link.rerun.run_ids) == {"control", "treatment"}
    assert all(Store(tmp_path).has_record(rid) for rid in link.rerun.run_ids.values())
    assert r.verdict.counts["superseded"] == 1 and r.verdict.counts["unknown"] == 0


def test_replicates_count_up_from_the_highest_for_that_scenario_and_seed(tmp_path):
    aa_first(tmp_path)
    d = design("c3").model_copy(update={"replicates": 2})
    run_study(flaky(fault=lambda req: req.seed == 0 and "--case-1." in req.run_id), d, root=tmp_path)
    r = rerun_setup_faults(flaky(), "c3", root=tmp_path, reason=REASON, dry_run=True)
    reps = sorted((l.superseded.replicate, l.rerun.replicate) for l in r.rerun.pairs)
    assert reps == [(0, 2), (1, 3)]  # both replicates of case-1 seed 0 crashed: new numbers 2 and 3


def test_dry_run_lists_pairs_and_worst_case_and_spends_nothing(tmp_path, capsys):
    aa_first(tmp_path)
    assert run_study(flaky(fault=out_of_credits), paid("c2"), root=tmp_path, campaign="paid", max_usd=10).problems == []
    store = Store(tmp_path)
    before = (store.findings(), store.index("c2"), Queue(tmp_path / "queue.sqlite3").jobs())
    r = rerun_setup_faults(flaky(), "c2", root=tmp_path, reason=REASON, campaign="paid", dry_run=True)
    assert r.problems == [] and r.dry_run and r.ran == 0 and r.verdict is None
    assert len(r.rerun.pairs) == 20 and r.worst_case["usd"] == pytest.approx(40 * 0.1)
    assert (store.findings(), store.index("c2"), Queue(tmp_path / "queue.sqlite3").jobs()) == before
    assert main(["study", "rerun", "c2", "--project", "toy_project", "--root", str(tmp_path), "--reason", REASON,
                 "--campaign", "paid", "--dry-run"]) == 0
    assert "DRY RUN" in capsys.readouterr().out and store.findings() == before[0]


def test_a_reason_is_required(tmp_path):
    crashed_study(tmp_path)
    store = Store(tmp_path)
    before = store.findings()
    for reason in ("", "   "):
        r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=reason)
        assert any("reason is required" in p for p in r.problems) and r.ran == 0
    assert store.findings() == before
    with pytest.raises(SystemExit):
        main(["study", "rerun", "c1", "--project", "toy_project", "--root", str(tmp_path)])


def test_refused_without_an_official_verdict(tmp_path):
    plan(Store(tmp_path), design("c1"))  # registered, nothing run
    r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    assert any("no official verdict" in p for p in r.problems)


def test_refused_with_pending_pairs(tmp_path):
    aa_first(tmp_path)
    store = Store(tmp_path)
    requests = plan(store, design("c1"))
    missing = requests[0].run_id
    for req in requests:
        if req.run_id != missing:
            record = FlakyDesk(fault=out_of_credits).run(req)
            store.put_record(record)
            from improveloop.grading import grade_runs
            grade_runs(store, [req.run_id], project().graders, scenarios=design("c1").scenarios)
    assert not verdict(store, "c1", terminal={missing}).interim  # official: that job was taken as ended
    r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)  # the queue knows no such job: pending
    assert any("pending" in p for p in r.problems) and not setup_reruns(store, "c1")


def test_refused_when_the_product_revision_changed(tmp_path):
    crashed_study(tmp_path)
    r = rerun_setup_faults(flaky(revision="toy-rev-2"), "c1", root=tmp_path, reason=REASON)
    assert any("revision changed" in p for p in r.problems) and not setup_reruns(Store(tmp_path), "c1")


@pytest.mark.parametrize("stop", [StopReason.step_limit, StopReason.refused_before_start])
def test_censored_and_invalid_runs_are_never_rerun(tmp_path, stop):
    aa_first(tmp_path)
    run_study(flaky(fault=out_of_credits, stop=stop), design("c1"), root=tmp_path)
    r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    assert any("no pair is eligible" in p for p in r.problems) and r.ran == 0


def test_completed_runs_are_never_rerun(tmp_path):
    aa_first(tmp_path)
    run_study(project(), design("c1"), root=tmp_path)
    r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    assert any("no pair is eligible" in p for p in r.problems)


def test_a_rerun_that_crashes_again_may_be_rerun_once_more(tmp_path):
    crashed_study(tmp_path)
    store = Store(tmp_path)
    still_dry = lambda req: req.seed == 2 and "--r1" in req.run_id  # seed 2 crashes again on the first rerun
    second = rerun_setup_faults(flaky(fault=still_dry), "c1", root=tmp_path, reason=REASON)
    assert second.problems == [] and second.verdict.counts["unknown"] == 10 and not second.verdict.interim
    third = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason="Credits ran out again; topped up further.")
    assert third.problems == [] and len(third.rerun.pairs) == 10  # only the rerun pairs that crashed again
    assert {(l.superseded.replicate, l.rerun.replicate) for l in third.rerun.pairs} == {(1, 2)}
    v = third.verdict
    assert v.supersedes_sha256 == second.verdict.sha256() and v.setup_rerun == third.rerun.id
    assert v.counts["superseded"] == 30 and v.counts["unknown"] == 0 and v.decision == "promote"
    assert official_verdicts(store)["c1"] == v
    assert len(setup_reruns(store, "c1")) == 2  # each rerun recorded
    assert verdict(store, "c1") == v and rechecks(store, "c1")[-1].official_sha256 == v.sha256()
    again = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    assert any("no pair is eligible" in p for p in again.problems)  # a rerun that completed is never rerun


def test_an_interrupted_rerun_stays_interim_and_resumes_under_its_keys(tmp_path, monkeypatch, capsys):
    first = crashed_study(tmp_path)
    store = Store(tmp_path)
    monkeypatch.setattr(loop_module, "run_workers", lambda *a, **k: [])  # interrupted: nothing ran
    r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    assert r.verdict.interim and r.verdict.counts["pending"] == 20
    assert open_rerun(store, "c1").id == r.rerun.id and official_verdicts(store)["c1"] == first.verdict
    assert main(["study", "verdict", "c1", "--root", str(tmp_path)]) == 0
    assert "INTERIM" in capsys.readouterr().out
    monkeypatch.undo()
    resumed = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    assert resumed.problems == [] and resumed.resumed and resumed.rerun == r.rerun and resumed.ran == 40
    assert len(setup_reruns(store, "c1")) == 1 and not resumed.verdict.interim
    assert official_verdicts(store)["c1"].supersedes_sha256 == first.verdict.sha256()


# -- nothing else replaces an official verdict


def test_no_verdict_replaces_the_official_one_without_a_setup_rerun(tmp_path):
    first = crashed_study(tmp_path)
    store = Store(tmp_path)
    forged = first.verdict.model_copy(update={"decision": "promote", "supersedes_sha256": first.verdict.sha256(),
                                              "setup_rerun": "c1--setup-rerun-1"})
    store.add_finding({"kind": FINDING, "verdict_sha256": forged.sha256(), "verdict": forged.model_dump(mode="json")})
    assert official_verdicts(store)["c1"] == first.verdict
    assert verdict(store, "c1") == first.verdict  # still the write-once rule: a recheck


def test_a_setup_rerun_naming_a_pair_that_did_not_crash_makes_the_verdict_inconclusive(tmp_path):
    first = crashed_study(tmp_path)
    store = Store(tmp_path)
    r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON, dry_run=True)
    good = next(e for e in store.index("c1") if e.seed == 0 and e.arm == "control")  # a completed pair
    link = r.rerun.pairs[0]
    forged_old = link.superseded.model_copy(update={"seed": 0, "scenario": good.scenario})
    forged_new = link.rerun.model_copy(update={"seed": 0, "scenario": good.scenario})
    forged = r.rerun.model_copy(update={"pairs": (link.model_copy(update={"superseded": forged_old,
                                                                         "rerun": forged_new}),)})
    store.add_finding(forged.finding())
    v = verdict(store, "c1")
    assert v.interim  # its rerun pair has no runs yet
    assert "setup_rerun_of_ineligible_pair" in v.reasons and first.verdict == official_verdicts(store)["c1"]


def test_an_old_verdict_without_the_superseded_count_still_rechecks_cleanly(tmp_path):
    crashed_study(tmp_path)
    path = tmp_path / "findings.jsonl"
    rows = [json.loads(line) for line in path.read_text().splitlines()]
    for row in rows:
        if row["kind"] == FINDING and row["verdict"]["study_id"] == "c1":
            row["verdict"]["counts"].pop("superseded")
            for key in ("setup_rerun", "supersedes_sha256"):
                row["verdict"].pop(key)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows))
    verdict(Store(tmp_path), "c1")
    assert rechecks(Store(tmp_path), "c1")[-1].matches


def test_study_verdict_logs_the_superseding_verdict_once_the_rerun_runs_have_records(tmp_path, monkeypatch, capsys):
    first = crashed_study(tmp_path)
    store = Store(tmp_path)
    real = loop_module.run_workers
    monkeypatch.setattr(loop_module, "run_workers", lambda *a, **k: [])
    r = rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    real(Queue(tmp_path / "queue.sqlite3"), store, FlakyDesk(), campaign="default")  # the queue finishes later
    from improveloop.grading import grade_runs
    grade_runs(store, [rid for l in r.rerun.pairs for rid in l.rerun.run_ids.values()], project().graders,
               scenarios=design("c1").scenarios)
    assert main(["study", "verdict", "c1", "--root", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "NEW OFFICIAL VERDICT" in out and first.verdict.sha256() in out and "promote" in out
    assert main(["study", "verdict", "c1", "--root", str(tmp_path)]) == 0
    assert "recomputed: matches" in capsys.readouterr().out


def test_integration_and_promotion_read_the_superseding_verdict(tmp_path):
    from improveloop.grading import grader_version
    from improveloop.study import StudyDesign
    from improveloop.study.integration import integration_problems
    first = crashed_study(tmp_path)
    store = Store(tmp_path)
    bundle = StudyDesign(**{**design("i1").model_dump(), "kind": "integration", "lever": None,
                            "levers": ("instructions.triage",), "harm_margin": 0.1, "integrates": ("c1",)})
    gv = grader_version(project().graders)
    assert any("preliminary" in p for p in integration_problems(store, bundle, revision="toy-rev-1", grader_version=gv))
    rerun_setup_faults(flaky(), "c1", root=tmp_path, reason=REASON)
    assert integration_problems(store, bundle, revision="toy-rev-1", grader_version=gv) == []
    assert first.verdict.sha256() not in {f.sha256() for f in official_verdicts(store).values()}
