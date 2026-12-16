"""Chat-Stream fortsetzen: nummerierte Ereignisse, `GET /api/chats/{id}/stream?after=n`."""

from __future__ import annotations

import asyncio
import json

import pytest
from fastapi.testclient import TestClient

from studio_server.assistant import Assistant, Run
from studio_server.chats import ChatStore
from studio_server.llm import LLMService
from studio_server.workbench import Workbench

from conftest import wait_for


def read_sse_ids(response, stop_after: int | None = None) -> list[tuple[str | None, str, object]]:
    """(id, event, data) je Ereignis; mit `stop_after` nach so vielen Ereignissen aufhören."""
    out: list[tuple[str | None, str, object]] = []
    ev_id, event, data = None, None, []
    for line in response.iter_lines():
        if line == "":
            if event is not None or data:
                out.append((ev_id, event or "message", json.loads("\n".join(data)) if data else None))
                if stop_after is not None and len(out) >= stop_after:
                    return out
            ev_id, event, data = None, None, []
            continue
        if line.startswith(":"):
            continue
        key, _, value = line.partition(":")
        value = value[1:] if value.startswith(" ") else value
        if key == "id":
            ev_id = value
        elif key == "event":
            event = value
        elif key == "data":
            data.append(value)
    if event is not None or data:
        out.append((ev_id, event or "message", json.loads("\n".join(data)) if data else None))
    return out


def split_id(ev_id: str) -> tuple[str, int]:
    run, _, seq = ev_id.rpartition("-")
    return run, int(seq)


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


# ---- Ereignisprotokoll eines Laufs ---------------------------------------



@pytest.mark.anyio
async def test_run_log_numbers_events_and_replays_after_n():
    run = Run(kind="chat", chat_id="c1")
    run.emit("loading", {"model": "x"})
    run.emit("token", {"text": "A"})
    run.emit("token", {"text": "B"})
    assert run.last_seq == 3
    assert [e[0] for e in run.events] == [1, 2, 3]

    seen: list[tuple[int, str]] = []

    async def reader(after: int):
        async for seq, event, _ in run.follow(after):
            seen.append((seq, event))

    task = asyncio.create_task(reader(1))
    await asyncio.sleep(0.01)
    # zwei Ereignisse nachgeholt, wartet jetzt live
    assert seen == [(2, "token"), (3, "token")]
    run.emit("done", {"stats": {}})
    run.close()
    await asyncio.wait_for(task, 1)
    assert seen[-1] == (4, "done")
    # nach dem Schließen kommt nichts mehr dazu
    run.emit("token", {"text": "zu spät"})
    assert run.last_seq == 4


@pytest.mark.anyio
async def test_run_log_serves_several_readers_and_far_after():
    run = Run(kind="chat", chat_id="c1")
    a, b = run.queue, Run.queue.fget(run)  # gleicher Standard-Leser
    assert a is b
    run.emit("token", {"text": "x"})
    first = await asyncio.wait_for(a.get(), 1)
    assert first == ("token", {"text": "x"})

    # zwei unabhängige Leser, einer davon „aus der Zukunft“ (after > last_seq)
    got: dict[str, list[int]] = {"early": [], "late": []}

    async def follow(name: str, after: int):
        async for seq, _, _ in run.follow(after):
            got[name].append(seq)

    t1 = asyncio.create_task(follow("early", 0))
    t2 = asyncio.create_task(follow("late", 5))
    for i in range(6):
        run.emit("token", {"text": str(i)})
        await asyncio.sleep(0)
    run.close()
    await asyncio.wait_for(asyncio.gather(t1, t2), 1)
    assert got["early"] == list(range(1, 8))
    assert got["late"] == [6, 7]
    assert await asyncio.wait_for(a.get(), 1) == ("token", {"text": "0"})


@pytest.mark.anyio
async def test_assistant_keeps_finished_run_for_resume(settings, fake_llm):
    settings.ensure_dirs()
    chats = ChatStore(settings.chats_dir, settings.chats_trash_dir)
    assistant = Assistant(llm=LLMService(fake_llm), workbench=Workbench(), chats=chats)
    chat = chats.create(None)
    run = assistant.start_chat(chat["id"], "Hallo", False)
    assert assistant.find_run(chat["id"]) is run
    assert assistant.find_run(chat["id"], run.id) is run
    assert assistant.find_run(chat["id"], "anderer") is None
    await asyncio.wait_for(run.task, 5)
    assert not assistant.is_generating(chat["id"])
    # beendet, aber noch fortsetzbar
    assert assistant.find_run(chat["id"]) is run
    assert assistant.find_run(chat["id"], run.id) is run
    assert assistant.find_run("fremder-chat", run.id) is None
    assert run.events[-1][1] == "done"
    # nach Ablauf der Frist vergessen
    assistant.resume_keep_seconds = 0.0
    await asyncio.sleep(0.01)
    assert assistant.find_run(chat["id"]) is None
    await assistant.shutdown()


# ---- API ------------------------------------------------------------------

def test_chat_events_carry_run_and_sequence(client):
    chat = client.post("/api/chats").json()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hi"}) as r:
        events = read_sse_ids(r)
    assert [e[1] for e in events] == ["loading", "token", "token", "token", "done"]
    ids = [split_id(e[0]) for e in events]
    runs = {run for run, _ in ids}
    assert len(runs) == 1 and len(runs.pop()) == 12
    assert [seq for _, seq in ids] == [1, 2, 3, 4, 5]


