"""Worker identity: a process id plus that process's start time.

A pid alone is not an identity, because the system reuses pids. The start
time (with the boot id on Linux) tells a reused pid apart from the original
process, so a new process cannot pass as a worker that has gone.
"""

from __future__ import annotations

import ctypes
import os
import sys
import threading
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

IdentityOf = Callable[[int], "str | None"]


def process_start_identity(pid: int) -> str | None:
    """The start identity of a live process, or None when it is gone or unreadable."""
    if type(pid) is not int or pid <= 0:
        return None
    try:
        if sys.platform.startswith("linux"):
            stat = Path(f"/proc/{pid}/stat").read_text()
            fields = stat[stat.rindex(")") + 2:].split()
            if fields[0] in {"Z", "X"}:  # a zombie has already exited
                return None
            boot = Path("/proc/sys/kernel/random/boot_id").read_text().strip()
            return f"linux:{boot}:{fields[19]}"
        if sys.platform == "darwin":
            return _macos_start(pid)
    except (OSError, ValueError, IndexError, AttributeError):
        return None
    return None  # unsupported platform: fail closed, no claim can be bound


def _macos_start(pid: int) -> str | None:
    # proc_bsdinfo from the public sys/proc_info.h ABI (PROC_PIDTBSDINFO = 3).
    class BSDInfo(ctypes.Structure):
        _fields_ = [("header", ctypes.c_uint32 * 12), ("comm", ctypes.c_char * 16),
                    ("name", ctypes.c_char * 32), ("process", ctypes.c_uint32 * 6),
                    ("start_seconds", ctypes.c_uint64), ("start_microseconds", ctypes.c_uint64)]

    info = BSDInfo()
    fn = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo
    fn.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_uint64, ctypes.c_void_p, ctypes.c_int]
    fn.restype = ctypes.c_int
    size = ctypes.sizeof(info)
    if fn(pid, 3, 0, ctypes.byref(info), size) != size or info.header[3] != pid:
        return None
    return f"macos:{info.start_seconds}:{info.start_microseconds}"


@dataclass(frozen=True)
class WorkerIdentity:
    """Who holds a claim: the process (pid and start identity) and one worker in it."""

    pid: int
    start: str
    worker_id: str

    def as_dict(self) -> dict[str, object]:
        return {"pid": self.pid, "start": self.start, "worker_id": self.worker_id}


def current_worker(worker_id: str | None = None, *,
                   identity_of: IdentityOf = process_start_identity) -> WorkerIdentity:
    """The identity of a worker in this process. Threads each take their own ``worker_id``."""
    pid = os.getpid()
    start = identity_of(pid)
    if start is None:
        raise RuntimeError("cannot read this process's start identity; claims cannot be bound")
    name = worker_id or f"{threading.current_thread().name}-{uuid.uuid4().hex[:8]}"
    return WorkerIdentity(pid=pid, start=start, worker_id=name)
