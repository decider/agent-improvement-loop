"""The free demo, end to end: the three scripted designs through ``improveloop study run``.

Runs 144 scripted tau2 airline runs (about eight minutes, no model call, no key)
and checks the decisions ``make demo`` promises: A/A no_effect, the real fix
promote, the placebo no_effect (or reject). Skips without the pinned tau2 data.
"""

from __future__ import annotations

from pathlib import Path

import pytest

from improveloop.cli import main as improveloop
from improveloop.store import Store
from improveloop.study.verdict import official_verdicts

from tau2_baseline import data

from airline_desk import loop_demo
from airline_desk.designs import render_files

pytestmark = pytest.mark.skipif(not data.tau2_installed() or bool(data.problems(data.locate())),
                                reason="needs tau2 and the pinned data (make setup-tau2)")

EXAMPLES = Path(__file__).resolve().parents[3] / "examples" / "airline_desk"
DESIGNS = ["1-aa-weak.yaml", "2-ab-fix.yaml", "3-ab-placebo.yaml"]
CANCELLATIONS = {"tau2-airline/19", "tau2-airline/29", "tau2-airline/39", "tau2-airline/42"}


@pytest.fixture(scope="module")
def demo(tmp_path_factory):
    import tau2.utils.llm_utils as llm_utils

    def refuse(*a, **k):
        raise AssertionError("a model call was attempted")

    root = tmp_path_factory.mktemp("demo")
    saved, llm_utils.completion = llm_utils.completion, refuse
    try:
        for design in render_files([EXAMPLES / d for d in DESIGNS], root / "designs"):
            assert improveloop(["study", "run", str(design), "--project", "airline_desk.project",
                                "--root", str(root), "--workers", "1"]) == 0
    finally:
        llm_utils.completion = saved
    return root


def verdicts(root):
    return official_verdicts(Store(root))


def test_demo_decisions(demo):
    v = verdicts(demo)
    assert v["desk-aa-weak"].decision == "no_effect"
    assert v["desk-ab-fix"].decision == "promote", v["desk-ab-fix"].reasons
    assert v["desk-ab-placebo"].decision in ("no_effect", "reject")
    assert all(x.n == 24 and x.sample_floor <= x.n and not x.interim for x in v.values())
    # The power check passed before any spend and holds at verdict time: 21 known pairs needed of 24.
    assert v["desk-ab-fix"].pairs_required == v["desk-ab-placebo"].pairs_required == 21
    assert v["desk-ab-fix"].power_baseline == "desk-aa-weak"


def test_the_fix_recovers_exactly_the_cancellations(demo):
    store = Store(demo)
    fix = verdicts(demo)["desk-ab-fix"]
    assert fix.counts["recovered"] == 8 and fix.counts["regressed"] == 0 and fix.counts["unchanged"] == 16
    passed = {}
    for e in store.index("desk-ab-fix"):
        checks = {c.check: c.result for c in store.checks(e.run_id)}
        passed[(e.scenario.id, e.arm)] = checks["product:reward"] == "pass"
    failing_weak = {sid for (sid, arm), ok in passed.items() if arm == "control" and not ok}
    assert failing_weak == CANCELLATIONS
    assert all(ok for (sid, arm), ok in passed.items() if arm == "treatment")


def test_runs_were_free_and_complete(demo):
    store = Store(demo)
    for study in ("desk-aa-weak", "desk-ab-fix", "desk-ab-placebo"):
        for e in store.index(study):
            record = store.get_record(e.run_id)
            assert record.stop_reason.value == "completed" and record.evidence_complete
            assert all(u.calls == 0 and u.cost_usd == 0.0 for u in record.usage)


def test_demo_report_and_review_packet(demo, tmp_path):
    text, ok = loop_demo.report(demo)
    assert ok and "promote" in text and "24/24 passed" in text
    assert improveloop(["review", "--study", "desk-ab-fix", "--root", str(demo), "--out", str(tmp_path / "rev")]) == 0
    assert (tmp_path / "rev" / "review.md").read_text().strip()


def test_report_flags_an_unexpected_decision(demo):
    _, ok = loop_demo.report(demo, expected={"desk-ab-placebo": ("promote",)})
    assert not ok
    _, ok = loop_demo.report(demo, expected={"no-such-study": ("promote",)})
    assert not ok
