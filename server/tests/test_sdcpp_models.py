"""stable-diffusion.cpp in the model manager: install (engine zips + pointer), choose, busy, Trash.

Uses the fake download server of test_models.py; nothing leaves the process.
"""

from __future__ import annotations

import hashlib
import io
import json
import os
import zipfile
from pathlib import Path

import httpx
import pytest

from studio_server import catalog as catalog_mod
from studio_server import model_download, models, platform_support
from studio_server.hardware import Gpu, Hardware
from studio_server.image_sdcpp import SdCppEngine, find_sd_binary
from test_models import FakeServer, blob, until

pytestmark = pytest.mark.anyio
GiB = 1024**3
BUILD = "master-1-abc"


@pytest.fixture(autouse=True)
def _trash(tmp_path, monkeypatch):
    trash = tmp_path / "Trash"
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(trash))
    monkeypatch.delenv("STUDIO_MODEL_DIR", raising=False)
    monkeypatch.delenv("STUDIO_SDCPP_BIN", raising=False)
    return trash


def windows_nvidia() -> Hardware:
    return Hardware(os="windows", os_version="11", arch="x64", cpu="AMD", cpu_cores=8, ram_bytes=32 * GiB,
                    gpus=[Gpu(name="RTX 4070", vendor="nvidia", vram_bytes=12 * GiB, driver="580.88")],
                    nvidia_smi=True, vulkan=True)


def _zip(members: dict[str, bytes]) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for name, data in members.items():
            info = zipfile.ZipInfo(name)
            info.external_attr = (0o755 if name.startswith("sd-cli") else 0o644) << 16
            zf.writestr(info, data)
    return buf.getvalue()


def make_catalog(server: FakeServer) -> catalog_mod.Catalog:
    main = _zip({"sd-cli.exe": b"MZ fake", "sd-server.exe": b"MZ server", "ggml-cuda.dll": b"dll",
                 "stable-diffusion.cpp.txt": b"MIT"})
    cudart = _zip({"cudart64_12.dll": b"dll", "cublas64_12.dll": b"dll"})
    gh = f"https://github.com/leejet/stable-diffusion.cpp/releases/download/{BUILD}"
    server.files[f"{gh}/sd-bin-win-cuda12-x64.zip"] = main
    server.files[f"{gh}/cudart-sd-bin-win-cu12-x64.zip"] = cudart
    hf = "https://huggingface.co/org/repo/resolve/0123456789abcdef0123456789abcdef01234567"
    parts = {"z.gguf": blob(20_000, 1), "te.gguf": blob(10_000, 2), "ae.safetensors": blob(5_000, 3),
             "x4.safetensors": blob(3_000, 4)}
    for name, data in parts.items():
        server.files[f"{hf}/{name}"] = data

    def file(name, data, url, **extra):
        return {"path": name, "url": url, "size": len(data), "sha256": hashlib.sha256(data).hexdigest(), **extra}

    lic = {"id": "apache-2.0", "name": "Apache License 2.0", "url": "https://www.apache.org/licenses/LICENSE-2.0",
           "requires_acceptance": False}
    plat = ["windows-x64"]
    preset = {"diffusion_model": "z.gguf", "steps": 6, "cfg_scale": 1.0, "guide_seconds": {"gpu": 20, "cpu": 400}}
    data = {
        "schema": 1, "updated": "test", "hosts": ["huggingface.co", "github.com"],
        "redirect_hosts": [".hf.co", "release-assets.githubusercontent.com"],
        "models": [
            {"id": "sd.cpp-test-cuda12", "name": "stable-diffusion.cpp", "variant": "cuda12", "role": "engine",
             "format": "binary", "backend": "sdcpp", "root": "engine", "path": f"sd.cpp/{BUILD}", "bundle": "optional",
             "provides": "engine:sdcpp",
             "engine": {"kind": "sdcpp", "build": BUILD, "variant": "cuda12", "asset_suffix": "bin-win-cuda12-x64.zip"},
             "files": [file("sd-bin-win-cuda12-x64.zip", main, f"{gh}/sd-bin-win-cuda12-x64.zip", unpack="zip"),
                       file("cudart-sd-bin-win-cu12-x64.zip", cudart, f"{gh}/cudart-sd-bin-win-cu12-x64.zip",
                            unpack="zip")],
             "license": {**lic, "id": "mit", "name": "MIT"}, "platforms": plat,
             "description": {"en": "engine", "de": "Engine"}},
            {"id": "tiny-z", "name": "Tiny Z", "variant": "Q4", "role": "image", "format": "sdcpp", "backend": "sdcpp",
             "root": "models", "path": "sdcpp/tiny-z", "bundle": "core", "requires": ["engine:sdcpp"],
             "files": [file(n, parts[n], f"{hf}/{n}") for n in ("z.gguf", "te.gguf", "ae.safetensors")],
             "license": lic, "platforms": plat, "min_ram_gb": 8, "recommended_ram_gb": 16,
             "description": {"en": "x", "de": "x"},
             "sdcpp": {"components": {"llm": "te.gguf", "vae": "ae.safetensors"},
                       "presets": {"entwurf": preset},
                       "capabilities": {"img2img": True, "edit": False, "inpaint": True, "references": False}}},
            {"id": "tiny-up", "name": "Real-ESRGAN", "variant": "4x", "role": "upscale", "format": "sdcpp",
             "backend": "sdcpp", "root": "models", "path": "sdcpp/upscale", "bundle": "extra",
             "requires": ["engine:sdcpp"], "files": [file("x4.safetensors", parts["x4.safetensors"],
                                                          f"{hf}/x4.safetensors")],
             "license": lic, "platforms": plat, "description": {"en": "x", "de": "x"},
             "sdcpp": {"upscalers": {"4": "x4.safetensors"}}},
        ],
    }
    return catalog_mod.parse(data)


