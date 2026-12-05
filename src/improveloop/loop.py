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
from .records import ScenarioRef
from .store import IndexEntry, Store
from .study import StudyDesign, guardrail_problems, plan, summarize_study, verdict
from .study import heldout
from .study.baseline import official_heads, registered_at
from .study.confirmation import confirmation_problems
from .study.design import ARMS, load_design
from .study.evidence import StaleEvidence, now, scenario_key
from .study.integration import integration_problems
from .study.reconfirm import reconfirm_problems
from .study.power import PowerCheck, check_power
from .study.reruns import RerunLink, RerunPair, SetupRerun, rerun_pairs, setup_reruns
from .study.summary import SampleSummary
from .study.verdict import Verdict, open_rerun, rerun_candidates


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


def summed_worst_case(requests: Sequence[RunRequest]) -> Amounts:
    """The summed worst case of these runs (``queue.worst_case`` each). Raises ``UnboundedCost``."""
    total = ZERO
    for r in requests:
        cost = worst_case(r)
        total = Amounts(None if total.usd is None or cost.usd is None else total.usd + cost.usd,
                        None if total.calls is None or cost.calls is None else total.calls + cost.calls)
    return total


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
    try:
        total = summed_worst_case(requests)
    except UnboundedCost as exc:
        return [str(exc)]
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

    A held-out confirmation (an integration with ``confirms``) is refused unless it runs only unexposed
    held-out scenarios and freezes the candidate of an integration that decided ``promote`` on this
    revision and grader version (``study.confirmation.confirmation_problems``). Its power check borrows
    that integration's A/A.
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
        result.problems += reconfirm_problems(store, design, revision=design.parent_revision,
                                              before=registered_at(store, design.study_id))
        result.problems += confirmation_problems(
            store, design, revision=design.parent_revision, grader_version=grader_version(project.graders),
            evaluator_version=evaluator_version(project.graders, design.scenarios),
            before=registered_at(store, design.study_id))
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


@dataclass
class RerunResult:
    """What ``rerun_setup_faults`` did, or would do with ``dry_run``."""

    study_id: str
    problems: list[str] = field(default_factory=list)
    dry_run: bool = False
    resumed: bool = False  # an open setup rerun was resumed under its recorded keys
    rerun: SetupRerun | None = None
    worst_case: dict[str, float | int | None] | None = None
    ran: int = 0
    verdict: Verdict | None = None
    summaries: dict[str, SampleSummary] = field(default_factory=dict)

    def text(self) -> str:
        if self.problems:
            return "Refused; nothing was recorded or submitted:\n" + "\n".join(f"- {p}" for p in self.problems)
        assert self.rerun is not None
        r = self.rerun
        head = ("DRY RUN, nothing recorded or submitted. Would rerun" if self.dry_run else
                "Resumed setup rerun" if self.resumed else "Recorded setup rerun")
        lines = [f"{head} {r.id} of study {r.study_id}: {len(r.pairs)} pairs, both arms each "
                 f"({2 * len(r.pairs)} runs).", f"Reason: {r.reason}",
                 f"Reopens official verdict {r.reopens_sha256}."]
        for link in r.pairs:
            old, new = link.superseded, link.rerun
            lines.append(f"- {scenario_key(old.scenario)} seed {old.seed}: replicate {old.replicate} "
                         f"({old.run_ids.get('control')}, {old.run_ids.get('treatment')}) -> replicate {new.replicate}")
        if self.worst_case is not None:
            lines.append(f"Worst-case cost: {self.worst_case}")
        if not self.dry_run:
            lines.append(f"{self.ran} runs executed.")
        if self.verdict is not None:
            v = self.verdict
            label = "INTERIM (rerun pairs still pending; not citable)" if v.interim else (
                f"New official verdict (supersedes {v.supersedes_sha256})" if v.setup_rerun == r.id else "Verdict")
            lines.append(f"{label}: {v.decision}" + (f" ({'; '.join(v.reasons)})" if v.reasons else ""))
            lines.append(f"Pairs: {dict(v.counts)}")
            if v.mean_diff is not None:
                lines.append(f"Mean paired difference: {v.mean_diff:+.3f}, interval [{v.ci_low}, {v.ci_high}]")
        for _, summary in sorted(self.summaries.items()):
            lines.append(summary.text())
        return "\n".join(lines)


