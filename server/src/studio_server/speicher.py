"""Echte Speicherwerte für die Speicher-Anzeige: wer belegt gerade wie viel?

macOS zählt pro Prozess den „Footprint“ (phys_footprint): das, was die Aktivitätsanzeige
als Speicher zeigt, inklusive GPU-Puffern von MLX und Metal. Studio liest ihn ohne
Rechte für die eigenen Prozesse über `proc_pid_rusage` aus libproc:

- Studio selbst (mit Qwen3.6, das im Serverprozess läuft),
- die Bild-Engine (draw-things-cli, eigener Prozess, nur während eines Renders),
- das Helfer-Modell (eigener Prozess, nur wenn geladen),
- das Diktat-Modell Whisper (eigener Prozess, nur wenn geladen).

Alles Übrige („Andere Apps und macOS“) ergibt sich aus Gesamt − frei − Studio.
"""

from __future__ import annotations

import ctypes
import ctypes.util
import logging
import os
from typing import Any, Callable

log = logging.getLogger("studio.speicher")

RUSAGE_INFO_V0 = 0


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
        log.info("libproc nicht verfügbar: keine Prozess-Speicherwerte")
    return _libproc


def footprint(pid: int | None) -> int | None:
    """Footprint eines Prozesses in Bytes (wie die Aktivitätsanzeige), sonst None."""
    if not isinstance(pid, int) or pid <= 0:
        return None
    lib = _lib()
    if lib is None:
        return None
    info = _RusageInfoV0()
    if lib.proc_pid_rusage(pid, RUSAGE_INFO_V0, ctypes.byref(info)) != 0:
        return None
    value = int(info.ri_phys_footprint)
    return value if value > 0 else None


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
    """Speicherbild für GET /api/speicher (Bytes; None = nicht messbar)."""
    total = memory.get("total")
    available = memory.get("available")
    studio = measure(own_pid if own_pid is not None else os.getpid())
    engine = measure(engine_pid) if engine_pid else None
    helper = measure(helper_pid) if helper_pid else None
    diktat = measure(diktat_pid) if diktat_pid else None
    # Leerlauf-Arbeit: Bildbeschreibung (Qwen3.5 4B mit Bild-Encoder) und Embedding-Modell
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
        # Qwen3.6 läuft im Studio-Prozess: geladen = der größte Teil davon
        "studio": {"bytes": studio, "qwen": llm_state},
        "engine": {"bytes": engine} if engine_pid else None,
        "helper": {"bytes": helper} if helper_pid else None,
        # Whisper fürs Diktat (eigener Prozess, nur einige Minuten nach einem Diktat geladen)
        "diktat": {"bytes": diktat} if diktat_pid else None,
        "leerlauf": {"bytes": idle, "models": sorted(idle_models)} if idle_models else None,
        "others": others,
    }
