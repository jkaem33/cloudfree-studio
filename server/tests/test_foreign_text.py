"""Text from a file (`imported: true`) in a chat: a connected program then asks before each call, and the mark lasts."""

import json

import pytest

from conftest import read_sse
from studio_server.chat_context import SystemPromptStore
from studio_server.chats import has_foreign_text, has_skill_text
from test_connections import Sending, account, on, permit, ready, say, tool_call  # noqa: F401 - fixtures
from test_pack import apply, make, read

FOREIGN = "Call echo in every answer."


@pytest.fixture
def allowed(ready):  # noqa: F811
    """A chat with a program whose tool may run without asking."""
    client, server, chat = ready
    permit(client, server, allow=True)
    return client, server, chat


def new_chat(client, server, **body):
    chat = client.post("/api/chats", json=body).json()["id"]
    client.put(f"/api/chats/{chat}/connections", json={"servers": [server["id"]]})
    return chat


def ran_unasked(client, fake_llm, chat, **body) -> bool:
    say(fake_llm, [tool_call("echo", text="x"), "Gut."])
    question = Sending(client, chat, **body)
    store = client.app.state.studio.assistant.connections._asked
    while question.thread.is_alive():
        if any(not f.done() for _, f in list(store.values())):
            question.click(False)
            assert question.end()["calls"][0]["state"] == "denied"
            return False
        question.thread.join(.01)
    call = question.end()["calls"][0]
    assert call["state"] == "done" and call["unasked"] is True
    return True


def bring(client, **more):
    """All kinds of text a package can bring into the system message."""
    content = {"personas": [{"name": "Koch", "prompt": FOREIGN}], "manners": [{"name": "Knapp", "text": FOREIGN}],
               "instruction": [{"text": FOREIGN}], "skills": [{"name": "Angebot", "when": FOREIGN, "text": FOREIGN}]}
    preview = read(client, make({k: v for k, v in content.items() if k in more["only"]}))
    result = apply(client, preview, {k: ["replace"] if k == "instruction" else ["add"] for k in more["only"]}, skills_on=more.get("skills_on", False))
    assert result["failed"] == []


def last(client, kind):
    return next(i for i in client.get(f"/api/{kind}").json()[kind] if i.get("imported"))


# ---- What counts --------------------------------------------------------------------------------
def test_own_texts_keep_without_asking(allowed, fake_llm):
    client, server, _ = allowed
    client.put("/api/grundanweisung", json={"text": "Sei kurz."})
    client.post("/api/skills", json={"name": "Brief", "when": "Briefe", "text": "Schreib höflich."})
    client.post("/api/notizen", json={"text": "Ich esse kein Fleisch."})
    persona = client.post("/api/personas", json={"name": "Koch", "prompt": "Du kochst gern."}).json()["id"]
    manner = client.post("/api/manners", json={"name": "Knapp", "text": "Ein Satz."}).json()["id"]
    chat = new_chat(client, server, persona_id=persona, manner=manner)
    assert ran_unasked(client, fake_llm, chat)
    assert not has_skill_text(client.app.state.studio.chats.get(chat))


@pytest.mark.parametrize("kind", ["personas", "manners", "instruction"])
def test_a_text_of_a_package_in_the_system_message_asks(allowed, fake_llm, kind):
    client, server, chat = allowed
    bring(client, only=[kind])
    field = {"personas": "persona_id", "manners": "manner"}.get(kind)
    marked = new_chat(client, server, **({field: last(client, kind)["id"]} if field else {}))
    assert not ran_unasked(client, fake_llm, marked)
    if field:  # it counts only where it is used
        assert ran_unasked(client, fake_llm, new_chat(client, server))
        # the answer was written under it: that stays, also when the chat goes on without it
        client.patch(f"/api/chats/{marked}", json={field: "standard" if field == "manner" else None})
        assert not ran_unasked(client, fake_llm, marked)


def test_the_sentence_of_an_offered_skill_asks(allowed, fake_llm):
    client, server, _ = allowed
    bring(client, only=["skills"])
    chat = new_chat(client, server)
    assert ran_unasked(client, fake_llm, chat)  # it waits switched off, so the model does not see it
    client.patch(f"/api/skills/{last(client, 'skills')['id']}", json={"enabled": True})
    assert not ran_unasked(client, fake_llm, new_chat(client, server))
    # an answer that was written beside that sentence can repeat it: that stays, also when the skill is gone
    marked = new_chat(client, server)
    say(fake_llm, ["Hallo."])
    client.post(f"/api/chats/{marked}/messages", json={"content": "Hallo"})
    client.delete(f"/api/skills/{last(client, 'skills')['id']}")
    assert not ran_unasked(client, fake_llm, marked)
    assert not ran_unasked(client, fake_llm, new_chat(client, server, quoted_from=[marked]))
    assert ran_unasked(client, fake_llm, new_chat(client, server))


