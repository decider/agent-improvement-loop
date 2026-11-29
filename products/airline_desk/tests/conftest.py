"""Shared fixtures. Unit tests use stub airline tools; end-to-end tests need tau2's data.

End-to-end tests run the real airline environment, which needs tau2's data
folder (``TAU2_DATA_DIR``, set before tau2 is imported). The pinned data that
``make setup-tau2`` fetches is used when present. Without data they skip.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

PRODUCT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PRODUCT_ROOT))

try:  # point tau2 at the pinned data before anything imports it
    from tau2_baseline import data as _pinned

    if not os.environ.get("TAU2_DATA_DIR") and _pinned.tau2_installed() and not _pinned.problems(_pinned.locate()):
        _pinned.prepare()
except ImportError:  # the baseline package is not installed
    _pinned = None

pytest.importorskip("tau2", reason="tau2-bench is not installed")

from tau2.environment.tool import Tool  # noqa: E402

AIRLINE_TOOL_NAMES = (
    "book_reservation", "calculate", "cancel_reservation", "get_reservation_details", "get_user_details",
    "list_all_airports", "search_direct_flight", "search_onestop_flight", "send_certificate",
    "transfer_to_human_agents", "update_reservation_baggages", "update_reservation_flights",
    "update_reservation_passengers", "get_flight_status",
)


def _stub(name: str) -> Tool:
    def fn(reservation_id: str = "", summary: str = "") -> str:
        return "ok"

    fn.__name__ = name
    fn.__doc__ = f"""Stub for {name}.

    Args:
        reservation_id: A reservation id.
        summary: A summary.
    """
    return Tool(fn)


@pytest.fixture
def stub_tools() -> list[Tool]:
    return [_stub(n) for n in AIRLINE_TOOL_NAMES]


def has_airline_data() -> bool:
    data = os.environ.get("TAU2_DATA_DIR")
    return bool(data) and (Path(data) / "tau2" / "domains" / "airline" / "db.json").is_file()


@pytest.fixture
def airline_data() -> None:
    if not has_airline_data():
        pytest.skip("set TAU2_DATA_DIR to tau2-bench's data folder to run end-to-end tests")


@pytest.fixture
def no_model_calls(monkeypatch):
    """Fail the test if anything reaches LiteLLM."""
    import tau2.utils.llm_utils as llm_utils

    def refuse(*args, **kwargs):
        raise AssertionError("a model call was attempted")

    monkeypatch.setattr(llm_utils, "completion", refuse)
    return refuse
