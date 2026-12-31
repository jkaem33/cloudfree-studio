"""The uploaded file itself: kept beside its text, read back unchanged, and gone with the last chat that shows it."""

from __future__ import annotations

import os
import sys
import time
import types
from urllib.parse import quote

import pytest

from conftest import mode_is
from studio_server import app as app_module, backup, documents
from studio_server.chats import ChatStore, shown_files
from studio_server.config import load_settings
from studio_server.documents import DocumentStore, extract
from studio_server.storage import read_json, write_json
from test_chat_search_documents import make_pdf, send
from test_knowledge import open_client
from test_office import BOOK, LETTER
from test_office_other import ODT, SAMPLES

LATER = 9e12
NAME = 'Müller "Akte" 50%.txt'


def upload(client, name="a.txt", data=b"Hallo"):
    r = client.post("/api/dokumente", params={"name": name}, content=data)
    assert r.status_code == 201, r.text
    return r.json()["id"]


def new_chat(client, *docs, temporary=False):
    cid = client.post("/api/chats", json={"temporary": temporary}).json()["id"]
    if docs:
        send(client, cid, "Was steht da?", documents=list(docs))
    return cid


def originals(settings):
    return {p.stem for p in settings.data_path("documents").glob("*.original")}


def staged(settings):
    return {p.stem for p in settings.data_path("documents").glob("*.json")}


