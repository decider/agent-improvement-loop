"""Tau2Product: tau2-bench's built-in text agent on airline tasks, behind the product boundary."""

from __future__ import annotations

import hashlib
import threading
import traceback
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Literal

from improveloop import (
    AgentInfo,
    Event,
    LeverManifest,
    ProductRef,
    RunRecord,
    RunRequest,
    ScenarioRef,
    StopReason,
    Usage,
    canonical_sha256,
    load_levers,
    snapshot,
)

from improveloop.families import same_family

from . import convert, data
from .agent import TemplateError, agent_factory, load_template
from .routes import RolePlan, SetupRefusal, plan_routes
from .scripted import make_agent_factory, make_user_class

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
DOMAIN = "airline"
SCENARIO_PREFIX = "tau2-airline/"
SCENARIO_VERSION = 1  # tied to the pinned tau2 commit; bump when the pin moves
HELDOUT_PERCENT = 20
SPLIT_SALT = "tau2-airline-split-v1"
INLINE_STATE_LIMIT = 256_000  # bytes of canonical JSON kept inline in a snapshot

Scorer = Literal["auto", "semantic", "substring"]


def split_for(task_id: str) -> Literal["dev", "heldout"]:
    """Deterministic split: about HELDOUT_PERCENT of task ids, chosen by hash, are held out."""
    bucket = int(hashlib.sha256(f"{SPLIT_SALT}:{task_id}".encode()).hexdigest()[:8], 16) % 100
    return "heldout" if bucket < HELDOUT_PERCENT else "dev"


def scenario_id(task_id: str) -> str:
    return f"{SCENARIO_PREFIX}{task_id}"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _short(text: str, limit: int = 2000) -> str:
    return text if len(text) <= limit else text[: limit - 3] + "..."


# Package modules that never run inside a run (study tooling, demos, command-line
# entry points). Editing them must not change the product revision, or every
# A/A baseline would be voided by a docs or demo edit.
TOOLING_MODULES = frozenset({"__main__.py", "designs.py", "loop_demo.py", "demo.py", "baseline.py"})


def files_sha256(root: Path, package: str = "tau2_baseline", extra: Iterable[str] = ()) -> str:
    """Hash of the product's own files that affect a run: the package (minus
    ``TOOLING_MODULES``), any ``extra`` globs (relative to ``root``) and the levers file."""
    digest = hashlib.sha256()
    paths = sorted(p for p in (root / package).rglob("*")
                   if p.is_file() and "__pycache__" not in p.parts and p.suffix in {".py", ".md", ".yaml", ".json"}
                   and not (p.parent == root / package and p.name in TOOLING_MODULES))
    for pattern in extra:
        paths += sorted(p for p in root.glob(pattern) if p.is_file() and "__pycache__" not in p.parts)
    paths.append(root / "levers.yaml")
    for path in paths:
        digest.update(path.relative_to(root).as_posix().encode() + b"\0")
        digest.update(path.read_bytes() + b"\0")
    return digest.hexdigest()


_REGISTERED: set[str] = set()
_REGISTRY_LOCK = threading.Lock()  # queue workers run products in threads


def _register_agent(name: str, factory) -> str:
    from tau2.registry import registry

    with _REGISTRY_LOCK:
        if name not in _REGISTERED:
            if registry.get_agent_factory(name) is None:
                registry.register_agent_factory(factory, name)
            _REGISTERED.add(name)
    return name


def _register_user(name: str, cls) -> str:
    from tau2.registry import registry

    with _REGISTRY_LOCK:
        if name not in _REGISTERED:
            try:
                registry.get_user_constructor(name)
            except KeyError:
                registry.register_user(cls, name)
            _REGISTERED.add(name)
    return name


