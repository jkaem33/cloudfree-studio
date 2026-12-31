"""Files of the shared folders and earlier chats chosen with @ for one question."""

import contextlib
import os

import pytest

from conftest import read_sse
from studio_server import chat_html, chat_sources, export, platform_support, sources
from studio_server.chats import has_foreign_text
from test_knowledge_idle import knowledge_home, low_threshold, open_client, wissen_app  # noqa: F401 - fixtures


@pytest.fixture
def shared(wissen_app, knowledge_home):  # noqa: F811
    """A Studio with a shared folder whose files are not indexed yet."""
    app = wissen_app(start_workers=False)
    with open_client(app) as client:
        client.folder = app.state.studio.wissen.add_folder(str(knowledge_home / "Dokumente"))["id"]
        client.studio = app.state.studio
        yield client


def send(client, chat_id, content="Hallo", **body):
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": content, **body}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


def new_chat(client, **body):
    return client.post("/api/chats", json=body).json()["id"]


def find(client, q="", **params):
    r = client.get("/api/sources/search", params={"q": q, **params})
    assert r.status_code == 200, r.text
    return r.json()


def attach(client, path, **body):
    return client.post("/api/sources/files", json={"folder": client.folder, "path": path, **body})


# ---- Files ------------------------------------------------------------------------------------
def test_files_are_found_before_they_are_indexed(shared):
    assert shared.studio.wissen.index.stats()["chunks"] == 0
    everything = find(shared)
    assert {f["path"] for f in everything["files"]} == {"Verträge/mietvertrag.md", "rezepte.txt"}  # no hidden file, link or image
    assert everything["folders"] and everything["available"] and not everything["reading"]
    [hit] = find(shared, "miet vertrage")["files"]  # every word, in the name or the path, without accents
    assert hit == {"folder": shared.folder, "path": "Verträge/mietvertrag.md", "name": "mietvertrag.md",
                   "rel": "Dokumente/Verträge/mietvertrag.md", "size": hit["size"], "cloud": False}
    assert find(shared, "zebra")["files"] == []


def test_the_name_comes_before_the_path_and_the_number_of_others_is_known(shared, knowledge_home):  # noqa: F811
    folder = knowledge_home / "Dokumente" / "Miete"
    folder.mkdir()
    for i in range(sources.FILES_SHOWN + 3):
        (folder / f"beleg {i}.csv").write_text("a;b")
    found = find(shared, "miet")
    assert found["files"][0]["name"] == "mietvertrag.md" and len(found["files"]) == sources.FILES_SHOWN
    assert found["more"]["files"] == 4


def test_a_chosen_file_is_attached_like_an_upload(shared, fake_llm):
    r = attach(shared, "Verträge/mietvertrag.md")
    assert r.status_code == 201, r.text
    doc = r.json()
    assert doc["name"] == "mietvertrag.md" and doc["kind"] == "md" and doc["original"] is True and "Kaltmiete" in doc["preview"]
    cid = new_chat(shared)
    send(shared, cid, "Wie hoch ist sie?", documents=[doc["id"]])
    assert "Die Kaltmiete beträgt 840 Euro" in fake_llm.messages[-1][-1]["content"]
    saved = shared.get(f"/api/chats/{cid}").json()["messages"][0]
    assert saved["documents"][0]["id"] == doc["id"]


def test_the_chat_takes_kinds_the_index_leaves_out(shared, knowledge_home):  # noqa: F811
    (knowledge_home / "Dokumente" / "umsatz.csv").write_text("Monat;Euro\nMai;12\n")
    assert [f["name"] for f in find(shared, "umsatz")["files"]] == ["umsatz.csv"]
    assert attach(shared, "umsatz.csv").json()["kind"] == "txt"


@pytest.mark.parametrize("path", [
    "../draussen.txt", "Verträge/../../draussen.txt", "/etc/passwd", "link.txt", ".geheim.txt", ".versteckt/notiz.md",
    "Verträge", "bild.png", "fehlt.txt", "./rezepte.txt", "Verträge//mietvertrag.md", "a\\b.txt", "rezepte.txt\0", "",
])
def test_nothing_outside_the_rules_of_the_index_is_read(shared, path):
    r = attach(shared, path)
    assert r.status_code in (400, 404, 422), r.text
    assert "Kaltmiete" not in r.text


