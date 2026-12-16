"""Robustheit: Stop beim Warten/Laden, Worker-Fehler, Blattzähler, Größenlimits."""

import asyncio
import io
import json
import threading

import pytest
from fastapi.testclient import TestClient

from studio_server import auth as auth_mod
from studio_server.assistant import Assistant
from studio_server.auth import AuthManager
from studio_server.chats import ChatStore
from studio_server.images import ImageStore
from studio_server.llm import LLMService
from studio_server.workbench import Holder, Workbench

from conftest import PNG, lan_client
from test_jobs import make_manager, new_job

pytestmark = pytest.mark.anyio


# ---- Chat: Stop, solange die Antwort wartet oder lädt ----------------------

def make_assistant(settings, fake_llm):
    settings.ensure_dirs()
    wb = Workbench()
    llm = LLMService(fake_llm)
    chats = ChatStore(settings.chats_dir, settings.chats_trash_dir)
    return Assistant(llm=llm, workbench=wb, chats=chats), wb, llm, chats


async def next_event(run, timeout=2.0):
    item = await asyncio.wait_for(run.queue.get(), timeout)
    return item


async def drain(run, timeout=2.0):
    events = []
    while True:
        item = await next_event(run, timeout)
        if item is None:
            return events
        events.append(item)


async def test_stop_while_waiting_for_image_job_frees_chat(settings, fake_llm, log):
    assistant, wb, llm, chats = make_assistant(settings, fake_llm)
    image = Holder("bild", label="Bildauftrag B-0001 läuft in der Bild-Engine", estimate=240)
    await wb.acquire(image)
    chat = chats.create(None)

    run = assistant.start_chat(chat["id"], "Hallo", False)
    ev, data = await next_event(run)
    assert ev == "waiting" and data["holder"] == "bild"

    assert assistant.stop_chat(chat["id"]) is True
    # sofort frei: neue Nachricht bekommt kein 409
    assert not assistant.is_generating(chat["id"])
    events = await drain(run)
    assert events[-1][0] == "done"
    assert events[-1][1]["stats"]["finish_reason"] == "stopped"
    assert wb.waiting == 0 and wb.holder is image  # Warteplatz entfernt, Bildauftrag hält weiter

    run2 = assistant.start_chat(chat["id"], "Zweiter Versuch", False)
    ev, _ = await next_event(run2)
    assert ev == "waiting"
    wb.release()  # Bildauftrag fertig
    events2 = await drain(run2)
    assert events2[-1][0] == "done"
    assert events2[-1][1]["message"]["content"] == "Hallo Welt!"
    assert log.count("llm.generate") == 1
    assert wb.state == "frei"


async def test_stop_while_loading_skips_generation_and_keeps_lock_until_loaded(settings, fake_llm, log):
    fake_llm.load_gate = threading.Event()
    assistant, wb, llm, chats = make_assistant(settings, fake_llm)
    chat = chats.create(None)

    run = assistant.start_chat(chat["id"], "Hallo", False)
    ev, _ = await next_event(run)
    assert ev == "loading"
    assert assistant.stop_chat(chat["id"]) is True
    assert not assistant.is_generating(chat["id"])
    events = await drain(run)
    assert [e for e, _ in events] == ["done"]
    assert events[0][1]["stats"]["finish_reason"] == "stopped"
    # Laden läuft im Thread weiter, die Werkbank bleibt bis dahin belegt
    assert wb.state == "text"
    fake_llm.load_gate.set()
    for _ in range(200):
        await asyncio.sleep(0.01)
        if wb.state == "frei":
            break
    assert wb.state == "frei"
    assert llm.state == "ready"
    assert "llm.generate" not in log
    saved = chats.get(chat["id"])["messages"]
    assert [m["role"] for m in saved] == ["user"]


async def test_stop_while_generating_keeps_run_until_saved(settings, fake_llm):
    fake_llm.script = [f"w{i} " for i in range(300)]
    fake_llm.token_delay = 0.005
    assistant, wb, llm, chats = make_assistant(settings, fake_llm)
    chat = chats.create(None)
    run = assistant.start_chat(chat["id"], "Erzähl", False)
    while True:
        ev, _ = await next_event(run)
        if ev == "token":
            break
    assert assistant.stop_chat(chat["id"]) is True
    # während der Generierung bleibt der Lauf registriert, bis gespeichert ist
    assert assistant.is_generating(chat["id"])
    events = await drain(run)
    assert events[-1][0] == "done" and events[-1][1]["message"]["stopped"] is True
    assert not assistant.is_generating(chat["id"])


