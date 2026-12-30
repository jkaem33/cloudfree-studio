"""Enterprise mode: helper, dictation and image models follow the policy and the catalog like the chat model."""

import hashlib
import json
import os
import socket
import subprocess
import sys
from dataclasses import replace
from types import SimpleNamespace

import pytest

from studio_server import catalog, config, enterprise, helper, platform_support
from studio_server.dictation import SubprocessWhisper
from studio_server.engine import AUTOENCODER, TEXT_ENCODER, TURBO_MODEL, DrawThingsEngine, EngineError, RunOptions

pytestmark = pytest.mark.usefixtures("on_mac")  # MLX and Draw Things; the PC path has its own tests

HELPER = "qwen3.5-4b-mlx"
DICTATION = "whisper-large-v3-turbo-mlx"
IMAGES = "qwen-image-2.1"
SOURCE = catalog.load()


@pytest.fixture
def vault(tmp_path, monkeypatch):
    """An Enterprise session with small synthetic files in place of the weights. Returns a function that sets the policy."""
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path))
    settings = config.load_settings()
    entries = []
    for eid in (HELPER, DICTATION, IMAGES):
        entry = SOURCE.get(eid)
        folder = entry.install_dir(settings.models_dir, settings.engine_root, settings.engine_models_dir)
        folder.mkdir(parents=True, exist_ok=True)
        files = []
        for part in entry.files:
            data = f"synthetic {eid} {part.path}".encode()
            (folder / part.path).write_bytes(data)
            files.append(replace(part, size=len(data), sha256=hashlib.sha256(data).hexdigest()))
        entries.append(replace(entry, files=tuple(files)))
    monkeypatch.setattr(enterprise, "_checked", {})

    def policy(*allowed):
        monkeypatch.setenv("STUDIO_POLICY", json.dumps({"models": list(allowed)}))
        cat = replace(SOURCE, entries=tuple(e for e in entries if e.id in allowed))
        monkeypatch.setattr(catalog, "load", lambda *a, **k: cat)

    policy(HELPER, DICTATION, IMAGES)
    return SimpleNamespace(policy=policy, settings=settings, events=events(monkeypatch),
                           folder=lambda eid: next(e for e in entries if e.id == eid).install_dir(
                               settings.models_dir, settings.engine_root, settings.engine_models_dir))


def events(monkeypatch):
    rows = []
    monkeypatch.setattr(enterprise, "audit", lambda event, **details: rows.append({"event": event, **details}))
    return rows


@pytest.fixture
def started(monkeypatch):
    """No process starts: the list shows what would have been started."""
    calls = []

    def popen(argv, **_):
        calls.append(argv)
        raise OSError("no process in this test")

    monkeypatch.setattr(helper.subprocess, "Popen", popen)
    return calls


@pytest.mark.parametrize("eid,backend", [(HELPER, helper.SubprocessHelper), (DICTATION, SubprocessWhisper)])
def test_helper_and_dictation_need_an_approved_unchanged_model(vault, started, eid, backend):
    folder = vault.folder(eid)
    process = backend(folder)
    with pytest.raises(OSError):
        process._start()  # approved and unchanged: gets as far as the process
    assert len(started) == 1 and vault.events[-1] == {"event": "model_verified", "model": eid}

    changed = folder / "config.json"
    original = changed.read_bytes()
    changed.write_bytes(original[:-1] + b"x")
    with pytest.raises(helper.HelperError, match="nach dem Laden verändert"):
        process._start()
    changed.write_bytes(original)

    vault.policy(IMAGES)
    assert not enterprise.usable(folder)
    with pytest.raises(helper.HelperError, match="nicht freigegeben"):
        process._start()
    assert len(started) == 1
    assert [r["reason"] for r in vault.events if r["event"] == "integrity_refused"] == ["changed", "unlisted"]


def test_foreign_files_are_named_and_finder_files_ignored(vault):
    folder = vault.folder(HELPER)
    (folder / ".DS_Store").write_bytes(b"finder")
    enterprise.verify_folder(folder)
    (folder / "other.safetensors").write_bytes(b"x")
    with pytest.raises(PermissionError, match="other.safetensors"):
        enterprise.verify_folder(folder)


def test_other_modes_check_nothing(monkeypatch, tmp_path):
    monkeypatch.setattr(enterprise, "managed", lambda: False)
    assert enterprise.usable(tmp_path)
    enterprise.verify_folder(tmp_path / "missing")


