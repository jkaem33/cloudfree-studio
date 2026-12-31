"""No remote connections, credentials or model weights."""

import hashlib
import io
import json
import os
from pathlib import Path
import plistlib
import runpy
import shutil
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
import pytest
from studio_server import catalog, enterprise as e, model_download as dl, platform_support as ps
from studio_server.jobs import JobError

SCRIPTS = Path(__file__).resolve().parents[2] / "scripts"
mac = pytest.mark.skipif(not ps.IS_MACOS, reason="macOS controller")


@pytest.fixture
def modes():
    return runpy.run_path(str(SCRIPTS / "studio_modes.py"))


@pytest.mark.parametrize(
    "policy",
    [
        {"bad": 1},
        {"idle_minutes": 0},
        {"force_enterprise": "no"},
        {"retention_days": True},
        {"models": [], "downloads": ["x"]},
        {"tools": ["unknown"]},
        {"max_threads": 100},
    ],
)
@mac
def test_policy(modes, policy):
    with pytest.raises(ValueError):
        modes["parse_policy"](policy)


SECRET = "correct horse battery staple"


@pytest.mark.parametrize("policy,key,detail", [
    ({"idel_minutes": 5}, "policy_unknown", '"idel_minutes"'),
    ({"a": 1, "backup": True, "b": 1}, "policy_unknown", '"a", "b"'),
    ({"passphrase": SECRET}, "policy_unknown", '"passphrase"'),
    ({"idle_minutes": 0}, "policy_value", "idle_minutes: 0 (1–60)"),
    ({"idle_minutes": "5"}, "policy_value", 'idle_minutes: "5" (1–60)'),
    ({"idle_minutes": True}, "policy_value", "idle_minutes: true (1–60)"),
    ({"backup": SECRET}, "policy_value", 'backup: "corr…" (true, false)'),
    ({"profile": "hihg"}, "policy_value", 'profile: "hihg" (enterprise, custom, high)'),
    ({"profile": ["high"]}, "policy_value", "profile: […] (enterprise, custom, high)"),
    ({"tools": "image"}, "policy_value", 'tools: "image" ([…])'),
    ({"tools": ["image", "workflow"]}, "policy_value", 'tools: "workflow" (chat_image, workflows, '),
    ({"models": [SECRET, 7]}, "policy_value", "models: 7 (id)"),
    ({"tools": ["schedules"]}, "policy_needs", "schedules + workflows"),
    ({"tools": ["chat_image", "vision"]}, "policy_needs", "chat_image + image"),
    ({"models": ["a"], "downloads": ["a", "b"]}, "policy_downloads", '"b"'),
    ([], "policy_value", "policy.json: […] ({…})"),
])
def test_a_wrong_policy_names_the_entry_and_the_value(modes, monkeypatch, policy, key, detail):
    monkeypatch.setitem(modes["current_policy"].__globals__, "policy", lambda: modes["parse_policy"](policy))
    with pytest.raises(modes["Problem"]) as caught:
        modes["current_policy"]()
    assert caught.value.key == key and caught.value.detail.startswith(detail)
    assert SECRET not in caught.value.detail


def test_every_message_key_has_a_text_in_the_app(modes):
    """`Text.problem` answers an unknown key with a technical text."""
    import re

    source = (SCRIPTS / "studio_modes.py").read_text(encoding="utf-8")
    texts = (SCRIPTS.parent / "mac-app/Sources/L10n.swift").read_text(encoding="utf-8")
    own = {"crashed", "damaged"}  # dialogs of their own
    keys = r'(?:Problem|notice)\([^)"]*"(\w+)"(?: if [^"]*"\w+" else "(\w+)")?'
    used = {key for found in re.findall(keys, source) for key in found if key} - own
    assert {"policy_unknown", "volume", "appcontainer", "namespace"} <= used
    assert used - {"appcontainer", "namespace"} <= set(re.findall(r'case "(\w+)":', texts))  # these two: not on a Mac
    # Windows and Linux: the same keys and those of their own modules
    for name in ("modes_linux.py", "modes_windows.py"):
        source = (SCRIPTS / name).read_text(encoding="utf-8")
        used |= {key for found in re.findall(keys, source) for key in found if key} - own
    texts = (SCRIPTS.parent / "desktop/src-tauri/src/l10n.rs").read_text(encoding="utf-8")
    assert used <= set(re.findall(r'^ +(?:\| )?"(\w+)"(?: \| "\w+")* =>', texts, re.M))


def test_a_valid_policy_stays_valid(modes):
    for policy in ({}, {"tools": ["chat_image", "image", "schedules", "workflows"], "profile": "custom", "idle_minutes": 60},
                   {"force_enterprise": True, "biometrics": False, "backup": True, "retention_days": 0, "max_threads": 64},
                   {"downloads": ["a"]}, {"models": ["a", "b"], "downloads": ["a"]}):
        assert modes["parse_policy"](policy) == policy


@mac
def test_transitions(modes, monkeypatch):
    change = modes["transition"]
    allowed, told = [True], []
    monkeypatch.setitem(change.__globals__, "authorize", lambda: allowed[0])
    monkeypatch.setitem(change.__globals__, "notice", lambda key, detail="": told.append(key))
    for current in modes["MODES"]:
        for target in modes["MODES"]:
            assert change(current, target, {}) == target
    assert change("enterprise", "offline", {"force_enterprise": True}) == "enterprise" and told == ["pinned"]
    allowed[0] = False  # refused or cancelled: only leaving Enterprise needs the approval
    assert change("standard", "offline", {}) == "offline"
    assert change("enterprise", "standard", {}) == change("enterprise", "offline", {}) == "enterprise"
    with pytest.raises(ValueError):
        change("offline", "other", {})


