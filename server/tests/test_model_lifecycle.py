# ruff: noqa: F811 - fixtures from test_models are imported and used as arguments
"""What happens to a model after it arrived: usable at once, checked in the background, in use,
removable again. No engine and no weights: services get fake backends, files are a few bytes."""

from __future__ import annotations

import asyncio
import contextlib
import errno
import hashlib
import json
import os
import shutil
import struct
import sys
import threading
import time
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import wait_for
from studio_server import catalog, compatibility, hardware, hub, model_setup, models, platform_support
from studio_server.workbench import Holder
from test_models import _trash, linux_cpu, linux_nvidia, mac, make_catalog, make_manager, server, until, windows_amd  # noqa: F401

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("on_mac")]  # MLX and Draw Things
SHA = "f" * 40


def gguf(architecture: str = "llama", tensors: int = 1) -> bytes:
    key, value = b"general.architecture", architecture.encode()
    return (b"GGUF" + struct.pack("<IQQQ", 3, tensors, 1, len(key)) + key
            + struct.pack("<IQ", 8, len(value)) + value)


def small(entry: catalog.Entry) -> tuple[catalog.Entry, dict[str, bytes]]:
    """The real catalog entry with files of a few bytes."""
    data, files = {}, []
    for f in entry.files:
        if f.path.endswith(".gguf"):
            body = gguf()
        elif f.path.endswith("config.json"):
            body = b'{"model_type": "qwen3"}'
        elif f.path.endswith(".safetensors"):
            header = json.dumps({"w": {"dtype": "U8", "shape": [1], "data_offsets": [0, 1]}}).encode()
            body = struct.pack("<Q", len(header)) + header + b"x"
        elif f.path.endswith(".ckpt"):
            body = b"SQLite format 3\x00"
        else:
            body = b"{}"
        data[f.path] = body
        files.append(replace(f, size=len(body), sha256=hashlib.sha256(body).hexdigest()))
    return replace(entry, files=tuple(files)), data


def shrink(manager, *ids: str) -> dict[str, dict[str, bytes]]:
    """Give the manager small versions of these entries. Returns the file contents."""
    contents, entries = {}, {}
    for eid in ids:
        entries[eid], contents[eid] = small(manager.cat.get(eid))
    manager.cat = replace(manager.cat, entries=tuple(entries.get(e.id, e) for e in manager.cat.entries))
    manager.detect = lambda: mac(32)
    return contents


def install(manager, eid: str, contents: dict[str, bytes]) -> catalog.Entry:
    e = manager.cat.get(eid)
    for f in e.files:
        path = manager.dirs.target(e, f)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(contents[f.path])
        manager.record_verified(path, f.sha256)
    manager.state.save()
    manager._needs_setup = None
    return e


@pytest.fixture
def quiet_probe(monkeypatch):
    """No real check of a model in its own process."""
    async def nothing(manager, entry):
        return None

    monkeypatch.setattr(compatibility, "run_probe", nothing)


# ---- setup.sh --list, --plan, --verify --------------------------------------------------------
def test_every_role_has_a_label():
    assert set(catalog.ROLES) <= set(model_setup.ROLE_LABEL)
    assert {r for e in catalog.load().entries for r in e.roles} <= set(model_setup.ROLE_LABEL)


@pytest.mark.parametrize("machine", [mac(16), mac(32), linux_nvidia(), linux_cpu(), windows_amd()],
                         ids=lambda m: f"{m.os}-{m.ram_bytes >> 30}")
def test_setup_lists_plans_and_verifies_the_real_catalog_everywhere(machine, tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(hardware, "detect", lambda refresh=False: machine)
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "home"))
    monkeypatch.delenv("STUDIO_LAYOUT", raising=False)
    monkeypatch.delenv("STUDIO_ENGINE_MODELS", raising=False)
    assert model_setup.main(["--list"]) == 0
    listed = capsys.readouterr().out
    key = catalog.platform_key(machine)
    offered = [e for e in catalog.load().entries if e.supports(key) and not e.retired]
    assert all(e.id in listed for e in offered)
    everything = ",".join(e.id for e in offered if not e.is_engine)
    assert model_setup.main(["--models", everything, "--plan"]) == 0
    assert model_setup.main(["--verify"]) == 0
    # With files on disk, --verify names the role of every kind of entry as well
    for e in offered:
        if not e.is_engine and not e.is_archive:
            folder = tmp_path / "home" / "models" / e.path
            folder.mkdir(parents=True, exist_ok=True)
    assert model_setup.main(["--models", everything, "--verify"]) in (0, 1)
    assert not (tmp_path / "home" / "data" / "models.json").exists()


# ---- licenses in the catalog ------------------------------------------------------------------
def test_setup_names_every_license_before_it_is_accepted(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "home"))
    monkeypatch.setattr(hardware, "detect", lambda: mac(32))
    assert model_setup.main(["--list"]) == 0
    listed = {line[2:].split()[0]: line for line in capsys.readouterr().out.splitlines() if "fit=" in line}
    for e in catalog.load().entries:
        if e.id in listed:
            assert ("needs consent" in listed[e.id]) is bool(e.license.get("requires_acceptance")), e.id
    assert model_setup.main(["--plan", "--models", "wav2lip-96,qwen3.5-4b-mlx"]) == 0
    out = capsys.readouterr().out
    license_ = catalog.load().get("wav2lip-96").license
    assert f"needs consent: wav2lip-96: {license_['name']} (limits the use" in out and license_["url"] in out
    assert "needs consent: qwen3.5-4b-mlx" not in out
    assert not (tmp_path / "home" / "data" / "models.json").exists()


def test_licenses_say_what_a_person_accepts():
    for e in catalog.load().entries:
        name, url = e.license["name"], e.license["url"]
        assert url.startswith("https://"), e.id
        if e.id.startswith("piper-"):
            assert "GPL-3.0" in name and any("espeak-ng" in m["url"] for m in e.license["more"]), e.id
        if any(word in name.lower() for word in ("nc", "research", "noncommercial", "non-commercial", "openrail")):
            assert e.license.get("restricted") is True, (e.id, name)
        if not e.license.get("restricted"):
            assert any(word in name.lower() for word in ("apache", "mit", "bsd", "cc0", "cc by 4.0", "general public license")), (e.id, name)
    turns = catalog.load().get("speaker-turns").license
    assert "MIT" in turns["name"] and "Apache-2.0" in turns["name"] and "3D-Speaker" in turns["more"][0]["url"]


# ---- usable without a restart -----------------------------------------------------------------
@pytest.mark.parametrize("eid, service", [
    ("qwen3.5-4b-mlx", "helper"), ("whisper-large-v3-turbo-mlx", "diktat"),
    ("qwen3-embedding-0.6b-gguf", "einbettung"), ("qwen3.6-35b-a3b-mlx", "llm")])
