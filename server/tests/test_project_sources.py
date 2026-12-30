"""Folders and notes of a project (projects.py, chat_context.py)."""

import json

import pytest

from conftest import read_sse
from studio_server import chat_context
from test_knowledge_idle import knowledge_home, low_threshold, open_client, run_until, wissen_app  # noqa: F401 - fixtures


def send(client, chat_id, content="Hallo", **body):
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": content, **body}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def new_chat(client, **body):
    return client.post("/api/chats", json=body).json()["id"]


def project(client, name="Umbau", **body):
    r = client.post("/api/projekte", json={"name": name, **body})
    assert r.status_code == 201, r.text
    return r.json()


def question(client, chat_id, at=0):
    return client.get(f"/api/chats/{chat_id}").json()["messages"][at]


# ---- Folders of a project ----------------------------------------------------------------------
@pytest.fixture
def two_folders(wissen_app, knowledge_home):  # noqa: F811
    (knowledge_home / "Bilder" / "miete.txt").write_text("Die Kaltmiete der Garage beträgt 60 Euro.", encoding="utf-8")
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    with open_client(app) as client:
        client.ids = [studio.wissen.add_folder(str(knowledge_home / name))["id"] for name in ("Dokumente", "Bilder")]
        client.studio = studio
        run_until(studio, "fertig")
        yield client


def names(message):
    return {p["name"] for p in message["wissen"]}


def test_a_project_searches_only_its_folders(two_folders):
    client = two_folders
    documents, garage = client.ids
    pid = project(client, folders=[garage, garage], knowledge=True)["id"]
    [seen] = client.get("/api/projekte").json()["projekte"]
    assert seen["folders"] == [garage] and seen["knowledge"] is True
    cid = new_chat(client, projekt_id=pid)
    for chosen in (None, [documents], [documents, garage]):  # what the page sends does not widen it
        send(client, cid, "Wie hoch ist die Kaltmiete?", wissen=True, **({"folders": chosen} if chosen else {}))
        asked = client.get(f"/api/chats/{cid}").json()["messages"][-2]
        assert names(asked) == {"miete.txt"} and asked["knowledge_folders"] == [garage]
    # a changed question stays inside too, also one from before the chat came into the project
    free = new_chat(client)
    send(client, free, "Wie hoch ist die Kaltmiete?", wissen=True)
    assert names(question(client, free)) == {"miete.txt", "mietvertrag.md"}
    client.patch(f"/api/chats/{free}", json={"projekt_id": pid})
    with client.stream("POST", f"/api/chats/{free}/messages/{question(client, free)['id']}/edit",
                       json={"content": "Kaltmiete der Garage?"}) as r:
        read_sse(r)
    assert names(question(client, free)) == {"miete.txt"}


def test_folders_of_a_project_that_are_no_longer_shared(two_folders):
    client = two_folders
    garage = client.ids[1]
    pid = project(client, folders=[garage])["id"]
    client.delete(f"/api/wissen/ordner/{garage}")
    cid = new_chat(client, projekt_id=pid)
    send(client, cid, "Wie hoch ist die Kaltmiete?", wissen=True)
    asked = question(client, cid)
    assert asked["wissen"] == [] and asked["wissen_hinweis"]  # said, never searched everywhere instead
    assert client.get(f"/api/projekte/{pid}").json()["folders"] == [garage]
    client.patch(f"/api/projekte/{pid}", json={"folders": []})
    send(client, cid, "Wie hoch ist die Kaltmiete?", wissen=True)
    assert names(client.get(f"/api/chats/{cid}").json()["messages"][-2]) == {"mietvertrag.md"}


def test_a_project_of_an_older_version(client, settings):
    pid = project(client)["id"]
    path = settings.data_path("projects")
    [old] = json.loads(path.read_text())
    for key in ("folders", "knowledge"):
        old.pop(key)
    path.write_text(json.dumps([old, {**old, "id": "p-0000000000", "name": "Kaputt", "folders": "x", "knowledge": 7}]))
    broken, plain = client.get("/api/projekte").json()["projekte"]
    assert plain["id"] == pid and plain["folders"] == [] and plain["knowledge"] is False
    assert broken["folders"] == [] and broken["knowledge"] is False
    r = client.patch(f"/api/projekte/{pid}", json={"knowledge": True})
    assert r.json()["knowledge"] is True and r.json()["name"] == "Umbau"
    assert client.patch(f"/api/projekte/{pid}", json={"folders": ["../etc", "o-00000001"]}).json()["folders"] == ["o-00000001"]


