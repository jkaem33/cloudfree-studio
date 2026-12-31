"""The catalog across platforms: the Mac stays as before 2.0, Windows/Linux get sd.cpp.

The Mac selections below were frozen from the code at commit 3d193d3 (before any 2.0
change). They changed once, on purpose, after 2.1.0: knowledge on the Mac moved from the
MLX embedding model (`mlx-embeddings` is GPL-3.0) to the GGUF model on llama.cpp, so the
knowledge extra is `qwen3-embedding-0.6b-gguf` and pulls in `llama.cpp-macos-arm64`.
Everything else must not change: chat, images, helper and dictation stay as in 1.0.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import pytest

from studio_server import catalog as catalog_mod
from studio_server import hardware
from studio_server.catalog import CatalogError, engine_for, parse, recommend, sdcpp_build, select

GiB = 1024**3
SDCPP_PLATFORMS = {"windows-x64", "linux-x64", "windows-arm64", "linux-arm64", "macos-x64"}

# recommend(cat, mac(gb), preset, extras).ids at commit 3d193d3, knowledge on llama.cpp since 2.1.0
FROZEN_MAC = {
    (8, "recommended", True): ["llama.cpp-macos-arm64", "qwen3.5-4b-mlx", "whisper-large-v3-turbo-mlx",
                                "qwen3-embedding-0.6b-gguf"],
    (8, "recommended", False): ["qwen3.5-4b-mlx"],
    (8, "minimal", True): ["qwen3.5-4b-mlx"],
    (8, "minimal", False): ["qwen3.5-4b-mlx"],
    (16, "recommended", True): ["llama.cpp-macos-arm64", "qwen3.5-4b-mlx", "whisper-large-v3-turbo-mlx",
                                "qwen3-embedding-0.6b-gguf"],
    (16, "recommended", False): ["qwen3.5-4b-mlx"],
    (16, "minimal", True): ["qwen3.5-4b-mlx"],
    (16, "minimal", False): ["qwen3.5-4b-mlx"],
    (24, "recommended", True): ["drawthings-engine", "llama.cpp-macos-arm64", "qwen3.5-4b-mlx", "qwen-image-2.1",
                                "whisper-large-v3-turbo-mlx", "qwen3-embedding-0.6b-gguf", "realesrgan"],
    (24, "recommended", False): ["drawthings-engine", "qwen3.5-4b-mlx", "qwen-image-2.1"],
    (24, "minimal", True): ["qwen3.5-4b-mlx"],
    (24, "minimal", False): ["qwen3.5-4b-mlx"],
    (32, "recommended", True): ["drawthings-engine", "llama.cpp-macos-arm64", "qwen3.6-35b-a3b-mlx", "qwen-image-2.1",
                                "qwen3.5-4b-mlx", "whisper-large-v3-turbo-mlx", "qwen3-embedding-0.6b-gguf", "realesrgan"],
    (32, "recommended", False): ["drawthings-engine", "qwen3.6-35b-a3b-mlx", "qwen-image-2.1"],
    (32, "minimal", True): ["qwen3.5-4b-mlx"],
    (32, "minimal", False): ["qwen3.5-4b-mlx"],
    (64, "recommended", True): ["drawthings-engine", "llama.cpp-macos-arm64", "qwen3.6-35b-a3b-mlx", "qwen-image-2.1",
                                "qwen3.5-4b-mlx", "whisper-large-v3-turbo-mlx", "qwen3-embedding-0.6b-gguf", "realesrgan"],
    (64, "recommended", False): ["drawthings-engine", "qwen3.6-35b-a3b-mlx", "qwen-image-2.1"],
    (64, "minimal", True): ["qwen3.5-4b-mlx"],
    (64, "minimal", False): ["qwen3.5-4b-mlx"],
}
FROZEN_MAC_ALL = ["drawthings-engine", "llama.cpp-macos-arm64", "sd15-controlnet-canny",
                  "sd15-controlnet-tile", "sd15-controlnet-ip2p", "sd15-controlnet-depth",
                  "sd15-controlnet-openpose", "sd15-controlnet-lineart", "seedvr2-3b", "minimax-h3-ref2va",
                  "wav2lip-96", "diffsinger-toki-1.5",
                  "flux-1-schnell-drawthings", "wan-2.1-t2v-1.3b", "spleeter-2stems",
                  "flux2-klein-4b-mlx", "flux2-klein-base-4b-mlx",
                  "flux-2-klein-4b-q8p-drawthings", "flux-2-klein-4b-q6p-drawthings", "flux-2-klein-4b-i8x-drawthings",
                  "z-image-turbo-drawthings", "z-image-turbo-q6p-drawthings", "z-image-turbo-i8x-drawthings",
                  "wan-2.2-ti2v-5b", "piper-thorsten", "piper-lessac",
                  "piper-kerstin", "piper-siwis", "piper-paola", "piper-davefx", "piper-pim", "piper-faber",
                  "speaker-turns", "whisper-tiny-onnx",
                  "qwen3.6-35b-a3b-mlx", "qwen-image-2.1", "qwen3.5-4b-mlx", "whisper-large-v3-turbo-mlx", "qwen3-embedding-0.6b-gguf", "realesrgan",
                  "qwen3.5-2b-gguf", "qwen3.5-4b-gguf", "qwen3.5-9b-gguf", "qwen3.6-35b-a3b-gguf"]


def mac(gb: int) -> hardware.Hardware:
    return hardware.Hardware(os="macos", os_version="26", arch="arm64", cpu="Apple M4", cpu_cores=10,
                             ram_bytes=gb * GiB, apple_silicon=True, unified_memory=True,
                             gpus=[hardware.Gpu(name="Apple M4", vendor="apple", metal="metal4")])


def pc(os_name: str = "windows", ram_gb: int = 32, vram_gb: float = 0, vendor: str = "nvidia",
       driver: str | None = "580.88", vulkan: bool = True, arch: str = "x64") -> hardware.Hardware:
    gpus = [hardware.Gpu(name=f"{vendor} GPU", vendor=vendor, vram_bytes=int(vram_gb * GiB),
                         driver=driver if vendor == "nvidia" else None)] if vram_gb else []
    return hardware.Hardware(os=os_name, os_version="x", arch=arch, cpu="CPU", cpu_cores=8, ram_bytes=ram_gb * GiB,
                             gpus=gpus, nvidia_smi=vendor == "nvidia" and bool(vram_gb), vulkan=vulkan)


@pytest.fixture(scope="module")
def cat():
    return catalog_mod.load()


# ---- the Mac stays as it was ------------------------------------------------------------------
@pytest.mark.parametrize("key", sorted(FROZEN_MAC))
def test_mac_recommendations_unchanged(cat, key):
    gb, preset, extras = key
    assert recommend(cat, mac(gb), preset, extras=extras).ids == FROZEN_MAC[key]


def test_mac_all_and_platform_entries_unchanged(cat):
    assert select(cat, mac(32), "all").ids == FROZEN_MAC_ALL
    for e in cat.entries:
        if e.backend == "sdcpp":
            assert "macos-arm64" not in e.platforms and set(e.platforms) <= SDCPP_PLATFORMS, e.id
    assert engine_for(cat, "engine:sdcpp", mac(32)) is None
    assert sdcpp_build(mac(32)) == {"platform": None, "variant": None, "asset_suffix": None, "reason": "platform"}


# ---- the CUDA runtime of llama.cpp ---------------------------------------------------------------------
def test_every_cuda_build_brings_its_runtime(cat):
    """Without libcudart and libcublas the CUDA build silently computes on the processor."""
    builds = [e for e in cat.entries if (e.engine or {}).get("kind") == "llamacpp" and e.engine["variant"].startswith("cuda-")]
    assert {e.id for e in builds} == {f"llama.cpp-{name}" for name in (
        "linux-x64-cuda-12.8", "linux-x64-cuda-13.5", "windows-x64-cuda-12.4", "windows-x64-cuda-13.5")}
    for e in builds:
        program, runtime = e.files
        release = program.url.rsplit("/", 1)[0]
        assert program.path.startswith("llama-") and runtime.path.startswith("cudart-llama-")
        for f in (program, runtime):  # same release, same CUDA version
            assert f.path.endswith(e.engine["asset_suffix"]) and f.url == f"{release}/{f.path}" and f.unpack


# ---- the sd.cpp entries ------------------------------------------------------------------------------
def test_sdcpp_entries_are_complete(cat):
    engines = [e for e in cat.entries if e.backend == "sdcpp" and e.is_engine]
    official = "https://github.com/leejet/stable-diffusion.cpp/releases/download/"
    own = "https://github.com/jkaem33/cloudfree-studio/releases/download/engine-sd.cpp-"  # engine-linux-arm64.yml
    assert {e.id for e in engines} == {"sd.cpp-windows-x64-cpu", "sd.cpp-windows-x64-vulkan", "sd.cpp-windows-x64-cuda12",
                                       "sd.cpp-linux-x64-cpu", "sd.cpp-linux-x64-vulkan", "sd.cpp-linux-arm64-cpu",
                                       "sd.cpp-macos-x64-cpu"}
    for e in engines:
        assert e.provides == "engine:sdcpp" and e.root == "engine" and e.path.startswith("sd.cpp/master-")
        assert e.engine["kind"] == "sdcpp" and e.engine["build"] == e.path.split("/", 1)[1]
        assert all(f.unpack == "zip" and f.url.startswith(own if e.id == "sd.cpp-linux-arm64-cpu" else official)
                   for f in e.files)
        assert all(f.path.endswith(e.engine["asset_suffix"]) for f in e.files if not f.path.startswith("cudart"))
        assert e.license["id"] == "mit" and not e.license["requires_acceptance"]
    cuda = cat.get("sd.cpp-windows-x64-cuda12")
    assert [f.path for f in cuda.files][1] == "cudart-sd-bin-win-cu12-x64.zip"
    models = [e for e in cat.entries if e.backend == "sdcpp" and not e.is_engine]
    assert {e.id for e in models} >= {"z-image-turbo-sdcpp", "qwen-image-2.1-sdcpp", "flux.2-klein-4b-sdcpp",
                                      "realesrgan-sdcpp"}
    for e in models:
        assert e.requires == ("engine:sdcpp",) and e.format == "sdcpp" and e.path.startswith("sdcpp/")
        assert all(f.url.startswith("https://huggingface.co/") and "/resolve/" in f.url for f in e.files)
        # A pinned revision (40 hex), never "main"
        assert all(len(f.url.split("/resolve/")[1].split("/")[0]) == 40 for f in e.files)
        block = e.sdcpp
        assert block, e.id
        names = {f.path for f in e.files}
        if e.role == "image":
            assert set(block["presets"]) == {"entwurf"}
            for p in block["presets"].values():
                assert p["diffusion_model"] in names
                assert p["guide_seconds"]["gpu"] > 0 and p["guide_seconds"]["cpu"] > 0
            assert {k for k, v in block["components"].items() if v} <= {"llm", "vae", "llm_vision"}
            assert all(v in names for v in block["components"].values() if v)
            assert set(block["capabilities"]) == {"img2img", "edit", "inpaint", "references"}
            assert e.vram_bytes and e.memory_bytes
        elif e.role in ("video", "control"):
            preset, = block["presets"].values()
            assert (preset.get("diffusion_model") or preset["model"]) in names
            assert preset["guide_seconds"]["gpu"] > 0 and preset["guide_seconds"]["cpu"] > 0
            assert all(v in names for v in block["components"].values())
            assert e.vram_bytes and e.memory_bytes and block["family"]
            if e.role == "video":
                assert set(block["components"]) == {"t5xxl", "vae"} and set(block["video"]) == {"fps", "text_only"}
            else:
                assert set(block["components"]) == {"control_net"} and e.license["requires_acceptance"]
        else:
            assert e.role == "upscale" and set(block["upscalers"]) <= {"2", "4"}
    qwen = cat.get("qwen-image-2.1-sdcpp")
    assert qwen.license["requires_acceptance"] and qwen.license["id"] == "qwen-research"
    assert qwen.sdcpp["components"]["llm_vision"] and qwen.sdcpp["capabilities"]["edit"]
    z = cat.get("z-image-turbo-sdcpp")
    assert z.license["id"] == "apache-2.0" and not z.sdcpp["capabilities"]["edit"]


def test_sdcpp_block_validation():
    def entry(sdcpp):
        return {"schema": 1, "hosts": ["huggingface.co"], "models": [{
            "id": "m", "name": "M", "role": "image", "format": "sdcpp", "backend": "sdcpp", "root": "models",
            "path": "sdcpp/m", "bundle": "extra", "platforms": ["linux-x64"], "description": {"en": "", "de": ""},
            "license": {"id": "x", "name": "x", "url": "https://x", "requires_acceptance": False},
            "files": [{"path": "a.gguf", "url": "https://huggingface.co/a", "size": 1, "sha256": "0" * 64}],
            "sdcpp": sdcpp}]}

    ok = {"components": {"llm": None, "vae": None}, "presets": {"entwurf": {"model": "a.gguf", "steps": 1,
                                                                             "cfg_scale": 1}}}
    assert parse(entry(ok)).get("m").sdcpp["presets"]["entwurf"]["model"] == "a.gguf"
    bad = [
        {"presets": {"entwurf": {"diffusion_model": "missing.gguf", "steps": 4, "cfg_scale": 1}}},
        {"presets": {"schnell": {"diffusion_model": "a.gguf", "steps": 4, "cfg_scale": 1}}},
        {"presets": {"entwurf": {"diffusion_model": "a.gguf", "steps": 0, "cfg_scale": 1}}},
        {"presets": {"entwurf": {"diffusion_model": "a.gguf", "steps": 4, "cfg_scale": 1, "sigmas": "1;rm -rf"}}},
        {"components": {"vae": "nope.safetensors"}},
        {"capabilities": {"edit": "yes"}},
        {"upscalers": {"3": "a.gguf"}},
        "not an object",
    ]
    for block in bad:
        with pytest.raises(CatalogError):
            parse(entry(block))

    def other(role, **block):
        raw = entry(block)
        raw["models"][0]["role"] = role
        return raw
    preset = {"entwurf": {"model": "a.gguf", "steps": 20, "cfg_scale": 6}}
    video = dict(presets=preset, components={"t5xxl": "a.gguf", "vae": "a.gguf"}, video={"fps": 24, "text_only": False})
    control = dict(presets=preset, components={"control_net": "a.gguf"})
    assert parse(other("video", **video)).get("m").sdcpp["video"]["fps"] == 24
    assert parse(other("control", **control)).get("m").sdcpp["components"]["control_net"] == "a.gguf"
    flow = {"entwurf": {**preset["entwurf"], "flow_shift": 0}}
    for raw in (other("video", **{**video, "video": {"fps": 0, "text_only": False}}),
                other("video", **{**video, "video": {"fps": 24}}), other("video", **{**video, "presets": flow}),
                other("video", presets=preset, components=video["components"]),  # no frame rate
                other("video", **{**video, "components": {"vae": "a.gguf"}}),  # no text encoder
                other("image", **video), other("control", presets=preset), other("image", **control),
                other("image", presets=preset, components={"clip": "a.gguf"}), other("image", presets=preset, family="sd3")):
        with pytest.raises(CatalogError):
            parse(raw)


# ---- which build for which computer -------------------------------------------------------------
@pytest.mark.parametrize("hw,variant,engine_id", [
    (pc("windows", vram_gb=12, driver="580.88"), "cuda12", "sd.cpp-windows-x64-cuda12"),
    (pc("windows", vram_gb=12, driver="572.16"), "cuda12", "sd.cpp-windows-x64-cuda12"),
    (pc("windows", vram_gb=12, driver="566.36"), "vulkan", "sd.cpp-windows-x64-vulkan"),
    (pc("windows", vram_gb=12, driver=None), "vulkan", "sd.cpp-windows-x64-vulkan"),
    (pc("windows", vram_gb=8, vendor="amd"), "vulkan", "sd.cpp-windows-x64-vulkan"),
    (pc("windows", vram_gb=2, vendor="intel"), "vulkan", "sd.cpp-windows-x64-vulkan"),
    (pc("windows"), "cpu", "sd.cpp-windows-x64-cpu"),
    (pc("linux", vram_gb=12), "vulkan", "sd.cpp-linux-x64-vulkan"),
    (pc("linux", vram_gb=16, vendor="amd"), "vulkan", "sd.cpp-linux-x64-vulkan"),
    (pc("linux", vram_gb=12, vulkan=False), "cpu", "sd.cpp-linux-x64-cpu"),
    (pc("linux"), "cpu", "sd.cpp-linux-x64-cpu"),
])
def test_sdcpp_build_per_hardware(cat, hw, variant, engine_id):
    assert sdcpp_build(hw)["variant"] == variant
    assert engine_for(cat, "engine:sdcpp", hw).id == engine_id


def system(os_name: str, arch: str, version: str, ram_gb: int = 32, vram_gb: float = 0) -> hardware.Hardware:
    return replace(pc(os_name, ram_gb, vram_gb, vendor="amd", arch=arch), os_version=version)


@pytest.mark.parametrize("hw", [pc("linux", arch="riscv64"), system("windows", "arm64", "10 (19045)"),
                                system("macos", "x64", "15.7.2"), system("macos", "x64", "")])
def test_no_sdcpp_without_a_build_or_on_an_old_system(cat, hw):
    assert sdcpp_build(hw)["variant"] is None
    assert engine_for(cat, "engine:sdcpp", hw) is None
    assert recommend(cat, hw).image is None
    assert catalog_mod.entry_fit(cat.get("z-image-turbo-sdcpp"), hw)["fit"] == "unsupported"
    assert select(cat, hw, "z-image-turbo-sdcpp").unsupported == ["z-image-turbo-sdcpp"]


@pytest.mark.parametrize("hw,engine_id", [(system("windows", "arm64", "11 (26200)"), "sd.cpp-windows-x64-cpu"),
                                          (pc("linux", arch="arm64"), "sd.cpp-linux-arm64-cpu"),
                                          (system("macos", "x64", "26.7.3"), "sd.cpp-macos-x64-cpu"),
                                          (system("macos", "x64", "26.7.3", vram_gb=8), "sd.cpp-macos-x64-cpu")])
def test_images_on_arm64_and_intel_macs_run_on_the_processor(cat, hw, engine_id):
    assert sdcpp_build(hw)["variant"] == "cpu" and engine_for(cat, "engine:sdcpp", hw).id == engine_id
    assert catalog_mod.entry_fit(cat.get("z-image-turbo-sdcpp"), hw) == {
        "fit": "cpu", "reason": "cpu_only", "needed_bytes": hardware.needed_bytes(cat.get("z-image-turbo-sdcpp").runtime_bytes)}
    assert recommend(cat, hw).image is None  # minutes per image: the person's choice, as on any PC without a card
    assert select(cat, hw, "z-image-turbo-sdcpp").ids == [engine_id, "z-image-turbo-sdcpp"]


def test_an_intel_mac_gets_chat_knowledge_and_dictation_without_mlx(cat):
    hw = system("macos", "x64", "14.8", ram_gb=16, vram_gb=8)
    assert hardware.recommended_backend(hw) == "llamacpp" and hardware.memory_budget(hw).kind == "cpu"
    assert recommend(cat, hw).ids == ["llama.cpp-macos-x64-cpu", "qwen3.5-2b-gguf", "whisper-small-onnx",
                                      "qwen3-embedding-0.6b-gguf"]
    here = [e for e in cat.entries if e.offered("macos-x64")]
    assert not [e.id for e in here if e.format in ("mlx", "drawthings")]
    # Apple's Vision does the rest of the picture tools, but has no depth map
    assert [e.id for e in here if e.backend == "vision"] == ["depth-anything-v2-small"]


def test_llama_engine_choice_unchanged(cat):
    assert engine_for(cat, "engine:llamacpp", pc("windows", vram_gb=12, driver="580.88")).id == \
        "llama.cpp-windows-x64-cuda-13.5"
    assert engine_for(cat, "engine:llamacpp", pc("linux", vram_gb=8, vendor="amd")).id == "llama.cpp-linux-x64-vulkan"
    assert engine_for(cat, "engine:llamacpp", mac(16)).id == "llama.cpp-macos-arm64"


# ---- recommendations on a PC ----------------------------------------------------------------------
def test_windows_nvidia_gets_z_image_and_cuda(cat):
    sel = recommend(cat, pc("windows", ram_gb=32, vram_gb=12))
    assert sel.image == "z-image-turbo-sdcpp"
    assert "sd.cpp-windows-x64-cuda12" in sel.engines and "realesrgan-sdcpp" in sel.extras
    # Never on its own: licenses that need acceptance, optional models
    assert "qwen-image-2.1-sdcpp" not in sel.ids and "flux.2-klein-4b-sdcpp" not in sel.ids
    assert len([i for i in sel.ids if (cat.get(i).role == "image")]) == 1
    # Dictation: the small Whisper; the large one is the person's choice
    assert "whisper-small-onnx" in sel.extras and "whisper-turbo-onnx" not in sel.ids
    # Without extras the image model stays (it is not an extra), the upscaler goes
    sel = recommend(cat, pc("windows", ram_gb=32, vram_gb=12), extras=False)
    assert sel.image == "z-image-turbo-sdcpp" and "realesrgan-sdcpp" not in sel.ids


def test_linux_amd_8gb_vulkan(cat):
    sel = recommend(cat, pc("linux", ram_gb=16, vram_gb=8, vendor="amd"))
    assert sel.image == "z-image-turbo-sdcpp" and "sd.cpp-linux-x64-vulkan" in sel.engines


def test_cpu_only_pc_gets_no_image_model(cat):
    sel = recommend(cat, pc("linux", ram_gb=32))
    assert sel.image is None and not any(i.startswith("sd.cpp") for i in sel.ids)
    assert "realesrgan-sdcpp" not in sel.ids
    # But the model runs (slowly) when chosen by hand: fit "cpu", the CPU build comes along
    assert catalog_mod.entry_fit(cat.get("z-image-turbo-sdcpp"), pc("linux", ram_gb=32))["fit"] == "cpu"
    sel = select(cat, pc("linux", ram_gb=32), "z-image-turbo-sdcpp")
    assert sel.engines == ["sd.cpp-linux-x64-cpu"]


WINDOWS_ADAPTERS = {
    "Intel(R) UHD Graphics 620": 1073741824, "Intel(R) Iris(R) Xe Graphics": 134217728, "AMD Radeon(TM) Graphics": 2147483648,
    "NVIDIA GeForce RTX 3050 Laptop GPU": 4293918720, "NVIDIA GeForce RTX 4050 Laptop GPU": 4293918720,
    "AMD Radeon RX 5600 XT": 4293918720, "Intel(R) Arc(TM) A770 Graphics": 2147479552,
}
# The real size in the registry; built-in graphics have an entry there too
REGISTRY = {"AMD Radeon RX 5600 XT": 6 * GiB, "Intel(R) Arc(TM) A770 Graphics": 16 * GiB, "Intel(R) Iris(R) Xe Graphics": 134217728}
NVIDIA_SMI = {"NVIDIA GeForce RTX 3050 Laptop GPU": "4096, 566.36", "NVIDIA GeForce RTX 4050 Laptop GPU": "6141, 580.88"}
CARDS = [("windows", (name,), chat) for name, chat in (
    ("Intel(R) UHD Graphics 620", None), ("Intel(R) Iris(R) Xe Graphics", None), ("AMD Radeon(TM) Graphics", None),
    ("NVIDIA GeForce RTX 3050 Laptop GPU", "qwen3.5-2b-gguf"), ("NVIDIA GeForce RTX 4050 Laptop GPU", "qwen3.5-4b-gguf"),
    ("AMD Radeon RX 5600 XT", "qwen3.5-4b-gguf"), ("Intel(R) Arc(TM) A770 Graphics", "qwen3.5-9b-gguf"))] + [
    # a laptop with both: the card counts, wherever it stands in the list
    ("windows", ("Intel(R) UHD Graphics 620", "NVIDIA GeForce RTX 4050 Laptop GPU"), "qwen3.5-4b-gguf"),
    ("linux", (("0x8086", None),), None), ("linux", (("0x1002", 512 * 1024**2),), None),
    ("linux", (("0x1002", 6 * GiB),), "qwen3.5-4b-gguf"),
    ("linux", (("0x8086", None), "NVIDIA GeForce RTX 3050 Laptop GPU"), "qwen3.5-2b-gguf"),
    # AMD Strix Halo: built-in, but with 96 of 128 GB as its own memory
    ("linux", (("0x1002", 96 * GiB),), "qwen3.6-35b-a3b-gguf")]


@pytest.mark.parametrize("ram_gb", [8, 16])
@pytest.mark.parametrize("os_name,adapters,chat", CARDS)
def test_built_in_graphics_are_no_graphics_card(cat, tmp_path, monkeypatch, os_name, adapters, chat, ram_gb):
    """What the real parsers read from Windows and Linux decides; `chat`: the model for a card, None: no card."""
    named = [a for a in adapters if isinstance(a, str)]
    smi = [f"{name}, {NVIDIA_SMI[name]}" for name in named if name in NVIDIA_SMI]
    for n, (vendor, vram) in enumerate(a for a in adapters if not isinstance(a, str)):
        device = tmp_path / f"card{n}" / "device"
        device.mkdir(parents=True)
        (device / "vendor").write_text(vendor + "\n")
        if vram:
            (device / "mem_info_vram_total").write_text(f"{vram}\n")

    def run(argv):
        if "nvidia-smi" in argv[0]:
            return "\n".join(smi) + "\n"
        if "Win32_VideoController" in argv[-1]:
            return json.dumps([{"Name": n, "AdapterRAM": WINDOWS_ADAPTERS[n], "DriverVersion": "32.0"} for n in named])
        return None
    monkeypatch.setattr(hardware, "Path", lambda *parts: tmp_path if parts == ("/sys/class/drm",) else Path(*parts))
    monkeypatch.setattr(hardware, "_registry_vram", lambda: REGISTRY)
    monkeypatch.setattr(hardware, "_ram_bytes", lambda os_name, run: ram_gb * GiB)
    monkeypatch.setattr(hardware, "_vulkan_present", lambda os_name: True)
    monkeypatch.setattr(hardware.shutil, "which", lambda name: "/usr/bin/nvidia-smi" if smi and name == "nvidia-smi" else None)
    hw = hardware.probe(run, system=os_name.capitalize(), machine="x86_64")
    assert len(hw.gpus) == len(adapters)
    sel = recommend(cat, hw)
    assert hardware.memory_budget(hw).kind == ("discrete" if chat else "cpu")
    assert sel.chat == (chat or "qwen3.5-2b-gguf")
    if not chat:
        # like the same computer without any graphics, except for the engine build
        bare = replace(hw, gpus=[])
        for e in cat.entries:
            if not e.is_engine:
                assert catalog_mod.entry_fit(e, hw) == catalog_mod.entry_fit(e, bare), e.id
        assert sel.image is None and hardware.memory_budget(hw) == hardware.memory_budget(bare)
        assert hardware.llama_build(hw)["variant"] == sdcpp_build(hw)["variant"] == "vulkan"


def test_sdcpp_fit_uses_vram_bytes(cat):
    z = cat.get("z-image-turbo-sdcpp")
    # 8 GB card: weights do not fit at once, but with --offload-to-cpu the largest part does
    assert catalog_mod.entry_fit(z, pc("windows", ram_gb=16, vram_gb=8))["fit"] == "good"
    # 4 GB card: offload partly
    assert catalog_mod.entry_fit(z, pc("windows", ram_gb=32, vram_gb=4))["fit"] == "partial"
    # Little RAM for the offloaded weights
    assert catalog_mod.entry_fit(z, pc("windows", ram_gb=8, vram_gb=8))["fit"] in ("tight", "partial", "too_large")
    q8 = cat.get("qwen-image-2.1-sdcpp-q8")
    assert catalog_mod.entry_fit(q8, pc("linux", ram_gb=64, vram_gb=24))["fit"] == "good"
    assert catalog_mod.entry_fit(q8, mac(64))["fit"] == "unsupported"


def test_a_model_that_looks_at_pictures_is_measured_against_the_main_memory(cat):
    cutout = cat.get("birefnet-lite")
    fits = {gb: catalog_mod.entry_fit(cutout, pc("windows", ram_gb=gb))["fit"] for gb in (8, 16, 24, 32)}
    assert fits == {8: "too_large", 16: "tight", 24: "good", 32: "good"}
    assert catalog_mod.entry_fit(cutout, pc("windows", ram_gb=16))["needed_bytes"] == cutout.memory_bytes  # as the start asks for
    # It never runs on the graphics card
    assert catalog_mod.entry_fit(cutout, pc("windows", ram_gb=8, vram_gb=24))["fit"] == "too_large"
    assert cutout.min_ram_gb == 16 and cutout.min_ram_gb * GiB >= cutout.memory_bytes


def test_without_a_graphics_card_small_models_fit_and_only_the_rest_is_slow(cat):
    laptop = pc("windows", ram_gb=16)
    fits = {id: catalog_mod.entry_fit(cat.get(id), laptop) for id in (
        "piper-thorsten", "whisper-small-onnx", "speaker-turns", "spleeter-2stems", "wav2lip-96", "diffsinger-toki-1.5",
        "qwen3-embedding-0.6b-gguf", "qwen3.5-2b-gguf", "qwen3.5-4b-gguf", "qwen3.5-9b-gguf", "flux.2-klein-4b-sdcpp")}
    assert {id: (f["fit"], f["reason"]) for id, f in fits.items()} == {
        **dict.fromkeys(("piper-thorsten", "whisper-small-onnx", "speaker-turns", "spleeter-2stems", "wav2lip-96",
                         "diffsinger-toki-1.5", "qwen3-embedding-0.6b-gguf"), ("good", "fits_unified")),
        "qwen3.5-2b-gguf": ("cpu", "cpu_small"), "qwen3.5-4b-gguf": ("cpu", "cpu_small"),
        "qwen3.5-9b-gguf": ("cpu", "cpu_only"), "flux.2-klein-4b-sdcpp": ("cpu", "cpu_only")}
    # A graphics card changes nothing for a voice: it is not used
    assert catalog_mod.entry_fit(cat.get("piper-thorsten"), pc("windows", ram_gb=16, vram_gb=8))["reason"] == "fits_unified"
    assert cat.get("flux.2-klein-4b-sdcpp").guide_seconds("cpu") == 240 and cat.get("piper-thorsten").guide_seconds("cpu") is None


def test_one_image_model_per_backend(cat):
    data = {"schema": 1, "hosts": list(cat.hosts), "redirect_hosts": list(cat.redirect_hosts),
            "models": [dict(e.raw) for e in cat.entries]}
    # A second permissive sd.cpp model that is larger: the larger one that fits wins, still only one
    big = dict(cat.get("z-image-turbo-sdcpp").raw)
    big.update(id="z-image-big", path="sdcpp/z-big", memory_bytes=9 * GiB, vram_bytes=12 * GiB, bundle="core")
    data["models"].append(big)
    cat2 = parse(data)
    sel = recommend(cat2, pc("windows", ram_gb=64, vram_gb=24))
    images = [i for i in sel.ids if cat2.get(i).role == "image"]
    assert images == ["z-image-big"]
    sel = recommend(cat2, pc("windows", ram_gb=64, vram_gb=10))
    assert [i for i in sel.ids if cat2.get(i).role == "image"] == ["z-image-turbo-sdcpp"]