def test_imported_model_works_without_restart(client, monkeypatch, quiet_probe, eid, service):
    studio = client.app.state.studio
    manager = studio.models
    contents = shrink(manager, eid)[eid]
    monkeypatch.setattr(manager, "_embed_backend", lambda folder: SimpleNamespace(model_dir=folder, loaded=False, backend_id="x"))
    if service != "llm":
        getattr(studio, service).backend = None
    e = manager.cat.get(eid)
    chat = "chat" in e.roles
    assert client.get("/api/status").json()["models"]["needs_setup"] is True
    manager.accept_license(eid)
    for index, f in enumerate(e.files):
        r = client.post(f"/api/models/import/{eid}/{index}", content=contents[f.path])
        assert r.status_code == 200, r.text
    wait_for(lambda: client.get(f"/api/models/{eid}").json()["state"] == "installed")
    wait_for(lambda: eid not in manager.jobs or manager.jobs[eid].state == "done")
    folder = manager.dirs.install_dir(e)
    if service == "llm":
        wait_for(lambda: manager.active_chat == eid)
        assert studio.llm.backend.model_dir == folder
    else:
        wait_for(lambda: getattr(studio, service).backend is not None)
        assert studio.__dict__[service].backend.model_dir == folder
    status = client.get("/api/status").json()["models"]
    assert status["needs_setup"] is not chat
    assert status["choose_chat"] is False
    if chat:  # also the small model with two roles: a restart would use it for the chat
        wait_for(lambda: manager.active_chat == eid)
        assert studio.llm.backend.model_dir == folder and "chat" not in manager.state.active


def test_import_errors_are_told_apart_and_leave_nothing(client, monkeypatch):
    manager = client.app.state.studio.models
    data = b"fixture-data" * 1000
    model = hub.Artifact(repo="testing/local", revision=SHA, license="TEST", size=len(data),
                         sha256=hashlib.sha256(data).hexdigest(), filename="tiny.gguf")
    uid = hub.register_model(manager, model)
    manager.detect = lambda: mac(32)
    manager.accept_license(uid)
    path = f"/api/models/import/{uid}/0"
    folder = manager.dirs.install_dir(manager.cat.get(uid))
    real = os.link
    for number, status, code, words in ((errno.ENOSPC, 507, "disk_full", "voll"),
                                        (errno.EACCES, 500, "import_failed", "nicht in den Modellordner schreiben"),
                                        (errno.EROFS, 500, "import_failed", "schreibgeschützt"),
                                        (errno.EIO, 500, "import_failed", "meldet einen Fehler")):
        def broken(*_, number=number):
            raise OSError(number, os.strerror(number))
        monkeypatch.setattr("studio_server.models.os.link", broken)
        r = client.post(path, content=data)
        assert (r.status_code, r.json()["code"]) == (status, code) and words in r.json()["detail"]
        assert not list(folder.rglob("*")) and uid not in manager.jobs

    def cancel(*_):
        with pytest.raises(models.ModelError):
            manager.pause(uid)  # a pause would throw the upload away
        manager.cancel(uid)
        raise OSError(errno.ENOTSUP, "no links")  # goes on with the copy, which notices the cancel

    monkeypatch.setattr("studio_server.models.os.link", cancel)
    r = client.post(path, content=data)
    assert (r.status_code, r.json()["code"]) == (409, "import_canceled")
    assert not list(folder.rglob("*")) and uid not in manager.jobs
    assert client.post(path, content=b"x" * len(data)).json()["code"] == "invalid_component"
    monkeypatch.setattr("studio_server.models.os.link", real)
    assert client.post(path, content=data).status_code == 200


# ---- check in the background ------------------------------------------------------------------
async def test_a_slow_check_holds_up_neither_activation_nor_the_next_download(settings, server, monkeypatch):
    started, release = asyncio.Event(), asyncio.Event()
    checked = []

    async def slow(manager, entry):
        checked.append(entry.id)
        started.set()
        await release.wait()

    async def fine(manager, entry):
        return True, "llama"

    monkeypatch.setattr(compatibility, "run_probe", slow)
    monkeypatch.setattr(compatibility, "check_files", fine)
    attached = []
    mgr = make_manager(settings, server)
    monkeypatch.setattr(mgr, "_attach", lambda e: attached.append(e.id))
    mgr.download("tiny-gguf")
    await asyncio.wait_for(started.wait(), 5)
    assert "tiny-gguf" in attached
    mgr.download("tiny-mlx")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-mlx"))["state"] == "installed")
    await until(lambda: "tiny-mlx" in attached)
    assert checked == ["tiny-gguf"]  # one check at a time
    release.set()
    await until(lambda: checked == ["tiny-gguf", "tiny-mlx"])


async def test_check_ends_with_the_server_and_before_the_files_go(settings, server, monkeypatch):
    running = []

    async def endless(manager, entry):
        running.append(entry.id)
        try:
            await asyncio.sleep(60)
        finally:
            running.remove(entry.id)

    async def fine(manager, entry):
        return True, "llama"

    monkeypatch.setattr(compatibility, "run_probe", endless)
    monkeypatch.setattr(compatibility, "check_files", fine)
    mgr = make_manager(settings, server)
    mgr.download("tiny-mlx")
    await until(lambda: running == ["tiny-mlx"])
    await mgr.stop_probes(mgr.cat.get("tiny-gguf"))
    assert running == ["tiny-mlx"]  # another model: its check goes on
    await mgr.stop_probes(mgr.cat.get("tiny-mlx"))
    assert running == []
    assert mgr.delete("tiny-mlx")["model"]["install"] == "missing"
    mgr.download("tiny-mlx")
    await until(lambda: running == ["tiny-mlx"])
    mgr._task.cancel()
    await asyncio.gather(mgr._task, return_exceptions=True)
    assert running == []


@pytest.fixture
def probe_app(client, monkeypatch):
    """A verified chat model whose check is a process that sleeps."""
    if sys.platform == "win32":
        pytest.skip("process groups differ")
    studio = client.app.state.studio
    manager = studio.models
    contents = shrink(manager, "qwen3.5-2b-gguf")["qwen3.5-2b-gguf"]
    e = install(manager, "qwen3.5-2b-gguf", contents)
    manager.accept_license(e.id)
    monkeypatch.setattr(catalog, "engine_for", lambda *a, **k: None)
    e = replace(e, requires=())
    real = asyncio.create_subprocess_exec
    procs = []

    async def sleeper(*argv, **kw):
        proc = await real(sys.executable, "-c", "import time; time.sleep(60)", **kw)
        procs.append(proc)
        return proc

    monkeypatch.setattr(compatibility.asyncio, "create_subprocess_exec", sleeper)
    return SimpleNamespace(client=client, studio=studio, manager=manager, entry=e, procs=procs)


@pytest.mark.parametrize("how", ["chat", "try"])
def test_check_gives_way_to_the_person(probe_app, how):
    p = probe_app
    bench = p.studio.workbench

    async def scenario():
        task = asyncio.create_task(compatibility.run_probe(p.manager, p.entry))
        await until(lambda: bool(p.procs))
        assert bench.holder.label == p.entry.name
        start = time.monotonic()
        mine = Holder("text", "Chat")
        if how == "chat":
            await bench.acquire(mine)
        else:
            assert bench.try_acquire(mine)
        assert time.monotonic() - start < 1  # the person does not wait for the check
        await asyncio.wait_for(task, 10)
        assert bench.holder is mine  # the check released nothing that is not its own
        bench.release()
        assert p.procs[0].returncode is not None

    p.client.portal.call(scenario)
    assert p.manager.state.probes[p.entry.id]["result"] == "deferred"


