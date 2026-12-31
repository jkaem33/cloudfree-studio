"""Chat basics: base instruction, answer length/"Continue", answer style, editing,
AI titles (helper model), personas, notes, context display, summarizing, prompt cache."""

from __future__ import annotations

import asyncio
import json
import re
import sys
import textwrap
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from studio_server import chat_context
from studio_server.chat_context import (
    DEFAULT_SYSTEM_PROMPTS,
    LEGACY_DEFAULT_SYSTEM_PROMPTS,
    ChatContext,
    history_key,
    render_template,
)
from studio_server.engine import EngineStatus
from studio_server.helper import HelperError, HelperService, SubprocessHelper, TitleWriter, clean_title
from studio_server.llm import (
    CONTEXT_LIMIT,
    MAX_TOKENS,
    MAX_TOKENS_THINKING,
    CacheUse,
    Chunk,
    MlxBackend,
    append_suffix,
    sampling_for,
)

from conftest import read_sse, wait_for, helper_pipes


ROOT = Path(__file__).resolve().parents[2]


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


def stream(client, path, body=None):
    with client.stream("POST", path, json=body if body is not None else {}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def send(client, chat_id, content, **extra):
    return stream(client, f"/api/chats/{chat_id}/messages", {"content": content, **extra})


class FakeHelper:
    """Helper backend without a model: returns preset titles."""

    def __init__(self, answers=None):
        self.answers = list(answers or ["„Wetter in Berlin morgen“."])
        self.calls = []
        self._loaded = False

    @property
    def loaded(self):
        return self._loaded

    def load(self):
        self._loaded = True

    def generate(self, messages, max_tokens):
        self._loaded = True
        self.calls.append(messages)
        return self.answers.pop(0) if self.answers else "Kein"

    def unload(self):
        self._loaded = False


# ---- Base instruction -----------------------------------------------------------------
def test_system_prompt_file_is_created_rendered_and_editable(client, fake_llm, settings):
    path = settings.daten_dir / "grundanweisung.md"
    assert path.read_text(encoding="utf-8").strip() == DEFAULT_SYSTEM_PROMPTS["de"].strip()
    view = client.get("/api/grundanweisung").json()
    assert view["is_default"] is True and view["file"] == "daten/grundanweisung.md"

    chat = client.post("/api/chats").json()
    send(client, chat["id"], "Welcher Tag ist heute?")
    system = fake_llm.messages[-1][0]
    assert system["role"] == "system"
    assert "{datum}" not in system["content"] and str(datetime.now().year) in system["content"]
    assert "offline" in system["content"] and "Deutsch" in system["content"]

    put = client.put("/api/grundanweisung", json={"text": "Antworte immer in Reimen. Heute: {datum}. {unbekannt}"})
    assert put.status_code == 200 and put.json()["is_default"] is False
    send(client, chat["id"], "Und jetzt?")
    content = fake_llm.messages[-1][0]["content"]
    assert content.startswith("Antworte immer in Reimen.") and "{unbekannt}" in content and "{datum}" not in content

    # empty = back to the default version; settings in the old sense still do not exist
    assert client.put("/api/grundanweisung", json={"text": "  "}).json()["is_default"] is True
    assert client.get("/api/settings").status_code == 404
    assert client.put("/api/grundanweisung", json={"text": "x" * 8001}).status_code == 422


def test_unreadable_system_prompt_falls_back_to_default(tmp_path):
    ctx = ChatContext(tmp_path)
    (tmp_path / "grundanweisung.md").write_bytes(b"\xff\xfe kaputt")
    text, _key = ctx.build({"messages": []})
    assert text.startswith(render_template(DEFAULT_SYSTEM_PROMPTS["de"]).split("\n")[0])


def test_unchanged_pre_rename_default_reads_as_the_new_default(tmp_path):
    """The old default version ("läufst in Studio") counts as the default after the rename."""
    ctx = ChatContext(tmp_path)
    path = tmp_path / "grundanweisung.md"
    path.write_text(LEGACY_DEFAULT_SYSTEM_PROMPTS[0] + "\n", encoding="utf-8")
    assert ctx.system.view()["is_default"] is True
    text, _key = ctx.build({"messages": []})
    assert "Cloudfree Studio" in text and "läufst in Studio," not in text
    # the user's file stays untouched
    assert path.read_text(encoding="utf-8").startswith("Du bist Qwen und läufst in Studio,")


@pytest.mark.parametrize("old", LEGACY_DEFAULT_SYSTEM_PROMPTS)
def test_every_earlier_default_reads_as_the_neutral_one(tmp_path, old):
    """Earlier defaults told every model it was Qwen; an unchanged file must not keep doing so."""
    ctx = ChatContext(tmp_path)
    (tmp_path / "grundanweisung.md").write_text(old + "\n", encoding="utf-8")
    assert ctx.system.view()["is_default"] is True
    text, _key = ctx.build({"messages": []})
    assert text.startswith("Du bist der Assistent in Cloudfree Studio") and "Qwen" not in text


# ---- Answer length, answer style, "Continue" ----------------------------------------------
def test_the_base_instruction_names_every_area(tmp_path):
    """The model answers "can you also ...?" and "where do I find ...?" from this text. A new area belongs into both languages of it."""
    web = ROOT / "web/src"
    mode = re.search(r"export type Mode = (.+)", (web / "components/Sidebar.tsx").read_text("utf-8"))
    tabs = re.search(r"export const TABS = \[(.+)\]", (web / "lib/workspaceTools.ts").read_text("utf-8"))
    assert re.findall(r"'(\w+)'", mode[1]) == ["chat", "bild", "video"]
    assert re.findall(r"'(\w+)'", tabs[1]) == ["overview", "workflowTab", "soundTab", "visualTab", "timeline", "textTab", "learnTab"]
    for lang, names in {
        "de": ("Chat", "Bild", "Video", "Arbeitsbereich", "Abläufe", "Vorlesen", "Musik", "Filme", "Texte und Code", "Lernen"),
        "en": ("Chat", "Image", "Video", "Workspace", "workflows", "reading aloud", "music", "films", "texts and code", "learning"),
    }.items():
        line = next(line for line in DEFAULT_SYSTEM_PROMPTS[lang].splitlines() if "Cloudfree Studio ha" in line)
        assert all(name in line for name in names), lang


def test_a_way_to_a_picture_is_named_once(tmp_path):
    """Either the tool or a prompt to copy, never both. An own instruction stays as the person wrote it."""
    ctx = ChatContext(tmp_path)
    ctx.makes_images = lambda chat: True
    with_tool, key = ctx.build({"messages": []})
    ctx.makes_images = lambda chat: False
    without, other = ctx.build({"messages": []})
    assert "Bild-Prompt" not in with_tool and "englischen Bild-Prompt in einen Codeblock" in without and key != other
    # with no image model the model says that first, instead of leaving the person with an English text
    ctx.no_image_model = lambda: True
    missing, third = ctx.build({"messages": []})
    assert "fehlt noch ein Bildmodell" in missing and "englischen Bild-Prompt" in missing and third != other
    ctx.system.write("Sei nett.")
    assert "Bild-Prompt" not in ctx.build({"messages": []})[0]


def test_a_model_that_exists_only_in_image_mode_says_that_it_has_no_tools(client, fake_llm):
    assert client.get("/api/status").json()["llm"]["tools"] is True
    fake_llm.mode, fake_llm.vision_only = "vision", True
    assert client.get("/api/status").json()["llm"]["tools"] is False
    send(client, client.post("/api/chats").json()["id"], "Mal mir ein rotes Fahrrad")
    assert not fake_llm.tools[-1]
    assert "Bild-Prompt" in fake_llm.messages[-1][0]["content"]  # what it can do instead


def test_while_the_image_engine_cannot_run_the_chat_offers_no_tool_for_images(client, fake_llm):
    chat = client.post("/api/chats").json()["id"]
    send(client, chat, "Mal mir ein rotes Fahrrad")
    assert "bild_erzeugen" in [t["function"]["name"] for t in fake_llm.tools[-1]]
    assert "Bild-Prompt" not in fake_llm.messages[-1][0]["content"]
    jobs = client.app.state.studio.jobs
    jobs.engine_status = EngineStatus(ready=False, detail="", problems={"_engine": "Kein Bildmodell"})
    send(client, chat, "Mal mir ein rotes Fahrrad")
    assert "bild_erzeugen" not in [t["function"]["name"] for t in fake_llm.tools[-1] or []]
    assert "Bild-Prompt" in fake_llm.messages[-1][0]["content"]


# ---- The clock: the prompt begins with the same characters from one question to the next -----------------------------
def asked(*times):
    return {"messages": [{"id": f"m{n}", "role": "user", "content": "x", "created_at": t} for n, t in enumerate(times)]}


def test_the_time_does_not_change_what_was_read_already(tmp_path):
    ctx = ChatContext(tmp_path)
    ctx.system.write("Heute ist {datum}, {uhrzeit} Uhr.")
    day = "2026-12-17T"
    first, *_ = {ctx.build(asked(f"{day}14:32:10"), datetime(2026, 12, 17, 14, minute))[0] for minute in (32, 33, 59)}
    assert "14:32 Uhr" in first
    chat = asked(f"{day}14:32:10", f"{day}14:40:00", f"{day}14:50:00", f"{day}14:59:00", f"{day}18:05:00")
    now = datetime(2026, 12, 17, 18, 6)
    assert ctx.build(chat, now)[0] == first
    # said again only after a while, and always for the same questions
    assert ctx.clock(chat, now)[1] == {"m2": "[Cloudfree Studio: Es ist jetzt 14:50 Uhr.]", "m4": "[Cloudfree Studio: Es ist jetzt 18:05 Uhr.]"}
    # a chat from yesterday: the time of today's first question
    later = asked("2026-12-16T09:00:00", f"{day}14:32:10")
    assert "14:32 Uhr" in ctx.build(later, now)[0] and ctx.clock(later, now)[1] == {}
    # answered again: `asked_at` counts, not when the question was written first
    later["messages"][1]["asked_at"] = f"{day}18:05:00"
    assert ctx.clock(later, now)[1] == {"m1": "[Cloudfree Studio: Es ist jetzt 18:05 Uhr.]"}
    # an instruction without the time stays without it
    ctx.system.write("Heute ist {datum}.")
    assert ctx.clock(chat, now)[1] == {}


def test_the_next_prompt_begins_with_the_one_before(client, fake_llm, monkeypatch):
    """What a backend with a cache of its own compares (llama.cpp): character by character."""
    monkeypatch.setattr(chat_context, "CLOCK_AGAIN", timedelta(0))
    chat = client.post("/api/chats").json()["id"]
    for question in ("Eins", "Zwei", "Drei"):
        send(client, chat, question)
    first, second, third = fake_llm.prompts
    assert "Es ist jetzt" not in first and second.count("Es ist jetzt") == 1 and third.count("Es ist jetzt") == 2
    for before, after in ((first, second), (second, third)):
        assert after.startswith(before[: before.rindex("<assistant>")])


def test_max_tokens_and_sampler_profiles(client, fake_llm):
    chat = client.post("/api/chats").json()
    send(client, chat["id"], "Kurz", thinking=False)
    assert fake_llm.calls[-1]["max_tokens"] == MAX_TOKENS == 8192
    assert fake_llm.calls[-1]["sampling"] == sampling_for("normal", False)
    fake_llm.script = ["Plan", "</think>", "Antwort"]
    done = send(client, chat["id"], "Gründlich", thinking=True, profile="praezise")[-1][1]
    assert fake_llm.calls[-1]["max_tokens"] == MAX_TOKENS_THINKING == 16384
    assert fake_llm.calls[-1]["sampling"] == {"temp": 0.6, "top_p": 0.95, "top_k": 20, "presence_penalty": 0.0}
    assert done["stats"]["profile"] == "praezise"
    # Qwen's recommendation with thinking, with a penalty against repetition
    assert sampling_for("normal", True) == {"temp": 1.0, "top_p": 0.95, "top_k": 20, "presence_penalty": 1.5}
    saved = client.get(f"/api/chats/{chat['id']}").json()["messages"]
    assert saved[2]["profile"] == "praezise" and saved[2]["thinking_requested"] is True
    # Regenerate takes the question's style and thinking
    stream(client, f"/api/chats/{chat['id']}/regenerate")
    versions = client.get(f"/api/chats/{chat['id']}").json()["messages"][2]["answer_versions"]
    assert versions == [saved[3]["content"]]
    assert fake_llm.calls[-1]["sampling"] == sampling_for("praezise", True)
    assert client.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", "profile": "wild"}).status_code == 422


def test_length_finish_shows_cut_and_continue_appends(client, fake_llm):
    fake_llm.finish_reason = "length"
    fake_llm.script = ["Erster ", "Teil "]
    chat = client.post("/api/chats").json()
    done = send(client, chat["id"], "Schreib lang")[-1][1]
    assert done["stats"]["finish_reason"] == "length"
    msg = done["message"]
    # truncated: the trailing space stays so that "Continue" does not glue words together
    assert msg["content"] == "Erster Teil "

    fake_llm.finish_reason = "stop"
    fake_llm.script = ["und ", "Schluss."]
    events = stream(client, f"/api/chats/{chat['id']}/continue")
    assert "".join(d["text"] for e, d in events if e == "token") == "und Schluss."
    done = events[-1][1]
    # Qwen continues writing after the previous text (no prompt cache)
    assert fake_llm.calls[-1]["prompt"].endswith("</think>\n\nErster Teil ")
    assert "cache" not in fake_llm.calls[-1]
    assert done["message"]["id"] == msg["id"]
    assert done["message"]["content"] == "Erster Teil und Schluss."
    assert done["stats"]["finish_reason"] == "stop" and done["stats"]["continued"] == 1
    assert done["stats"]["tokens"] == 4
    msgs = client.get(f"/api/chats/{chat['id']}").json()["messages"]
    assert len(msgs) == 2 and msgs[1]["content"] == "Erster Teil und Schluss."
    # nothing truncated any more: no "Continue"
    assert client.post(f"/api/chats/{chat['id']}/continue").status_code == 409


def test_a_stopped_answer_can_go_on(client, fake_llm):
    chat = client.post("/api/chats").json()["id"]
    store = client.app.state.studio.chats
    send(client, chat, "Schreib lang")
    for state in ({"stopped": True}, {"interrupted": True, "error": "Abgestürzt"}):
        answer = store.get(chat)["messages"][-1]
        store.update_message(chat, answer["id"], {"content": "Erster Teil", "stats": {"finish_reason": "stopped", "tokens": 2}, **state})
        fake_llm.script = [" und ", "Schluss."]
        message = stream(client, f"/api/chats/{chat}/continue")[-1][1]["message"]
        assert fake_llm.calls[-1]["prompt"].endswith("</think>\n\nErster Teil")
        assert message["id"] == answer["id"] and message["content"] == "Erster Teil und Schluss."
        assert not message["stopped"] and "interrupted" not in message and "error" not in message
        assert client.post(f"/api/chats/{chat}/continue").status_code == 409
    # the results of a program would be missing
    store.update_message(chat, answer["id"], {"stopped": True, "calls": [{"id": "1", "state": "done"}]})
    assert client.post(f"/api/chats/{chat}/continue").status_code == 409


def test_continue_inside_thinking_keeps_thinking_separate(client, fake_llm):
    fake_llm.finish_reason = "length"
    fake_llm.script = ["Ich ", "überlege"]
    chat = client.post("/api/chats").json()
    done = send(client, chat["id"], "Rätsel", thinking=True)[-1][1]
    assert done["message"]["thinking"] == "Ich überlege" and done["message"]["content"] == ""

    fake_llm.finish_reason = "stop"
    fake_llm.script = [" weiter.", "\n</think>\n\n", "Antwort: 7"]
    events = stream(client, f"/api/chats/{chat['id']}/continue")
    assert fake_llm.calls[-1]["prompt"].endswith("<think>\nIch überlege")
    assert "".join(d["text"] for e, d in events if e == "thinking").startswith(" weiter.")
    msg = events[-1][1]["message"]
    assert msg["thinking"] == "Ich überlege weiter." and msg["content"] == "Antwort: 7"


# ---- Editing and regenerating --------------------------------------------------------
def test_edit_own_message_replaces_the_rest(client, fake_llm):
    chat = client.post("/api/chats").json()
    send(client, chat["id"], "Erste Frage")
    send(client, chat["id"], "Zweite Frage")
    msgs = client.get(f"/api/chats/{chat['id']}").json()["messages"]
    assert len(msgs) == 4
    first = msgs[0]

    fake_llm.script = ["Neue ", "Antwort"]
    events = stream(client, f"/api/chats/{chat['id']}/messages/{first['id']}/edit", {"content": "Erste Frage, genauer"})
    assert events[-1][0] == "done"
    msgs = client.get(f"/api/chats/{chat['id']}").json()["messages"]
    assert [m["role"] for m in msgs] == ["user", "assistant"]
    assert msgs[0]["id"] == first["id"] and msgs[0]["content"] == "Erste Frage, genauer" and msgs[0]["edited_at"]
    assert msgs[1]["content"] == "Neue Antwort"
    # Qwen saw only the changed question, not the old rest
    assert fake_llm.messages[-1][1:] == [{"role": "user", "content": "Erste Frage, genauer"}]

    # an answer cannot be edited, unknown IDs cannot either
    r = client.post(f"/api/chats/{chat['id']}/messages/{msgs[1]['id']}/edit", json={"content": "x"})
    assert r.status_code == 404
    r = client.post(f"/api/chats/{chat['id']}/messages/nope/edit", json={"content": "x"})
    assert r.status_code == 404
    assert client.post(f"/api/chats/{chat['id']}/messages/{first['id']}/edit", json={"content": "  "}).status_code == 422


def test_lost_question_in_the_middle_is_answered_in_place(client, fake_llm, settings):
    """"Send again" on a question without an answer replaces from there instead of appending it."""
    chat_id = "ab" * 16
    (settings.chats_dir / f"{chat_id}.json").write_text(json.dumps({
        "id": chat_id, "title": "Lücke", "created_at": "2026-12-16T08:00:00.000Z",
        "updated_at": "2026-12-16T08:00:00.000Z",
        "messages": [
            {"id": "u1", "role": "user", "content": "Verlorene Frage"},
            {"id": "u2", "role": "user", "content": "Spätere Frage"},
            {"id": "a2", "role": "assistant", "content": "Antwort zwei"},
        ],
    }))
    stream(client, f"/api/chats/{chat_id}/messages/u1/edit", {"content": "Verlorene Frage"})
    msgs = client.get(f"/api/chats/{chat_id}").json()["messages"]
    assert [m["content"] for m in msgs] == ["Verlorene Frage", "Hallo Welt!"]
    assert "edited_at" not in msgs[0]  # same text: not marked as edited


# ---- Personas and notes ---------------------------------------------------------------
def test_personas_crud_and_system_prompt(client, fake_llm):
    personas = client.get("/api/personas").json()
    names = [p["name"] for p in personas["personas"]]
    assert names == ["Schreibhilfe", "Code", "Steuern"]
    assert personas["profiles"] == ["praezise", "normal", "kreativ"]

    created = client.post("/api/personas", json={"name": "  Reiseplanung ", "prompt": "Plane Reisen mit der Bahn.", "thinking": True, "profile": "kreativ"})
    assert created.status_code == 201
    persona = created.json()
    assert persona["name"] == "Reiseplanung" and persona["thinking"] is True
    assert client.post("/api/personas", json={"name": "reiseplanung"}).status_code == 409
    assert client.post("/api/personas", json={"name": " "}).status_code == 422

    chat = client.post("/api/chats", json={"persona_id": persona["id"]}).json()
    assert chat["persona_id"] == persona["id"]
    send(client, chat["id"], "Nach Wien?")
    system = fake_llm.messages[-1][0]["content"]
    assert "Rolle für diesen Chat (Reiseplanung)" in system and "Plane Reisen mit der Bahn." in system

    patched = client.patch(f"/api/personas/{persona['id']}", json={"prompt": "Nur Nachtzüge."}).json()
    assert patched["prompt"] == "Nur Nachtzüge." and patched["name"] == "Reiseplanung"
    send(client, chat["id"], "Und zurück?")
    assert "Nur Nachtzüge." in fake_llm.messages[-1][0]["content"]

    # switch and remove the persona in the chat
    assert client.patch(f"/api/chats/{chat['id']}", json={"persona_id": "code"}).json()["persona_id"] == "code"
    assert client.patch(f"/api/chats/{chat['id']}", json={"persona_id": None}).json()["persona_id"] is None
    assert client.patch(f"/api/chats/{chat['id']}", json={"persona_id": "gibtsnicht"}).status_code == 422
    assert client.post("/api/chats", json={"persona_id": "gibtsnicht"}).status_code == 422
    assert client.patch(f"/api/chats/{chat['id']}", json={}).status_code == 422

    assert client.delete(f"/api/personas/{persona['id']}").status_code == 204
    assert client.delete(f"/api/personas/{persona['id']}").status_code == 404
    assert [p["name"] for p in client.get("/api/personas").json()["personas"]] == names


def test_what_a_persona_sets_stays_in_its_chat(client, fake_llm):
    persona = client.post("/api/personas", json={"name": "Reise", "thinking": True}).json()["id"]
    plain = client.post("/api/chats").json()
    assert plain["persona_style"] is None
    chat = client.post("/api/chats", json={"persona_id": "steuern"}).json()
    path = f"/api/chats/{chat['id']}"
    assert chat["persona_style"] == {"thinking_level": "full", "profile": "praezise"}
    # changed in this chat only: the persona stays as it is
    client.patch(path, json={"persona_style": {"thinking_level": "short"}})
    assert client.patch(path, json={"persona_style": {"profile": "kreativ"}}).json()["persona_style"] == {"thinking_level": "short", "profile": "kreativ"}
    assert client.post("/api/chats", json={"persona_id": "steuern"}).json()["persona_style"] == {"thinking_level": "full", "profile": "praezise"}
    # another persona starts with its own, one without a style leaves that to the person
    assert client.patch(path, json={"persona_id": persona}).json()["persona_style"] == {"thinking_level": "full", "profile": None}
    client.patch(path, json={"persona_style": {"thinking_level": "off"}})
    assert client.patch(path, json={"persona_id": None}).json()["persona_style"] is None
    assert client.patch(path, json={"persona_style": {"thinking_level": "full"}}).json()["persona_style"] is None
    assert client.patch(path, json={"persona_style": {"thinking_level": "much"}}).status_code == 422
    # begun with a change
    new = client.post("/api/chats", json={"persona_id": "steuern", "persona_style": {"thinking_level": "off"}}).json()
    assert new["persona_style"] == {"thinking_level": "off", "profile": "praezise"}


def test_deleted_persona_falls_back_to_standard(client, fake_llm):
    chat = client.post("/api/chats", json={"persona_id": "steuern"}).json()
    client.delete("/api/personas/steuern")
    send(client, chat["id"], "Hallo")
    assert "Rolle für diesen Chat" not in fake_llm.messages[-1][0]["content"]


def test_notes_are_confirmed_list_and_go_into_system_prompt(client, fake_llm, settings):
    assert client.get("/api/notizen").json() == {"notizen": []}
    note = client.post("/api/notizen", json={"text": "  Ich wohne in Hamburg  "}).json()
    assert note["text"] == "Ich wohne in Hamburg"
    again = client.post("/api/notizen", json={"text": "ich wohne in hamburg"}).json()
    assert again["id"] == note["id"]  # not twice
    client.post("/api/notizen", json={"text": "Ich fahre ein Lastenrad"})
    assert client.patch(f"/api/notizen/{note['id']}", json={"text": "Ich wohne in Altona"}).json()["text"] == "Ich wohne in Altona"
    assert client.post("/api/notizen", json={"text": "x" * 501}).status_code == 422

    chat = client.post("/api/chats").json()
    send(client, chat["id"], "Wohin am Wochenende?")
    system = fake_llm.messages[-1][0]["content"]
    day = datetime.now().strftime("%Y-%m-%d")
    assert f"- Ich fahre ein Lastenrad ({day})\n- Ich wohne in Altona ({day})" in system  # what was said last stands last
    saved = json.loads((settings.daten_dir / "notizen.json").read_text())
    assert [n["text"] for n in saved["notizen"]] == ["Ich wohne in Altona", "Ich fahre ein Lastenrad"]

    assert client.delete(f"/api/notizen/{note['id']}").status_code == 204
    assert client.patch(f"/api/notizen/{note['id']}", json={"text": "y"}).status_code == 404
    send(client, chat["id"], "Noch was?")
    assert "Altona" not in fake_llm.messages[-1][0]["content"]


# ---- Context display and summarizing ----------------------------------------------------
def test_context_view_and_full_chat_is_refused(client, fake_llm, settings):
    chat = client.post("/api/chats").json()
    assert client.get(f"/api/chats/{chat['id']}").json()["context"] == {
        "tokens": None, "limit": CONTEXT_LIMIT, "warn_at": int(CONTEXT_LIMIT * 0.75), "estimated": False,
    }
    send(client, chat["id"], "Hallo")
    # FakeLLM reports 10 prompt tokens + 3 generated
    assert client.get(f"/api/chats/{chat['id']}").json()["context"]["tokens"] == 13

    path = settings.chats_dir / f"{chat['id']}.json"
    data = json.loads(path.read_text())
    data["messages"][-1]["stats"]["context_tokens"] = CONTEXT_LIMIT
    path.write_text(json.dumps(data))
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "Noch eine"})
    assert r.status_code == 409 and "zusammen" in r.json()["detail"]


