"""One study, end to end: validate, plan, queue, run, grade, decide, log.

This is the glue the skills and the command line call. Every step uses the
engine modules; nothing here makes its own decisions.
"""

from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

import yaml

from .boundary import Product, RunRequest
from .execute import run_workers
from .grading import Grader, evaluator_version, grade_runs, grader_version, validate
from .queue import ZERO, Amounts, Queue, QueueError, UnboundedCost, is_paid, worst_case
from .queue.budget import fits
from .store import Store
from .study import StudyDesign, guardrail_problems, plan, summarize_study, verdict
from .study.integration import integration_problems
from .study.power import PowerCheck, check_power
from .study.summary import SampleSummary
from .study.verdict import Verdict


@dataclass(frozen=True)
class Project:
    """A product plus the graders that judge it. Loaded from ``module`` or ``module:attr``,
    where the attribute is a callable returning a Project, or a module defining
    ``product()`` and ``graders()``."""

    product: Product
    graders: tuple[Grader, ...]
    source_dir: Path
    roles: tuple[str, ...] | None = None


def load_project(spec: str) -> Project:
    module_name, _, attr = spec.partition(":")
    module = importlib.import_module(module_name)
    if attr:
        project = getattr(module, attr)()
        if not isinstance(project, Project):
            raise TypeError(f"{spec} must return an improveloop.loop.Project")
        return project
    factory: Callable[[], Project] | None = getattr(module, "project", None)
    if factory is not None:
        return factory()
    product, graders = module.product(), tuple(module.graders())
    return Project(product=product, graders=graders, source_dir=Path(module.__file__ or ".").resolve().parent)


CURRENT = "CURRENT"
SCENARIO_LISTS = ("scenarios", "parent_scenarios")


def fill_design(raw: dict[str, Any], product: Product) -> dict[str, Any]:
    """Fill a design template from the product, before validation.

    ``parent_revision: CURRENT`` becomes ``product.revision()``. A scenario listed
    by id and version gets the ``split`` and ``tags`` the product declares for it,
    where the template leaves them out. Fields the template states are kept as
    written (``run_study`` refuses a split that differs from the product's).
    Unknown scenarios are left alone; validation reports them before any run.
    """
    out = dict(raw)
    if out.get("parent_revision") == CURRENT:
        out["parent_revision"] = product.revision()
    known = {(s.id, s.version): s for s in product.scenarios()}
    for key in SCENARIO_LISTS:
        refs = []
        for ref in out.get(key) or []:
            found = known.get((ref.get("id"), ref.get("version"))) if isinstance(ref, dict) else None
            if found is not None:
                ref = {"split": found.split, "tags": list(found.tags), **ref}
            refs.append(ref)
        if key in out:
            out[key] = refs
    return out


def load_design_file(path: str | Path, product: Product | None = None) -> StudyDesign:
    """Load and validate a design YAML. With a product, fill it first (``fill_design``)."""
    raw = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if product is not None and isinstance(raw, dict):
        raw = fill_design(raw, product)
    return StudyDesign.model_validate(raw)


def split_problems(product: Product, design: StudyDesign) -> list[str]:
    """Scenarios whose split differs from the split the product declares for that id and
    version. Running one would log a held-out case as dev, or the reverse."""
    declared = {(s.id, s.version): s.split for s in product.scenarios()}
    problems = []
    for key in SCENARIO_LISTS:
        for ref in getattr(design, key):
            want = declared.get((ref.id, ref.version))
            if want is not None and want != ref.split:
                problems.append(f"{key}: scenario {ref.id} v{ref.version} has split {ref.split}, "
                                f"but the product declares {want}")
    return problems


@dataclass
class StudyResult:
    study_id: str
    problems: list[str] = field(default_factory=list)
    ran: int = 0
    verdict: Verdict | None = None
    summaries: dict[str, SampleSummary] = field(default_factory=dict)
    power: PowerCheck | None = None

    def text(self) -> str:
        if self.problems:
            return "Refused before any run:\n" + "\n".join(f"- {p}" for p in self.problems)
        lines = [f"Study {self.study_id}: {self.ran} runs executed."]
        if self.power is not None and self.power.required_pairs is not None:
            lines.append(self.power.text())
        if self.verdict is not None:
            v = self.verdict
            lines.append(f"Decision: {v.decision}" + (f" ({'; '.join(v.reasons)})" if v.reasons else ""))
            lines.append(f"Pairs: {dict(v.counts)}")
            if v.mean_diff is not None:
                lines.append(f"Mean paired difference: {v.mean_diff:+.3f}, interval [{v.ci_low}, {v.ci_high}]")
        for _, summary in sorted(self.summaries.items()):
            lines.append(summary.text())
        return "\n".join(lines)


