"""Pinned tau2-bench retail data: which files a retail text run reads, and their hashes.

The airline product's ``tau2_baseline.data`` pins only airline files. This
module pins the retail files at the same tau2 commit and reuses its helpers
(cache folder, download URL, install checks). Both domains share one data
folder, so tau2 sees one ``TAU2_DATA_DIR``.

    python -m tau2_retail.data fetch     # download and verify
    python -m tau2_retail.data verify    # check an existing folder

Protected: the pins decide which tasks, policy and grader inputs a run uses.
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

from tau2_baseline import data as base

TAU2_COMMIT = base.TAU2_COMMIT
ENV_VAR = base.ENV_VAR
DataError = base.DataError
locate = base.locate
installed_tau2_commit = base.installed_tau2_commit
tau2_installed = base.tau2_installed

PINNED_FILES: dict[str, str] = {
    "tau2/domains/retail/db.json": "413a65160adbdb5fde0ffc0015c49b6d70250b10c18128de169b597af7766765",
    "tau2/domains/retail/policy.md": "2c9652afbce57d6e087768d37cda64d31c53d50b3e3225cfdb791bac66466467",
    "tau2/domains/retail/tasks.json": "8e03ebce7901bd6218e7a7dc3105faa9324091a68058f7fe61c65262868812e8",
    "tau2/domains/retail/split_tasks.json": "ed0580ec52575b63fbf76568af42490da6ee7783ecb4aa81af46961291358f20",
    "tau2/multilingual/en/pack.yaml": base.PINNED_FILES["tau2/multilingual/en/pack.yaml"],
    "tau2/multilingual/en/retail_metadata_en.json": "357c5ad5768b30a0bdf05a126d5588238034ad206ccb39c688b439e368ce2ac9",
    # The English pack binds retail to its own task file (airline has none); a run fails without it.
    "tau2/multilingual/en/retail_tasks_en.json": "431d7c1ba3554bfcf687509b0bd0c6fab9b7c04edc745dae94d509658f7b5753",
}
RETAIL_TASKS = "tau2/domains/retail/tasks.json"
RETAIL_SPLITS = "tau2/domains/retail/split_tasks.json"

_VERIFIED: dict[tuple[str, int, int], bool] = {}


def problems(data_dir: Path) -> list[str]:
    out = []
    for rel, want in PINNED_FILES.items():
        path = data_dir / rel
        if not path.is_file():
            out.append(f"missing: {rel}")
            continue
        stat = path.stat()
        key = (str(path.resolve()), stat.st_size, stat.st_mtime_ns)
        if key not in _VERIFIED:
            _VERIFIED[key] = base.file_sha256(path) == want
        if not _VERIFIED[key]:
            out.append(f"altered: {rel}")
    return out


def require(data_dir: Path) -> None:
    found = problems(data_dir)
    if found:
        raise DataError(f"tau2 retail data in {data_dir} is not the pinned data: {'; '.join(found)}. "
                        "Run: python -m tau2_retail.data fetch")


def fetch(data_dir: Path | None = None, *, opener=urllib.request.urlopen) -> Path:
    target = locate(data_dir)
    for rel, want in PINNED_FILES.items():
        path = target / rel
        if path.is_file() and base.file_sha256(path) == want:
            continue
        with opener(base.raw_url(rel), timeout=120) as resp:
            body = resp.read()
        got = hashlib.sha256(body).hexdigest()
        if got != want:
            raise DataError(f"downloaded {rel} has sha256 {got}, pinned {want}; not saved")
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name, suffix=".tmp")
        with os.fdopen(fd, "wb") as fh:
            fh.write(body)
        os.replace(tmp, path)
    require(target)
    return target


def prepare(data_dir: str | Path | None = None) -> Path:
    """Verify the retail data and point tau2 at the folder before tau2 is imported."""
    target = locate(data_dir).resolve()
    require(target)
    loaded = sys.modules.get("tau2.utils.utils")
    if loaded is not None:
        current = Path(loaded.DATA_DIR).resolve()
        if current != target:
            raise DataError(f"tau2 was already imported with data folder {current}, not {target}")
        return target
    os.environ[ENV_VAR] = str(target)
    return target


def read_tasks(data_dir: Path) -> list[dict]:
    require(data_dir)
    return json.loads((data_dir / RETAIL_TASKS).read_text(encoding="utf-8"))


def read_splits(data_dir: Path) -> dict[str, list[str]]:
    require(data_dir)
    return json.loads((data_dir / RETAIL_SPLITS).read_text(encoding="utf-8"))


def main(argv: list[str]) -> int:
    cmd = argv[0] if argv else "where"
    target = locate()
    if cmd == "fetch":
        print(fetch(target))
        return 0
    if cmd == "verify":
        found = problems(target)
        for line in found:
            print(line)
        print("ok" if not found else f"{len(found)} problem(s) in {target}")
        return 0 if not found else 1
    print(target)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