# ---- Bild-Worker stirbt nicht --------------------------------------------

async def test_timing_write_error_does_not_lose_image(settings, fake_llm, fake_engine):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)

    def broken(*_a, **_k):
        raise OSError(28, "No space left on device")

    mgr.timing.record = broken
    job = new_job(mgr)
    await mgr.process(job)
    assert job["state"] == "fertig"
    assert mgr.images.get(job["image_id"]) is not None


async def test_worker_survives_unexpected_error_and_continues(settings, fake_llm, fake_engine):
    mgr, bus, *_ = make_manager(settings, fake_llm, fake_engine)
    calls = {"n": 0}
    original = mgr.images.adopt

    def flaky_save(*args, **kwargs):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("kaputt")
        return original(*args, **kwargs)

    mgr.images.adopt = flaky_save
    real_process = mgr.process
    exploded = {"done": False}

    async def process(job):
        if not exploded["done"] and job["sheet"] == "B-0002":
            exploded["done"] = True
            raise ValueError("völlig unerwartet")
        return await real_process(job)

    mgr.process = process
    a, b, c = new_job(mgr), new_job(mgr), new_job(mgr)
    worker = asyncio.create_task(mgr.run_worker())
    try:
        for _ in range(300):
            await asyncio.sleep(0.01)
            if c["state"] == "fertig":
                break
        assert a["state"] == "fehler" and "Bild konnte nicht gespeichert werden" in a["error"]
        assert b["state"] == "fehler" and "Unerwarteter Fehler" in b["error"]
        assert c["state"] == "fertig"
        assert mgr.running() is None
        assert not worker.done()
    finally:
        worker.cancel()


async def test_unwritable_jobs_file_still_publishes_events(settings, fake_llm, fake_engine):
    mgr, bus, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)

    def broken_save():
        raise OSError(28, "No space left on device")

    mgr._save = broken_save
    with bus.subscribe() as q:
        await mgr.process(job)
        states = []
        while not q.empty():
            ev, data = q.get_nowait()
            if ev == "job":
                states.append(data["state"])
    assert job["state"] == "fertig"
    assert states[-1] == "fertig"


# ---- Blattnummern nie wiederverwenden ------------------------------------

async def test_sheet_counter_survives_corrupt_jobs_file(settings, fake_llm, fake_engine):
    settings.ensure_dirs()
    store = ImageStore(settings.bilder_dir, settings.bilder_trash_dir)
    store.save(PNG, {"prompt": "p", "seed": 1, "preset": "entwurf", "width": 1216, "height": 896}, "B-0007")
    old = store.save(PNG, {"prompt": "p", "seed": 2, "preset": "entwurf", "width": 1216, "height": 896}, "B-0011")
    store.delete(old["id"])  # liegt im Papierkorb, Nummer bleibt vergeben
    settings.jobs_file.write_text("")  # z. B. nach Stromausfall
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    assert new_job(mgr)["sheet"] == "B-0012"
    backups = list(settings.daten_dir.glob("jobs.json.defekt-*"))
    assert len(backups) == 1 and backups[0].read_text() == ""


async def test_sheet_counter_without_jobs_file_uses_images(settings, fake_llm, fake_engine):
    settings.ensure_dirs()
    store = ImageStore(settings.bilder_dir, settings.bilder_trash_dir)
    store.save(PNG, {"prompt": "p", "seed": 1, "preset": "entwurf", "width": 1216, "height": 896}, "B-0042")
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    assert new_job(mgr)["sheet"] == "B-0043"
    assert json.loads(settings.jobs_file.read_text())["next_sheet"] == 44


# ---- Größenlimit und Login-Bremse ----------------------------------------

def test_login_body_is_limited_before_parsing(make_app):
    app = make_app()
    with lan_client(app) as c:
        r = c.post("/api/login", content=b'{"code": "' + b"A" * 50_000 + b'"}',
                   headers={"content-type": "application/json"})
        assert r.status_code == 413
        assert r.json()["detail"] == "Anfrage ist zu groß."

        def chunks():
            yield b'{"code": "'
            for _ in range(20):
                yield b"A" * 1024
            yield b'"}'

        r = c.post("/api/login", content=chunks(), headers={"content-type": "application/json"})
        assert r.status_code == 413
        # normale Anmeldung geht weiter
        r = c.post("/api/login", json={"code": app.state.studio.auth.code})
        assert r.status_code == 200