def test_check_that_does_not_listen_is_gone_with_its_server_at_once(probe_app, tmp_path, monkeypatch):
    """The next holder loads its model right away: no memory of the check may be left by then."""
    server = [sys.executable, "-c", "import signal, time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)"]
    note = tmp_path / "pid"
    # What smoke() does for a GGUF model, with a server that ignores the polite request
    check = ("import signal, subprocess, sys, time\n"
             "from pathlib import Path\n"
             "from studio_server import compatibility, llm_backends, platform_support\n"
             "class Model:\n"
             "    def load(self):\n"
             f"        p = subprocess.Popen({server!r}, **platform_support.popen_group_kwargs())\n"
             "        time.sleep(0.5)\n"
             f"        Path({str(note)!r}).write_text(str(p.pid))\n"
             "        time.sleep(60)\n"
             "    def unload(self): time.sleep(60)\n"
             "llm_backends.create_llm_backend = lambda *a, **k: Model()\n"
             f"sys.argv = ['x', 'chat', 'gguf', '/x', '/x', {str(tmp_path)!r}]\n"
             "compatibility.smoke()\n")
    p = probe_app
    monkeypatch.setattr(compatibility.asyncio, "create_subprocess_exec",
                        lambda *argv, **kw: asyncio.subprocess.create_subprocess_exec(sys.executable, "-c", check, **kw))

    async def scenario():
        task = asyncio.create_task(compatibility.run_probe(p.manager, p.entry))
        await until(note.exists, 20)
        await asyncio.sleep(0.1)
        assert p.studio.workbench.try_acquire(Holder("text", "Chat"))
        await asyncio.wait_for(task, 1)
        await until(lambda: not platform_support.pid_alive(int(note.read_text())), 1)
        p.studio.workbench.release()

    p.client.portal.call(scenario)


# ---- files ------------------------------------------------------------------------------------
def test_split_model_may_start_with_a_file_without_tensors():
    import io
    empty = gguf(tensors=0)
    assert compatibility.gguf_architecture(io.BytesIO(empty), True) == "llama"
    with pytest.raises(ValueError):
        compatibility.gguf_architecture(io.BytesIO(empty))


def test_catalog_model_on_another_drive_is_not_invalid(client, tmp_path):
    manager = client.app.state.studio.models
    contents = shrink(manager, "qwen3.5-4b-mlx")["qwen3.5-4b-mlx"]
    e = install(manager, "qwen3.5-4b-mlx", contents)
    path = manager.dirs.target(e, e.files[0])
    elsewhere = tmp_path / "drive" / path.name
    elsewhere.parent.mkdir()
    path.rename(elsewhere)
    path.symlink_to(elsewhere)
    compatibility.inspect_files(manager, e)
    with pytest.raises(ValueError):  # a community model never is a link
        compatibility.inspect_files(manager, replace(e, id="hf-x"))


def test_file_that_is_no_chat_model_is_refused(client, monkeypatch):
    info = {"sha": SHA, "cardData": {"license": "mit"}, "gguf": {"architecture": "clip"},
            "siblings": [{"rfilename": "model.gguf", "size": 100, "lfs": {"sha256": "b" * 64}}]}
    monkeypatch.setattr(hub, "fetch", lambda path, **kw: info)
    for fmt in ("gguf", "auto"):
        r = client.post("/api/models/hub/search", json={"query": "demo/clip", "format": fmt}).json()
        assert r["files"] == [] and r["issue"] == "not_chat"
    for arch in ("llama", "qwen3", "gemma3"):
        info["gguf"]["architecture"] = arch
        assert client.post("/api/models/hub/search", json={"query": "demo/x"}).json()["files"], arch
    # The architecture is only known from the file: the check after the download notices it
    manager = client.app.state.studio.models
    manager.detect = lambda: mac(32)
    data = gguf("bert")
    uid = hub.register_model(manager, hub.Artifact(
        repo="demo/x", revision=SHA, license="mit", size=len(data), sha256=hashlib.sha256(data).hexdigest(), filename="x.gguf"))
    e = manager.cat.get(uid)
    manager.accept_license(uid)
    install(manager, uid, {e.files[0].path: data})
    e = replace(e, requires=())  # the engine is installed
    manager.cat = replace(manager.cat, entries=tuple(e if x.id == uid else x for x in manager.cat.entries))
    client.portal.call(compatibility.check_files, manager, e)
    assert manager.state.probes[uid]["result"] == "invalid"
    r = client.post("/api/models/active", json={"role": "chat", "id": uid}, headers={"X-Cloudfree-Lang": "en"})
    assert r.status_code == 409 and r.json()["code"] == "invalid_files"
    assert "not installed" not in r.json()["detail"]


async def test_changed_file_is_replaced_by_a_new_download(settings, server, monkeypatch):
    """The check found a wrong file; "Download again" has to replace it, not to call it verified."""
    from studio_server.integrity import ModelManifest

    async def nothing(manager, entry):
        return True, None

    monkeypatch.setattr(compatibility, "run_probe", nothing)
    monkeypatch.setattr(compatibility, "check_files", nothing)
    manifest = ModelManifest(settings.data_dir / "manifest.json", [settings.models_dir], base=settings.home)
    mgr = make_manager(settings, server, studio=SimpleNamespace(manifest=manifest))
    mgr.download("tiny-mlx")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-mlx"))["state"] == "installed")
    e = mgr.cat.get("tiny-mlx")
    path = mgr.dirs.target(e, e.files[0])
    before, good = path.stat(), path.read_bytes()
    path.write_bytes(bytes([good[0] ^ 1]) + good[1:])  # one byte, same size, same time
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    await until(lambda: "tiny-mlx" not in mgr.queue)
    mgr.verify("tiny-mlx")
    await until(lambda: mgr.jobs["tiny-mlx"].state == "failed")
    assert mgr.jobs["tiny-mlx"].error["code"] == "verify_failed"
    assert not mgr.entry_verified(e) and manifest.problems  # the app tells the person as well
    assert mgr.download("tiny-mlx")["queued"] == ["tiny-mlx"]
    await until(lambda: mgr.entry_view(e)["state"] == "installed")
    assert path.read_bytes() == good and mgr.entry_verified(e) and not manifest.problems


