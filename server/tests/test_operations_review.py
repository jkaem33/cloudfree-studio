"""Fixes from the review of the operations package: single instance, cancelling during
the pre-check, engine check lock, manifest findings, chat shape, measurements, export,
log permissions and diagnostics."""

from __future__ import annotations

import errno
import http.server
import io
import json
import logging
import os
import socket
import threading
import time
import zipfile
from types import SimpleNamespace

import pytest

import studio_server
from studio_server import engine_check, logs
from studio_server.operations import ENGINE_CHECK_LOCK, GB, read_engine_check_lock
from studio_server.chats import ChatStore
from studio_server.engine import ENGINE_SHA256, ENGINE_VERSION, release_sha256
from studio_server.export import iter_export
from studio_server.integrity import ModelManifest

from conftest import quiet_betrieb, read_sse, wait_for, mode_is

JOB = {"prompt": "a lighthouse at dusk", "preset": "entwurf", "width": 1216, "height": 896}
BATTERY = {"source": "akku", "percent": 50, "charging": False, "has_battery": True}


def open_client(app):
    from fastapi.testclient import TestClient

    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


# ---- Only one Studio per data folder and port ------------------------------------------------
@pytest.fixture
def quiet_main(monkeypatch):
    monkeypatch.setattr(logs, "setup_logging", lambda _d: None)
    monkeypatch.setattr(logs, "reattach_uvicorn", lambda: None)
    monkeypatch.setattr(studio_server, "_hangup_as_terminate", lambda: None)

    def no_app(*_a, **_k):
        pytest.fail("create_app must not run")

    import studio_server.app as app_mod

    monkeypatch.setattr(app_mod, "create_app", no_app)
    yield
    if studio_server._INSTANCE_LOCK is not None:
        os.close(studio_server._INSTANCE_LOCK)
        studio_server._INSTANCE_LOCK = None


def test_second_loopback_bind_on_same_port_fails():
    first = studio_server.loopback_sockets("127.0.0.1", 0)
    try:
        port = first[0].getsockname()[1]
        with pytest.raises(OSError):
            studio_server.loopback_sockets("127.0.0.1", port)
    finally:
        for s in first:
            s.close()


def test_main_refuses_when_wildcard_listener_holds_port(monkeypatch, tmp_path, quiet_main):
    """Old Studio on 0.0.0.0 (with SO_REUSEADDR): macOS allows a 127.0.0.1 bind next to it."""
    wild = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    wild.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    wild.bind(("0.0.0.0", 0))
    wild.listen(8)
    port = wild.getsockname()[1]
    try:
        monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "studio"))
        monkeypatch.delenv("STUDIO_HOST", raising=False)
        monkeypatch.setenv("STUDIO_PORT", str(port))
        with pytest.raises(SystemExit) as exc:
            studio_server.main()
        assert exc.value.code == 1
    finally:
        wild.close()


def test_main_names_the_address_that_is_taken(monkeypatch, tmp_path, quiet_main, capsys):
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "studio"))
    monkeypatch.delenv("STUDIO_HOST", raising=False)
    monkeypatch.setenv("STUDIO_PORT", str(_free_port()))

    def taken(_host, _port):
        raise OSError(98, "Address already in use", "::1")

    monkeypatch.setattr(studio_server, "loopback_sockets", taken)
    with pytest.raises(SystemExit) as exc:
        studio_server.main()
    assert exc.value.code == 1 and "on ::1 is not free (Address already in use)" in capsys.readouterr().err


def test_main_refuses_second_instance_with_same_home(monkeypatch, tmp_path, quiet_main, capsys):
    home = tmp_path / "studio"
    held = studio_server.acquire_instance_lock(home / "daten" / "studio.lock")
    try:
        monkeypatch.setenv("STUDIO_HOME", str(home))
        monkeypatch.delenv("STUDIO_HOST", raising=False)
        monkeypatch.setenv("STUDIO_PORT", str(_free_port()))  # another port, same data folder
        with pytest.raises(SystemExit) as exc:
            studio_server.main()
        assert exc.value.code == 1
        # start-up output follows the stored language: English without a setting
        assert "already running" in capsys.readouterr().err
    finally:
        os.close(held)
    # afterwards the lock is free again
    again = studio_server.acquire_instance_lock(home / "daten" / "studio.lock")
    os.close(again)