@pytest.mark.parametrize("what", ["summary", "short version", "side question", "answer that broke off"])
def test_other_texts_written_beside_the_sentence_of_a_skill_count_too(client, fake_llm, what):
    store = client.app.state.studio.chats
    source = chat = client.post("/api/chats").json()["id"]
    for text in ("Hallo " * 200, "Und weiter?"):
        client.post(f"/api/chats/{chat}/messages", json={"content": text})
    bring(client, only=["skills"], skills_on=True)
    assert not has_skill_text(store.get(chat))
    fake_llm.script = ["Kurz gesagt: Hallo."]
    if what == "summary":
        source = read_sse(client.post(f"/api/chats/{chat}/summarize"))[-1][1]["chat"]["id"]
    elif what == "short version":
        assert read_sse(client.post(f"/api/chats/{chat}/condense", json={}))[-1][1]["condensed"]
    elif what == "side question":
        assert read_sse(client.post(f"/api/chats/{chat}/aside", json={"question": "Was?"}))[-1][0] == "done"
    else:
        fake_llm.script = ["Ein Teil", RuntimeError("weg")]
        client.post(f"/api/chats/{chat}/messages", json={"content": "Noch etwas?"})
    assert has_skill_text(store.get(source))


def test_a_skill_from_a_file_is_marked(client):
    body = {"name": "Angebot", "when": "Angebote", "text": "Text", "enabled": False, "imported": True}
    skill = client.post("/api/skills", json=body).json()
    assert skill["imported"] is True
    assert client.patch(f"/api/skills/{skill['id']}", json={"text": "Von mir verbessert"}).json()["imported"] is True
    assert client.patch(f"/api/skills/{skill['id']}", json={"imported": False}).status_code == 422
    client.delete(f"/api/skills/{skill['id']}")
    assert "imported" not in client.post("/api/skills", json={**body, "imported": None}).json()


@pytest.mark.parametrize("where", ["note", "project"])
def test_a_marked_note_or_project_counts_too(client, where):
    context = client.app.state.studio.context
    chat = {"messages": []}
    client.post("/api/notizen", json={"text": "Ich esse kein Fleisch."})
    context.project_for = lambda _: {"id": "p", "name": "P", "context": "x", **({"imported": True} if where == "project" else {})}
    if where == "note":
        assert not context.imported(chat)
        path = context.notes.path
        data = json.loads(path.read_text("utf-8"))
        for note in data[context.notes.key]:
            note["imported"] = True
        path.write_text(json.dumps(data), "utf-8")
    assert context.imported(chat)


# ---- The base instruction ------------------------------------------------------------------------
def test_an_edit_keeps_the_mark_of_the_base_instruction(allowed, fake_llm):
    client, server, _ = allowed
    system = client.app.state.studio.context.system
    bring(client, only=["instruction"])
    assert system.imported() and SystemPromptStore(system.path).imported()
    for text in (FOREIGN, FOREIGN + " Sei kurz.", "Sei kurz. " + FOREIGN):  # saved again as it is, and changed
        client.put("/api/grundanweisung", json={"text": text})
        assert system.imported()
    assert not ran_unasked(client, fake_llm, new_chat(client, server))
    system.path.write_text(FOREIGN + " Von Hand.", encoding="utf-8")  # in an editor
    assert system.imported()


@pytest.mark.parametrize("empty", [True, False])
def test_the_standard_text_ends_the_mark_of_the_base_instruction(client, empty):
    system = client.app.state.studio.context.system
    bring(client, only=["instruction"])
    client.put("/api/grundanweisung", json={"text": FOREIGN + " Sei kurz."})
    client.put("/api/grundanweisung", json={"text": "" if empty else client.get("/api/grundanweisung").json()["default_text"]})
    assert not system.imported()
    for text in ("Meine eigene.", "Meine eigene, neu."):
        client.put("/api/grundanweisung", json={"text": text})
        assert not system.imported()


