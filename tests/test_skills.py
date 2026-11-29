"""Skills: one canonical folder per skill, with a relative alias for each host."""

import os
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
SKILLS = ROOT / "skills"
ALIAS_ROOTS = (ROOT / ".claude" / "skills", ROOT / ".agents" / "skills")
MAX_DESCRIPTION = 200
MAX_SKILL_LINES = 120


def skill_dirs() -> list[Path]:
    return sorted(p for p in SKILLS.iterdir() if p.is_dir())


def frontmatter(path: Path) -> dict:
    text = path.read_text(encoding="utf-8")
    match = re.match(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, f"{path}: missing YAML frontmatter between '---' lines"
    data = yaml.safe_load(match.group(1))
    assert isinstance(data, dict), f"{path}: frontmatter is not a mapping"
    return data


def test_there_are_skills():
    assert skill_dirs(), "skills/ holds no skill folders"


@pytest.mark.parametrize("folder", skill_dirs(), ids=lambda p: p.name)
def test_skill_frontmatter(folder: Path):
    skill = folder / "SKILL.md"
    assert skill.is_file(), f"{folder.name}: missing SKILL.md"
    meta = frontmatter(skill)
    assert meta.get("name") == folder.name, f"{folder.name}: frontmatter name {meta.get('name')!r} != folder"
    description = meta.get("description")
    assert isinstance(description, str) and description.strip(), f"{folder.name}: missing description"
    assert len(description) < MAX_DESCRIPTION, f"{folder.name}: description is {len(description)} characters"


@pytest.mark.parametrize("folder", skill_dirs(), ids=lambda p: p.name)
def test_skill_length(folder: Path):
    lines = (folder / "SKILL.md").read_text(encoding="utf-8").splitlines()
    assert len(lines) < MAX_SKILL_LINES, f"{folder.name}: SKILL.md has {len(lines)} lines; move detail to references/"


@pytest.mark.parametrize("folder", skill_dirs(), ids=lambda p: p.name)
def test_relative_links_resolve(folder: Path):
    for md in folder.rglob("*.md"):
        for target in re.findall(r"\]\(([^)#\s]+)(?:#[^)]*)?\)", md.read_text(encoding="utf-8")):
            if re.match(r"^[a-z]+:", target):
                continue
            assert (md.parent / target).exists(), f"{md.relative_to(ROOT)}: broken link {target}"


@pytest.mark.parametrize("alias_root", ALIAS_ROOTS, ids=lambda p: str(p.relative_to(ROOT)))
def test_aliases_resolve_to_canonical(alias_root: Path):
    assert alias_root.is_dir(), f"{alias_root.relative_to(ROOT)} is missing"
    for alias in sorted(alias_root.iterdir()):
        assert alias.is_symlink(), f"{alias.relative_to(ROOT)}: must be a symlink, not a copy"
        target = os.readlink(alias)
        assert target == f"../../skills/{alias.name}", f"{alias.relative_to(ROOT)}: points to {target!r}"
        canonical = SKILLS / alias.name
        assert canonical.is_dir(), f"{alias.relative_to(ROOT)}: no skill named {alias.name}"
        assert alias.resolve() == canonical.resolve()


@pytest.mark.parametrize("folder", skill_dirs(), ids=lambda p: p.name)
def test_every_skill_has_both_aliases(folder: Path):
    for alias_root in ALIAS_ROOTS:
        alias = alias_root / folder.name
        assert alias.is_symlink(), f"{folder.name}: missing alias {alias.relative_to(ROOT)}"