def budget_problems(queue: Queue, campaign: str, requests: Sequence[RunRequest], *,
                    max_usd: float | None, max_calls: int | None) -> list[str]:
    """Problems with affording these runs: a paid route with no USD ceiling, or a summed
    worst case above what is left (ceiling minus committed spend and reservations).
    A new campaign is judged by the ceilings it would be created with."""
    try:
        found = queue.campaign(campaign)
        ceil_usd, ceil_calls, committed = found.max_usd, found.max_calls, queue.committed(campaign)
    except QueueError:
        ceil_usd, ceil_calls, committed = max_usd, max_calls, ZERO
    if any(is_paid(r) for r in requests) and ceil_usd is None:
        return [f"campaign {campaign} has no USD ceiling and the design has a paid route; set --max-usd"]
    total = ZERO
    for r in requests:
        try:
            cost = worst_case(r)
        except UnboundedCost as exc:
            return [str(exc)]
        total = Amounts(None if total.usd is None or cost.usd is None else total.usd + cost.usd,
                        None if total.calls is None or cost.calls is None else total.calls + cost.calls)
    if not fits(committed, total, ceil_usd, ceil_calls):
        return [f"the study's worst case {total.as_dict()} exceeds what is left in campaign {campaign} "
                f"(ceilings usd={ceil_usd}, calls={ceil_calls}; committed {committed.as_dict()})"]
    return []


def run_study(project: Project, design: StudyDesign, *, root: str | Path, campaign: str = "default",
              max_usd: float | None = None, max_calls: int | None = None, workers: int = 4,
              at: str | None = None, changed_paths: Sequence[str] | None = None) -> StudyResult:
    """Validate before spend, then plan, queue, run, grade and decide one study.

    A design whose ``parent_revision`` is ``CURRENT`` runs against the product's
    current revision. A scenario whose split differs from the product's is refused.

    ``changed_paths`` (the candidate's changed files, relative to the product's
    source directory) are checked against the levers file before any run.

    An ``ab`` or ``integration`` design must pass the power check (``study.power.check_power``):
    a matching A/A logged before it, and enough planned known pairs to detect ``min_effect`` at
    alpha 0.05 two-sided and power 0.80. There is no way to skip it; a ``pilot`` design is
    exempt and its verdict is capped at preliminary.

    An ``integration`` design is refused unless every study it ``integrates`` has an official
    ``promote`` A/B verdict on this revision and grader version, and its delta is exactly the union
    of their deltas (``study.integration.integration_problems``).
    """
    store = Store(root)
    if design.parent_revision == CURRENT:
        design = StudyDesign.model_validate({**design.model_dump(mode="json"),
                                             "parent_revision": project.product.revision()})
    result = StudyResult(study_id=design.study_id)
    manifest = project.product.levers()
    requests = [r for r, _ in design.planned()]
    result.problems = design.check_levers(manifest) + guardrail_problems(design)
    if changed_paths is not None:
        result.problems += manifest.check_change(list(changed_paths))
    result.problems += validate(project.product, requests, project.graders, roles=project.roles)
    result.problems += split_problems(project.product, design)
    if design.parent_revision != project.product.revision():
        result.problems.append(f"design parent revision {design.parent_revision} is not the product's "
                               f"current revision {project.product.revision()}")
    queue = Queue(Path(root) / "queue.sqlite3")
    if not result.problems:
        todo = [r for r in requests if not store.has_record(r.run_id)]
        result.problems += budget_problems(queue, campaign, todo, max_usd=max_usd, max_calls=max_calls)
        result.problems += integration_problems(
            store, design, revision=design.parent_revision, grader_version=grader_version(project.graders),
            evaluator_version=evaluator_version(project.graders, design.scenarios))
        result.power = check_power(store, design, grader_version=grader_version(project.graders),
                                   evaluator_version=evaluator_version(project.graders, design.scenarios))
        result.problems += list(result.power.problems)
    if result.problems:
        return result

    requests = plan(store, design, manifest=manifest, at=at)
    try:
        queue.campaign(campaign)
    except QueueError:
        queue.create_campaign(campaign, max_usd=max_usd, max_calls=max_calls)
    index = {e.run_id: e for e in store.index(design.study_id)}
    for request in requests:
        if store.has_record(request.run_id):
            continue
        queue.submit(key=request.run_id, campaign=campaign, request=request, index=index[request.run_id],
                     source_dir=project.source_dir)
    outcomes = run_workers(queue, store, project.product, workers=workers, campaign=campaign)
    result.ran = len(outcomes)

    run_ids = [r.run_id for r in requests if store.has_record(r.run_id)]
    grade_runs(store, run_ids, project.graders, scenarios=design.scenarios)
    result.verdict = verdict(store, design.study_id, at=at)
    result.summaries = summarize_study(store, design.study_id)
    return result


def designs_from(paths: Sequence[str | Path], product: Product | None = None) -> list[StudyDesign]:
    return [load_design_file(p, product) for p in paths]


def as_dict(result: StudyResult) -> dict[str, Any]:
    return {
        "study_id": result.study_id,
        "problems": result.problems,
        "ran": result.ran,
        "verdict": result.verdict.model_dump(mode="json") if result.verdict else None,
        "summaries": {k: v.model_dump(mode="json") for k, v in result.summaries.items()},
        "power": result.power.model_dump(mode="json") if result.power else None,
    }
