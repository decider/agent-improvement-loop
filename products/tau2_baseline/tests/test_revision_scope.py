from tau2_baseline.product import TOOLING_MODULES, files_sha256


def _product(tmp_path):
    pkg = tmp_path / "pkg"
    pkg.mkdir()
    (pkg / "agent.py").write_text("RUNS = 1\n")
    (pkg / "designs.py").write_text("TOOL = 1\n")
    (tmp_path / "levers.yaml").write_text("version: 1\n")
    return pkg


def test_tooling_edit_keeps_the_revision(tmp_path):
    pkg = _product(tmp_path)
    before = files_sha256(tmp_path, "pkg")
    (pkg / "designs.py").write_text("TOOL = 2\n")
    assert "designs.py" in TOOLING_MODULES
    assert files_sha256(tmp_path, "pkg") == before


def test_runtime_edit_changes_the_revision(tmp_path):
    pkg = _product(tmp_path)
    before = files_sha256(tmp_path, "pkg")
    (pkg / "agent.py").write_text("RUNS = 2\n")
    assert files_sha256(tmp_path, "pkg") != before
