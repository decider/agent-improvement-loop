import json

import pytest
from pydantic import ValidationError

from improveloop import load_levers
from improveloop.store import Store, WriteOnceError
from improveloop.study import COST_PER_PAIR, Guardrail, load_design, plan, register, verdict
from test_study_support import S1, design, run_study, treatment_wins


def test_design_generates_matched_pairs(tmp_path):
    store = Store(tmp_path)
    d = design()
    requests = plan(store, d)
    assert len(requests) == 2 * 3 * 2  # scenarios x seeds x arms
    by_slot: dict = {}
    for req, entry in zip(requests, store.index("st1")):
        assert req.run_id == entry.run_id and entry.kind == "ab"
        by_slot.setdefault((req.scenario.id, req.seed, entry.replicate), {})[entry.arm] = req
    for pair in by_slot.values():
        c, t = pair["control"], pair["treatment"]
        assert (c.scenario, c.seed) == (t.scenario, t.seed)
        assert {k for k in t.config if t.config[k] != c.config.get(k)} == set(d.delta)
    plan(store, d)  # planning again adds no duplicate index entries
    assert len(store.index("st1")) == 12


def test_design_is_hashed_and_written_once(tmp_path):
    store = Store(tmp_path)
    digest = register(store, design())
    assert store.get_design("st1")["sha256"] == digest
    assert [f["design_sha256"] for f in store.findings() if f["kind"] == "design_registered"] == [digest]
    with pytest.raises(WriteOnceError):
        register(store, design(hypothesis="A different hypothesis entirely."))


def test_aa_design_changes_nothing():
    aa = design(kind="aa")
    assert aa.arm_config("control") == aa.arm_config("treatment")
    with pytest.raises(ValidationError, match="A/A"):
        design(kind="aa", lever="settings.agent", delta={"agent.temperature": 0.0})
    with pytest.raises(ValidationError, match="one lever"):
        design(delta={})


def test_cost_guardrail_is_required():
    with pytest.raises(ValidationError, match=COST_PER_PAIR):
        design(guardrails=(Guardrail(metric="polite", max_regression=0.0),))


def test_integration_runs_the_root_scenarios():
    with pytest.raises(ValidationError, match="root"):
        design(study_id="int1", kind="integration", scenarios=(S1,))


def test_delta_must_fit_the_levers_file(tmp_path):
    manifest = load_levers("examples/levers.example.yaml")
    assert design().check_levers(manifest) == []
    bad = design(delta={"agent.colour": "red"})
    with pytest.raises(ValueError, match="not a config key"):
        plan(Store(tmp_path), bad, manifest=manifest)


def test_editing_a_design_after_its_first_run_makes_the_verdict_inconclusive(tmp_path):
    store = Store(tmp_path)
    run_study(store, design(), treatment_wins)
    path = store.study_dir("st1") / "design.json"
    stored = json.loads(path.read_text())
    stored["design"]["sample_floor"] = 1
    stored["sha256"] = "0" * 64
    path.write_text(json.dumps(stored))  # an edit behind the store's back
    assert load_design(store, "st1")[1] == ["design_edited"]
    v = verdict(store, "st1")
    assert v.decision == "inconclusive" and "design_edited" in v.reasons
