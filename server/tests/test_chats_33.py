"""3.3: deleted chats, temporary chats, earlier chats as knowledge, skills, answers as documents."""

import json
import threading

import pytest
from PIL import Image as PILImage

from conftest import read_sse, wait_for
from studio_server import chat_tool, skills
from test_knowledge import open_client, vision_app  # noqa: F401 - fixture
from studio_server.chat_search import ChatSearch, asks_back
from studio_server.chats import ChatStore
from studio_server.llm import Unresponsive


def send(client, chat_id, content="Hallo", **body):
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": content, **body}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def new_chat(client, **body):
    return client.post("/api/chats", json=body).json()["id"]


def png(tmp_path, name="a.png"):
    path = tmp_path / name
    PILImage.new("RGB", (80, 80), "red").save(path)
    return path.read_bytes()


def upload_image(client, tmp_path):
    r = client.post("/api/chatbilder", params={"name": "a.png"}, content=png(tmp_path))
    assert r.status_code in (200, 201), r.text
    return r.json()["id"]


# ---- Deleted chats -----------------------------------------------------------------------
def test_deleted_chat_can_be_read_and_brought_back(client):
    cid = new_chat(client)
    send(client, cid, "Was kostet die Heizung?")
    client.delete(f"/api/chats/{cid}")
    [row] = client.get("/api/chats/papierkorb").json()["chats"]
    assert row["key"] == cid and row["message_count"] == 2 and row["readable"] and row["deleted_at"]
    seen = client.get(f"/api/chats/papierkorb/{cid}").json()
    assert [m["role"] for m in seen["messages"]] == ["user", "assistant"]
    assert client.get("/api/chats").json() == []  # reading it does not bring it back
    back = client.post(f"/api/chats/papierkorb/{cid}/wiederherstellen").json()
    assert back["id"] == cid and "deleted_at" not in client.get(f"/api/chats/{cid}").json()
    assert client.get("/api/chats/papierkorb").json()["chats"] == []
    assert client.post(f"/api/chats/papierkorb/{cid}/wiederherstellen").status_code == 404
    send(client, cid, "Und weiter?")  # the chat goes on


def test_restore_never_overwrites_a_chat(client, settings):
    cid = new_chat(client, title="Erster")
    path = settings.chats_dir / f"{cid}.json"
    kept = path.read_text()
    client.delete(f"/api/chats/{cid}")
    path.write_text(kept)
    client.delete(f"/api/chats/{cid}")
    keys = {c["key"] for c in client.get("/api/chats/papierkorb").json()["chats"]}
    assert keys == {cid, f"{cid}-2"}
    assert client.post(f"/api/chats/papierkorb/{cid}/wiederherstellen").json()["id"] == cid
    other = client.post(f"/api/chats/papierkorb/{cid}-2/wiederherstellen").json()["id"]
    assert other != cid and len(client.get("/api/chats").json()) == 2


@pytest.fixture
def seeing(vision_app):  # noqa: F811
    """A Studio whose chat model can look at images."""
    with open_client(vision_app()) as client:
        yield client


def test_purge_deletes_the_file_and_only_unused_images(seeing, tmp_path, settings):
    client = seeing
    img = upload_image(client, tmp_path)
    cid = new_chat(client)
    send(client, cid, "Was ist das?", images=[img])
    question = client.get(f"/api/chats/{cid}").json()["messages"][0]["id"]
    branch = client.post(f"/api/chats/{cid}/branch/{question}")
    assert branch.status_code in (200, 201), branch.text
    client.delete(f"/api/chats/{cid}")
    assert client.delete(f"/api/chats/papierkorb/{cid}").status_code == 204
    assert not (settings.chats_trash_dir / f"{cid}.json").exists()
    assert client.get(f"/api/chatbilder/{img}").status_code == 200  # the branch shows it
    client.delete(f"/api/chats/{branch.json()['id']}")
    assert client.delete("/api/chats/papierkorb").json() == {"deleted": 1}
    assert client.get(f"/api/chatbilder/{img}").status_code == 404