async def test_damage_found_by_the_security_check_can_be_repaired(settings, server, monkeypatch):
    from studio_server.integrity import ModelManifest

    async def nothing(manager, entry):
        return True, None

    monkeypatch.setattr(compatibility, "run_probe", nothing)
    monkeypatch.setattr(compatibility, "check_files", nothing)
    manifest = ModelManifest(settings.data_dir / "manifest.json", [settings.models_dir], base=settings.home)
    mgr = make_manager(settings, server, studio=SimpleNamespace(manifest=manifest))
    mgr.download("tiny-mlx")
    await until(lambda: mgr.entry_view(mgr.cat.get("tiny-mlx"))["state"] == "installed")
    e = mgr.cat.get("tiny-mlx")
    path = mgr.dirs.target(e, e.files[0])
    before, good = path.stat(), path.read_bytes()
    path.write_bytes(bytes([good[0] ^ 1]) + good[1:])
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    manifest.request_full_check()
    manifest._hash_pending()
    assert manifest.problems and mgr.entry_view(e)["verified"] is False
    assert mgr.download("tiny-mlx")["queued"] == ["tiny-mlx"]
    await until(lambda: mgr.entry_view(e)["verified"])
    assert path.read_bytes() == good and not manifest.problems


def test_no_false_alarm_after_an_installation_and_a_restart(settings, server):
    from studio_server.integrity import ModelManifest

    def start():
        return ModelManifest(settings.data_dir / "manifest.json",
                             [settings.engine_models_dir, settings.models_dir], base=settings.home)

    manifest = start()
    mgr = make_manager(settings, server, cat=catalog.load(), studio=SimpleNamespace(manifest=manifest))
    ids = ("qwen3.6-35b-a3b-mlx", "whisper-large-v3-turbo-mlx", "piper-thorsten")
    contents = shrink(mgr, *ids)
    for eid in ids:
        install(mgr, eid, contents[eid])
    engine = settings.engine_root / "llama" / "llama-server"
    engine.parent.mkdir(parents=True)
    engine.write_bytes(b"engine")
    mgr.record_verified(engine, SHA)
    # 2.2.0 left such a record behind: it must not stay a "missing file" for ever
    saved = json.loads(manifest.manifest_file.read_text())
    saved["files"]["engine/old/llama-server"] = next(iter(saved["files"].values()))
    manifest.manifest_file.write_text(json.dumps(saved))

    manifest = start()
    manifest.quick_check()
    assert manifest.problems == {} and not any("llama-server" in key for key in manifest.entries)
    archive = next(p for p in settings.models_dir.rglob("*.bz2"))
    before = archive.stat()
    archive.write_bytes(b"[]")
    os.utime(archive, ns=(before.st_atime_ns, before.st_mtime_ns))
    config = next(p for p in settings.models_dir.rglob("config.json"))
    config.unlink()
    manifest.request_full_check()
    manifest._hash_pending()
    assert manifest.problems == {manifest._key(archive): "checksum", manifest._key(config): "missing"}


def test_records_from_two_threads_are_saved_whole(settings, server):
    from studio_server.integrity import ModelManifest

    manifest = ModelManifest(settings.data_dir / "manifest.json", [settings.models_dir], base=settings.home)
    mgr = make_manager(settings, server, studio=SimpleNamespace(manifest=manifest))
    settings.models_dir.mkdir(parents=True, exist_ok=True)
    paths = [settings.models_dir / f"{n}.gguf" for n in range(120)]
    for p in paths:
        p.write_bytes(b"x")
    failed: list[BaseException] = []

    def work(call, items):
        try:
            for item in items:
                call(item)
        except BaseException as exc:  # noqa: BLE001
            failed.append(exc)

    def read(_):
        if manifest.manifest_file.exists():
            with contextlib.suppress(PermissionError):  # Windows: it is just being replaced
                json.loads(manifest.manifest_file.read_text())

    threads = [threading.Thread(target=work, args=args) for args in (
        (lambda p: mgr.record_verified(p, SHA), paths[:60]), (lambda p: mgr.record_verified(p, SHA), paths[60:]),
        (lambda _: mgr.state.save(), range(60)), (read, range(2000)))]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert not failed
    assert len(json.loads(manifest.manifest_file.read_text())["files"]) == 120


async def test_a_better_chat_model_replaces_an_automatic_choice_only(settings, server, monkeypatch, quiet_probe):
    monkeypatch.setattr("studio_server.llm_backends.create_llm_backend",
                        lambda s, model_path, **kw: SimpleNamespace(model_dir=model_path, close=lambda: None))
    seen = []

    async def set_backend(backend):
        seen.append(backend.model_dir)

    llm = SimpleNamespace(busy=False, loaded=False, set_backend=set_backend)
    mgr = make_manager(settings, server, cat=catalog.load(), studio=SimpleNamespace(llm=llm))
    contents = shrink(mgr, "qwen3.5-4b-mlx", "qwen3.6-35b-a3b-mlx", "qwen3.5-4b-gguf")
    for eid in ("qwen3.5-4b-mlx", "qwen3.6-35b-a3b-mlx"):
        await mgr._after_install(install(mgr, eid, contents[eid]))
        assert mgr.active_chat == eid
    assert not mgr.state.active and len(seen) == 2  # nothing stored: a restart decides the same way
    await mgr.set_active("chat", "qwen3.5-4b-mlx")
    await mgr._after_install(install(mgr, "qwen3.5-4b-gguf", contents["qwen3.5-4b-gguf"]))
    assert mgr.active_chat == "qwen3.5-4b-mlx" and mgr.active_source == "setting"


async def test_a_canceled_download_does_not_block_the_next_chat_model(settings, server, monkeypatch, quiet_probe):
    """Files of the default model stay after a cancel: a complete other model is used, now and after a restart."""
    async def set_backend(backend):
        return None

    monkeypatch.setattr("studio_server.llm_backends.create_llm_backend",
                        lambda s, model_path, **kw: SimpleNamespace(model_dir=model_path, close=lambda: None))
    llm = SimpleNamespace(busy=False, loaded=False, set_backend=set_backend)
    settings = replace(settings, model_dir=settings.models_dir / "Qwen3.6-35B-A3B-4bit")
    mgr = make_manager(settings, server, cat=catalog.load(), studio=SimpleNamespace(llm=llm))
    contents = shrink(mgr, "qwen3.5-4b-mlx", "qwen3.6-35b-a3b-mlx")
    default = mgr.cat.get("qwen3.6-35b-a3b-mlx")
    assert mgr.dirs.install_dir(default) == settings.model_dir
    settings.model_dir.mkdir(parents=True)
    (settings.model_dir / default.files[0].path).write_bytes(contents[default.id][default.files[0].path])
    assert models.chat_choice(settings, mgr.cat, mgr.state)["source"] == "default"
    await mgr._after_install(install(mgr, "qwen3.5-4b-mlx", contents["qwen3.5-4b-mlx"]))
    assert mgr.active_chat == "qwen3.5-4b-mlx"
    assert models.chat_choice(settings, mgr.cat, mgr.state)["entry"].id == "qwen3.5-4b-mlx"


def test_changed_community_model_is_not_loaded(client, quiet_probe):
    studio = client.app.state.studio
    manager = studio.models
    manager.detect = lambda: mac(32)
    body = gguf()
    uid = hub.register_model(manager, hub.Artifact(
        repo="demo/chat", revision="a" * 40, license="mit", size=len(body),
        sha256=hashlib.sha256(body).hexdigest(), filename="chat.gguf"))
    e = install(manager, uid, {f.path: body for f in manager.cat.get(uid).files})
    manager.accept_license(uid, True)
    manager.active_chat = uid
    assert manager.load_block() is None and studio._load_gate() is None
    path = manager.dirs.target(e, e.files[0])
    path.write_bytes(body[:-1] + b"X")
    os.utime(path, ns=(1, 1))
    assert "demo/chat" in studio._load_gate()
    r = client.post("/api/models/active", json={"role": "chat", "id": uid}, headers={"X-Cloudfree-Lang": "en"})
    assert r.status_code == 409 and r.json()["code"] == "files_changed" and "not installed" not in r.json()["detail"]