def _rerun_requests(design: StudyDesign, rerun: SetupRerun) -> list[tuple[RunRequest, IndexEntry]]:
    """Both arms of every rerun pair: the design's config per arm, routes and limits, new run ids."""
    out = []
    for link in rerun.pairs:
        pair = link.rerun
        for arm in ARMS:
            rid = pair.run_ids[arm]
            out.append((RunRequest(run_id=rid, scenario=pair.scenario, seed=pair.seed, config=design.arm_config(arm),
                                   routes=design.routes, limits=design.limits),
                        IndexEntry(run_id=rid, study_id=design.study_id, arm=arm, scenario=pair.scenario,
                                   seed=pair.seed, replicate=pair.replicate, kind=design.index_kind)))
    return out


def rerun_setup_faults(project: Project, study_id: str, *, root: str | Path, reason: str, by: str = "unknown",
                       campaign: str = "default", max_usd: float | None = None, max_calls: int | None = None,
                       workers: int = 4, dry_run: bool = False, at: str | None = None) -> RerunResult:
    """Rerun the pairs a setup fault destroyed, under new replicates, and log the study's new official verdict.

    Only pairs ``study.reruns.pair_is_setup_fault`` accepts are rerun: at least one arm crashed before the
    product could grade it, and the other crashed too or completed. Censored, invalid-setup and completed
    pairs never are. Both arms of each pair rerun with the design's config, routes and limits, on the
    registered product revision, under replicate (the highest for that scenario and seed) + 1 and new
    submission keys, through the budgeted queue.

    Refused (nothing recorded or submitted) without a reason, before the study has an official verdict,
    with pairs pending, when the product revision changed since registration, when nothing is eligible,
    or when the runs do not fit the campaign. A ``setup_rerun`` finding is logged before any submission;
    the verdict then leaves the superseded pairs out and, once every rerun pair has a record, logs a new
    official verdict that supersedes the old one. If the study already has an open setup rerun (recorded,
    but no official verdict includes it yet), that rerun is resumed under its recorded keys instead.
    ``dry_run`` lists the pairs and the worst-case cost and records and spends nothing.
    """
    store = Store(root)
    result = RerunResult(study_id=study_id, dry_run=dry_run)
    reason = (reason or "").strip()
    if not reason:
        result.problems.append("a reason is required: say which setup fault destroyed the pairs and how it was fixed")
    try:
        design, integrity = load_design(store, study_id)
    except FileNotFoundError:
        result.problems.append(f"no study {study_id} in {root}")
        return result
    result.problems += [f"the stored design has a problem: {p}" for p in integrity]
    revision = project.product.revision()
    if revision != design.parent_revision:
        result.problems.append(f"the product revision changed since registration: {revision}, not "
                               f"{design.parent_revision}; a rerun must run the registered revision")
    head = official_heads(store).get(study_id)
    if head is None:
        result.problems.append("the study has no official verdict yet; finish the run first "
                               "(improveloop study verdict)")
    if result.problems:
        return result
    assert head is not None
    rerun = open_rerun(store, study_id)
    result.resumed = rerun is not None
    if rerun is None:
        try:
            candidates, pending = rerun_candidates(store, study_id)
        except StaleEvidence as exc:
            result.problems.append(f"the study's evidence cannot be read: {exc}")
            return result
        if pending:
            result.problems.append(f"{pending} pairs are still pending; let them finish (or end their jobs) first")
        if not candidates:
            result.problems.append("no pair is eligible: a setup rerun is only for pairs where a run crashed before "
                                   "the product could grade it (stop reason error, incomplete evidence, no grade); "
                                   "never for censored, invalid-setup or completed runs")
        if result.problems:
            return result
        scenarios = {scenario_key(sc): sc for sc in design.scenarios}
        top: dict[tuple[str, int | None], int] = {}
        known = [(scenario_key(e.scenario), e.seed, e.replicate) for e in store.index(study_id)]
        for sk, seed, rep in known + list(rerun_pairs(setup_reruns(store, study_id))):
            top[(sk, seed)] = max(top.get((sk, seed), -1), rep)
        links = []
        for (sk, seed, rep), c_id, t_id in sorted(candidates, key=repr):
            new = top[(sk, seed)] = top.get((sk, seed), rep) + 1
            sc: ScenarioRef = scenarios[sk]
            links.append(RerunLink(
                superseded=RerunPair(scenario=sc, seed=seed, replicate=rep, run_ids={"control": c_id, "treatment": t_id}),
                rerun=RerunPair(scenario=sc, seed=seed, replicate=new,
                                run_ids={arm: design.run_id(arm, sc, seed, new) for arm in ARMS})))
        rerun = SetupRerun(id=f"{study_id}--setup-rerun-{len(setup_reruns(store, study_id)) + 1}", study_id=study_id,
                           reason=reason, reopens_sha256=head[1]["verdict_sha256"], design_sha256=design.sha256(),
                           product_revision=revision, pairs=tuple(links), by=by, at=at or now())
    result.rerun = rerun
    pairs = _rerun_requests(design, rerun)
    requests = [r for r, _ in pairs]
    try:
        result.worst_case = summed_worst_case(requests).as_dict()
    except UnboundedCost as exc:
        result.problems.append(str(exc))
    result.problems += validate(project.product, requests, project.graders, roles=project.roles)
    queue = Queue(Path(root) / "queue.sqlite3")
    todo = [r for r in requests if not store.has_record(r.run_id)]
    if not result.problems:
        result.problems += budget_problems(queue, campaign, todo, max_usd=max_usd, max_calls=max_calls)
    if result.problems or dry_run:
        return result

    if not result.resumed:
        store.add_finding(rerun.finding())  # the record of why, before anything is submitted
    indexed = {e.run_id for e in store.index(study_id)}
    for request, entry in pairs:
        if entry.run_id not in indexed:
            store.add_index(entry)
    for link in rerun.pairs:
        heldout.log_exposure(store, link.rerun.scenario, "run", run_ids=tuple(link.rerun.run_ids.values()),
                             by=by, reason=f"setup rerun {rerun.id}", at=at)
    try:
        queue.campaign(campaign)
    except QueueError:
        queue.create_campaign(campaign, max_usd=max_usd, max_calls=max_calls)
    for request, entry in pairs:
        if not store.has_record(request.run_id):
            queue.submit(key=request.run_id, campaign=campaign, request=request, index=entry,
                         source_dir=project.source_dir)
    result.ran = len(run_workers(queue, store, project.product, workers=workers, campaign=campaign))
    grade_runs(store, [r.run_id for r in requests if store.has_record(r.run_id)], project.graders,
               scenarios=design.scenarios)
    result.verdict = verdict(store, study_id, at=at)
    result.summaries = summarize_study(store, study_id)
    return result


def rerun_as_dict(result: RerunResult) -> dict[str, Any]:
    return {
        "study_id": result.study_id,
        "problems": result.problems,
        "dry_run": result.dry_run,
        "resumed": result.resumed,
        "rerun": result.rerun.model_dump(mode="json") if result.rerun else None,
        "worst_case": result.worst_case,
        "ran": result.ran,
        "verdict": result.verdict.model_dump(mode="json") if result.verdict else None,
        "summaries": {k: v.model_dump(mode="json") for k, v in result.summaries.items()},
    }
