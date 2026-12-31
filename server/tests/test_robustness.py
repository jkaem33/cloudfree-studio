"""Robustness: stop while waiting/loading, worker errors, sheet counter, size limits."""

import asyncio
import io
import json
import threading

import pytest
from fastapi.testclient import TestClient

from studio_server.assistant import Assistant, Run
from studio_server.chats import ChatStore
from studio_server.images import ImageStore
from studio_server.i18n import msg
from studio_server.llm import Chunk, LLMService, Unresponsive
from studio_server.workbench import Holder, Workbench

from conftest import PNG
from test_jobs import make_manager, new_job

pytestmark = pytest.mark.anyio


# ---- Chat: stop while the answer waits or loads ----------------------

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


async def test_a_waiting_question_says_what_it_waits_for(settings, fake_llm, monkeypatch):
    """The answer in another chat by the name of that chat; Studio's own small work is not called an answer."""
    assistant, wb, _, chats = make_assistant(settings, fake_llm)
    go = threading.Event()
    stream = fake_llm.stream
    monkeypatch.setattr(fake_llm, "stream", lambda *a, **k: (go.wait(5), stream(*a, **k))[1])
    roses, trees = chats.create(None), chats.create(None)
    first = assistant.start_chat(roses["id"], "Wie schneide ich Rosen?", False)
    while (await next_event(first))[0] != "reading":
        pass
    second = assistant.start_chat(trees["id"], "Und Bäume?", False)
    ev, data = await next_event(second)
    assert ev == "waiting" and data["reason"] == msg("assistant.other_answer_in", title=chats.get(roses["id"])["title"])
    go.set()
    await drain(first), await drain(second)

    await wb.acquire(Holder("bild"))
    title = Run(kind="titel")
    assistant._spawn(title, [{"role": "user", "content": "Titel"}], False, None)
    await asyncio.sleep(0.05)
    third = assistant.start_chat(trees["id"], "Noch eins", False)
    wb.release()
    said = [data["reason"] for ev, data in await drain(third) if ev == "waiting"]
    assert msg("assistant.own_work") in said


async def test_stop_while_waiting_for_image_job_frees_chat(settings, fake_llm, log):
    assistant, wb, llm, chats = make_assistant(settings, fake_llm)
    image = Holder("bild", label="Bildauftrag B-0001 läuft in der Bild-Engine", estimate=240)
    await wb.acquire(image)
    chat = chats.create(None)

    run = assistant.start_chat(chat["id"], "Hallo", False)
    ev, data = await next_event(run)
    assert ev == "waiting" and data["holder"] == "bild"

    assert assistant.stop_chat(chat["id"]) is True
    # free at once: a new message gets no 409
    assert not assistant.is_generating(chat["id"])
    events = await drain(run)
    assert events[-1][0] == "done"
    assert events[-1][1]["stats"]["finish_reason"] == "stopped"
    assert wb.waiting == 0 and wb.holder is image  # waiting slot removed, the image job keeps holding

    run2 = assistant.start_chat(chat["id"], "Zweiter Versuch", False)
    ev, _ = await next_event(run2)
    assert ev == "waiting"
    wb.release()  # image job done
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
    # loading continues in the thread, the workbench stays taken until then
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
    # during generation the run stays registered until it is saved
    assert assistant.is_generating(chat["id"])
    events = await drain(run)
    assert events[-1][0] == "done" and events[-1][1]["message"]["stopped"] is True
    assert not assistant.is_generating(chat["id"])


class Hangs:
    """`stream` of a backend that hangs `times` times, after `words`, and is ended for it."""

    def __init__(self, fake, times, words=()):
        self.fake, self.times, self.words, self.stream = fake, times, words, fake.stream
        fake.stream, fake.alive = self, lambda: fake.loaded

    def __call__(self, prompt, max_tokens, **opts):
        if not self.times:
            yield from self.stream(prompt, max_tokens, **opts)
            return
        self.times -= 1
        for n, text in enumerate(self.words, 1):
            yield Chunk(text=text, tokens=n)
        self.fake.loaded = False
        raise Unresponsive(msg("llm.unresponsive"))


async def test_a_model_that_hung_before_the_first_word_starts_again_by_itself(settings, fake_llm, log):
    assistant, wb, llm, chats = make_assistant(settings, fake_llm)
    Hangs(fake_llm, 1)
    chat = chats.create(None)["id"]
    events = await drain(assistant.start_chat(chat, "Hallo", False), 5)
    assert [e for e, _ in events if e != "token"] == ["loading", "reading", "loading", "reading", "done"]
    assert events[-1][1]["message"]["content"] == "Hallo Welt!" and log.count("llm.load") == 2


@pytest.mark.parametrize("times, words", [(2, ()), (1, ("Es war ",))])
async def test_a_model_that_hangs_again_or_in_the_middle_ends_with_a_reason(settings, fake_llm, times, words):
    assistant, wb, llm, chats = make_assistant(settings, fake_llm)
    Hangs(fake_llm, times, words)
    chat = chats.create(None)["id"]
    event, data = (await drain(assistant.start_chat(chat, "Hallo", False), 5))[-1]
    assert event == "error" and data["detail"].startswith("Das Chatmodell hat nicht mehr reagiert, deshalb hat Studio es beendet.")
    assert not assistant.is_generating(chat) and wb.state == "frei"
    last = chats.get(chat)["messages"][-1]
    assert (last["content"], last["error"]) == ("Es war ", data["detail"]) if words else last["answer_error"] == data["detail"]