def test_chunked_small_body_is_passed_through(client):
    def chunks():
        yield b'{"title": '
        yield b'"Hallo"}'

    r = client.post("/api/chats", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 201 and r.json()["title"] == "Hallo"


def test_large_chat_message_within_limit_is_accepted(client):
    chat = client.post("/api/chats").json()
    big = "ü" * 100_000  # 200 KB UTF-8
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": big}) as r:
        assert r.status_code == 200
        r.read()
    r = client.post(f"/api/chats/{chat['id']}/messages", content=b"x" * (600 * 1024),
                    headers={"content-type": "application/json"})
    assert r.status_code == 413


def test_failed_attempts_are_pruned_and_bounded(monkeypatch):
    t = {"now": 1_000.0}
    auth = AuthManager(code="ABCDEFGH", secret=b"x" * 32, clock=lambda: t["now"])
    monkeypatch.setattr(auth_mod, "MAX_TRACKED_IPS", 50)
    for i in range(500):
        auth.check_code(f"10.0.{i // 250}.{i % 250}", "FALSCH")
    assert len(auth._attempts) <= 50
    # alte Einträge verfallen
    t["now"] += auth_mod.FAILURE_WINDOW_SECONDS + 1
    auth.check_code("10.9.9.9", "FALSCH")
    assert list(auth._attempts) == ["10.9.9.9"]


def test_server_does_not_trust_forwarded_headers(monkeypatch, tmp_path):
    import uvicorn

    import studio_server

    captured = {}
    monkeypatch.setattr(uvicorn, "run", lambda app, **kw: captured.update(kw))
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "studio"))
    monkeypatch.setenv("STUDIO_HOST", "127.0.0.1")
    studio_server.main()
    assert captured["proxy_headers"] is False
    assert captured["forwarded_allow_ips"] == ""


def test_forwarded_for_header_does_not_bypass_brake(make_app):
    app = make_app()
    with TestClient(app, base_url="http://evil.example:8790", client=("127.0.0.1", 1)) as c:
        codes = [
            c.post("/api/login", json={"code": "FALSCH99"}, headers={"x-forwarded-for": f"10.0.0.{i}"}).status_code
            for i in range(6)
        ]
    assert codes[-1] == 429


# ---- Vorschaubilder --------------------------------------------------------

def real_png(w=1216, h=896) -> bytes:
    from PIL import Image

    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 80, 40)).save(buf, "PNG")
    return buf.getvalue()


def test_thumbnail_is_small_webp_and_cached(client, settings):
    from PIL import Image

    store = ImageStore(settings.bilder_dir, settings.bilder_trash_dir)
    img = store.save(real_png(), {"prompt": "p", "seed": 1, "preset": "entwurf", "width": 1216, "height": 896}, "B-0001")
    listed = client.get("/api/images").json()["items"][0]
    assert listed["thumb_url"] == f"/media/vorschau/{img['file']}"
    r = client.get(listed["thumb_url"])
    assert r.status_code == 200 and r.headers["content-type"] == "image/webp"
    assert "immutable" in r.headers["cache-control"]
    with Image.open(io.BytesIO(r.content)) as t:
        assert max(t.size) == 512
    cached = settings.vorschau_dir / f"{img['id']}.webp"
    assert cached.is_file()
    # Löschen entfernt auch die Vorschau
    assert client.delete(f"/api/images/{img['id']}").status_code == 204
    assert not cached.exists()
    assert client.get(listed["thumb_url"]).status_code == 404


def test_thumbnail_falls_back_to_original_and_blocks_traversal(client, settings):
    store = ImageStore(settings.bilder_dir, settings.bilder_trash_dir)
    img = store.save(PNG, {"prompt": "p", "seed": 1, "preset": "entwurf", "width": 1216, "height": 896}, "B-0001")
    r = client.get(f"/media/vorschau/{img['file']}")
    assert r.status_code == 200 and r.content == PNG
    for path in ("/media/vorschau/..%2F..%2Fdaten%2Fjobs.json", "/media/vorschau/x.json", "/media/vorschau/fehlt.png"):
        assert client.get(path).status_code == 404, path