def limited_orchestrator(base, max_cost_usd: float | None):
    """Rebuild tau2's half-duplex orchestrator with a spend limit and a start-state capture.

    tau2 has no spend limit. After each turn the subclass sums the cost of the
    model calls so far; past the limit, or when a call's cost is unknown, it
    stops the run and records why in ``cost_stop``.
    """
    from tau2.data_model.simulation import TerminationReason
    from tau2.orchestrator.orchestrator import Orchestrator, Role

    class LimitedOrchestrator(Orchestrator):
        cost_stop: str | None = None
        start_db: dict | None = None
        result: Any = None

        def initialize(self):
            super().initialize()
            self.start_db = self.environment.tools.db.model_dump(mode="json")

        def _check_termination(self):
            super()._check_termination()
            if self.done or max_cost_usd is None or self.to_role == Role.ENV:
                return
            spent, unknown = convert.known_cost(self.trajectory)
            if unknown or spent >= max_cost_usd:
                self.cost_stop = "unknown" if unknown else "exceeded"
                self.done = True
                self.termination_reason = TerminationReason.MAX_STEPS  # tau2 has no cost reason

        def run(self):
            self.result = super().run()
            return self.result

    return LimitedOrchestrator(
        domain=base.domain, agent=base.agent, user=base.user, environment=base.environment, task=base.task,
        max_steps=base.max_steps, max_errors=base.max_errors, seed=base.seed, solo_mode=base.solo_mode,
        simulation_id=base.simulation_id, validate_communication=base.validate_communication,
        timeout=base.timeout, call_context=base.call_context,
    )


