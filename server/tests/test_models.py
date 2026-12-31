"""Model catalog, downloads and the model manager API.

No internet: downloads go to a fake server (httpx.MockTransport) that speaks HTTP Range,
redirects, drops connections and can ignore Range. The real catalog is only parsed.
"""

from __future__ import annotations

import asyncio
import errno
import hashlib
import io
import json
import os
import sys
import tarfile
import threading
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from studio_server import catalog as catalog_mod
from studio_server import model_download, models
from studio_server.catalog import CatalogError, parse
from studio_server.hardware import GiB, Gpu, Hardware
from studio_server.integrity import ModelManifest
from studio_server.llm_llamacpp import SERVER_NAME
from studio_server.netwatch import NetWatch, Socket

pytestmark = pytest.mark.anyio

ROOT = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _trash(tmp_path, monkeypatch):
    """Never touch the real Trash in tests."""
    trash = tmp_path / "Trash"
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(trash))
    monkeypatch.delenv("STUDIO_MODEL_DIR", raising=False)
    return trash


# ---- hardware -----------------------------------------------------------------------
def mac(ram_gb: int = 32) -> Hardware:
    return Hardware(os="macos", os_version="15.0", arch="arm64", cpu="Apple M", cpu_cores=10,
                    ram_bytes=ram_gb * GiB, apple_silicon=True, unified_memory=True,
                    gpus=[Gpu(name="Apple M", vendor="apple", metal="metal4")])


def linux_nvidia(vram_gb: int = 24, ram_gb: int = 64, driver: str = "580.10") -> Hardware:
    return Hardware(os="linux", os_version="6.8", arch="x64", cpu="AMD", cpu_cores=16, ram_bytes=ram_gb * GiB,
                    gpus=[Gpu(name="RTX", vendor="nvidia", vram_bytes=vram_gb * GiB, driver=driver)],
                    nvidia_smi=True, vulkan=True)


def linux_cpu(ram_gb: int = 8) -> Hardware:
    return Hardware(os="linux", os_version="6.8", arch="x64", cpu="Intel", cpu_cores=4, ram_bytes=ram_gb * GiB)


def windows_amd(ram_gb: int = 16) -> Hardware:
    return Hardware(os="windows", os_version="11", arch="x64", cpu="AMD", cpu_cores=8, ram_bytes=ram_gb * GiB,
                    gpus=[Gpu(name="Radeon", vendor="amd", vram_bytes=8 * GiB)], vulkan=True)


# ---- the real catalog ---------------------------------------------------------------
def test_real_catalog_is_valid_and_pins_every_file():
    cat = catalog_mod.load()
    assert cat.schema == 1
    assert set(cat.hosts) == {"huggingface.co", "github.com", "static.libnnc.org"}
    for e in cat.entries:
        assert e.files and e.license["url"].startswith("https://")
        assert e.description["en"] and e.description["de"]
        for f in e.files:
            assert cat.url_allowed(f.url), f.url
            assert len(f.sha256) == 64 and f.size > 0
            if "huggingface.co" in f.url:
                # pinned revision (40 hex), never "main"
                rev = f.url.split("/resolve/", 1)[1].split("/", 1)[0]
                assert len(rev) == 40 and rev != "main"


def test_catalog_keeps_the_checksums_setup_sh_had():
    """The data of the old hard-coded setup.sh arrays, now in the catalog."""
    cat = catalog_mod.load()
    expected = {
        ("qwen3.6-35b-a3b-mlx", "model-00001-of-00004.safetensors"): (5288196018, "09f3e6ecb0b7af6e6a38bc8169a134c821b0924c2679b2bb8f4426ad38d032b8"),
        ("qwen3.6-35b-a3b-mlx", "model-00004-of-00004.safetensors"): (4377211365, "a5d0cf03519c26f8b506df6b0ba60526e5c08c8cea22d0c21ce92950e58a5422"),
        ("qwen3.5-4b-mlx", "model.safetensors"): (3034300695, "5fb9acd0246866381cf8c5c354c6db1019f6498eec4ccb4f5edcc71ffeacb2db"),
        ("whisper-large-v3-turbo-mlx", "weights.npz"): (463664664, "862bbc832b05f3f4ec19dd632b701d61a6d3f5c7906360a10d72a79870642a80"),
        ("qwen3-embedding-0.6b-mlx", "model.safetensors"): (633152041, "fe956e8d346b4f08215a3cfc48a874354f900c20a59e965b75df0d9d77c54b28"),
        ("qwen-image-2.1", "qwen_image_2.1_turbo_i8x.ckpt"): (7174447104, "4957916ad1667db7a8fed7c9481fe39c17f4f6e8ffaba31fcf4c55e503f684d3"),
        ("qwen-image-2.1", "qwen_3_vl_8b_instruct_i8x.ckpt"): (8778221824, "1eaaa773bbcaa47bebd1ad21e8281d4eb44186f26c8e9b895dfe94f041227558"),
        ("realesrgan", "realesrgan_x2plus_f16.ckpt"): (33710080, "98ce77870b5ca059ec004fe8572182dc67ac8d6a2bba8a938df0ba44fbaccc66"),
        ("drawthings-engine", "draw-things-cli"): (294499360, "6e29cdde08ccd07d29b429caf09d5178a5b3d4db30253a680c74ba95f76cc2b3"),
    }
    for (eid, path), (size, sha) in expected.items():
        f = next(f for f in cat.get(eid).files if f.path == path)
        assert (f.size, f.sha256) == (size, sha)
    # Folder names the server looks for stay the same
    from studio_server.config import DEFAULT_MODEL_FOLDER
    from studio_server.dictation import DIKTAT_MODEL_FOLDER
    from studio_server.helper import HELPER_MODEL_FOLDER
    from studio_server.knowledge import EMBED_GGUF_FOLDER

    assert cat.get("qwen3.6-35b-a3b-mlx").path == DEFAULT_MODEL_FOLDER
    assert cat.get("qwen3.5-4b-mlx").path == HELPER_MODEL_FOLDER
    assert cat.get("whisper-large-v3-turbo-mlx").path == DIKTAT_MODEL_FOLDER
    assert cat.get("qwen3-embedding-0.6b-gguf").path == EMBED_GGUF_FOLDER
    # the old MLX embedding model keeps its folder name, so an existing copy can be removed
    assert cat.get("qwen3-embedding-0.6b-mlx").path == "Qwen3-Embedding-0.6B-8bit"
    assert cat.get("qwen3-embedding-0.6b-mlx").retired
    assert cat.get("qwen-image-2.1").license["requires_acceptance"] is True


def test_llama_cpp_engines_match_hardware_builds():
    cat = catalog_mod.load()
    assert catalog_mod.engine_for(cat, "engine:llamacpp", mac()).id == "llama.cpp-macos-arm64"
    assert catalog_mod.engine_for(cat, "engine:llamacpp", linux_nvidia()).id == "llama.cpp-linux-x64-cuda-13.5"
    assert catalog_mod.engine_for(cat, "engine:llamacpp", linux_nvidia(driver="570.1")).id == "llama.cpp-linux-x64-cuda-12.8"
    assert catalog_mod.engine_for(cat, "engine:llamacpp", linux_cpu()).id == "llama.cpp-linux-x64-cpu"
    win = catalog_mod.engine_for(cat, "engine:llamacpp", windows_amd())
    assert win.id == "llama.cpp-windows-x64-vulkan" and win.files[0].unpack == "zip"
    cuda_win = cat.get("llama.cpp-windows-x64-cuda-13.5")
    assert len(cuda_win.files) == 2  # the build and the CUDA runtime
    assert catalog_mod.engine_for(cat, "engine:drawthings", linux_cpu()) is None


