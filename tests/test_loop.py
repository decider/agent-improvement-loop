import json
import subprocess
import sys
from pathlib import Path

import yaml

from improveloop.boundary import Limits, ModelRoute as RouteModel
from improveloop.queue import Queue, current_worker

from improveloop.cli import main
from improveloop.loop import Project, load_design_file, load_project, run_study
from improveloop.store import Store
from improveloop.study import StudyDesign
from toy_project import SCENARIOS, project


def design(study_id, kind="ab", delta=None, lever="instructions.triage", floor=8, min_effect=0.3, seeds=(0, 1, 2)):
    return StudyDesign(
        study_id=study_id, kind=kind, hypothesis="The fixed triage prompt routes refunds correctly.",
        lever=None if kind == "aa" else lever, delta={} if kind == "aa" else (delta or {"prompt.variant": "fixed"}),
        base_config={"prompt.variant": "weak"}, primary={"check": "product:resolved"},
        disproved_if="No gain on refund cases.", min_effect=min_effect, guardrails=({"metric": "cost_per_pair", "max_regression": 0.0},),
        sample_floor=floor, stop_rule="All planned pairs run.", scenarios=tuple(SCENARIOS), seeds=seeds,
        parent_revision="toy-rev-1", parent_scenarios=tuple(SCENARIOS),
        routes=({"role": "product.agent", "transport": "scripted", "model": "scripted-desk"},),
    )


def aa_first(root, p=None):
    """The free A/A every toy A/B needs before the power check lets it run."""
    r = run_study(p or project(), design("aa-first", kind="aa"), root=root)
    assert r.problems == [] and r.verdict.decision == "no_effect", r.text()
    return r


def test_real_fix_promotes_and_placebo_does_not(tmp_path):
    p = project()
    aa = run_study(p, design("aa-1", kind="aa"), root=tmp_path, at="2026-11-29T00:00:00Z")
    assert aa.problems == [] and aa.verdict.decision == "no_effect"
    fix = run_study(p, design("fix-1"), root=tmp_path, at="2026-11-29T00:01:00Z")
    assert fix.verdict.decision == "promote", fix.text()
    assert fix.verdict.counts["recovered"] == 12 and fix.verdict.counts["regressed"] == 0
    placebo = run_study(p, design("placebo-1", delta={"prompt.variant": "placebo"}), root=tmp_path,
                        at="2026-11-29T00:02:00Z")
    assert placebo.verdict.decision == "no_effect"
    kinds = [f.get("kind") for f in Store(tmp_path).findings()]
    assert kinds.count("verdict") == 3


def test_below_floor_is_preliminary(tmp_path):
    run_study(project(), design("aa-small", kind="aa"), root=tmp_path)
    r = run_study(project(), design("small", floor=50), root=tmp_path)
    assert r.verdict.decision == "preliminary"


def test_refused_before_spend_when_lever_is_wrong(tmp_path):
    r = run_study(project(), design("bad", lever="no.such.lever"), root=tmp_path)
    assert r.problems and r.ran == 0 and not Store(tmp_path).findings()


def test_refused_when_parent_revision_is_stale(tmp_path):
    d = design("stale").model_copy(update={"parent_revision": "old"})
    r = run_study(project(), d, root=tmp_path)
    assert any("revision" in p for p in r.problems) and r.ran == 0


def test_rerun_does_not_rerun_finished_runs(tmp_path):
    p = project()
    aa_first(tmp_path, p)
    first = run_study(p, design("fix-2"), root=tmp_path)
    again = run_study(p, design("fix-2"), root=tmp_path)
    assert first.ran == 60 and again.ran == 0


