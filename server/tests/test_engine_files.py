"""llama.cpp and stable-diffusion.cpp start only with the files Studio unpacked (engine_files.py)."""
import json
import os
import subprocess

import pytest

from studio_server import engine_files, helper, llm_llamacpp, model_download, platform_support
from studio_server.embedding_llamacpp import LlamaCppEmbedder
from studio_server.engine import EngineError, EngineProgress, release_sha256
from studio_server.llm_llamacpp import SERVER_NAME, LlamaCppBackend
from test_models import FakeServer, make_catalog, make_manager, until

pytestmark = pytest.mark.anyio
ENGINE = "llama.cpp-test"


@pytest.fixture
def home(settings, monkeypatch):
    """A Studio folder that the server itself uses too, in Standard."""
    monkeypatch.setenv("STUDIO_HOME", str(settings.home))
    monkeypatch.delenv("STUDIO_LLAMA_SERVER", raising=False)
    monkeypatch.delenv("STUDIO_MODE", raising=False)
    return settings


def program(home, build="b1"):
    return home.engine_root / "llama.cpp" / build / "llama-b1" / SERVER_NAME


def build(home, name, content=b"#!/bin/sh\necho fake\n"):
    path = program(home, name)
    path.parent.mkdir(parents=True)
    path.write_bytes(content)
    path.chmod(0o755)
    return path


def noted():
    return json.loads((platform_support.supervisor_dir() / "engines.json").read_text(encoding="utf-8"))


def lock(monkeypatch, on=True):
    monkeypatch.setenv("STUDIO_MODE", "offline" if on else "standard")
    monkeypatch.setattr(engine_files, "_unsaved", {})  # another process


async def installed(home):
    manager = make_manager(home, FakeServer())
    manager.download(ENGINE)
    await until(lambda: manager.entry_view(manager.cat.get(ENGINE))["state"] == "installed")
    return manager


@pytest.fixture
def no_start(monkeypatch):
    """No program starts; the list shows which would have been."""
    calls = []

    def popen(argv, **_):
        calls.append(argv[0])
        raise OSError("no process in this test")

    monkeypatch.setattr(subprocess, "Popen", popen)
    return calls


async def test_an_engine_changed_after_the_install_does_not_start(home, no_start, monkeypatch, tmp_path):
    manager = await installed(home)
    binary, model = program(home), tmp_path / "m.gguf"
    model.write_bytes(b"GGUF")
    library = binary.with_name("libggml.so")
    embedder = LlamaCppEmbedder(tmp_path, server_bin=binary, run_dir=tmp_path)
    backend = LlamaCppBackend(model, server_bin=binary, run_dir=tmp_path)
    with pytest.raises(OSError, match="no process"):
        backend._start(model, 1, None)
    assert no_start == [str(binary)]
    library.write_bytes(b"LIB")  # same size
    assert manager.entry_verified(manager.cat.get(ENGINE))  # the state inside the Studio folder says nothing
    for offline in (False, True):
        lock(monkeypatch, offline)
        with pytest.raises(PermissionError, match="llama.cpp b1"):
            backend._start(model, 1, None)
        with pytest.raises(helper.HelperError, match="Papierkorb"):
            embedder._start(binary, model, 1)
    assert len(no_start) == 1
    lock(monkeypatch, False)
    library.write_bytes(b"lib")
    engine_files.verify(binary)
    (binary.parent / "libextra.so").write_bytes(b"x")
    with pytest.raises(PermissionError):
        engine_files.verify(binary)


async def test_the_way_out_of_the_message_works(home, monkeypatch):
    manager = await installed(home)
    binary = program(home)
    binary.write_bytes(b"other")
    with pytest.raises(PermissionError):
        engine_files.verify(binary)
    monkeypatch.setattr("studio_server.models.move_to_trash", lambda path: model_download.shutil.rmtree(path))
    manager.delete(ENGINE)
    manager.download(ENGINE)
    await until(lambda: manager.entry_view(manager.cat.get(ENGINE))["state"] == "installed")
    engine_files.verify(binary)


def test_an_update_keeps_the_engines_that_are_there_and_nothing_later(home, monkeypatch):
    old = build(home, "b1")
    engine_files.adopt(home.engine_root)
    engine_files.verify(old)
    assert list(noted()["builds"]) == [str(home.engine_root / "llama.cpp" / "b1")]
    # Something a locked server put there, also through the link and as a folder of that name
    new = build(home, "b2")
    current = home.engine_root / "llama.cpp" / "current"
    with pytest.raises(PermissionError):
        engine_files.verify(new)
    os.symlink("b1", current)
    engine_files.verify(current / "llama-b1" / SERVER_NAME)
    current.unlink()
    os.symlink("b2", current)
    with pytest.raises(PermissionError):
        engine_files.verify(current / "llama-b1" / SERVER_NAME)
    engine_files.adopt(home.engine_root)  # the next start of the server
    with pytest.raises(PermissionError):
        engine_files.verify(new)


def test_an_empty_engine_folder_is_noted_too(home, monkeypatch):
    engine_files.adopt(home.engine_root)
    lock(monkeypatch)
    planted = build(home, "b1")
    for offline in (True, False):
        lock(monkeypatch, offline)
        with pytest.raises(PermissionError):
            engine_files.verify(planted)


