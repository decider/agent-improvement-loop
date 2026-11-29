"""tau2's built-in text agent, with its system prompt read from the lever file.

The default template is byte-for-byte tau2's own prompt, so a run with the
default template is a run of tau2's ``LLMAgent``. Only the prompt text changes
when the research agent edits the template.
"""

from __future__ import annotations

from pathlib import Path

PLACEHOLDER = "{domain_policy}"
TEMPLATE_PATH = "tau2_baseline/prompts/agent_system.md"


class TemplateError(ValueError):
    pass


def check_template(template: str) -> None:
    count = template.count(PLACEHOLDER)
    if count != 1:
        raise TemplateError(f"the agent prompt template must contain {PLACEHOLDER} exactly once (found {count})")


def render(template: str, domain_policy: str) -> str:
    """Fill the policy in. Plain replacement, so braces in the policy are safe."""
    check_template(template)
    return template.strip().replace(PLACEHOLDER, domain_policy)


def load_template(root: Path) -> str:
    text = (root / TEMPLATE_PATH).read_text(encoding="utf-8")
    check_template(text)
    return text


def agent_factory(template: str):
    """A tau2 agent factory that builds ``LLMAgent`` with this prompt template."""
    check_template(template)
    from tau2.agent.llm_agent import LLMAgent

    class TemplatePromptAgent(LLMAgent):
        @property
        def system_prompt(self) -> str:
            return render(template, self.domain_policy)

    def create(tools, domain_policy, **kwargs):
        return TemplatePromptAgent(
            tools=tools,
            domain_policy=domain_policy,
            llm=kwargs["llm"],
            llm_args=kwargs.get("llm_args"),
        )

    return create
