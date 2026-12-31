"""Seam for image engines: the interface the rest of Studio uses, and a registry.

Two image engines: the Draw Things engine (`engine.DrawThingsEngine`, id `drawthings`,
macOS on Apple silicon, always the default there) and stable-diffusion.cpp
(`image_sdcpp.SdCppEngine`, id `sdcpp`, the default on Windows and Linux). More engines
plug in without touching the job queue, the API or the UI: implement
`ImageEngineProtocol` (most easily by subclassing `engine.ImageEngine`, which already
brings the process handling, the work folder, the PID file and the blank-image check)
and register a factory here.

Which engine runs: `STUDIO_IMAGE_ENGINE` (`drawthings` | `sdcpp`; `auto` or empty = the
default), else Draw Things on macOS with Apple silicon, else stable-diffusion.cpp.

Rules every engine must keep (see engine.py and SPEC.md):

- One process per image job; when it ends, the OS frees all of its memory (workbench
  rule: never next to the chat model; `jobs.py` unloads the chat model first).
- Offline: no network, no downloads while rendering. Models come only from the model
  manager / setup.sh with a verified sha256.
- Prompts go through private files (0600), never on the command line.
- `check()` must be cheap enough to run before every job and every few seconds.

`create_image_engine(settings)` returns the engine for this machine. Nothing here changes
how the Draw Things engine behaves; on a Mac app.py builds it exactly as before.
"""

from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from . import platform_support
from .engine import DRAWTHINGS_ID, DrawThingsEngine, EngineProgress, EngineResult, EngineStatus, RunOptions

log = logging.getLogger("studio.engine")

SDCPP_ID = "sdcpp"


@runtime_checkable
class ImageEngineProtocol(Protocol):
    """What jobs.py, app.py and the diagnostics use from an image engine."""

    id: str
    label: str
    version: str | None
    work_dir: Path
    keep_awake: Callable[[int], Any] | None
    keep_awake_release: Callable[[Any], None] | None

    def check(self) -> EngineStatus: ...

    def describe(self, preset: str, kind: str | None = None, references: int = 0) -> dict[str, Any]: ...

    def metadata(self, preset: str, options: RunOptions | None = None) -> dict[str, Any]: ...

    def upscaler_problem(self, factor: int) -> str | None: ...

    # Since 2.0 (engine.ImageEngine has Draw-Things-compatible defaults): features in
    # /api/status, refusing job kinds an engine cannot do, the RAM a run needs.
    def capabilities(self) -> dict[str, Any]: ...

    def change_model(self, kind: str, references: int = 0) -> dict[str, str] | None: ...

    def art_problem(self, art: str, references: int = 0) -> str | None: ...

    def memory_needed(self, preset: str, kind: str | None = None, references: int = 0,
                      probe: bool = False) -> int | None: ...

    def clean_work_dir(self) -> None: ...

    def kill_orphan(self, grace_seconds: float = ...) -> bool: ...

    async def generate(
        self,
        *,
        preset: str,
        prompt: str,
        negative_prompt: str,
        width: int,
        height: int,
        seed: int,
        on_progress: Callable[[EngineProgress], None] | None = None,
        cancel: asyncio.Event | None = None,
        options: RunOptions | None = None,
    ) -> EngineResult: ...

    def discard(self, result: EngineResult) -> None: ...


EngineFactory = Callable[[Any], ImageEngineProtocol]


def _drawthings(settings: Any) -> ImageEngineProtocol:
    return DrawThingsEngine(
        binary=settings.engine_bin,
        models_dir=settings.engine_models_dir,
        work_dir=settings.work_dir,
        expected_sha256=settings.engine_sha256 or None,
        version=settings.engine_version or None,
        released=settings.engine_released,
    )


def _sdcpp(settings: Any) -> ImageEngineProtocol:
    from .image_sdcpp import SdCppEngine  # imported only when this engine is used

    return SdCppEngine(settings=settings)


# id -> factory(settings). Add new engines here; keep ids stable (stored in job data).
IMAGE_ENGINES: dict[str, EngineFactory] = {DRAWTHINGS_ID: _drawthings, SDCPP_ID: _sdcpp}
# The Mac default (kept for older imports); default_image_engine_id() decides per platform
DEFAULT_IMAGE_ENGINE = DRAWTHINGS_ID


def default_image_engine_id(settings: Any = None) -> str:
    """STUDIO_IMAGE_ENGINE if it names an engine; else Draw Things on macOS with Apple silicon
    (installed or not, as before 2.0), else stable-diffusion.cpp."""
    wanted = (os.environ.get("STUDIO_IMAGE_ENGINE") or "").strip().lower()
    if wanted in IMAGE_ENGINES:
        return wanted
    if wanted and wanted != "auto":
        log.warning("STUDIO_IMAGE_ENGINE=%s is unknown; using the default", wanted)
    if platform_support.apple_silicon():
        return DRAWTHINGS_ID
    return SDCPP_ID


def create_image_engine(settings: Any, engine_id: str | None = None) -> ImageEngineProtocol:
    """The image engine `engine_id` (default: `default_image_engine_id(settings)`)."""
    key = engine_id or default_image_engine_id(settings)
    try:
        factory = IMAGE_ENGINES[key]
    except KeyError:
        raise ValueError(f"Unknown image engine: {key}") from None
    return factory(settings)