@pytest.mark.parametrize("change, message", [
    (lambda m: m["files"][0].update(url="http://huggingface.co/x"), "URL"),
    (lambda m: m["files"][0].update(url="https://evil.example/x"), "URL"),
    (lambda m: m["files"][0].update(sha256="abc"), "sha256"),
    (lambda m: m["files"][0].update(path="../etc/passwd"), "unsafe"),
    (lambda m: m.update(path="/abs"), "unsafe"),
    (lambda m: m.update(requires=["engine:nothing"]), "provides"),
    (lambda m: m.update(platforms=["amiga"]), "platforms"),
    (lambda m: m["license"].pop("requires_acceptance"), "license"),
])
def test_catalog_validation_refuses_broken_entries(change, message):
    data = json.loads((ROOT / "server/src/studio_server/catalog.json").read_text())
    change(data["models"][0])
    with pytest.raises(CatalogError, match=message):
        parse(data)


# ---- recommendations ------------------------------------------------------------------
def test_recommendations_for_a_32_gb_mac_equal_the_old_full_setup():
    cat = catalog_mod.load()
    sel = catalog_mod.recommend(cat, mac(32))
    assert sel.chat == "qwen3.6-35b-a3b-mlx" and sel.image == "qwen-image-2.1"
    # knowledge on llama.cpp (after 2.1.0): the GGUF embedding model and the Metal llama.cpp build
    assert set(sel.ids) == {"drawthings-engine", "llama.cpp-macos-arm64", "qwen3.6-35b-a3b-mlx", "qwen-image-2.1",
                            "qwen3.5-4b-mlx", "whisper-large-v3-turbo-mlx", "qwen3-embedding-0.6b-gguf", "realesrgan"}
    assert sel.engines == ["drawthings-engine", "llama.cpp-macos-arm64"]
    assert sel.ids[0] == "drawthings-engine"  # engines first
    no_extras = catalog_mod.recommend(cat, mac(32), extras=False)
    assert set(no_extras.ids) == {"drawthings-engine", "qwen3.6-35b-a3b-mlx", "qwen-image-2.1"}
    assert catalog_mod.recommend(cat, mac(32), "minimal").ids == ["qwen3.5-4b-mlx"]
    assert catalog_mod.recommend(cat, mac(32), "none").ids == []


def test_recommendations_for_small_and_other_computers():
    cat = catalog_mod.load()
    small = catalog_mod.recommend(cat, mac(16))
    assert small.chat == "qwen3.5-4b-mlx" and small.image is None
    assert "realesrgan" not in small.ids and "qwen-image-2.1" not in small.ids
    gpu = catalog_mod.recommend(cat, linux_nvidia())
    assert gpu.chat == "qwen3.5-9b-gguf" and gpu.ids[0] == "llama.cpp-linux-x64-cuda-13.5"
    # 2.0: stable-diffusion.cpp images on Linux (Vulkan, there is no Linux CUDA build of sd.cpp)
    assert gpu.image == "z-image-turbo-sdcpp" and "sd.cpp-linux-x64-vulkan" in gpu.engines
    assert not any(e.format == "mlx" for e in gpu.entries)
    cpu = catalog_mod.recommend(cat, linux_cpu(8), "minimal")
    assert cpu.ids == ["llama.cpp-linux-x64-cpu", "qwen3.5-2b-gguf"]
    win = catalog_mod.recommend(cat, windows_amd(16))
    assert win.chat == "qwen3.5-4b-gguf" and win.ids[0] == "llama.cpp-windows-x64-vulkan"


def test_shared_folders_and_engine_builds():
    cat = catalog_mod.load()
    assert {e.id for e in cat.sharing_folder(cat.get("realesrgan"))} == {"qwen-image-2.1", "qwen-image-2.1-base",
                                                                    "wan-2.2-ti2v-5b"}
    # llama.cpp builds for other platforms use the same folder name but never the same computer
    assert cat.sharing_folder(cat.get("llama.cpp-macos-arm64")) == []


def test_select_ids_adds_engines_and_reports_unknown():
    cat = catalog_mod.load()
    sel = catalog_mod.select(cat, mac(), "qwen3.5-4b-gguf,realesrgan,nope,llama.cpp-linux-x64-cpu")
    assert sel.ids == ["llama.cpp-macos-arm64", "drawthings-engine", "qwen3.5-4b-gguf", "realesrgan"]
    assert sel.unknown == ["nope"] and sel.unsupported == ["llama.cpp-linux-x64-cpu"]


# ---- a small test catalog and a fake download server ---------------------------------------
def blob(n: int, seed: int) -> bytes:
    out = bytearray()
    i = 0
    while len(out) < n:
        out += hashlib.sha256(f"{seed}-{i}".encode()).digest()
        i += 1
    return bytes(out[:n])