def make_manager(settings, server, studio=None):
    cat = make_catalog(server)
    return models.ModelManager(
        settings, cat=cat, detect=windows_nvidia, studio=studio,
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(server.handler), follow_redirects=False),
        publish=lambda *_: None, retry_delays=(0.0, 0.0, 0.0),
    )


@pytest.fixture
def server():
    return FakeServer()


async def test_install_engine_zips_and_pointer_then_the_engine_finds_it(settings, server):
    mgr = make_manager(settings, server)
    out = mgr.download("tiny-z")
    assert out["queued"] == ["sd.cpp-test-cuda12", "tiny-z"]
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-z"))["state"] == "installed")
    await until(lambda: mgr.entry_view(mgr.cat.get("sd.cpp-test-cuda12"))["state"] == "installed")
    root = settings.engine_root / "sd.cpp"
    build = root / BUILD
    # Both zips unpack flat into one folder: the CUDA DLLs sit next to sd-cli.exe
    assert {"sd-cli.exe", "ggml-cuda.dll", "cudart64_12.dll", "cublas64_12.dll"} <= {p.name for p in build.iterdir()}
    current = root / "current"
    name = os.readlink(current) if current.is_symlink() else current.read_text(encoding="utf-8").strip()
    assert name == BUILD
    assert model_download.current_build(root, ("sd-cli", "sd")) == BUILD
    assert not list((settings.engine_root / ".downloads").glob("*.zip"))
    # The engine uses it without a restart
    eng = SdCppEngine(settings=settings, catalog=mgr.cat, hw=windows_nvidia())
    assert eng.binary == find_sd_binary(settings.engine_root) == build / "sd-cli.exe"
    assert eng.version == BUILD and eng.variant() == "cuda12" and eng.active_model().id == "tiny-z"
    st = eng.check()
    assert "_model" not in st.problems
    # An existing pointer is never overridden by a reinstall
    current.unlink()
    model_download.set_current(root, "master-0-old")
    (root / "master-0-old").mkdir()
    (root / "master-0-old" / "sd-cli").write_bytes(b"x")
    model_download.Installer(mgr.cat, mgr.dirs)._link(mgr.cat.get("sd.cpp-test-cuda12"))
    assert model_download.current_build(root, "sd-cli") == "master-0-old"