class Tau2Product:
    """tau2-bench's own ``LLMAgent`` on the airline domain.

    Levers: the agent's prompt template file and agent LLM settings
    (``levers.yaml``). The policy, tasks, user simulator and graders come from
    the pinned tau2 package and data and are protected.

    Subclasses swap the agent through the hooks below (``_agents``, ``_plan``,
    ``_prepare_agent``, ``_participant_names``, ``_build_orchestrator``,
    ``_events``, ``_usage``); routes, limits, grading, state capture and the
    record stay here.
    """

    name = "tau2-baseline"
    package = "tau2_baseline"

    def __init__(self, *, root: str | Path | None = None, data_dir: str | Path | None = None,
                 communicate_scorer: Scorer = "auto", inline_state_limit: int = INLINE_STATE_LIMIT,
                 check_keys: bool = True, quiet: bool = True):
        self.quiet = quiet  # silence tau2's own debug logging; the record is the evidence
        self.root = Path(root) if root is not None else PRODUCT_ROOT
        self.data_dir = data.locate(data_dir)
        self.communicate_scorer = communicate_scorer
        self.inline_state_limit = inline_state_limit
        self.check_keys = check_keys

    # -- boundary --------------------------------------------------------------

    def revision(self) -> str:
        settings = canonical_sha256({"communicate_scorer": self.communicate_scorer,
                                     "inline_state_limit": self.inline_state_limit})
        commit = data.installed_tau2_commit() or ("unknown" if data.tau2_installed() else "not-installed")
        return f"tau2@{commit};product@{files_sha256(self.root, self.package)[:16]};settings@{settings[:8]}"

    def levers(self) -> LeverManifest:
        return load_levers(self.root / "levers.yaml")

    def scenarios(self) -> list[ScenarioRef]:
        tasks = data.read_tasks(self.data_dir)
        splits = data.read_splits(self.data_dir)
        out = []
        for task in tasks:
            tid = str(task["id"])
            crit = task.get("evaluation_criteria") or {}
            tags = ["tau2", DOMAIN]
            tags += [f"tau2-{name}" for name in ("train", "test") if tid in splits.get(name, [])]
            if any(a.get("name") and a.get("requestor", "assistant") == "assistant" for a in crit.get("actions") or []):
                tags.append("has-actions")
            if crit.get("communicate_info"):
                tags.append("has-communicate-info")
            out.append(ScenarioRef(id=scenario_id(tid), version=SCENARIO_VERSION, split=split_for(tid), tags=tuple(tags)))
        return out

    def run(self, request: RunRequest) -> RunRecord:
        started = _now()
        if self.quiet:
            try:
                from loguru import logger  # installed with tau2

                logger.disable("tau2")
            except ImportError:
                pass
        agents = self._agents(request)
        try:
            setup = self._setup(request)
        except (SetupRefusal, TemplateError, data.DataError) as exc:
            return self._refused(request, agents, str(exc), started)
        try:
            return self._execute(request, setup, agents, started)
        except SetupRefusal as exc:  # raised while building participants, before any model call
            return self._refused(request, agents, str(exc), started)
        except Exception as exc:  # a bug outside the simulation; still return a closed record
            return self._failed(request, agents, exc, started, setup)

    # -- hooks a subclass may replace ----------------------------------------------

    def _agents(self, request: RunRequest) -> tuple[AgentInfo, ...]:
        agent_route = next((r for r in request.routes if r.role == "agent"), None)
        return (AgentInfo(agent_id=convert.AGENT_ID, role="agent", model=agent_route.model if agent_route else None),)

    def _plan(self, request: RunRequest, manifest: LeverManifest) -> dict[str, RolePlan]:
        allowed = {k for lever in manifest.levers for k in lever.config_keys}
        return plan_routes(request.routes, request.config, allowed_config=allowed,
                           pins=manifest.model_pins, check_keys=self.check_keys)

    def _prepare_agent(self, request: RunRequest, plans: dict[str, RolePlan]) -> dict:
        """Agent-specific setup, checked before any model call; merged into the setup."""
        return {"template": load_template(self.root)}

    def _build_orchestrator(self, config, task, request: RunRequest):
        from tau2.runner.build import build_text_orchestrator

        return build_text_orchestrator(config, task, seed=request.seed, simulation_id=request.run_id)

    def _events(self, messages: list, setup: dict) -> list[dict]:
        return convert.events_from_messages(messages)

    def _usage(self, messages: list, plans: dict[str, RolePlan], setup: dict) -> list[Usage]:
        return [convert.role_usage(messages, role="agent", tau2_role="assistant", model=plans["agent"].model,
                                   scripted=plans["agent"].scripted)]

    # -- setup -----------------------------------------------------------------

    def _setup(self, request: RunRequest) -> dict:
        sid = request.scenario.id
        if not sid.startswith(SCENARIO_PREFIX):
            raise SetupRefusal(f"scenario {sid!r} is not an airline scenario of this product")
        if request.scenario.version != SCENARIO_VERSION:
            raise SetupRefusal(f"scenario {sid!r} version {request.scenario.version} is not {SCENARIO_VERSION}")
        if not data.tau2_installed():
            raise SetupRefusal(f"tau2 is not installed; install {data.TAU2_PIP_SPEC!r}")
        commit = data.installed_tau2_commit()
        if commit is not None and commit != data.TAU2_COMMIT:
            raise SetupRefusal(f"installed tau2 is commit {commit}, this product pins {data.TAU2_COMMIT}")
        task_id = sid[len(SCENARIO_PREFIX):]
        task = next((t for t in data.read_tasks(self.data_dir) if str(t["id"]) == task_id), None)
        if task is None:
            raise SetupRefusal(f"no airline task with id {task_id!r}")
        data.prepare(self.data_dir)
        manifest = self.levers()
        plans = self._plan(request, manifest)
        agent_setup = self._prepare_agent(request, plans)
        all_scripted = all(p.scripted for p in plans.values())
        scorer = self.communicate_scorer
        if scorer == "auto":
            scorer = "substring" if all_scripted else "semantic"
        if scorer == "semantic" and all_scripted:
            raise SetupRefusal("the semantic communicate grader calls a model; an all-scripted run must use substring")
        facts = list((task.get("evaluation_criteria") or {}).get("communicate_info") or [])
        judge_model = None
        if scorer == "semantic":
            from tau2.config import DEFAULT_SEMANTIC_COMMUNICATE_MODEL

            judge_model = DEFAULT_SEMANTIC_COMMUNICATE_MODEL
            agent_plan = plans["agent"]
            if facts and not agent_plan.scripted and same_family(judge_model, agent_plan.model) is not False:
                raise SetupRefusal(
                    f"the communicate grader {judge_model!r} would judge an agent of the same or an unknown "
                    f"family ({agent_plan.model!r}); use an agent model from another family")
            if facts and self.check_keys:
                from .routes import missing_keys

                lacking = missing_keys(judge_model, "api", {})
                if lacking:
                    raise SetupRefusal(f"the communicate grader {judge_model!r} needs {lacking} (not set)")
        return {"task": task, "plans": plans, "scorer": scorer, "judge_model": judge_model, "facts": facts,
                **agent_setup}

    # -- execution -------------------------------------------------------------

    def _participant_names(self, plans: dict[str, RolePlan], setup: dict) -> tuple[str, str]:
        agent_plan, user_plan = plans["agent"], plans["user"]
        template = setup["template"]
        if agent_plan.scripted:
            agent = _register_agent(f"improveloop-scripted-{agent_plan.script}", make_agent_factory(agent_plan.script))
        else:
            agent = _register_agent(f"improveloop-template-{hashlib.sha256(template.encode()).hexdigest()[:12]}",
                                    agent_factory(template))
        if user_plan.scripted:
            user = _register_user("improveloop-scripted-user", make_user_class())
        else:
            from tau2.config import DEFAULT_USER_IMPLEMENTATION

            user = DEFAULT_USER_IMPLEMENTATION
        return agent, user

    def _execute(self, request: RunRequest, setup: dict, agents, started: str) -> RunRecord:
        from tau2.config import DEFAULT_MAX_STEPS
        from tau2.data_model.semantic_communication import CommunicateScoring
        from tau2.data_model.simulation import TextRunConfig
        from tau2.data_model.tasks import Task
        from tau2.runner.simulation import run_simulation

        plans: dict[str, RolePlan] = setup["plans"]
        agent_name, user_name = self._participant_names(plans, setup)
        limits = request.limits
        config = TextRunConfig(
            domain=DOMAIN, agent=agent_name, user=user_name,
            llm_agent=plans["agent"].model, llm_args_agent=plans["agent"].llm_args,
            llm_user=plans["user"].model, llm_args_user=plans["user"].llm_args,
            max_steps=limits.max_steps or DEFAULT_MAX_STEPS, timeout=limits.timeout_s, seed=request.seed,
            communicate_scoring=CommunicateScoring(scorer=setup["scorer"]),
        )
        task = Task.model_validate(setup["task"])
        base = self._build_orchestrator(config, task, request)
        orch = limited_orchestrator(base, limits.max_cost_usd)

        sim, crash, eval_error = None, None, None
        try:
            sim = run_simulation(orch)
        except Exception as exc:
            if orch.result is not None:  # the conversation finished; tau2's grading failed
                sim, eval_error = orch.result, exc
                sim.reward_info = None
            else:
                crash = exc

        messages = list(sim.messages or []) if sim is not None else list(getattr(orch, "trajectory", []) or [])
        missing: list[str] = []
        if crash is not None:
            stop = StopReason.error
            missing.append(f"run crashed before tau2 finished, so tau2 did not grade it: {type(crash).__name__}")
            missing.append("usage may omit a model call that failed")
        else:
            stop = convert.map_stop_reason(sim.termination_reason, cost_stop=orch.cost_stop is not None)
        if eval_error is not None:
            missing.append(f"tau2 grading failed: {type(eval_error).__name__}: {_short(str(eval_error), 300)}")
        if orch.cost_stop == "unknown":
            missing.append("a model call's cost was unknown, so the cost limit stopped the run")

        events = self._events(messages, setup)
        if sim is not None:
            events.append({"actor": "system", "kind": "note", "content": f"tau2 termination: {sim.termination_reason.value}",
                           "data": {"termination_reason": sim.termination_reason.value, "cost_stop": orch.cost_stop}})

        ref_base = f"tau2 data {DOMAIN}/db.json at commit {data.TAU2_COMMIT}, with task {task.id} initial state"
        if orch.start_db is not None:
            start_state = convert.state_snapshot(orch.start_db, inline_limit=self.inline_state_limit, ref=ref_base)
            end_db = orch.environment.tools.db.model_dump(mode="json")
            changes = convert.diff_state(orch.start_db, end_db)
            events.append({"actor": "environment", "kind": "state_change",
                           "content": f"{len(changes)} record(s) changed",
                           "data": {"changes": changes, "start_sha256": start_state.sha256,
                                    "end_sha256": canonical_sha256(end_db)}})
            end_state = convert.state_snapshot(end_db, inline_limit=self.inline_state_limit,
                                               ref=f"start_state plus the changes in the final state_change event")
        else:
            start_state = end_state = snapshot({"observed": False})
            missing.append("start and end state: the run failed before the environment was set up")
        if crash is not None:
            events.append({"actor": "system", "kind": "error", "content": f"{type(crash).__name__}: {_short(str(crash))}",
                           "data": {"traceback": _short("".join(traceback.format_exception(crash)), 4000)}})

        judge_rows = []
        reward_info = sim.reward_info if sim is not None else None
        if (setup["scorer"] == "semantic" and setup["facts"] and reward_info is not None
                and reward_info.communicate_checks is not None):
            judge_rows.append(Usage(role="communicate_grader", model=setup["judge_model"],
                                    calls=len(reward_info.communicate_checks)))
        usage = (
            *self._usage(messages, plans, setup),
            convert.role_usage(messages, role="user", tau2_role="user", model=plans["user"].model,
                               scripted=plans["user"].scripted),
            *judge_rows,
        )
        return RunRecord(
            run_id=request.run_id,
            product=ProductRef(name=self.name, revision=self.revision()),
            scenario=request.scenario,
            seed=request.seed,
            config=dict(request.config),
            config_sha256=canonical_sha256(dict(request.config)),
            agents=agents,
            start_state=start_state,
            end_state=end_state,
            events=tuple(Event(seq=i, **e) for i, e in enumerate(events)),
            stop_reason=stop,
            evidence_complete=not missing,
            missing_evidence=tuple(missing),
            usage=usage,
            product_checks=tuple(convert.product_checks(reward_info, stop, scorer=setup["scorer"])),
            started_at=started,
            ended_at=_now(),
        )

    # -- closed records for runs that did not happen -----------------------------

    def _closed(self, request, agents, started, *, stop, note, missing, kind="note") -> RunRecord:
        empty = snapshot({"observed": False})
        return RunRecord(
            run_id=request.run_id,
            product=ProductRef(name=self.name, revision=self.revision()),
            scenario=request.scenario, seed=request.seed,
            config=dict(request.config), config_sha256=canonical_sha256(dict(request.config)),
            agents=agents, start_state=empty, end_state=empty,
            events=(Event(seq=0, actor="system", kind=kind, content=_short(note)),),
            stop_reason=stop, evidence_complete=False, missing_evidence=tuple(missing),
            started_at=started, ended_at=_now(),
        )

    def _refused(self, request, agents, reason: str, started: str) -> RunRecord:
        return self._closed(request, agents, started, stop=StopReason.refused_before_start,
                            note=f"refused before start: {reason}",
                            missing=("the run was refused before any model call, so nothing was observed",))

    def _failed(self, request, agents, exc: Exception, started: str, setup: dict) -> RunRecord:
        return self._closed(request, agents, started, stop=StopReason.error, kind="error",
                            note=f"{type(exc).__name__}: {exc}",
                            missing=("the product failed outside the simulation; no events, state or usage recorded",))