def test_a_linked_folder_and_a_folder_that_is_not_shared(shared, knowledge_home, tmp_path):  # noqa: F811
    other = tmp_path / "anderswo"
    other.mkdir()
    (other / "brief.txt").write_text("geheim")
    os.symlink(other, knowledge_home / "Dokumente" / "verweis", target_is_directory=True)
    assert attach(shared, "verweis/brief.txt").status_code == 404
    assert find(shared, "brief")["files"] == []
    assert shared.post("/api/sources/files", json={"folder": "o-00000000", "path": "rezepte.txt"}).status_code == 404
    shared.studio.wissen.remove_folder(shared.folder)
    assert attach(shared, "rezepte.txt").status_code == 404
    gone = find(shared)
    assert gone["files"] == [] and gone["folders"] is False


def test_a_file_that_is_only_in_icloud_is_not_downloaded(shared, monkeypatch):
    lstat = sources.Path.lstat

    class Cloud:
        def __init__(self, st):
            self.st = st

        def __getattr__(self, name):
            return platform_support.SF_DATALESS if name == "st_flags" else getattr(self.st, name)

    monkeypatch.setattr(sources.Path, "lstat", lambda self: Cloud(lstat(self)) if self.name == "rezepte.txt" else lstat(self))
    assert [f["cloud"] for f in find(shared, "rezepte")["files"]] == [True]
    r = attach(shared, "rezepte.txt")
    assert r.status_code == 409 and "iCloud" in r.json()["detail"]


def test_a_huge_file_is_refused_before_it_is_read(shared, monkeypatch):
    monkeypatch.setattr(sources.documents, "MAX_UPLOAD_BYTES", 10)
    assert attach(shared, "rezepte.txt").status_code == 413


def test_a_scan_is_offered_like_with_an_upload_and_read_on_request(shared, knowledge_home, monkeypatch):  # noqa: F811
    from pypdf import PdfWriter

    writer = PdfWriter()
    writer.add_blank_page(200, 200)
    with open(knowledge_home / "Dokumente" / "scan.pdf", "wb") as f:
        writer.write(f)
    r = attach(shared, "scan.pdf")
    assert r.status_code == 422 and r.json()["code"] == "scan"

    async def recognised(request, studio, data, action, progress=None):
        assert data.startswith(b"%PDF") and action == "ocr"
        progress(1)
        return {"text": "Seite 1\n\nEingescannter Brief"}

    monkeypatch.setattr(sources.workflows, "watched", recognised)
    monkeypatch.setattr(sources.workflows, "_room", lambda *_: contextlib.nullcontext())  # it looks for the installed model
    r = attach(shared, "scan.pdf", scan=True, id="abc")
    assert r.status_code == 201, r.text
    assert "Eingescannter Brief" in r.json()["preview"]


def test_enterprise_has_no_files(shared, monkeypatch):
    monkeypatch.setattr(sources.enterprise, "managed", lambda: True)
    assert find(shared)["available"] is False


# ---- Earlier chats ----------------------------------------------------------------------------
def test_chats_are_found_by_title(client):
    a = new_chat(client, title="Heizung im Altbau")
    send(client, a, "Welche?")
    b = new_chat(client, title="Urlaub")
    send(client, b, "Wohin?")
    new_chat(client, title="Leere Heizung")
    temporary = new_chat(client, temporary=True, title="Heizung geheim")
    send(client, temporary, "Pst")
    assert [c["id"] for c in find(client)["chats"]] == [b, a]
    assert [c["title"] for c in find(client, "heiz")["chats"]] == ["Heizung im Altbau"]
    assert find(client, "heiz", chat_id=a)["chats"] == []


def test_a_chosen_chat_goes_along_as_a_source(client, fake_llm):
    old = new_chat(client, title="Heizung")
    fake_llm.script = ["Wir nehmen die Wärmepumpe."]
    send(client, old, "Welche Heizung nehmen wir?")
    cid = new_chat(client)
    fake_llm.script = ["Gern."]
    send(client, cid, "Fass das zusammen", chat_sources=[old, old])
    sent = fake_llm.messages[-1][-1]["content"]
    assert "Heizung" in sent and "Assistent: Wir nehmen die Wärmepumpe." in sent and sent.endswith("Fass das zusammen")
    view = client.get(f"/api/chats/{cid}").json()
    [source] = view["messages"][0]["chat_sources"]
    assert source["id"] == old and source["title"] == "Heizung" and source["truncated"] is False
    assert "text" not in source  # the page only needs to know which
    stored = client.app.state.studio.chats.get(cid)
    assert has_foreign_text(stored) and stored["foreign"] == "text"
    # the source is deleted: the answer can still be written again from it
    client.delete(f"/api/chats/{old}")
    with client.stream("POST", f"/api/chats/{cid}/regenerate", json={}) as r:
        assert read_sse(r)[-1][0] == "done"
    assert "Wärmepumpe" in fake_llm.messages[-1][-1]["content"]