def test_hub_says_why_a_link_does_not_fit(client, monkeypatch):
    found = {"files": [hub.Artifact(repo="demo/chat", revision="a" * 40, license="mit", size=9,
                                    sha256="f" * 64, filename="chat.gguf")]}
    original = hub.search
    monkeypatch.setattr(hub, "search", lambda q, *a, **k: original(q, *a, **k) if q.startswith("http") else
                        {"repos": [], "files": list(found["files"])})
    link = "https://huggingface.co/demo/chat/"
    assert hub.search(link + "tree/" + "b" * 40)["issue"] == "revision"
    assert hub.search(link + "blob/main/other.gguf")["issue"] == "components"
    assert hub.search(link + "blob/main/chat.gguf")["files"]
    old = found["files"][0].model_copy(update={"revision": "b" * 40})
    r = client.post("/api/models/hub/register", json=old.model_dump(), headers={"X-Cloudfree-Lang": "en"})
    assert r.status_code == 409 and "Search again" in r.json()["detail"]


def test_import_clears_the_half_copy_of_a_killed_one(client, quiet_probe):
    manager = client.app.state.studio.models
    eid = "qwen3.5-4b-gguf"
    contents = shrink(manager, eid)[eid]
    e = manager.cat.get(eid)
    folder = manager.dirs.target(e, e.files[0]).parent
    left, other = folder / f".import-{eid}~abc", folder / ".import-another~abc"
    folder.mkdir(parents=True, exist_ok=True)
    for d in (left, other):
        # Complete at once: the clean-up at the start of Studio may still be looking around
        new = folder / d.name.replace(".import", "new")
        new.mkdir()
        (new / "source").write_bytes(b"half")
        new.rename(d)
    manager.accept_license(eid)
    r = client.post(f"/api/models/import/{eid}/0", content=contents[e.files[0].path])
    assert r.status_code == 200, r.text
    assert not left.exists() and other.exists()


def test_half_copies_of_killed_imports_go_when_the_manager_starts(make_app, settings):
    """Nobody may ever import that model again: its half copy can be many GB."""
    eid = "qwen3.5-4b-gguf"
    e = catalog.load().get(eid)
    folder = models.dirs_for(settings).target(e, e.files[0]).parent
    half = folder / f".import-{eid}~k3x_9ab2"
    foreign = [folder / ".import-another~k3x_9ab2", folder / f".import-{eid}~mine", folder / f"import-{eid}~k3x"]
    elsewhere = settings.home / "elsewhere"
    for d in (half, elsewhere, *foreign):
        d.mkdir(parents=True)
        (d / "source").write_bytes(b"half")
    (foreign[1] / "notes.txt").write_text("not from Studio")
    link = folder / f".import-{eid}~linkedab"
    link.symlink_to(elsewhere, target_is_directory=True)
    (folder / "model.gguf.part").write_bytes(b"paused download")
    app = make_app()
    from starlette.testclient import TestClient
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)):
        wait_for(lambda: not half.exists())
    assert all((d / "source").exists() for d in (*foreign, elsewhere)) and link.is_symlink()
    assert (folder / "model.gguf.part").exists()


def test_a_running_import_keeps_its_folder(make_app, monkeypatch):
    # Not started: the search at the start would run in the background at the same time
    manager = make_app().state.studio.models
    e = manager.cat.get("qwen3.5-4b-gguf")
    folder = manager.dirs.target(e, e.files[0]).parent / f".import-{e.id}~k3x_9ab2"
    folder.mkdir(parents=True)
    (folder / "source").write_bytes(b"half")
    manager.jobs[e.id] = models.Job(entry=e, kind="verify", state="running", importing=True)
    manager.clear_imports()
    assert folder.exists()
    manager.jobs.pop(e.id)

    # An import that starts while the search is already looking at this model
    search = Path.glob

    def glob(self, pattern, **options):
        for found in search(self, pattern, **options):
            if found == folder:
                manager.jobs[e.id] = models.Job(entry=e, kind="verify", state="running", importing=True)
            yield found

    monkeypatch.setattr(Path, "glob", glob)
    manager.clear_imports()
    assert folder.exists()
    monkeypatch.undo()
    manager.jobs.pop(e.id)
    manager.clear_imports()
    assert not folder.exists()


# ---- in use -----------------------------------------------------------------------------------
def _service(loaded=False, busy=False, folder=None):
    return SimpleNamespace(loaded=loaded, busy=busy, backend=SimpleNamespace(model_dir=folder, backend_id="mlx"))


def _users():
    """role -> (id, what makes it used)"""
    render = {"workbench": SimpleNamespace(holder=Holder("bild", "Studio"))}
    return [
        ("qwen3.5-4b-mlx", "helper"), ("qwen3.5-4b-mlx", "seher"), ("whisper-large-v3-turbo-mlx", "diktat"),
        ("qwen3-embedding-0.6b-gguf", "einbettung"),
        ("qwen-image-2.1", render), ("wan-2.2-ti2v-5b", render), ("sd15-controlnet-depth", render),
        ("realesrgan", render), ("wav2lip-96", render), ("flux2-klein-4b-mlx", render),
        ("diffsinger-toki-1.5", "label"),
        ("piper-thorsten", "using"), ("speaker-turns", "using"), ("whisper-tiny-onnx", "using"), ("spleeter-2stems", "using"),
    ]


@pytest.mark.parametrize("eid, user", _users(), ids=lambda v: v if isinstance(v, str) else "render")
def test_a_model_in_use_cannot_be_deleted(settings, eid, user):
    manager = models.ModelManager(settings, detect=lambda: mac(32))
    contents = shrink(manager, eid)[eid]
    e = install(manager, eid, contents)
    folder = manager.dirs.install_dir(e)

    def idle():  # a chat answer is running: that blocks no other model
        return SimpleNamespace(workbench=SimpleNamespace(holder=None), jobs=SimpleNamespace(running=lambda: False),
                               llm=SimpleNamespace(loaded=True, busy=True, backend_id="mlx"))

    manager.studio = idle()
    if user == "using":
        with manager.using(e), pytest.raises(models.ModelError) as error:
            manager.delete(eid)
    else:
        if user == "label":
            manager.studio.workbench.holder = Holder("text", e.name)
        elif isinstance(user, str):
            setattr(manager.studio, user, _service(loaded=True, folder=folder))
        else:
            manager.studio.__dict__.update(user)
        with pytest.raises(models.ModelError) as error:
            manager.delete(eid)
    assert (error.value.status, error.value.code) == (409, "in_use")
    assert manager.install(e)[0] == "complete"
    manager.studio = idle()
    assert manager.delete(eid)["model"]["install"] == "missing"