def test_log_tampering(tmp_path, monkeypatch):
    path = tmp_path / "audit"
    monkeypatch.setattr(e, "_chain", "")
    with path.open("wb") as stream:
        monkeypatch.setattr(e, "_log", stream.fileno())
        e.audit("one")
        e.audit("two")
    assert e.verify_log(path) == e._chain
    path.write_text(path.read_text().replace("one", "fake"))
    with pytest.raises(PermissionError):
        e.verify_log(path)


def test_models_and_tools(monkeypatch):
    entry = catalog.load().entries[0]
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_BROKER", "mock")
    monkeypatch.setenv("STUDIO_POLICY", json.dumps({"models": [entry.id], "downloads": [entry.id], "tools": ["vision"]}))
    assert catalog.load().ids() == [entry.id]
    assert not e.blocked("POST", f"/api/models/{entry.id}/download")
    assert e.blocked("POST", "/api/models/other/download")
    assert not e.blocked("POST", "/api/workspace/vision/ocr")
    assert e.blocked("POST", "/api/workspace/step")
    assert e.blocked("POST", "/api/workspace/schedules")
    monkeypatch.setenv("STUDIO_POLICY", '{"profile":"high","downloads":["m"]}')
    assert not e.downloads()
    monkeypatch.delenv("STUDIO_ENTERPRISE")
    monkeypatch.setenv("STUDIO_MODE", "offline")
    assert e.mode() == "offline" and not e.downloads() and e.tool_allowed("vision")
    assert e.blocked("POST", "/api/models/m/download")


@mac
def test_worker_isolation(tmp_path):
    private = tmp_path / "fake-chat"
    private.write_bytes(b"synthetic")
    source = (SCRIPTS / "model_worker.py").read_text().split("if __name__")[0]
    program = (
        source
        + """
isolate()
ssl.create_default_context(cafile="/etc/ssl/cert.pem")
for action in ["rb","ab"]:
    try: open(sys.argv[1],action)
    except PermissionError: pass
    else: raise AssertionError("private access")
print("isolated")
"""
    )
    p = subprocess.run(
        [sys.executable, "-ISB", "-c", program, str(private)],
        cwd="/",
        env={"PATH": "/usr/bin:/bin"},
        capture_output=True,
        timeout=10,
    )
    assert p.returncode == 0 and p.stdout.strip() == b"isolated", p.stderr


@mac
def test_transport_redirect_and_checksum():
    worker = runpy.run_path(str(SCRIPTS / "model_worker.py"))
    body = b"synthetic"
    job = dict(
        url="https://approved.invalid/test",
        hosts=["approved.invalid"],
        redirects=[".cdn.invalid"],
        size=len(body),
        sha256=hashlib.sha256(body).hexdigest(),
    )

    class Fake:
        def __init__(self, host, **kwargs):
            self.host = host

        def request(self, method, path, headers):
            assert method == "GET" and set(headers) == {"User-Agent", "Accept-Encoding"}

        def getresponse(self):
            response = io.BytesIO(body)
            response.status = 302 if self.host == "approved.invalid" else 200
            response.getheader = lambda name: redirect
            return response

        def close(self):
            pass

    redirect = "https://files.cdn.invalid/test"
    out = io.BytesIO()
    worker["transfer"](job, out, Fake)
    assert out.getvalue() == body
    for changes in ({"sha256": "0" * 64}, {"size": 1}, {"size": 129}, {"url": "https://bad.invalid/test"}):
        with pytest.raises(ValueError):
            worker["transfer"]({**job, **changes}, io.BytesIO(), Fake)
    for redirect in ("http://files.cdn.invalid/test", "https://evilcdn.invalid", "https://user@files.cdn.invalid"):
        with pytest.raises(ValueError):
            worker["transfer"](job, io.BytesIO(), Fake)


@mac
def test_transport_continues_at_an_offset():
    worker = runpy.run_path(str(SCRIPTS / "model_worker.py"))
    body = bytes(range(256)) * 5000
    job = dict(url="https://approved.invalid/test", hosts=["approved.invalid"], redirects=[], size=len(body), offset=700_000,
               sha256=hashlib.sha256(body).hexdigest())
    answer = {}

    class Fake:
        def __init__(self, host, **kwargs):
            pass

        def request(self, method, path, headers):
            assert headers["Range"] == "bytes=700000-"

        def getresponse(self):
            response = io.BytesIO(answer["body"])
            response.status = answer["status"]
            response.getheader = lambda name: answer.get("range")
            return response

        def close(self):
            pass

    good = f"bytes 700000-{len(body) - 1}/{len(body)}"
    for answer in (dict(status=206, body=body[700_000:], range=good), dict(status=200, body=body)):
        out = io.BytesIO()
        worker["transfer"](job, out, Fake)
        assert out.getvalue() == body[700_000:]
    for answer in (
        dict(status=206, body=body[700_000:], range="bytes 0-9/10"),
        dict(status=206, body=body[700_001:], range=good),
        dict(status=206, body=body[700_000:] + b"x", range=good),
        dict(status=200, body=body[:-1] + b"x"),
        dict(status=416, body=b""),
    ):
        with pytest.raises(ValueError):
            worker["transfer"](job, io.BytesIO(), Fake)
    for offset in (-1, len(body), "1"):
        with pytest.raises(ValueError):
            worker["transfer"]({**job, "offset": offset}, io.BytesIO(), Fake)