@pytest.mark.parametrize("lang,words", [("en", "drive with the Studio folder is full"), ("de", "Platte mit dem Studio-Ordner ist voll")])
def test_main_names_a_full_drive_and_the_way_out(monkeypatch, tmp_path, quiet_main, capsys, lang, words):
    home = tmp_path / "studio"
    (home / "daten").mkdir(parents=True)
    (home / "daten" / "einstellungen.json").write_text(json.dumps({"language": lang}))
    monkeypatch.setenv("STUDIO_HOME", str(home))
    monkeypatch.delenv("STUDIO_HOST", raising=False)
    monkeypatch.setenv("STUDIO_PORT", str(_free_port()))

    def full(*_):
        raise OSError(errno.ENOSPC, "No space left on device")

    monkeypatch.setattr(studio_server, "acquire_instance_lock", full)
    with pytest.raises(SystemExit) as exc:
        studio_server.main()
    said = capsys.readouterr().err
    assert exc.value.code == 1 and words in said and str(home) in said and "lock" not in said.lower()


# ---- Cancelling during the pre-check -----------------------------------------------------------
class GatedMemory:
    """memory_reader that, after `arm()`, blocks on the next call until `release()`."""

    def __init__(self, available=20 * GB):
        self.available = available
        self.calls = 0
        self.armed = False
        self.entered = threading.Event()
        self.go = threading.Event()

    def __call__(self):
        self.calls += 1
        if self.armed:
            self.armed = False
            self.entered.set()
            self.go.wait(5)
        return {"available": self.available, "pressure": "normal"}


def test_cancel_during_memory_probe_never_renders(make_app, fake_engine, settings):
    mem = GatedMemory()
    betrieb = quiet_betrieb(settings.home, memory_reader=mem, memory_poll=0.02)
    app = make_app(betrieb=betrieb)
    with open_client(app) as client:
        wait_for(lambda: mem.calls >= 1)  # the first measurement at startup is through
        mem.armed = True
        job = client.post("/api/jobs", json=JOB).json()
        assert mem.entered.wait(5)
        assert client.delete(f"/api/jobs/{job['id']}").json()["state"] == "abgebrochen"
        mem.go.set()  # memory is free now: the run must still not start
        wait_for(lambda: app.state.studio.workbench.state == "frei")
        time.sleep(0.1)
        assert fake_engine.calls == []
        assert client.get(f"/api/jobs/{job['id']}").json()["state"] == "abgebrochen"


def test_low_disk_does_not_unload_qwen(make_app, fake_engine, fake_llm, settings):
    disk = {"free": 1 * GB, "total": 100 * GB}
    app = make_app(betrieb=quiet_betrieb(settings.home, disk_reader=lambda _p: dict(disk)))
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo"}) as r:
            read_sse(r)
        assert client.get("/api/status").json()["llm"]["state"] == "ready"
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "platz")
        assert client.get("/api/status").json()["llm"]["state"] == "ready"
        assert "llm.unload" not in fake_llm.log
        assert fake_engine.calls == []


def test_later_set_during_memory_wait_requeues(make_app, fake_engine, settings):
    from conftest import AC_POWER

    power = {**AC_POWER, **BATTERY}
    mem = {"available": 1 * GB, "pressure": "normal"}
    betrieb = quiet_betrieb(settings.home, power_reader=lambda: dict(power), memory_reader=lambda: dict(mem),
                            memory_poll=0.02, cooldown_seconds=0)
    app = make_app(betrieb=betrieb)
    with open_client(app) as client:
        betrieb.refresh()
        job = client.post("/api/jobs", json=JOB).json()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "speicher")
        r = client.patch(f"/api/jobs/{job['id']}", json={"spaeter": "netzteil"})
        assert r.status_code == 200
        mem["available"] = 40 * GB
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "spaeter")
        time.sleep(0.15)
        assert fake_engine.calls == []  # waits for the power supply instead of starting at once
        power["source"] = "netzteil"
        betrieb.refresh()
        app.state.studio.jobs.wake()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")


