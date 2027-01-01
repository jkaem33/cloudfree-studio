"""Bilingual messages of the chat, knowledge, documents, helper and idle modules.

The legacy tests run in German (conftest). These tests check the English texts and that
German still works, for the modules that moved their messages into the i18n catalog:
assistant, chats, chat_search, chat_tool, documents, knowledge, knowledge_api, helper,
dictation, describe, templates, chat_images and idle.
"""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from studio_server import i18n
from studio_server.chats import ChatStore, default_title, display_title
from studio_server.chat_tool import clean_call, no_such_tool, tool_result, tool_spec
from studio_server.dictation import DiktatError, read_wav
from studio_server.documents import DocumentError, extract, extract_isolated, render_for_prompt
from studio_server.helper import HelperError, SubprocessHelper
from studio_server.idle import IdleGate
from studio_server.templates import VorlageError, VorlagenStore
from studio_server.knowledge import Folders, WissenError, reason_text, render_passages, where
from studio_server.knowledge_api import critique_question

from conftest import helper_pipes


@pytest.fixture
def english():
    """Texts outside a request in English (a fresh install), instead of the German test default."""
    i18n.set_fallback(lambda: "en")
    yield
    i18n.set_fallback(lambda: "de")


def test_every_module_key_has_both_languages_and_matching_placeholders():
    import studio_server.app  # noqa: F401 - imports every module and registers its catalog

    prefixes = (
        "assistant.", "chats.", "tool.", "docs.", "wissen.", "wissen_api.", "embedding.", "helper.",
        "dictation.", "describe.", "vorlagen.", "chatimages.", "idle.",
    )
    keys = [k for k in i18n.keys() if k.startswith(prefixes)]
    assert len(keys) > 100
    pattern = i18n._PLACEHOLDER
    for key in keys:
        en, de = i18n.msg(key, "en"), i18n.msg(key, "de")
        assert en and de, key
        assert set(pattern.findall(en)) == set(pattern.findall(de)), key


# ---- Idle reasons -----------------------------------------------------------------------------
def _gate(**betrieb) -> IdleGate:
    return IdleGate(
        workbench=SimpleNamespace(holder=None, waiting=False),
        jobs=SimpleNamespace(queue_status=lambda: {}),
        llm=SimpleNamespace(busy=False),
        betrieb=SimpleNamespace(engine_check_pid=lambda: None, **betrieb),
    )


def test_idle_reasons_follow_the_language(english):
    gate = _gate(on_battery=True)
    assert gate.reason() == "The computer runs on battery"
    with i18n.use_lang("de"):
        assert gate.reason() == "Der Computer läuft auf Akku"
    calm = _gate(on_battery=False)
    assert calm.reason() == "Short pause after the last work"


# ---- Chats ------------------------------------------------------------------------------------
def test_default_title_is_shown_in_the_ui_language(english, tmp_path):
    store = ChatStore(tmp_path / "chats", tmp_path / "trash", tmp_path / "broken")
    store.dir.mkdir(parents=True)
    chat = store.create()
    assert chat["title"] == "New chat" == default_title()
    # a chat created in German keeps its file, but reads as "New chat" in English
    old = {"id": "b" * 16, "title": "Neuer Chat", "auto_title": True, "messages": [], "updated_at": "2026-12-17"}
    (store.dir / f"{old['id']}.json").write_text(json.dumps(old), encoding="utf-8")
    assert store.get(old["id"])["title"] == "New chat"
    assert {c["title"] for c in store.list()} == {"New chat"}
    with i18n.use_lang("de"):
        assert store.get(old["id"])["title"] == "Neuer Chat"
    assert json.loads((store.dir / f"{old['id']}.json").read_text())["title"] == "Neuer Chat"
    # own titles never change
    assert display_title("Steuer 2026") == "Steuer 2026"
    renamed = store.rename(old["id"], "Neuer Chat")
    assert renamed is not None and store.get(old["id"])["title"] == "Neuer Chat"


def test_broken_chat_paths_follow_the_layout(tmp_path):
    store = ChatStore(tmp_path / "data" / "chats", tmp_path / "data" / "chats" / "trash", tmp_path / "data" / "broken")
    store.dir.mkdir(parents=True)
    (store.dir / f"{'c' * 16}.json").write_text("kaputt", encoding="utf-8")
    assert store.get("c" * 16) is None
    [item] = store.broken_view()
    assert item["file"] == f"data/chats/{'c' * 16}.json" and item["copy"].startswith("data/broken/chats/")


