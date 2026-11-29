"""The routes file: which model each role uses, and how it is reached.

    version: 1
    roles: [product.triage]          # optional: roles beyond the defaults
    routes:
      product.agent:
        transport: api               # api | local | cli | scripted
        model: anthropic/<model>
        options: {max_tokens: 1024, input_limit: 60000}
      judge:
        transport: scripted
        model: scripted-judge          # scripted names start with "scripted"
        options: {script: judge_script.yaml}

Unknown roles, transports and options are refused when the file loads.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Literal, get_args

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from ..boundary import ModelRoute
from ..families import family_of

ROUTES_VERSION = 1
TRANSPORTS: tuple[str, ...] = get_args(ModelRoute.model_fields["transport"].annotation)
DEFAULT_ROLES: frozenset[str] = frozenset({"product.agent", "product.user", "judge", "reviewer"})
ROLE_PATTERN = re.compile(r"^[a-z][a-z0-9_]*(\.[a-z][a-z0-9_]*)*$")
# LiteLLM provider prefixes that address a model served on the caller's own machine.
LOCAL_PREFIXES: frozenset[str] = frozenset({"ollama", "ollama_chat", "lm_studio", "llamafile", "hosted_vllm"})


class RouteError(ValueError):
    pass


class _Options(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    input_limit: int | None = Field(default=None, ge=1, description="Refuse, with zero calls, input counted above this.")
    count: Literal["litellm", "estimate"] | None = Field(default=None, description="How to count input; default per transport.")


class LiteLLMOptions(_Options):
    max_tokens: int | None = Field(default=None, ge=1)
    temperature: float | None = Field(default=None, ge=0)
    top_p: float | None = Field(default=None, gt=0, le=1)
    timeout_s: float | None = Field(default=None, gt=0)
    api_base: str | None = None
    extra: dict[str, Any] = Field(default_factory=dict, description="Passed to litellm.completion unchanged.")


class ScriptedOptions(_Options):
    script: str | None = Field(default=None, description="Path to a YAML or JSON script.")
    responses: list[dict[str, Any]] | None = Field(default=None, description="Inline script entries.")

    @model_validator(mode="after")
    def _one_source(self) -> "ScriptedOptions":
        if (self.script is None) == (self.responses is None):
            raise ValueError("a scripted route needs exactly one of 'script' or 'responses'")
        return self


class CliOptions(_Options):
    tool: Literal["claude", "codex"] | None = Field(default=None, description="Default: from the model's family.")
    timeout_s: float | None = Field(default=None, gt=0)
    effort: str | None = None
    command: list[str] | None = Field(default=None, description="Executable override, e.g. ['/opt/bin/claude'].")
    extra_args: list[str] = Field(default_factory=list)


OPTIONS_BY_TRANSPORT: dict[str, type[_Options]] = {
    "api": LiteLLMOptions, "local": LiteLLMOptions, "scripted": ScriptedOptions, "cli": CliOptions,
}
DEFAULT_COUNT: dict[str, str] = {"api": "litellm", "local": "litellm", "scripted": "estimate", "cli": "estimate"}


def route_options(route: ModelRoute) -> _Options:
    """Validate a route's options for its transport and the model string's form."""
    if route.transport not in OPTIONS_BY_TRANSPORT:
        raise RouteError(f"unknown transport {route.transport!r}; use one of {list(TRANSPORTS)}")
    try:
        opts = OPTIONS_BY_TRANSPORT[route.transport].model_validate(route.options)
    except ValidationError as exc:
        raise RouteError(f"route {route.role!r}: bad options: {exc}") from exc
    prefix = route.model.split("/", 1)[0].lower() if "/" in route.model else ""
    if route.transport == "local" and prefix not in LOCAL_PREFIXES and not getattr(opts, "api_base", None):
        raise RouteError(f"route {route.role!r}: a local model needs one of the prefixes {sorted(LOCAL_PREFIXES)} or an api_base")
    if route.transport == "api" and prefix in LOCAL_PREFIXES:
        raise RouteError(f"route {route.role!r}: {route.model!r} is a local model; use transport 'local'")
    if route.transport == "cli" and cli_tool(route, opts) is None:  # type: ignore[arg-type]
        raise RouteError(f"route {route.role!r}: set options.tool to 'claude' or 'codex'; the model family does not say")
    return opts


def cli_tool(route: ModelRoute, opts: CliOptions | None = None) -> str | None:
    opts = opts or CliOptions.model_validate(route.options)
    if opts.tool:
        return opts.tool
    return {"anthropic": "claude", "openai": "codex"}.get(family_of(route.model) or "")


def count_method(route: ModelRoute) -> str:
    return route_options(route).count or DEFAULT_COUNT[route.transport]


class RouteTable:
    """Validated routes, one per role."""

    def __init__(self, routes: list[ModelRoute] | tuple[ModelRoute, ...], *, roles: set[str] | frozenset[str] = frozenset()):
        self.roles = frozenset(DEFAULT_ROLES | set(roles))
        bad = sorted(r for r in roles if not ROLE_PATTERN.match(r))
        if bad:
            raise RouteError(f"bad role names {bad}; use dotted lowercase names such as 'product.agent'")
        self._routes: dict[str, ModelRoute] = {}
        for route in routes:
            if route.role not in self.roles:
                raise RouteError(f"unknown role {route.role!r}; known roles are {sorted(self.roles)} "
                                 "(declare new ones under 'roles:')")
            if route.role in self._routes:
                raise RouteError(f"role {route.role!r} has two routes")
            route_options(route)
            self._routes[route.role] = route

    def get(self, role: str) -> ModelRoute:
        if role not in self.roles:
            raise RouteError(f"unknown role {role!r}")
        if role not in self._routes:
            raise RouteError(f"no route for role {role!r}")
        return self._routes[role]

    def __contains__(self, role: object) -> bool:
        return role in self._routes

    @property
    def routes(self) -> tuple[ModelRoute, ...]:
        """In role order; ready for ``RunRequest.routes``."""
        return tuple(self._routes[r] for r in sorted(self._routes))


def parse_routes(data: Any, *, base_dir: str | Path | None = None) -> RouteTable:
    if not isinstance(data, dict):
        raise RouteError("a routes file is a mapping with 'version' and 'routes'")
    unknown = sorted(set(data) - {"version", "roles", "routes"})
    if unknown:
        raise RouteError(f"unknown top-level keys {unknown}")
    if data.get("version") != ROUTES_VERSION:
        raise RouteError(f"routes file version must be {ROUTES_VERSION}")
    entries = data.get("routes")
    if not isinstance(entries, dict) or not entries:
        raise RouteError("'routes' must map at least one role to a route")
    roles = data.get("roles") or []
    if not isinstance(roles, list) or not all(isinstance(r, str) for r in roles):
        raise RouteError("'roles' must be a list of role names")
    routes = []
    for role, body in entries.items():
        if not isinstance(body, dict):
            raise RouteError(f"route {role!r} must be a mapping")
        body = dict(body)
        options = dict(body.get("options") or {})
        if body.get("transport") == "scripted" and isinstance(options.get("script"), str) and base_dir is not None:
            path = Path(options["script"])
            options["script"] = str(path if path.is_absolute() else (Path(base_dir) / path).resolve())
        body["options"] = options
        try:
            routes.append(ModelRoute.model_validate({"role": role, **body}))
        except ValidationError as exc:
            raise RouteError(f"route {role!r}: {exc}") from exc
    return RouteTable(routes, roles=set(roles))


def load_routes(path: str | Path) -> RouteTable:
    path = Path(path)
    return parse_routes(yaml.safe_load(path.read_text(encoding="utf-8")), base_dir=path.parent)


def judge_route_refusal(judge_route: ModelRoute | str, generator_model: str | None) -> str | None:
    """Why a judge may not grade this generator, or None when it may."""
    judge_model = judge_route.model if isinstance(judge_route, ModelRoute) else judge_route
    judge_family, generator_family = family_of(judge_model), family_of(generator_model)
    if judge_family is None:
        return f"judge model {judge_model!r} has no known family"
    if generator_family is None:
        return f"generator model {generator_model!r} has no known family"
    if judge_family == generator_family:
        return f"judge and generator are both in the {judge_family!r} family"
    return None


def judge_route_allowed(judge_route: ModelRoute | str, generator_model: str | None) -> bool:
    """A judge never grades its own family, and an unknown family is refused."""
    return judge_route_refusal(judge_route, generator_model) is None