def test_summarize_starts_a_new_chat_with_the_summary(client, fake_llm):
    chat = client.post("/api/chats", json={"persona_id": "code"}).json()
    send(client, chat["id"], "Wir bauen einen Parser.")
    assert client.post(f"/api/chats/{client.post('/api/chats').json()['id']}/summarize").status_code == 409

    fake_llm.script = ["- Parser ", "für CSV"]
    commits_before = list(fake_llm.commits)
    events = stream(client, f"/api/chats/{chat['id']}/summarize")
    done = events[-1]
    assert done[0] == "done" and done[1]["chat"]["title"].endswith("· Fortsetzung")
    # the summary as the last question on the history: the prompt cache applies
    assert fake_llm.calls[-1]["cache"].append_user.startswith("Fasse unser bisheriges Gespräch")
    assert fake_llm.calls[-1]["sampling"] == sampling_for("praezise", False)
    assert fake_llm.calls[-1]["cache"].key == commits_before[-1][1]
    # afterwards the cache holds the summary, no longer the chat: do not commit
    assert fake_llm.commits == commits_before

    new = client.get(f"/api/chats/{done[1]['chat']['id']}").json()
    assert new["summary"] == "- Parser für CSV" and new["summary_of"]["id"] == chat["id"]
    assert new["persona_id"] == "code" and new["messages"] == []
    old = client.get(f"/api/chats/{chat['id']}").json()
    assert old["continued_in"]["id"] == new["id"] and len(old["messages"]) == 2 and not old["generating"]

    fake_llm.script = ["Weiter", " geht's"]
    send(client, new["id"], "Wo waren wir?")
    system = fake_llm.messages[-1][0]["content"]
    assert "Zusammenfassung des bisherigen Gesprächs:\n- Parser für CSV" in system