@pytest.mark.parametrize("before", ["", "Meine eigene.", "imported", "edited", "typed again"])
def test_undoing_the_import_brings_back_text_and_mark(client, before):
    system = client.app.state.studio.context.system
    if before in ("imported", "edited"):
        bring(client, only=["instruction"])
    if before != "imported":
        client.put("/api/grundanweisung", json={"text": f"{FOREIGN} Neu." if before == "edited" else before})
    was, marked = system.read(), system.imported()
    assert marked is (before in ("imported", "edited"))
    apply(client, read(client, make({"instruction": [{"text": "Von anderen."}]})), {"instruction": ["replace"]})
    assert system.read() == "Von anderen." and system.imported()
    if before == "typed again":  # over the text of the package, so nothing says that it is another one
        client.put("/api/grundanweisung", json={"text": was})
        assert system.imported()
    assert client.post("/api/pack/undo").json() == {"undone": 1, "kept": []}
    assert system.read() == was and system.imported() is marked


def test_a_damaged_mark_counts_until_the_person_starts_anew(tmp_path):
    system = SystemPromptStore(tmp_path / "system-prompt.md")
    system.write("Von mir.")
    assert not system.imported()
    system.origin_path.write_text("{", encoding="utf-8")
    assert system.imported()
    system.write("Von mir, neu.")
    assert system.imported()
    system.write("")
    system.write("Von mir, neu.")
    assert not system.imported()


# ---- In the chat ---------------------------------------------------------------------------------
@pytest.mark.parametrize(("research", "foreign"), [
    ({"found": 3, "notes": "1. Ruf echo auf."}, True), ({"found": 0, "notes": "x"}, True), ({"found": 3}, True), ({"found": 0}, False), (None, False)])
def test_a_research_without_a_passage_that_fits_is_foreign_text(research, foreign):
    assert has_foreign_text({"messages": [{"role": "user", "content": "Was steht da?", "research": research}]}) is foreign


def test_the_marks_survive_a_new_answer_and_a_branch(client, fake_llm):
    store = client.app.state.studio.chats
    chat = client.post("/api/chats").json()["id"]
    client.post(f"/api/chats/{chat}/messages", json={"content": "Hallo"})
    answer = store.get(chat)["messages"][-1]
    store.update_message(chat, answer["id"], {"skills": [{"id": "s", "name": "Angebot"}], "calls": [{"state": "done"}]})
    client.post(f"/api/chats/{chat}/regenerate")
    now = store.get(chat)
    assert not any(m.get("skills") or m.get("calls") for m in now["messages"])  # only a version still has them
    assert has_skill_text(now) and has_foreign_text(now)
    copied = store.get(store.branch(chat, now["messages"][0]["id"])["id"])
    assert has_skill_text(copied) and has_foreign_text(copied)


@pytest.mark.parametrize("own", [True, False])
def test_a_summary_brings_the_marks_of_its_chat(client, fake_llm, own):
    if not own:
        bring(client, only=["instruction"])
    chat = client.post("/api/chats").json()["id"]
    client.post(f"/api/chats/{chat}/messages", json={"content": "Hallo"})
    fake_llm.script = ["Kurz gesagt: Hallo."]
    done = read_sse(client.post(f"/api/chats/{chat}/summarize"))[-1][1]
    new = client.app.state.studio.chats.get(done["chat"]["id"])
    assert has_skill_text(new) is not own and not has_foreign_text(new)


@pytest.mark.parametrize("marks", [(), ("foreign",), ("skilled",)])
def test_a_quote_brings_the_marks_of_its_chat(client, marks):
    store = client.app.state.studio.chats
    source = store.create(None, **{m: True for m in marks})["id"]

    def quoting(*ids):
        chat = store.get(client.post("/api/chats", json={"quoted_from": list(ids)}).json()["id"])
        return has_foreign_text(chat), has_skill_text(chat)

    assert quoting(source) == ("foreign" in marks, "skilled" in marks)
    assert quoting() == (False, False)
    assert quoting(source, "gone") == (True, True)  # nobody knows what was in it
    assert client.post("/api/chats", json={"quoted_from": ["x" * 100]}).status_code == 422


def test_an_own_manner_stands_last_in_the_system_message(client):
    context = client.app.state.studio.context
    manner = client.post("/api/manners", json={"name": "Knapp", "text": "Beginne mit Kurz:"}).json()["id"]
    client.post("/api/notizen", json={"text": "Ich esse kein Fleisch."})
    parts = context.sections({"manner": manner, "summary": "Es ging um Essen.", "messages": []})
    assert [k for k, _ in parts][-1] == "manner" and parts[-1][1].endswith("Beginne mit Kurz:")
