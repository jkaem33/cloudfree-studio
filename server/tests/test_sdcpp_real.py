"""The real stable-diffusion.cpp `sd-cli` through `SdCppEngine` (CI only; skipped locally).

Environment (set by the CI jobs `sdcpp-linux` / `sdcpp-windows`, see .github/workflows/ci.yml):

- STUDIO_TEST_SD_BIN: path of the pinned sd-cli, installed through the catalog
  (`python -m studio_server.model_setup --models sd.cpp-linux-x64-cpu`).
- STUDIO_TEST_SD_MODEL: a tiny single-file model (SDXS-512, sha256-checked by the job) for one
  real 256x256 render on the CPU.
- STUDIO_TEST_SD_UPSCALER: RealESRGAN_x4plus.safetensors (the catalog entry realesrgan-sdcpp).

What this proves on real binaries: every option the engine passes exists in the pinned
build, the progress bars and the "save result image" line have the format the parser
expects, a render and an upscale write PNGs of the exact size through the whole engine
(process group, filtered environment, result checks), and the release archive's layout
(shared libraries / DLLs next to sd-cli) starts at all.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import shutil
import subprocess
from pathlib import Path

import pytest

from studio_server import catalog as catalog_mod
from studio_server import platform_support
from studio_server.engine import RunOptions
from studio_server.image_sdcpp import SdCppEngine, SdCppProgress

SD_BIN = os.environ.get("STUDIO_TEST_SD_BIN")
MODEL = os.environ.get("STUDIO_TEST_SD_MODEL")
UPSCALER = os.environ.get("STUDIO_TEST_SD_UPSCALER")

pytestmark = pytest.mark.skipif(not SD_BIN, reason="real sd-cli only in CI (STUDIO_TEST_SD_BIN)")

# Every option SdCppEngine can put on a command line (image_sdcpp.build_command, _memory_flags)
OPTIONS_USED = (
    "--diffusion-model", "--model", "--llm", "--llm_vision", "--vae", "--prompt-file", "--negative-prompt-file",
    "--width", "--height", "--seed", "--steps", "--cfg-scale", "--sampling-method", "--scheduler", "--sigmas",
    "--init-img", "--strength", "--mask", "--ref-image", "--disable-image-metadata", "--output", "--mode",
    "--upscale-model", "--offload-to-cpu", "--vae-tiling",
)


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _place(src: Path, dest: Path) -> None:
    """The model file into the test's model folder (hard link, else a copy)."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    try:
        os.link(src, dest)
    except OSError:
        shutil.copy2(src, dest)


def _catalog(model: Path | None, upscaler: Path | None) -> catalog_mod.Catalog:
    def file(p: Path) -> dict:
        return {"path": p.name, "url": f"https://huggingface.co/ci/resolve/0/{p.name}", "size": p.stat().st_size,
                "sha256": _sha256(p)}

    lic = {"id": "ci", "name": "CI", "url": "https://example.org", "requires_acceptance": False}
    entries = []
    if model is not None:
        preset = {"model": model.name, "steps": 1, "cfg_scale": 1.0, "guide_seconds": {"gpu": 5, "cpu": 60}}
        entries.append({
            "id": "ci-sdxs", "name": "SDXS", "role": "image", "format": "sdcpp", "backend": "sdcpp", "root": "models",
            "path": "sdcpp/ci-sdxs", "bundle": "core", "files": [file(model)], "license": lic,
            "platforms": ["linux-x64", "windows-x64"], "description": {"en": "CI", "de": "CI"},
            "sdcpp": {"presets": {"entwurf": preset, "final": preset},
                      "capabilities": {"img2img": True, "edit": False, "inpaint": True, "references": False}},
        })
    if upscaler is not None:
        entries.append({
            "id": "ci-esrgan", "name": "Real-ESRGAN", "role": "upscale", "format": "sdcpp", "backend": "sdcpp",
            "root": "models", "path": "sdcpp/upscale", "bundle": "extra", "files": [file(upscaler)], "license": lic,
            "platforms": ["linux-x64", "windows-x64"], "description": {"en": "CI", "de": "CI"},
            "sdcpp": {"upscalers": {"4": upscaler.name}},
        })
    return catalog_mod.parse({"schema": 1, "hosts": ["huggingface.co"], "models": entries})


def _engine(settings, model=None, upscaler=None) -> SdCppEngine:
    model_p = Path(model) if model else None
    up_p = Path(upscaler) if upscaler else None
    cat = _catalog(model_p, up_p)
    for e in cat.entries:
        src = model_p if e.role == "image" else up_p
        _place(src, settings.models_dir / e.path / src.name)
    return SdCppEngine(settings=settings, catalog=cat, binary=Path(SD_BIN), timeout_seconds=40 * 60)


def test_pinned_build_has_every_option_the_engine_uses():
    out = subprocess.run([SD_BIN, "--help"], capture_output=True, text=True, timeout=60,
                         stdin=subprocess.DEVNULL, **platform_support.no_window_kwargs())
    text = out.stdout + out.stderr
    assert out.returncode == 0, text[-2000:]
    missing = [opt for opt in OPTIONS_USED if opt not in text]
    assert not missing, f"sd-cli --help lacks {missing}"
    assert "upscale" in text


@pytest.mark.skipif(not MODEL, reason="needs STUDIO_TEST_SD_MODEL")
def test_real_render_through_the_engine(settings):
    from PIL import Image

    eng = _engine(settings, model=MODEL)
    assert eng.check().ready, eng.check().detail
    seen: list[SdCppProgress] = []
    result = asyncio.run(eng.generate(preset="entwurf", prompt="a red apple on a wooden table", negative_prompt="",
                                      width=256, height=256, seed=1, on_progress=seen.append))
    with Image.open(result.path) as im:
        assert im.size == (256, 256) and im.mode == "RGB"
    progress = seen[-1]
    assert progress.bar_total == 1, "the sampling bar was not recognised"
    assert progress.wrote is not None, "the 'save result image' line was not recognised"
    eng.discard(result)


@pytest.mark.skipif(not UPSCALER, reason="needs STUDIO_TEST_SD_UPSCALER")
@pytest.mark.parametrize("factor", [4, 2])
def test_real_upscale_through_the_engine(settings, tmp_path, factor):
    from PIL import Image

    eng = _engine(settings, upscaler=UPSCALER)
    canvas = tmp_path / "ausgang.png"
    im = Image.new("RGB", (128, 64))
    for x in range(128):
        for y in range(64):
            im.putpixel((x, y), (x * 2, y * 4, 255 if (x // 8 + y // 8) % 2 else 30))
    im.save(canvas)
    result = asyncio.run(eng.generate(
        preset="entwurf", prompt="x", negative_prompt="", width=128, height=64, seed=1,
        options=RunOptions(images=[canvas], strength=0.0, steps=0, upscaler="realesrgan", upscale_factor=factor,
                           kind="hochskalieren")))
    with Image.open(result.path) as out:
        assert out.size == (128 * factor, 64 * factor)
    eng.discard(result)