def test_trash_with_a_damaged_file_and_bad_names(client, settings):
    settings.chats_trash_dir.mkdir(parents=True, exist_ok=True)
    (settings.chats_trash_dir / ("a" * 32 + ".json")).write_text("{")
    (settings.chats_trash_dir / "notes.json").write_text("{}")
    [row] = client.get("/api/chats/papierkorb").json()["chats"]
    assert row["readable"] is False
    assert client.post(f"/api/chats/papierkorb/{row['key']}/wiederherstellen").status_code == 404
    assert client.delete("/api/chats/papierkorb/..%2f..%2fsettings").status_code in (404, 405)
    assert client.delete("/api/chats/papierkorb/notes").status_code == 404
    assert client.delete("/api/chats/papierkorb").json() == {"deleted": 1}
    assert (settings.chats_trash_dir / "notes.json").exists()  # not a chat: left alone


# ---- Temporary chats ----------------------------------------------------------------------
def test_temporary_chat_leaves_no_trace_on_disk(client, settings):
    cid = new_chat(client, temporary=True)
    send(client, cid, "Mein Geheimwort lautet Zitronenfalter")
    [row] = client.get("/api/chats").json()
    assert row["id"] == cid and row["temporary"] is True
    assert client.get(f"/api/chats/{cid}").json()["temporary"] is True
    assert client.get("/api/chats/suche", params={"q": "Zitronenfalter"}).json().get("total", 0) == 0
    for path in settings.home.rglob("*"):
        if path.is_file():
            try:
                found = path.read_bytes()
            except (FileNotFoundError, PermissionError):
                assert path.suffix == ".tmp", path  # Studio is replacing a file: Windows locks it meanwhile
                continue
            assert b"Zitronenfalter" not in found, path
    assert client.delete(f"/api/chats/{cid}").status_code == 204
    assert client.get(f"/api/chats/{cid}").status_code == 404
    assert client.get("/api/chats/papierkorb").json()["chats"] == []


def test_temporary_chat_can_be_kept(client, settings):
    cid = new_chat(client, temporary=True)
    send(client, cid, "Doch wichtig")
    kept = client.post(f"/api/chats/{cid}/behalten").json()
    assert "temporary" not in kept and len(kept["messages"]) == 2
    assert json.loads((settings.chats_dir / f"{cid}.json").read_text())["messages"][0]["content"] == "Doch wichtig"
    assert client.post(f"/api/chats/{cid}/behalten").status_code == 409
    assert "temporary" not in client.get("/api/chats").json()[0]


def test_images_of_a_temporary_chat_go_with_it(seeing, tmp_path):
    client = seeing
    img = upload_image(client, tmp_path)
    cid = new_chat(client, temporary=True)
    send(client, cid, "Was ist das?", images=[img])
    client.app.state.studio.prune_chat_images(now=9e12)  # in use: the hourly clean-up keeps it
    assert client.get(f"/api/chatbilder/{img}").status_code == 200
    client.delete(f"/api/chats/{cid}")
    assert client.get(f"/api/chatbilder/{img}").status_code == 404


def test_images_of_temporary_chats_are_gone_after_a_restart(seeing, tmp_path):
    client = seeing
    lost, kept = upload_image(client, tmp_path), upload_image(client, tmp_path)
    a, b = new_chat(client, temporary=True), new_chat(client, temporary=True)
    send(client, a, "x", images=[lost])
    send(client, b, "x", images=[kept])
    client.post(f"/api/chats/{b}/behalten")
    images = client.app.state.studio.chat_images
    assert images.drop_temporary() == 1
    assert images.get(lost) is None and images.get(kept) is not None


def test_images_of_temporary_chats_go_when_studio_quits(vision_app, tmp_path):  # noqa: F811
    app = vision_app()
    with open_client(app) as client:
        lost, kept = upload_image(client, tmp_path), upload_image(client, tmp_path)
        send(client, new_chat(client, temporary=True), "x", images=[lost])
        send(client, new_chat(client), "x", images=[kept])
    images = app.state.studio.chat_images
    assert images.get(lost) is None and images.get(kept) is not None


def test_the_browser_keeps_no_copy_of_a_chat_image(seeing, tmp_path):
    for temporary in (True, False):
        img = upload_image(seeing, tmp_path)
        send(seeing, new_chat(seeing, temporary=temporary), "x", images=[img])
        assert seeing.get(f"/api/chatbilder/{img}").headers["cache-control"] == "no-store"