# ---- Prompt-Cache -------------------------------------------------------------------------
def test_chat_runs_pass_cache_keys_and_commit_after_saving(client, fake_llm):
    chat = client.post("/api/chats").json()
    send(client, chat["id"], "Eins")
    first = fake_llm.calls[-1]["cache"]
    assert first.chat_id == chat["id"] and first.append_user == "Eins"
    assert fake_llm.commits and fake_llm.commits[-1][0] == chat["id"]
    committed = fake_llm.commits[-1][1]

    send(client, chat["id"], "Zwei")
    second = fake_llm.calls[-1]["cache"]
    # key before the new question = committed key after the last answer: warm
    assert second.key == committed and second.append_user == "Zwei"

    # Regenerate: the history before the question does not match the cache (it holds the old answer)
    stream(client, f"/api/chats/{chat['id']}/regenerate")
    third = fake_llm.calls[-1]["cache"]
    assert third.key != fake_llm.commits[-2][1]


class _Tok:
    """Tokenizer stand-in: one character = one token."""

    def encode(self, text, add_special_tokens=False):
        return [ord(c) for c in text]

    def decode(self, ids):
        return "<|im_end|>" if ids == [0] else "".join(chr(i) for i in ids)


def test_mlx_backend_appends_raw_tokens_when_the_key_matches(monkeypatch):
    # mlx-lm is installed only on a Mac with Apple silicon (pyproject markers)
    mlx_lm = pytest.importorskip("mlx_lm", reason="mlx-lm exists only on macOS arm64")
    import mlx_lm.models.cache as cache_mod

    calls = []

    class R:
        def __init__(self, token, n, finish=None):
            self.text, self.token, self.generation_tokens = "x", token, n
            self.generation_tps, self.prompt_tokens, self.finish_reason = 1.0, 0, finish

    def fake_stream_generate(model, tok, prompt, max_tokens, sampler, logits_processors=None, prompt_cache=None, **_kw):
        calls.append({"prompt": list(prompt), "cache": prompt_cache, "processors": logits_processors})
        yield R(ord("a"), 1)
        yield R(0, 2, "stop")  # <|im_end|>

    monkeypatch.setattr(mlx_lm, "stream_generate", fake_stream_generate)
    monkeypatch.setattr(cache_mod, "make_prompt_cache", lambda model: object())
    b = MlxBackend(Path("/nirgends"))
    b.model, b.tokenizer = object(), _Tok()

    chunks = list(b.stream("PROMPT", 10, sampling=sampling_for("normal", False), cache=CacheUse("c1", None, "Hi")))
    assert calls[-1]["prompt"] == [ord(c) for c in "PROMPT"] and calls[-1]["processors"]
    assert chunks[-1].context_tokens == len("PROMPT") + 2
    cache_obj = calls[-1]["cache"]
    assert b.commit_cache("c1", "k1") and not b.commit_cache("anderer", "k1")

    # matching key: only the new question as raw tokens, same cache
    list(b.stream("GANZER PROMPT", 10, cache=CacheUse("c1", "k1", "Und?", thinking=False)))
    assert calls[-1]["cache"] is cache_obj
    suffix = append_suffix("Und?", False, closed=True)
    assert calls[-1]["prompt"] == [ord(c) for c in suffix]
    assert suffix == "\n<|im_start|>user\nUnd?<|im_end|>\n<|im_start|>assistant\n<think>\n\n</think>\n\n"

    # without a commit (the answer was still running / broke off) and with a foreign key: cold
    list(b.stream("NEU", 10, cache=CacheUse("c1", "k1", "?")))
    assert calls[-1]["cache"] is not cache_obj and calls[-1]["prompt"] == [ord(c) for c in "NEU"]
    # Precise without penalty: no logits processors
    list(b.stream("P", 10, sampling=sampling_for("praezise", False)))
    assert calls[-1]["processors"] is None and calls[-1]["cache"] is None
    b.unload = lambda: setattr(b, "session", None)  # Unloading discards the cache (for real: in unload)
    assert append_suffix("Hi", True, closed=False).startswith("<|im_end|>\n<|im_start|>user\nHi")
    assert append_suffix("Hi", True, closed=True).endswith("<|im_start|>assistant\n<think>\n")