# ---- Documents ---------------------------------------------------------------------------------
def test_document_errors_in_both_languages(english):
    with pytest.raises(DocumentError) as err:
        extract("setup.exe", b"MZ")
    assert err.value.status == 415 and err.value.key == "docs.unsupported"
    assert err.value.detail == (
        "Cloudfree Studio can attach PDF, Word (.docx, .doc), Excel (.xlsx), PowerPoint (.pptx), LibreOffice (.odt, .ods, .odp), "
        "RTF, text, tables (CSV) and code. Another file often works as a PDF: open it in its program and save it as a PDF."
    )
    with i18n.use_lang("de"), pytest.raises(DocumentError, match="Eine andere Datei geht oft als PDF"):
        extract("setup.exe", b"MZ")
    with pytest.raises(DocumentError, match="The file is empty"):
        extract("a.txt", b"")


def test_pdf_child_process_answers_in_the_callers_language(english):
    async def read(lang: str) -> DocumentError:
        with i18n.use_lang(lang):
            try:
                await extract_isolated("kaputt.pdf", b"%PDF-1.4 kaputt", timeout=30)
            except DocumentError as exc:
                return exc
        raise AssertionError("no error")

    en = asyncio.run(read("en"))
    de = asyncio.run(read("de"))
    assert en.status == 422 and de.status == 422
    assert en.detail in ("The PDF could not be read. Is it damaged?", i18n.msg("docs.scan", "en"))
    assert de.detail in ("Das PDF ließ sich nicht lesen. Ist es beschädigt?", i18n.msg("docs.scan", "de"))
    assert en.key == de.key and en.key in ("docs.broken_pdf", "docs.scan")


def test_documents_for_qwen_follow_the_language(english):
    doc = {"name": "Mietvertrag.pdf", "kind": "pdf", "pages_total": 4, "truncated": True,
           "pages": [{"n": 1, "text": "Kaltmiete"}, {"n": 2, "text": ""}]}
    text = render_for_prompt(doc)
    assert text.startswith("[Document: Mietvertrag.pdf · 4 pages]")
    assert "(p. 3)" in text and "=== Page 2 ===\n(no text on this page)" in text
    assert "only pages 1–2 of 4" in text and text.endswith("[End of document: Mietvertrag.pdf]")
    with i18n.use_lang("de"):
        de = render_for_prompt(doc)
    assert "=== Seite 1 ===" in de and "(S. 3)" in de and de.endswith("[Ende des Dokuments: Mietvertrag.pdf]")


# ---- Knowledge ---------------------------------------------------------------------------------
def test_knowledge_texts_and_stored_reasons(english, tmp_path):
    home = tmp_path / "home"
    (home / "Documents").mkdir(parents=True)
    folders = Folders(tmp_path / "ordner.json", home, [])
    with pytest.raises(WissenError, match="Choose a folder"):
        folders.check("")
    with pytest.raises(WissenError, match="whole home folder"):
        folders.check(str(home))
    # Finder shows the names on disk in English, the German names in German
    assert folders.display(home / "Documents") == "~/Documents"
    assert folders.label(home) == "Home folder"
    assert [s["name"] for s in folders.shortcuts()] == ["Documents"]
    with i18n.use_lang("de"):
        assert folders.display(home / "Documents") == "~/Dokumente"
        assert [s["name"] for s in folders.shortcuts()] == ["Dokumente"]
    # reasons stored in German (older index) are shown in English, unknown text stays
    assert reason_text("nur in iCloud, nicht geladen") == "only in the cloud, not downloaded"  # as it was called before
    assert reason_text("zu groß (über 25 MB)") == "too large (over 25 MB)"
    assert reason_text("zu groß (über 5 MB)") == "too large (over 5 MB)"
    assert reason_text("Das PDF ließ sich nicht lesen. Ist es beschädigt?") == "The PDF could not be read. Is it damaged?"
    assert reason_text("something else") == "something else"
    with i18n.use_lang("de"):
        assert reason_text("not readable") == "nicht lesbar"


def test_passages_for_qwen_follow_the_language(english):
    block = render_passages([
        {"n": 1, "rel": "Documents/lease.pdf", "seite": 3, "text": "Rent 840 euros"},
        {"n": 2, "rel": "Documents/notes.md", "zeile": 12, "text": "Deposit"},
    ])
    assert "[W1] Documents/lease.pdf, p. 3\nRent 840 euros" in block
    assert "[W2] Documents/notes.md, from line 12" in block and "Do not invent sources." in block
    assert where({"seite": 3}) == "p. 3"
    with i18n.use_lang("de"):
        assert where({"zeile": 2}) == "ab Zeile 2"