def test_a_saved_file_cannot_call_itself_temporary(client, settings):
    cid = new_chat(client)
    path = settings.chats_dir / f"{cid}.json"
    path.write_text(json.dumps({**json.loads(path.read_text()), "temporary": True}))
    client.patch(f"/api/chats/{cid}", json={"title": "Neu"})
    assert [c["id"] for c in client.get("/api/chats").json()] == [cid]
    client.delete(f"/api/chats/{cid}")
    assert client.get("/api/chats").json() == [] and not path.exists()


def test_deleting_for_good_takes_the_copy_of_a_damaged_file_along(client, settings):
    lost, other = new_chat(client), new_chat(client)
    for cid in (lost, other):
        (settings.chats_dir / f"{cid}.json").write_text("{ secret")
    client.get("/api/chats")
    copies = settings.broken_dir / "chats"
    assert len(list(copies.iterdir())) == 2
    client.delete(f"/api/chats/{lost}")
    assert len(list(copies.iterdir())) == 2  # in the Trash: still there
    client.delete(f"/api/chats/papierkorb/{lost}")
    [left] = copies.iterdir()
    assert left.name.startswith(other)


def test_temporary_chat_has_no_image_tool(client, fake_llm):
    send(client, new_chat(client), "Hallo")
    assert fake_llm.tools[-1]
    send(client, new_chat(client, temporary=True), "Hallo")
    assert not fake_llm.tools[-1]


# ---- Earlier chats as knowledge ------------------------------------------------------------
@pytest.mark.parametrize("question, expected", [
    ("Was hatten wir zur Heizung beschlossen?", True),
    ("Was haben wir über den Urlaub besprochen?", True),
    ("Weißt du noch, wie der Hund heißt?", True),
    ("Steht das in einem früheren Chat?", True),
    ("What did we decide about the heating?", True),
    ("Did we already discuss the budget?", True),
    ("Look in my earlier chats for the recipe", True),
    ("Was kostet eine Heizung?", False),
    ("Wie haben die Römer gebaut?", False),
    ("What did Napoleon decide in 1812?", False),
    ("Schreib eine Einladung", False),
])
def test_asks_back(question, expected):
    assert asks_back(question) is expected


def _saved(store, title, *messages):
    chat = store.create(title)
    for role, text in messages:
        store.append(chat["id"], {"role": role, "content": text})
    return chat["id"]


def test_recall_finds_the_right_chat_despite_endings(tmp_path):
    store = ChatStore(tmp_path / "chats", tmp_path / "trash")
    heating = _saved(store, "Haus", ("user", "Welche Heizungen kommen in Frage?"),
                     ("assistant", "Wir nehmen die Gasheizung von Vaillant, Kosten 9000 Euro."))
    _saved(store, "Urlaub", ("user", "Wohin fahren wir?"), ("assistant", "Nach Dänemark im Juli."))
    search = ChatSearch(store)
    hits = search.recall("Was hatten wir zur Heizung beschlossen?")
    assert [h["chat_id"] for h in hits] == [heating]
    assert "Vaillant" in hits[0]["text"] and hits[0]["n"] == 1 and hits[0]["name"] == "Haus"
    assert search.recall("Was hatten wir zur Heizung beschlossen?", exclude=heating) == []
    assert search.recall("Was hatten wir beschlossen?") == []  # no subject
    assert search.recall("Was war mit dem Zebra?") == []


def test_question_about_earlier_chats_is_answered_with_them(client, fake_llm):
    old = new_chat(client, title="Haus")
    fake_llm.script = ["Wir nehmen die Wärmepumpe."]
    send(client, old, "Welche Heizung nehmen wir?")
    cid = new_chat(client)
    events = send(client, cid, "Was hatten wir zur Heizung beschlossen?")
    question = client.get(f"/api/chats/{cid}").json()["messages"][0]
    assert question["wissen"][0]["chat_id"] == old and question["wissen_chats"] is True
    assert "Wärmepumpe" in fake_llm.prompts[-1] and "[W1]" in fake_llm.prompts[-1]
    assert any(e == "wissen" for e, _ in events)
    # not when it is switched off, not in a temporary chat on its own, silent without a hit
    for body, chat in (({"chats": False}, new_chat(client)), ({}, new_chat(client, temporary=True))):
        send(client, chat, "Was hatten wir zur Heizung beschlossen?", **body)
        assert not client.get(f"/api/chats/{chat}").json()["messages"][0].get("wissen")
    chat = new_chat(client)
    send(client, chat, "Was hatten wir zum Zebra beschlossen?")
    assert not client.get(f"/api/chats/{chat}").json()["messages"][0].get("wissen_hinweis")
    chat = new_chat(client)
    send(client, chat, "Giraffe?", chats=True)  # asked for: then it says that nothing was found
    assert client.get(f"/api/chats/{chat}").json()["messages"][0]["wissen_hinweis"]


