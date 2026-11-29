"""A free stand-in for tau2's user simulator, for scripted runs only.

This is part of the test harness, not the product: levers.yaml protects it
together with its scripts, like tau2's own user simulator.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, Optional

import yaml

from tau2.data_model.message import AssistantMessage, Message, UserMessage
from tau2.user.user_simulator_base import STOP, HalfDuplexUser, UserState

SCRIPTS_PATH = Path(__file__).resolve().parent / "data" / "scripted_users.yaml"
YES_OR_NO = re.compile(r"\byes or no\b", re.I)


def load_user_scripts(path: Path = SCRIPTS_PATH) -> list[dict[str, Any]]:
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    return list(data["scripts"])


def find_script(instructions: str | None, scripts: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """The first script whose ``match`` strings all appear in the task's user instructions."""
    for script in scripts if scripts is not None else load_user_scripts():
        if instructions and all(s in instructions for s in script["match"]):
            return script
    return None


def script_for(instructions: str | None, scripts: list[dict[str, Any]] | None = None) -> list[str]:
    """Lines for the first script whose ``match`` strings all appear in the task's user instructions."""
    script = find_script(instructions, scripts)
    return list(script["lines"]) if script else []


class ScriptedUser(HalfDuplexUser[UserState]):
    """A free stand-in for tau2's user simulator: says fixed lines in order, then stops.

    It is matched to a task by text in the task's user instructions, so it can
    be built by tau2's registry like any user. Unknown tasks stop at once. A
    script with ``confirm`` answers each yes-or-no question with that text
    instead of its next line.
    """

    def __init__(self, instructions: Optional[str] = None, tools: Optional[list] = None,
                 llm: Optional[str] = None, llm_args: Optional[dict] = None, **_: Any):
        super().__init__(instructions=instructions, tools=tools)
        script = find_script(instructions)
        self.lines = list(script["lines"]) if script else []
        self.confirm: str | None = script.get("confirm") if script else None

    def get_init_state(self, message_history: Optional[list[Message]] = None) -> UserState:
        return UserState(system_messages=[], messages=list(message_history or []))

    @classmethod
    def is_stop(cls, message: UserMessage) -> bool:
        return bool(message.content) and STOP in message.content

    def set_seed(self, seed: int) -> None:
        pass

    def generate_next_message(self, message: Any, state: UserState) -> tuple[UserMessage, UserState]:
        state.messages.append(message)
        content = message.content if isinstance(message, AssistantMessage) else None
        if self.confirm and content and YES_OR_NO.search(content):
            text = self.confirm
        else:
            said = sum(1 for m in state.messages if isinstance(m, UserMessage) and m.content != self.confirm)
            text = self.lines[said] if said < len(self.lines) else STOP
        reply = UserMessage(role="user", content=text, cost=0.0)
        state.messages.append(reply)
        return reply, state