# ---- Engine check: lock and fail-closed ---------------------------------------------------
class _Handler(http.server.BaseHTTPRequestHandler):
    mode = "500"

    def do_GET(self):  # noqa: N802
        if self.mode == "500":
            self.send_response(500)
            self.end_headers()
            self.wfile.write(b"kaputt")
        elif self.mode == "html":
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b"<html>nicht Studio</html>")
        elif self.mode == "busy":
            body = json.dumps({"llm": {"state": "unloaded"}, "queue": {"waiting": 0, "running": None},
                               "workbench": "chat"}).encode()
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

    def log_message(self, *_a):
        pass


@pytest.mark.parametrize("mode,needle", [("500", "HTTP 500"), ("html", "nicht Cloudfree Studio"), ("busy", "arbeitet gerade")])
def test_studio_busy_fails_closed(mode, needle):
    handler = type("H", (_Handler,), {"mode": mode})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    try:
        reason = engine_check.studio_busy(server.server_address[1])
        assert reason and needle in reason
    finally:
        server.shutdown()
        server.server_close()


def test_studio_busy_timeout_counts_as_busy_and_refused_as_free():
    silent = socket.socket()
    silent.bind(("127.0.0.1", 0))
    silent.listen(1)  # accepts, never answers
    try:
        reason = engine_check.studio_busy(silent.getsockname()[1], timeout=0.3)
        assert reason and "nicht eindeutig" in reason
    finally:
        silent.close()
    assert engine_check.studio_busy(_free_port()) is None


def test_engine_check_lock_pauses_queue_and_chat_load(make_app, fake_engine, fake_llm, settings):
    app = make_app()
    lock = settings.engine_root / ENGINE_CHECK_LOCK
    settings.engine_root.mkdir(parents=True, exist_ok=True)
    lock.write_text(f"{os.getpid()}\n")
    try:
        with open_client(app) as client:
            job = client.post("/api/jobs", json=JOB).json()
            wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["hold_kind"] == "engine")
            assert client.get("/api/status").json()["betrieb"]["pause_kind"] == "engine"
            assert fake_engine.calls == []
            chat = client.post("/api/chats").json()
            with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo"}) as r:
                events = read_sse(r)
            assert events[-1][0] == "error" and "geprüft" in events[-1][1]["detail"]
            assert "llm.load" not in fake_llm.log
            lock.unlink()
            app.state.studio.betrieb.refresh()
            app.state.studio.jobs.wake()
            wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
    finally:
        if lock.exists():
            lock.unlink()


def test_stale_engine_check_lock_is_ignored(tmp_path):
    lock = tmp_path / ENGINE_CHECK_LOCK
    assert read_engine_check_lock(lock) is None
    lock.write_text("999999\n")  # does not exist
    assert read_engine_check_lock(lock) is None
    lock.write_text("unsinn")
    assert read_engine_check_lock(lock) is None
    lock.write_text(f"{os.getpid()}\n")
    assert read_engine_check_lock(lock) == os.getpid()


def _engine_home(tmp_path):
    home = tmp_path / "studio"
    for v in ("v1",):
        d = home / "engine" / v
        d.mkdir(parents=True)
        (d / "draw-things-cli").write_text("#!/bin/sh\n")
        (d / "draw-things-cli").chmod(0o755)
    ref = home / "engine" / "referenz"
    ref.mkdir()
    (ref / "prompt.txt").write_text("x")
    return home


def test_engine_check_refuses_reference_plus_release_for_new_version(tmp_path, monkeypatch):
    home = _engine_home(tmp_path)
    monkeypatch.setattr(engine_check, "studio_busy", lambda port: pytest.fail("must not ask at all"))
    with pytest.raises(engine_check.CheckError) as err:
        engine_check.run_check(home=home, version="v1", presets=["entwurf"], release=True,
                                 make_reference=True, min_free_gb=0, say=lambda _m: None)
    assert err.value.code == 2 and "--referenz-anlegen" in str(err.value)


