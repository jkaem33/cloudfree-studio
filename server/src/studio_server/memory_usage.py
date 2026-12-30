"""Real memory figures for the memory display: who uses how much right now?

macOS counts a "footprint" per process (phys_footprint): what Activity Monitor
shows as memory, including the GPU buffers of MLX and Metal. Studio reads it
without special rights for its own processes via `proc_pid_rusage` from libproc:

- Studio itself (with Qwen3.6, which runs in the server process),
- the image engine (draw-things-cli, separate process, only during a render),
- the helper model (separate process, only while loaded),
- the dictation model Whisper (separate process, only while loaded).

Everything else ("Other apps and the system") is total − free − Studio.

Linux: proportional set size (Pss from /proc/<pid>/smaps_rollup, else VmRSS).
Windows: private bytes (GetProcessMemoryInfo PrivateUsage). GPU memory of llama.cpp
and stable-diffusion.cpp in VRAM is not part of either figure.
"""

from __future__ import annotations

import asyncio
import contextlib
import ctypes
import ctypes.util
import logging
import os
import re
from pathlib import Path
from typing import Any, AsyncIterator, Callable

from . import platform_support

log = logging.getLogger("studio.memory_usage")

RUSAGE_INFO_V0 = 0
LOOK_SECONDS = 0.1  # a reader can take a gigabyte in half a second


class _RusageInfoV0(ctypes.Structure):
    _fields_ = [
        ("ri_uuid", ctypes.c_uint8 * 16),
        ("ri_user_time", ctypes.c_uint64),
        ("ri_system_time", ctypes.c_uint64),
        ("ri_pkg_idle_wkups", ctypes.c_uint64),
        ("ri_interrupt_wkups", ctypes.c_uint64),
        ("ri_pageins", ctypes.c_uint64),
        ("ri_wired_size", ctypes.c_uint64),
        ("ri_resident_size", ctypes.c_uint64),
        ("ri_phys_footprint", ctypes.c_uint64),
        ("ri_proc_start_abstime", ctypes.c_uint64),
        ("ri_proc_exit_abstime", ctypes.c_uint64),
    ]


_libproc: Any = None
_libproc_failed = False


def _lib() -> Any:
    global _libproc, _libproc_failed
    if _libproc is not None or _libproc_failed:
        return _libproc
    try:
        path = ctypes.util.find_library("proc") or "/usr/lib/libproc.dylib"
        lib = ctypes.CDLL(path, use_errno=True)
        lib.proc_pid_rusage.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]
        lib.proc_pid_rusage.restype = ctypes.c_int
        _libproc = lib
    except (OSError, AttributeError):
        _libproc_failed = True
        log.info("libproc not available: no per-process memory figures")
    return _libproc


_KB_FIELD = r"^{name}:\s+(\d+)\s*kB"


def parse_proc_kb(text: str, name: str) -> int | None:
    """A "<name>: <n> kB" field of /proc/<pid>/smaps_rollup or status, in bytes."""
    m = re.search(_KB_FIELD.format(name=re.escape(name)), text or "", re.M)
    return int(m.group(1)) * 1024 if m else None


def _linux_bytes(pid: int, proc: Path = Path("/proc")) -> int | None:
    for file, field in (("smaps_rollup", "Pss"), ("status", "VmRSS")):
        try:
            text = (proc / str(pid) / file).read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        value = parse_proc_kb(text, field)
        if value:
            return value
    return None


def footprint(pid: int | None) -> int | None:
    """A process's footprint in bytes (as in Activity Monitor), else None."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    if platform_support.IS_LINUX:
        return _linux_bytes(pid)
    if platform_support.IS_WINDOWS:
        value = platform_support.process_private_bytes(pid)
        return value if value and value > 0 else None
    lib = _lib()
    if lib is None:
        return None
    info = _RusageInfoV0()
    if lib.proc_pid_rusage(pid, RUSAGE_INFO_V0, ctypes.byref(info)) != 0:
        return None
    value = int(info.ri_phys_footprint)
    return value if value > 0 else None


def too_much(pid: int, most: int) -> bool:
    """Does the process take more than `most` bytes?"""
    taken = footprint(pid)
    if taken is None or taken <= most:
        return False
    log.warning("Process %s is ended: it takes %d MB, and %d MB are its limit", pid, taken // 1024**2, most // 1024**2)
    return True


@contextlib.asynccontextmanager
async def held(proc: asyncio.subprocess.Process, most: int) -> AsyncIterator[None]:
    """Ends `proc` as soon as it takes more than `most` bytes, as long as the block runs. For a process that reads a
    file from outside: on macOS it cannot limit itself (`platform_support.limit_self`)."""
    async def look() -> None:
        while proc.returncode is None:
            if await asyncio.to_thread(too_much, proc.pid, most):
                with contextlib.suppress(ProcessLookupError):
                    proc.kill()
                return
            await asyncio.sleep(LOOK_SECONDS)

    looking = asyncio.create_task(look())
    try:
        yield
    finally:
        looking.cancel()


def view(
    *,
    memory: dict[str, Any],
    llm_state: str,
    engine_pid: int | None,
    helper_pid: int | None,
    diktat_pid: int | None = None,
    idle_pids: dict[str, int] | None = None,
    measure: Callable[[int | None], int | None] = footprint,
    own_pid: int | None = None,
) -> dict[str, Any]:
    """Memory picture for GET /api/speicher (bytes; None = not measurable)."""
    total = memory.get("total")
    available = memory.get("available")
    studio = measure(own_pid if own_pid is not None else os.getpid())
    engine = measure(engine_pid) if engine_pid else None
    helper = measure(helper_pid) if helper_pid else None
    diktat = measure(diktat_pid) if diktat_pid else None
    # Idle work: image description (Qwen3.5 4B with image encoder) and embedding model
    idle_models = {name: measure(pid) for name, pid in (idle_pids or {}).items() if pid}
    idle_bytes = [v for v in idle_models.values() if isinstance(v, int)]
    idle = sum(idle_bytes) if idle_bytes else None
    used = total - available if isinstance(total, int) and isinstance(available, int) else None
    known = sum(v for v in (studio, engine, helper, diktat, idle) if isinstance(v, int))
    others = max(0, used - known) if used is not None else None
    return {
        "total": total,
        "available": available,
        "used": used,
        "pressure": memory.get("pressure"),
        "swap_used": memory.get("swap_used"),
        # Qwen3.6 runs in the Studio process: loaded = most of it
        "studio": {"bytes": studio, "qwen": llm_state},
        "engine": {"bytes": engine} if engine_pid else None,
        "helper": {"bytes": helper} if helper_pid else None,
        # Whisper for dictation (separate process, loaded only for a few minutes after dictating)
        "diktat": {"bytes": diktat} if diktat_pid else None,
        "leerlauf": {"bytes": idle, "models": sorted(idle_models)} if idle_models else None,
        "others": others,
    }
