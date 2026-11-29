import sys
from pathlib import Path

import pytest

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PRODUCT_ROOT))

from tau2_baseline import data  # noqa: E402

TAU2_READY = data.tau2_installed() and not data.problems(data.locate())
if TAU2_READY:
    data.prepare()  # before any test imports tau2

needs_tau2 = pytest.mark.skipif(
    not TAU2_READY,
    reason="needs tau2 installed and the pinned data (python -m tau2_baseline.data fetch)",
)


@pytest.fixture
def no_model_calls(monkeypatch):
    """Fail the test if anything reaches a model provider."""
    import litellm
    import tau2.utils.llm_utils as llm_utils

    def refuse(*args, **kwargs):
        raise AssertionError("a model call was attempted")

    monkeypatch.setattr(litellm, "completion", refuse)
    monkeypatch.setattr(llm_utils, "completion", refuse)


@pytest.fixture
def no_keys(monkeypatch):
    for key in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "OLLAMA_API_BASE", "GEMINI_API_KEY"):
        monkeypatch.delenv(key, raising=False)
