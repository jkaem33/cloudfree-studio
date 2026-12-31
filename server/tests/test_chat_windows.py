"""One chat open in two windows: a page that missed newer messages must not replace them, and the
other windows hear when an answer starts or ends. Comparing two documents stores nothing."""

from __future__ import annotations

import threading

import pytest

from conftest import read_sse, wait_for
from test_chat_search_documents import make_pdf
from test_chats import send
from test_office import BOOK, LETTER, docx, p


def three_turns(client, fake_llm):
    chat = client.post("/api/chats").json()
    for n in (1, 2, 3):
        fake_llm.script = [f"Antwort {n}"]
        send(client, chat["id"], f"Frage {n}")
    return client.get(f"/api/chats/{chat['id']}").json()


def post(client, path, body):
    with client.stream("POST", path, json=body) as r:
        return r.status_code, (read_sse(r) if r.status_code == 200 else (r.read(), r.json())[1])


@pytest.mark.parametrize("what", ["edit", "regenerate"])
def test_a_page_that_missed_newer_messages_replaces_nothing(client, fake_llm, what):
    chat = three_turns(client, fake_llm)
    path = f"/api/chats/{chat['id']}/" + (f"messages/{chat['messages'][0]['id']}/edit" if what == "edit" else what)
    body = {"content": "Frage 1, neu"} if what == "edit" else {}

    status, answer = post(client, path, {**body, "last_message_id": chat["messages"][1]["id"]})
    assert (status, answer["code"]) == (409, "stale")
    assert "neuere Nachrichten" in answer["detail"]
    assert client.get(f"/api/chats/{chat['id']}").json()["messages"] == chat["messages"]

    # the page that shows everything may
    fake_llm.script = ["Neu"]
    status, _ = post(client, path, {**body, "last_message_id": chat["messages"][-1]["id"]})
    assert status == 200
    after = client.get(f"/api/chats/{chat['id']}").json()["messages"]
    assert len(after) == (2 if what == "edit" else 6) and after[-1]["content"] == "Neu"


def test_an_older_client_that_does_not_say_what_it_shows_still_works(client, fake_llm):
    chat = three_turns(client, fake_llm)
    assert post(client, f"/api/chats/{chat['id']}/regenerate", {})[0] == 200
    assert post(client, f"/api/chats/{chat['id']}/messages/{chat['messages'][0]['id']}/edit", {"content": "Neu"})[0] == 200


def test_messages_that_came_during_the_knowledge_search_are_not_replaced(client, fake_llm, monkeypatch):
    """An edited question searches the folders again first; another window may write meanwhile."""
    studio = client.app.state.studio
    chat = three_turns(client, fake_llm)
    first = chat["messages"][0]["id"]
    studio.chats.update_message(chat["id"], first, {"wissen": []})

    async def slow_search(*_args, **_kw):
        studio.chats.append(chat["id"], {"role": "user", "content": "Von nebenan"})
        return [], None

    monkeypatch.setattr(studio, "find_knowledge", slow_search)
    status, answer = post(client, f"/api/chats/{chat['id']}/messages/{first}/edit",
                          {"content": "Neu", "last_message_id": chat["messages"][-1]["id"]})
    assert (status, answer["code"]) == (409, "stale")
    assert len(studio.chats.get(chat["id"])["messages"]) == 7


def test_other_windows_hear_when_an_answer_starts_and_ends(client, fake_llm, monkeypatch):
    studio = client.app.state.studio
    heard = []
    monkeypatch.setattr(studio.bus, "publish", lambda event, data: heard.append(data) if event == "chat" else None)
    chat = client.post("/api/chats").json()
    fake_llm.script = [f"w{i} " for i in range(200)]
    fake_llm.token_delay = 0.01
    t = threading.Thread(target=lambda: send(client, chat["id"], "Erzähl"))
    t.start()
    wait_for(lambda: fake_llm.yielded >= 3)
    question = studio.chats.get(chat["id"])["messages"][0]["id"]
    assert [(e["id"], e["generating"], e["last_message_id"]) for e in heard] == [(chat["id"], True, question)]
    client.post(f"/api/chats/{chat['id']}/stop")
    t.join(5)
    wait_for(lambda: not heard[-1].get("generating", True))
    end = client.get(f"/api/chats/{chat['id']}").json()
    assert heard[-1]["last_message_id"] == end["messages"][-1]["id"] and heard[-1]["run"] == heard[0]["run"]
    assert "content" not in heard[-1]  # only that something changed, never what


@pytest.mark.parametrize("name,data,words", [("Brief.docx", LETTER, "Kündigung für Müller"), ("Kosten.xlsx", BOOK, "Büro")])
def test_text_of_a_word_or_excel_file_without_storing_it(client, settings, name, data, words):
    r = client.post("/api/dokumente/text", params={"name": name}, content=data)
    assert r.status_code == 200, r.text
    assert words in r.json()["text"] and r.json()["truncated"] is False
    assert not list(settings.data_path("documents").glob("*"))


def test_text_of_a_pdf_says_where_a_page_ends(client):
    r = client.post("/api/dokumente/text", params={"name": "a.pdf"}, content=make_pdf(["Kaltmiete:\n890", "Seite zwei"]))
    assert r.json()["text"] == "Kaltmiete:\n890\n\f\nSeite zwei"


def test_text_for_the_comparison_is_longer_than_for_the_chat_and_says_when_it_was_cut(client, monkeypatch):
    long = docx("".join(p("Zeile mit etwas Text darin") for _ in range(4000)))
    body = client.post("/api/dokumente/text", params={"name": "lang.docx"}, content=long).json()
    assert len(body["text"]) > 100_000 and body["truncated"] is False
    huge = docx(p("x" * 1000) * 2100)
    assert client.post("/api/dokumente/text", params={"name": "riesig.docx"}, content=huge).json()["truncated"] is True


def test_other_windows_hear_that_a_chat_was_deleted(client, monkeypatch):
    heard = []
    monkeypatch.setattr(client.app.state.studio.bus, "publish", lambda event, data: heard.append((event, data)))
    chat = client.post("/api/chats").json()["id"]
    assert client.delete(f"/api/chats/{chat}").status_code == 204
    assert ("chat", {"id": chat, "deleted": True}) in heard
    heard.clear()
    assert client.delete(f"/api/chats/{chat}").status_code == 404 and not heard


def test_a_broken_office_file_says_so(client):
    r = client.post("/api/dokumente/text", params={"name": "kaputt.docx"}, content=b"nichts")
    assert r.status_code == 422 and r.json()["detail"]
    # only of a scan the page can read the pictures
    for data, code in ((make_pdf(["", ""]), "scan"), (b"nothing", None)):
        r = client.post("/api/dokumente/text", params={"name": "a.pdf"}, content=data)
        assert (r.status_code, r.json().get("code")) == (422, code)


def test_a_partial_answer_left_by_a_full_disk_does_not_lock_the_chat(client, fake_llm):
    """It could not be marked as interrupted. The page shows it, so it counts as seen."""
    studio = client.app.state.studio
    chat = three_turns(client, fake_llm)
    studio.chats.append(chat["id"], {"role": "user", "content": "Frage 4"})
    studio.chats.append(chat["id"], {"role": "assistant", "content": "Angef", "partial": True})
    shown = client.get(f"/api/chats/{chat['id']}").json()["messages"]
    fake_llm.script = ["Neu"]
    assert post(client, f"/api/chats/{chat['id']}/regenerate", {"last_message_id": shown[-1]["id"]})[0] == 200