# ---- Skills -------------------------------------------------------------------------------
SKILL = {"name": "Angebot", "when": "Wenn ein Angebot geschrieben werden soll", "text": "Immer mit Skonto von 2 Prozent."}


def call(name):
    return f"<tool_call>\n<function={skills.TOOL_NAME}>\n<parameter=name>\n{name}\n</parameter>\n</function>\n</tool_call>"


class Rounds:
    """Another script per round of the model."""

    def __init__(self, fake, rounds):
        self.rounds, self.stream = list(rounds), fake.stream
        self.fake = fake
        fake.stream = self

    def __call__(self, prompt, max_tokens, **opts):
        self.fake.script = [self.rounds.pop(0)] if self.rounds else ["Ende"]
        return self.stream(prompt, max_tokens, **opts)


def test_skill_crud(client):
    made = client.post("/api/skills", json=SKILL)
    assert made.status_code == 201 and made.json()["enabled"] is True
    sid = made.json()["id"]
    assert client.post("/api/skills", json={**SKILL, "name": "angebot"}).status_code == 409
    for missing in ("name", "when", "text"):
        assert client.post("/api/skills", json={**SKILL, "name": "Neu", missing: " "}).status_code == 422
    assert client.post("/api/skills", json={**SKILL, "name": "Lang", "text": "x" * 8001}).status_code == 422
    assert client.patch(f"/api/skills/{sid}", json={"enabled": False}).json()["text"] == SKILL["text"]
    assert client.delete(f"/api/skills/{sid}").status_code == 204
    assert client.delete(f"/api/skills/{sid}").status_code == 404


def test_model_fetches_a_skill_and_writes_on(client, fake_llm):
    client.post("/api/skills", json=SKILL)
    Rounds(fake_llm, [call("Angebot"), "Angebot mit Skonto."])
    cid = new_chat(client)
    events = send(client, cid, "Schreib ein Angebot")
    names = [s["function"]["name"] for s in fake_llm.tools[-1]]
    assert skills.TOOL_NAME in names and chat_tool.TOOL_NAME in names
    assert SKILL["when"] in json.dumps(fake_llm.tools[0], ensure_ascii=False)
    assert SKILL["text"] not in json.dumps(fake_llm.messages[0], ensure_ascii=False)
    assert SKILL["text"] in fake_llm.messages[1][-1]["content"]
    assert ("skill", {"name": "Angebot"}) in events
    answer = events[-1][1]["message"]
    assert answer["content"] == "Angebot mit Skonto." and answer["skills"][0]["name"] == "Angebot"
    assert "tool_call" not in answer["content"] and not answer.get("auftraege")
    assert answer["stats"]["tokens"] == 2
    # the next question still has the instruction
    fake_llm.stream = fake_llm.stream.stream
    fake_llm.script = ["Gern."]
    send(client, cid, "Kürzer")
    assert any(m["role"] == "tool" and SKILL["text"] in m["content"] for m in fake_llm.messages[-1])


def test_a_confused_model_cannot_fetch_forever(client, fake_llm):
    client.post("/api/skills", json=SKILL)
    Rounds(fake_llm, [call("Unsinn")] * 9)
    events = send(client, new_chat(client, temporary=True), "Hallo")
    # once more it is told that there is no such tool, then the person hears what happened
    assert events[-1][0] == "error" and "Werkzeug" in events[-1][1]["detail"]
    assert len(fake_llm.calls) == skills.ROUNDS_MAX + 2
    assert not any(e == "token" for e, _ in events)  # the last call is not shown as text either