@mac
@pytest.mark.parametrize("corrupt", [False, True])
def test_broker_roundtrip(tmp_path, monkeypatch, modes, corrupt):
    payload = b"synthetic" * 90000
    part = catalog.CatalogFile("fixture.bin", "https://approved.invalid", len(payload), hashlib.sha256(payload).hexdigest())
    cat = SimpleNamespace(entries=[SimpleNamespace(id="fixture", files=[part])])
    endpoint = str(tmp_path / "broker")
    if len(endpoint) > 100:
        monkeypatch.chdir(tmp_path)
        endpoint = "./broker"
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_BROKER", endpoint)
    monkeypatch.setattr(e, "_broker_key", b"k" * 32)
    monkeypatch.setenv("STUDIO_POLICY", '{"downloads":["fixture"]}')
    serve = modes["serve"]
    assert modes["OFFSET_UNIT"] == ps.BROKER_BLOCK
    monkeypatch.setitem(serve.__globals__, "OFFSET_UNIT", 1000)
    monkeypatch.setattr(ps, "BROKER_BLOCK", 1000)
    offsets = tmp_path / "offsets"
    word = "synthetix" if corrupt else "synthetic"
    worker = (
        "import json,sys; o=json.load(sys.stdin)['offset']; open(sys.argv[1],'a').write(f'{o} ');"
        f"sys.stdout.buffer.write((b'{word}'*90000)[o:])"
    )
    monkeypatch.setitem(serve.__globals__, "worker_command", lambda: [sys.executable, "-ISB", "-c", worker, str(offsets)])
    stop = threading.Event()
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(endpoint)
        listener.listen(3)
        thread = threading.Thread(target=serve, args=(listener, {part.sha256: {"size": part.size}}, stop, b"k" * 32))
        thread.start()
        try:
            for request in (
                b"x" * 32 + part.sha256.encode() + bytes(4),  # wrong secret
                b"k" * 32 + part.sha256.encode() + (811).to_bytes(4, "big"),  # behind the end of the file
            ):
                with socket.socket(socket.AF_UNIX) as wrong:
                    wrong.settimeout(3)
                    wrong.connect(endpoint)
                    wrong.sendall(request)
                    assert wrong.recv(1) == b""
            assert not offsets.exists()
            target = tmp_path / "stage"
            partial = tmp_path / "stage.part"
            partial.write_bytes(payload[:2345])
            fetch = dl.Fetcher(cat, retry_delays=())
            progress = dl.Progress(len(payload))
            if corrupt:
                with pytest.raises(dl.DownloadError, match="checksum"):
                    fetch.fetch(part, target, progress)
                assert not partial.exists()
            else:
                assert fetch.fetch(part, target, progress) == part.sha256
                assert partial.read_bytes() == payload and progress.done == part.size
            assert offsets.read_text() == "2000 "
            with pytest.raises(ConnectionError):
                list(ps.broker_chunks("0" * 64, 0, 20, lambda: None))
        finally:
            stop.set()
            thread.join(5)


@pytest.mark.usefixtures("on_mac")  # an engine and a model of the Mac
def test_pinned_engine_and_model_rehashed_after_mutation(tmp_path, monkeypatch):
    from dataclasses import replace
    import tarfile
    from studio_server import config

    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path))
    settings = config.load_settings()
    settings.work_dir.mkdir(parents=True, exist_ok=True)
    source = catalog.load()
    entry = source.get("llama.cpp-macos-arm64")
    archive = entry.download_target(entry.files[0], settings.models_dir, settings.engine_root)
    archive.parent.mkdir(parents=True, exist_ok=True)
    folder = entry.install_dir(settings.models_dir, settings.engine_root)
    folder.mkdir(parents=True, exist_ok=True)
    binary = folder / "llama-server"
    binary.write_bytes(b"synthetic")
    with tarfile.open(archive, "w:gz") as tf:
        tf.add(binary, "llama-server")
    part = replace(entry.files[0], size=archive.stat().st_size, sha256=hashlib.sha256(archive.read_bytes()).hexdigest())
    model = source.get("qwen3.6-35b-a3b-mlx")
    item = replace(model.files[0], path="fake.bin", size=4, sha256=hashlib.sha256(b"test").hexdigest())
    loc = model.install_dir(settings.models_dir, settings.engine_root)
    loc.mkdir(parents=True, exist_ok=True)
    (loc / item.path).write_bytes(b"test")
    cat = replace(source, entries=(replace(entry, files=(part,)), replace(model, files=(item,))))
    monkeypatch.setattr(catalog, "load", lambda: cat)
    e.verify_engine(binary)
    e.verify_chat(SimpleNamespace(model_dir=loc))
    binary.write_bytes(b"synthetix")
    with pytest.raises(PermissionError):
        e.verify_engine(binary)
    (loc / item.path).write_bytes(b"fail")
    with pytest.raises(PermissionError):
        e.verify_chat(SimpleNamespace(model_dir=loc))
    (loc / item.path).write_bytes(b"test")
    (loc / "foreign.py").write_text("# invalid")
    with pytest.raises(PermissionError):
        e.verify_chat(SimpleNamespace(model_dir=loc))


@mac
def test_transfers_leave_unknown_ids_out(modes):
    jobs = modes["approved"]({"downloads": ["not-a-catalog-entry", "qwen3.5-2b-gguf"]})
    assert jobs and all(len(key) == 64 and job["url"].startswith("https://") for key, job in jobs.items())
    assert modes["approved"]({"downloads": ["nonexistent"], "profile": "high"}) == {}


@mac
def test_transfers_leave_out_addresses_the_catalog_does_not_allow(modes, monkeypatch):
    from studio_server import catalog
    monkeypatch.setattr(catalog.Catalog, "url_allowed", lambda self, url: False)
    assert modes["approved"]({"downloads": ["qwen3.5-2b-gguf"]}) == {}


@mac
@pytest.mark.parametrize("config,expected", [
    ({"models": ["llama.cpp-macos-arm64", "qwen3.5-2b-gguf"], "downloads": ["llama.cpp-macos-arm64", "qwen3.5-2b-gguf"]}, {}),
    ({"models": ["typo", "llama.cpp-macos-arm64"]}, {"unknown_models": "typo"}),
    ({"models": ["qwen3.5-2b-gguf"]}, {"needs_engine": "llama.cpp-macos-arm64 (qwen3.5-2b-gguf)"}),
    ({"profile": "high", "downloads": ["qwen3.5-2b-gguf"], "tools": ["image"]}, {"high_ignores": "downloads, tools"}),
    ({"models": []}, {}),
])
def test_hints_about_a_valid_policy(modes, config, expected):
    assert dict(modes["hints"](modes["parse_policy"](config))) == expected