def test_an_unused_model_of_a_busy_service_can_be_deleted(settings):
    """Dictation runs with another model: this one is free."""
    manager = models.ModelManager(settings, detect=lambda: mac(32))
    eid = "whisper-large-v3-turbo-mlx"
    e = install(manager, eid, shrink(manager, eid)[eid])
    manager.studio = SimpleNamespace(diktat=_service(loaded=True, folder=manager.dirs.install_dir(e).with_name("other")))
    assert manager.delete(eid)["model"]["install"] == "missing"


def test_deleting_an_image_model_keeps_the_checksums_of_its_neighbours(settings):
    """They share the folder of the image engine."""
    manager = models.ModelManager(settings, detect=lambda: mac(32))
    contents = shrink(manager, "realesrgan", "qwen-image-2.1")
    e, other = (install(manager, eid, contents[eid]) for eid in contents)
    assert manager.dirs.install_dir(e) == manager.dirs.install_dir(other)
    manager.delete(e.id)
    assert manager.install(e)[0] == "missing" and manager.entry_verified(other)
    assert not any(manager.key(manager.dirs.target(e, f)) in manager.state.verified for f in e.files)


def test_deleting_a_community_dictation_model_returns_to_the_catalog_one(client, quiet_probe):
    studio = client.app.state.studio
    manager = studio.models
    eid = "whisper-large-v3-turbo-mlx"
    contents = shrink(manager, eid)[eid]
    e = install(manager, eid, contents)
    other = replace(e, id="hf-whisper", name="Community Whisper", path="hf-whisper")
    manager.cat = replace(manager.cat, entries=manager.cat.entries + (other,))
    install(manager, other.id, contents)
    r = client.post("/api/models/active", json={"role": "dictation", "id": other.id})
    assert r.status_code == 200, r.text
    assert studio.diktat.name == "Community Whisper"
    # Kept ready after a dictation: switching unloads it instead of refusing
    unloaded = []
    studio.diktat.backend = SimpleNamespace(loaded=True, model_dir=manager.dirs.install_dir(other),
                                            unload=lambda: (unloaded.append(1), setattr(studio.diktat.backend, "loaded", False)))
    r = client.post("/api/models/active", json={"role": "dictation", "id": eid})
    assert r.status_code == 200, r.text
    assert unloaded and studio.diktat.name == e.name
    assert client.post("/api/models/active", json={"role": "dictation", "id": other.id}).status_code == 200
    assert client.delete(f"/api/models/{other.id}").status_code == 200
    assert studio.diktat.backend.model_dir == manager.dirs.install_dir(e)
    assert studio.diktat.name == e.name
    assert "dictation" not in manager.state.active


def test_wrong_role_says_so(client):
    manager = client.app.state.studio.models
    manager.detect = lambda: mac(32)
    for role in ("dictation", "embedding"):
        r = client.post("/api/models/active", json={"role": role, "id": "qwen-image-2.1"}, headers={"X-Cloudfree-Lang": "en"})
        assert r.status_code == 422 and r.json()["code"] == "role_unknown"
        assert "chat" not in r.json()["detail"].lower()


# ---- community models -------------------------------------------------------------------------
def test_community_model_leaves_the_list(client, settings):
    manager = client.app.state.studio.models
    manager.detect = lambda: mac(32)
    data = gguf()
    uid = hub.register_model(manager, hub.Artifact(repo="demo/x", revision=SHA, license="mit", size=len(data),
                                                   sha256=hashlib.sha256(data).hexdigest(), filename="x.gguf"))
    e = manager.cat.get(uid)
    manager.accept_license(uid)
    install(manager, uid, {e.files[0].path: data})
    url = f"/api/models/{uid}/registration"
    r = client.delete(url)
    assert r.status_code == 409 and r.json()["code"] == "files_left"  # nobody could remove them later
    assert client.delete(f"/api/models/{uid}").status_code == 200
    manager.record_probe(e, "passed")
    assert client.delete(url).status_code == 200
    assert uid not in [m["id"] for m in client.get("/api/models").json()["models"]]
    assert uid not in manager.state.licenses and uid not in manager.state.probes
    assert hub.combined(settings).get(uid) is None  # after a restart as well
    assert client.delete(url).status_code == 404
    r = client.delete("/api/models/qwen-image-2.1/registration")
    assert r.status_code == 422 and r.json()["code"] == "not_community"


async def test_row_that_no_longer_fits_can_be_removed(client, settings):
    manager = client.app.state.studio.models
    good = hub.register_model(manager, hub.Artifact(repo="demo/x", revision=SHA, license="mit", size=100, sha256="a" * 64, filename="x.gguf"))
    saved = json.loads(hub.registry(settings).read_text())
    saved["hf-old-entry"] = {"format": "gguf", "repo": 5}
    hub.registry(settings).write_text(json.dumps(saved))
    again = models.ModelManager(settings, detect=lambda: mac(32))
    assert again.cat.get(good) and again.unusable == ["hf-old-entry"]
    folder = settings.models_dir / "hf-old-entry"
    folder.mkdir(parents=True)
    (folder / "x.gguf").write_bytes(b"x")
    assert await again.unregister("hf-old-entry") == {"id": "hf-old-entry"}
    assert again.unusable == [] and not folder.exists() and again.cat.get(good)


async def test_models_stay_removable_after_the_list_was_damaged(client, settings):
    manager = client.app.state.studio.models
    data = b"x" * 5000
    uid = hub.register_model(manager, hub.Artifact(repo="demo/x", revision=SHA, license="mit", size=len(data),
                                                   sha256=hashlib.sha256(data).hexdigest(), filename="x.gguf"))
    install(manager, uid, {manager.cat.get(uid).files[0].path: data})
    style = "hf-lora-" + "b" * 24
    shared = manager.dirs.engine_models_dir
    shared.mkdir(parents=True, exist_ok=True)
    (shared / f"{style}.ckpt").write_bytes(b"y" * 5000)
    own = [settings.models_dir / name for name in ("hf-my-own-folder", "Other")]
    for folder in own:
        folder.mkdir()
    listed = client.get("/api/models").json()["unlisted"]
    assert [m["id"] for m in listed] == [style]

    hub.registry(settings).write_text("not json")
    manager = client.app.state.studio.models = models.ModelManager(settings, detect=lambda: mac(32))
    listed = manager.list_view()["unlisted"]
    assert [m["id"] for m in listed] == sorted([style, uid]) and all(m["size_bytes"] >= 5000 for m in listed)
    for eid in (style, uid):
        assert await manager.unregister(eid) == {"id": eid}
    assert manager.list_view()["unlisted"] == [] and all(folder.exists() for folder in own)
    assert not (settings.models_dir / uid).exists() and not (shared / f"{style}.ckpt").exists()
    assert sorted(p.name for p in Path(os.environ["STUDIO_TRASH_DIR"]).iterdir()) == sorted([uid, f"{style}.ckpt"])
    with pytest.raises(models.ModelError) as gone:
        await manager.unregister(uid)
    assert gone.value.status == 404