def test_cli_study_run_and_summary(tmp_path, capsys):
    path, aa_path = tmp_path / "design.yaml", tmp_path / "aa.yaml"
    path.write_text(yaml.safe_dump(design("cli-1").model_dump(mode="json")))
    aa_path.write_text(yaml.safe_dump(design("cli-aa", kind="aa").model_dump(mode="json")))
    root = tmp_path / "runs"
    assert main(["study", "run", str(aa_path), "--project", "toy_project", "--root", str(root)]) == 0
    capsys.readouterr()
    assert main(["--json", "study", "run", str(path), "--project", "toy_project", "--root", str(root)]) == 0
    out = json.loads(capsys.readouterr().out)
    assert out["verdict"]["decision"] == "promote"
    assert main(["summary", "cli-1", "--root", str(root)]) == 0
    assert "passed product:resolved" in capsys.readouterr().out
    assert main(["review", "--study", "cli-1", "--root", str(root), "--out", str(tmp_path / "rev")]) == 0
    assert (tmp_path / "rev" / "review.md").exists()


def test_cli_levers_check(tmp_path, capsys):
    assert main(["levers", "check", "--levers", "examples/levers.example.yaml", "graders/x.py"]) == 1
    assert "protected" in capsys.readouterr().out


PAID = ({"role": "product.agent", "transport": "api", "model": "vendor/model-a"},)


def paid(study_id, cost=0.1):
    return design(study_id).model_copy(update={"routes": tuple(RouteModel(**r) for r in PAID),
                                                "limits": Limits(max_cost_usd=cost, max_steps=5)})


def test_paid_route_without_a_usd_ceiling_is_refused(tmp_path, capsys):
    r = run_study(project(), paid("p1"), root=tmp_path)
    assert any("no USD ceiling" in p for p in r.problems) and r.ran == 0 and not Store(tmp_path).findings()
    path = tmp_path / "paid.yaml"
    path.write_text(yaml.safe_dump(paid("p2").model_dump(mode="json")))
    args = ["study", "run", str(path), "--project", "toy_project", "--root", str(tmp_path / "cli")]
    assert main(args) == 1 and "no USD ceiling" in capsys.readouterr().out
    aa_first(tmp_path / "cli")
    assert main(args + ["--campaign", "capped", "--max-usd", "7"]) == 0  # 60 runs x 0.1 fit in 7


def test_study_whose_summed_worst_case_exceeds_the_ceiling_is_refused(tmp_path):
    r = run_study(project(), paid("p1"), root=tmp_path, max_usd=5.5)  # 60 runs x 0.1 = 6.0 > 5.5
    assert any("exceeds what is left" in p for p in r.problems) and r.ran == 0
    queue = Queue(tmp_path / "queue.sqlite3")
    queue.create_campaign("c", max_usd=6.5)
    req, entry = paid("other", cost=1.0).planned()[0]
    queue.submit(key=req.run_id, campaign="c", request=req, index=entry, source_dir=project().source_dir)
    assert queue.claim(current_worker()) is not None  # 1.0 now reserved, 5.5 left
    r = run_study(project(), paid("p2"), root=tmp_path, campaign="c")
    assert any("exceeds what is left" in p for p in r.problems) and r.ran == 0
    aa_first(tmp_path)
    assert run_study(project(), paid("p3"), root=tmp_path, max_usd=6.0, campaign="fits").ran == 60


def test_changed_protected_path_is_refused_before_any_run(tmp_path):
    r = run_study(project(), design("chg"), root=tmp_path, changed_paths=["graders/x.py", "notes.md"])
    assert r.problems == ["protected: graders/x.py", "not a lever: notes.md"] and r.ran == 0
    aa_first(tmp_path)
    assert run_study(project(), design("chg2"), root=tmp_path, changed_paths=[]).problems == []


GIT_PROJECT = """
import dataclasses
from pathlib import Path
from toy_project import project as toy

def project():
    return dataclasses.replace(toy(), source_dir=Path(__file__).parent / "repo")
"""