def test_an_untouched_file_is_read_once(vault, monkeypatch):
    folder = vault.folder(HELPER)
    read = []
    real = hashlib.file_digest
    monkeypatch.setattr(enterprise.hashlib, "file_digest", lambda *a: read.append(1) or real(*a))
    enterprise.verify_folder(folder)
    first = len(read)
    enterprise.verify_folder(folder)
    assert first and len(read) == first
    # Without a change time (some drives on Windows) nothing is taken on trust
    with monkeypatch.context() as inner:
        inner.setattr(enterprise.platform_support, "change_time", lambda path: None)
        enterprise.verify_folder(folder)
        enterprise.verify_folder(folder)
    assert len(read) == 3 * first
    enterprise.verify_folder(folder)
    # Same size and the old modification time: the change time still gives it away.
    file = folder / "config.json"
    info = file.stat()
    file.write_bytes(b"y" * info.st_size)
    os.utime(file, ns=(info.st_atime_ns, info.st_mtime_ns))
    with pytest.raises(PermissionError):
        enterprise.verify_folder(folder)


@pytest.mark.parametrize("model,name", [(TURBO_MODEL, TURBO_MODEL), (TURBO_MODEL, TEXT_ENCODER), (TURBO_MODEL, AUTOENCODER)])
def test_image_jobs_need_approved_unchanged_models(vault, tmp_path, model, name):
    folder = vault.folder(IMAGES)
    engine = DrawThingsEngine(binary=tmp_path / "cli", models_dir=folder, work_dir=tmp_path / "work")
    argv = ["cli", "generate", "--model", model]
    engine.verify_models(argv, RunOptions())
    file = folder / name
    original = file.read_bytes()
    file.write_bytes(original[:-1] + b"#")
    with pytest.raises(EngineError):
        engine.verify_models(argv, RunOptions())
    file.write_bytes(original)
    vault.policy(HELPER)
    with pytest.raises(EngineError, match="nicht freigegeben"):
        engine.verify_models(argv, RunOptions())


def test_an_upscaler_needs_its_own_approval(vault, tmp_path):
    folder = vault.folder(IMAGES)
    (folder / "realesrgan_x2plus_f16.ckpt").write_bytes(b"x")
    engine = DrawThingsEngine(binary=tmp_path / "cli", models_dir=folder, work_dir=tmp_path / "work")
    with pytest.raises(EngineError):
        engine.verify_models(["cli", "--model", TURBO_MODEL], RunOptions(upscaler="realesrgan_x2plus_f16.ckpt"))


# ---- requests and the network check


@pytest.mark.parametrize("suffix", ["%0A", "%0D", "%00", "%7F"])
def test_control_characters_never_reach_a_route(make_app, suffix):
    from fastapi.testclient import TestClient

    with TestClient(make_app(), base_url="http://127.0.0.1:8790", client=("127.0.0.1", 50000)) as client:
        assert client.post("/api/wissen/ordner" + suffix, json={"pfad": "/"}).status_code == 400


def test_backup_and_saved_content(monkeypatch):
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_POLICY", json.dumps({"profile": "high"}))
    assert enterprise.blocked("POST", "/api/backup/create") and enterprise.blocked("GET", "/api/backup/folders")
    assert not enterprise.blocked("GET", "/api/backup") and not enterprise.blocked("POST", "/api/backup/cancel")
    assert not enterprise.blocked("PUT", "/api/workspace/state")
    assert enterprise.blocked("POST", "/api/workspace/step")


def test_warnings_of_lsof_are_no_failure(monkeypatch):
    calls = []

    def run(argv, **_):
        calls.append(argv)
        return SimpleNamespace(returncode=0, stdout="", stderr="")

    monkeypatch.setattr(platform_support.subprocess, "run", run)
    if not platform_support.IS_MACOS:
        pytest.skip("macOS process list")
    platform_support.enterprise_sockets(os.getpid())
    assert "-w" in calls[0]


@pytest.mark.anyio
async def test_a_program_with_a_foreign_connection_ends_at_once(monkeypatch):
    child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        monkeypatch.setattr(enterprise, "stop_code", 0)
        monkeypatch.setattr(platform_support, "enterprise_sockets", lambda root: (2, [
            {"pid": child.pid, "protocol": "TCP"}, {"pid": os.getpid(), "protocol": "TCP"}]))
        monkeypatch.setattr(platform_support, "request_shutdown", lambda: True)
        await enterprise.monitor()
        assert child.wait(5) != 0 and enterprise.stop_code == enterprise.STOP_NETWORK
    finally:
        child.kill()


@pytest.mark.parametrize("error", [ProcessLookupError(), PermissionError(), OSError(22, "The parameter is incorrect")])
def test_a_program_that_is_gone_already_is_no_failure_of_the_monitor(monkeypatch, error):
    def kill(pid, sig):
        raise error  # Windows has no error of its own for a process that does not exist

    monkeypatch.setattr(platform_support.os, "kill", kill)
    platform_support.kill_now(42)