def test_a_skill_fetched_twice_is_named_once(client, fake_llm):
    client.post("/api/skills", json=SKILL)
    Rounds(fake_llm, [call("Angebot"), call("Angebot"), "Fertig."])
    cid = new_chat(client)
    events = send(client, cid, "Schreib ein Angebot")
    assert [e for e, _ in events].count("skill") == 1
    answer = client.get(f"/api/chats/{cid}").json()["messages"][-1]
    assert answer["content"] == "Fertig." and [s["name"] for s in answer["skills"]] == ["Angebot"]


class HangsAfter(Rounds):
    """The model hangs at the start of the round after these and has to load again, which waits for `gate`."""

    def __init__(self, fake, rounds):
        super().__init__(fake, rounds)
        fake.alive = lambda: fake.loaded
        self.gate = threading.Event()

    def __call__(self, prompt, max_tokens, **opts):
        if self.rounds:
            return super().__call__(prompt, max_tokens, **opts)
        self.fake.loaded, self.fake.load_gate = False, self.gate
        raise Unresponsive("hung")

    def stop(self, client, chat, ask):
        """Stop in the middle of that second load. Gives the chat as it is then."""
        loads = self.fake.log.count("llm.load")
        question = threading.Thread(target=ask)
        question.start()
        try:
            wait_for(lambda: self.fake.log.count("llm.load") > loads)
            assert client.post(f"/api/chats/{chat}/stop").json() == {"stopped": True}
            return wait_for(lambda: not (view := client.get(f"/api/chats/{chat}").json())["generating"] and view)
        finally:
            self.gate.set()
            question.join(5)


@pytest.mark.parametrize("again", [False, True])
def test_stop_while_a_hung_model_starts_again_keeps_what_was_written(client, fake_llm, again):
    client.post("/api/skills", json=SKILL)
    chat = new_chat(client)
    send(client, chat, "Hallo")
    hangs = HangsAfter(fake_llm, ["Einen Moment. " + call("Angebot")])
    view = hangs.stop(client, chat, lambda: client.post(f"/api/chats/{chat}/regenerate") if again else send(client, chat, "Angebot"))
    *before, question, answer = view["messages"]
    assert (answer["content"], answer["stopped"], answer["stats"]["tokens"]) == ("Einen Moment.", True, 1)
    assert view["context"]["tokens"] == answer["stats"]["context_tokens"] == 11  # as measured in the round before
    assert [s["name"] for s in answer["skills"]] == ["Angebot"]
    assert (len(before), question.get("answer_versions")) == ((0, ["Hallo Welt!"]) if again else (2, None))
    assert client.get(f"/api/chats/{chat}").json()["messages"] == view["messages"]


def test_switched_off_skills_are_not_offered(client, fake_llm):
    sid = client.post("/api/skills", json=SKILL).json()["id"]
    client.patch(f"/api/skills/{sid}", json={"enabled": False})
    send(client, new_chat(client), "Hallo")
    assert skills.TOOL_NAME not in json.dumps(fake_llm.tools[-1])


def test_skill_by_hand(client, fake_llm):
    sid = client.post("/api/skills", json=SKILL).json()["id"]
    cid = new_chat(client)
    send(client, cid, "Für den Garten", skill=sid)
    last = fake_llm.messages[-1][-1]["content"]
    assert SKILL["text"] in last and last.endswith("Für den Garten")
    assert client.get(f"/api/chats/{cid}").json()["messages"][0]["skill"]["name"] == "Angebot"
    client.delete(f"/api/skills/{sid}")  # the message keeps its copy
    send(client, cid, "Weiter")
    assert SKILL["text"] in fake_llm.messages[-1][1]["content"]
    assert client.post(f"/api/chats/{cid}/messages", json={"content": "x", "skill": sid}).status_code == 404