async def test_another_build_variant_in_the_folder_is_not_this_entry(settings, server, _trash):
    """cpu, vulkan and cuda12 share sd.cpp/<build>: a marker says which one is there."""
    mgr = make_manager(settings, server)
    entry = mgr.cat.get("sd.cpp-test-cuda12")
    build = settings.engine_root / "sd.cpp" / BUILD
    build.mkdir(parents=True)
    (build / "sd-cli.exe").write_bytes(b"MZ vulkan")
    (build / "ggml-vulkan.dll").write_bytes(b"dll")
    # Without a marker (older install) any variant counts, as before
    assert model_download.archive_installed(entry, mgr.dirs)
    (build / model_download.VARIANT_MARKER).write_text("vulkan\n", encoding="utf-8")
    assert not model_download.archive_installed(entry, mgr.dirs)
    # Installing the CUDA build sets the Vulkan build aside (Trash, never deleted)
    mgr.download("sd.cpp-test-cuda12")
    await until(lambda: mgr.entry_view(entry)["state"] == "installed")
    assert model_download.installed_variant(build) == "cuda12" and (build / "cudart64_12.dll").is_file()
    assert any(p.name == "ggml-vulkan.dll" for p in _trash.rglob("*"))
    eng = SdCppEngine(settings=settings, catalog=mgr.cat, hw=windows_nvidia())
    assert eng.variant() == "cuda12"


async def test_choose_the_image_model(settings, server):
    mgr = make_manager(settings, server)
    with pytest.raises(models.ModelError) as exc:
        await mgr.set_active("image", "tiny-up")
    assert exc.value.code == "not_image"
    with pytest.raises(models.ModelError) as exc:
        await mgr.set_active("image", "tiny-z")
    assert exc.value.code == "not_installed"
    mgr.download("tiny-z")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-z"))["state"] == "installed")
    out = await mgr.set_active("image", "tiny-z")
    assert out["model"]["id"] == "tiny-z"
    state = json.loads(settings.data_path("model_state").read_text(encoding="utf-8"))
    assert state["active"]["image"] == "tiny-z"


async def test_busy_while_rendering_and_while_knowledge_runs(settings, server):
    class Jobs:
        def running(self):
            return {"id": "j"}

    class Embedder:
        backend_id = "llamacpp"

    class Svc:
        backend = Embedder()
        loaded = True

    class S:
        pass

    studio = S()
    studio.jobs = Jobs()
    mgr = make_manager(settings, server, studio=studio)
    for eid in ("tiny-z", "tiny-up", "sd.cpp-test-cuda12"):
        assert mgr._busy_reason(mgr.cat.get(eid)) == "in_use", eid
    studio.jobs = None
    assert mgr._busy_reason(mgr.cat.get("tiny-z")) is None
    # llama.cpp engine: busy while the knowledge model runs on its own llama-server
    llama = catalog_mod.Entry(**{**mgr.cat.get("sd.cpp-test-cuda12").__dict__, "id": "llama.cpp-x",
                                 "backend": "llamacpp", "provides": "engine:llamacpp"})
    studio.einbettung = Svc()
    assert mgr._busy_reason(llama) == "in_use"
    studio.einbettung.loaded = False
    assert mgr._busy_reason(llama) is None


async def test_delete_to_recycle_bin_reports_a_sentence(settings, server, monkeypatch):
    mgr = make_manager(settings, server)
    mgr.download("tiny-up")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-up"))["state"] == "installed")
    monkeypatch.setattr(models, "move_to_trash", lambda p: platform_support.rename(p, Path(p).with_name("gone")))
    out = mgr.delete("tiny-up")
    assert len(out["trashed"]) == 1
    assert "Recycle Bin" in out["trashed"][0] or "Papierkorb" in out["trashed"][0]
    assert out["notice"] is None


async def test_delete_into_a_studio_trash_folder_says_how_to_free_space(settings, server, monkeypatch):
    """Windows: big files land in a .trash folder next to them; the answer says so."""
    mgr = make_manager(settings, server)
    mgr.download("tiny-up")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-up"))["state"] == "installed")

    def to_dot_trash(p):
        folder = Path(p).parent / ".trash"
        folder.mkdir(exist_ok=True)
        platform_support.rename(p, folder / Path(p).name)  # with patience, as Studio itself: Windows still looks at a new file
        return folder / Path(p).name

    monkeypatch.setattr(models, "move_to_trash", to_dot_trash)
    out = mgr.delete("tiny-up")
    assert out["notice"] and ".trash" in out["notice"]
