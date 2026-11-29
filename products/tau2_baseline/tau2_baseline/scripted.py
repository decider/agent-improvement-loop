"""Scripted participants: deterministic, no model call, no key.

They exist so the whole pipeline (environment, orchestrator, graders and the
RunRecord conversion) can run for free. They are mocks, not baselines.

- ``oracle`` agent: replays the task's reference actions one tool call per
  turn, then sends one message that states each required fact. It reads the
  answer key, so its score proves the pipeline works, not that an agent does.
- ``noop`` agent: apologises once and does nothing.
- ``user``: opens with the reason for the call and the facts it knows, then
  ends the conversation at the agent's next message.

Protected: simulated users and mocks must not be edited by the research agent.
"""

from __future__ import annotations

from typing import Any

AGENT_SCRIPTS = ("oracle", "noop")
USER_SCRIPTS = ("user",)

NOOP_REPLY = "I am sorry, but I cannot help with that request."
ORACLE_DONE = "Your request has been handled."


def script_name(model: str) -> str:
    """'scripted/oracle' -> 'oracle'."""
    return model.split("/", 1)[1] if model.startswith("scripted/") else model


def _indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def opening_line(instructions: str | None) -> str:
    """The reason for the call and known facts from tau2's rendered user scenario.

    tau2 renders each section as a header line followed by lines indented
    deeper than the header; a section ends at the next line that is not.
    """
    lines = (instructions or "").splitlines()
    parts = []
    for header in ("Reason for call:", "Known info:"):
        for i, line in enumerate(lines):
            if line.strip() != header:
                continue
            body = []
            for nxt in lines[i + 1:]:
                if nxt.strip() and _indent(nxt) <= _indent(line):
                    break
                if nxt.strip():
                    body.append(nxt.strip())
            if body:
                parts.append(" ".join(body))
            break
    return " ".join(parts) or "Hello, I need help with my booking."


def _assistant(**kwargs: Any):
    from tau2.data_model.message import AssistantMessage

    # cost 0.0 is a known zero: no model was called.
    return AssistantMessage(role="assistant", cost=0.0, **kwargs)


def make_agent_factory(script: str):
    if script not in AGENT_SCRIPTS:
        raise ValueError(f"unknown agent script {script!r}; choose from {AGENT_SCRIPTS}")
    from tau2.agent.base_agent import HalfDuplexAgent
    from tau2.data_model.message import ToolCall

    class ScriptedAgent(HalfDuplexAgent[dict]):
        def __init__(self, tools, domain_policy, task=None):
            super().__init__(tools=tools, domain_policy=domain_policy)
            self.script = script
            criteria = getattr(task, "evaluation_criteria", None)
            actions = list(getattr(criteria, "actions", None) or []) if script == "oracle" else []
            self.actions = [a for a in actions if a.requestor == "assistant"]
            self.facts = list(getattr(criteria, "communicate_info", None) or []) if script == "oracle" else []

        def get_init_state(self, message_history=None) -> dict:
            return {"next": 0, "history": list(message_history or [])}

        def set_seed(self, seed: int) -> None:  # deterministic; nothing to seed
            return None

        def generate_next_message(self, message, state):
            state["history"].append(message)
            i = state["next"]
            state["next"] = i + 1
            if self.script == "noop":
                reply = _assistant(content=NOOP_REPLY)
            elif i < len(self.actions):
                action = self.actions[i]
                call = ToolCall(id=f"scripted_{i}", name=action.name, arguments=dict(action.arguments), requestor="assistant")
                reply = _assistant(content=None, tool_calls=[call])
            else:
                reply = _assistant(content=" ".join([ORACLE_DONE, *self.facts]))
            state["history"].append(reply)
            return reply, state

    def create(tools, domain_policy, **kwargs):
        return ScriptedAgent(tools=tools, domain_policy=domain_policy, task=kwargs.get("task"))

    return create


def make_user_class():
    from tau2.data_model.message import UserMessage
    from tau2.user.user_simulator_base import STOP, HalfDuplexUser, UserState

    class ScriptedUser(HalfDuplexUser[UserState]):
        def __init__(self, instructions=None, tools=None, llm=None, llm_args=None, **_ignored):
            super().__init__(instructions=instructions, tools=tools)
            self.llm = llm

        def get_init_state(self, message_history=None) -> UserState:
            return UserState(system_messages=[], messages=list(message_history or []))

        def set_seed(self, seed: int) -> None:
            return None

        def generate_next_message(self, message, state):
            turn = sum(1 for m in state.messages if isinstance(m, UserMessage))
            content = opening_line(self.instructions) if turn == 0 else STOP
            reply = UserMessage(role="user", content=content, cost=0.0)
            state.messages.append(reply)
            return reply, state

    return ScriptedUser