def test_a_list_that_cannot_be_read_right_now_leaves_nothing_without_owner(settings, monkeypatch):
    folder = settings.models_dir / ("hf-" + "c" * 24)
    folder.mkdir(parents=True)
    (folder / "model.gguf").write_bytes(b"x")
    def unreadable(_):
        raise PermissionError(errno.EACCES, "no")
    monkeypatch.setattr(hub, "rows", unreadable)
    assert models.ModelManager(settings, detect=lambda: mac(32)).list_view()["unlisted"] == []


def test_a_canceled_download_leaves_nothing_without_owner(client, settings):
    """Canceled and taken off the list: the empty folder that is left is no lost model."""
    uid = hub.register_model(client.app.state.studio.models, hub.Artifact(
        repo="demo/x", revision=SHA, license="mit", size=5000, sha256="a" * 64, filename="x.gguf"))
    folder = settings.models_dir / uid
    folder.mkdir(parents=True)
    (folder / "model.gguf.part").write_bytes(b"half")
    assert client.post(f"/api/models/{uid}/cancel").status_code == 200
    assert client.delete(f"/api/models/{uid}/registration").status_code == 200
    assert folder.is_dir() and client.get("/api/models").json()["unlisted"] == []
    (folder / ".DS_Store").write_bytes(b"Finder")
    assert client.get("/api/models").json()["unlisted"] == []


async def test_files_of_a_style_that_no_longer_fits_go_to_the_trash(settings):
    uid = "hf-lora-" + "a" * 24
    hub.registry(settings).parent.mkdir(parents=True, exist_ok=True)
    hub.registry(settings).write_text(json.dumps({uid: {"format": "lora", "repo": 5}}))
    manager = models.ModelManager(settings, detect=lambda: mac(32))
    assert manager.unusable == [uid]
    shared = manager.dirs.engine_models_dir
    shared.mkdir(parents=True, exist_ok=True)
    names = [uid + end for end in (".ckpt", ".ckpt.part", ".ckpt-tensordata")]
    for name in [*names, "other.ckpt"]:
        (shared / name).write_bytes(b"x")
        manager.record_verified(shared / name, "a" * 64)
    await manager.unregister(uid)
    assert [p.name for p in shared.iterdir()] == ["other.ckpt"]
    assert sorted(p.name for p in Path(os.environ["STUDIO_TRASH_DIR"]).iterdir()) == sorted(names)
    assert list(manager.state.verified) == [manager.key(shared / "other.ckpt")]


@pytest.mark.parametrize("other", [True, False], ids=["another model is there", "nothing else is there"])
def test_model_without_files_leaves_the_list_and_its_service(client, quiet_probe, other):
    """Its files were deleted outside Studio while it was in use."""
    studio = client.app.state.studio
    manager = studio.models
    usual = {"chat": "qwen3.5-4b-mlx", "dictation": "whisper-large-v3-turbo-mlx", "embedding": "qwen3-embedding-0.6b-gguf"}
    contents = shrink(manager, *usual.values())
    services = {"dictation": studio.diktat, "embedding": studio.einbettung}
    for role, eid in usual.items():
        e = replace(manager.cat.get(eid), id=f"hf-{role}", name=f"Community {role}", path=f"hf-{role}",
                    role=role, roles=(role,))
        saved = json.loads(hub.registry(manager.settings).read_text()) if hub.registry(manager.settings).exists() else {}
        hub.registry(manager.settings).parent.mkdir(parents=True, exist_ok=True)
        hub.registry(manager.settings).write_text(json.dumps({**saved, e.id: {}}))
        if other:
            install(manager, eid, contents[eid])
        catalog_only = manager.cat
        manager.cat = replace(catalog_only, entries=catalog_only.entries + (e,))
        install(manager, e.id, contents[eid])
        manager.accept_license(e.id)
        r = client.post("/api/models/active", json={"role": role, "id": e.id})
        assert r.status_code == 200, r.text
        folder = manager.dirs.install_dir(e)
        unloaded = []
        if role != "chat":
            services[role].backend = SimpleNamespace(loaded=True, model_dir=folder, unload=lambda: (
                unloaded.append(1), setattr(services[role].backend, "loaded", False)))
        shutil.rmtree(folder)
        with pytest.MonkeyPatch.context() as patch:
            patch.setattr(hub, "combined", lambda settings: catalog_only)
            patch.setattr(hub, "unfit", lambda settings: [])
            if role == "chat":
                with studio.llm.in_use():
                    r = client.delete(f"/api/models/{e.id}/registration")
                    assert (r.status_code, r.json()["code"]) == (409, "in_use")
            assert client.delete(f"/api/models/{e.id}/registration").status_code == 200
        assert role not in manager.state.active
        if role == "chat":
            assert manager.active_chat == (eid if other else None)
            assert client.get("/api/status").json()["models"]["active_chat"] == (eid if other else None)
            assert studio.llm.backend.model_dir != folder
        elif other:
            assert unloaded and services[role].backend.model_dir == manager.dirs.install_dir(manager.cat.get(eid))
        else:
            assert unloaded and services[role].backend is None


@pytest.mark.parametrize("card, name", [
    ({"license": "other", "license_name": "tongyi-qianwen"}, "other: tongyi-qianwen"),
    ({"license": "other", "license_name": "mit"}, "other: mit"),  # never shown as the known license
    ({"license": "other", "license_name": "x" * 200}, "other"),
    ({"license": "other", "license_name": ["a"]}, "other"),
    ({"license": "other"}, "other"),
    ({"license": "mit", "license_name": "something"}, "mit")])
def test_own_license_is_named(client, monkeypatch, card, name):
    info = {"sha": SHA, "cardData": card, "siblings": [{"rfilename": "model.gguf", "size": 100, "lfs": {"sha256": "b" * 64}}]}
    monkeypatch.setattr(hub, "fetch", lambda path, **kw: info)
    files = client.post("/api/models/hub/search", json={"query": "demo/x"}).json()["files"]
    assert [f["license"] for f in files] == [name]
    assert client.post("/api/models/hub/register", json=files[0]).status_code == 200


def test_only_a_community_chat_model_asks_to_choose_it(settings):
    manager = models.ModelManager(settings, detect=lambda: mac(32))
    data = gguf()
    uid = hub.register_model(manager, hub.Artifact(repo="demo/x", revision=SHA, license="mit", size=len(data),
                                                   sha256=hashlib.sha256(data).hexdigest(), filename="x.gguf"))
    assert manager.status_view()["needs_setup"] is True and manager.status_view()["choose_chat"] is False
    e = manager.cat.get(uid)
    manager.accept_license(uid)
    install(manager, uid, {e.files[0].path: data})
    view = manager.status_view()
    assert view["active_chat"] is None and view["needs_setup"] is False and view["choose_chat"] is True