def test_findings_survive_restart_and_new_file(tmp_path, monkeypatch):
    for name, value in dict(_log=None, _chain="", _log_path=None, _last_sample=None, _last_row=0, _count=0,
                            _last_violation=None).items():
        monkeypatch.setattr(enterprise, name, value)
    path = tmp_path / "log.jsonl"

    def restart():
        if enterprise._log is not None:
            os.close(enterprise._log)
        enterprise._log = None
        enterprise.start_log(path)

    restart()
    enterprise.audit("sample", processes=2, violations=[{"pid": 1, "protocol": "TCP"}])
    when = enterprise.state()["last_violation"]
    restart()
    assert (enterprise.state()["violations"], enterprise.state()["last_violation"]) == (1, when) and when
    enterprise._rotate()
    restart()
    assert (enterprise.state()["violations"], enterprise.state()["last_violation"]) == (1, when)
    # A finding that starts a new file is counted once
    monkeypatch.setattr(enterprise, "LOG_LIMIT", 10)
    enterprise.audit("sample", processes=2, violations=[{"pid": 1, "protocol": "TCP"}])
    assert enterprise.state()["violations"] == 2
    restart()
    assert enterprise.state()["violations"] == 2
    os.close(enterprise._log)


@pytest.mark.parametrize("damage", ["cut", "changed"])
def test_findings_survive_a_damaged_log_and_two_restarts(tmp_path, monkeypatch, damage):
    for name, value in dict(_log=None, _chain="", _log_path=None, _last_sample=None, _last_row=0, _count=0,
                            _last_violation=None).items():
        monkeypatch.setattr(enterprise, name, value)
    path = tmp_path / "log.jsonl"
    enterprise.start_log(path)
    enterprise.audit("started")
    enterprise.audit("sample", processes=2, violations=[{"pid": 1, "protocol": "TCP"}])
    when = enterprise.state()["last_violation"]
    if damage == "cut":
        path.write_bytes(path.read_bytes() + b'{"time":17')
    else:  # a row before the finding
        path.write_text(path.read_text().replace("started", "st4rted"))
    for _ in range(3):
        os.close(enterprise._log)
        enterprise._log = None
        enterprise.start_log(path)
        assert (enterprise.state()["violations"], enterprise.state()["last_violation"]) == (1, when) and when
    assert json.loads(path.read_text().splitlines()[0])["event"] == "log_recovered"
    os.close(enterprise._log)


# ---- what the status says about models the policy leaves out


@pytest.mark.parametrize("lang,words", [("en", "not approved"), ("de", "nicht freigegeben")])
def test_unlisted_models_are_not_approved_and_not_missing(make_app, monkeypatch, lang, words):
    from studio_server import i18n

    studio = make_app(helper_backend=None, diktat_backend=None, seher_backend=None).state.studio
    monkeypatch.setattr(platform_support, "mlx_supported", lambda: True)
    monkeypatch.setattr(studio.models, "detect", lambda: SimpleNamespace(os="macos", arch="arm64"))
    names = ("dictation", "helper", "describe", "images")

    def features(*allowed):
        studio.models.cat = replace(SOURCE, entries=tuple(e for e in SOURCE.entries if e.id in allowed))
        with i18n.use_lang(lang):
            return studio.features_view()

    monkeypatch.setattr(enterprise, "managed", lambda: True)
    found = features("qwen3.5-2b-gguf")
    for name in (*names, "upscale"):
        assert (found[name]["available"], found[name]["reason"]) == (False, "not_approved"), name
        assert found[name]["supported"] and words in found[name]["detail"]
    # No chat model approved: the Models page cannot help, so the message must not send anyone there
    monkeypatch.setattr(studio.models, "needs_setup", lambda: True)
    monkeypatch.setattr(studio.settings.__class__, "models_missing", False, raising=False)
    chat = features(IMAGES)["chat"]
    assert (chat["available"], chat["reason"]) == (False, "not_approved")
    assert ("Ask your IT" if lang == "en" else "Bitte deine IT") in chat["detail"]
    assert features("qwen3.5-2b-gguf")["chat"]["reason"] == "model_missing"
    # Approved, but not on the volume yet: that is missing. The files of this test are the image model.
    found = features(HELPER, DICTATION, IMAGES)
    assert {found[name]["reason"] for name in names[:3]} == {"model_missing"} and found["images"]["available"]
    # A special model for the workspace does not make ordinary images possible
    assert features("flux-1-schnell-drawthings")["images"]["reason"] == "not_approved"
    monkeypatch.setattr(enterprise, "managed", lambda: False)
    assert {features()[name]["reason"] for name in names[:3]} == {"model_missing"}


