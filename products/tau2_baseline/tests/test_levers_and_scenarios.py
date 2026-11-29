import shutil

import pytest
from conftest import PRODUCT_ROOT, needs_tau2

from improveloop import Product
from tau2_baseline import Tau2Product, data, split_for
from tau2_baseline.routes import CONFIG_KEYS

PROTECTED_FILES = ["levers.yaml", "tau2_baseline/data.py", "tau2_baseline/convert.py",
                   "tau2_baseline/scripted.py", "tau2_baseline/routes.py", "tests/test_run.py"]


def test_product_satisfies_the_boundary_protocol():
    assert isinstance(Tau2Product(), Product)


def test_levers_file_is_valid_and_targets_real_files():
    manifest = Tau2Product().levers()
    assert manifest.product == Tau2Product.name
    for lever in manifest.levers:
        for path in lever.paths:
            assert list(PRODUCT_ROOT.glob(path)), f"lever {lever.id} names missing path {path}"


def test_graders_mocks_and_pins_are_protected():
    manifest = Tau2Product().levers()
    for path in PROTECTED_FILES:
        assert manifest.is_protected(path), path
    assert manifest.check_change(["tau2_baseline/prompts/agent_system.md"]) == []
    assert manifest.check_change(["tau2_baseline/data.py"]) == ["protected: tau2_baseline/data.py"]
    assert "user" in manifest.model_pins


def test_lever_config_keys_match_the_code():
    manifest = Tau2Product().levers()
    keys = {k for lever in manifest.levers for k in lever.config_keys}
    assert keys == set(CONFIG_KEYS)


def test_split_is_deterministic_and_pinned():
    # A changed salt or rule would silently move tasks between dev and held-out.
    expected_heldout = {"2", "6", "7", "13"}
    for i in range(16):
        assert split_for(str(i)) == ("heldout" if str(i) in expected_heldout else "dev")
    assert split_for("x") == split_for("x")


def test_split_holds_out_about_twenty_percent():
    share = sum(split_for(f"task-{i}") == "heldout" for i in range(2000)) / 2000
    assert 0.17 < share < 0.23


@needs_tau2
def test_scenarios_list_every_airline_task():
    scenarios = Tau2Product().scenarios()
    assert len(scenarios) == 50
    assert len({s.id for s in scenarios}) == 50
    assert all(s.id.startswith("tau2-airline/") and s.version == 1 for s in scenarios)
    heldout = {s.id.split("/")[1] for s in scenarios if s.split == "heldout"}
    assert heldout == {"2", "6", "7", "13", "22", "24", "26", "27", "30", "35", "43", "45"}
    by_id = {s.id: s for s in scenarios}
    assert "has-actions" in by_id["tau2-airline/8"].tags
    assert "has-actions" not in by_id["tau2-airline/0"].tags
    assert "has-communicate-info" in by_id["tau2-airline/11"].tags


def test_revision_names_tau2_and_changes_with_the_prompt(tmp_path):
    root = tmp_path / "product"
    shutil.copytree(PRODUCT_ROOT, root, ignore=shutil.ignore_patterns("__pycache__", "tests"))
    before = Tau2Product(root=root).revision()
    assert before.startswith("tau2@")
    if data.installed_tau2_commit() is not None:
        assert data.TAU2_COMMIT in before
    prompt = root / "tau2_baseline/prompts/agent_system.md"
    prompt.write_text(prompt.read_text() + "\nBe brief.\n")
    assert Tau2Product(root=root).revision() != before
    assert Tau2Product(root=root, communicate_scorer="substring").revision() != Tau2Product(root=root).revision()


# -- data pins -----------------------------------------------------------------

@needs_tau2
def test_altered_or_missing_data_is_detected(tmp_path):
    good = data.locate()
    for rel in data.PINNED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(good / rel, tmp_path / rel)
    assert data.problems(tmp_path) == []
    tasks = tmp_path / data.AIRLINE_TASKS
    tasks.write_bytes(tasks.read_bytes() + b" ")
    (tmp_path / "tau2/domains/airline/policy.md").unlink()
    found = data.problems(tmp_path)
    assert any(p.startswith("altered: tau2/domains/airline/tasks.json") for p in found)
    assert "missing: tau2/domains/airline/policy.md" in found
    with pytest.raises(data.DataError):
        data.read_tasks(tmp_path)


@needs_tau2
def test_prepare_refuses_a_second_data_folder(tmp_path):
    import tau2.utils.utils  # noqa: F401  (tau2 already fixed its data folder)

    for rel in data.PINNED_FILES:
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy(data.locate() / rel, tmp_path / rel)
    with pytest.raises(data.DataError, match="already imported"):
        data.prepare(tmp_path)


def test_fetch_keeps_nothing_whose_hash_differs(tmp_path):
    class Fake:
        def __init__(self, body):
            self.body = body

        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def read(self):
            return self.body

    with pytest.raises(data.DataError, match="not saved"):
        data.fetch(tmp_path, opener=lambda url, timeout: Fake(b"tampered"))
    assert not any(p.is_file() for p in tmp_path.rglob("*"))