def test_cli_changed_from_reads_git_diff_in_the_source_dir(tmp_path, capsys):
    repo = tmp_path / "repo"
    (repo / "graders").mkdir(parents=True)
    (repo / "graders" / "x.py").write_text("A = 1\n")
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid"]
    subprocess.run(git[:1] + ["init", "-q", str(repo)], check=True)
    subprocess.run(git + ["-C", str(repo), "add", "."], check=True)
    subprocess.run(git + ["-C", str(repo), "commit", "-qm", "base"], check=True)
    (tmp_path / "gitproj.py").write_text(GIT_PROJECT)
    path = tmp_path / "design.yaml"
    path.write_text(yaml.safe_dump(design("git-1").model_dump(mode="json")))
    args = ["study", "run", str(path), "--project", "gitproj", "--project-path", str(tmp_path),
            "--root", str(tmp_path / "runs"), "--changed-from", "HEAD"]
    try:
        aa = tmp_path / "aa.yaml"
        aa.write_text(yaml.safe_dump(design("git-aa", kind="aa").model_dump(mode="json")))
        assert main(["study", "run", str(aa), "--project", "gitproj", "--project-path", str(tmp_path),
                     "--root", str(tmp_path / "runs")]) == 0
        assert main(args) == 0  # nothing changed
        capsys.readouterr()
        (repo / "graders" / "x.py").write_text("A = 2\n")
        assert main(args[:-3] + [str(tmp_path / "runs2"), "--changed-from", "HEAD"]) == 1
        assert "protected: graders/x.py" in capsys.readouterr().out
    finally:
        sys.modules.pop("gitproj", None)
        sys.path[:] = [p for p in sys.path if p != str(Path(tmp_path).resolve())]


def test_load_project_from_module():
    assert load_project("toy_project").product.name == "toy-desk"


def test_each_run_is_indexed_once(tmp_path):
    p = project()
    run_study(p, design("aa-idx", kind="aa"), root=tmp_path)
    ids = [e.run_id for e in Store(tmp_path).index("aa-idx")]
    assert len(ids) == len(set(ids)) == 60


def test_cost_guardrail_defaults_to_lower_is_better():
    from improveloop.study import Guardrail
    assert Guardrail(metric="cost_per_pair", max_regression=0.0).higher_is_better is False
    assert Guardrail(metric="product:db_match", max_regression=0.0).higher_is_better is True


def test_cost_guardrail_pointing_the_wrong_way_is_refused(tmp_path):
    d = design("wrong-way").model_copy(update={"guardrails": (
        {"metric": "cost_per_pair", "higher_is_better": True, "max_regression": 0.0},)})
    d = type(d).model_validate(d.model_dump(mode="json"))
    r = run_study(project(), d, root=tmp_path)
    assert any("higher_is_better: false" in p for p in r.problems) and r.ran == 0

def template(study_id, kind="aa"):
    """A checked-in style template: CURRENT revision, scenarios by id and version only."""
    raw = design(study_id, kind=kind).model_dump(mode="json")
    refs = [{"id": s.id, "version": s.version} for s in SCENARIOS]
    return {**raw, "parent_revision": "CURRENT", "scenarios": refs, "parent_scenarios": refs}


class SplitDesk(type(project().product)):
    """The toy desk, with its last scenario declared held-out."""

    def scenarios(self):
        return [s.model_copy(update={"split": "heldout"}) if s.id == "case-9" else s for s in SCENARIOS]


def split_project():
    p = project()
    return Project(product=SplitDesk(), graders=p.graders, source_dir=p.source_dir, roles=p.roles)


def test_load_design_file_fills_current_revision_split_and_tags(tmp_path):
    path = tmp_path / "t.yaml"
    path.write_text(yaml.safe_dump(template("fill-1")))
    d = load_design_file(path, SplitDesk())
    assert d.parent_revision == "toy-rev-1"
    by_id = {s.id: s for s in d.scenarios}
    assert by_id["case-9"].split == "heldout" and by_id["case-0"].tags == ("refund",)
    assert load_design_file(path).parent_revision == "CURRENT"  # no product: nothing filled