def test_engine_check_holds_lock_and_refuses_parallel_check(tmp_path, monkeypatch):
    home = _engine_home(tmp_path)
    lock = home / "engine" / ENGINE_CHECK_LOCK
    seen = {}

    def busy(port):
        seen["lock"] = read_engine_check_lock(lock)
        return "Qwen ist in Studio geladen."

    monkeypatch.setattr(engine_check, "studio_busy", busy)
    with pytest.raises(engine_check.CheckError) as err:
        engine_check.run_check(home=home, version="v1", presets=["entwurf"], min_free_gb=0, say=lambda _m: None)
    assert err.value.code == 3
    assert seen["lock"] == os.getpid()  # the lock was already there when Studio asked
    assert not lock.exists()  # and is gone afterwards

    lock.write_text(f"{os.getppid()}\n")  # another, live check
    with pytest.raises(engine_check.CheckError) as err:
        engine_check.run_check(home=home, version="v1", presets=["entwurf"], min_free_gb=0, say=lambda _m: None)
    assert err.value.code == 3 and "andere Engine-Prüfung" in str(err.value)
    assert lock.read_text().strip() == str(os.getppid())


def test_builtin_engine_hash_ignores_releases_file(tmp_path):
    root = tmp_path / "engine"
    root.mkdir()
    (root / "freigaben.json").write_text(json.dumps({
        ENGINE_VERSION: {"sha256": "0" * 64},
        "v99": {"sha256": "a" * 64},
    }))
    assert release_sha256(root, ENGINE_VERSION) == ENGINE_SHA256
    assert release_sha256(root, "v99") == "a" * 64
    assert release_sha256(root, "v100") is None


# ---- Model manifest: a finding survives the restart ---------------------------------------------
async def _drain(m: ModelManifest):
    import asyncio

    task = asyncio.create_task(m.run())
    try:
        for _ in range(300):
            await asyncio.sleep(0.01)
            if not m.pending and not m.running:
                break
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


@pytest.mark.anyio
async def test_checksum_mismatch_survives_restart_with_preserved_mtime(tmp_path):
    models = tmp_path / "modelle"
    models.mkdir()
    f = models / "a.ckpt"
    f.write_bytes(b"A" * 1000)
    mf = tmp_path / "daten" / "modell-manifest.json"
    m = ModelManifest(mf, [models], base=tmp_path)
    m.quick_check()
    await _drain(m)
    st = f.stat()
    f.write_bytes(b"X" * 1000)  # same size …
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))  # … and same time
    assert m.request_full_check()
    await _drain(m)
    assert m.view()["problems"] == [{"file": "modelle/a.ckpt", "problem": "Prüfsumme weicht ab"}]

    m2 = ModelManifest(mf, [models], base=tmp_path)  # restart
    m2.quick_check()
    assert m2.view()["state"] == "abweichend"
    assert m2.view()["problems"] == [{"file": "modelle/a.ckpt", "problem": "Prüfsumme weicht ab"}]

    # file put back: hashed again, finding gone
    f.write_bytes(b"A" * 1000)
    m3 = ModelManifest(mf, [models], base=tmp_path)
    m3.quick_check()
    await _drain(m3)
    assert m3.view()["state"] == "ok"
    assert "mismatch" not in json.loads(mf.read_text())["files"]["modelle/a.ckpt"]


# ---- Chats: malformed messages -----------------------------------------------------------
@pytest.mark.parametrize("messages", [[1], [None], [{"content": "ohne Rolle"}], [{"role": "user", "content": 5}]])
def test_wrong_shaped_messages_are_quarantined(tmp_path, messages):
    store = ChatStore(tmp_path / "chats", tmp_path / "papierkorb", tmp_path / "defekt")
    store.dir.mkdir(parents=True)
    cid = "a" * 16
    (store.dir / f"{cid}.json").write_text(json.dumps({"id": cid, "title": "x", "messages": messages}))
    assert store.get(cid) is None
    assert [b["file"] for b in store.broken_view()] == [f"daten/chats/{cid}.json"]


