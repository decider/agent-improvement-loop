"""Model families, for the judge guard: a judge never grades its own family.

Frozen interface (version 1): ``family_of(model)`` and ``same_family(a, b)``.
Lane L3 owns the table and may extend it; callers must not depend on its rows.
An unknown model has family ``None``, and the guard treats ``None`` as a refusal.
"""

from __future__ import annotations

import re

FAMILIES_VERSION = 1

# Pattern on the bare model name (provider prefix removed) -> family.
_TABLE: tuple[tuple[str, str], ...] = (
    (r"^claude", "anthropic"),
    (r"^(gpt|o\d|chatgpt|codex)", "openai"),
    (r"^gemini", "google"),
    (r"^(llama|meta-llama)", "meta"),
    (r"^(mistral|mixtral|codestral)", "mistral"),
    (r"^qwen", "qwen"),
    (r"^deepseek", "deepseek"),
    (r"^grok", "xai"),
    (r"^scripted", "scripted"),
    (r"^anthropic\.claude", "anthropic"),
    (r"^(gemma|palm)", "google"),
    (r"^(meta\.llama|codellama)", "meta"),
    (r"^(ministral|pixtral|magistral|devstral)", "mistral"),
    (r"^(qwq|codeqwen)", "qwen"),
    (r"^phi", "microsoft"),
    (r"^(command|c4ai|cohere)", "cohere"),
    (r"^(amazon\.)?nova", "amazon"),
    (r"^(glm|chatglm)", "zhipu"),
    (r"^(kimi|moonshot)", "moonshot"),
)


def bare(model: str) -> str:
    """Drop provider prefixes such as 'anthropic/', 'openai/', 'ollama/', 'litellm/'."""
    return model.rsplit("/", 1)[-1].lower()


def family_of(model: str | None) -> str | None:
    if not model:
        return None
    name = bare(model)
    return next((fam for pat, fam in _TABLE if re.match(pat, name)), None)


def same_family(a: str | None, b: str | None) -> bool | None:
    """True or False when both families are known; None when either is unknown."""
    fa, fb = family_of(a), family_of(b)
    if fa is None or fb is None:
        return None
    return fa == fb
