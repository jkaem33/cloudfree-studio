"""stable-diffusion.cpp image engine (image_sdcpp.py) with the fake sd-cli (fake_sd.py).

Runs on macOS, Linux and Windows: the fake is installed as `sd-cli` with a `#!python`
line (POSIX) or as `sd-cli.cmd` (Windows). The models are tiny files of a test catalog,
so nothing large is written and nothing is downloaded.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

from studio_server import catalog as catalog_mod
from studio_server import engine as engine_mod
from studio_server import hardware, image_engines, image_sdcpp, platform_support, timing
from studio_server.engine import EngineCancelled, EngineError, EngineUnavailable, LineSplitter, RunOptions
from studio_server.image_sdcpp import SdCppEngine, SdCppProgress, SdCppStatus, find_sd_binary

FAKE = Path(__file__).with_name("fake_sd.py")
GiB = 1024**3
POSIX = pytest.mark.skipif(sys.platform == "win32", reason="POSIX signals / exec bits")

SHA = "0" * 64


def _file(name: str, size: int = 16) -> dict:
    return {"path": name, "url": f"https://huggingface.co/x/y/resolve/r/{name}", "size": size, "sha256": SHA}


def _model(eid: str, path: str, files: list[str], sdcpp: dict, *, role: str = "image", bundle: str = "core",
           acceptance: bool = False) -> dict:
    return {
        "id": eid, "name": eid.replace("-", " ").title(), "variant": "test", "role": role, "format": "sdcpp",
        "backend": "sdcpp", "root": "models", "path": path, "bundle": bundle, "requires": ["engine:sdcpp"],
        "files": [_file(f) for f in files],
        "license": {"id": "apache-2.0", "name": "Apache", "url": "https://example.org", "requires_acceptance": acceptance},
        "platforms": ["linux-x64", "windows-x64"], "description": {"en": "x", "de": "x"}, "sdcpp": sdcpp,
    }


def _preset(dm: str, steps: int, cfg: float = 1.0, method: str | None = None, sigmas: str | None = None) -> dict:
    return {"diffusion_model": dm, "steps": steps, "cfg_scale": cfg, "sampling_method": method, "scheduler": None,
            "sigmas": sigmas, "guide_seconds": {"gpu": 11, "cpu": 300}}


def catalog_data() -> dict:
    engine = {
        "id": "sd.cpp-linux-x64-cpu", "name": "stable-diffusion.cpp", "variant": "cpu", "role": "engine",
        "format": "binary", "backend": "sdcpp", "root": "engine", "path": "sd.cpp/master-1-abc", "bundle": "optional",
        "provides": "engine:sdcpp", "engine": {"kind": "sdcpp", "build": "master-1-abc", "variant": "cpu",
                                               "asset_suffix": "bin-Linux-Ubuntu-24.04-x86_64.zip"},
        "files": [{**_file("sd.zip"), "url": "https://github.com/x/y/releases/download/t/sd.zip", "unpack": "zip"}],
        "license": {"id": "mit", "name": "MIT", "url": "https://example.org", "requires_acceptance": False},
        "platforms": ["linux-x64", "windows-x64"], "description": {"en": "x", "de": "x"},
    }
    z = _model("tiny-z", "sdcpp/tiny-z", ["z-Q4.gguf", "te.gguf", "ae.safetensors"], {
        "components": {"llm": "te.gguf", "vae": "ae.safetensors", "llm_vision": None},
        "presets": {"entwurf": _preset("z-Q4.gguf", 6)},
        "capabilities": {"img2img": True, "edit": False, "inpaint": True, "references": False},
    })
    q = _model("tiny-qwen", "sdcpp/tiny-qwen", ["q-turbo.gguf", "vl.gguf", "mmproj.gguf", "vae.st"], {
        "components": {"llm": "vl.gguf", "vae": "vae.st", "llm_vision": "mmproj.gguf"},
        "presets": {"entwurf": _preset("q-turbo.gguf", 8, 1.0, "euler", "qwen-image-2.1-turbo")},
        "capabilities": {"img2img": True, "edit": True, "inpaint": True, "references": True},
    }, bundle="optional", acceptance=True)
    up = _model("tiny-up", "sdcpp/upscale", ["RealESRGAN_x4plus.safetensors"],
                {"upscalers": {"4": "RealESRGAN_x4plus.safetensors"}}, role="upscale", bundle="extra")
    return {"schema": 1, "updated": "2026-12-17", "hosts": ["huggingface.co", "github.com"],
            "models": [engine, z, q, up]}


@pytest.fixture
def cat() -> catalog_mod.Catalog:
    return catalog_mod.parse(catalog_data())


def install_fake(folder: Path, name: str = "sd-cli") -> Path:
    """The fake as an executable program in `folder` (POSIX: #! line; Windows: .cmd wrapper)."""
    folder.mkdir(parents=True, exist_ok=True)
    if sys.platform == "win32":
        shutil.copy(FAKE, folder / "fake_sd.py")
        cmd = folder / f"{name}.cmd"
        # exit /b keeps the fake's exit code (for example 0xC0000005 for a crash) for the caller
        cmd.write_text(f'@"{sys.executable}" "%~dp0fake_sd.py" %*\r\n@exit /b %errorlevel%\r\n', encoding="utf-8")
        return cmd
    target = folder / name
    target.write_text(f"#!{sys.executable}\n" + FAKE.read_text(encoding="utf-8"), encoding="utf-8")
    target.chmod(0o755)
    return target


def configure(binary: Path, **cfg) -> None:
    (binary.parent / "fake-sd-config.json").write_text(json.dumps(cfg), encoding="utf-8")


def fake_log(binary: Path) -> list[dict]:
    f = binary.parent / "fake-sd-log.jsonl"
    return [json.loads(line) for line in f.read_text(encoding="utf-8").splitlines()] if f.exists() else []


def install_model(settings, cat, eid: str) -> Path:
    e = cat.get(eid)
    folder = settings.models_dir / e.path
    folder.mkdir(parents=True, exist_ok=True)
    for f in e.files:
        (folder / f.path).write_bytes(b"\0" * f.size)
    return folder


def gpu_hw(vram_gb: float, ram_gb: int = 32, os_name: str = "linux", vendor: str = "nvidia",
           driver: str = "580.65") -> hardware.Hardware:
    gpus = [hardware.Gpu(name="GPU", vendor=vendor, vram_bytes=int(vram_gb * GiB), driver=driver)] if vram_gb else []
    return hardware.Hardware(os=os_name, os_version="x", arch="x64", cpu="CPU", cpu_cores=8, ram_bytes=ram_gb * GiB,
                             gpus=gpus, vulkan=True, nvidia_smi=vendor == "nvidia")


@pytest.fixture
def sd(tmp_path, settings, cat, monkeypatch):
    """An engine with the fake as STUDIO_SDCPP_BIN-like explicit program and tiny-z installed."""
    monkeypatch.delenv("STUDIO_SDCPP_BIN", raising=False)
    monkeypatch.delenv("STUDIO_SDCPP_ARGS", raising=False)
    binary = install_fake(tmp_path / "fakesd")
    configure(binary, log=True)
    install_model(settings, cat, "tiny-z")

    def make(**kw):
        kw.setdefault("catalog", cat)
        kw.setdefault("binary", binary)
        kw.setdefault("hw", gpu_hw(0, os_name="linux"))
        return SdCppEngine(settings=settings, **kw)

    eng = make()
    eng.make = make
    eng.fake = binary
    return eng


def run(coro):
    return asyncio.run(coro)


def png(path: Path, size=(256, 256), alpha_box: tuple[int, int, int, int] | None = None) -> Path:
    from PIL import Image

    im = Image.new("RGBA", size, (200, 120, 40, 255))
    if alpha_box:
        for x in range(alpha_box[0], alpha_box[2]):
            for y in range(alpha_box[1], alpha_box[3]):
                im.putpixel((x, y), (0, 0, 0, 0))
    im.save(path)
    return path


# ---- finding the program -------------------------------------------------------------------
def test_find_binary_explicit_current_and_newest(tmp_path):
    root = tmp_path / "engine"
    assert find_sd_binary(root) is None
    old = root / "sd.cpp" / "master-9-aaa"
    new = root / "sd.cpp" / "master-12-bbb"
    for folder in (old, new):
        folder.mkdir(parents=True)
        (folder / platform_support.exe("sd-cli")).write_bytes(b"x")
        (folder / platform_support.exe("sd-server")).write_bytes(b"x")
    # Newest build by number when there is no pointer
    assert find_sd_binary(root).parent == new
    # current (text file form, as on Windows without symlinks) wins
    (root / "sd.cpp" / "current").write_text("master-9-aaa\n", encoding="utf-8")
    assert find_sd_binary(root).parent == old
    assert image_sdcpp.current_build(root / "sd.cpp") == "master-9-aaa"
    # A pointer to a folder without the program does not count
    (root / "sd.cpp" / "current").write_text("missing\n", encoding="utf-8")
    assert image_sdcpp.current_build(root / "sd.cpp") is None
    assert find_sd_binary(root).parent == new
    # Explicit path (any suffix) wins; a missing one is "not found"
    explicit = tmp_path / "my-sd.cmd"
    explicit.write_text("x")
    assert find_sd_binary(root, explicit) == explicit
    assert find_sd_binary(root, tmp_path / "nope") is None
    # Never sd-server
    for folder in (old, new):
        (folder / platform_support.exe("sd-cli")).unlink()
    assert find_sd_binary(root) is None


def test_find_binary_legacy_name_and_nested(tmp_path):
    root = tmp_path / "engine"
    nested = root / "sd.cpp" / "master-3-ccc" / "build" / "bin"
    nested.mkdir(parents=True)
    (nested / platform_support.exe("sd")).write_bytes(b"x")
    assert find_sd_binary(root) == nested / platform_support.exe("sd")


def test_build_variant(tmp_path):
    assert image_sdcpp.build_variant(None) is None
    d = tmp_path / "b"
    d.mkdir()
    (d / "sd-cli").write_bytes(b"x")
    assert image_sdcpp.build_variant(d / "sd-cli") == "cpu"
    (d / "ggml-vulkan.dll").write_bytes(b"x")
    assert image_sdcpp.build_variant(d / "sd-cli") == "vulkan"
    (d / "cublas64_12.dll").write_bytes(b"x")
    assert image_sdcpp.build_variant(d / "sd-cli") == "cuda12"


# ---- progress --------------------------------------------------------------------------------
REAL_OUTPUT = (
    b"[I] Detected model family: Z-Image (z.gguf) --- generation.cpp:139\n"
    b"\r  |################                                  |  3/10 - 812.40MB/s\x1b[K"
    b"\r  |##################################################| 10/10 - 812.40MB/s\x1b[K\n"
    b"\r  |================>                                 | 1/3 -     2.15s/it - ETA 00:04\x1b[K"
    b"\r  |=================================>                | 2/3 -     2.10s/it - ETA 00:02\x1b[K"
    b"\r  |==================================================| 3/3 -     2.05s/it\x1b[K\n"
    b"[I] save result image 0 to '/w/roh.png' (success) --- main.cpp:481\n"
    b"[I] 1/1 images saved --- main.cpp:557\n"
)


def test_progress_from_real_output_format():
    p = SdCppProgress(steps=8, width=1216, height=896, started=0.0)
    splitter = LineSplitter()
    seen = []
    t = 0.0
    for chunk in (REAL_OUTPUT[i:i + 37] for i in range(0, len(REAL_OUTPUT), 37)):
        for line in splitter.feed(chunk):
            t += 1.0
            if p.update(line, t):
                seen.append((p.phase, p.step, p.steps))
    for line in splitter.flush():
        p.update(line, t + 1)
    # Loading bars ("#", MB/s) do not count as steps; "1/3" = step 2 begins
    assert seen[0] == (engine_mod.PHASE_SAMPLING, 2, 3)
    assert (engine_mod.PHASE_SAMPLING, 3, 3) in seen
    assert p.phase == engine_mod.PHASE_SAVING and p.steps == 3 and p.progress() == 0.99
    assert p.wrote == "/w/roh.png"


def test_progress_new_bar_resets_step_times():
    p = SdCppProgress(steps=8, width=512, height=512, started=0.0)
    p.update("  |=====>   | 2/4 - 1.00s/it", 1.0)  # e.g. tiles before sampling
    p.update("  |==>      | 1/8 - 2.00s/it", 5.0)
    assert p.steps == 8 and p.step == 2 and p.sampling_started == 5.0
    assert p.update("[I] decode_first_stage completed --- x.cpp:1", 6.0)
    assert p.phase == engine_mod.PHASE_SAVING
    # Tile bars while decoding change nothing
    assert not p.update("  |=====>   | 2/4 - 1.00s/it", 7.0)


def test_progress_failed_save_is_not_wrote():
    p = SdCppProgress(steps=1, width=64, height=64, started=0.0)
    p.update("[I] save result image 0 to 'x.png' (failure) --- main.cpp:481", 1.0)
    assert p.wrote is None


# ---- commands --------------------------------------------------------------------------------
def _cmd(eng, tmp_path, preset="entwurf", options=None, w=1216, h=896, seed=42):
    return eng.build_command(preset=preset, width=w, height=h, seed=seed, prompt_file=tmp_path / "p.txt",
                             negative_prompt_file=None, output=tmp_path / "roh.png", options=options)


@pytest.mark.usefixtures("pc_command")
def test_command_text(sd, tmp_path, settings):
    argv = _cmd(sd, tmp_path, seed=(1 << 33) + 5)
    folder = settings.models_dir / "sdcpp" / "tiny-z"
    assert argv == [
        str(sd.fake), "--diffusion-model", str(folder / "z-Q4.gguf"), "--llm", str(folder / "te.gguf"),
        "--vae", str(folder / "ae.safetensors"), "--prompt-file", str(tmp_path / "p.txt"),
        "-W", "1216", "-H", "896", "--seed", "5", "--steps", "6", "--cfg-scale", "1",
        "--disable-image-metadata", "-o", str(tmp_path / "roh.png"),
    ]


def test_command_img2img_inpaint_and_refs_ignored(sd, tmp_path):
    canvas, ref = tmp_path / "ausgang.png", tmp_path / "ref.png"
    argv = _cmd(sd, tmp_path, "entwurf", RunOptions(images=[canvas], strength=0.55, steps=24, kind="vorlage"))
    assert argv[argv.index("--init-img") + 1] == str(canvas) and argv[argv.index("--strength") + 1] == "0.55"
    assert argv[argv.index("--steps") + 1] == "6"  # the preset's own steps, not Draw Things' 24
    assert sd._planned_steps == 3  # sd.cpp samples about steps × strength
    argv = _cmd(sd, tmp_path, "entwurf", RunOptions(images=[canvas], strength=0.8, kind="vorlage"))
    assert "--init-img" in argv and argv[argv.index("--strength") + 1] == "0.80"
    mask = tmp_path / "m.png"
    argv = _cmd(sd, tmp_path, "entwurf", RunOptions(images=[canvas], strength=1.0, kind="retusche", mask=mask))
    assert argv[argv.index("--mask") + 1] == str(mask) and argv[argv.index("--strength") + 1] == "1.00"
    # References: tiny-z cannot use them -> ignored, metadata says so
    opts = RunOptions(images=[ref], strength=1.0, kind="text")
    argv = _cmd(sd, tmp_path, "entwurf", opts)
    assert "-r" not in argv and "--init-img" not in argv
    assert sd.metadata("entwurf", opts)["references_ignored"] is True


def test_command_edit_and_references_with_qwen(sd, tmp_path, settings, cat):
    folder = install_model(settings, cat, "tiny-qwen")
    eng = sd.make()
    state = settings.data_path("model_state")
    state.parent.mkdir(parents=True, exist_ok=True)
    state.write_text(json.dumps({"active": {"image": "tiny-qwen"}}), encoding="utf-8")
    assert eng.active_model().id == "tiny-qwen"
    canvas, ref = tmp_path / "ausgang.png", tmp_path / "ref.png"
    argv = _cmd(eng, tmp_path, "entwurf", RunOptions(images=[canvas], strength=1.0, kind="bearbeiten"))
    assert argv[argv.index("-r") + 1] == str(canvas)
    assert argv[argv.index("--llm_vision") + 1] == str(folder / "mmproj.gguf")
    assert argv[argv.index("--sigmas") + 1] == "qwen-image-2.1-turbo"
    assert argv[argv.index("--sampling-method") + 1] == "euler"
    argv = _cmd(eng, tmp_path, "entwurf", RunOptions(images=[ref], strength=1.0, kind="text"))
    assert argv.count("-r") == 1 and "--llm_vision" in argv and argv[argv.index("--cfg-scale") + 1] == "1"
    meta = eng.metadata("entwurf", RunOptions())
    assert meta["model_name"] == "Tiny Qwen Turbo" and meta["guidance_scale"] == 1.0
    assert meta["engine"] == "sdcpp" and meta["engine_label"] == "stable-diffusion.cpp"
    # Without the choice: the first installed one in catalog order
    state.write_text(json.dumps({"active": {}}), encoding="utf-8")
    assert eng.active_model().id == "tiny-z"


@pytest.mark.usefixtures("pc_command")
def test_command_upscale_x4_and_x2_via_x4(sd, tmp_path, settings, cat):
    canvas = tmp_path / "ausgang.png"
    with pytest.raises(EngineError):
        _cmd(sd, tmp_path, options=RunOptions(images=[canvas], strength=0.0, upscaler="x", upscale_factor=4))
    folder = install_model(settings, cat, "tiny-up")
    argv = _cmd(sd, tmp_path, options=RunOptions(images=[canvas], strength=0.0, upscaler="x", upscale_factor=4,
                                                 kind="hochskalieren"))
    assert argv == [str(sd.fake), "-M", "upscale", "--upscale-model", str(folder / "RealESRGAN_x4plus.safetensors"),
                    "-i", str(canvas), "--disable-image-metadata", "-o", str(tmp_path / "roh.png")]
    plan = sd.plan("entwurf", 600, 400, RunOptions(images=[canvas], upscaler="x", upscale_factor=2))
    assert plan.upscale_native == 4 and plan.downscale_to == (1200, 800)
    assert sd.upscaler_problem(2) is None and sd.upscaler_problem(4) is None
    assert sd.upscaler_problem(3) is not None


@pytest.mark.parametrize("vram,flags", [
    (6, ["--vae-tiling"]),
    (8, []),
    (0.001, ["--offload-to-cpu", "--vae-tiling"]),
])
def test_memory_flags_by_vram(sd, tmp_path, vram, flags):
    (sd.fake.parent / "ggml-vulkan.dll").write_bytes(b"x")  # a GPU build
    eng = sd.make(hw=gpu_hw(vram))
    eng.check()
    argv = _cmd(eng, tmp_path)
    assert [a for a in argv if a in ("--offload-to-cpu", "--vae-tiling")] == flags


def test_built_in_graphics_take_as_long_as_the_processor(sd, tmp_path, settings, cat):
    """The Vulkan build runs on them, but the guide times and the time limit are the ones of the processor."""
    entry = cat.get("tiny-z")
    (sd.fake.parent / "ggml-vulkan.dll").write_bytes(b"x")
    built_in, card = sd.make(hw=gpu_hw(1, vendor="intel")), sd.make(hw=gpu_hw(6))
    assert built_in.variant() == card.variant() == "vulkan"
    assert (built_in.shot_seconds(entry), card.shot_seconds(entry)) == (300, 11)
    assert (built_in.shot_seconds(entry, 4), card.shot_seconds(entry, 4)) == (90, 15)
    assert built_in.timeout_seconds == image_sdcpp.CPU_TIMEOUT_SECONDS and card.timeout_seconds == image_sdcpp.DEFAULT_TIMEOUT_SECONDS
    # The card could not be read: the installed build says that there is one
    unread = gpu_hw(0, os_name="windows")
    unread.unknown.append("gpu")
    eng = sd.make(hw=unread)
    assert eng.shot_seconds(entry) == 11 and eng.timeout_seconds == image_sdcpp.DEFAULT_TIMEOUT_SECONDS
    (sd.fake.parent / ".variant").write_text("cpu\n")
    assert sd.make(hw=unread).shot_seconds(entry) == 300
    (sd.fake.parent / ".variant").unlink()
    # As before: the parts wait in RAM and the picture is decoded in tiles
    assert _cmd(built_in, tmp_path)[-2:] == ["--offload-to-cpu", "--vae-tiling"]


@pytest.mark.parametrize("hw,seconds", [(gpu_hw(0), 300), (gpu_hw(1, os_name="windows", vendor="amd"), 300),
                                        (gpu_hw(12), 11), (gpu_hw(12, os_name="windows"), 11)])
def test_guide_time_before_an_engine_is_installed(settings, cat, monkeypatch, hw, seconds):
    monkeypatch.delenv("STUDIO_SDCPP_BIN", raising=False)
    monkeypatch.setitem(timing.START_SECONDS, "sdcpp", {})
    monkeypatch.setattr(hardware, "_cache", None)
    eng = SdCppEngine(settings=settings, catalog=cat)
    assert eng.variant() is None and timing.START_SECONDS["sdcpp"]["entwurf"] == 11  # the hardware is not known yet
    monkeypatch.setattr(hardware, "_cache", hw)
    eng.check()
    assert eng.variant() is None and timing.START_SECONDS["sdcpp"]["entwurf"] == seconds


def test_memory_flags_large_model_offloads(sd, tmp_path, settings, cat, monkeypatch):
    (sd.fake.parent / "ggml-cuda.dll").write_bytes(b"x")
    eng = sd.make(hw=gpu_hw(12))
    monkeypatch.setattr(eng, "_files_bytes", lambda e, p: 15 * GiB)
    assert "--offload-to-cpu" in _cmd(eng, tmp_path) and "--vae-tiling" not in _cmd(eng, tmp_path)


def test_cpu_build_gets_no_memory_flags_and_long_timeout(sd, tmp_path):
    assert sd.variant() == "cpu"
    assert not {"--offload-to-cpu", "--vae-tiling"} & set(_cmd(sd, tmp_path))
    assert sd.timeout_seconds == image_sdcpp.CPU_TIMEOUT_SECONDS
    assert sd.make(timeout_seconds=3).timeout_seconds == 3


def test_extra_args_and_offline_guard(sd, tmp_path, monkeypatch):
    monkeypatch.setenv("STUDIO_SDCPP_ARGS", "--attn-type flash")
    assert _cmd(sd, tmp_path)[-2:] == ["--attn-type", "flash"]
    bad = [
        ["--autodl", "on"], ["--allow-download-host", "huggingface.co"], ["--download-threads", "4"],
        ["--rpc-servers", "1.2.3.4:50052"], ["-M", "dgl"], ["--mode=dgl"], ["--preview-path", "/tmp/x.png"],
        ["--script", "x.dgl"],
    ]
    for extra in bad:
        assert sd.offline_problem(["sd-cli", "-o", "x.png", *extra]) is not None, extra
    assert sd.offline_problem(["sd-server", "--port", "1"]) is not None
    assert sd.offline_problem(_cmd(sd, tmp_path)) is None
    # STUDIO_SDCPP_ARGS cannot smuggle a network option in: the run is refused before the start
    monkeypatch.setenv("STUDIO_SDCPP_ARGS", "--rpc-servers 10.0.0.1:50052")
    with pytest.raises(EngineError, match="rpc-servers"):
        run(sd.generate(preset="entwurf", prompt="x", negative_prompt="", width=256, height=256, seed=1))
    assert fake_log(sd.fake) == []


def test_environment_is_filtered(sd, monkeypatch):
    for key in ("HF_TOKEN", "HTTPS_PROXY", "https_proxy", "SSL_CERT_FILE", "SD_FFMPEG_PATH", "DRAWTHINGS_API_KEY"):
        monkeypatch.setenv(key, "secret")
    monkeypatch.setenv("CUDA_VISIBLE_DEVICES", "0")
    env = sd.environment()
    assert not {"HF_TOKEN", "HTTPS_PROXY", "https_proxy", "SSL_CERT_FILE", "SD_FFMPEG_PATH",
                "DRAWTHINGS_API_KEY"} & set(env)
    assert env["CUDA_VISIBLE_DEVICES"] == "0" and env["HF_HUB_OFFLINE"] == "1"
    with platform_support.simulate_os("linux"):
        env = sd.environment()
        assert env["LD_LIBRARY_PATH"].split(os.pathsep)[0] == str(sd.fake.parent)
        assert env["PATH"] == image_sdcpp.POSIX_PATH
    monkeypatch.setenv("PATH", "C:\\Windows\\System32")
    with platform_support.simulate_os("windows"):
        env = sd.environment()
        assert env["PATH"].split(os.pathsep)[0] == str(sd.fake.parent)
        assert "LD_LIBRARY_PATH" not in env


# ---- check, capabilities, job kinds ----------------------------------------------------------------
def test_check_states(sd, tmp_path, settings, cat, monkeypatch):
    st = sd.check()
    assert st.ready and isinstance(st, SdCppStatus) and st.blocking("entwurf") is None
    # No program
    missing = sd.make(binary=tmp_path / "nope" / "sd-cli")
    st = missing.check()
    assert not st.ready and "STUDIO_SDCPP_BIN" in st.blocking("entwurf")
    assert missing.capabilities()["reason"] == "engine_missing"
    # No model: blocks images, not upscaling
    shutil.rmtree(settings.models_dir / "sdcpp" / "tiny-z")
    st = sd.check()
    assert not st.ready and st.blocking("entwurf") and sd.capabilities()["reason"] == "model_missing"
    sd._run_kind = "hochskalieren"
    assert sd.check().blocking("entwurf") is None
    sd._run_kind = None
    # Installed later: picked up without a restart (program too)
    install_model(settings, cat, "tiny-z")
    assert sd.check().ready
    monkeypatch.setattr(platform_support, "OS", "other")
    assert sd.make(binary=None).check().blocking("entwurf") == image_sdcpp.msg("sdcpp.engine_missing")


def test_version_of_an_explicit_program(sd):
    assert sd.version == "custom"
    assert sd.make(binary=sd.fake.parent / "missing").version is None


@pytest.mark.skipif(sys.platform == "win32", reason="discovery needs a real sd-cli.exe (the fake is a .cmd); "
                    "the sdcpp-windows CI job installs the real build and finds it")
def test_check_finds_installed_build_without_restart(tmp_path, settings, cat, monkeypatch):
    monkeypatch.delenv("STUDIO_SDCPP_BIN", raising=False)
    install_model(settings, cat, "tiny-z")
    eng = SdCppEngine(settings=settings, catalog=cat, hw=gpu_hw(0))
    assert not eng.check().ready and eng.version is None
    build = settings.engine_root / "sd.cpp" / "master-1-abc"
    install_fake(build)
    st = eng.check()
    assert st.ready and eng.version == "master-1-abc" and eng.binary.parent == build


def test_capabilities_and_art_problem(sd, settings, cat, monkeypatch):
    caps = sd.capabilities()
    assert caps["available"] and caps["model"] == "tiny-z" and caps["reason"] is None
    assert caps["img2img"] and caps["inpaint"] and not caps["edit"] and not caps["references"]
    assert caps["upscale"] == {"2": False, "4": False}
    assert sd.art_problem("bearbeiten") and "Tiny Z" in sd.art_problem("bearbeiten")
    assert sd.art_problem("text", references=2) is None
    assert sd.art_problem("retusche") is None and sd.art_problem("vorlage") is None
    install_model(settings, cat, "tiny-up")
    assert sd.capabilities()["upscale"] == {"2": True, "4": True}
    # Platform: supported only where an official build exists (an explicit program counts too)
    monkeypatch.setattr(image_sdcpp, "local_platform", lambda: "macos-arm64")
    assert sd.capabilities()["supported"] is True
    no_explicit = sd.make(binary=None)
    assert no_explicit.capabilities()["supported"] is False and no_explicit.capabilities()["reason"] == "platform"


def test_memory_needed(sd, monkeypatch):
    weights = sd._files_bytes(sd.active_model(), "entwurf")
    assert sd.memory_needed("entwurf") == int(weights * 1.1) + image_sdcpp.RUN_OVERHEAD_BYTES
    (sd.fake.parent / "ggml-vulkan.so").write_bytes(b"x")
    big = sd.make(hw=gpu_hw(16))
    big.check()
    monkeypatch.setattr(big, "_files_bytes", lambda e, p: 10 * GiB)
    assert big.memory_needed("entwurf") == image_sdcpp.GPU_RUN_RAM_BYTES
    small = sd.make(hw=gpu_hw(4))
    monkeypatch.setattr(small, "_files_bytes", lambda e, p: 10 * GiB)
    assert small.memory_needed("entwurf") == int(10 * GiB * 1.1) + image_sdcpp.RUN_OVERHEAD_BYTES


def test_drawthings_defaults_unchanged(tmp_path):
    dt = engine_mod.DrawThingsEngine(binary=tmp_path / "dt", models_dir=tmp_path / "m", work_dir=tmp_path / "w",
                                     model_sizes={}, cli_temp_dir=None, side_effect_dir=tmp_path / "s")
    assert dt.art_problem("bearbeiten", 3) is None and dt.memory_needed("entwurf") is None
    assert dt.offline_problem(["x", "--local", "--offline", "--no-download-missing"]) is None
    assert dt.offline_problem(["x", "--remote"]) is not None
    caps = dt.capabilities()
    assert caps["edit"] and caps["inpaint"] and caps["references"] and caps["reason"] is None
    assert caps["upscale"] == {"2": False, "4": False}
    caps = dt.capabilities(dt.check())
    assert caps["reason"] == "engine_missing" and caps["available"] is False


# ---- runs with the fake ------------------------------------------------------------------------------
def _generate(eng, **kw):
    kw.setdefault("preset", "entwurf")
    kw.setdefault("prompt", "eine Katze auf dem Dach")
    kw.setdefault("negative_prompt", "")
    kw.setdefault("width", 256)
    kw.setdefault("height", 192)
    kw.setdefault("seed", 7)
    return run(eng.generate(**kw))


def test_generate_text_with_fake(sd):
    from PIL import Image

    configure(sd.fake, log=True, step_delay=0.05)  # separate output chunks per step
    seen = []
    result = _generate(sd, on_progress=lambda p: seen.append((p.phase, p.step, p.steps)))
    with Image.open(result.path) as im:
        assert im.size == (256, 192) and im.mode == "RGB"
    assert result.engine == "sdcpp" and result.seconds > 0
    assert any(phase == engine_mod.PHASE_SAMPLING for phase, _, _ in seen)
    assert seen[-1][0] == engine_mod.PHASE_SAVING and seen[-1][2] == 6
    call = fake_log(sd.fake)[-1]
    assert call["prompt_len"] == len("eine Katze auf dem Dach")
    assert "eine Katze" not in " ".join(call["argv"])
    assert "HF_TOKEN" not in call["env_keys"]
    sd.discard(result)
    assert not result.workdir.exists()
    assert not sd.pid_file.exists()


def test_generate_retouch_derives_mask_from_alpha(sd, tmp_path):
    from PIL import Image

    canvas = png(tmp_path / "ausgang.png", (256, 192), alpha_box=(10, 10, 60, 40))
    result = _generate(sd, options=RunOptions(images=[canvas], strength=1.0, kind="retusche"))
    argv = fake_log(sd.fake)[-1]["argv"]
    mask = Path(argv[argv.index("--mask") + 1])
    init = Path(argv[argv.index("--init-img") + 1])
    with Image.open(mask) as m, Image.open(init) as i:
        assert m.mode == "L" and m.getpixel((20, 20)) == 255 and m.getpixel((100, 100)) == 0
        assert i.mode == "RGB"
    assert result.path.is_file()


def test_generate_retouch_uses_given_mask(sd, tmp_path):
    from PIL import Image

    canvas = png(tmp_path / "ausgang.png", (256, 192))
    mask = tmp_path / "maske.png"
    Image.new("L", (128, 96), 0).save(mask)  # other size: scaled to the canvas
    _generate(sd, options=RunOptions(images=[canvas], strength=1.0, kind="retusche", mask=mask))
    argv = fake_log(sd.fake)[-1]["argv"]
    with Image.open(argv[argv.index("--mask") + 1]) as m:
        assert m.size == (256, 192)


def test_generate_upscale_2x_via_x4(sd, tmp_path, settings, cat):
    from PIL import Image

    install_model(settings, cat, "tiny-up")
    canvas = png(tmp_path / "ausgang.png", (128, 64))
    result = _generate(sd, width=128, height=64,
                       options=RunOptions(images=[canvas], strength=0.0, steps=0, upscaler="x", upscale_factor=2,
                                          kind="hochskalieren"))
    with Image.open(result.path) as im:
        assert im.size == (256, 128)
    assert fake_log(sd.fake)[-1]["mode"] == "upscale"


def test_generate_upscales_a_free_size(sd, tmp_path, settings, cat):
    from PIL import Image

    install_model(settings, cat, "tiny-up")
    canvas = png(tmp_path / "ausgang.png", (100, 70))
    result = _generate(sd, width=100, height=70,
                       options=RunOptions(images=[canvas], strength=0.0, steps=0, upscaler="x", upscale_factor=2,
                                          kind="hochskalieren"))
    with Image.open(result.path) as im:
        assert im.size == (200, 140)


def test_upscale_runs_without_image_model(sd, tmp_path, settings, cat):
    install_model(settings, cat, "tiny-up")
    shutil.rmtree(settings.models_dir / "sdcpp" / "tiny-z")
    canvas = png(tmp_path / "ausgang.png", (64, 64))
    result = _generate(sd, width=64, height=64, options=RunOptions(images=[canvas], strength=0.0, upscaler="x",
                                                                   upscale_factor=4, kind="hochskalieren"))
    assert result.path.is_file()
    with pytest.raises(EngineUnavailable):
        _generate(sd)


@pytest.mark.parametrize("cfg,match", [
    ({"fail_code": 1, "fail_text": "generate failed: model mismatch"}, "model mismatch"),
    ({"fail_code": 1, "fail_text": "ggml_vulkan: No devices found"}, "Grafiktreiber|graphics driver"),
    ({"fail_code": 1, "fail_text": "CUDA error: out of memory"}, "Grafikspeicher|graphics memory"),
    ({"blank": True}, "nur eine Farbe|only one color"),
    ({"no_output": True}, "kein Bild|did not write"),
])
def test_generate_failures(sd, cfg, match):
    configure(sd.fake, **cfg)
    with pytest.raises(EngineError, match=match):
        _generate(sd)
    assert not list(sd.work_dir.glob("lauf-*"))


def test_generate_crash(sd):
    configure(sd.fake, crash_after_step=1)
    with pytest.raises(EngineError) as info:
        _generate(sd)
    # A name of a signal on macOS and Linux, a code on Windows
    assert re.search("abgestürzt|crashed|unerwartet aufgehört", str(info.value))


def test_cancel_stops_the_process(sd):
    configure(sd.fake, hold_at_step=1, log=True)

    async def scenario():
        cancel = asyncio.Event()
        task = asyncio.create_task(sd.generate(preset="entwurf", prompt="x", negative_prompt="", width=128,
                                               height=128, seed=1, cancel=cancel))
        holding = sd.fake.parent / "fake-sd.holding"
        for _ in range(500):
            if holding.exists():
                break
            await asyncio.sleep(0.02)
        assert holding.exists()
        pid = json.loads(sd.pid_file.read_text())["pid"]
        cancel.set()
        with pytest.raises(EngineCancelled):
            await task
        return pid

    pid = run(scenario())
    deadline = time.monotonic() + 5
    while platform_support.pid_alive(pid) and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not platform_support.pid_alive(pid)
    assert not sd.pid_file.exists()


@POSIX
def test_cancel_escalates_when_term_is_ignored(sd, monkeypatch):
    monkeypatch.setattr(engine_mod, "TERMINATE_GRACE_SECONDS", 0.3)
    configure(sd.fake, hold_at_step=1, ignore_term=True)

    async def scenario():
        cancel = asyncio.Event()
        task = asyncio.create_task(sd.generate(preset="entwurf", prompt="x", negative_prompt="", width=64,
                                               height=64, seed=1, cancel=cancel))
        for _ in range(500):
            if (sd.fake.parent / "fake-sd.holding").exists():
                break
            await asyncio.sleep(0.02)
        cancel.set()
        with pytest.raises(EngineCancelled):
            await task

    run(scenario())


def test_kill_orphan_after_hard_stop(sd):
    """A run left behind by a server that died: the next start stops it (PID file)."""
    import subprocess

    configure(sd.fake, hold_at_step=0)
    (sd.work_dir).mkdir(parents=True, exist_ok=True)
    prompt = sd.work_dir / "p.txt"
    prompt.write_text("x", encoding="utf-8")
    argv = sd.build_command(preset="entwurf", width=64, height=64, seed=1, prompt_file=prompt,
                            negative_prompt_file=None, output=sd.work_dir / "o.png")
    proc = subprocess.Popen(argv, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                            **platform_support.popen_group_kwargs())
    try:
        holding = sd.fake.parent / "fake-sd.holding"
        deadline = time.monotonic() + 10
        while not holding.exists() and time.monotonic() < deadline:
            time.sleep(0.02)
        sd._record_pid(proc.pid)
        assert sd.pid_file.exists()
        # The real orphan's parent (init) reaps it; here a thread does, so no zombie stays
        import threading

        threading.Thread(target=proc.wait, daemon=True).start()
        assert sd.make().kill_orphan(grace_seconds=1.0) is True
        assert proc.wait(5) is not None
    finally:
        if proc.poll() is None:
            proc.kill()
    assert not sd.pid_file.exists()


def test_kill_orphan_ignores_a_foreign_process(sd):
    sd.work_dir.mkdir(parents=True, exist_ok=True)
    sd.pid_file.write_text(json.dumps({"pid": os.getpid(), "lstart": "Thu Jan  1 00:00:00 1970",
                                       "binary": "sd-cli", "comm": "sd-cli"}), encoding="utf-8")
    assert sd.kill_orphan() is False
    assert not sd.pid_file.exists()


# ---- error texts ------------------------------------------------------------------------------------
def test_error_messages():
    eng = SdCppEngine.__new__(SdCppEngine)
    assert "Diese Linux-Version ist zu alt" in eng.error_message(1, ["sd-cli: /lib/x86_64-linux-gnu/libc.so.6: version `GLIBC_2.38' not found"])
    assert "libvulkan.so.1" in eng.error_message(
        127, ["sd-cli: error while loading shared libraries: libvulkan.so.1: cannot open shared object file"])
    assert "0xc0000135" in eng.error_message(0xC0000135, [])
    assert "0xc0000005" in eng.error_message(0xC0000005, [])
    if os.name == "posix":  # Windows has no SIGKILL in signal.Signals
        assert "SIGKILL" in eng.error_message(-9, [])
    assert "load model" in eng.error_message(1, ["[I] x --- a.cpp:1", "[E] failed to load model --- b.cpp:2"])


# ---- engine choice -----------------------------------------------------------------------------------
def test_default_engine_per_platform(monkeypatch, settings):
    monkeypatch.delenv("STUDIO_IMAGE_ENGINE", raising=False)
    monkeypatch.setattr(platform_support, "apple_silicon", lambda: True)
    assert image_engines.default_image_engine_id(settings) == "drawthings"
    monkeypatch.setattr(platform_support, "apple_silicon", lambda: False)
    assert image_engines.default_image_engine_id(settings) == "sdcpp"
    monkeypatch.setenv("STUDIO_IMAGE_ENGINE", "drawthings")
    assert image_engines.default_image_engine_id(settings) == "drawthings"
    monkeypatch.setenv("STUDIO_IMAGE_ENGINE", "auto")
    assert image_engines.default_image_engine_id(settings) == "sdcpp"
    monkeypatch.setenv("STUDIO_IMAGE_ENGINE", "bogus")
    assert image_engines.default_image_engine_id(settings) == "sdcpp"
    monkeypatch.setenv("STUDIO_IMAGE_ENGINE", "sdcpp")
    monkeypatch.setattr(platform_support, "apple_silicon", lambda: True)
    eng = image_engines.create_image_engine(settings)
    assert isinstance(eng, SdCppEngine) and isinstance(eng, image_engines.ImageEngineProtocol)
    with pytest.raises(ValueError):
        image_engines.create_image_engine(settings, "nope")


@pytest.mark.skipif(not platform_support.apple_silicon(), reason="the Mac default")
def test_mac_default_is_still_draw_things(monkeypatch, settings):
    monkeypatch.delenv("STUDIO_IMAGE_ENGINE", raising=False)
    eng = image_engines.create_image_engine(settings)
    assert isinstance(eng, engine_mod.DrawThingsEngine)


# ---- timing --------------------------------------------------------------------------------------------
def test_timing_keeps_sdcpp_measurements(tmp_path, sd):
    assert {"entwurf", "entwurf-bild", "hochskalieren-x2", "hochskalieren-x4"} <= set(timing.START_SECONDS["sdcpp"])
    path = tmp_path / "timing.json"
    t = timing.Timing(path)
    t.record("entwurf", 1216, 896, 33.0, engine="sdcpp")
    again = timing.Timing(path)
    assert again.estimate("entwurf", 1216, 896, engine="sdcpp") == {"seconds": 33, "count": 1, "source": "gemessen"}
    # Guide values come from the installed model and build (CPU build: the cpu column)
    assert timing.START_SECONDS["sdcpp"]["entwurf"] == 300.0
    assert again.estimate("entwurf-bild", 1216, 896, engine="sdcpp")["source"] == "Richtwert"
    timing.register_guides("sdcpp", {"entwurf": 20, "bad": -1, "x": True})
    assert timing.START_SECONDS["sdcpp"]["entwurf"] == 20.0 and "bad" not in timing.START_SECONDS["sdcpp"]


def test_each_model_has_its_own_times(make_app, sd, settings, cat, tmp_path):
    from fastapi.testclient import TestClient

    from conftest import wait_for

    install_model(settings, cat, "tiny-qwen")
    # 4.0.1 did not note the model: what it measured counts for the one that is chosen at the start
    settings.timing_file.parent.mkdir(parents=True, exist_ok=True)
    settings.timing_file.write_text(json.dumps({"sdcpp:entwurf@1.09": {"seconds": 33.0, "count": 1, "runs": [33.0], "last": 33.0}}))
    with TestClient(make_app(engine=sd), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        studio = c.app.state.studio
        studio.models.cat = cat
        studio.models.detect = lambda: gpu_hw(12)  # the test models are made for an x64 PC
        c.patch("/api/warteschlange", json={"pausiert": True})
        jid = c.post("/api/jobs", json={"prompt": "ein Leuchtturm"}).json()["id"]
        waits = lambda: c.get(f"/api/jobs/{jid}").json()["expected_seconds"]  # noqa: E731
        assert waits() == 33
        choose = lambda mid: c.post("/api/models/active", json={"role": "image", "id": mid})  # noqa: E731
        assert choose("tiny-qwen").status_code == 200
        guide = timing.START_SECONDS["sdcpp"]["entwurf"]
        assert waits() == guide != 33 and c.get("/api/status").json()["estimates"]["entwurf"] == guide
        studio.timing.record("entwurf", 1216, 896, 70.0, engine="sdcpp")
        # A picture that was begun before the model was changed counts for the model that made it
        studio.timing.record("entwurf", 1216, 896, 43.0, engine="sdcpp", model="tiny-z")
        assert studio.timing.expected("entwurf", 1216, 896, engine="sdcpp") == 70
        choose("tiny-z")
        wait_for(lambda: waits() == 36)  # 0.3 x 43 + 0.7 x 33
        assert set(json.loads(settings.timing_file.read_text())) == {"sdcpp:entwurf-tiny-z@1.09", "sdcpp:entwurf-tiny-qwen@1.09"}


# ---- through the API (job queue, workbench, metadata) ------------------------------------------------
@pytest.mark.parametrize("vram_gb,seconds", [(0.5, 540), (12, 30)])
def test_status_tells_the_time_of_this_computer(make_app, settings, monkeypatch, vram_gb, seconds):
    """Without an engine and before anyone asked for the hardware: Studio looks at the graphics by itself."""
    from fastapi.testclient import TestClient

    from conftest import wait_for

    monkeypatch.delenv("STUDIO_SDCPP_BIN", raising=False)
    monkeypatch.setitem(timing.START_SECONDS, "sdcpp", {})
    monkeypatch.setattr(hardware, "_cache", None)
    slow = gpu_hw(0, os_name="windows")  # the first look fails: PowerShell does not answer in time
    slow.unknown.append("gpu")
    looks = [slow, gpu_hw(vram_gb, os_name="windows", vendor="amd")]
    monkeypatch.setattr(hardware, "probe", lambda: looks.pop(0))
    app = make_app(engine=SdCppEngine(settings=settings))
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        wait_for(lambda: not looks and c.get("/api/status").json()["estimates"]["entwurf"] == seconds)
        assert not c.get("/api/status").json()["engine"]["ready"]


def test_image_job_through_the_api(make_app, sd, settings, log):
    from fastapi.testclient import TestClient

    from conftest import wait_for

    app = make_app(engine=sd)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        studio = c.app.state.studio
        status = c.get("/api/status").json()
        assert status["engine"]["id"] == "sdcpp" and status["engine"]["label"] == "stable-diffusion.cpp"
        r = c.post("/api/jobs", json={"prompt": "ein Leuchtturm", "preset": "entwurf"})
        assert r.status_code == 201, r.text
        jid = r.json()["id"]

        def finished():
            job = studio.jobs.jobs.get(jid)
            return job if job and job["state"] in ("fertig", "fehler") else None

        job = wait_for(finished, timeout=20)
        assert job["state"] == "fertig", job
        assert job["steps"] == 6  # the model's own steps, not Draw Things' 8
        meta = studio.images.get(job["image_id"])
        assert meta["engine"] == "sdcpp" and meta["model_name"] == "Tiny Z" and meta["width"] == 1216
        assert meta["engine_label"] == "stable-diffusion.cpp" and meta["variant"] == "cpu"
        argv = fake_log(sd.fake)[-1]["argv"]
        assert argv[argv.index("-W") + 1] == "1216" and argv[argv.index("-H") + 1] == "896"
        # Editing needs a model that can edit: refused when the job is created (409)
        r = c.post(f"/api/images/{job['image_id']}/aendern", json={"anweisung": "rotes Dach"})
        assert r.status_code == 409 and "Tiny Z" in r.json()["detail"]
        # No heat model for sd.cpp: the throttle factor is not learned from these runs
        assert studio.jobs._thermal_factor() is None
        assert not (settings.jobs_file.parent / "waerme.json").exists()


def test_a_change_goes_to_the_installed_model_that_can_do_it(make_app, sd, settings, cat):
    """The standard model only fills marked areas; another one, already installed, follows an instruction."""
    from fastapi.testclient import TestClient

    from conftest import wait_for
    from studio_server.jobs import timing_kind

    folder = install_model(settings, cat, "tiny-qwen")
    app = make_app(engine=sd)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        studio = c.app.state.studio

        def done(answer) -> dict:
            assert answer.status_code == 201, answer.text
            jid = answer.json()["id"]
            job = wait_for(lambda: (j := studio.jobs.jobs[jid])["state"] in ("fertig", "fehler") and j, timeout=20)
            assert job["state"] == "fertig", job
            return job

        first = done(c.post("/api/jobs", json={"prompt": "ein Leuchtturm", "preset": "entwurf"}))
        assert studio.images.get(first["image_id"])["model_id"] == "tiny-z"
        images = c.get("/api/status").json()["features"]["images"]
        assert images["model"] == "tiny-z" and images["edit"] and images["inpaint"] and images["references"]
        assert images["changes"]["referenz"]["name"] == "Tiny Qwen"
        assert images["changes"]["bearbeiten"]["name"] == "Tiny Qwen" and "retusche" not in images["changes"]
        path = f"/api/images/{first['image_id']}/aendern"
        whole = done(c.post(path, json={"anweisung": "rotes Dach"}))
        argv = fake_log(sd.fake)[-1]["argv"]
        assert argv[argv.index("--diffusion-model") + 1] == str(folder / "q-turbo.gguf") and "-r" in argv
        assert whole["steps"] == 8 and studio.images.get(whole["image_id"])["model_id"] == "tiny-qwen"
        # Measured on its own: the standard model takes differently long
        assert timing_kind(whole) == "entwurf-bild-tiny-qwen"
        # A marked area stays with the standard model, and so does the next picture
        area = done(c.post(path, json={"anweisung": "rotes Dach", "mask_id": "outpaint"}))
        assert timing_kind(area) == "entwurf-bild" and studio.images.get(area["image_id"])["model_id"] == "tiny-z"
        assert studio.images.get(done(c.post("/api/jobs", json={"prompt": "ein Haus"}))["image_id"])["model_id"] == "tiny-z"
        # The photo of a figure needs the other model too; its description alone does not
        photo = c.post("/api/vorlagen?name=oma.png&zweck=foto", content=png(settings.home / "oma.png", (640, 640)).read_bytes(),
                       headers={"content-type": "application/octet-stream"}).json()
        c.post("/api/figuren", json={"name": "Oma", "beschreibung": "an old woman", "vorlage_id": photo["id"]})
        c.post("/api/figuren", json={"name": "Opa", "beschreibung": "an old man"})
        cake = done(c.post("/api/jobs", json={"prompt": "@Oma backt einen Kuchen"}))
        meta = studio.images.get(cake["image_id"])
        assert "-r" in fake_log(sd.fake)[-1]["argv"] and meta["model_id"] == "tiny-qwen" and "references_ignored" not in meta
        assert cake["steps"] == 8 and timing_kind(cake) == "entwurf-bild-tiny-qwen"
        assert studio.images.get(done(c.post("/api/jobs", json={"prompt": "@Opa angelt"}))["image_id"])["model_id"] == "tiny-z"


def test_a_change_counts_the_model_that_does_it(sd, settings, cat):
    assert sd.change_model("bearbeiten") is None and sd.art_problem("bearbeiten")
    before = sd.memory_needed("entwurf", kind="bearbeiten")
    install_model(settings, cat, "tiny-qwen")
    assert sd.change_model("bearbeiten") == {"id": "tiny-qwen", "name": "Tiny Qwen"}
    assert sd.art_problem("bearbeiten") is None and sd.active_model().id == "tiny-z"
    assert sd.memory_needed("entwurf", kind="bearbeiten") > before
    assert sd.describe("entwurf")["steps"] == 6 and sd.describe("entwurf", "bearbeiten")["steps"] == 8
    # A photo to go by, alone and beside an own photo to start from
    for kind in ("text", "vorlage"):
        assert sd.change_model(kind) is None and sd.change_model(kind, 1)["id"] == "tiny-qwen"
        assert sd.memory_needed("entwurf", kind=kind, references=1) > sd.memory_needed("entwurf", kind=kind)
    sd.check()
    from studio_server.timing import START_SECONDS, change_kind
    assert START_SECONDS["sdcpp"][change_kind("tiny-qwen")] == round(sd.shot_seconds(cat.get("tiny-qwen")) * 1.2, 1)


def _rmtree_retry(path: Path, seconds: float = 10.0) -> None:
    """rmtree that waits for Windows to release a file (Defender scans freshly written files)."""
    import time

    deadline = time.monotonic() + seconds
    while True:
        try:
            shutil.rmtree(path)
            return
        except PermissionError:
            if time.monotonic() > deadline:
                raise
            time.sleep(0.25)


def test_upscale_job_finishes_without_image_model_through_the_queue(make_app, sd, settings, cat):
    """The queue asks blocking() with the job kind: an upscale needs no image model."""
    from fastapi.testclient import TestClient

    from conftest import wait_for

    install_model(settings, cat, "tiny-up")
    app = make_app(engine=sd)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        studio = c.app.state.studio
        r = c.post("/api/jobs", json={"prompt": "ein Leuchtturm", "preset": "entwurf"})
        assert r.status_code == 201, r.text
        jid = r.json()["id"]

        def finished(job_id):
            job = studio.jobs.jobs.get(job_id)
            return job if job and job["state"] in ("fertig", "fehler") else None

        job = wait_for(lambda: finished(jid), timeout=20)
        assert job["state"] == "fertig", job
        _rmtree_retry(settings.models_dir / "sdcpp" / "tiny-z")
        assert sd.check().blocking("entwurf") is not None  # images: blocked
        r = c.post(f"/api/images/{job['image_id']}/hochskalieren", json={"faktor": 4})
        assert r.status_code in (200, 201), r.text
        up = wait_for(lambda: finished(r.json()["id"]), timeout=20)
        assert up["state"] == "fertig", up


def test_memory_needed_per_job_kind(sd, settings, cat, monkeypatch):
    """An upscale counts only the upscaler; the first job may probe the hardware (in a thread)."""
    assert sd.memory_needed("entwurf", kind="hochskalieren") is None  # no upscaler installed
    install_model(settings, cat, "tiny-up")
    up = sum(f.size for f in cat.get("tiny-up").files)
    assert sd.memory_needed("entwurf", kind="hochskalieren") == up + image_sdcpp.RUN_OVERHEAD_BYTES
    weights = sd._files_bytes(sd.active_model(), "entwurf")
    assert sd.memory_needed("entwurf", kind="text") == int(weights * 1.1) + image_sdcpp.RUN_OVERHEAD_BYTES
    # probe=True runs the first detection; probe=False never does
    (sd.fake.parent / "ggml-vulkan.so").write_bytes(b"x")
    gpu = sd.make(hw=None)
    calls = []
    monkeypatch.setattr(image_sdcpp.hardware, "_cache", None, raising=False)
    monkeypatch.setattr(image_sdcpp.hardware, "detect", lambda: calls.append(1) or gpu_hw(16))
    monkeypatch.setattr(gpu, "_files_bytes", lambda e, p: 10 * GiB)
    assert gpu.memory_needed("entwurf") == int(10 * GiB * 1.1) + image_sdcpp.RUN_OVERHEAD_BYTES and not calls
    assert gpu.memory_needed("entwurf", probe=True) == image_sdcpp.GPU_RUN_RAM_BYTES and calls


def test_a_kind_the_active_model_cannot_do_fails_at_run_time(sd, tmp_path):
    """The active model may change after the job was accepted: no unrelated image, an error."""
    canvas = png(tmp_path / "quelle.png", (256, 192))
    with pytest.raises(EngineError, match="Tiny Z"):
        _generate(sd, options=RunOptions(images=[canvas], kind="bearbeiten"))
    assert not fake_log(sd.fake) or all("-r" not in e["argv"] for e in fake_log(sd.fake))


def test_windows_environment_keeps_mixed_case_names(sd, monkeypatch):
    """Windows names are case-insensitive: SYSTEMDRIVE must pass even though the list says SystemDrive."""
    monkeypatch.setenv("SYSTEMDRIVE", "C:")
    monkeypatch.setenv("HF_TOKEN", "secret")
    with platform_support.simulate_os("windows"):
        env = sd.environment()
    assert env.get("SYSTEMDRIVE") == "C:" and "HF_TOKEN" not in env


def test_explicit_sampling_settings_do_not_change_catalog(sd, tmp_path):
    opts = RunOptions(steps=12, tuning={"steps": 12, "guidance": 2.5})
    argv = _cmd(sd, tmp_path, "entwurf", options=opts)
    assert argv[argv.index("--steps")+1] == "12"
    assert argv[argv.index("--cfg-scale")+1] == "2.5"
    original = _cmd(sd, tmp_path, "entwurf")
    assert original[original.index("--steps")+1] == "6"