def test_offline_reads_the_list_and_never_writes_it(home, monkeypatch):
    lock(monkeypatch)
    binary = build(home, "b1")
    engine_files.adopt(home.engine_root)
    engine_files.verify(binary)  # no list yet: Windows hides it from the container, too
    assert not platform_support.supervisor_dir().exists()
    lock(monkeypatch, False)
    engine_files.adopt(home.engine_root)
    lock(monkeypatch)
    engine_files.verify(binary)
    with pytest.raises(PermissionError):  # Offline cannot download, so this one is not from Studio
        engine_files.verify(build(home, "b2"))


async def test_the_first_list_compares_with_an_archive_that_is_still_there(home, monkeypatch):
    server = FakeServer()
    cat = make_catalog(server)
    manager = make_manager(home, server, cat)
    entry = cat.get(ENGINE)
    archive = manager.dirs.target(entry, entry.files[0])
    archive.parent.mkdir(parents=True)
    archive.write_bytes(next(data for url, data in server.files.items() if "release-assets" in url))
    folder = manager.dirs.install_dir(entry)
    folder.mkdir(parents=True)
    model_download.unpack(archive, "tar.gz", folder)
    program(home).write_bytes(b"changed before the update")
    engine_files.adopt(home.engine_root, cat.entries, manager.dirs)
    with pytest.raises(PermissionError):
        engine_files.verify(program(home))
    program(home).write_bytes(b"#!/bin/sh\necho fake\n")
    engine_files.verify(program(home))
    assert not list(folder.parent.glob(".check-*"))


def test_a_folder_that_cannot_be_written_stops_nothing(home, monkeypatch, tmp_path):
    binary = build(home, "b1")
    (tmp_path / "file").write_text("")
    monkeypatch.setattr(platform_support, "supervisor_dir", lambda: tmp_path / "file" / "own")
    engine_files.adopt(home.engine_root)
    engine_files.verify(binary)
    binary.write_bytes(b"changed while Studio runs")
    with pytest.raises(PermissionError):
        engine_files.verify(binary)


def test_a_damaged_list_approves_nothing(home):
    binary = build(home, "b1")
    engine_files.adopt(home.engine_root)
    (platform_support.supervisor_dir() / "engines.json").write_text("{")
    with pytest.raises(PermissionError):
        engine_files.verify(binary)


def test_a_program_the_person_named_is_their_choice(home, tmp_path):
    engine_files.adopt(home.engine_root)
    engine_files.verify(tmp_path / "bin" / SERVER_NAME)


async def test_the_image_engine_says_why_it_does_not_start(home, fake_engine, tmp_path):
    engine_files.adopt(home.engine_root)
    engine = fake_engine.make(tmp_path / "work")
    engine.binary = build(home, "b1")
    engine.offline_problem = lambda argv: None
    with pytest.raises(EngineError, match="llama.cpp b1"):
        await engine._run([str(engine.binary)], tmp_path, tmp_path / "x.png", EngineProgress(4, 512, 512, 0), None, None)


async def test_the_server_notes_the_engines_when_it_starts(home):
    import asyncio

    build(home, "b1")
    task = asyncio.create_task(make_manager(home, FakeServer()).run())
    await until(lambda: (platform_support.supervisor_dir() / "engines.json").exists())
    task.cancel()
    assert len(noted()["builds"]) == 1


@pytest.mark.parametrize("system", ["macos", "windows", "linux"])
def test_the_folder_is_the_one_of_the_supervisor(monkeypatch, tmp_path, system):
    monkeypatch.undo()
    with platform_support.simulate_os(system):
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path))
        if system == "linux" and os.name == "nt":
            pytest.skip("no pwd on Windows")
        place = platform_support.supervisor_dir().as_posix()
    assert place.endswith({"macos": "Library/Application Support/Cloudfree Studio Enterprise",
                           "windows": "Cloudfree Studio Enterprise",
                           "linux": ".local/share/cloudfree-studio-enterprise"}[system])


def test_engines_keep_the_shader_caches_of_the_mode(monkeypatch, tmp_path):
    from studio_server.image_sdcpp import SdCppEngine

    monkeypatch.setenv("XDG_CACHE_HOME", "/vault/cache")
    monkeypatch.setenv("__GL_SHADER_DISK_CACHE_PATH", "/vault/cache")
    backend = SdCppEngine.__new__(SdCppEngine)
    backend.binary = tmp_path / "sd-cli"
    for env in (llm_llamacpp.child_env(tmp_path / SERVER_NAME, "key"), backend.environment()):
        assert env["XDG_CACHE_HOME"] == env["__GL_SHADER_DISK_CACHE_PATH"] == "/vault/cache"


def test_a_released_version_of_draw_things_keeps_its_checksum(home, monkeypatch):
    root = home.engine_root
    root.mkdir(parents=True, exist_ok=True)

    def listed(checksum):
        (root / "freigaben.json").write_text(json.dumps({"v99": {"sha256": checksum}}), encoding="utf-8")

    listed("a" * 64)
    assert release_sha256(root, "v99") == "a" * 64  # an installation from before the list
    engine_files.adopt(root)
    assert noted()["released"] == {str(root): {"v99": "a" * 64}}
    lock(monkeypatch)
    listed("b" * 64)  # a locked server can write here
    assert release_sha256(root, "v99") == "a" * 64
    lock(monkeypatch, on=False)
    assert release_sha256(root, "v99") == "a" * 64
    engine_files.release(root, "v99", "b" * 64)  # the person checked it again
    assert release_sha256(root, "v99") == "b" * 64
    (root / "freigaben.json").write_text(json.dumps({"v100": {"sha256": "c" * 64}}), encoding="utf-8")
    assert release_sha256(root, "v100") is None  # a version that appears by itself is not released