def test_history_key_depends_on_system_and_messages():
    a = history_key("s1", [{"role": "user", "content": "x"}])
    assert a == history_key("s1", [{"role": "user", "content": "x"}])
    assert a != history_key("s2", [{"role": "user", "content": "x"}])
    assert a != history_key("s1", [{"role": "user", "content": "y"}])


# ---- AI titles through the helper model -----------------------------------------------------
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("„Wetter in Berlin morgen“.", "Wetter in Berlin morgen"),
        ("Titel: Belege für die Steuer aufbewahren", "Belege für die Steuer aufbewahren"),
        ("<think>\n\n</think>\n\n**Parser für CSV bauen**\nmehr", "Parser für CSV bauen"),
        ("Steuererklärungsbelege", None),  # one word: the title from the first message stays
        ("Das ist ein viel zu langer Titel aus vielen Wörtern", None),
    ],
)
def test_clean_title(raw, expected):
    assert clean_title(raw) == expected


def test_first_answer_gets_an_ai_title(make_app, settings):
    helper = FakeHelper()
    app = make_app(helper_backend=helper)
    studio = app.state.studio
    studio.titles.use_qwen = lambda: False  # Qwen3.6 counts as busy: the helper writes
    studio.titles.poll_seconds = 0.05  # the title waits until the answer releases the workbench
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        send(client, chat["id"], "Wie wird das Wetter morgen in Berlin?")
        wait_for(lambda: client.get(f"/api/chats/{chat['id']}").json()["title"] == "Wetter in Berlin morgen")
        saved = client.get(f"/api/chats/{chat['id']}").json()
        assert saved["title_source"] == "ki" and saved["auto_title"] is False
        sent = helper.calls[-1]
        assert "3 bis 5 Wörter" in sent[0]["content"] and "Wetter morgen in Berlin" in sent[1]["content"]
        # second answer: no new title
        send(client, chat["id"], "Und übermorgen?")
        assert len(helper.calls) == 1
        # a custom title is never overwritten
        other = client.post("/api/chats").json()
        client.patch(f"/api/chats/{other['id']}", json={"title": "Mein Titel"})
        send(client, other["id"], "Hallo")
        assert client.get(f"/api/chats/{other['id']}").json()["title"] == "Mein Titel"
        assert studio.status()["helper"]["model"] == "Qwen3.5 4B"