def test_wrong_shaped_chat_gives_note_not_500(client, settings):
    cid = "b" * 16
    settings.chats_dir.mkdir(parents=True, exist_ok=True)
    (settings.chats_dir / f"{cid}.json").write_text(json.dumps({"id": cid, "title": "x", "messages": [None]}))
    assert client.get(f"/api/chats/{cid}").status_code == 404
    assert client.get("/api/chats").status_code == 200
    assert client.get("/api/status").json()["betrieb"]["broken_chats"]


# ---- Measurements: first token with load time ------------------------------------------------------------
def test_first_token_with_load_includes_load_time(make_app, fake_llm, settings):
    # The 0.4 s count from the moment the model loads: a timer started before the request is too short on a busy computer
    fake_llm.load_gate = SimpleNamespace(wait=lambda *_: time.sleep(0.4) or True)
    app = make_app()
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo"}) as r:
            read_sse(r)
        fake_llm.load_gate = None
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Noch mal"}) as r:
            read_sse(r)
        d = client.get("/api/diagnose").json()["metrics"]["chat"]
    runs = json.loads(settings.metrics_file.read_text())["chat"]
    cold = [c for c in runs if c["loaded"]]
    warm = [c for c in runs if not c["loaded"]]
    assert cold and warm
    assert cold[0]["first_token_seconds"] >= 0.35 and cold[0]["load_seconds"] >= 0.35
    assert warm[0]["first_token_seconds"] < cold[0]["first_token_seconds"]
    assert d["median_first_token_seconds_with_load"] >= 0.35


# ---- Export: vanished image ---------------------------------------------------------------------------
class _Images:
    def __init__(self, base):
        self.base = base
        self.items = []

    def all(self):
        return list(self.items)

    def media_path(self, name):
        return self.base / name  # like ImageStore, only without the existence check (the file disappears afterwards)


def test_export_skips_vanished_image_and_notes_it(tmp_path):
    images = _Images(tmp_path)
    (tmp_path / "B-0001.png").write_bytes(b"\x89PNG eins")
    images.items = [
        {"id": "i1", "file": "B-0001.png", "prompt": "eins"},
        {"id": "i2", "file": "B-0002.png", "prompt": "weg"},  # already moved into the Trash
    ]
    data = b"".join(iter_export(chats=None, images=images))
    zf = zipfile.ZipFile(io.BytesIO(data))
    names = set(zf.namelist())
    assert "bilder/B-0001.png" in names and "bilder/i1.json" in names
    assert "bilder/B-0002.png" not in names and "bilder/i2.json" not in names
    readme = zf.read("LIESMICH.txt").decode()
    assert "Übersprungen" in readme and "B-0002.png" in readme and "Bilder: 1" in readme


# ---- The log file stays private after rotating ---------------------------------------------------------------
def test_rotated_log_files_stay_private(tmp_path):
    old = os.umask(0o022)
    try:
        path = tmp_path / "logs" / "studio.log"
        path.parent.mkdir()
        h = logs.PrivateRotatingFileHandler(path, maxBytes=200, backupCount=2, encoding="utf-8")
        lg = logging.getLogger("studio.rotiertest")
        lg.propagate = False
        lg.addHandler(h)
        try:
            for i in range(30):
                lg.warning("Zeile %d mit etwas Text, damit es rotiert", i)
        finally:
            lg.removeHandler(h)
            h.close()
            lg.propagate = True
    finally:
        os.umask(old)
    assert (tmp_path / "logs" / "studio.log.1").exists()
    for p in (path, tmp_path / "logs" / "studio.log.1", tmp_path / "logs" / "studio.log.2"):
        assert mode_is(p, 0o600), p.name


def test_teardown_logging_removes_handlers(tmp_path):
    root = logging.getLogger()
    before_root = list(root.handlers)
    before_uv = list(logging.getLogger("uvicorn").handlers)
    level = root.level
    try:
        logs.setup_logging(tmp_path / "logs")
        logs.reattach_uvicorn()
        assert len(root.handlers) > len(before_root)
    finally:
        logs.teardown_logging()
        root.setLevel(level)
    assert root.handlers == before_root
    assert logging.getLogger("uvicorn").handlers == before_uv
    assert mode_is(tmp_path / "logs", 0o700)
