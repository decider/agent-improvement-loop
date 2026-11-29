"""RetailProduct: tau2-bench's built-in text agent on the retail domain, behind the product boundary.

It reuses ``tau2_baseline.Tau2Product`` for routes, the user model pin,
limits, the scripted participants, start and end database capture, tau2's
grading as product checks and the judge-family refusal. It replaces what the
base class fixes to airline: the pinned data, the scenario list, the domain
given to tau2's builder, the prompt template path and the state reference.

Protected: this file turns runs into records.
"""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Literal

from improveloop import LeverManifest, RunRecord, RunRequest, ScenarioRef, canonical_sha256, load_levers
from improveloop.families import same_family
from tau2_baseline import product as base_product
from tau2_baseline.agent import TemplateError, check_template
from tau2_baseline.product import Tau2Product, files_sha256
from tau2_baseline.routes import SetupRefusal

from . import data

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
BASELINE_ROOT = Path(base_product.__file__).resolve().parents[1]
DOMAIN = "retail"
SCENARIO_PREFIX = "tau2-retail/"
SCENARIO_VERSION = 1  # tied to the pinned tau2 commit; bump when the pin moves
TEMPLATE_PATH = "tau2_retail/prompts/agent_system.md"

# Write tools of tau2's retail domain; a task's family is the set it needs.
WRITE_TOOLS = ("cancel_pending_order", "exchange_delivered_order_items", "modify_pending_order_address",
               "modify_pending_order_items", "modify_pending_order_payment", "modify_user_address",
               "return_delivered_order_items", "transfer_to_human_agents")


def scenario_id(task_id: str) -> str:
    return f"{SCENARIO_PREFIX}{task_id}"


def family_of(task: dict) -> str:
    """The kind of task: the sorted write tools its reference actions use, or 'read-only'."""
    names = {a.get("name") for a in (task.get("evaluation_criteria") or {}).get("actions") or []}
    used = sorted(n.replace("_", "-") for n in names if n in WRITE_TOOLS)
    return "+".join(used) or "read-only"


def split_for(task_id: str, splits: dict[str, list[str]]) -> Literal["dev", "heldout"]:
    """tau2's own split, fixed by its authors before any of our runs: train is dev, test is held out."""
    return "heldout" if task_id in splits.get("test", []) else "dev"


class RetailProduct(Tau2Product):
    """tau2-bench's own ``LLMAgent`` on the retail domain.

    Levers: the prompt template file and agent sampling settings (``levers.yaml``).
    """

    name = "tau2-retail"
    package = "tau2_retail"

    def __init__(self, **kwargs):
        kwargs.setdefault("root", PRODUCT_ROOT)
        super().__init__(**kwargs)

    # -- boundary --------------------------------------------------------------

    def revision(self) -> str:
        # The base class code also runs, so its files are part of this revision.
        settings = canonical_sha256({"communicate_scorer": self.communicate_scorer,
                                     "inline_state_limit": self.inline_state_limit})
        own = files_sha256(self.root, self.package)
        baseline = files_sha256(BASELINE_ROOT, "tau2_baseline")
        code = hashlib.sha256(f"{own}:{baseline}".encode()).hexdigest()
        commit = data.installed_tau2_commit() or ("unknown" if data.tau2_installed() else "not-installed")
        return f"tau2@{commit};product@{code[:16]};settings@{settings[:8]}"

    def levers(self) -> LeverManifest:
        return load_levers(self.root / "levers.yaml")

    def scenarios(self) -> list[ScenarioRef]:
        tasks = data.read_tasks(self.data_dir)
        splits = data.read_splits(self.data_dir)
        out = []
        for task in tasks:
            tid = str(task["id"])
            crit = task.get("evaluation_criteria") or {}
            tags = ["tau2", DOMAIN, f"family:{family_of(task)}"]
            tags += [f"tau2-{name}" for name in ("train", "test") if tid in splits.get(name, [])]
            if crit.get("communicate_info"):
                tags.append("has-communicate-info")
            out.append(ScenarioRef(id=scenario_id(tid), version=SCENARIO_VERSION, split=split_for(tid, splits),
                                   tags=tuple(tags)))
        return out

    def run(self, request: RunRequest) -> RunRecord:
        record = super().run(request)
        return self._fix_state_refs(record)

    # -- hooks -------------------------------------------------------------------

    def _prepare_agent(self, request, plans) -> dict:
        text = (self.root / TEMPLATE_PATH).read_text(encoding="utf-8")
        check_template(text)
        return {"template": text}

    def _build_orchestrator(self, config, task, request):
        # The base class builds a config for its own domain (airline); point it at retail.
        return super()._build_orchestrator(config.model_copy(update={"domain": DOMAIN}), task, request)

    def _setup(self, request: RunRequest) -> dict:
        sid = request.scenario.id
        if not sid.startswith(SCENARIO_PREFIX):
            raise SetupRefusal(f"scenario {sid!r} is not a retail scenario of this product")
        if request.scenario.version != SCENARIO_VERSION:
            raise SetupRefusal(f"scenario {sid!r} version {request.scenario.version} is not {SCENARIO_VERSION}")
        if not data.tau2_installed():
            raise SetupRefusal(f"tau2 is not installed; install {base_product.data.TAU2_PIP_SPEC!r}")
        commit = data.installed_tau2_commit()
        if commit is not None and commit != data.TAU2_COMMIT:
            raise SetupRefusal(f"installed tau2 is commit {commit}, this product pins {data.TAU2_COMMIT}")
        task_id = sid[len(SCENARIO_PREFIX):]
        task = next((t for t in data.read_tasks(self.data_dir) if str(t["id"]) == task_id), None)
        if task is None:
            raise SetupRefusal(f"no retail task with id {task_id!r}")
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
                from tau2_baseline.routes import missing_keys

                lacking = missing_keys(judge_model, "api", {})
                if lacking:
                    raise SetupRefusal(f"the communicate grader {judge_model!r} needs {lacking} (not set)")
        return {"task": task, "plans": plans, "scorer": scorer, "judge_model": judge_model, "facts": facts,
                **agent_setup}

    def _fix_state_refs(self, record: RunRecord) -> RunRecord:
        """The base class names airline/db.json in a large snapshot's ``ref``; name retail's instead."""
        start = record.start_state
        if start.ref is None or "airline/db.json" not in start.ref:
            return record
        fixed = start.model_copy(update={"ref": start.ref.replace("airline/db.json", f"{DOMAIN}/db.json")})
        dumped = record.model_dump(mode="json")
        dumped["start_state"] = fixed.model_dump(mode="json")
        return RunRecord.model_validate(dumped)


__all__ = ["RetailProduct", "TemplateError", "family_of", "scenario_id", "split_for"]
