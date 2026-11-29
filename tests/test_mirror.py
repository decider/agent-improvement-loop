from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_agent_instruction_files_are_identical():
    for folder in [ROOT, *[p.parent for p in ROOT.rglob("AGENTS.md") if ".venv" not in p.parts]]:
        a, c = folder / "AGENTS.md", folder / "CLAUDE.md"
        if a.exists() or c.exists():
            assert a.exists() and c.exists(), f"{folder}: AGENTS.md and CLAUDE.md must both exist"
            assert a.read_bytes() == c.read_bytes(), f"{folder}: AGENTS.md and CLAUDE.md differ; copy one onto the other"