# ---- Answers as documents --------------------------------------------------------------------
def test_edited_answer_keeps_every_text_before(client, fake_llm):
    cid = new_chat(client)
    send(client, cid, "Schreib")
    question, answer = client.get(f"/api/chats/{cid}").json()["messages"]
    url = f"/api/chats/{cid}/messages/{answer['id']}"
    changed = client.patch(url, json={"content": "Meine Fassung"}).json()["messages"]
    assert changed[1]["content"] == "Meine Fassung" and changed[1]["edited_at"]
    assert changed[0]["answer_versions"] == [answer["content"]]
    again = client.patch(url, json={"content": "Zweite Fassung"}).json()["messages"]
    first = changed[1]["content"]
    assert again[0]["answer_versions"] == [answer["content"], first]  # nothing the person wrote is lost
    client.patch(url, json={"content": first})
    back = client.patch(url, json={"content": "Zweite Fassung"}).json()["messages"]
    assert back[0]["answer_versions"] == [answer["content"], first, "Zweite Fassung"]  # each text once
    send(client, cid, "Und nun?")
    assert any(m["content"] == "Zweite Fassung" for m in fake_llm.messages[-1])
    assert client.patch(f"/api/chats/{cid}/messages/{question['id']}", json={"content": "x"}).status_code == 404
    assert client.patch(url, json={"content": "  "}).status_code == 422


def test_answer_cannot_be_edited_while_one_is_written(client, monkeypatch):
    cid = new_chat(client)
    send(client, cid, "Hallo")
    answer = client.get(f"/api/chats/{cid}").json()["messages"][1]["id"]
    monkeypatch.setitem(client.app.state.studio.assistant.chat_runs, cid, object())
    assert client.patch(f"/api/chats/{cid}/messages/{answer}", json={"content": "x"}).status_code == 409




# ---- charts in exports ----------------------------------------------------------------------


def test_chart_becomes_a_table_in_the_export():
    from studio_server import i18n, markdown_html

    chart = '{"type": "bar", "title": "Rent <b>", "unit": "EUR", "labels": ["2024", "2025"], "series": [{"name": "Berlin", "values": [1200.5, "1.310"]}, {"name": "Köln", "values": [-3]}]}'
    with i18n.use_lang("de"):
        html = markdown_html.render(f"Before\n\n```chart\n{chart}\n```\n\nAfter")
    assert "<p><strong>Rent &lt;b&gt;</strong></p>" in html
    assert "<tr><th></th><th>Berlin</th><th>Köln</th></tr>" in html
    assert "<tr><td>2024</td><td>1.200,5\u00a0EUR</td><td>−3\u00a0EUR</td></tr>" in html
    assert "<tr><td>2025</td><td>1.310\u00a0EUR</td><td>–</td></tr>" in html
    assert "<pre>" not in html
    with i18n.use_lang("en"):
        assert "<td>1,200.5\u00a0EUR</td>" in markdown_html.render(f"```chart\n{chart}\n```")


def test_a_broken_chart_and_a_diagram_stay_code():
    from studio_server import markdown_html

    for code in ('{"type": "bar"', "[]", '{"type": "bar", "labels": [], "series": []}', '{"type": 3, "labels": ["a"], "series": [{"values": [1]}]}',
                 '{"type": "bar", "labels": ["a"], "series": [{"values": ["x"]}]}', "[" * 5000):
        assert "<pre><code" in markdown_html.render(f"```chart\n{code}\n```"), code[:40]
    assert '<code class="language-mermaid">' in markdown_html.render("```mermaid\ngraph TD; A-->B\n```")


# ---- Found in the review of 3.3 --------------------------------------------------------------
def test_image_of_a_failed_temporary_send_stays_with_the_saved_chat(seeing, tmp_path):
    client, images = seeing, seeing.app.state.studio.chat_images
    img = upload_image(client, tmp_path)
    images.take([img], temporary=True)
    images.unsend([img])
    images.take([img])
    assert images.drop_temporary() == 0 and images.get(img) is not None


def test_image_shown_by_a_saved_chat_survives_whatever_its_mark(seeing, tmp_path):
    client, studio = seeing, seeing.app.state.studio
    img = upload_image(client, tmp_path)
    cid = new_chat(client, temporary=True)
    send(client, cid, "Was ist das?", images=[img])
    studio.chats.keep(cid)  # ended before the mark was taken off
    assert studio.chat_images.drop_temporary(studio.file_ids_in_use()) == 0
    assert "temporary" not in studio.chat_images.get(img)