def test_loaded_qwen_writes_the_title_itself(make_app, fake_llm):
    # Smoke test 12-16: next to a loaded Qwen3.6 the helper model no longer loads for a title
    helper = FakeHelper()
    app = make_app(helper_backend=helper)
    studio = app.state.studio
    studio.titles.poll_seconds = 0.05
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        send(client, chat["id"], "Wie wird das Wetter morgen in Berlin?")
        fake_llm.script = ["Wetter", " in Berlin", " morgen"]
        wait_for(lambda: client.get(f"/api/chats/{chat['id']}").json()["title"] == "Wetter in Berlin morgen")
        assert helper.calls == [] and not studio.helper.loaded
        title_call = fake_llm.calls[-1]
        assert title_call["max_tokens"] == 24
        assert "3 bis 5 Wörter" in fake_llm.messages[-1][0]["content"]


def test_title_via_qwen_never_loads_qwen(make_app, fake_llm):
    app = make_app(helper_backend=FakeHelper())
    studio = app.state.studio
    with open_client(app) as client:
        assert not fake_llm.loaded
        assert client.portal.call(studio.assistant.write_title, [{"role": "user", "content": "x"}], 24) is None
    assert "llm.load" not in fake_llm.log


def test_title_writer_waits_while_an_image_job_waits():
    async def scenario():
        helper = HelperService(FakeHelper(["Kurzer Titel hier"]))
        store = {"c": {"id": "c", "auto_title": True, "messages": [
            {"role": "user", "content": "Frage"}, {"role": "assistant", "content": "Antwort"}]}}
        published = []

        class Store:
            def get(self, cid):
                return store.get(cid)

            def set_ai_title(self, cid, title):
                store[cid].update(title=title, auto_title=False)
                return store[cid]

        blocked = {"reason": "Bildauftrag wartet"}
        writer = TitleWriter(helper, Store(), gate=lambda: blocked["reason"],
                             on_title=lambda cid, t: published.append((cid, t)), poll_seconds=0.01)
        task = asyncio.create_task(writer.run())
        writer.request("c")
        await asyncio.sleep(0.05)
        assert store["c"]["auto_title"] is True and not published
        blocked["reason"] = None
        for _ in range(100):
            if published:
                break
            await asyncio.sleep(0.01)
        task.cancel()
        helper.shutdown()
        assert published == [("c", "Kurzer Titel hier")]

    asyncio.run(scenario())