@mac
def test_hints_appear_once_per_policy(modes, tmp_path, monkeypatch):
    shown = []
    monkeypatch.setitem(modes["show_hints"].__globals__, "notice", lambda key, detail="": shown.append(key))
    for config in ({}, {"models": ["typo"]}, {"models": ["typo"]}, {"models": ["other"]}):
        modes["show_hints"](config, tmp_path / ".hints")
    assert shown == ["unknown_models"] * 2


def test_a_policy_key_may_appear_only_once(modes, tmp_path):
    with pytest.raises(ValueError, match="idle_minutes"):
        json.loads('{"idle_minutes": 5, "idle_minutes": 60}', object_pairs_hook=modes["unique"])


@mac
@pytest.mark.parametrize("code,error", [(10, "checksum"), (11, "host_not_allowed"), (54, "http"), (1, "network"), (-9, "network")])
def test_the_service_says_why_a_transfer_ended(tmp_path, monkeypatch, modes, code, error):
    """A wrong file or a refusal is no lost connection: nothing is tried again, and a wrong file does not stay."""
    part = catalog.CatalogFile("fixture.bin", "https://approved.invalid", 9000, "a" * 64)
    cat = SimpleNamespace(entries=[SimpleNamespace(id="fixture", files=[part])])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("STUDIO_ENTERPRISE", "1")
    monkeypatch.setenv("STUDIO_BROKER", "./broker")
    monkeypatch.setattr(e, "_broker_key", b"k" * 32)
    monkeypatch.setenv("STUDIO_POLICY", '{"downloads":["fixture"]}')
    end = f"os.kill(os.getpid(), {-code})" if code < 0 else f"sys.exit({code})"
    worker = f"import os,sys; sys.stdout.buffer.write(b'x'*500); sys.stdout.flush(); {end}"
    monkeypatch.setitem(modes["serve"].__globals__, "worker_command", lambda: [sys.executable, "-ISB", "-c", worker])
    starts = []
    real = ps.broker_chunks
    monkeypatch.setattr(ps, "broker_chunks", lambda *a: starts.append(1) or real(*a))
    stop = threading.Event()
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind("./broker")
        listener.listen(3)
        thread = threading.Thread(target=modes["serve"], args=(listener, {part.sha256: {"size": part.size}}, stop, b"k" * 32))
        thread.start()
        try:
            with pytest.raises(dl.DownloadError) as caught:
                dl.Fetcher(cat, retry_delays=(0,)).fetch(part, tmp_path / "stage", dl.Progress(9000))
        finally:
            stop.set()
            thread.join(5)
    assert caught.value.code == error
    assert len(starts) >= 2 if error == "network" else len(starts) == 1
    assert (tmp_path / "stage.part").exists() == (error != "checksum")


# ---- copies of the encrypted workspace


@pytest.fixture
def image(tmp_path):
    folder = tmp_path / "root" / "Workspace.sparsebundle"
    (folder / "bands").mkdir(parents=True)
    (folder / "Info.plist").write_text("synthetic")
    (folder / "bands" / "0").write_bytes(b"encrypted-test")
    return folder


@mac
def test_backup_and_restore(modes, image, tmp_path, monkeypatch):
    monkeypatch.setitem(modes["restore"].__globals__, "mounted", lambda image: None)
    drive = tmp_path / "drive"
    drive.mkdir()
    copy = modes["backup"](image, drive)
    assert copy.with_suffix(".sha256").read_text().strip() == modes["fingerprint"](image)
    (image / "bands" / "0").write_bytes(b"newer")
    kept = modes["restore"](image, copy)
    assert (image / "bands" / "0").read_bytes() == b"encrypted-test"
    assert (kept / "bands" / "0").read_bytes() == b"newer"  # the replaced workspace is not lost
    assert copy.exists()
    (copy / "bands" / "0").write_bytes(b"tamper")
    with pytest.raises(modes["Problem"], match="backup_changed"):
        modes["restore"](image, copy)
    with pytest.raises(modes["Problem"], match="backup_invalid"):
        modes["restore"](image, drive)
    assert (image / "bands" / "0").read_bytes() == b"encrypted-test"


@mac
def test_a_copy_keeps_the_start_of_the_retention_period(modes, image, tmp_path, monkeypatch):
    monkeypatch.setitem(modes["restore"].__globals__, "mounted", lambda image: None)
    old = time.time() - 86400 * 40
    changed = image.stat().st_mtime
    os.utime(image, (old, old))
    os.utime(image, (changed, changed))
    assert modes["expiry"](image, 30) < 0 < modes["expiry"](image, 60)
    left = modes["expiry"](image, 60)
    copy = modes["backup"](image)
    assert modes["expiry"](copy, 60) == left
    kept = modes["restore"](image, copy, 60)
    assert modes["expiry"](image, 60) == left
    with pytest.raises(modes["Problem"], match="backup_expired"):
        modes["restore"](image, copy, 30)
    assert image.exists()

    trash = tmp_path / "home/.Trash"
    trash.mkdir(parents=True)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    names = modes["open_workspace"].__globals__
    monkeypatch.setitem(names, "notice", lambda *_: None)
    monkeypatch.setitem(names, "unlock", lambda image: "mount")
    modes["open_workspace"](image, {"retention_days": 60})
    assert image.exists() and copy.exists() and kept.exists()
    modes["open_workspace"](image, {"retention_days": 30})
    assert not (image.exists() or copy.exists() or kept.exists()) and len(list(trash.iterdir())) == 3


@mac
@pytest.mark.parametrize("cause", ["space", "copy"])
def test_failed_backup_leaves_nothing_behind(modes, image, tmp_path, monkeypatch, cause):
    drive = tmp_path / "drive"
    drive.mkdir()
    if cause == "space":
        monkeypatch.setattr(modes["shutil"], "disk_usage", lambda path: SimpleNamespace(free=3))
    else:
        prints = iter(["a", "b"])
        monkeypatch.setitem(modes["copy_image"].__globals__, "fingerprint", lambda folder: next(prints))
    with pytest.raises(modes["Problem"], match=cause):
        modes["backup"](image, drive)
    assert not list(drive.iterdir())


