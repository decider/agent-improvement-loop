"""Validate before spend, then grade stored runs once, append-only.

``validate`` checks everything that can be checked for free before any run or
judge call. ``run_validated`` refuses every run when validation fails.
``grade_runs`` appends results, never rewrites them, skips checks already
graded at the same record and evaluator version, and stops at the first error.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence

from ..boundary import Product, RunRequest
from ..checks import CheckResult
from ..families import bare, family_of, same_family
from ..records import RunRecord, ScenarioRef
from ..store import Store
from .base import KINDS, UNSTAMPED, Grader, GraderError, evaluator_version, finalize, grader_version

EVALUATOR = "evaluator_registered"  # findings kind: an evaluator version, its grader version and scenarios


class ValidationFailed(RuntimeError):
    def __init__(self, problems: list[str]):
        super().__init__("validation failed:\n- " + "\n- ".join(problems))
        self.problems = problems


def validate(product: Product, requests: Sequence[RunRequest], graders: Sequence[Grader], *,
             roles: Iterable[str] | None = None,
             allowed_judge_families: Collection[str] | None = None) -> list[str]:
    """Problems that must be fixed before any spend. Empty means valid.

    Checks: each scenario exists at that version; every grader is well formed,
    uniquely named and accepts the scenario; every role (default: the levers
    file's pinned roles) has exactly one route, matching its pin; every judge
    has a known, allowed family different from every routed model.
    """
    problems: list[str] = []
    known = {(s.id, s.version) for s in product.scenarios()}
    pins = product.levers().model_pins
    need = sorted(set(roles) if roles is not None else set(pins))

    names = [g.name for g in graders]
    problems += [f"grader name {n!r} used more than once" for n in sorted({n for n in names if names.count(n) > 1})]
    for g in graders:
        if g.kind not in KINDS:
            problems.append(f"grader {g.name!r} has unknown kind {g.kind!r}")
        if not g.version:
            problems.append(f"grader {g.name!r} has no version")

    route_models: set[str] = set()
    for req in requests:
        sc = req.scenario
        if (sc.id, sc.version) not in known:
            problems.append(f"{req.run_id}: scenario {sc.id} v{sc.version} does not exist")
        for g in graders:
            accepts = getattr(g, "accepts", None)
            if callable(accepts) and not accepts(sc):
                problems.append(f"{req.run_id}: grader {g.name!r} does not accept scenario {sc.id} v{sc.version}")
        by_role: dict[str, list[str]] = {}
        for route in req.routes:
            by_role.setdefault(route.role, []).append(route.model)
            route_models.add(route.model)
        for role in need:
            models = by_role.get(role, [])
            if not models:
                problems.append(f"{req.run_id}: role {role!r} has no route")
            elif len(models) > 1:
                problems.append(f"{req.run_id}: role {role!r} has {len(models)} routes")
            elif role in pins and bare(models[0]) != bare(pins[role]):
                problems.append(f"{req.run_id}: role {role!r} routes to {models[0]}, pinned to {pins[role]}")

    for g in graders:
        judge = getattr(g, "judge_model", None)
        if not judge:
            continue
        fam = family_of(judge)
        if fam is None:
            problems.append(f"judge {g.name!r}: model {judge} has an unknown family")
            continue
        if allowed_judge_families is not None and fam not in allowed_judge_families:
            problems.append(f"judge {g.name!r}: family {fam} is not allowed")
        for model in sorted(route_models):
            if same_family(judge, model) is not False:
                problems.append(f"judge {g.name!r}: {judge} may share a family with routed model {model}")
    return problems


def require_valid(product: Product, requests: Sequence[RunRequest], graders: Sequence[Grader], **kw: object) -> None:
    problems = validate(product, requests, graders, **kw)  # type: ignore[arg-type]
    if problems:
        raise ValidationFailed(problems)


def run_validated(product: Product, requests: Sequence[RunRequest], graders: Sequence[Grader], *,
                  store: Store | None = None, **kw: object) -> list[RunRecord]:
    """Validate everything first; run nothing if any problem is found."""
    require_valid(product, requests, graders, **kw)
    records = []
    for req in requests:
        record = product.run(req)
        if store is not None:
            store.put_record(record)
        records.append(record)
    return records


def register_evaluator(store: Store, graders: Sequence[Grader], scenarios: Sequence[ScenarioRef]) -> str:
    """Log once which grader version and scenarios an evaluator version stands for.

    Verdicts read this to match an A/A to a later A/B on a subset of its scenarios: same grader
    version (code, config, thresholds, judge models) and every A/B scenario, at its version,
    among the A/A's. Returns the evaluator version.
    """
    version = evaluator_version(graders, scenarios)
    if not any(f.get("kind") == EVALUATOR and f.get("evaluator_version") == version for f in store.findings()):
        store.add_finding({"kind": EVALUATOR, "evaluator_version": version, "grader_version": grader_version(graders),
                           "scenarios": sorted({f"{s.id}@v{s.version}" for s in scenarios})})
    return version


def grade_runs(store: Store, run_ids: Sequence[str], graders: Sequence[Grader], *,
               scenarios: Sequence[ScenarioRef] | None = None) -> list[CheckResult]:
    """Grade each run with each grader and append the results. Returns the new results.

    The evaluator version covers ``scenarios`` when given (each run's scenario
    must be among them, and the version is registered with ``register_evaluator``),
    else the run's own scenario. A check already stored for
    the same record and evaluator version is not graded again. The first grader
    error stops all grading; results appended before it stay.
    """
    names = [g.name for g in graders]
    if len(names) != len(set(names)):
        raise GraderError("grader names must be unique")
    shared = register_evaluator(store, graders, scenarios) if scenarios is not None else None
    allowed = {(s.id, s.version) for s in scenarios} if scenarios is not None else None
    added: list[CheckResult] = []
    for run_id in run_ids:
        record = store.get_record(run_id)
        sha = record.record_sha256()
        if allowed is not None and (record.scenario.id, record.scenario.version) not in allowed:
            raise GraderError(f"{run_id}: scenario {record.scenario.id} v{record.scenario.version} not in the evaluator")
        version = shared or evaluator_version(graders, [record.scenario])
        done = {c.check for c in store.checks(run_id) if c.record_sha256 == sha and c.evaluator_version == version}
        for grader in graders:
            if grader.name in done:
                continue
            try:
                result = grader.grade(record)
            except Exception as exc:
                raise GraderError(f"{run_id}: grader {grader.name!r} failed: {exc}") from exc
            if (result.run_id, result.record_sha256, result.check, result.kind) != (run_id, sha, grader.name, grader.kind):
                raise GraderError(f"{run_id}: grader {grader.name!r} returned a result for another run, record or check")
            if result.evaluator_version not in (UNSTAMPED, version):
                raise GraderError(f"{run_id}: grader {grader.name!r} stamped a foreign evaluator version")
            result = finalize(result.model_copy(update={"evaluator_version": version}), record)
            store.add_check(result)
            added.append(result)
    return added


def current_checks(store: Store, run_id: str) -> dict[str, CheckResult]:
    """The latest result per check that cites the stored record as it is now."""
    sha = store.get_record(run_id).record_sha256()
    out: dict[str, CheckResult] = {}
    for c in store.checks(run_id):
        if c.record_sha256 == sha:
            out[c.check] = c
    return out
