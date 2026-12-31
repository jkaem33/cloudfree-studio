"""Bookmarks, archive, unseen answers (chat_shelf.py) and manners of answering (answer_manners.py)."""

from __future__ import annotations

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest
from conftest import read_sse, wait_for
from fastapi.testclient import TestClient

from studio_server import answer_manners, chat_shelf, i18n
from studio_server.chat_context import ChatContext


def ask(client, chat_id: str, text: str = "Wie spät ist es?") -> dict:
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": text}) as r:
        assert r.status_code == 200, r.read()
        events = read_sse(r)
    done = [d for e, d in events if e == "done"]
    assert done, events
    return done[0]["message"]


def new_chat(client, **body) -> str:
    r = client.post("/api/chats", json=body)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def row(client, chat_id: str) -> dict:
    return next(c for c in client.get("/api/chats").json() if c["id"] == chat_id)


def chat_file(settings, chat_id: str):
    return settings.data_path("chats") / f"{chat_id}.json"


# ---- Bookmarks ---------------------------------------------------------------
def mark(client, chat_id: str, message_id: str, on: bool = True):
    return client.put(f"/api/chats/{chat_id}/messages/{message_id}/bookmark", json={"on": on})


def test_bookmark_lives_with_the_answer_and_is_listed(client, settings):
    first = new_chat(client)
    answer = ask(client, first, "Welche Pumpe?")
    before = row(client, first)["updated_at"]
    assert client.get("/api/bookmarks").json() == {"bookmarks": []}
    r = mark(client, first, answer["id"])
    assert r.status_code == 200 and r.json()["bookmarked_at"]
    [entry] = client.get("/api/bookmarks").json()["bookmarks"]
    assert (entry["chat_id"], entry["message_id"], entry["question"]) == (first, answer["id"], "Welche Pumpe?")
    assert entry["preview"] == "Hallo Welt!" and entry["temporary"] is False
    # it is no change of the chat, and it is part of its file (backup, export)
    assert row(client, first)["updated_at"] == before
    assert json.loads(chat_file(settings, first).read_text("utf-8"))["messages"][1]["bookmarked_at"]
    # twice keeps the first time
    assert mark(client, first, answer["id"]).json()["bookmarked_at"] == entry["bookmarked_at"]
    assert mark(client, first, answer["id"], False).json()["bookmarked_at"] is None
    assert client.get("/api/bookmarks").json() == {"bookmarks": []}


def test_bookmark_only_for_finished_answers(client):
    chat = new_chat(client)
    ask(client, chat)
    question = client.get(f"/api/chats/{chat}").json()["messages"][0]
    assert mark(client, chat, question["id"]).status_code == 404
    assert mark(client, chat, "gibtsnicht").status_code == 404
    assert mark(client, "0" * 32, question["id"]).status_code == 404


def test_a_branch_shows_the_bookmark_once_and_keeps_it(client):
    chat = new_chat(client)
    answer = ask(client, chat)
    mark(client, chat, answer["id"])
    branch = client.post(f"/api/chats/{chat}/branch/{answer['id']}").json()["id"]
    [entry] = client.get("/api/bookmarks").json()["bookmarks"]
    assert entry["chat_id"] == chat
    # the original goes: the copy still has it
    assert client.delete(f"/api/chats/{chat}").status_code == 204
    [entry] = client.get("/api/bookmarks").json()["bookmarks"]
    assert entry["chat_id"] == branch


def test_taking_a_bookmark_away_takes_it_from_every_copy(client):
    chat = new_chat(client)
    answer = ask(client, chat)
    mark(client, chat, answer["id"])
    client.post(f"/api/chats/{chat}/branch/{answer['id']}")
    mark(client, chat, answer["id"], False)
    assert client.get("/api/bookmarks").json() == {"bookmarks": []}


def test_a_bookmark_of_a_temporary_chat_stays_in_memory(client, settings):
    chat = new_chat(client, temporary=True)
    answer = ask(client, chat, "Geheimes Thema")
    mark(client, chat, answer["id"])
    [entry] = client.get("/api/bookmarks").json()["bookmarks"]
    assert entry["temporary"] is True
    for path in settings.data_dir.rglob("*"):
        if path.is_file():
            assert b"Geheimes Thema" not in path.read_bytes() and chat.encode() not in path.read_bytes()


def test_preview_without_markdown():
    from studio_server.chat_shelf import _plain

    assert _plain("## Kosten\n\n- **Pumpe**: `900 €`\n1. Rohr", 100) == "Kosten Pumpe: 900 € Rohr"


