"""A multi-agent airline support desk that runs as one tau2-bench agent.

Importing this package does not import tau2: tau2 fixes its data folder when it
is first imported, so ``airline_desk.product`` points it at the pinned data
first. Names that need tau2 load on first use.
"""

from .config import ConfigError, ResolvedConfig, flatten, resolve_config
from .entry import AGENT_NAME, SCRIPTED_USER_NAME, demo, register, run_task

_FROM_DESK = ("DESK_KEY", "AirlineDesk", "DeskTool", "create_airline_desk")

__all__ = [
    "AGENT_NAME", "DESK_KEY", "SCRIPTED_USER_NAME",
    "AirlineDesk", "ConfigError", "DeskTool", "ResolvedConfig",
    "create_airline_desk", "demo", "flatten", "register", "resolve_config", "run_task",
]


def __getattr__(name: str):
    if name in _FROM_DESK:
        from . import desk

        return getattr(desk, name)
    raise AttributeError(f"module 'airline_desk' has no attribute {name!r}")
