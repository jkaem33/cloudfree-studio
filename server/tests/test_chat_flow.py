"""Condensing in the same chat (condense.py), side questions, what fills the chat (chat_flow.py), another model once."""

from __future__ import annotations

import json

import pytest
from conftest import read_sse, wait_for

from studio_server import assistant, condense
from studio_server.condense import MAX_TOKENS

WORDS = "Die Wärmepumpe steht im Keller und läuft leise. "


def new_chat(client, **body) -> str:
    return client.post("/api/chats", json=body).json()["id"]


def ask(client, chat_id: str, text: str = "Und jetzt?", **body) -> list:
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": text, **body}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def run(client, method: str, path: str, body: dict | None = None) -> list:
    with client.stream(method, path, json=body or {}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def chat_of(client, chat_id: str) -> dict:
    return client.get(f"/api/chats/{chat_id}").json()


def talk(client, fake_llm, turns: int = 3) -> str:
    """A chat with long answers, so that condensing saves something."""
    chat = new_chat(client)
    for n in range(turns):
        fake_llm.script = [f"Antwort {n}. " + WORDS * 60]
        ask(client, chat, f"Frage {n}?")
    return chat


def condensed(client, fake_llm, chat: str, **body) -> dict:
    fake_llm.script = ["- Wärmepumpe im Keller"]
    return run(client, "POST", f"/api/chats/{chat}/condense", body)[-1][1]


# ---- By hand -----------------------------------------------------------------------
def test_condensing_a_whole_chat_keeps_the_messages_and_changes_what_the_model_reads(client, fake_llm, settings):
    chat = talk(client, fake_llm)
    before = chat_of(client, chat)
    key = fake_llm.commits[-1][1]
    done = condensed(client, fake_llm, chat)
    # on the history of the chat: the prompt cache applies, and it is not confirmed
    assert fake_llm.calls[-1]["cache"].key == key and fake_llm.commits[-1][1] == key
    assert fake_llm.calls[-1]["cache"].append_user.startswith("Fasse unser bisheriges Gespräch zusammen.")
    (part,) = done["condensed"]
    assert part["messages"] == 6 and part["text"] == "- Wärmepumpe im Keller" and part["saved"] > 500 and not part["auto"]

    now = chat_of(client, chat)
    assert [m["content"] for m in now["messages"]] == [m["content"] for m in before["messages"]]
    assert now["condensed"] == done["condensed"]
    assert now["context"]["tokens"] < before["context"]["tokens"]

    fake_llm.script = ["Gern."]
    ask(client, chat, "Wo steht sie?")
    sent = fake_llm.messages[-1]
    assert [m["role"] for m in sent] == ["system", "user", "assistant", "user"]
    assert sent[2]["content"] == "- Wärmepumpe im Keller" and "Frage 0" not in str(sent)
    # measured with the short version now; undoing brings the tokens of the messages back
    small = chat_of(client, chat)["context"]["tokens"]
    out = client.delete(f"/api/chats/{chat}/condensed/{part['id']}").json()
    assert out["condensed"] == [] and out["context"]["tokens"] == small + part["saved"]
    ask(client, chat, "Und nun?")
    assert "Frage 0?" in str(fake_llm.messages[-1])
    assert "condensed" not in json.loads((settings.data_path("chats") / f"{chat}.json").read_text("utf-8"))


def test_condensing_only_a_part(client, fake_llm):
    chat = talk(client, fake_llm, 4)
    ids = [m["id"] for m in chat_of(client, chat)["messages"]]
    # up to the second answer
    (part,) = condensed(client, fake_llm, chat, last=ids[3])["condensed"]
    assert (part["first"], part["last"], part["messages"]) == (ids[0], ids[3], 4)
    assert "„Frage 0?“" in fake_llm.messages[-1][-1]["content"] and "„Antwort 1. " in fake_llm.messages[-1][-1]["content"]
    # from the third answer on: its question goes along
    parts = condensed(client, fake_llm, chat, first=ids[5])["condensed"]
    assert [(p["first"], p["last"]) for p in parts] == [(ids[0], ids[3]), (ids[4], ids[7])]
    fake_llm.script = ["Ja."]
    ask(client, chat, "Weiter?")
    assert [m["role"] for m in fake_llm.messages[-1]] == ["system", "user", "assistant", "user", "assistant", "user"]
    # a larger range takes the older ones in
    assert len(condensed(client, fake_llm, chat, last=ids[5])["condensed"]) == 1


def test_a_changed_question_inside_makes_the_range_void(client, fake_llm):
    chat = talk(client, fake_llm)
    ids = [m["id"] for m in chat_of(client, chat)["messages"]]
    condensed(client, fake_llm, chat, last=ids[3])
    fake_llm.script = ["Neu."]
    run(client, "POST", f"/api/chats/{chat}/messages/{ids[2]}/edit", {"content": "Anders gefragt?"})
    now = chat_of(client, chat)
    assert now["condensed"] == [] and "Frage 0?" in str(fake_llm.messages[-1])


def test_nothing_to_condense_and_a_part_that_is_gone(client, fake_llm):
    chat = new_chat(client)
    assert client.post(f"/api/chats/{chat}/condense", json={}).status_code == 409
    fake_llm.script = ["Kurz."]
    ask(client, chat, "Hallo?")
    assert client.post(f"/api/chats/{chat}/condense", json={"last": "weg"}).status_code == 409
    # shorter than any summary: said, and nothing changes
    fake_llm.script = ["Eine viel längere Zusammenfassung als das Gespräch selbst. " * 5]
    events = run(client, "POST", f"/api/chats/{chat}/condense")
    assert events[-1][0] == "error" and "länger" in events[-1][1]["detail"]
    assert chat_of(client, chat)["condensed"] == []


def test_the_person_can_correct_the_short_version(client, fake_llm):
    chat = talk(client, fake_llm)
    (part,) = condensed(client, fake_llm, chat)["condensed"]
    out = client.put(f"/api/chats/{chat}/condensed/{part['id']}", json={"text": "- Sie steht im Garten"}).json()
    assert out["condensed"][0]["text"] == "- Sie steht im Garten"
    fake_llm.script = ["Aha."]
    ask(client, chat)
    assert fake_llm.messages[-1][2]["content"] == "- Sie steht im Garten"
    assert client.put(f"/api/chats/{chat}/condensed/nichts", json={"text": "x"}).status_code == 409


def test_a_branch_takes_the_short_version_along(client, fake_llm):
    chat = talk(client, fake_llm)
    ids = [m["id"] for m in chat_of(client, chat)["messages"]]
    condensed(client, fake_llm, chat, last=ids[3])
    branch = client.post(f"/api/chats/{chat}/branch/{ids[5]}").json()
    assert len(branch["condensed"]) == 1
    early = client.post(f"/api/chats/{chat}/branch/{ids[1]}").json()
    assert early["condensed"] == []


# ---- By itself ------------------------------------------------------------------------
@pytest.fixture
def small(client, monkeypatch):
    """A model with little context; the chats of `talk` fill it."""
    studio = client.app.state.studio
    studio.llm.backend.ctx_size = 6000
    monkeypatch.setattr(condense, "max_tokens_for", lambda level: 512)
    return studio


def test_a_nearly_full_chat_is_condensed_before_the_question(client, fake_llm, small):
    chat = talk(client, fake_llm, 5)
    messages = small.chats.get(chat)["messages"]
    small.chats.update_message(chat, messages[-1]["id"], {"stats": {"context_tokens": 5400}})
    play, asked = fake_llm.stream, []

    def stream(prompt, max_tokens, **opts):
        asked.append(max_tokens)
        fake_llm.script = ["- kurz"] if len(asked) == 1 else ["Hier bin ich."]
        return play(prompt, max_tokens, **opts)

    fake_llm.stream = stream
    events = ask(client, chat, "Passt noch was?")
    assert [d["state"] for e, d in events if e == "condense"][0] == "running"
    done = next(d for e, d in events if e == "condense" and d["state"] == "done")
    # the newest two exchanges stay whole
    assert [p["messages"] for p in done["condensed"]] == [6] and done["condensed"][0]["auto"]
    assert events[-1][0] == "done" and events[-1][1]["message"]["content"] == "Hier bin ich."
    assert asked[0] == MAX_TOKENS
    sent = str(fake_llm.messages[-1])
    assert "- kurz" in sent and "Frage 0?" not in sent and "Frage 3?" in sent and "Passt noch was?" in sent


def test_parts_that_fit_only_after_condensing_go_when_that_brought_nothing(client, fake_llm, small, monkeypatch):
    monkeypatch.setattr(assistant, "max_tokens_for", lambda level: 512)
    chat = talk(client, fake_llm, 5)
    messages = small.chats.get(chat)["messages"]
    small.chats.update_message(chat, messages[-1]["id"], {"stats": {"context_tokens": 4800}})
    parts = [{"id": "00112233aabbccdd", "name": "Handbuch.pdf", "kind": "pdf", "pages_total": 90, "read": [44], "pages": [{"n": 44, "text": WORDS * 40}]}]
    start = small.assistant.start_chat
    monkeypatch.setattr(small.assistant, "start_chat", lambda *args, **more: start(*args, **{**more, "document_parts": parts}))
    fake_llm.script = [" "]  # no short version
    events = ask(client, chat, "Passt noch was?")
    assert [d["state"] for e, d in events if e == "condense"][-1] == "done"
    assert [bool(d["document_parts"]) for e, d in events if e == "documents"] == [True, False]
    assert "Handbuch.pdf" not in str(fake_llm.messages[-1]) and chat_of(client, chat)["messages"][-1]["document_parts"] == []


def test_condensing_by_itself_can_be_switched_off(client, fake_llm, small):
    chat = talk(client, fake_llm, 5)
    messages = small.chats.get(chat)["messages"]
    small.chats.update_message(chat, messages[-1]["id"], {"stats": {"context_tokens": 6000}})
    client.patch("/api/einstellungen", json={"auto_condense": False})
    assert client.post(f"/api/chats/{chat}/messages", json={"content": "Noch was?"}).status_code == 409


def test_a_chat_with_room_is_left_alone(client, fake_llm):
    chat = talk(client, fake_llm, 3)
    events = ask(client, chat, "Noch was?")
    assert not [e for e, _ in events if e == "condense"] and chat_of(client, chat)["condensed"] == []


# ---- Side question ----------------------------------------------------------------------
def test_a_side_question_leaves_no_trace(client, fake_llm, settings):
    chat = talk(client, fake_llm, 1)
    file = settings.data_path("chats") / f"{chat}.json"
    before, key = file.read_text("utf-8"), fake_llm.commits[-1][1]
    fake_llm.script = ["Etwa ", "40 dB."]
    events = run(client, "POST", f"/api/chats/{chat}/aside", {
        "question": "Wie laut ist das?", "quote": "läuft leise",
        "earlier": [{"question": "Was ist ein Keller?", "answer": "Ein Raum unten."}]})
    assert events[-1][0] == "done" and events[-1][1]["text"] == "Etwa 40 dB."
    asked = fake_llm.messages[-1][-1]["content"]
    assert "Wie laut ist das?" in asked and "> läuft leise" in asked and "Was ist ein Keller?" in asked
    assert fake_llm.calls[-1]["cache"].key == key and fake_llm.commits[-1][1] == key
    assert file.read_text("utf-8") == before and not chat_of(client, chat)["generating"]


def test_a_side_question_waits_its_turn(client):
    chat = new_chat(client)
    client.app.state.studio.assistant.chat_runs[chat] = object()
    assert client.post(f"/api/chats/{chat}/aside", json={"question": "Nur kurz?"}).status_code == 409
    del client.app.state.studio.assistant.chat_runs[chat]
    assert client.post(f"/api/chats/{chat}/aside", json={"question": "  "}).status_code == 422


# ---- What fills the chat ------------------------------------------------------------------
def test_what_fills_the_chat(client, fake_llm):
    persona = client.post("/api/personas", json={"name": "Koch", "prompt": "Du kochst gern. " * 20}).json()
    chat = new_chat(client, persona_id=persona["id"])
    client.post("/api/notizen", json={"text": "Ich esse kein Fleisch."})
    for n in range(2):
        fake_llm.script = [f"Antwort {n}. " + WORDS * 60]
        ask(client, chat, f"Frage {n}?")
    out = client.get(f"/api/chats/{chat}/context").json()
    parts = {p["key"]: p for p in out["parts"]}
    assert {"instruction", "persona", "notes", "questions", "answers"} <= set(parts)
    assert parts["answers"]["count"] == 2 and out["parts"] == sorted(out["parts"], key=lambda p: -p["tokens"])
    assert abs(sum(p["tokens"] for p in out["parts"]) - out["tokens"]) <= len(parts)
    assert out["free"] == out["limit"] - out["tokens"] and out["can_condense"]
    ids = [m["id"] for m in chat_of(client, chat)["messages"]]
    condensed(client, fake_llm, chat, last=ids[1])
    parts = {p["key"]: p for p in client.get(f"/api/chats/{chat}/context").json()["parts"]}
    assert parts["condensed"]["count"] == 2 and parts["answers"]["count"] == 1
    assert client.get("/api/chats/nichts/context").status_code == 404


# ---- Another model once ----------------------------------------------------------------------
def test_another_model_writes_one_answer(client, fake_llm, monkeypatch, make_app):
    from conftest import FakeLLM

    studio = client.app.state.studio
    chat = talk(client, fake_llm, 1)
    other = FakeLLM()
    other.script = ["Von jemand anderem."]
    other.display_name = "Other 4B"

    class Entry:
        id, name = "other", "Other 4B"

    async def guest(eid):
        assert eid == "other"
        return Entry, lambda: other

    monkeypatch.setattr(studio.models, "guest", guest)
    events = run(client, "POST", f"/api/chats/{chat}/regenerate", {"model": "other"})
    message = events[-1][1]["message"]
    assert message["content"] == "Von jemand anderem." and message["stats"]["model"] == "Other 4B"
    assert other.calls and studio.models._uses["other"] == 0
    assert [data["model"] for name, data in events if name == "loading"] == ["Other 4B"]
    shown = client.get("/api/status").json()["llm"]
    assert shown["guest"] == "Other 4B" != shown["model"]
    # the next question goes to the chosen model again
    fake_llm.script = ["Wieder ich."]
    assert ask(client, chat)[-1][1]["message"]["content"] == "Wieder ich."
    wait_for(lambda: not studio.llm.guest_id)
    assert client.get("/api/status").json()["llm"]["guest"] is None


def test_a_question_with_buttons_is_a_list_in_files():
    from studio_server import choices
    from studio_server.markdown_html import render

    block = '```choice\n{"question": "Which one?", "options": ["Red", "Blue", "Red"]}\n```'
    assert choices.plain(f"Fine.\n\n{block}") == "Fine.\n\n**Which one?**\n\n- Red\n- Blue"
    assert "<strong>Which one?</strong>" in render(block) and "<li>Blue</li>" in render(block)
    # not a question: it stays code
    broken = '```choice\n{"question": "Which one?", "options": ["Red"]}\n```'
    assert choices.plain(broken) == broken and "<pre" in render(broken)