# ---- passphrases


@mac
def test_wrong_passphrases_pause_longer_and_survive_a_restart(modes, tmp_path):
    path = tmp_path / ".retry"
    assert modes["attempts"](path, 1000) == (0, 0)
    assert [modes["failed"](path, 1000) for _ in range(18)] == [0, 0, 60, 0, 0, 120, 0, 0, 240, 0, 0, 480, 0, 0, 900, 0, 0, 900]
    assert modes["attempts"](path, 1000) == (18, 900)
    assert modes["attempts"](path, 1300) == (18, 600)
    assert modes["attempts"](path, 0) == (18, 900)  # clock moved back
    assert modes["attempts"](path, 9999) == (18, 0)
    for damaged in ("", "{", "[]", '{"failures":-1,"until":0}', '{"failures":1,"until":NaN}'):
        path.write_text(damaged)
        assert modes["attempts"](path, 1000) == (3, 60)
    modes["remember"](path, 3, 1000 + 86400)  # the clock was a day ahead and is right again
    assert [modes["attempts"](path, now)[1] for now in (1000, 1600, 1901)] == [900, 300, 0]
    path.write_text("1060.5")  # written by the first 3.0 builds
    assert modes["attempts"](path, 1000) == (3, 60.5)


# What macOS says for a wrong passphrase in other languages. The number is always there.
@mac
@pytest.mark.parametrize("text", ["認証エラー", "认证错误", "Błąd uwierzytelnienia", "Godkendelsesfejl", "Todennusvirhe", "Kimlik doğrulama hatası"])
def test_a_wrong_passphrase_is_known_in_every_language(modes, text):
    line = "DIHLDiskImageAttach() returned %d\nhdiutil: attach failed - " + text
    assert modes["wrong_passphrase"](denied(line % 80))
    assert not modes["wrong_passphrase"](denied(line % 113))


@mac
@pytest.mark.parametrize("target, limit", [("lock", 10), ("policy", 60), (None, 0), ("offline", 0), ("crash", 60)])
def test_the_volume_closes_by_force_when_nobody_may_be_there(modes, tmp_path, monkeypatch, target, limit):
    names, closed = modes["session"].__globals__, []

    def launch(*_):
        if target == "crash":
            raise modes["Problem"]("crashed")
        return target

    for name, value in dict(show_hints=lambda *_: None, open_workspace=lambda *_: tmp_path, store_mode=lambda *_: None, launch=launch,
                            close_volume=lambda image, limit=0: closed.append(limit)).items():
        monkeypatch.setitem(names, name, value)
    if target == "crash":
        with pytest.raises(modes["Problem"]):
            modes["session"]("enterprise", {}, tmp_path / "image", tmp_path / "mode")
    else:
        assert modes["session"]("enterprise", {}, tmp_path / "image", tmp_path / "mode") == (True, target)
    assert closed == [limit]


@mac
@pytest.mark.parametrize("dialog", ["hangs", "fails", "quits", "answers"])
def test_an_open_file_cannot_hold_a_locked_volume(modes, tmp_path, monkeypatch, dialog):
    """A real throwaway image with an open file. The limit also holds if the dialog does not end, cannot appear or is closed."""
    vault, image = modes["vault"], tmp_path / "Workspace.sparsebundle"
    names = modes["close_volume"].__globals__
    program = tmp_path / "dialog"
    program.write_text("#!/bin/sh\n" + {"hangs": "exec sleep 60", "fails": "exit 1", "quits": "exit 2", "answers": "echo force"}[dialog] + "\n")
    program.chmod(0o755)
    monkeypatch.setitem(names, "APP", program)
    mount = vault.attach(image, b"synthetic-passphrase-1")
    (mount / "note.txt").write_text("synthetic")
    reader = subprocess.Popen(["/usr/bin/tail", "-f", str(mount / "note.txt")], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        time.sleep(0.5)
        start = time.monotonic()
        modes["close_volume"](image, 1)
        assert modes["mounted"](image) is None
        assert time.monotonic() - start < 15
    finally:
        reader.kill()
        reader.wait()
        if modes["mounted"](image):
            subprocess.run([vault.HDI, "detach", "-force", str(mount)], check=True, capture_output=True)


def denied(text):
    return subprocess.CalledProcessError(1, "hdiutil", stderr=text.encode())


@mac
def test_unlock(modes, tmp_path, monkeypatch):
    names = modes["unlock"].__globals__
    image = tmp_path / "Workspace.sparsebundle"
    answers, asked = [], []
    results = []

    def ask(kind, *details):
        asked.append((kind, *details))
        return answers.pop(0)

    def attach(target, password):
        result = results.pop(0)
        if isinstance(result, Exception):
            raise result
        image.mkdir(exist_ok=True)
        return Path("/Volumes/x")

    monkeypatch.setitem(names, "ask", ask)
    monkeypatch.setattr(modes["vault"], "attach", attach)
    answers[:], results[:] = ["too short", "sixteen characters"], [None]
    assert modes["unlock"](image) == Path("/Volumes/x") and [a[0] for a in asked] == ["create", "create"]
    asked.clear()
    # German and English macOS: a wrong passphrase asks again, everything else is damage
    answers[:] = ["one", "two", "three", None]
    results[:] = [denied("hdiutil: attach failed - Authentifizierungsfehler"), denied("hdiutil: attach failed - Authentication error"),
                  denied("hdiutil: attach failed - Authentifizierungsfehler")]
    assert modes["unlock"](image) is None
    assert asked[:3] == [("unlock", ""), ("unlock", "wrong"), ("unlock", "wrong")] and asked[3][0] == "wait"
    (tmp_path / ".retry").unlink()
    answers[:], results[:] = ["one"], [denied("hdiutil: attach failed - Keine aktivierbaren Dateisysteme")]
    with pytest.raises(modes["Problem"], match="damaged"):
        modes["unlock"](image)
    assert not (tmp_path / ".retry").exists()


# ---- the whole way through main(), without windows, volumes or administrator prompts


@pytest.fixture
def studio(modes, tmp_path, monkeypatch):
    """main() with fake dialogs. `run(plan)` maps each start of the window to the switch it asks for."""
    names = modes["main"].__globals__
    root = tmp_path / "root"
    state = SimpleNamespace(root=root, asked=[], answers={}, started=[], closed=[], allowed=True, policy={}, passphrase=True, plan=[])

    def ask(kind, *details):
        state.asked.append((kind, *details))
        answer = state.answers.get(kind)
        return answer.pop(0) if isinstance(answer, list) else answer

    def launch(mode, config, home):
        state.started.append((mode, str(home)))
        step = state.plan.pop(0) if state.plan else None
        if isinstance(step, Exception):
            raise step
        return step

    def unlock(image):
        image.mkdir(exist_ok=True)
        return Path("/Volumes/Studio") if state.passphrase else None

    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "home"))
    for name, value in dict(
        ROOT=root, ask=ask, launch=launch, unlock=unlock, check_bundle=lambda bundle: None, policy=lambda: state.policy,
        authorize=lambda: state.allowed, mounted=lambda image: None,
        close_volume=lambda image, limit=0: state.closed.append(limit),
    ).items():
        monkeypatch.setitem(names, name, value)
    monkeypatch.setattr(modes["vault"], "rotate", lambda *args: None)
    state.run = lambda *plan: (state.plan.extend(plan), modes["main"]())
    state.modes = lambda: [mode for mode, _ in state.started]
    state.saved = lambda: (root / "mode").read_text()
    state.Problem = modes["Problem"]
    return state


