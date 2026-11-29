"""The on-disk store: one layout every lane reads and writes.

Frozen interface (version 1).

    <root>/runs/<run_id>/record.json        the closed RunRecord, written once
    <root>/runs/<run_id>/checks.jsonl       CheckResults, append-only
    <root>/studies/<study_id>/design.json   the pre-registered study design, written once
    <root>/studies/<study_id>/index.jsonl   one IndexEntry per run, append-only
    <root>/findings.jsonl                   the findings log, append-only

Write-once files refuse different bytes. Append-only files are never rewritten.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Iterator, Literal

from pydantic import BaseModel, ConfigDict

from .checks import CheckResult
from .records import RunRecord, ScenarioRef, canonical_json

STORE_VERSION = 1


class IndexEntry(BaseModel):
    """Which study, arm and pair a run belongs to."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    run_id: str
    study_id: str
    arm: str
    scenario: ScenarioRef
    seed: int | None = None
    replicate: int = 0
    kind: Literal["ab", "aa", "baseline", "integration", "heldout"] = "ab"


class WriteOnceError(RuntimeError):
    pass


class Store:
    def __init__(self, root: str | Path):
        self.root = Path(root)

    # -- paths
    def run_dir(self, run_id: str) -> Path:
        return self.root / "runs" / run_id

    def study_dir(self, study_id: str) -> Path:
        return self.root / "studies" / study_id

    # -- write-once
    def _write_once(self, path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists():
            if path.read_text(encoding="utf-8") != text:
                raise WriteOnceError(f"{path} already exists with different content")
            return
        tmp = path.with_suffix(path.suffix + ".tmp")
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)

    def _append(self, path: Path, line: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as fh:
            fh.write(line + "\n")

    @staticmethod
    def _lines(path: Path) -> Iterator[str]:
        if path.exists():
            yield from (ln for ln in path.read_text(encoding="utf-8").splitlines() if ln.strip())

    # -- records
    def put_record(self, record: RunRecord) -> Path:
        path = self.run_dir(record.run_id) / "record.json"
        self._write_once(path, canonical_json(record.model_dump(mode="json")))
        return path

    def get_record(self, run_id: str) -> RunRecord:
        return RunRecord.model_validate_json((self.run_dir(run_id) / "record.json").read_text(encoding="utf-8"))

    def has_record(self, run_id: str) -> bool:
        return (self.run_dir(run_id) / "record.json").exists()

    # -- checks
    def add_check(self, result: CheckResult) -> None:
        self._append(self.run_dir(result.run_id) / "checks.jsonl", result.model_dump_json())

    def checks(self, run_id: str) -> list[CheckResult]:
        return [CheckResult.model_validate_json(ln) for ln in self._lines(self.run_dir(run_id) / "checks.jsonl")]

    # -- studies
    def put_design(self, study_id: str, design: dict) -> None:
        self._write_once(self.study_dir(study_id) / "design.json", canonical_json(design))

    def get_design(self, study_id: str) -> dict:
        return json.loads((self.study_dir(study_id) / "design.json").read_text(encoding="utf-8"))

    def add_index(self, entry: IndexEntry) -> None:
        self._append(self.study_dir(entry.study_id) / "index.jsonl", entry.model_dump_json())

    def index(self, study_id: str) -> list[IndexEntry]:
        return [IndexEntry.model_validate_json(ln) for ln in self._lines(self.study_dir(study_id) / "index.jsonl")]

    # -- findings log
    def add_finding(self, entry: dict) -> None:
        self._append(self.root / "findings.jsonl", canonical_json(entry))

    def findings(self) -> list[dict]:
        return [json.loads(ln) for ln in self._lines(self.root / "findings.jsonl")]
