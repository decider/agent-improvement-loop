"""Content hash of a product source directory, pinned on each job at submission."""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

# Caches and version-control data change without the source changing.
IGNORED_DIRS = frozenset({".git", "__pycache__", ".pytest_cache", ".mypy_cache", ".venv"})
IGNORED_SUFFIXES = (".pyc", ".pyo")


def source_sha256(root: str | Path) -> str:
    """Hash every file under ``root`` by relative path and bytes; symlinks by their target text."""
    base = Path(root)
    if not base.is_dir():
        raise ValueError(f"source directory not found: {base}")
    digest = hashlib.sha256()
    for directory, dirs, files in os.walk(base):
        dirs[:] = sorted(d for d in dirs if d not in IGNORED_DIRS)
        here = Path(directory)
        entries = [here / d for d in dirs if (here / d).is_symlink()]
        entries += [here / f for f in files if not f.endswith(IGNORED_SUFFIXES)]
        for path in sorted(entries):
            rel = path.relative_to(base).as_posix()
            if path.is_symlink():
                body = b"link:" + os.readlink(path).encode()
            else:
                body = b"file:" + hashlib.sha256(path.read_bytes()).hexdigest().encode()
            digest.update(rel.encode() + b"\0" + body + b"\n")
    return digest.hexdigest()