# ---- audio models


VOICE, STEMS, WHISPER, TURNS = "piper-thorsten", "spleeter-2stems", "whisper-tiny-onnx", "speaker-turns"


@pytest.mark.parametrize("eid", [VOICE, STEMS, WHISPER, TURNS])
def test_audio_reads_the_files_again_before_the_worker_starts(make_app, monkeypatch, tmp_path, eid):
    """One changed byte with the old size and time stamp: the record of the check still fits, the content does not."""
    import io
    import wave

    from fastapi.testclient import TestClient

    from studio_server import audio_tools

    app = make_app()
    studio = app.state.studio
    manager = studio.models
    entry = SOURCE.get(eid)
    parts = []
    for part in entry.files:
        data = f"synthetic {part.path}".encode()
        target = manager.dirs.target(entry, part)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        parts.append(replace(part, size=len(data), sha256=hashlib.sha256(data).hexdigest()))
    entry = replace(entry, files=tuple(parts))
    cat = replace(SOURCE, entries=(entry,))
    manager.cat = cat
    for part in parts:
        manager.record_verified(manager.dirs.target(entry, part), part.sha256)
    manager.accept_license(eid)
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a, **k: None)
    ran = []

    async def execute(request, action, files, data, count=0):
        ran.append(action)
        return b"RIFF1234WAVE" if action == "tts" else b"PK\x03\x04" if action == "music" else b'{"text": "x", "parts": [{"text": "x", "start": 0, "end": 1}], "turns": []}'

    monkeypatch.setattr(audio_tools, "execute", execute)
    sound = io.BytesIO()
    with wave.open(sound, "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", ""))
        out.writeframes(b"\0\1" * 16000)

    with TestClient(app, base_url="http://127.0.0.1:8790", client=("127.0.0.1", 50000)) as client:
        def run():
            path = audio_tools.PREFIX
            if eid == VOICE:
                return client.post(path + "tts", json={"voice": eid, "text": "Test"})
            if eid == STEMS:
                return client.post(path + "music", content=bytes(44100 * 4))
            return client.post(path + ("transcribe" if eid == WHISPER else "speakers"), content=sound.getvalue())

        # The policy and the catalog, only for the check of the files: the app itself runs in the standard mode
        monkeypatch.setattr(catalog, "load", lambda *a, **k: cat)
        monkeypatch.setattr(config, "load_settings", lambda: studio.settings)
        monkeypatch.setattr(enterprise, "_checked", {})
        rows = events(monkeypatch)
        real = audio_tools.verify_files

        def managed(files):
            with monkeypatch.context() as inner:
                inner.setattr(enterprise, "managed", lambda: True)
                real(files)

        monkeypatch.setattr(audio_tools, "verify_files", managed)
        answer = run()
        assert answer.status_code == 200 and len(ran) == 1, answer.text

        target = manager.dirs.target(entry, parts[-1])
        info = target.stat()
        target.write_bytes(target.read_bytes()[:-1] + b"#")
        os.utime(target, ns=(info.st_atime_ns, info.st_mtime_ns))
        assert manager.entry_verified(entry)  # size and time say nothing
        answer = run()
        assert answer.status_code == 409 and entry.name in answer.json()["detail"]
        assert len(ran) == 1 and rows[-1]["reason"] == "changed"


@pytest.mark.skipif(not platform_support.IS_MACOS, reason="macOS sockets")
def test_a_listener_on_all_interfaces_is_found():
    with socket.socket() as server:
        server.listen()  # without an address of its own a socket listens on every one
        _, issues = platform_support.enterprise_sockets(os.getpid())
        assert {i["pid"] for i in issues} == {os.getpid()}


@pytest.mark.anyio
async def test_the_server_ends_with_the_app_that_started_it(monkeypatch):
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    stops, naps = [], []
    monkeypatch.setenv("CLOUDFREE_APP_PID", str(app.pid))
    monkeypatch.setattr(platform_support, "request_shutdown", lambda: stops.append(True))

    async def nap(_):
        naps.append(True)
        app.kill()
        app.wait()

    monkeypatch.setattr(enterprise.asyncio, "sleep", nap)
    await enterprise.follow_app()
    assert stops == [True] and naps == [True]
    for value in ("", "1", "x"):  # started in a terminal: nothing to follow
        monkeypatch.setenv("CLOUDFREE_APP_PID", value)
        assert not enterprise.app_gone()
