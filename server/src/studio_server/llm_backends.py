"""Choosing the chat backend: MLX (Apple silicon) or llama.cpp (GGUF, every platform).

Order of decision (`choose_backend`):

1. `STUDIO_LLM_BACKEND` = `mlx` | `llamacpp` (aliases `llama.cpp`, `llama`, `gguf`) forces one;
   `auto` or empty means "decide below".
2. The format of the active chat model from the model catalog: `"mlx"` or `"gguf"`
   (passed as `model_format` by the model manager).
3. The model path itself: a `.gguf` file, or a folder with `.gguf` files and no MLX
   `config.json` + `*.safetensors`, is llama.cpp; anything else is MLX.
4. If still unclear: MLX on Apple silicon, llama.cpp elsewhere.

Settings from the environment (all optional):

- `STUDIO_MODEL_DIR`: the chat model (folder or .gguf file); default from config.
- `STUDIO_LLAMA_SERVER`: path of `llama-server`; default: newest build under
  `<engine>/llama.cpp/` (see `llm_llamacpp.find_llama_server`).
- `STUDIO_LLM_MMPROJ`: vision projector for llama.cpp; default `mmproj*.gguf` next to
  the model; `none` turns vision off.
- `STUDIO_LLAMA_GPU_LAYERS`: layers on the GPU (default all = 999; 0 = CPU only).
- `STUDIO_LLAMA_ARGS`: extra arguments for llama-server (split like a shell would).
"""

from __future__ import annotations

import logging
import os
import shlex
from pathlib import Path
from typing import Any

from .compatibility import ADAPTERS
from .llm import LLMBackend, MlxBackend
from .llm_llamacpp import GPU_LAYERS_ALL, LlamaCppBackend, find_llama_server

log = logging.getLogger("studio.llm")

BACKENDS = ("mlx", "llamacpp")
_ALIASES = {
    "mlx": "mlx",
    "llamacpp": "llamacpp",
    "llama.cpp": "llamacpp",
    "llama": "llamacpp",
    "gguf": "llamacpp",
}
# Catalog field `format` -> backend
FORMAT_BACKEND = {fmt: spec.backend for fmt, spec in ADAPTERS.items() if "chat" in spec.roles}


def normalize_backend(value: Any) -> str | None:
    """'llama.cpp' -> 'llamacpp'; 'auto', '' or unknown -> None."""
    if not isinstance(value, str):
        return None
    return _ALIASES.get(value.strip().lower())


def detect_format(model_path: Path) -> str | None:
    """"gguf" | "mlx" | None (unknown / missing) from the files, without loading anything."""
    p = Path(model_path).expanduser()
    if p.is_file():
        return "gguf" if p.suffix.lower() == ".gguf" else None
    if not p.is_dir():
        return None
    try:
        names = [c.name.lower() for c in p.iterdir()]
    except OSError:
        return None
    has_gguf = any(n.endswith(".gguf") and not n.startswith("mmproj") for n in names)
    has_mlx = "config.json" in names and any(n.endswith(".safetensors") for n in names)
    if has_mlx:
        return "mlx"
    if has_gguf:
        return "gguf"
    return None


def apple_silicon() -> bool:
    """Same result as before 2.0; the check lives in platform_support now."""
    from .platform_support import apple_silicon as _apple_silicon

    return _apple_silicon()


def choose_backend(model_path: Path, model_format: str | None = None, override: str | None = None) -> str:
    """'mlx' or 'llamacpp' (see the module docstring for the order)."""
    forced = normalize_backend(override if override is not None else os.environ.get("STUDIO_LLM_BACKEND"))
    if forced:
        return forced
    by_catalog = FORMAT_BACKEND.get((model_format or "").strip().lower())
    if by_catalog:
        return by_catalog
    by_files = detect_format(model_path)
    if by_files:
        return FORMAT_BACKEND[by_files]
    return "mlx" if apple_silicon() else "llamacpp"


def _mmproj_setting() -> Path | bool:
    raw = (os.environ.get("STUDIO_LLM_MMPROJ") or "").strip()
    if not raw:
        return True
    if raw.lower() in ("none", "off", "0", "false"):
        return False
    return Path(raw).expanduser()


def _gpu_layers() -> int:
    raw = (os.environ.get("STUDIO_LLAMA_GPU_LAYERS") or "").strip().lower()
    if raw in ("", "all", "auto"):
        return GPU_LAYERS_ALL
    try:
        return max(0, min(int(raw), GPU_LAYERS_ALL))
    except ValueError:
        log.warning("STUDIO_LLAMA_GPU_LAYERS=%r is not a number; using all layers", raw)
        return GPU_LAYERS_ALL


def create_llm_backend(
    settings: Any,
    *,
    model_path: Path | None = None,
    model_format: str | None = None,
    display_name: str | None = None,
    override: str | None = None,
    kill_orphan: bool = True,
) -> LLMBackend:
    """The chat backend for `model_path` (default `settings.model_dir`).

    `settings` needs `model_dir`, `engine_root` and `work_dir` (config.Settings).
    For llama.cpp a llama-server left over from a hard crash is stopped first.
    """
    path = Path(model_path or settings.model_dir)
    kind = choose_backend(path, model_format, override)
    if kind == "mlx":
        return MlxBackend(path, display_name=display_name)
    server = find_llama_server(settings.engine_root, os.environ.get("STUDIO_LLAMA_SERVER") or None)
    if server is None:
        # Loading reports it in the UI; the path tells the person where it was expected
        log.warning("llama-server not found under %s", Path(settings.engine_root) / "llama.cpp")
    try:
        extra = shlex.split(os.environ.get("STUDIO_LLAMA_ARGS") or "")
    except ValueError:
        log.warning("STUDIO_LLAMA_ARGS could not be parsed; ignored")
        extra = []
    backend = LlamaCppBackend(
        path,
        server_bin=server,
        mmproj=_mmproj_setting(),
        display_name=display_name,
        gpu_layers=_gpu_layers(),
        extra_args=extra,
        run_dir=settings.work_dir,
    )
    if kill_orphan:
        try:
            backend.kill_orphan()
        except Exception:  # noqa: BLE001 - never block the start over this
            log.exception("Checking for an orphaned llama-server failed")
    return backend


def backend_info(backend: Any) -> dict[str, Any]:
    """Small description for status and diagnostics (no secrets)."""
    info: dict[str, Any] = {"id": getattr(backend, "backend_id", None) or "custom"}
    if isinstance(backend, LlamaCppBackend):
        model = backend.model_file()
        info.update({
            "model_file": model.name if model else None,
            "server": str(backend.server_bin) if backend.server_bin else None,
            "server_found": bool(backend.server_bin and backend.server_bin.is_file()),
            "mmproj": backend.mmproj_file().name if backend.mmproj_file() else None,
            "port": backend.port,
            "running": backend.alive(),
        })
    elif isinstance(backend, MlxBackend):
        info["model_dir"] = backend.model_dir.name
    return info