@pytest.mark.parametrize("temporary", [True, False])
def test_an_image_call_that_was_not_offered_orders_nothing(client, fake_llm, temporary):
    client.post("/api/skills", json=SKILL)
    if not temporary:
        assert client.patch("/api/einstellungen", json={"bilder_im_chat": False}).status_code == 200
    raw = "<tool_call>\n<function=bild_erzeugen>\n<parameter=prompt>\na cat\n</parameter>\n</function>\n</tool_call>"
    Rounds(fake_llm, ["Gern. " + raw])
    cid = new_chat(client, temporary=temporary)
    events = send(client, cid, "Mal eine Katze")
    names = [t["function"]["name"] for t in fake_llm.tools[-1]]
    assert skills.TOOL_NAME in names and chat_tool.TOOL_NAME not in names
    assert "werkzeug" not in [e for e, _ in events]
    assert client.get("/api/jobs").json() == []
    assert not client.get(f"/api/chats/{cid}").json()["messages"][-1].get("auftraege")


@pytest.mark.parametrize("wanted,texts", [
    ("words", ["Wie viele Berge siehst du, und wo steht die Sonne?", "Welche Farben kommen auf dem Foto vor?", "Was machen die Leute auf dem Bild?",
               "Beschreib bitte das Foto.", "What is written on the sign?", "Kannst du lesen, was auf dem Schild steht?", "Count the boats",
               "Ist das ein Hund?", "welche Blumen sind das da vorne links", "Erzähl mir was über die Burg", "Was ist das da noch mal?",
               "Gib dem Bild einen Titel.", "Zeig mir, wo der Baum steht.", "Show me where the tree is"]),
    ("picture", ["Mach daraus ein Ölgemälde", "Mal es als Comic", "Kannst du das als Comic zeigen?", "Könntest du mir so ein Bild machen?",
                 "Ich hätte das gern im Winter", "Draw this as a cartoon", "Wie würde das bei Nacht aussehen?", "Wie sähe das im Winter aus?",
                 "Wie wäre es mit Schnee?", "Wie wär's mit Schnee?", "How about a version in winter?", "What would it look like in winter?",
                 "Was, wenn da statt dem Auto ein Pferd stehen würde?"]),
    ("both", ["Und jetzt bei Nacht", "Wie hoch würdest du den Turm schätzen?", "How would you sort the things in this picture?", "Was würdest du an dem Zimmer ändern?", "Peux-tu me dessiner ce chat ?",
              "und in 50 jahren, wenn alles zugewachsen ist?", "Steht da irgendwo ein Datum?", ""]),
])
def test_what_a_message_about_a_photo_wants(wanted, texts):
    assert {t: chat_tool.picture_or_words(t) for t in texts} == dict.fromkeys(texts, wanted)


def test_words_beside_a_suggested_picture_are_in_the_language_of_the_question():
    call = "<tool_call>\n<function=bild_erzeugen>\n<parameter=prompt>\na fox\n</parameter>\n</function>\n</tool_call>"
    for question, words in (("What would you change in this room?", "does not exist yet"), ("Was würdest du an dem Zimmer ändern?", "gibt es noch nicht")):
        assert words in chat_tool.words_too(call, question)[-1]["content"]


@pytest.mark.parametrize("text,said,card,words", [
    ("Was ist das?", "", False, "Ein rotes Quadrat."), ("Mal es als Comic", "", True, ""), ("Was ist das?", "Ein Quadrat. ", True, "Ein Quadrat."),
    ("Wie sähe das im Winter aus?", "", True, ""), ("Und jetzt bei Nacht, with the moon and the stars", "", True, "Ein rotes Quadrat."),
])
def test_a_question_about_a_photo_gets_words(vision_app, tmp_path, text, said, card, words):  # noqa: F811
    llm = vision_app.llm
    llm.vision_tools = True
    call = "<tool_call>\n<function=bild_erzeugen>\n<parameter=prompt>\na red square\n</parameter>\n</function>\n</tool_call>"
    Rounds(llm, [said + call, "Ein rotes Quadrat."])
    with open_client(vision_app()) as client:
        cid = new_chat(client)
        events = send(client, cid, text, images=[upload_image(client, tmp_path)])
        answer = client.get(f"/api/chats/{cid}").json()["messages"][-1]
        assert events[-1][0] == "done" and len(answer.get("auftraege") or []) == card
        assert answer["content"] == words
        names = [[t["function"]["name"] for t in tools or []] for tools in llm.tools]
        assert chat_tool.TOOL_NAME in names[0] and len(names) == (2 if words == "Ein rotes Quadrat." else 1)
        assert all(chat_tool.TOOL_NAME not in n for n in names[1:])
        if card and len(names) == 2:  # the model knows what it has suggested
            assert [m["role"] for m in llm.messages[-1][-2:]] == ["assistant", "tool"]
            assert "does not exist yet" in llm.messages[-1][-1]["content"]  # in the language of the question
        send(client, cid, "Mal es als Comic")  # the next question has the tool again
        assert chat_tool.TOOL_NAME in [t["function"]["name"] for t in llm.tools[-1]]