def test_no_helper_model_keeps_heuristic_title(make_app, settings):
    app = make_app()  # the test folder has no modelle/Qwen3.5-4B-4bit
    studio = app.state.studio
    assert studio.helper.available is False and studio.status()["helper"]["state"] == "fehlt"
    with open_client(app) as client:
        chat = client.post("/api/chats").json()
        send(client, chat["id"], "Wie wird das Wetter?")
        assert client.get(f"/api/chats/{chat['id']}").json()["title"] == "Wie wird das Wetter?"


# ---- Helper process (protocol, without a real model) -------------------------------------------
FAKE_WORKER = textwrap.dedent(
    """
    import json, sys
    print("Bibliothek sagt hallo")  # foreign output on stdout is skipped
    sys.stdout.flush()
    for line in sys.stdin:
        req = json.loads(line)
        if req["cmd"] == "load":
            print(json.dumps({"ok": True}), flush=True)
        elif req["cmd"] == "generate":
            text = req["messages"][-1]["content"].upper()
            print(json.dumps({"text": text, "tokens": 3}), flush=True)
        elif req["cmd"] == "quit":
            break
    """
)


@helper_pipes
def test_subprocess_helper_speaks_json_lines(tmp_path):
    script = tmp_path / "worker.py"
    script.write_text(FAKE_WORKER)
    model = tmp_path / "modell"
    model.mkdir()
    helper = SubprocessHelper(model, argv=[sys.executable, str(script)])
    assert helper.loaded is False
    assert helper.generate([{"role": "user", "content": "hallo"}], 8) == "HALLO"
    assert helper.loaded is True
    proc = helper.proc
    helper.unload()
    assert helper.loaded is False and proc.poll() is not None