def test_run_study_fills_a_current_revision(tmp_path):
    d = design("cur-1", kind="aa").model_copy(update={"parent_revision": "CURRENT"})
    r = run_study(project(), d, root=tmp_path)
    assert r.problems == [] and r.ran == 60
    assert Store(tmp_path).get_design("cur-1")["design"]["parent_revision"] == "toy-rev-1"


def test_cli_study_run_accepts_a_current_template(tmp_path, capsys):
    root = tmp_path / "runs"
    for sid, kind in (("tpl-aa", "aa"), ("tpl-ab", "ab")):
        (tmp_path / f"{sid}.yaml").write_text(yaml.safe_dump(template(sid, kind)))
    assert main(["study", "run", str(tmp_path / "tpl-aa.yaml"), "--project", "toy_project", "--root", str(root)]) == 0
    capsys.readouterr()
    assert main(["--json", "study", "run", str(tmp_path / "tpl-ab.yaml"), "--project", "toy_project",
                 "--root", str(root)]) == 0
    # Tags come from the product, so the four refund cases are recognised and recovered.
    assert json.loads(capsys.readouterr().out)["verdict"]["counts"]["recovered"] == 12


def test_split_that_differs_from_the_product_is_refused_before_spend(tmp_path):
    r = run_study(split_project(), design("split-1", kind="aa"), root=tmp_path)  # lists case-9 as dev
    assert any("case-9" in p and "heldout" in p for p in r.problems), r.problems
    assert r.ran == 0 and not Store(tmp_path).findings()


def test_cli_study_verdict_labels_interim_results_and_reports_a_mismatch(tmp_path, capsys):
    from improveloop.study import plan
    root = tmp_path / "runs"
    aa_first(root)
    store = Store(root)
    plan(store, design("early"))
    assert main(["study", "verdict", "early", "--root", str(root)]) == 0  # every pair pending
    out = capsys.readouterr().out
    assert "INTERIM" in out and "nothing official logged" in out
    r = run_study(project(), design("early"), root=root)  # the runs arrive; the official verdict is logged now
    assert r.verdict.decision == "promote" and not r.verdict.interim
    assert main(["study", "verdict", "early", "--root", str(root)]) == 0
    assert "recomputed: matches" in capsys.readouterr().out
    path = store.study_dir("early") / "design.json"
    stored = json.loads(path.read_text())
    stored["design"]["sample_floor"] = 1
    path.write_text(json.dumps(stored))  # an edit behind the store's back
    assert main(["study", "verdict", "early", "--root", str(root)]) == 1
    assert "MISMATCH" in capsys.readouterr().out


class CrashingDesk(type(project().product)):
    """The toy desk, crashing on one run: its job ends unknown, with no record."""

    def run(self, request):
        if request.run_id.endswith("--treatment--case-0.v1--s0--r0"):
            raise RuntimeError("desk crashed")
        return super().run(request)


def test_a_crashed_run_is_unknown_and_the_verdict_is_official(tmp_path):
    p = project()
    aa_first(tmp_path)
    crashing = Project(product=CrashingDesk(), graders=p.graders, source_dir=p.source_dir, roles=p.roles)
    r = run_study(crashing, design("crash-1"), root=tmp_path)
    assert r.problems == [] and not r.verdict.interim
    assert r.verdict.counts["pending"] == 0 and r.verdict.counts["unknown"] == 1
    from improveloop.study import official_verdicts
    assert official_verdicts(Store(tmp_path))["crash-1"] == r.verdict


def test_every_example_design_validates():
    root = Path(__file__).resolve().parents[1]
    paths = sorted((root / "examples").rglob("*.yaml")) + sorted((root / "products").glob("*/studies/*.yaml"))
    designs = [p for p in paths if "study_id" in p.read_text()]
    assert designs
    for path in designs:
        d = load_design_file(path)
        assert d.kind in ("aa", "pilot") or d.min_effect > 0, path