def test_edited_question_searches_where_the_person_asked(client):
    old = new_chat(client, title="Heizung")
    send(client, old, "Die neue Heizung kommt vom Betrieb Wagner")
    cid = new_chat(client)
    send(client, cid, "Was hatten wir zur Heizung beschlossen?")
    question = client.get(f"/api/chats/{cid}").json()["messages"][0]
    assert question["wissen"] and question["wissen_chats"]

    def edit(text):
        with client.stream("POST", f"/api/chats/{cid}/messages/{question['id']}/edit", json={"content": text}) as r:
            events = read_sse(r)
        return events, client.get(f"/api/chats/{cid}").json()["messages"][0]

    events, plain = edit("Was kostet eine Heizung?")
    assert not plain["wissen"] and not plain["wissen_chats"]
    assert ("wissen", {"wissen": None, "hinweis": None}) in events
    _, again = edit("Was hatten wir zur Heizung besprochen?")  # and the other way round
    assert again["wissen"] and again["wissen_chats"]


def test_a_skill_that_does_not_fit_is_not_handed_over(client, fake_llm, monkeypatch):
    client.post("/api/skills", json={**SKILL, "text": "Lang. " * 1000})
    Rounds(fake_llm, [call("Angebot"), "Ohne Anleitung."])
    from studio_server import assistant
    monkeypatch.setattr(assistant, "SKILL_ROOM_TOKENS", 64_500)
    cid = new_chat(client)
    send(client, cid, "Schreib ein Angebot")
    assert not any("Lang. Lang." in (m["content"] or "") for m in fake_llm.messages[-1])
    answer = client.get(f"/api/chats/{cid}").json()["messages"][-1]
    assert answer["content"] == "Ohne Anleitung." and not answer.get("skills")


def test_huge_numbers_and_long_cells_are_no_chart_values():
    from studio_server.charts import number
    assert number(10**400) is None and number(float("nan")) is None and number("x" + " " * 100_000 + "x") is None


def test_excerpt_of_a_long_message_is_quick():
    import time

    from studio_server.chat_search import _excerpt
    text = "Heizung und " * 40_000 + "Heizung Wagner Vertrag"
    start = time.perf_counter()
    assert "Wagner" in _excerpt(text, ["heizung", "wagner", "vertrag"], 900)
    assert time.perf_counter() - start < 3


def test_continue_still_knows_the_skill(client, fake_llm):
    client.post("/api/skills", json=SKILL)
    Rounds(fake_llm, [call("Angebot"), "Angebot mit"])
    fake_llm.finish_reason = "length"
    cid = new_chat(client)
    send(client, cid, "Schreib ein Angebot")
    fake_llm.finish_reason = "stop"
    with client.stream("POST", f"/api/chats/{cid}/continue") as r:
        assert read_sse(r)[-1][0] == "done"
    question = [m for m in fake_llm.messages[-1] if m["role"] == "user"][-1]["content"]
    assert SKILL["text"] in question and question.endswith("Schreib ein Angebot")


def test_a_chart_with_too_many_numbers_stays_code():
    from studio_server import charts, markdown_html

    def chart(labels, series):
        return json.dumps({"type": "bar", "labels": [0] * labels, "series": [{"values": [1]}] * series})

    huge = chart(200, 100_000)  # 20 million numbers, almost all of them gaps
    assert charts.read(huge) is None
    out = markdown_html.render(f"```chart\n{huge}\n```")
    assert out.startswith('<pre><code class="language-chart">') and "<td>" not in out
    assert charts.read(chart(200, 25)) and not charts.read(chart(200, 26)) and charts.read(chart(10, 500))
    # many charts share the limit of the file
    out = markdown_html.render(f"```chart\n{chart(200, 25)}\n```\n\n" * 50)
    assert out.count("<table>") == 40 and out.count("<pre>") == 10