@mac
def test_all_six_switches(studio, tmp_path):
    studio.run("offline", "standard", "enterprise", "offline", "enterprise", "standard")
    assert studio.modes() == ["standard", "offline", "standard", "enterprise", "offline", "enterprise", "standard"]
    regular = str(tmp_path / "home")
    assert all(home == ("/Volumes/Studio" if mode == "enterprise" else regular) for mode, home in studio.started)
    assert studio.closed == [0, 0] and studio.saved() == "standard"


@mac
def test_refused_approval_stays_in_enterprise(studio):
    studio.allowed = False
    studio.run("enterprise", "standard", "offline")
    assert studio.modes() == ["standard", "enterprise", "enterprise", "enterprise"] and studio.saved() == "enterprise"


@mac
def test_cancelled_passphrase_returns_to_the_previous_mode(studio):
    studio.passphrase = False
    studio.run("enterprise")
    assert studio.modes() == ["standard", "standard"] and studio.saved() == "standard"


@mac
def test_forgotten_passphrase_at_the_start(studio):
    studio.root.mkdir(mode=0o700)
    (studio.root / "mode").write_text("enterprise")
    studio.passphrase = False
    studio.run()
    assert not studio.started and studio.asked == [("leave",)]  # quit: nothing weaker opens by itself
    studio.answers["leave"], studio.allowed = ["standard", None], False
    studio.run()
    assert not studio.started  # refused by the administrator
    studio.answers["leave"], studio.allowed = ["standard"], True
    studio.run()
    assert studio.modes() == ["standard"] and studio.saved() == "standard"


@mac
def test_pinned_mode_offers_no_way_out(studio):
    studio.policy, studio.passphrase = {"force_enterprise": True}, False
    studio.run()
    assert not studio.started and not studio.asked
    studio.passphrase = True
    studio.run("standard")
    assert studio.modes() == ["enterprise", "enterprise"] and ("notice", "pinned", "") in studio.asked
    assert not (studio.root / "mode").exists()  # the choice of the person is not overwritten by the policy


@mac
def test_policy_that_pins_the_mode_while_studio_runs(studio, modes, monkeypatch):
    def pin(mode, config, home):
        studio.started.append((mode, str(home)))
        studio.policy = {"force_enterprise": True}
        return "policy" if mode == "standard" else None

    monkeypatch.setitem(modes["main"].__globals__, "launch", pin)
    studio.run()
    assert studio.modes() == ["standard", "enterprise"]


@mac
@pytest.mark.parametrize("content", ["", "strict", "\x00"])
def test_damaged_mode_file_asks(studio, content):
    studio.root.mkdir(mode=0o700)
    (studio.root / "mode").write_text(content)
    studio.run()
    assert not studio.started and studio.asked == [("choose",)]
    studio.answers["choose"] = "offline"
    studio.run()
    assert studio.modes() == ["offline"] and studio.saved() == "offline"


@mac
def test_crash_lock_and_open_volume(studio, modes, monkeypatch):
    studio.answers["crashed"] = "restart"
    studio.run("enterprise", studio.Problem("crashed", 5), "lock", None)
    assert studio.modes() == ["standard", "enterprise", "enterprise", "enterprise"] and studio.closed == [60, 10, 0]

    def busy(image, limit=0):
        raise studio.Problem("volume", "/Volumes/Studio")

    monkeypatch.setitem(modes["main"].__globals__, "close_volume", busy)
    studio.started.clear()
    with pytest.raises(studio.Problem, match="volume"):
        studio.run("standard")
    assert studio.modes() == ["enterprise"]  # Standard never starts next to an open volume


@mac
def test_a_crash_of_enterprise_does_not_skip_the_administrator(studio, modes, monkeypatch):
    """The mode ran, so the way back to Standard after a cancelled passphrase is `transition`, like at every other time."""
    asked, passphrases = [], [True, False]
    names = modes["main"].__globals__
    monkeypatch.setitem(names, "authorize", lambda: asked.append(1) or len(asked) == 1)  # the first is for the switch
    monkeypatch.setitem(names, "unlock", lambda image: Path("/Volumes/Studio") if passphrases.pop(0) else None)
    studio.answers["crashed"] = "restart"
    studio.answers["leave"] = None
    studio.run("enterprise", studio.Problem("crashed", -9))
    assert studio.modes() == ["standard", "enterprise"] and studio.saved() == "enterprise"
    assert ("leave",) in studio.asked


