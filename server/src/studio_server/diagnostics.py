"""Diagnostics: versions, graphics card and measurements (time to first token, s/step).

Only what reveals no content is stored: numbers, timestamps, preset and sheet
number. No prompts, no chat texts, no secrets. File: the metrics file in the
data folder (`messwerte.json` / `metrics.json`, the last 20 values per kind).
"""

from __future__ import annotations

import logging
import os
import platform
import statistics
import subprocess
from importlib import metadata
from pathlib import Path
from typing import Any

from . import i18n
from .i18n import msg
from .storage import now_iso, read_json, write_json

log = logging.getLogger("studio.diagnostics")

i18n.register({
    "diagnostics.driver": {"en": "driver {version}", "de": "Treiber {version}"},
})

KEEP = 20

PACKAGES = (
    ("studio-server", "Cloudfree Studio"),
    ("mlx", "MLX"),
    ("mlx-lm", "mlx-lm"),
    ("mlx-vlm", "mlx-vlm"),
    ("fastapi", "FastAPI"),
    ("uvicorn", "uvicorn"),
)


def _version(dist: str) -> str | None:
    try:
        return metadata.version(dist)
    except metadata.PackageNotFoundError:
        return None


def _chip() -> str | None:
    try:
        out = subprocess.run(
            ["/usr/sbin/sysctl", "-n", "machdep.cpu.brand_string"],
            capture_output=True, text=True, timeout=2, check=False,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout.strip() or None


def os_release(text: str) -> str | None:
    """PRETTY_NAME (else NAME VERSION_ID) from /etc/os-release."""
    values: dict[str, str] = {}
    for line in text.splitlines():
        key, sep, value = line.partition("=")
        if sep:
            values[key.strip()] = value.strip().strip('"').strip("'")
    pretty = values.get("PRETTY_NAME")
    if pretty:
        return pretty
    name = " ".join(v for v in (values.get("NAME"), values.get("VERSION_ID")) if v)
    return name or None


def _other_os() -> list[dict[str, str]]:
    """Windows/Linux: operating system and CPU (no subprocess on Linux; cached probe)."""
    from . import hardware, platform_support

    items: list[dict[str, str]] = []
    if platform_support.IS_WINDOWS:
        items.append({"name": "Windows", "version": hardware.windows_version(platform.version())})
    elif platform_support.IS_LINUX:
        try:
            pretty = os_release(Path("/etc/os-release").read_text(encoding="utf-8", errors="replace"))
        except OSError:
            pretty = None
        items.append({"name": "Linux", "version": pretty or platform.release()})
    try:
        cpu = hardware.detect().cpu
    except Exception:  # noqa: BLE001
        cpu = None
    if cpu:
        items.append({"name": "CPU", "version": cpu})
    return items


_VERSIONS: list[dict[str, str]] | None = None


def versions() -> list[dict[str, str]]:
    """Program versions (determined once per server run)."""
    global _VERSIONS
    if _VERSIONS is None:
        items: list[dict[str, str]] = []
        for dist, name in PACKAGES:
            v = _version(dist)
            if v:
                items.append({"name": name, "version": v})
        items.append({"name": "Python", "version": platform.python_version()})
        mac = platform.mac_ver()[0]
        if mac:
            items.append({"name": "macOS", "version": mac})
            chip = _chip()
            if chip:
                items.append({"name": "Chip", "version": chip})
        else:
            items.extend(_other_os())
        _VERSIONS = items
    return list(_VERSIONS)


def graphics() -> list[dict[str, str]]:
    """The graphics cards with memory and driver, as `hardware.detect` knows them (cached probe).

    One line for all, like "GeForce RTX 4070, 12282 MB, driver 580.88"; nothing for Apple silicon,
    whose graphics are part of the chip.
    """
    from . import hardware, platform_support

    if platform_support.apple_silicon():
        return []  # before the probe: the Mac app waits only a few seconds for the diagnostics
    cards = [", ".join(filter(None, (
        g.name,
        f"{g.vram_bytes // 1024**2} MB" if g.vram_bytes else None,
        msg("diagnostics.driver", version=g.driver) if g.driver else None,
    ))) for g in hardware.detect().gpus if g.vendor != "apple"]
    return [{"name": "GPU", "version": "; ".join(cards)}] if cards else []


def engine_builds(engine_root: Path) -> list[dict[str, str]]:
    """The llama.cpp and stable-diffusion.cpp builds in use, like "b13368 (cuda-13.5)".

    Read every time: an engine can be installed while Studio runs. A program from another place
    (STUDIO_LLAMA_SERVER, STUDIO_SDCPP_BIN) is only "custom", so no path gets into the report.
    """
    from .image_sdcpp import SDCPP_DIR, find_sd_binary
    from .llm_llamacpp import ENGINE_SUBDIR, find_llama_server
    from .model_download import installed_variant

    items: list[dict[str, str]] = []
    for name, folder, binary in (
        ("llama.cpp", ENGINE_SUBDIR, find_llama_server(engine_root, os.environ.get("STUDIO_LLAMA_SERVER") or None)),
        ("stable-diffusion.cpp", SDCPP_DIR, find_sd_binary(engine_root, os.environ.get("STUDIO_SDCPP_BIN") or None)),
    ):
        if binary is None:
            continue
        root = (Path(engine_root) / folder).resolve()
        build = next((p for p in binary.resolve().parents if p.parent == root), None)
        variant = installed_variant(build) if build else None
        items.append({"name": name, "version": (build.name if build else "custom") + (f" ({variant})" if variant else "")})
    return items


def _median(values: list[float]) -> float | None:
    return round(statistics.median(values), 2) if values else None


class Metrics:
    """Measurements of the last chat answers and renders."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        raw = read_json(self.path, {})
        raw = raw if isinstance(raw, dict) else {}
        chat = raw.get("chat")
        render = raw.get("render")
        self.chat: list[dict[str, Any]] = [c for c in chat if isinstance(c, dict)][-KEEP:] if isinstance(chat, list) else []
        self.render: dict[str, list[dict[str, Any]]] = {}
        if isinstance(render, dict):
            for key, runs in render.items():
                if isinstance(key, str) and isinstance(runs, list):
                    self.render[key] = [r for r in runs if isinstance(r, dict)][-KEEP:]

    def _save(self) -> None:
        try:
            write_json(self.path, {"chat": self.chat, "render": self.render})
        except OSError:
            log.warning("Could not write the metrics file")

    def record_chat(self, stats: dict[str, Any]) -> None:
        """After a chat answer: keep only numbers."""
        ttft = stats.get("first_token_seconds")
        if not isinstance(ttft, (int, float)):
            return
        entry = {
            "at": now_iso(),
            "first_token_seconds": round(float(ttft), 2),
            "tokens_per_second": _num(stats.get("tokens_per_second")),
            "prompt_tokens": _int(stats.get("prompt_tokens")),
            "tokens": _int(stats.get("tokens")),
            "loaded": bool(stats.get("loaded_model")),
            # With "loaded" the load time is already part of the first token
            "load_seconds": _num(stats.get("load_seconds")),
        }
        self.chat = (self.chat + [entry])[-KEEP:]
        self._save()

    def record_render(self, *, preset: str, seconds: float, steps: int, seconds_per_step: float | None, sheet: str | None) -> None:
        entry = {
            "at": now_iso(),
            "sheet": sheet,
            "seconds": round(float(seconds), 1),
            "steps": int(steps),
            "seconds_per_step": round(float(seconds_per_step), 2) if seconds_per_step else None,
        }
        runs = self.render.setdefault(preset, [])
        runs.append(entry)
        self.render[preset] = runs[-KEEP:]
        self._save()

    def view(self) -> dict[str, Any]:
        warm = [c["first_token_seconds"] for c in self.chat if not c.get("loaded")]
        cold = [c["first_token_seconds"] for c in self.chat if c.get("loaded")]
        tps = [c["tokens_per_second"] for c in self.chat if isinstance(c.get("tokens_per_second"), (int, float))]
        last_chat = self.chat[-1] if self.chat else None
        render: dict[str, Any] = {}
        for preset, runs in self.render.items():
            rates = [r["seconds_per_step"] for r in runs if isinstance(r.get("seconds_per_step"), (int, float))]
            render[preset] = {
                "count": len(runs),
                "last": runs[-1] if runs else None,
                "median_seconds": _median([r["seconds"] for r in runs if isinstance(r.get("seconds"), (int, float))]),
                "median_seconds_per_step": _median(rates),
            }
        return {
            "chat": {
                "count": len(self.chat),
                "last": last_chat,
                # without loading the model (diagnostics measures that separately)
                "median_first_token_seconds": _median(warm),
                "median_first_token_seconds_with_load": _median(cold),
                "median_tokens_per_second": _median(tps),
            },
            "render": render,
        }


def _num(v: Any) -> float | None:
    return round(float(v), 1) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _int(v: Any) -> int | None:
    return int(v) if isinstance(v, int) and not isinstance(v, bool) else None
