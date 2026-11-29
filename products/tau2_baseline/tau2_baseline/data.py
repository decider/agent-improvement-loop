"""Where tau2-bench's task data lives, and proof that it is the pinned data.

A pip install of tau2 ships the code but not its ``data/`` folder; tau2 reads
the folder named by ``TAU2_DATA_DIR`` when ``tau2.utils.utils`` is first
imported. This module pins the few data files an airline text run reads,
fetches them from the pinned commit, checks their hashes and sets the
variable before tau2 is imported.

    python -m tau2_baseline.data fetch     # download and verify
    python -m tau2_baseline.data verify    # check an existing folder
    python -m tau2_baseline.data where     # print the folder in use

Protected: the pins below decide which tasks, policy and grader inputs a run
uses. The research agent must not edit this file.
"""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import sys
import tempfile
import urllib.request
from pathlib import Path

TAU2_REPO = "sierra-research/tau2-bench"
TAU2_COMMIT = "768f3d8fe8528b4f32a5096f9ed008ae50f48ead"
TAU2_VERSION = "2.0.0"
TAU2_PIP_SPEC = f"tau2 @ git+https://github.com/{TAU2_REPO}@{TAU2_COMMIT}"

# Paths relative to the data folder (the folder that contains ``tau2/``).
PINNED_FILES: dict[str, str] = {
    "tau2/domains/airline/db.json": "1af9fea6e03ca7ca15a22bb3fcaf3e351393e3fc9070b6777947da8996f7531b",
    "tau2/domains/airline/policy.md": "10dc0525421521208be39cee235bba84a16e2bcba9899eb93d92cd81d2f62fc4",
    "tau2/domains/airline/tasks.json": "ccd8ba737b4cc371415af70151187788f728d6108d0916e73bb4317b40542052",
    "tau2/domains/airline/split_tasks.json": "b22ced4d9a9850ac9aea31c53bdcb6d6009058140bd9acc7db37c1d36222ba8b",
    "tau2/multilingual/en/pack.yaml": "6453ef2c2f06ca34fb0a4f90841780913a2f7af28b680a08be402190876e6435",
    "tau2/multilingual/en/airline_metadata_en.json": "d40cb3ab048cb0818483da9721bbdfb365c193c9cf4b8771094a2c6db5062b2d",
}

AIRLINE_TASKS = "tau2/domains/airline/tasks.json"
AIRLINE_SPLITS = "tau2/domains/airline/split_tasks.json"

ENV_VAR = "TAU2_DATA_DIR"


class DataError(RuntimeError):
    """The pinned data is missing, altered, or tau2 already reads another folder."""


def default_data_dir() -> Path:
    cache = os.environ.get("XDG_CACHE_HOME") or str(Path.home() / ".cache")
    return Path(cache) / "improveloop" / f"tau2-{TAU2_COMMIT[:12]}" / "data"


def locate(data_dir: str | Path | None = None) -> Path:
    """The data folder to use: an explicit one, else $TAU2_DATA_DIR, else the cache."""
    if data_dir is not None:
        return Path(data_dir).expanduser()
    env = os.environ.get(ENV_VAR)
    return Path(env).expanduser() if env else default_data_dir()


def file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


_VERIFIED: dict[tuple[str, str, int, int], str | None] = {}


def problems(data_dir: Path) -> list[str]:
    """Missing or altered pinned files. An empty list means the folder is good."""
    out = []
    for rel, want in PINNED_FILES.items():
        path = data_dir / rel
        if not path.is_file():
            out.append(f"missing: {rel}")
            continue
        stat = path.stat()
        key = (str(path.resolve()), want, stat.st_size, stat.st_mtime_ns)
        if key not in _VERIFIED:
            got = file_sha256(path)
            _VERIFIED[key] = None if got == want else got
        if _VERIFIED[key] is not None:
            out.append(f"altered: {rel} (sha256 {_VERIFIED[key][:12]}..., pinned {want[:12]}...)")
    return out


def require(data_dir: Path) -> None:
    found = problems(data_dir)
    if found:
        raise DataError(
            f"tau2 data in {data_dir} is not the pinned data: {'; '.join(found)}. "
            "Run: python -m tau2_baseline.data fetch"
        )


def raw_url(rel: str) -> str:
    return f"https://raw.githubusercontent.com/{TAU2_REPO}/{TAU2_COMMIT}/data/{rel}"


def fetch(data_dir: Path | None = None, *, opener=urllib.request.urlopen) -> Path:
    """Download each pinned file from the pinned commit; keep it only if its hash matches."""
    target = locate(data_dir)
    for rel, want in PINNED_FILES.items():
        path = target / rel
        if path.is_file() and file_sha256(path) == want:
            continue
        with opener(raw_url(rel), timeout=120) as resp:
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
    """Verify the data folder and point tau2 at it before tau2 is imported.

    Raises ``DataError`` if the data is not the pinned data, or if tau2 was
    already imported with a different data folder (tau2 fixes it at import).
    """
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
    return json.loads((data_dir / AIRLINE_TASKS).read_text(encoding="utf-8"))


def read_splits(data_dir: Path) -> dict[str, list[str]]:
    require(data_dir)
    return json.loads((data_dir / AIRLINE_SPLITS).read_text(encoding="utf-8"))


def installed_tau2_commit() -> str | None:
    """The commit an installed tau2 came from, read from its install record; None if unknown."""
    try:
        text = importlib.metadata.distribution("tau2").read_text("direct_url.json")
    except importlib.metadata.PackageNotFoundError:
        return None
    if not text:
        return None
    try:
        info = json.loads(text)
    except ValueError:
        return None
    commit = (info.get("vcs_info") or {}).get("commit_id")
    return commit if isinstance(commit, str) and commit else None


def tau2_installed() -> bool:
    try:
        importlib.metadata.distribution("tau2")
    except importlib.metadata.PackageNotFoundError:
        return False
    return True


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
    if cmd == "where":
        print(target)
        return 0
    print(__doc__)
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