@mac
@pytest.mark.parametrize("policy", [{}, {"force_enterprise": True}])
def test_restore_of_a_damaged_volume_needs_the_administrator(studio, modes, monkeypatch, tmp_path, policy):
    names = modes["main"].__globals__
    restored = []
    studio.policy = policy
    studio.root.mkdir(mode=0o700)
    (studio.root / "mode").write_text("enterprise")

    def unlock(image):
        if not restored:
            raise studio.Problem("damaged", "checksum")
        return Path("/Volumes/Studio")

    monkeypatch.setitem(names, "unlock", unlock)
    monkeypatch.setitem(names, "restore", lambda image, source, days: restored.append(source))
    backup = tmp_path / "Backup.sparsebundle"
    studio.answers |= {"archive": backup, "damaged": ["restore", None], "leave": None}
    studio.allowed = False
    studio.run()
    assert not restored and not studio.started
    assert [kind for kind, *_ in studio.asked].count("damaged") == 2  # a refusal leads back to the question
    studio.allowed, studio.answers["damaged"] = True, ["restore"]
    studio.run()
    assert restored == [backup] and studio.modes() == ["enterprise"]


@mac
def test_the_retention_period_also_counts_for_a_half_restored_copy(studio, modes, monkeypatch):
    seen = []
    monkeypatch.setitem(modes["main"].__globals__, "rotate", lambda image, days: seen.append(image.name))
    studio.root.mkdir(mode=0o700)
    left = ["Replaced-1.sparsebundle", "Incoming-1.sparsebundle", ".Incoming-2.sparsebundle.partial"]
    for name in [*left, "Incoming-3.txt"]:
        (studio.root / name).mkdir()
    studio.run("enterprise")
    assert sorted(seen[1:]) == sorted(left)


@mac
def test_offline_starts_with_the_folders_of_the_lock(modes, monkeypatch, tmp_path):
    """The whole command, with a harmless program in the place of the app."""
    app = tmp_path / "Cloudfree.app/Contents/MacOS/Cloudfree"
    app.parent.mkdir(parents=True)
    app.write_text("")
    home = tmp_path / "home"
    home.mkdir()
    started = []

    class Window:
        def __init__(self, command, env, **_):
            started.append((command, env))
            self.stdout, self.pid, self.returncode = io.BytesIO(b""), os.getpid(), 0
            code = "import os; open(os.path.join(os.environ['TMPDIR'], 'x'), 'w').close(); print('ran')"
            lock = command[:command.index("-p") + 2]
            started.append(subprocess.run([*lock, sys.executable, "-I", "-c", code], env=env, capture_output=True, text=True))

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def wait(self, timeout=None):
            return 0

        def poll(self):
            return 0

    names = modes["launch"].__globals__
    monkeypatch.setitem(names, "APP", app)
    monkeypatch.setitem(names, "subprocess", SimpleNamespace(**{**vars(subprocess), "Popen": Window}))
    modes["launch"]("offline", {}, home)
    (command, env), done = started
    given = {command[i + 1] for i, word in enumerate(command) if word == "-D"}
    assert command[-1] == str(app) and command[0] == "/usr/bin/sandbox-exec"
    assert {f"APP={app.resolve()}", f"BUNDLE={app.parents[2].resolve()}", f"STUDIO={home.resolve()}",
            f"STATE={modes['ROOT']}"} <= given
    assert done.stdout == "ran\n", done.stderr


@mac
def test_verify_policy_also_checks_the_lock(modes, monkeypatch, tmp_path):
    from studio_server import guard_mac

    names, checked = modes["verify_policy"].__globals__, []
    monkeypatch.setitem(names, "policy", lambda: {})
    monkeypatch.setitem(names, "ROOT", tmp_path / "root")
    monkeypatch.setattr(guard_mac, "check_sandbox", checked.append)
    modes["verify_policy"]("standard", {})
    assert not checked
    with pytest.raises(RuntimeError, match="cannot be checked"):
        modes["verify_policy"]("offline", {})  # no folder: nobody could say that it is protected
    (tmp_path / "root").mkdir()
    with pytest.raises(RuntimeError, match="does not protect"):
        modes["verify_policy"]("offline", {})
    assert not list((tmp_path / "root").iterdir()) and "com.apple.dnssd.service" in checked[0]
    (tmp_path / "root").chmod(0o500)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "root")
    try:
        modes["verify_policy"]("enterprise", {})
    finally:
        (tmp_path / "root").chmod(0o700)