class FakeServer:
    """URL -> bytes; supports Range; can drop, ignore Range, redirect, block."""

    def __init__(self) -> None:
        self.files: dict[str, bytes] = {}
        self.redirects: dict[str, str] = {}
        self.requests: list[tuple[str, str | None]] = []
        self.drop_once_after: dict[str, int] = {}
        self.ignore_range = False
        self.gate: threading.Event | None = None
        self.gate_after = 0
        self.reached_gate = threading.Event()

    def handler(self, request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        rng = request.headers.get("range")
        self.requests.append((url, rng))
        if url in self.redirects:
            return httpx.Response(302, headers={"location": self.redirects[url]})
        data = self.files.get(url)
        if data is None:
            return httpx.Response(404)
        start = 0
        status = 200
        headers = {"accept-ranges": "bytes"}
        if rng and not self.ignore_range:
            start = int(rng.split("=")[1].split("-")[0])
            if start >= len(data):
                return httpx.Response(416)
            status = 206
            headers["content-range"] = f"bytes {start}-{len(data) - 1}/{len(data)}"
        body = data[start:]
        headers["content-length"] = str(len(body))
        drop = self.drop_once_after.pop(url, None)
        return httpx.Response(status, headers=headers, stream=_Stream(body, drop, self))


class _Stream(httpx.SyncByteStream):
    def __init__(self, body: bytes, drop: int | None, server: FakeServer) -> None:
        self.body, self.drop, self.server = body, drop, server

    def __iter__(self):
        sent = 0
        step = 64 * 1024
        while sent < len(self.body):
            if self.drop is not None and sent >= self.drop:
                raise httpx.ReadError("connection reset")
            gate = self.server.gate
            if gate is not None and sent >= self.server.gate_after:
                self.server.reached_gate.set()
                gate.wait(5)
            chunk = self.body[sent:sent + step]
            sent += len(chunk)
            yield chunk


def make_catalog(server: FakeServer, *, license_needed: bool = False, retired: bool = False) -> catalog_mod.Catalog:
    a, b, c = blob(300_000, 1), blob(150_000, 2), blob(10_000, 3)
    tar_bytes = io.BytesIO()
    with tarfile.open(fileobj=tar_bytes, mode="w:gz") as tar:
        # the program name this OS looks for (llama-server.exe on Windows)
        for name, content, mode in ((f"llama-b1/{SERVER_NAME}", b"#!/bin/sh\necho fake\n", 0o755),
                                    ("llama-b1/libggml.so", b"lib", 0o644)):
            info = tarfile.TarInfo(name)
            info.size = len(content)
            info.mode = mode
            tar.addfile(info, io.BytesIO(content))
    archive = tar_bytes.getvalue()
    hf = "https://huggingface.co/org/repo/resolve/0123456789abcdef0123456789abcdef01234567"
    gh = "https://github.com/ggml-org/llama.cpp/releases/download/b1/llama-b1-bin-macos-arm64.tar.gz"
    server.files.update({f"{hf}/a.gguf": a, f"{hf}/mmproj-x.gguf": b, f"{hf}/config.json": c})
    server.redirects[gh] = "https://release-assets.githubusercontent.com/asset/1"
    server.files["https://release-assets.githubusercontent.com/asset/1"] = archive
    lic = {"id": "apache-2.0", "name": "Apache License 2.0", "url": "https://www.apache.org/licenses/LICENSE-2.0",
           "requires_acceptance": False}
    research = {"id": "qwen-research", "name": "Qwen Research License", "url": "https://huggingface.co/x/LICENSE",
                "requires_acceptance": True}
    all_platforms = ["macos-arm64", "linux-x64", "windows-x64"]

    def file(name, content, url):
        return {"path": name, "url": url, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}

    data = {
        "schema": 1, "updated": "test",
        "hosts": ["huggingface.co", "github.com"],
        "redirect_hosts": [".hf.co", "release-assets.githubusercontent.com"],
        "models": [
            {"id": "tiny-gguf", "name": "Tiny", "variant": "Q4", "role": "chat", "format": "gguf", "backend": "llamacpp",
             "root": "models", "path": "Tiny-GGUF", "bundle": "optional", "requires": ["engine:llamacpp"],
             "files": [file("a.gguf", a, f"{hf}/a.gguf"), file("mmproj-x.gguf", b, f"{hf}/mmproj-x.gguf")],
             "license": research if license_needed else lic, "platforms": all_platforms,
             "min_ram_gb": 4, "recommended_ram_gb": 8, "description": {"en": "Tiny", "de": "Winzig"}, "vision": True},
            {"id": "tiny-mlx", "name": "Tiny MLX", "variant": "4-bit", "role": "helper", "roles": ["helper", "chat"],
             "format": "mlx", "backend": "mlx", "root": "models", "path": "Tiny-MLX", "bundle": "extra",
             "files": [file("config.json", c, f"{hf}/config.json")], "license": lic, "platforms": ["macos-arm64"],
             "min_ram_gb": 4, "recommended_ram_gb": 8, "description": {"en": "Tiny MLX", "de": "Winzig MLX"}},
            {"id": "llama.cpp-test", "name": "llama.cpp", "variant": "b1", "role": "engine", "format": "binary",
             "backend": "llamacpp", "root": "engine", "path": "llama.cpp/b1", "bundle": "optional",
             "provides": "engine:llamacpp",
             "engine": {"kind": "llamacpp", "build": "b1", "variant": "metal", "asset_suffix": "macos-arm64.tar.gz"},
             "files": [dict(file("llama-b1-bin-macos-arm64.tar.gz", archive, gh), unpack="tar.gz")],
             "license": lic, "platforms": all_platforms, "min_ram_gb": 0, "recommended_ram_gb": 0,
             "description": {"en": "engine", "de": "Engine"}},
        ],
    }
    if retired:
        # a model Studio no longer uses (like the MLX embedding model after 2.1.0)
        server.files[f"{hf}/old.json"] = c
        data["models"].append(
            {"id": "old-embed", "name": "Old Embed", "variant": "MLX 8-bit", "role": "embedding", "format": "mlx",
             "backend": "mlx", "root": "models", "path": "Old-Embed", "bundle": "extra", "retired": True,
             "files": [file("config.json", c, f"{hf}/old.json")], "license": lic, "platforms": ["macos-arm64"],
             "min_ram_gb": 1, "recommended_ram_gb": 1, "description": {"en": "No longer used", "de": "Nicht mehr genutzt"}})
    return parse(data)


@pytest.fixture
def server():
    return FakeServer()


def make_manager(settings, server, cat=None, hw=None, **kw):
    cat = cat or make_catalog(server)
    published: list[tuple[str, Any]] = []
    mgr = models.ModelManager(
        settings, cat=cat, detect=lambda: hw or mac(32),
        client_factory=lambda: httpx.Client(transport=httpx.MockTransport(server.handler), follow_redirects=False),
        publish=lambda event, data: published.append((event, data)),
        retry_delays=(0.0, 0.0, 0.0), **kw,
    )
    mgr.published = published
    return mgr


async def until(predicate, timeout: float = 5.0):
    for _ in range(int(timeout / 0.01)):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("timeout")


# ---- downloads -------------------------------------------------------------------------------
async def test_download_installs_engine_first_and_verifies(settings, server):
    mgr = make_manager(settings, server)
    out = mgr.download("tiny-gguf")
    assert out["queued"] == ["llama.cpp-test", "tiny-gguf"]
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-gguf"))["state"] == "installed")
    view = mgr.entry_view(mgr.cat.get("tiny-gguf"))
    assert view["install"] == "complete" and view["verified"] is True and view["job"] is None
    folder = settings.models_dir / "Tiny-GGUF"
    assert (folder / "a.gguf").read_bytes() == server.files[next(u for u in server.files if u.endswith("/a.gguf"))]
    assert not list(folder.glob("*.part"))
    # Engine: unpacked, linked, archive gone, verified
    engine = settings.engine_root / "llama.cpp"
    assert (engine / "b1" / "llama-b1" / SERVER_NAME).is_file()
    assert os.readlink(engine / "current") == "b1"
    assert not (settings.engine_root / ".downloads" / "llama-b1-bin-macos-arm64.tar.gz").exists()
    eng = mgr.entry_view(mgr.cat.get("llama.cpp-test"))
    assert eng["install"] == "complete" and eng["verified"] is True
    # Its archive is gone, so no page may offer to check it again; files that stay can be checked
    assert eng["checkable"] is False and mgr.entry_view(mgr.cat.get("tiny-gguf"))["checkable"] is True
    # Only the catalog URLs and the allowed redirect target were requested
    urls = {u for u, _ in server.requests}
    assert all(u.startswith(("https://huggingface.co/", "https://github.com/", "https://release-assets.githubusercontent.com/"))
               for u in urls)
    # Progress went out as SSE events; the state file knows the verified files
    assert any(e == "models" and d["id"] == "tiny-gguf" and d["state"] == "downloading" for e, d in mgr.published)
    state = json.loads(settings.data_path("model_state").read_text())
    assert any(k.endswith("Tiny-GGUF/a.gguf") for k in state["verified"])
    assert state["jobs"] == {}


async def test_pause_and_resume_continue_with_range(settings, server):
    mgr = make_manager(settings, server)
    server.gate = threading.Event()
    server.gate_after = 128 * 1024
    mgr.download("tiny-mlx")  # small, no engine
    mgr.download("tiny-gguf")
    await until(lambda: mgr.jobs.get("llama.cpp-test") is None or mgr.jobs["llama.cpp-test"].state == "done", 5)
    await asyncio.to_thread(server.reached_gate.wait, 5)
    await until(lambda: mgr.jobs["tiny-gguf"].state == "running")
    mgr.pause("tiny-gguf")
    server.gate.set()
    await until(lambda: mgr.jobs["tiny-gguf"].state == "paused")
    part = settings.models_dir / "Tiny-GGUF" / "a.gguf.part"
    have = part.stat().st_size
    assert 0 < have < 300_000
    view = mgr.entry_view(mgr.cat.get("tiny-gguf"))
    assert view["state"] == "paused" and view["install"] == "partial"
    # Paused survives a restart and does not start by itself
    again = make_manager(settings, server, cat=mgr.cat)
    assert again.jobs["tiny-gguf"].state == "paused" and not again.queue
    server.gate = None
    n = len(server.requests)
    again.download("tiny-gguf")
    await until(lambda: again.entry_view(again.cat.get("tiny-gguf"))["state"] == "installed")
    ranges = [r for u, r in server.requests[n:] if u.endswith("/a.gguf")]
    assert ranges[0] == f"bytes={have}-"
    assert again.entry_view(again.cat.get("tiny-gguf"))["verified"] is True


async def test_dropped_connection_resumes_and_ignored_range_restarts(settings, server):
    mgr = make_manager(settings, server)
    url = next(u for u in server.files if u.endswith("/a.gguf"))
    server.drop_once_after[url] = 100_000
    mgr.download("tiny-gguf")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-gguf"))["state"] == "installed")
    ranges = [r for u, r in server.requests if u == url]
    assert ranges[0] is None and ranges[1] is not None and ranges[1].startswith("bytes=")

    # A server that ignores Range: the file starts over and still verifies
    mgr2 = make_manager(settings, server, cat=mgr.cat)
    folder = settings.models_dir / "Tiny-MLX"
    folder.mkdir(parents=True)
    (folder / "config.json.part").write_bytes(b"x" * 100)
    server.ignore_range = True
    mgr2.download("tiny-mlx")
    await until(lambda: mgr2.entry_view(mgr2.cat.get("tiny-mlx"))["state"] == "installed")
    assert mgr2.entry_view(mgr2.cat.get("tiny-mlx"))["verified"] is True


def _fetcher(server, cat, remotes=None, delays=(0.0, 0.0, 0.0)):
    return model_download.Fetcher(
        cat, client_factory=lambda: httpx.Client(transport=httpx.MockTransport(server.handler), follow_redirects=False),
        remotes=remotes if remotes is not None else model_download.ActiveRemotes(), retry_delays=delays,
    )


def test_many_drops_with_progress_keep_the_download_going(server, tmp_path):
    """Review F2: the retry count starts over once bytes arrived since the last failure."""
    cat = make_catalog(server)
    f = next(f for f in cat.get("tiny-gguf").files if f.path == "a.gguf")
    # every answer breaks after one 64 KiB chunk: 4 drops in a row, more than the 3 retries
    drops = [1, 1, 1, 1, 1]
    real = server.handler

    def handler(request):
        if str(request.url) == f.url and drops:
            server.drop_once_after[f.url] = drops.pop(0)
        return real(request)

    server.handler = handler
    target = tmp_path / "a.gguf"
    digest = _fetcher(server, cat).fetch(f, target, model_download.Progress(total=f.size))
    assert digest == f.sha256 and not drops
    assert len([u for u, _ in server.requests if u == f.url]) == 5


def test_retryable_status_is_tried_again_and_404_is_final(server, tmp_path):
    cat = make_catalog(server)
    f = next(f for f in cat.get("tiny-gguf").files if f.path == "a.gguf")
    real = server.handler
    answers = [httpx.Response(503, headers={"retry-after": "0"}), httpx.Response(429)]

    def handler(request):
        if str(request.url) == f.url and answers:
            server.requests.append((str(request.url), request.headers.get("range")))
            return answers.pop(0)
        return real(request)

    server.handler = handler
    assert _fetcher(server, cat).fetch(f, tmp_path / "a.gguf", model_download.Progress(total=f.size)) == f.sha256
    # 503 more often than there are retries: "http" with the status
    server.handler = lambda request: httpx.Response(503)
    with pytest.raises(model_download.DownloadError) as err:
        _fetcher(server, cat).fetch(f, tmp_path / "b.gguf", model_download.Progress(total=f.size))
    assert err.value.code == "http" and err.value.info.get("status") == 503
    # 404 is not tried again
    server.requests.clear()
    server.handler = lambda request: (server.requests.append((str(request.url), None)), httpx.Response(404))[1]
    with pytest.raises(model_download.DownloadError) as err:
        _fetcher(server, cat).fetch(f, tmp_path / "c.gguf", model_download.Progress(total=f.size))
    assert err.value.code == "http" and len(server.requests) == 1


def test_every_redirect_hop_counts_as_download_traffic(server, tmp_path, monkeypatch):
    """Review F4: the first hop (github.com, 302) stays pooled during the transfer and must be known."""
    cat = make_catalog(server)
    f = cat.get("llama.cpp-test").files[0]
    monkeypatch.setattr(model_download, "_peer_host", lambda response: response.request.url.host)
    remotes = model_download.ActiveRemotes()
    server.gate = threading.Event()
    server.gate_after = 0
    seen: list[set[str]] = []
    result: list[str] = []
    t = threading.Thread(target=lambda: result.append(
        _fetcher(server, cat, remotes).fetch(f, tmp_path / "x.tar.gz", model_download.Progress(total=f.size))))
    t.start()
    try:
        assert server.reached_gate.wait(5)
        seen.append(remotes.hosts())
    finally:
        server.gate.set()
        t.join(5)
    assert seen[0] == {"github.com", "release-assets.githubusercontent.com"}
    assert result == [f.sha256] and not remotes


async def test_canceling_a_check_keeps_the_partial_download(settings, server):
    """Review F5: "Check files" on a paused download, then cancel: the .part files stay."""
    mgr = make_manager(settings, server)
    e = mgr.cat.get("tiny-gguf")
    part = mgr.dirs.target(e, e.files[0])
    part = part.with_name(part.name + ".part")
    part.parent.mkdir(parents=True, exist_ok=True)
    part.write_bytes(server.files[e.files[0].url][:50_000])
    mgr.verify("tiny-gguf")
    mgr.cancel("tiny-gguf")
    await until(lambda: "tiny-gguf" not in mgr.jobs or mgr.jobs["tiny-gguf"].state not in ("queued", "running"))
    assert part.exists() and part.stat().st_size == 50_000


@pytest.mark.parametrize("number,code", [(errno.EACCES, "not_writable"), (errno.EROFS, "not_writable"),
                                         (errno.EIO, "drive_error"), (errno.EDQUOT, "disk_full")])
async def test_a_drive_that_refuses_is_not_a_network_problem(settings, server, monkeypatch, number, code):
    tries = []

    def broken(self, f, *_args, **_kw):
        tries.append(f.url)
        raise OSError(number, "no")

    monkeypatch.setattr(model_download.Fetcher, "_transfer", broken)
    mgr = make_manager(settings, server)
    mgr.download("tiny-gguf")
    await until(lambda: mgr.jobs["tiny-gguf"].state == "failed")
    error = mgr.jobs["tiny-gguf"].error
    assert error["code"] == code and "OSError" not in error["message"]
    # Windows says the same while a virus scanner holds a file: only there Studio tries again
    if number != errno.EACCES or not model_download.platform_support.IS_WINDOWS:
        assert len(tries) == len(set(tries))


async def test_a_file_held_for_a_moment_on_windows_does_not_end_the_download(settings, server, monkeypatch):
    transfer, tries = model_download.Fetcher._transfer, []

    def held(self, f, *args, **kw):
        tries.append(f.url)
        if len(tries) == 1:
            raise OSError(errno.EACCES, "a virus scanner reads it")
        return transfer(self, f, *args, **kw)

    monkeypatch.setattr(model_download.Fetcher, "_transfer", held)
    monkeypatch.setattr(model_download.platform_support, "IS_WINDOWS", True)
    mgr = make_manager(settings, server)
    mgr.download("tiny-gguf")
    await until(lambda: mgr.jobs["tiny-gguf"].state in ("failed", "done"))
    assert mgr.jobs["tiny-gguf"].state == "done"
    monkeypatch.setattr(model_download.Fetcher, "_transfer", lambda *_a, **_k: (_ for _ in ()).throw(OSError(errno.EACCES, "no")))
    other = make_manager(settings, server)
    other.download("tiny-mlx")
    await until(lambda: other.jobs["tiny-mlx"].state == "failed")
    assert other.jobs["tiny-mlx"].error["code"] == "not_writable"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
async def test_a_read_only_models_folder_is_named(settings, server):
    mgr = make_manager(settings, server)
    settings.models_dir.mkdir(parents=True, exist_ok=True)
    settings.models_dir.chmod(0o555)
    try:
        mgr.download("tiny-gguf")
        await until(lambda: mgr.jobs["tiny-gguf"].state == "failed")
    finally:
        settings.models_dir.chmod(0o755)
    error = mgr.jobs["tiny-gguf"].error
    assert error["code"] == "not_writable" and "nicht in den Modellordner schreiben" in error["message"]


async def test_damaged_complete_file_checks_space_before_downloading_again(settings, server, monkeypatch):
    """Review F7: a complete file with the wrong content needs its full size again."""
    mgr = make_manager(settings, server)
    e = mgr.cat.get("tiny-mlx")
    target = mgr.dirs.target(e, e.files[0])
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(b"x" * e.files[0].size)  # right size, wrong content
    monkeypatch.setattr(model_download, "disk_free", lambda path: 1024)  # only the installer sees this
    mgr.download("tiny-mlx")
    await until(lambda: mgr.jobs["tiny-mlx"].state == "failed")
    assert mgr.entry_view(e)["job"]["error"]["code"] == "disk_full"
    assert target.read_bytes() == b"x" * e.files[0].size  # not moved away, nothing downloaded


async def test_checksum_mismatch_is_never_installed(settings, server):
    mgr = make_manager(settings, server)
    url = next(u for u in server.files if u.endswith("/config.json"))
    server.files[url] = b"tampered" + server.files[url][8:]
    mgr.download("tiny-mlx")
    await until(lambda: mgr.jobs["tiny-mlx"].state == "failed")
    job = mgr.entry_view(mgr.cat.get("tiny-mlx"))["job"]
    assert job["error"]["code"] == "checksum" and "config.json" in job["error"]["message"]
    folder = settings.models_dir / "Tiny-MLX"
    assert not (folder / "config.json").exists() and not (folder / "config.json.part").exists()
    # failed survives a restart as "failed", without starting
    again = make_manager(settings, server, cat=mgr.cat)
    assert again.jobs["tiny-mlx"].state == "failed" and not again.queue


async def test_redirect_outside_the_catalog_is_refused(settings, server):
    mgr = make_manager(settings, server)
    url = next(u for u in server.files if u.endswith("/config.json"))
    server.redirects[url] = "https://evil.example/steal"
    mgr.download("tiny-mlx")
    await until(lambda: mgr.jobs["tiny-mlx"].state == "failed")
    assert mgr.jobs["tiny-mlx"].error["code"] == "redirect_not_allowed"
    assert not any(u.startswith("https://evil.example") for u, _ in server.requests)
    # http downgrade is refused too
    server.redirects[url] = "http://cdn.hf.co/x"
    mgr.download("tiny-mlx")
    await until(lambda: mgr.jobs["tiny-mlx"].state == "failed")
    # an allowed CDN redirect works
    server.redirects[url] = "https://us.aws.cdn.hf.co/blob"
    server.files["https://us.aws.cdn.hf.co/blob"] = server.files[url]
    mgr.download("tiny-mlx")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-mlx"))["state"] == "installed")


async def test_license_disk_and_platform_checks(settings, server, monkeypatch):
    cat = make_catalog(server, license_needed=True)
    mgr = make_manager(settings, server, cat=cat)
    with pytest.raises(models.ModelError) as exc:
        mgr.download("tiny-gguf")
    assert exc.value.status == 409 and exc.value.code == "license_required"
    assert server.requests == []
    mgr.accept_license("tiny-gguf")
    assert mgr.entry_view(cat.get("tiny-gguf"))["license"]["accepted"] is True
    monkeypatch.setattr(models, "disk_free", lambda _p: 1000)
    with pytest.raises(models.ModelError) as exc:
        mgr.download("tiny-gguf")
    assert exc.value.status == 507 and exc.value.code == "disk_full" and exc.value.extra["free_bytes"] == 1000
    linux = make_manager(settings, server, cat=cat, hw=linux_cpu())
    with pytest.raises(models.ModelError) as exc:
        linux.download("tiny-mlx")
    assert exc.value.code == "unsupported"
    assert server.requests == []


async def test_cancel_removes_only_own_part_files(settings, server):
    mgr = make_manager(settings, server)
    folder = settings.models_dir / "Tiny-GGUF"
    folder.mkdir(parents=True)
    (folder / "a.gguf.part").write_bytes(b"x" * 10)
    (folder / "notes.txt").write_text("mine")
    assert mgr.entry_view(mgr.cat.get("tiny-gguf"))["install"] == "partial"
    mgr.cancel("tiny-gguf")
    assert not (folder / "a.gguf.part").exists() and (folder / "notes.txt").read_text() == "mine"
    assert mgr.entry_view(mgr.cat.get("tiny-gguf"))["install"] == "missing"


async def test_delete_moves_to_trash_and_updates_manifest(settings, server, _trash):
    manifest = ModelManifest(settings.manifest_file, [settings.models_dir], base=settings.home)

    class S:
        pass

    studio = S()
    studio.manifest = manifest
    mgr = make_manager(settings, server, studio=studio)
    mgr.download("tiny-mlx")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-mlx"))["state"] == "installed")
    key = mgr.key(settings.models_dir / "Tiny-MLX" / "config.json")
    assert key in manifest.entries  # recorded right after the verified download
    out = mgr.delete("tiny-mlx")
    assert not (settings.models_dir / "Tiny-MLX").exists()
    assert (_trash / "Tiny-MLX" / "config.json").is_file()
    assert out["trashed"] and key not in manifest.entries
    assert mgr.entry_view(mgr.cat.get("tiny-mlx"))["install"] == "missing"
    with pytest.raises(models.ModelError) as exc:
        mgr.delete("tiny-mlx")
    assert exc.value.code == "not_installed"


async def test_retired_model_is_only_shown_while_on_disk_and_can_only_be_removed(settings, server, _trash):
    class Service:
        def __init__(self):
            self.backend = object()
            self.loaded = True  # the knowledge model in use (llama.cpp) must not block or lose anything

    class S:
        pass

    studio = S()
    studio.einbettung = Service()
    used = studio.einbettung.backend
    # a download of it that was paused before the update is dropped, not offered again
    state_file = settings.data_path("model_state")
    state_file.parent.mkdir(parents=True, exist_ok=True)
    state_file.write_text(json.dumps({"jobs": {"old-embed": {"state": "paused"}}}), encoding="utf-8")
    cat = make_catalog(server, retired=True)
    old = cat.get("old-embed")
    assert old.retired and old.supports("macos-arm64") and not old.offered("macos-arm64")
    assert catalog_mod.select(cat, mac(32), "old-embed").retired == ["old-embed"]
    assert "old-embed" not in catalog_mod.select(cat, mac(32), "all").ids
    mgr = make_manager(settings, server, cat=cat, studio=studio)
    assert "old-embed" not in mgr.jobs and "old-embed" not in json.loads(state_file.read_text()).get("jobs", {})
    assert "old-embed" not in [m["id"] for m in mgr.list_view()["models"]]
    rec = mgr.recommendations("en")
    assert "old-embed" not in rec["presets"]["recommended"]["ids"] and "old-embed" not in [o["id"] for o in rec["extras"]]
    with pytest.raises(models.ModelError) as exc:
        mgr.download("old-embed")
    assert exc.value.status == 410 and exc.value.code == "retired" and "Old Embed" in exc.value.detail
    # an old copy on disk (a Mac install from 2.1.0): listed as retired, removable
    folder = settings.models_dir / "Old-Embed"
    folder.mkdir(parents=True)
    (folder / "config.json").write_bytes(server.files[next(u for u in server.files if u.endswith("/old.json"))])
    view = next(m for m in mgr.list_view()["models"] if m["id"] == "old-embed")
    assert view["retired"] is True and view["state"] == "installed" and view["recommended"] is False
    assert all(m["retired"] is False for m in mgr.list_view()["models"] if m["id"] != "old-embed")
    out = mgr.delete("old-embed")
    assert out["trashed"] and not folder.exists() and (_trash / "Old-Embed" / "config.json").is_file()
    assert studio.einbettung.backend is used  # the service keeps its (llama.cpp) backend
    assert "old-embed" not in [m["id"] for m in mgr.list_view()["models"]]


async def test_trash_never_overwrites(tmp_path, _trash):
    for i in range(2):
        f = tmp_path / "m.gguf"
        f.write_text(str(i))
        model_download.move_to_trash(f)
    names = sorted(p.name for p in _trash.iterdir())
    assert len(names) == 2 and "m.gguf" in names


def test_unsafe_archives_are_refused(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("../escape")
        info.size = 1
        tar.addfile(info, io.BytesIO(b"x"))
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(buf.getvalue())
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(model_download.DownloadError) as exc:
        model_download.unpack(archive, "tar.gz", dest)
    assert exc.value.code == "unsafe_archive"
    assert not (tmp_path / "escape").exists()


async def test_active_chat_model_switch_and_delete_guard(settings, server):
    calls = []

    class FakeLLMService:
        backend_id = "mlx"
        busy = False
        loaded = False

        async def set_backend(self, backend):
            calls.append(backend)

    class S:
        pass

    studio = S()
    studio.llm = FakeLLMService()
    mgr = make_manager(settings, server, studio=studio)
    with pytest.raises(models.ModelError) as exc:
        await mgr.set_active("chat", "tiny-mlx")
    assert exc.value.code == "not_installed"
    for id in ("tiny-gguf", "tiny-mlx"):
        mgr.download(id)
        await until(lambda id=id: mgr.entry_view(mgr.cat.get(id))["state"] == "installed")
    out = await mgr.set_active("chat", "tiny-mlx")
    assert out["active"]["chat"] == "tiny-mlx" and calls and calls[-1].display_name == "Tiny MLX"
    with pytest.raises(models.ModelError) as exc:
        await mgr.remove("tiny-mlx")
    assert exc.value.code == "active_model"
    # The choice is the chat model at the next start
    choice = models.chat_choice(settings, mgr.cat, models.ModelState(settings.data_path("model_state")), "macos-arm64")
    assert choice["source"] == "setting" and choice["entry"].id == "tiny-mlx"
    with pytest.raises(models.ModelError) as exc:
        await mgr.set_active("chat", "llama.cpp-test")
    assert exc.value.code == "not_chat"


async def test_the_only_chat_model_leaves_the_memory_and_goes(settings, server):
    class Chat:
        backend_id, busy, loaded = "llamacpp", False, True

        async def unload_now(self):
            self.loaded = False

        async def set_backend(self, backend):
            assert not self.loaded

    studio = type("S", (), {})()
    mgr = make_manager(settings, server, studio=studio)
    mgr.download("tiny-gguf")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-gguf"))["state"] == "installed")
    studio.llm = Chat()
    mgr.active_chat, mgr.state.active["chat"] = "tiny-gguf", "tiny-gguf"
    out = await mgr.remove("tiny-gguf")
    assert out["model"]["install"] == "missing" and mgr.active_chat is None and "chat" not in mgr.state.active
    # While it answers it stays
    mgr.download("tiny-gguf")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-gguf"))["state"] == "installed")
    mgr.active_chat, studio.llm.busy = "tiny-gguf", True
    with pytest.raises(models.ModelError) as exc:
        await mgr.remove("tiny-gguf")
    assert exc.value.code == "in_use"


async def test_shutdown_pauses_a_running_download(settings, server):
    mgr = make_manager(settings, server)
    server.gate = threading.Event()
    server.gate_after = 64 * 1024
    mgr.download("tiny-gguf")
    assert await asyncio.to_thread(server.reached_gate.wait, 5)
    # The transport can reach the gate before the downloader has written its first chunk.
    partial = settings.models_dir / "Tiny-GGUF" / "a.gguf.part"
    await until(lambda: partial.exists() and partial.stat().st_size > 0)
    task = mgr._task
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    server.gate.set()  # only now: the transfer thread must find the stop, however slow the computer is
    state = json.loads(settings.data_path("model_state").read_text())
    assert state["jobs"]["tiny-gguf"]["state"] == "paused"
    assert 0 < (settings.models_dir / "Tiny-GGUF" / "a.gguf.part").stat().st_size < 300_000


async def test_status_and_recommendations_views(settings, server):
    mgr = make_manager(settings, server)
    status = mgr.status_view()
    assert status["needs_setup"] is True and status["downloads"] == [] and status["network"] is False
    rec = mgr.recommendations("en")
    assert rec["platform"] == "macos-arm64" and rec["backend"] == "mlx"
    assert rec["presets"]["recommended"]["ids"] == ["tiny-mlx"]
    assert rec["presets"]["minimal"]["chat"] == "tiny-mlx"
    assert {o["id"] for o in rec["chat"]} == {"tiny-gguf", "tiny-mlx"}
    linux = make_manager(settings, server, cat=mgr.cat, hw=linux_nvidia())
    rec = linux.recommendations("de")
    full = rec["presets"]["recommended"]
    assert full["ids"] == ["llama.cpp-test", "tiny-gguf"]
    assert rec["chat"][0]["description"] == "Winzig"
    # The size on the screen is the download; the room for unpacking the engine counts only for the space check
    archive = mgr.cat.get("llama.cpp-test").size
    assert full["remaining_bytes"] == full["download_bytes"] == 450_000 + archive
    assert full["missing_bytes"] == full["download_bytes"] + archive * model_download.UNPACK_FACTOR
    part = settings.models_dir / "Tiny-GGUF" / "a.gguf.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(b"x" * 100_000)
    assert linux.recommendations("de")["presets"]["recommended"]["remaining_bytes"] == 350_000 + archive


async def test_downloads_run_in_the_order_of_the_clicks_each_after_its_engine(settings, server):
    """The welcome screen asks for the chat model first: the chat works while the rest still loads."""
    mgr = make_manager(settings, server)
    mgr.download("tiny-gguf")
    mgr.download("tiny-mlx")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-mlx"))["state"] == "installed" and not mgr.queue)
    await until(lambda: mgr.published[-1][1]["id"] == "tiny-mlx" and mgr.published[-1][1]["state"] == "installed")
    ready = [d["id"] for e, d in mgr.published if e == "models" and d["state"] == "installed"]
    assert list(dict.fromkeys(ready)) == ["llama.cpp-test", "tiny-gguf", "tiny-mlx"]


async def test_a_resumed_download_keeps_its_progress_while_it_waits(settings, server):
    mgr = make_manager(settings, server)
    part = settings.models_dir / "Tiny-GGUF" / "a.gguf.part"
    part.parent.mkdir(parents=True)
    part.write_bytes(b"x" * 100_000)
    mgr.download("tiny-gguf")
    waits = next(d for e, d in mgr.published if e == "models" and d["id"] == "tiny-gguf")
    assert waits["state"] == "queued" and waits["job"]["bytes_done"] == 100_000 and waits["job"]["bytes_total"] == 450_000
    mgr.cancel("tiny-gguf")


def test_the_speed_leaves_out_what_is_already_here(settings, server):
    job = models.Job(entry=make_catalog(server).get("tiny-gguf"), kind="download", state="running")
    job.progress = model_download.Progress(total=450_000, phase="check")
    for i in range(5):  # a half-loaded file is read again, much faster than the network
        job.progress.done = 60_000 * i
        job.sample(float(i))
    assert job.speed() is None
    job.progress.phase = "download"
    for i in range(5, 8):
        job.progress.done += 1000
        job.sample(float(i))
    assert job.speed() == 1000


# ---- network self-test ---------------------------------------------------------------------
async def test_netwatch_allows_started_downloads_and_samples_llama_server():
    holder = {"kind": "text"}
    seen: list[list[int]] = []
    sockets = [Socket(100, "python3.13", "TCP", "10.0.0.5:50000->18.1.2.3:443", "ESTABLISHED")]
    hosts: set[str] = set()
    nw = NetWatch(holder_kind=lambda: holder["kind"], engine_pid_file=lambda: None, own_pid=100,
                  sampler=lambda pids: seen.append(pids) or sockets, available=True,
                  extra_pids=lambda: [222], download_hosts=lambda: hosts)
    hosts.add("18.1.2.3")
    await nw.step()
    assert seen[-1] == [100, 222]
    assert nw.view()["download_active"] is True
    holder["kind"] = None
    await nw.step()
    view = nw.view()
    assert view["chat"]["clean"] is True and view["chat"]["downloads"] == 1
    # Without a started download the same connection is a finding
    hosts.clear()
    holder["kind"] = "text"
    await nw.step()
    holder["kind"] = None
    await nw.step()
    assert nw.view()["chat"]["clean"] is False


async def test_netwatch_knows_a_download_that_just_starts_or_ends():
    """Seen with a real download: the sample fell between the connection and the first answer."""
    hosts: set[str] = {"18.1.2.3"}
    sockets = [Socket(100, "python3.13", "TCP", "10.0.0.5:50000->18.1.2.3:443", "ESTABLISHED")]

    def ends_meanwhile(_pids):
        hosts.clear()
        return sockets

    def starts_meanwhile(_pids):
        threading.Timer(0.05, hosts.add, ("18.1.2.3",)).start()
        return sockets

    for sampler in (ends_meanwhile, starts_meanwhile):
        holder = {"kind": "text"}
        nw = NetWatch(holder_kind=lambda: holder["kind"], engine_pid_file=lambda: None, own_pid=100, sampler=sampler,
                      available=True, download_hosts=lambda: hosts)
        await nw.step()
        holder["kind"] = None
        await nw.step()
        assert nw.view()["chat"]["clean"] is True, sampler.__name__


def test_a_download_is_known_before_the_first_answer():
    import socket

    remotes, answer = model_download.ActiveRemotes(), threading.Event()
    with socket.create_server(("127.0.0.1", 0)) as listener:
        def serve():
            peer, _ = listener.accept()
            with peer:
                peer.recv(4096)
                answer.wait(5)
                peer.sendall(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")

        def get():
            with model_download.Peers(remotes) as peers, model_download.make_client() as client:
                client.get(f"http://127.0.0.1:{listener.getsockname()[1]}/", extensions={"trace": peers.trace})

        threads = [threading.Thread(target=serve), threading.Thread(target=get)]
        for t in threads:
            t.start()
        for _ in range(250):
            if remotes:
                break
            threading.Event().wait(0.02)
        known = remotes.hosts()
        answer.set()
        for t in threads:
            t.join(5)
    assert known == {"127.0.0.1"} and not remotes


# ---- HTTP API ----------------------------------------------------------------------------------
def test_api_models_flow(make_app, server):
    app = make_app(start_workers=False)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000),
                    headers={"X-Cloudfree-Lang": "en"}) as c:
        mgr = app.state.studio.models
        mgr.cat = make_catalog(server, license_needed=True)
        mgr.detect = lambda: mac(32)
        mgr.client_factory = lambda: httpx.Client(transport=httpx.MockTransport(server.handler))
        mgr.retry_delays = (0.0,)
        r = c.get("/api/models")
        assert r.status_code == 200
        body = r.json()
        assert body["platform"] == "macos-arm64" and {m["id"] for m in body["models"]} == {"tiny-gguf", "tiny-mlx", "llama.cpp-test"}
        tiny = next(m for m in body["models"] if m["id"] == "tiny-gguf")
        assert tiny["state"] == "not_installed" and tiny["license"]["accepted"] is False
        assert tiny["requires"] == [{"id": "llama.cpp-test", "installed": False}]
        r = c.post("/api/models/tiny-gguf/download")
        assert r.status_code == 409 and r.json()["code"] == "license_required"
        assert "Qwen Research License" in r.json()["detail"]
        r = c.post("/api/models/tiny-gguf/download", json={"accept_license": True})
        assert r.status_code == 202, r.json()
        assert r.json()["queued"] == ["llama.cpp-test", "tiny-gguf"]
        for _ in range(500):
            if c.get("/api/models/tiny-gguf").json()["state"] == "installed":
                break
            import time
            time.sleep(0.01)
        m = c.get("/api/models/tiny-gguf").json()
        assert m["state"] == "installed" and m["verified"] is True
        assert c.get("/api/status").json()["models"]["needs_setup"] is False
        assert c.get("/api/models/nope").status_code == 404
        rec = c.get("/api/models/recommendations").json()
        assert set(rec["presets"]) == {"recommended", "without_extras", "minimal"}
        assert c.post("/api/models/onboarding", json={"done": True}).json() == {"onboarding_done": True}
        r = c.post("/api/models/active", json={"role": "image", "id": "tiny-gguf"})
        assert r.status_code == 422 and r.json()["code"] == "not_image"
        r = c.post("/api/models/active", json={"role": "helper", "id": "tiny-gguf"})
        assert r.status_code == 422 and r.json()["code"] == "role_unknown"
        # Foreign origins cannot start downloads (LocalOnlyMiddleware)
        r = c.post("/api/models/tiny-mlx/download", headers={"Origin": "https://evil.example"})
        assert r.status_code == 403
        # The first chat model downloaded becomes the active one (onboarding)
        assert c.get("/api/models").json()["active"]["chat"] == "tiny-gguf"
        assert c.get("/api/status").json()["llm"]["backend"] == "llamacpp"
        # The only chat model may go; the web app asks first
        r = c.delete("/api/models/tiny-gguf")
        assert r.status_code == 200 and r.json()["model"]["install"] == "missing" and r.json()["model"]["active"] is False
        assert c.get("/api/models").json()["active"]["chat"] is None
        assert c.get("/api/status").json()["models"]["needs_setup"] is True
        r = c.delete("/api/models/llama.cpp-test")
        assert r.status_code == 200 and r.json()["model"]["install"] == "missing"


# ---- setup.sh (model_setup) -------------------------------------------------------------------
def test_setup_cli_installs_verifies_and_reports(tmp_path, server, monkeypatch, capsys):
    from studio_server import hardware, model_setup

    cat = make_catalog(server, license_needed=True)
    monkeypatch.setattr(catalog_mod, "load", lambda path=None: cat)
    monkeypatch.setattr(hardware, "detect", lambda refresh=False: mac(32))
    monkeypatch.setattr(model_download, "make_client",
                        lambda proxy=None: httpx.Client(transport=httpx.MockTransport(server.handler)))
    home = tmp_path / "newhome"
    monkeypatch.setenv("STUDIO_HOME", str(home))
    monkeypatch.delenv("STUDIO_LAYOUT", raising=False)
    monkeypatch.delenv("STUDIO_ENGINE_MODELS", raising=False)

    assert model_setup.main(["--models", "nope"]) == 2
    assert model_setup.main(["--models", "tiny-mlx", "--plan"]) == 0
    assert not home.joinpath("models").exists()  # --plan changes nothing
    # --verify without --models checks only what is installed (review R1): nothing yet = fine
    assert model_setup.main(["--verify"]) == 0
    assert "Nothing installed yet" in capsys.readouterr().out
    assert not home.joinpath("models").exists()
    # Licenses that need consent are skipped without a terminal and without --accept-licenses
    assert model_setup.main(["--models", "tiny-gguf"]) == 0
    out = capsys.readouterr().out
    assert "skipped" in out and not (home / "models" / "Tiny-GGUF" / "a.gguf").exists()
    assert model_setup.main(["--models", "tiny-gguf,tiny-mlx", "--accept-licenses"]) == 0
    # New install: English layout, engine unpacked and linked, consent recorded like in the app
    assert (home / "models" / "Tiny-GGUF" / "a.gguf").is_file() and (home / "data").is_dir()
    assert not (home / "modelle").exists() and not (home / "daten").exists()
    assert os.readlink(home / "engine" / "llama.cpp" / "current") == "b1"
    state = json.loads((home / "data" / "models.json").read_text())
    assert state["licenses"]["tiny-gguf"]["license"] == "qwen-research"
    assert "entry:llama.cpp-test" in state["verified"]
    capsys.readouterr()
    assert model_setup.main(["--verify", "--models", "none"]) == 0
    out = capsys.readouterr().out
    assert "a.gguf" in out and "config.json" in out  # installed entries are checked too
    before = (home / "data" / "models.json").read_text()
    (home / "models" / "Tiny-MLX" / "config.json").write_bytes(b"x" * 10_000)
    assert model_setup.main(["--verify", "--models", "none"]) == 1
    assert model_setup.main(["--verify"]) == 1  # the broken file is installed, so it is checked
    assert (home / "data" / "models.json").read_text() == before  # --verify writes nothing


def test_setup_cli_asks_before_a_large_download_nobody_named(tmp_path, server, monkeypatch, capsys):
    """`./setup.sh` alone means the recommended set, up to tens of GB: on a terminal it shows the size and asks once."""
    from studio_server import hardware, model_setup

    cat = make_catalog(server)
    monkeypatch.setattr(catalog_mod, "load", lambda path=None: cat)
    monkeypatch.setattr(hardware, "detect", lambda refresh=False: mac(32))
    monkeypatch.setattr(model_download, "make_client",
                        lambda proxy=None: httpx.Client(transport=httpx.MockTransport(server.handler)))
    monkeypatch.setattr(model_setup, "ASK_FROM", 1000)
    monkeypatch.delenv("STUDIO_LAYOUT", raising=False)
    monkeypatch.delenv("STUDIO_ENGINE_MODELS", raising=False)
    questions: list[str] = []

    def run(name: str, args: list[str], answer: str, terminal: bool = True) -> Path:
        monkeypatch.setenv("STUDIO_HOME", str(tmp_path / name))
        for stream in ("sys.stdin.isatty", "sys.stdout.isatty"):
            monkeypatch.setattr(stream, lambda: terminal, raising=False)
        monkeypatch.setattr("builtins.input", lambda text="": questions.append(text) or answer)
        assert model_setup.main(args) == 0
        return tmp_path / name / "models" / "Tiny-MLX" / "config.json"

    assert not run("no", [], "").exists()
    assert len(questions) == 1
    out = capsys.readouterr().out
    assert "This downloads" in out and "Nothing was downloaded" in out
    assert run("yes", [], "y").is_file() and len(questions) == 2
    # chosen by name, or nobody there to answer (an agent, CI): no question
    assert run("named", ["--models", "recommended"], "").is_file()
    assert run("agent", [], "", terminal=False).is_file()
    assert len(questions) == 2


def test_setup_cli_never_downloads_a_retired_model(tmp_path, server, monkeypatch, capsys):
    from studio_server import hardware, model_setup

    cat = make_catalog(server, retired=True)
    monkeypatch.setattr(catalog_mod, "load", lambda path=None: cat)
    monkeypatch.setattr(hardware, "detect", lambda refresh=False: mac(32))
    home = tmp_path / "newhome"
    monkeypatch.setenv("STUDIO_HOME", str(home))
    monkeypatch.delenv("STUDIO_LAYOUT", raising=False)
    monkeypatch.delenv("STUDIO_ENGINE_MODELS", raising=False)

    assert model_setup.main(["--models", "old-embed"]) == 2
    assert "no longer used by Studio" in capsys.readouterr().err
    assert not (home / "models" / "Old-Embed").exists()
    assert model_setup.main(["--list"]) == 0
    assert "old-embed" not in capsys.readouterr().out  # not on disk: not listed
    (home / "models" / "Old-Embed").mkdir(parents=True)
    (home / "models" / "Old-Embed" / "config.json").write_bytes(b"x")
    assert model_setup.main(["--list"]) == 0
    out = capsys.readouterr().out
    line = next(x for x in out.splitlines() if "old-embed" in x)
    assert line.startswith("- ") and "no longer used" in line and "move it to the Trash" in out


def test_archive_with_a_link_out_of_the_folder_is_refused(tmp_path):
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("llama/lib.so")
        info.type = tarfile.SYMTYPE
        info.linkname = "/etc/passwd"
        tar.addfile(info)
    archive = tmp_path / "a.tar.gz"
    archive.write_bytes(buf.getvalue())
    dest = tmp_path / "dest"
    dest.mkdir()
    with pytest.raises(model_download.DownloadError) as exc:
        model_download.unpack(archive, "tar.gz", dest)
    assert exc.value.code == "unsafe_archive"