# ---- Archive -----------------------------------------------------------------
def test_archive_hides_and_a_new_question_brings_the_chat_back(client):
    chat = new_chat(client)
    ask(client, chat, "Zebrastreifen")
    before = row(client, chat)
    assert before["archived"] is False
    assert client.put(f"/api/chats/{chat}/archive", json={"archived": True}).json() == {"id": chat, "archived": True}
    after = row(client, chat)
    assert after["archived"] is True and after["updated_at"] == before["updated_at"]
    # still found, and marked
    [found] = client.get("/api/chats/suche", params={"q": "Zebrastreifen"}).json()["results"]
    assert found["id"] == chat and found["archived"] is True
    ask(client, chat, "Noch etwas")
    assert row(client, chat)["archived"] is False


def test_a_temporary_chat_cannot_be_archived(client):
    chat = new_chat(client, temporary=True)
    assert client.put(f"/api/chats/{chat}/archive", json={"archived": True}).status_code == 409
    assert client.put(f"/api/chats/{'0' * 32}/archive", json={"archived": True}).status_code == 404


def test_archive_older_counts_first_and_can_be_undone(client, settings):
    old, pinned, new = (new_chat(client, title=t) for t in ("alt", "angeheftet", "neu"))
    client.patch(f"/api/chats/{pinned}", json={"pinned": True})
    stamp = (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()
    for chat in (old, pinned):
        path = chat_file(settings, chat)
        data = json.loads(path.read_text("utf-8"))
        path.write_text(json.dumps({**data, "updated_at": stamp}), "utf-8")
    assert client.post("/api/chats/archive/older", json={"days": 30, "dry_run": True}).json() == {"ids": [], "count": 1}
    assert row(client, old)["archived"] is False
    assert client.post("/api/chats/archive/older", json={"days": 30}).json() == {"ids": [old], "count": 1}
    assert row(client, old)["archived"] and not row(client, pinned)["archived"] and not row(client, new)["archived"]
    assert client.post("/api/chats/archive/many", json={"ids": [old, "gibtsnicht"], "archived": False}).json()["count"] == 1
    assert row(client, old)["archived"] is False
    assert client.post("/api/chats/archive/older", json={"days": 0}).status_code == 422


def test_archiving_many_chats_lets_answers_go_on(client, monkeypatch):
    monkeypatch.setattr(chat_shelf, "ASSIGN_CHUNK", 2)
    chats = client.app.state.studio.chats
    ids = [new_chat(client) for _ in range(6)]
    patch, turns, seen = chats.patch, [0], []

    def spy(chat_id, data):
        seen.append(turns[0])
        return patch(chat_id, data)
    monkeypatch.setattr(chats, "patch", spy)

    async def other_work():
        while True:
            turns[0] += 1
            await asyncio.sleep(0)

    async def both():
        task = asyncio.create_task(other_work())
        transport = httpx.ASGITransport(app=client.app, client=("127.0.0.1", 50000))
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost:8790") as page:
            answer = await page.post("/api/chats/archive/many", json={"ids": ids, "archived": True})
        task.cancel()
        return answer.json()["count"]
    assert client.portal.call(both) == 6
    assert len(set(seen)) == 3  # after every second chat something else had its turn


# ---- Unseen --------------------------------------------------------------------
def test_unseen_until_the_chat_is_opened_and_after_a_restart(client, make_app):
    chat = new_chat(client)
    ask(client, chat)
    wait_for(lambda: row(client, chat)["unseen"])
    with TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as again:
        assert row(again, chat)["unseen"] is True
        assert again.post(f"/api/chats/{chat}/seen").status_code == 204
        assert row(again, chat)["unseen"] is False


def test_unseen_of_a_temporary_chat_is_not_written_down(client, settings):
    chat = new_chat(client, temporary=True)
    ask(client, chat)
    wait_for(lambda: row(client, chat)["unseen"])
    path = settings.data_path("unseen")
    assert not path.exists() or chat not in path.read_text("utf-8")


def test_deleted_chats_leave_the_list_of_unseen(client, settings):
    chat = new_chat(client)
    ask(client, chat)
    wait_for(lambda: row(client, chat)["unseen"])
    client.delete(f"/api/chats/{chat}")
    client.get("/api/chats")
    assert json.loads(settings.data_path("unseen").read_text("utf-8"))["chats"] == {}


def test_events_name_no_text(client):
    studio = client.app.state.studio
    seen = []
    publish = studio.bus.publish
    studio.bus.publish = lambda event, data: (seen.append((event, data)), publish(event, data))
    chat = new_chat(client)
    ask(client, chat, "Ein Satz mit Inhalt")
    wait_for(lambda: any(d.get("unseen") for e, d in seen if e == "chat"))
    [news] = [d for e, d in seen if e == "chat" and d.get("unseen")]
    assert news["failed"] is False and set(news) == {"id", "unseen", "run", "failed"}


# ---- Manners -------------------------------------------------------------------
def system_of(fake_llm) -> str:
    return next(m["content"] for m in fake_llm.messages[-1] if m["role"] == "system")


def test_a_manner_is_an_instruction_in_the_system_message(client, fake_llm):
    plain = new_chat(client)
    ask(client, plain)
    assert "Antwortstil" not in system_of(fake_llm)
    chat = new_chat(client, manner="learn")
    assert client.get(f"/api/chats/{chat}").json()["manner"] == "learn"
    ask(client, chat)
    assert i18n.msg("manners.learn", "de") in system_of(fake_llm)
    assert client.patch(f"/api/chats/{chat}", json={"manner": "standard"}).json().get("manner") is None
    ask(client, chat)
    assert "Antwortstil" not in system_of(fake_llm)
    assert client.patch(f"/api/chats/{chat}", json={"manner": "quatsch"}).status_code == 422


def test_own_manners(client, fake_llm):
    r = client.post("/api/manners", json={"name": "Wie ein Pirat", "text": "Sprich wie ein Pirat."})
    assert r.status_code == 201
    own = r.json()
    assert client.post("/api/manners", json={"name": "wie ein pirat", "text": "x"}).status_code == 409
    assert client.post("/api/manners", json={"name": " ", "text": "x"}).status_code == 422
    assert client.post("/api/manners", json={"name": "Lang", "text": "x" * 1501}).status_code == 422
    chat = new_chat(client, manner=own["id"])
    ask(client, chat)
    assert "„Wie ein Pirat“" in system_of(fake_llm) and "Sprich wie ein Pirat." in system_of(fake_llm)
    client.patch(f"/api/manners/{own['id']}", json={"text": "Sprich wie ein Kapitän."})
    ask(client, chat)
    assert "Kapitän" in system_of(fake_llm)
    # deleted: the chat answers in the standard manner again
    assert client.delete(f"/api/manners/{own['id']}").status_code == 204
    assert client.delete(f"/api/manners/{own['id']}").status_code == 404
    ask(client, chat)
    assert "Pirat" not in system_of(fake_llm) and "Antwortstil" not in system_of(fake_llm)


def test_at_most_twenty_own_manners(client):
    for n in range(answer_manners.MANNERS_MAX):
        assert client.post("/api/manners", json={"name": f"Art {n}", "text": "x"}).status_code == 201
    r = client.post("/api/manners", json={"name": "zu viel", "text": "x"})
    assert r.status_code == 409 and "20" in r.json()["detail"]


def test_the_manner_of_the_settings_is_for_new_chats(client):
    own = client.post("/api/manners", json={"name": "Knapp", "text": "Knapp."}).json()["id"]
    assert client.patch("/api/einstellungen", json={"answer_manner": own}).status_code == 200
    assert client.get(f"/api/chats/{new_chat(client)}").json()["manner"] == own
    # chosen by hand wins, also "standard"
    assert client.get(f"/api/chats/{new_chat(client, manner='standard')}").json().get("manner") is None
    assert client.get(f"/api/chats/{new_chat(client, manner='short')}").json()["manner"] == "short"
    client.delete(f"/api/manners/{own}")
    assert client.get("/api/einstellungen").json()["answer_manner"] is None
    assert client.get(f"/api/chats/{new_chat(client)}").json().get("manner") is None


def test_a_branch_and_a_continued_chat_keep_the_manner(client):
    chat = new_chat(client, manner="explain")
    answer = ask(client, chat)
    assert client.post(f"/api/chats/{chat}/branch/{answer['id']}").json()["manner"] == "explain"


def test_the_standard_keeps_the_cache_key(tmp_path):
    context = ChatContext(tmp_path)
    now = datetime(2026, 1, 2, 3, 4)
    plain = context.build({"messages": []}, now)
    assert context.build({"messages": [], "manner": "standard"}, now) == plain
    assert context.build({"messages": [], "manner": "gone"}, now) == plain
    short = context.build({"messages": [], "manner": "short"}, now)
    assert short[1] != plain[1] and short[0] != plain[0]


@pytest.mark.parametrize("lang", ["en", "de"])
@pytest.mark.parametrize("manner", answer_manners.BUILT_IN)
def test_built_in_manners_exist_in_both_languages(manner, lang):
    assert i18n.msg(f"manners.{manner}", lang) != f"manners.{manner}"