@mac
def test_second_start(studio, modes):
    import fcntl

    studio.root.mkdir(mode=0o700)
    with (studio.root / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        with pytest.raises(studio.Problem, match="running"):
            studio.run()


@mac
@pytest.mark.parametrize("error,key", [(PermissionError("x"), "policy_owner"), (ValueError("tools"), "policy_value"),
                                       (json.JSONDecodeError("x", "", 0), "policy_json")])
def test_unusable_policy_stops_the_start(studio, modes, monkeypatch, error, key):
    def broken():
        raise error

    monkeypatch.setitem(modes["main"].__globals__, "policy", broken)
    with pytest.raises(studio.Problem, match=key):
        studio.run()
    assert not studio.started


@mac
def test_real_encrypted_image(modes, tmp_path):
    """hdiutil itself: an empty throwaway image, wrong and right passphrase, busy volume, damage."""
    vault, image = modes["vault"], tmp_path / "Workspace.sparsebundle"
    mount = vault.attach(image, b"synthetic-passphrase-1")
    try:
        assert modes["mounted"](image)[1] == mount
        (mount / "note.txt").write_text("synthetic")
    finally:
        modes["close_volume"](image)
    assert modes["mounted"](image) is None
    with pytest.raises(subprocess.CalledProcessError) as caught:
        vault.attach(image, b"another-passphrase-2")
    assert modes["wrong_passphrase"](caught.value)
    (image / "token").write_bytes(b"\0" * 512)
    with pytest.raises(subprocess.CalledProcessError) as caught:
        vault.attach(image, b"synthetic-passphrase-1")
    assert not modes["wrong_passphrase"](caught.value)


@mac
def test_a_finder_tag_does_not_stop_the_start_but_a_change_does(modes, tmp_path):
    app = tmp_path / "Test.app"
    (app / "Contents/MacOS").mkdir(parents=True)
    (app / "Contents/Resources").mkdir()
    shutil.copyfile("/usr/bin/true", app / "Contents/MacOS/Test")
    (app / "Contents/MacOS/Test").chmod(0o755)
    (app / "Contents/Resources/file.txt").write_text("a")
    (app / "Contents/Info.plist").write_bytes(plistlib.dumps({"CFBundleExecutable": "Test", "CFBundleIdentifier": "test.studio"}))
    subprocess.run(["/usr/bin/codesign", "--force", "--sign", "-", str(app)], check=True, capture_output=True)
    modes["check_bundle"](app)
    subprocess.run(["/usr/bin/xattr", "-wx", "com.apple.FinderInfo", "00" * 9 + "0c" + "00" * 22, str(app)], check=True)
    modes["check_bundle"](app)
    (app / "Contents/Resources/file.txt").write_text("b")
    with pytest.raises(modes["Problem"], match="signature"):
        modes["check_bundle"](app)


# The table "What each profile allows" in docs/MODES.md: the documentation must say what the server does.
PROFILES = {"open": {}, "none": {"tools": []}, "high": {"profile": "high"}}
TABLE = [
    ("Order an image, change, enlarge", ["/api/jobs", "/api/images/a/aendern", "/api/images/a/hochskalieren"], "yes no no"),
    ("Storyboard, night shift", ["/api/storyboards", "/api/nachtschicht"], "yes no no"),
    ("Dictation, talking with the chat model", ["/api/diktat", "/api/workspace/audio/tts"], "yes no no"),
    ("Speech, singing and music tools", ["/api/workspace/audio/speech"], "yes no no"),
    ("Workflows, schedules, text recognition for images and scanned PDFs", ["/api/workspace/step", "/api/workspace/schedules", "/api/workspace/vision/x"], "no no no"),
    ("Knowledge folders and the agent for a folder (they lie outside the volume)",
     ["/api/wissen/ordner", "/api/wissen/ordner/a/ort", "/api/wissen/neu-indizieren", "/api/agent", "/api/agent/runs", "/api/agent/states/a/restore"], "no no no"),
    ("Run a page the model wrote, with its scripts", ["/api/preview/page"], "no no no"),
    ("Save workspace content", ["/api/workspace/state"], "yes yes yes"),
    ("Bring in chats from other AI apps", ["/api/chat-import", "/api/chat-import/a"], "yes yes no"),
    ("Pass on or import packages with personas, skills and settings, or skills as files",
     ["/api/pack", "/api/pack/read", "/api/pack/apply", "/api/skills/export", "/api/skills/import"], "yes yes no"),
    ("Backup under Settings", ["/api/backup/create"], "no no no"),
    ("Online search, updates, local API, connections (MCP)",
     ["/api/models/hub/search", "/api/update/check", "/v1/models", "/api/connections", "/api/connections/servers/a/start", "/api/chats/a/calls/b"], "no no no"),
]


@pytest.mark.parametrize("name,paths,cells", TABLE, ids=[row[0] for row in TABLE])
def test_the_documented_table_is_what_the_server_does(monkeypatch, name, paths, cells):
    text = (Path(__file__).resolve().parents[2] / "docs/MODES.md").read_text(encoding="utf-8")
    assert f"| {name} | " + " | ".join(cells.split()) + " |" in text
    monkeypatch.setattr(e, "mode", lambda: "enterprise")
    for config, cell in zip(PROFILES.values(), cells.split()):
        monkeypatch.setattr(e, "policy", lambda config=config: config)
        assert [e.blocked("POST", path) for path in paths] == [cell == "no"] * len(paths)


def test_a_refusal_names_the_mode(monkeypatch):
    from studio_server import i18n

    for mode, word in (("offline", "Offline"), ("enterprise", "Enterprise")):
        monkeypatch.setattr(e, "mode", lambda mode=mode: mode)
        assert word in str(i18n.msg(e.denied()))


@pytest.mark.parametrize("rules", [{"tools": []}, {"profile": "high"}, {"tools": ["chat_image"]}])
def test_a_stricter_policy_also_holds_waiting_images(make_app, monkeypatch, rules):
    from fastapi.testclient import TestClient

    app = make_app()
    with TestClient(app, base_url="http://127.0.0.1:8790"):
        studio = app.state.studio
        studio.jobs.user_paused = True
        order = {"prompt": "a small harbour", "preset": "entwurf", "width": 1024, "height": 1024}
        job = studio.jobs.create(**order)
        monkeypatch.setattr(e, "mode", lambda: "enterprise")
        monkeypatch.setattr(e, "policy", lambda: rules)
        with pytest.raises(JobError) as refused:
            studio.jobs.create(prompt="another", preset="entwurf", width=1024, height=1024)
        assert refused.value.status == 403
        assert not e.tool_allowed("chat_image")
        studio.jobs.user_paused = False
        waiting = [studio.jobs.jobs[job["id"]]]
        assert studio.jobs._next_runnable(waiting, set()) is None
        assert waiting[0]["hold"] and waiting[0]["state"] == "wartet"  # kept: a corrected policy lets it run
        monkeypatch.setattr(e, "policy", lambda: {})
        assert studio.jobs._next_runnable(waiting, set()) is waiting[0]