def test_image_critique_question_follows_the_language(english):
    meta = {"sheet": "A-12", "prompt": "a red bicycle", "anweisung": "make it blue"}
    question = critique_question(meta)
    assert question.startswith("Check whether the image A-12 matches its description: “a red bicycle”")
    assert "instruction “make it blue”" in question and "better English description" in question
    with i18n.use_lang("de"):
        assert critique_question(meta).startswith("Prüf, ob das Bild A-12 zu seiner Beschreibung passt: „a red bicycle“")


# ---- Images in the chat (tool) -----------------------------------------------------------------
def test_image_tool_texts_follow_the_language(english):
    spec = tool_spec(["Mia"])
    desc = spec["function"]["description"]
    assert desc.startswith("Creates an image in Cloudfree Studio") and "@Mia" in desc
    assert spec["function"]["name"] == "bild_erzeugen"  # stored identifier, never translated
    asked, told = no_such_tool(["web_search"], ["bild_erzeugen", "suggest_note"])
    assert asked["tool_calls"][0]["function"] == {"name": "web_search", "arguments": {}}
    assert told["content"].startswith("There is no tool “web_search”. Tools here: bild_erzeugen, suggest_note.")
    assert clean_call({"name": "bild_erzeugen", "arguments": {"prompt": " "}}) == (None, "The prompt was empty.")
    done = {"sheet": "C-3", "state": "fertig", "width": 1024, "height": 768}
    assert tool_result(done).startswith("Image C-3 is done (1024×768)")
    with i18n.use_lang("de"):
        assert tool_result(done).startswith("Bild C-3 ist fertig (1024×768)")


# ---- Helper processes, dictation, templates ------------------------------------------------------
@helper_pipes
def test_helper_errors_follow_the_language(english, tmp_path):
    with pytest.raises(HelperError, match="Helper model missing: nope"):
        SubprocessHelper(tmp_path / "nope").load()
    # the worker reports a missing folder with a code; the text comes from the catalog
    worker = SubprocessHelper(tmp_path, argv=[sys.executable, "-m", "studio_server.helper_worker", str(tmp_path / "gone")])
    worker.model_dir = tmp_path
    with pytest.raises(HelperError, match="Helper model missing: gone"):
        worker.load()
    assert worker.MSG_TIMEOUT == "The helper model did not answer in time."


def test_dictation_and_template_errors_follow_the_language(english, tmp_path):
    with pytest.raises(DiktatError, match="The recording is empty"):
        read_wav(b"")
    with pytest.raises(DiktatError, match="not a readable WAV"):
        read_wav(b"RIFF....")
    store = VorlagenStore(tmp_path / "vorlagen")
    with pytest.raises(VorlageError, match="Unknown purpose"):
        store.save(b"x", "a.png", "video")
    with i18n.use_lang("de"), pytest.raises(VorlageError, match="Unbekannter Zweck"):
        store.save(b"x", "a.png", "video")


# ---- API: chat errors in the request language ------------------------------------------------------
def test_assistant_errors_in_the_request_language(client):
    chat = client.post("/api/chats", json={}).json()
    r = client.post(f"/api/chats/{chat['id']}/regenerate", headers={"X-Cloudfree-Lang": "en"})
    assert r.status_code == 409
    assert r.json()["detail"] == "There is no question in this chat yet that could be answered again."
    r = client.post(f"/api/chats/{chat['id']}/continue", headers={"X-Cloudfree-Lang": "en"})
    assert r.json()["detail"] == "There is no unfinished answer here that could be continued."
    r = client.post(f"/api/chats/{chat['id']}/summarize", headers={"X-Cloudfree-Lang": "de"})
    assert r.json()["detail"] == "Hier gibt es noch nichts zusammenzufassen."
    r = client.post("/api/dokumente", params={"name": "a.exe"}, content=b"MZ", headers={"X-Cloudfree-Lang": "en"})
    assert r.status_code == 415 and "Another file often works as a PDF" in r.json()["detail"]
    # the chat list shows the untouched default title in the request language
    titles = {c["id"]: c["title"] for c in client.get("/api/chats", headers={"X-Cloudfree-Lang": "en"}).json()}
    assert titles[chat["id"]] == "New chat"