def test_a_canceled_download_does_not_hide_the_working_community_model(settings):
    settings = replace(settings, model_dir=settings.models_dir / "Qwen3.6-35B-A3B-4bit")
    first = models.ModelManager(settings, detect=lambda: mac(32))
    default = first.cat.get("qwen3.6-35b-a3b-mlx")
    settings.model_dir.mkdir(parents=True)
    (settings.model_dir / default.files[0].path).write_bytes(b"x")  # what the canceled download left
    started = models.ModelManager(settings, detect=lambda: mac(32)).status_view()
    assert (started["active_chat"], started["choose_chat"]) == (default.id, False)  # there is nothing to choose
    data = gguf()
    uid = hub.register_model(first, hub.Artifact(repo="demo/x", revision=SHA, license="mit", size=len(data),
                                                 sha256=hashlib.sha256(data).hexdigest(), filename="x.gguf"))
    first.accept_license(uid)
    install(first, uid, {first.cat.get(uid).files[0].path: data})
    view = models.ModelManager(settings, detect=lambda: mac(32)).status_view()
    assert (view["active_chat"], view["needs_setup"], view["choose_chat"]) == (default.id, False, True)


# ---- added image styles and models ------------------------------------------------------------
def test_one_stale_row_hides_no_other_model(client, monkeypatch):
    from studio_server import creative
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    studio = client.app.state.studio
    manager = studio.models
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id == "wan-2.1-t2v-1.3b")
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    folder = studio.engine.models_dir
    (folder / "style.ckpt").write_bytes(b"SQLite format 3\x00")
    good = dict(name="mine", file="style.ckpt", kind="lora", license="test", sha256="a" * 64)
    gone = dict(good, name="gone", file="gone.ckpt")
    (folder / "studio-creative.json").write_text(json.dumps([gone, good, "junk"]))
    adapters = studio.settings.data_dir / "local-adapters.json"
    adapters.write_text(json.dumps([{"broken": True}]))
    names = [i["name"] for i in client.get(creative.ENDPOINT).json()]
    assert names == ["mine", "wan-2.1-t2v-1.3b"]
    for text in ("{", "[1]", "5"):
        (folder / "studio-creative.json").write_text(text)
        adapters.write_text(text)
        assert [i["name"] for i in client.get(creative.ENDPOINT).json()] == ["wan-2.1-t2v-1.3b"]


# ---- chat model: context, reloading, memory ---------------------------------------------------
GB = 1024**3


@pytest.mark.parametrize("battery", [False, True])
def test_long_chat_goes_on_next_to_a_loaded_model(client, battery):
    """About 6 GB are free next to a loaded Qwen3.6 on a 32 GB Mac: 40,000 tokens are not a full chat."""
    studio = client.app.state.studio
    chat = client.post("/api/chats").json()["id"]
    with client.stream("POST", f"/api/chats/{chat}/messages", json={"content": "Hallo"}) as r:
        r.read()
    path = next(studio.settings.data_path("chats").glob("*.json"))
    data = json.loads(path.read_text(encoding="utf-8"))
    data["messages"][-1].setdefault("stats", {})["context_tokens"] = 40_000
    path.write_text(json.dumps(data), encoding="utf-8")
    studio.llm.resources = SimpleNamespace(on_battery=battery, memory={"available": 6 * GB, "pressure": "normal"})
    r = client.post(f"/api/chats/{chat}/messages", json={"content": "Weiter"})
    assert r.status_code == 200, r.text


async def test_image_only_model_is_loaded_once(tmp_path, monkeypatch):
    """A community model without a text mode: a text message must not load it again every time."""
    from studio_server.llm import LLMService, MlxBackend
    folder = tmp_path / "hf-llava-test"
    folder.mkdir()
    (folder / "config.json").write_text('{"model_type": "llava", "vision_config": {}}')
    (folder / "tokenizer.json").write_text("{}")
    monkeypatch.setattr(MlxBackend, "vision_available", lambda self: True)
    loads = []

    def vlm_load(path):
        loads.append(path)
        return SimpleNamespace(), SimpleNamespace()

    monkeypatch.setitem(sys.modules, "mlx_vlm", SimpleNamespace(load=vlm_load))
    service = LLMService(MlxBackend(folder))
    assert await service.ensure_loaded(text=True) is True
    assert service.mode == "vision" and service.text_reload is False
    for _ in range(3):
        assert await service.ensure_loaded(text=True) is False
    assert len(loads) == 1


def test_parked_model_leaves_before_an_image_job(client, tmp_path, monkeypatch):
    from studio_server.llm import MlxBackend
    studio = client.app.state.studio
    order, backends = [], []
    monkeypatch.setattr(MlxBackend, "unload", lambda self: (time.sleep(.2), order.append("unload")))
    for name in ("a", "b"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "w").write_text("1")
        backends.append(MlxBackend(tmp_path / name))
    studio.llm.resources = SimpleNamespace(on_battery=False, memory={"available": 20 * GB, "pressure": "normal"})
    client.portal.call(studio.llm.set_backend, backends[0])
    studio.llm._set("ready")
    client.portal.call(studio.llm.set_backend, backends[1])
    assert studio.llm.parked and studio.llm.state == "unloaded"
    generate = studio.engine.generate

    async def spy(**kw):
        order.append("engine")
        return await generate(**kw)

    monkeypatch.setattr(studio.engine, "generate", spy)
    job = client.post("/api/jobs", json={"prompt": "Test"}).json()
    wait_for(lambda: "engine" in order)
    assert order[:2] == ["unload", "engine"] and not studio.llm.parked
    wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")


def test_an_image_counts_for_the_model_that_rendered_it(client, monkeypatch):
    """stable-diffusion.cpp: the person switches the model while the picture is being made."""
    studio = client.app.state.studio
    active = ["z-image-turbo-sdcpp"]
    metadata, generate = studio.engine.metadata, studio.engine.generate
    monkeypatch.setattr(studio.engine, "metadata", lambda *a, **k: {**metadata(*a, **k), "model_id": active[0]})

    async def switching(**kw):
        active[0] = "qwen-image-2.1-sdcpp"
        return await generate(**kw)

    monkeypatch.setattr(studio.engine, "generate", switching)
    seen = []
    monkeypatch.setattr(studio.models, "record_probe", lambda e, result, *a: seen.append((e.id, result)))
    job = client.post("/api/jobs", json={"prompt": "Test"}).json()
    wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
    wait_for(lambda: seen)
    assert seen == [("z-image-turbo-sdcpp", "passed")]


# ---- Enterprise -------------------------------------------------------------------------------
def test_missing_approval_of_the_engine_is_named(settings, monkeypatch):
    from studio_server import enterprise, i18n
    monkeypatch.setattr(enterprise, "enabled", lambda: True)
    monkeypatch.setattr(enterprise, "downloads", lambda: ["qwen3.5-2b-gguf"])
    manager = models.ModelManager(settings, detect=lambda: mac(32))
    engine = catalog.engine_for(manager.cat, "engine:llamacpp", mac(32))
    with i18n.use_lang("en"):
        for visible in (True, False):  # known but not approved for download, or hidden by the policy
            if not visible:
                manager.cat = replace(manager.cat, entries=tuple(e for e in manager.cat.entries if not e.is_engine))
            with pytest.raises(models.ModelError) as error:
                manager.download("qwen3.5-2b-gguf", accept_license=True)
            assert error.value.status == 403 and engine.id in str(error.value.detail)