def test_resume_after_finished_answer_replays_the_tail(client):
    chat = client.post("/api/chats").json()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hi"}) as r:
        events = read_sse_ids(r)
    run, _ = split_id(events[0][0])
    with client.stream("GET", f"/api/chats/{chat['id']}/stream?run={run}&after=2") as r:
        assert r.status_code == 200
        assert r.headers["content-type"].startswith("text/event-stream")
        tail = read_sse_ids(r)
    assert [(split_id(i)[1], ev) for i, ev, _ in tail] == [(3, "token"), (4, "token"), (5, "done")]
    assert tail[-1][2]["message"]["content"] == "Hallo Welt!"
    # ohne run-Parameter: der zuletzt beendete Lauf dieses Chats
    with client.stream("GET", f"/api/chats/{chat['id']}/stream?after=4") as r:
        assert [ev for _, ev, _ in read_sse_ids(r)] == ["done"]
    # nach dem letzten Ereignis: leer, Stream endet sofort
    with client.stream("GET", f"/api/chats/{chat['id']}/stream?run={run}&after=5") as r:
        assert read_sse_ids(r) == []


def test_resume_mid_answer_after_the_connection_dropped(make_app, fake_llm, settings):
    fake_llm.script = [f"w{i} " for i in range(12)]
    fake_llm.token_delay = 0.05
    app = make_app()
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Erzähl"}) as r:
            first = read_sse_ids(r, stop_after=4)  # loading + 3 Tokens, dann bricht die Verbindung ab
        run, last = split_id(first[-1][0])
        assert last == 4
        # die Antwort läuft auf dem Mac weiter
        assert client.get(f"/api/chats/{chat['id']}").json()["generating"] is True
        with client.stream("GET", f"/api/chats/{chat['id']}/stream?run={run}&after={last}") as r:
            rest = read_sse_ids(r)
        seqs = [split_id(i)[1] for i, _, _ in rest]
        assert seqs == list(range(5, 5 + len(rest)))  # lückenlos, ohne Doppelte
        assert rest[-1][1] == "done"
        text = "".join(d["text"] for _, ev, d in first + rest if ev == "token")
        assert text == "".join(fake_llm.script)
        saved = client.get(f"/api/chats/{chat['id']}").json()
        assert saved["generating"] is False
        assert saved["messages"][-1]["content"] == "".join(fake_llm.script).strip()


def test_resume_attaches_live_from_the_start(make_app, fake_llm):
    """Neu geladener Tab: after=0 liefert den ganzen bisherigen Text und dann live weiter."""
    fake_llm.script = [f"t{i}" for i in range(8)]
    fake_llm.token_delay = 0.05
    app = make_app()
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Los"}) as r:
            read_sse_ids(r, stop_after=2)
        wait_for(lambda: fake_llm.yielded >= 4, timeout=3)
        with client.stream("GET", f"/api/chats/{chat['id']}/stream") as r:
            events = read_sse_ids(r)
        assert [split_id(i)[1] for i, _, _ in events] == list(range(1, len(events) + 1))
        assert "".join(d["text"] for _, ev, d in events if ev == "token") == "".join(fake_llm.script)
        assert events[-1][1] == "done"


def test_resume_errors(client, make_app):
    chat = client.post("/api/chats").json()
    # kein Lauf in diesem Chat
    r = client.get(f"/api/chats/{chat['id']}/stream")
    assert r.status_code == 404 and r.json()["detail"] == "In diesem Chat entsteht gerade keine Antwort."
    # unbekannter Chat
    r = client.get(f"/api/chats/{'ab' * 16}/stream")
    assert r.status_code == 404 and r.json()["detail"] == "Chat nicht gefunden."
    # negative Nummer
    assert client.get(f"/api/chats/{chat['id']}/stream?after=-1").status_code == 422
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hi"}) as r:
        events = read_sse_ids(r)
    run, _ = split_id(events[0][0])
    # fremde Lauf-ID: keine andere Antwort unterschieben
    assert client.get(f"/api/chats/{chat['id']}/stream?run=0123456789ab").status_code == 404
    # Lauf-ID aus einem anderen Chat
    other = client.post("/api/chats").json()
    assert client.get(f"/api/chats/{other['id']}/stream?run={run}").status_code == 404
    # nach Ablauf der Frist ist der Lauf vergessen; die gespeicherte Antwort bleibt
    client.app.state.studio.assistant.resume_keep_seconds = 0.0
    assert client.get(f"/api/chats/{chat['id']}/stream?run={run}").status_code == 404
    assert client.get(f"/api/chats/{chat['id']}").json()["messages"][-1]["content"] == "Hallo Welt!"


def test_resume_requires_local_host(client):
    chat = client.post("/api/chats").json()
    r = client.get(f"/api/chats/{chat['id']}/stream", headers={"host": "studio.example:8790"})
    assert r.status_code == 421
    r = client.get(f"/api/chats/{chat['id']}/stream", headers={"sec-fetch-site": "cross-site"})
    assert r.status_code == 403


def test_prompt_helper_events_are_numbered_too(client):
    with client.stream("POST", "/api/prompt-helper", json={"idea": "Fuchs"}) as r:
        events = read_sse_ids(r)
    assert events[-1][1] == "done"
    assert [split_id(i)[1] for i, _, _ in events] == list(range(1, len(events) + 1))