@pytest.mark.parametrize("words", [(), ("Und ",)])
async def test_a_continued_answer_that_fails_keeps_the_reason(settings, fake_llm, words):
    assistant, _, _, chats = make_assistant(settings, fake_llm)
    chat = chats.create(None)["id"]
    fake_llm.finish_reason = "length"
    await drain(assistant.start_chat(chat, "Hallo", False), 5)
    fake_llm.finish_reason = "stop"
    chats.update_message(chat, chats.get(chat)["messages"][-1]["id"], {"stopped": True})
    Hangs(fake_llm, 2, words)
    event, data = (await drain(assistant.start_continue(chat), 5))[-1]
    last = chats.get(chat)["messages"][-1]
    assert (event, last["error"], last["interrupted"]) == ("error", data["detail"], True) and "stopped" not in last
    assert last["content"] == "Hallo Welt!" + "".join(words)
    # and it can still go on; stopped before the first word, only that is said about it
    run = assistant.start_continue(chat)
    run.request_stop()
    assert (await drain(run, 5))[-1][0] == "done"
    last = chats.get(chat)["messages"][-1]
    assert last["stopped"] is True and "error" not in last and "interrupted" not in last


# ---- The image worker does not die --------------------------------------------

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


# ---- Never reuse sheet numbers ------------------------------------

async def test_sheet_counter_survives_corrupt_jobs_file(settings, fake_llm, fake_engine):
    settings.ensure_dirs()
    store = ImageStore(settings.bilder_dir, settings.bilder_trash_dir)
    store.save(PNG, {"prompt": "p", "seed": 1, "preset": "entwurf", "width": 1216, "height": 896}, "B-0007")
    old = store.save(PNG, {"prompt": "p", "seed": 2, "preset": "entwurf", "width": 1216, "height": 896}, "B-0011")
    store.delete(old["id"])  # lies in the Trash, the number stays taken
    settings.jobs_file.write_text("")  # e.g. after a power loss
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


# ---- Size limit ------------------------------------------------------------

def test_body_is_limited_before_parsing(client):
    r = client.post("/api/prompt-helper", content=b'{"idea": "' + b"A" * 600_000 + b'"}',
                    headers={"content-type": "application/json"})
    assert r.status_code == 413
    assert r.json()["detail"] == "Anfrage ist zu groß."

    def chunks():
        yield b'{"idea": "'
        for _ in range(600):
            yield b"A" * 1024
        yield b'"}'

    r = client.post("/api/prompt-helper", content=chunks(), headers={"content-type": "application/json"})
    assert r.status_code == 413
    # afterwards it continues normally
    assert client.post("/api/chats", json={}).status_code == 201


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


@pytest.fixture
def quiet_main(monkeypatch):
    """main() without global side effects: no log handlers, no SIGHUP handler, lock free again."""
    import os

    import studio_server
    from studio_server import logs

    monkeypatch.setattr(logs, "setup_logging", lambda _d: None)
    monkeypatch.setattr(logs, "reattach_uvicorn", lambda: None)
    monkeypatch.setattr(studio_server, "_hangup_as_terminate", lambda: None)
    yield studio_server
    if studio_server._INSTANCE_LOCK is not None:
        os.close(studio_server._INSTANCE_LOCK)
        studio_server._INSTANCE_LOCK = None


def test_server_binds_loopback_only_and_ignores_forwarded_headers(monkeypatch, tmp_path, quiet_main):
    import uvicorn

    import studio_server

    captured = {}

    def fake_run(self, sockets=None):
        captured["config"] = self.config
        captured["sockets"] = [s.getsockname() for s in sockets]
        for s in sockets:
            s.close()

    monkeypatch.setattr(uvicorn.Server, "run", fake_run)
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "studio"))
    monkeypatch.delenv("STUDIO_HOST", raising=False)
    monkeypatch.setenv("STUDIO_PORT", "0")
    studio_server.main()
    assert captured["config"].proxy_headers is False
    assert captured["config"].forwarded_allow_ips == ""
    assert captured["config"].timeout_keep_alive > 60  # an open page asks at least every 15 seconds
    hosts = {addr[0] for addr in captured["sockets"]}
    assert hosts and hosts <= {"127.0.0.1", "::1"}
    assert "127.0.0.1" in hosts
    # port 0 (test): the host check knows the port actually assigned
    assert captured["config"].port == captured["sockets"][0][1] != 0


@pytest.mark.parametrize("host", ["0.0.0.0", "::", "192.168.1.20", ""])
def test_server_refuses_non_loopback_host(monkeypatch, tmp_path, host, quiet_main):
    import uvicorn

    import studio_server

    monkeypatch.setattr(uvicorn.Server, "run", lambda self, sockets=None: pytest.fail("must not start"))
    monkeypatch.setenv("STUDIO_HOME", str(tmp_path / "studio"))
    monkeypatch.setenv("STUDIO_HOST", host)
    with pytest.raises(SystemExit) as exc:
        studio_server.main()
    assert exc.value.code == 2


def test_forwarded_for_header_is_not_trusted(make_app):
    app = make_app()
    with TestClient(app, base_url="http://evil.example:8790", client=("127.0.0.1", 1)) as c:
        r = c.get("/api/status", headers={"x-forwarded-for": "127.0.0.1", "x-forwarded-host": "localhost:8790"})
    assert r.status_code == 421


# ---- Thumbnails --------------------------------------------------------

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
    # deleting removes the preview too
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