def test_exports_name_the_chosen_chats_but_not_their_text(client, fake_llm):
    old = new_chat(client, title="Heizung")
    fake_llm.script = ["Wir nehmen die Wärmepumpe."]
    send(client, old, "Welche Heizung nehmen wir?")
    cid = new_chat(client)
    fake_llm.script = ["Gern."]
    send(client, cid, "Fass das zusammen", chat_sources=[old])
    stored = client.app.state.studio.chats.get(cid)
    text = export.chat_markdown(stored, "de")
    assert "_Frühere Chats als Quellen: Heizung_" in text and "Wärmepumpe" not in text
    assert "Earlier chats as sources: Heizung" in chat_html.chat_html(stored, lang="en")


def test_chats_that_cannot_be_a_source(client):
    cid = new_chat(client)
    secret = new_chat(client, temporary=True)
    send(client, secret, "Pst")
    gone = new_chat(client)
    send(client, gone, "Weg")
    client.delete(f"/api/chats/{gone}")
    for bad in (secret, gone, "0" * 32, "../settings"):
        r = client.post(f"/api/chats/{cid}/messages", json={"content": "x", "chat_sources": [bad]})
        assert r.status_code == 404, r.text
    assert client.get(f"/api/chats/{cid}").json()["messages"] == []
    many = [new_chat(client) for _ in range(chat_sources.MAX_CHAT_SOURCES + 1)]
    assert client.post(f"/api/chats/{cid}/messages", json={"content": "x", "chat_sources": many}).status_code == 422


def test_a_full_chat_says_so(client, monkeypatch):
    old = new_chat(client)
    send(client, old, "Hallo")
    cid = new_chat(client)
    monkeypatch.setattr(type(client.app.state.studio.assistant), "room", lambda self, chat, level: 300)
    r = client.post(f"/api/chats/{cid}/messages", json={"content": "x", "chat_sources": [old]})
    assert r.status_code == 409 and "Platz" in r.json()["detail"]


def long_chat(turns=60):
    filler = "Das ist ein ganz gewöhnlicher Satz über das Wetter. " * 12
    messages = []
    for i in range(turns):
        messages += [{"role": "user", "content": f"Frage {i}: {filler}"}, {"role": "assistant", "content": f"Antwort {i}: {filler}"}]
    messages[21]["content"] = "Die Dachdämmung kostet 7400 Euro. " + filler
    return {"id": "a" * 32, "messages": messages}


def test_a_long_chat_keeps_its_end_and_what_fits_the_question():
    text, truncated = chat_sources.quote_chat(long_chat(), "Was kostet die Dachdämmung?", 9000)
    assert truncated and len(text) <= 9000
    assert "Antwort 59" in text and "Dachdämmung kostet 7400 Euro" in text and "Frage 0:" in text
    assert "Antwort 30" not in text and text.count(chat_sources.GAP) == 2
    assert text.index("Frage 0:") < text.index("Dachdämmung") < text.index("Antwort 59")


def test_a_short_chat_is_quoted_whole_with_its_attachments():
    chat = {"id": "a" * 32, "summary": "Es ging um das Haus.", "messages": [
        {"role": "user", "content": "Lies das", "documents": [{"name": "angebot.pdf"}]},
        {"role": "assistant", "content": "Gern."}, {"role": "assistant", "content": "Halb", "partial": True}]}
    text, truncated = chat_sources.quote_chat(chat, "Was?", 9000)
    assert not truncated and "Es ging um das Haus." in text and "angebot.pdf" in text and "Halb" not in text


def test_one_endless_message_does_not_break_the_limit():
    chat = {"id": "a" * 32, "messages": [{"role": "user", "content": "wort " * 40_000}]}
    text, truncated = chat_sources.quote_chat(chat, "Was?", 5000)
    assert truncated and 0 < len(text) <= 5000