@helper_pipes
def test_real_worker_reports_missing_model_without_loading(tmp_path):
    helper = SubprocessHelper(tmp_path / "fehlt")
    with pytest.raises(HelperError, match="fehlt"):
        helper.load()
    # The process starts but the folder is missing: the worker reports it without loading mlx
    worker = SubprocessHelper(tmp_path, argv=[sys.executable, "-m", "studio_server.helper_worker", str(tmp_path / "nope")])
    worker.model_dir = tmp_path  # let the pre-check pass
    with pytest.raises(HelperError, match="Helfer-Modell fehlt"):
        worker.load()
    assert worker.proc is None


def test_helper_stream_chunk_has_context_field():
    assert Chunk(text="a").context_tokens is None


def test_export_markdown_shows_summary_and_cut_answers():
    from studio_server.export import chat_markdown

    md = chat_markdown({
        "title": "Parser · Fortsetzung",
        "summary": "- CSV\n- Tests",
        "summary_of": {"id": "x", "title": "Parser"},
        "messages": [
            {"role": "user", "content": "Weiter?"},
            {"role": "assistant", "content": "Halb", "stats": {"finish_reason": "length"}},
        ],
    })
    assert "> Fortsetzung von „Parser“. Zusammenfassung:\n> - CSV\n> - Tests" in md
    assert "Halb\n\n_(Antwort gekürzt)_" in md
