"""Seam for image engines: the interface the rest of Studio uses, and a registry.

Today there is exactly one image engine, the Draw Things engine (`engine.DrawThingsEngine`,
id `drawthings`, macOS on Apple silicon). Other platforms can get their own engine later
(for example stable-diffusion.cpp or a ComfyUI-free diffusers runner) without touching
the job queue, the API or the UI: implement `ImageEngineProtocol` (most easily by
subclassing `engine.ImageEngine`, which already brings the process handling, the work
folder, the PID file and the blank-image check) and register a factory here.

Rules every engine must keep (see engine.py and SPEC.md):

- One process per image job; when it ends, the OS frees all of its memory (workbench
  rule: never next to the chat model; `jobs.py` unloads the chat model first).
- Offline: no network, no downloads while rendering. Models come only from the model
  manager / setup.sh with a verified sha256.
- Prompts go through private files (0600), never on the command line.
- `check()` must be cheap enough to run before every job and every few seconds.

`create_image_engine(settings)` returns the engine for this machine. Nothing here changes
how the Draw Things engine behaves; app.py builds it exactly as before.
"""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any, Callable, Protocol, runtime_checkable

from .engine import DRAWTHINGS_ID, DrawThingsEngine, EngineProgress, EngineResult, EngineStatus, RunOptions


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

    def describe(self, preset: str) -> dict[str, Any]: ...

    def metadata(self, preset: str, options: RunOptions | None = None) -> dict[str, Any]: ...

    def upscaler_problem(self, factor: int) -> str | None: ...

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


# id -> factory(settings). Add new engines here; keep ids stable (stored in job data).
IMAGE_ENGINES: dict[str, EngineFactory] = {DRAWTHINGS_ID: _drawthings}
DEFAULT_IMAGE_ENGINE = DRAWTHINGS_ID


def create_image_engine(settings: Any, engine_id: str | None = None) -> ImageEngineProtocol:
    """The image engine `engine_id` (default: the Draw Things engine)."""
    key = engine_id or DEFAULT_IMAGE_ENGINE
    try:
        factory = IMAGE_ENGINES[key]
    except KeyError:
        raise ValueError(f"Unknown image engine: {key}") from None
    return factory(settings)