# ---- Notes of a project ------------------------------------------------------------------------
def note(client, text, **body):
    r = client.post("/api/notizen", json={"text": text, **body})
    assert r.status_code == 201, r.text
    return r.json()


def test_the_model_gets_the_general_notes_and_those_of_the_project(client, fake_llm):
    house, trip = project(client, "Haus")["id"], project(client, "Reise")["id"]
    note(client, "Ich heiße Kim")
    own = note(client, "Das Haus ist von 1962", projekt_id=house)
    assert own["projekt_id"] == house
    note(client, "Wir fahren mit dem Zug", projekt_id=trip)
    for pid, there in ((house, "1962"), (trip, "Zug"), (None, None)):
        send(client, new_chat(client, projekt_id=pid))
        system = fake_llm.messages[-1][0]["content"]
        assert "Kim" in system
        assert [word for word in ("1962", "Zug") if word in system] == ([there] if there else [])


def test_the_cache_key_stays_without_notes_of_a_project(client):
    context = client.app.state.studio.context
    note(client, "Ich heiße Kim")
    before = context.build(None)[1]
    pid = project(client)["id"]
    note(client, "Nur hier", projekt_id=pid)
    assert context.build(None)[1] == before
    assert context.build({"projekt_id": pid})[1] != context.build({})[1]


def test_a_note_moves_and_is_never_there_twice(client):
    pid = project(client)["id"]
    general = note(client, "Mag kurze Antworten")
    assert note(client, "mag kurze antworten", projekt_id=pid)["id"] == general["id"]
    own = note(client, "Budget 9000 Euro", projekt_id=pid)
    assert client.patch(f"/api/notizen/{own['id']}", json={"text": "Budget 9500 Euro"}).json()["projekt_id"] == pid
    assert client.patch(f"/api/notizen/{own['id']}", json={"text": "Budget 9500 Euro", "projekt_id": None}).json()["projekt_id"] is None
    client.patch(f"/api/notizen/{own['id']}", json={"text": "Budget 9500 Euro", "projekt_id": pid})
    wide = note(client, "Budget 9500 Euro")  # for everything: the one of the project becomes general
    assert wide["id"] == own["id"] and wide["projekt_id"] is None
    assert client.post("/api/notizen", json={"text": "x", "projekt_id": "p-ffffffffff"}).status_code == 422
    assert len(client.get("/api/notizen").json()["notizen"]) == 2


def test_deleting_a_project_keeps_its_notes_or_takes_them_along(client):
    a, b = project(client, "A")["id"], project(client, "B")["id"]
    note(client, "Aus A", projekt_id=a)
    note(client, "Aus B", projekt_id=b)
    client.delete(f"/api/projekte/{a}")
    assert [(n["text"], n["projekt_id"]) for n in client.get("/api/notizen").json()["notizen"]] == [("Aus A", None), ("Aus B", b)]
    client.delete(f"/api/projekte/{b}", params={"notes": "delete"})
    assert [n["text"] for n in client.get("/api/notizen").json()["notizen"]] == ["Aus A"]
    assert client.delete(f"/api/projekte/{project(client, 'C')['id']}", params={"notes": "x"}).status_code == 422


def test_notes_of_an_older_version_and_of_a_project_that_is_gone(client, settings, fake_llm):
    path = settings.data_path("notes")
    path.write_text(json.dumps({"version": 1, "notizen": [
        {"id": "a1", "text": "Alt"}, {"id": "a2", "text": "Verwaist", "projekt_id": "p-ffffffffff"}, {"id": "a3", "text": "Krumm", "projekt_id": 5}]}))
    assert [n["projekt_id"] for n in client.get("/api/notizen").json()["notizen"]] == [None] * 3
    send(client, new_chat(client))
    assert "Verwaist" in fake_llm.messages[-1][0]["content"]


def test_each_project_has_its_own_limit(client, monkeypatch):
    monkeypatch.setattr(chat_context, "NOTES_MAX", 2)
    pid = project(client)["id"]
    for i in range(2):
        note(client, f"Allgemein {i}")
        note(client, f"Projekt {i}", projekt_id=pid)
    assert client.post("/api/notizen", json={"text": "Drei"}).status_code == 409
    r = client.post("/api/notizen", json={"text": "Drei", "projekt_id": pid})
    assert r.status_code == 409 and "Projekt" in r.json()["detail"]
