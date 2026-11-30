"""Keep docs/guarantees.md honest: every rule listed, every reference still real."""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
DOC = ROOT / "docs" / "guarantees.md"
RULES = range(1, 44)
STATUSES = {"code", "partial", "process", "missing"}
COLUMNS = ["#", "Guarantee", "Status", "Where", "Test", "Gap"]
REF = re.compile(r"`([^`]+)`")
PATHLIKE = re.compile(r"^[\w./-]+\.(py|md|yml|yaml)(::?[\w.]+)?$")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def rows() -> list[dict[str, str]]:
    lines = DOC.read_text(encoding="utf-8").splitlines()
    start = next(i for i, ln in enumerate(lines) if ln.startswith("|") and _cells(ln)[:1] == ["#"])
    header = _cells(lines[start])
    assert header == COLUMNS, header
    out = []
    for ln in lines[start + 2:]:
        if not ln.startswith("|"):
            break
        cells = _cells(ln)
        assert len(cells) == len(header), ln
        out.append(dict(zip(header, cells)))
    return out


def refs(cell: str) -> list[str]:
    return [r for r in REF.findall(cell) if PATHLIKE.match(r)]


def split_ref(ref: str) -> tuple[str, str | None]:
    path, sep, symbol = ref.partition("::")
    if not sep:
        path, sep, symbol = ref.partition(":")
    return path, symbol or None


def defines(path: Path, dotted: str) -> bool:
    """Whether the module defines ``Name`` or ``Class.member`` (function, class or assignment)."""
    body: list[ast.stmt] = ast.parse(path.read_text(encoding="utf-8")).body
    for part in dotted.split("."):
        found = None
        for node in body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == part:
                found = node
            elif isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == part for t in node.targets):
                found = node
            elif isinstance(node, ast.AnnAssign) and isinstance(node.target, ast.Name) and node.target.id == part:
                found = node
        if found is None:
            return False
        body = getattr(found, "body", [])
    return True


def test_every_rule_appears_once_with_a_known_status():
    table = rows()
    numbers = [int(r["#"]) for r in table]
    assert sorted(numbers) == list(RULES), f"missing {sorted(set(RULES) - set(numbers))}, extra or repeated {numbers}"
    bad = {r["#"]: r["Status"] for r in table if r["Status"] not in STATUSES}
    assert not bad, bad


def test_enforced_rows_name_code_and_a_test():
    for r in rows():
        tests = refs(r["Test"])
        if r["Status"] in {"code", "partial"}:
            assert tests, f"rule {r['#']} is {r['Status']} but names no test"
            assert any(split_ref(x)[0].endswith(".py") for x in refs(r["Where"])), f"rule {r['#']} names no code"
        if r["Status"] == "process":
            assert any(x.startswith("skills/") for x in refs(r["Where"])), f"rule {r['#']} names no skill"
        if r["Status"] != "code":
            assert r["Gap"] not in ("", "—"), f"rule {r['#']} is {r['Status']} but says nothing is missing"


@pytest.mark.parametrize("ref", sorted({x for r in rows() for c in ("Where", "Test", "Gap") for x in refs(r[c])}))
def test_reference_exists(ref):
    path, symbol = split_ref(ref)
    file = ROOT / path
    assert file.is_file(), f"{path} does not exist"
    if symbol is not None:
        assert file.suffix == ".py", f"{ref}: symbols are only checked in Python files"
        assert defines(file, symbol), f"{ref}: {symbol} is not defined in {path}"


def test_test_column_names_test_functions():
    for r in rows():
        for ref in refs(r["Test"]):
            path, symbol = split_ref(ref)
            assert path.startswith("tests/") and symbol and symbol.startswith("test_"), f"rule {r['#']}: {ref}"