# ---- Keeping and reading ---------------------------------------------------------------------------
@pytest.mark.parametrize(("name", "data", "media"), [
    ("Vertrag.pdf", make_pdf(["Seite eins", "Seite zwei"]), "application/pdf"),
    ("Brief.docx", LETTER, "application/vnd.openxmlformats-officedocument.wordprocessingml.document"),
    ("Liste.xlsx", BOOK, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    (NAME, "Größe\r\n".encode("cp1252"), "application/octet-stream"),
])
def test_the_file_comes_back_unchanged_before_and_after_sending(client, settings, name, data, media):
    doc = upload(client, name, data)
    path = settings.data_path("documents") / f"{doc}.original"
    assert path.read_bytes() == data and mode_is(path, 0o600)

    def check(base):
        view = client.get(base).json()
        assert view["original"] is True and view["pages"][0]["text"] and "sha256" not in view
        r = client.get(f"{base}/original")
        assert r.content == data and r.headers["content-type"] == media and r.headers["cache-control"] == "no-store"
        disposition = r.headers["content-disposition"]
        assert disposition.startswith("attachment; ") and disposition.endswith("filename*=UTF-8''" + quote(name, safe=""))
        assert disposition.count('"') == 2

    check(f"/api/dokumente/{doc}")
    cid = new_chat(client, doc)
    check(f"/api/chats/{cid}/dokumente/{doc}")
    assert client.get(f"/api/chats/{cid}").json()["messages"][0]["documents"][0]["original"] is True
    assert client.get(f"/api/dokumente/{doc}").status_code == client.get(f"/api/dokumente/{doc}/original").status_code == 404
    assert staged(settings) == set() and originals(settings) == {doc}


def test_a_document_from_before_has_no_original(client, settings):
    doc = upload(client)
    (settings.data_path("documents") / f"{doc}.original").unlink()
    assert client.get(f"/api/dokumente/{doc}").json()["original"] is False
    cid = new_chat(client, doc)
    assert client.get(f"/api/chats/{cid}").json()["messages"][0]["documents"][0]["original"] is False
    r = client.get(f"/api/chats/{cid}/dokumente/{doc}/original")
    assert r.status_code == 404 and "Originaldatei" in r.json()["detail"]
    for path in ("ffffffffffffffff", "..%2Fx"):
        assert client.get(f"/api/dokumente/{path}/original").status_code == 404
        assert client.get(f"/api/chats/{cid}/dokumente/{path}/original").status_code == 404


def test_nothing_is_kept_of_a_file_that_cannot_be_read_or_stored(client, settings, monkeypatch, tmp_path):
    assert client.post("/api/dokumente", params={"name": "a.docx"}, content=b"nichts").status_code == 422
    assert not originals(settings) and not staged(settings)
    store = DocumentStore(tmp_path / "d")

    def full(_fd):
        if any((tmp_path / "d").glob("*.original")):
            raise OSError(28, "No space left on device")

    monkeypatch.setattr(documents.os, "fsync", full)
    with pytest.raises(OSError):
        store.save(extract("a.txt", b"Hallo"), b"Hallo")
    assert list((tmp_path / "d").iterdir()) == []


# ---- Not sent ----------------------------------------------------------------------------------------
def test_taken_off_or_forgotten_documents_go_with_their_file(client, settings):
    studio = client.app.state.studio
    off, old = upload(client), upload(client)
    assert client.delete(f"/api/dokumente/{off}").status_code == 204
    assert originals(settings) == staged(settings) == {old}
    stamp = time.time() - documents.STAGING_MAX_AGE - 10
    os.utime(settings.data_path("documents") / f"{old}.json", (stamp, stamp))
    assert studio.prune_documents() == 1
    assert not originals(settings) and not staged(settings)


def test_a_send_that_fails_leaves_everything_in_place(client, settings, monkeypatch):
    studio = client.app.state.studio
    doc = upload(client)
    cid = new_chat(client)

    def refuse(*_args, **_kwargs):
        raise documents.DocumentError(409, "voll")

    with monkeypatch.context() as m:
        m.setattr(studio.assistant, "start_chat", refuse)
        r = client.post(f"/api/chats/{cid}/messages", json={"content": "x", "documents": [doc]})
    assert r.status_code == 409 and originals(settings) == staged(settings) == {doc}
    studio.prune_originals(now=LATER)
    send(client, cid, "x", documents=[doc])
    assert originals(settings) == {doc} and not staged(settings)


def test_a_document_that_was_sent_but_is_still_staged_keeps_its_file(client, settings):
    """Studio stopped between saving the message and freeing the upload slot."""
    doc = upload(client)
    path = settings.data_path("documents") / f"{doc}.json"
    text = path.read_bytes()
    new_chat(client, doc)
    path.write_bytes(text)
    assert client.delete(f"/api/dokumente/{doc}").status_code == 204
    path.write_bytes(text)
    assert client.app.state.studio.prune_documents(now=LATER) == 1
    assert originals(settings) == {doc} and not staged(settings)


# ---- Deleting ------------------------------------------------------------------------------------------
def test_the_file_goes_with_the_last_chat_that_shows_it(client, settings):
    studio = client.app.state.studio
    shared, single = upload(client), upload(client)
    a, b = new_chat(client, shared), new_chat(client, single)
    first = client.get(f"/api/chats/{a}").json()["messages"][0]["id"]
    branch = client.post(f"/api/chats/{a}/branch/{first}").json()["id"]
    for cid in (a, b):
        client.delete(f"/api/chats/{cid}")
    studio.prune_originals(now=LATER)  # the trash counts
    assert originals(settings) == {shared, single}
    assert client.delete(f"/api/chats/papierkorb/{a}").status_code == 204
    assert originals(settings) == {shared, single}
    client.delete("/api/chats/papierkorb")
    assert originals(settings) == {shared}
    client.delete(f"/api/chats/{branch}")
    client.delete(f"/api/chats/papierkorb/{branch}")
    assert originals(settings) == set()


def test_edit_and_regenerate_keep_the_file(client, settings, tmp_path):
    studio = client.app.state.studio
    doc = upload(client)
    cid = new_chat(client, doc)
    question = client.get(f"/api/chats/{cid}").json()["messages"][0]["id"]
    for path, body in ((f"messages/{question}/edit", {"content": "Neu?"}), ("regenerate", {})):
        r = client.post(f"/api/chats/{cid}/{path}", json=body)
        assert r.status_code == 200, r.text
    studio.prune_originals(now=LATER)
    assert originals(settings) == {doc}
    # while a new answer is written, the messages it replaces wait in `replaced`
    store = ChatStore(tmp_path / "c", tmp_path / "c" / "t")
    chat = store.create("x")
    write_json(tmp_path / "c" / f"{chat['id']}.json", {**chat, "replaced": {"messages": [{"role": "user", "documents": [{"id": doc}]}]}})
    assert shown_files(tmp_path / "c") == {doc}


def test_temporary_chats_take_their_files_along(make_app, settings):
    app = make_app()
    with open_client(app) as client:
        deleted, kept, open_, saved = (upload(client) for _ in range(4))
        client.delete(f"/api/chats/{new_chat(client, deleted, temporary=True)}")
        client.post(f"/api/chats/{new_chat(client, kept, temporary=True)}/behalten")
        new_chat(client, open_, temporary=True)
        new_chat(client, saved)
        app.state.studio.prune_originals(now=LATER)
        assert originals(settings) == {kept, open_, saved}
    assert originals(settings) == {kept, saved}  # Studio quit


def test_after_a_crash_the_files_of_temporary_chats_go_at_the_start(make_app, settings):
    app = make_app()
    client = open_client(app)  # never closed: nothing is tidied up
    lost, saved, waiting = (upload(client) for _ in range(3))
    new_chat(client, lost, temporary=True)
    new_chat(client, saved)
    app.state.studio.chats.temp.clear()
    app.state.studio.prune_originals()  # hourly: only what is older
    assert originals(settings) == {lost, saved, waiting}
    make_app()
    assert originals(settings) == {saved, waiting}


@pytest.mark.skipif(sys.platform == "win32" or getattr(os, "geteuid", lambda: 1)() == 0, reason="needs folder permissions")
@pytest.mark.parametrize("what", ["chats", "chats_trash", "file"])
def test_unreadable_chats_never_count_as_not_shown(client, settings, what):
    studio = client.app.state.studio
    doc, other = upload(client), upload(client)
    cid, gone = new_chat(client, doc), new_chat(client, other, temporary=True)
    path = settings.chats_dir / f"{cid}.json" if what == "file" else settings.data_path(what)
    mode = path.stat().st_mode & 0o777
    path.chmod(0)
    try:
        assert studio.prune_originals(now=LATER, min_age=0) == 0
        assert client.delete(f"/api/chats/{gone}").status_code == 204
        assert originals(settings) == {doc, other}
    finally:
        path.chmod(mode)
    assert studio.prune_originals(now=LATER) == 1 and originals(settings) == {doc}


def test_a_damaged_chat_still_holds_its_file(client, settings):
    doc = upload(client)
    path = settings.chats_dir / f"{new_chat(client, doc)}.json"
    path.write_bytes(path.read_bytes()[:-20])
    client.app.state.studio.prune_originals(now=LATER)
    assert originals(settings) == {doc}


@pytest.mark.parametrize("damage", ["cut", "foreign"])
@pytest.mark.parametrize("all_of_them", [False, True])
def test_a_damaged_chat_deleted_for_good_takes_its_files_along(client, settings, damage, all_of_them):
    images = client.app.state.studio.chat_images
    doc, other = upload(client), upload(client)
    kept = new_chat(client, other)
    question = client.get(f"/api/chats/{kept}").json()["messages"][0]["id"]
    cid = client.post(f"/api/chats/{kept}/branch/{question}").json()["id"]
    send(client, cid, "Und das?", documents=[doc])
    image = "cb-" + "1" * 16
    write_json(images.root / f"{image}.json", {"id": image, "sent": True})
    client.delete(f"/api/chats/{cid}")
    path = settings.chats_trash_dir / f"{cid}.json"
    text = path.read_text(encoding="utf-8").replace('"messages": [', f'"messages": [{{"images": [{{"id": "{image}"}}]}}, ', 1)
    assert image in text
    path.write_text(text[:-20] if damage == "cut" else text, encoding="utf-8")  # or a message without a role
    assert [row["readable"] for row in client.get("/api/chats/papierkorb").json()["chats"]] == [False]
    assert client.delete("/api/chats/papierkorb" + ("" if all_of_them else f"/{cid}")).status_code < 300
    assert originals(settings) == {other} and not (images.root / f"{image}.json").exists()
    assert client.get(f"/api/chats/{kept}").status_code == 200


def test_a_word_file_too_big_to_show_is_attached_as_text(client, settings, monkeypatch):
    async def extracted(name, data, *_args, **_kwargs):
        return {**extract(name, data), "text_only": True}

    monkeypatch.setattr(app_module, "extract_isolated", extracted)
    r = client.post("/api/dokumente", params={"name": "Brief.docx"}, content=LETTER)
    doc = r.json()
    assert r.status_code == 201 and doc["original"] is False and doc["text_only"] is True
    assert staged(settings) == {doc["id"]} and not originals(settings)
    cid = new_chat(client, doc["id"])
    assert "Müller" in client.get(f"/api/chats/{cid}/dokumente/{doc['id']}").json()["pages"][0]["text"]
    assert client.get(f"/api/chats/{cid}/dokumente/{doc['id']}/original").status_code == 404


# ---- Backup ------------------------------------------------------------------------------------------
def original(settings, number, *folders, is_staged=False):
    doc = f"{number:016x}"
    root = settings.data_path("documents")
    root.mkdir(parents=True, exist_ok=True)
    (root / f"{doc}.original").write_bytes(doc.encode())
    if is_staged:
        write_json(root / f"{doc}.json", {"id": doc, "pages": []})
    for folder in folders:
        write_json(folder / f"{number:032x}.json", {"id": f"{number:032x}", "messages": [{"role": "user", "documents": [{"id": doc}]}]})
    return doc


@pytest.mark.parametrize("empty", [False, True])
def test_backup_and_restore(settings, tmp_path, empty):
    settings.ensure_dirs()
    chats, trash = settings.chats_dir, settings.chats_trash_dir
    write_json(settings.data_path("notes"), {"content": "x"})
    saved, waiting = (set(), set()) if empty else ({original(settings, 1, chats)}, {original(settings, 2, is_staged=True)})
    deleted, both = original(settings, 3, trash), original(settings, 4, *([] if empty else [chats]), trash)
    original(settings, 5)  # a temporary chat shows it
    backup.create(settings, tmp_path / "copy")
    copy, _ = backup.verify(tmp_path / "copy")
    assert originals(copy) == (set() if empty else saved | waiting | {both})

    new = original(settings, 6, chats)
    backup.stage_restore(settings, tmp_path / "copy")
    backup.apply_pending(settings)
    assert read_json(settings.data_path("restored"))["ok"] is True
    assert originals(settings) == saved | waiting | {deleted, both}
    kept, = backup.kept_folders(settings)
    assert originals(load_settings(home=kept, layout=settings.layout)) == saved | waiting | {deleted, both, new}


def test_a_restore_cut_off_halfway_loses_no_file(settings, tmp_path, monkeypatch):
    settings.ensure_dirs()
    first = original(settings, 1, settings.chats_dir)
    backup.create(settings, tmp_path / "copy")
    (settings.chats_dir / f"{1:032x}.json").unlink()
    new = original(settings, 2, settings.chats_dir)
    backup.stage_restore(settings, tmp_path / "copy")
    rename = backup.Path.rename

    def crash(self, target):
        if self == settings.data_path("documents"):
            raise KeyboardInterrupt
        return rename(self, target)

    monkeypatch.setattr(backup.Path, "rename", crash)
    with pytest.raises(KeyboardInterrupt):
        backup.apply_pending(settings)
    monkeypatch.setattr(backup.Path, "rename", rename)
    backup.apply_pending(settings)
    kept, = backup.kept_folders(settings)
    assert originals(settings) == {first} and new in originals(load_settings(home=kept, layout=settings.layout))


# ---- Sheets, and one answer as an Office file ----------------------------------------------------------
@pytest.fixture
def seen(monkeypatch):
    """Stand-in for office_view: remembers the files it is asked to show."""
    files = []

    async def sheets_isolated(data, timeout=60.0):
        files.append(data)
        return {"sheets": [], "styles": [], "truncated": False, "omitted": []}

    monkeypatch.setitem(sys.modules, "studio_server.office_view", types.SimpleNamespace(sheets_isolated=sheets_isolated))
    return files


def test_sheets_only_for_excel(client, settings, seen):
    book, text = upload(client, "Liste.xlsx", BOOK), upload(client)
    assert client.get(f"/api/dokumente/{book}/tabellen").json()["sheets"] == []
    r = client.get(f"/api/dokumente/{text}/tabellen")
    assert r.status_code == 409 and ".xlsx" in r.json()["detail"]
    cid = new_chat(client, book, text)
    assert client.get(f"/api/chats/{cid}/dokumente/{book}/tabellen").status_code == 200
    assert client.get(f"/api/chats/{cid}/dokumente/{text}/tabellen").status_code == 409
    assert seen == [BOOK, BOOK]
    (settings.data_path("documents") / f"{book}.original").unlink()
    assert client.get(f"/api/chats/{cid}/dokumente/{book}/tabellen").status_code == 404


def test_the_whole_text_of_a_file_that_is_shown_as_text(client):
    for name, data in (("Brief.odt", ODT), ("Brief.doc", SAMPLES["doc"]), ("Brief.rtf", SAMPLES["rtf"])):
        doc = upload(client, name, data)
        assert "Mietvertrag" in client.get(f"/api/dokumente/{doc}/text").json()["pages"][0]["text"]
        cid = new_chat(client, doc)
        shown = client.get(f"/api/chats/{cid}/dokumente/{doc}/text").json()
        assert "Mietvertrag" in shown["pages"][0]["text"] and shown["truncated"] is False
        assert client.get(f"/api/chats/{cid}/dokumente/{'0' * 32}/text").status_code == 404


def test_one_answer_as_an_office_file(client, fake_llm, seen):
    fake_llm.script = ["## Plan & **Kosten**\n\nGern.\n\n```\n# kein Titel\n```\n\n| A | B |\n|---|---|\n| Miete | 840 |"]
    cid = new_chat(client)
    send(client, cid, "Mach eine Tabelle")
    fake_llm.script = ["Ohne Titel."]
    send(client, cid, "Und noch etwas")
    question, answer, _, plain = (m["id"] for m in client.get(f"/api/chats/{cid}").json()["messages"])
    for fmt in ("docx", "xlsx"):
        r = client.get(f"/api/chats/{cid}/messages/{answer}/office/{fmt}", params={"lang": "de"})
        assert r.status_code == 200 and quote("Plan & Kosten ", safe="") in r.headers["content-disposition"]
        text = extract(f"a.{fmt}", r.content)["pages"][0]["text"]
        assert "Miete" in text and not any(other in text for other in ("Mach eine Tabelle", "Ohne Titel", "Antwort", "Exportiert", "Erstellt"))
        assert client.get(f"/api/chats/{cid}/messages/{question}/office/{fmt}").status_code == 404
    title = client.get(f"/api/chats/{cid}").json()["title"]
    r = client.get(f"/api/chats/{cid}/messages/{plain}/office/docx")
    assert quote(title, safe="") in r.headers["content-disposition"]
    assert client.get(f"/api/chats/{cid}/messages/{answer}/office/pdf").status_code == 422

    assert client.get(f"/api/chats/{cid}/office/xlsx/tabellen").status_code == 200
    assert client.get(f"/api/chats/{cid}/messages/{answer}/office/xlsx/tabellen", params={"lang": "en"}).status_code == 200
    assert client.get(f"/api/chats/{cid}/messages/{question}/office/xlsx/tabellen").status_code == 404
    whole, one = (extract("a.xlsx", data)["pages"][0]["text"] for data in seen)
    assert "Ohne Titel" in whole and "Miete" in one and "Ohne Titel" not in one
