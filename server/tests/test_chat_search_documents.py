"""Chat search, pinning and documents in the chat (PDF/TXT/MD with page numbers)."""

from __future__ import annotations

import os
import re
import time
from pathlib import Path

import pytest

from studio_server import documents, knowledge
from studio_server.chats import ChatStore
from studio_server import chat_search
from studio_server.chat_search import ChatSearch, fold, hit_snippet, parse_terms, snippet, spans
from studio_server.documents import (
    MAX_DOC_CHARS,
    DocumentError,
    DocumentStore,
    extract,
    message_text,
    render_for_prompt,
)
from studio_server.export import chat_markdown
from studio_server.security import body_limit

from conftest import read_sse, mode_is


def make_pdf(pages: list[str], *, encrypt: bool = False) -> bytes:
    """Small, valid PDF with one line of text per page (Helvetica, WinAnsi)."""
    objs: list[bytes] = []
    n_pages = len(pages)
    font_id = 3 + 2 * n_pages
    kids = " ".join(f"{3 + 2 * i} 0 R" for i in range(n_pages))
    objs.append(b"<< /Type /Catalog /Pages 2 0 R >>")
    objs.append(f"<< /Type /Pages /Kids [{kids}] /Count {n_pages} >>".encode())
    for i, text in enumerate(pages):
        content_id = 4 + 2 * i
        objs.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 {font_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>".encode()
        )
        lines = text.split("\n")
        ops = ["BT", "/F1 12 Tf", "14 TL", "50 800 Td"]
        for ln in lines:
            esc = ln.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")
            ops.append(f"({esc}) Tj T*")
        ops.append("ET")
        stream = "\n".join(ops).encode("cp1252")
        objs.append(b"<< /Length " + str(len(stream)).encode() + b" >>\nstream\n" + stream + b"\nendstream")
    objs.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    out = bytearray(b"%PDF-1.4\n")
    offsets = []
    for i, body in enumerate(objs, start=1):
        offsets.append(len(out))
        out += f"{i} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objs) + 1}\n0000000000 65535 f \n".encode()
    for off in offsets:
        out += f"{off:010d} 00000 n \n".encode()
    out += f"trailer\n<< /Size {len(objs) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    data = bytes(out)
    if encrypt:
        import io

        from pypdf import PdfReader, PdfWriter

        w = PdfWriter(clone_from=PdfReader(io.BytesIO(data)))
        w.encrypt(user_password="geheim", owner_password="besitzer")
        buf = io.BytesIO()
        w.write(buf)
        data = buf.getvalue()
    return data


def upload(client, name: str, data: bytes):
    return client.post(f"/api/dokumente?name={name}", content=data, headers={"Content-Type": "application/octet-stream"})


def send(client, chat_id, content, **extra):
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": content, **extra}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


# ---- Search: building blocks ------------------------------------------------------------------
def test_fold_ignores_case_accents_and_eszett():
    folded, idx = fold("Große Straße, Über")
    assert folded == "grosse strasse, uber"
    # every passage points back to the original
    assert len(idx) == len(folded) and idx[3] == 3 and idx[4] == 3 and idx[5] == 4


def test_parse_terms_phrases_and_duplicates():
    assert parse_terms('Miete „Neue Wohnung“ miete') == ["miete", "neue wohnung"]
    assert parse_terms("ab abend") == ["abend"]
    assert parse_terms("   ") == []


def test_snippet_marks_the_original_text():
    text = "Erste Zeile.\n\n" + "Füllwort " * 20 + "Die Kaution beträgt drei Monatsmieten." + " Ende" * 40
    f, idx = fold(text)
    found = spans(f, idx, ["kaution"])
    snip, marks = snippet(text, found)
    assert snip.startswith("…") and snip.endswith("…")
    assert len(marks) == 1
    s, e = marks[0]
    assert snip[s:e] == "Kaution"
    assert "\n" not in snip


def test_a_run_of_hits_gives_a_short_snippet():
    # hits that touch are one hit: this one is as long as the text
    text = "er" * 1_000_000
    snip, marks = snippet(text, [(0, len(text))])
    assert len(snip) == 301 and marks == [[0, 300]]
    assert hit_snippet("x" * 9_000 + text, "x" * 9_000 + text, ["er"])[1] == [[49, 301]]
    # one long phrase stays whole
    phrase = "lang " * 39 + "Ende"
    assert snippet("Wort " * 20 + phrase + " Wort" * 20, [(100, 100 + len(phrase))])[0].count("lang") == 39


def test_the_snippet_needs_only_the_text_around_its_hit(monkeypatch):
    monkeypatch.setattr(chat_search, "PIECE_CHARS", 200)
    for before in (0, 1, 199, 200, 201, 950):
        text = "Größe " * before + "Straße in Köln, Straße in Bonn." + " Fu\u0308ße" * 300
        folded, idx = fold(text)
        for terms in (["strasse"], ["bonn", "koln"], ["fusse"]):
            assert hit_snippet(text, folded, terms) == snippet(text, spans(folded, idx, terms))
        # not the first of the words, but where they stand together
        snip, marks = hit_snippet(text, folded, ["fusse", "bonn"])
        assert "Bonn. Fu\u0308ße" in snip and {snip[s:e] for s, e in marks} == {"Bonn", "Fu\u0308ße"}
    # signs without a letter of their own between two letters of a hit
    text = "e" + "\u0301" * 2_000 + "r"
    assert hit_snippet(text, "er", ["er"])[0].startswith("e")


# ---- Search through the API ---------------------------------------------------------------
def test_search_finds_messages_titles_and_documents(client, fake_llm, settings):
    a = client.post("/api/chats").json()
    fake_llm.script = ["Die Kaution ist ", "auf S. 2 geregelt."]
    send(client, a["id"], "Was steht im Vertrag zur Straße?")
    b = client.post("/api/chats").json()
    fake_llm.script = ["Pasta mit Tomaten."]
    send(client, b["id"], "Rezept fürs Abendessen")
    client.patch(f"/api/chats/{b['id']}", json={"title": "Kochen mit Kaution"})

    r = client.get("/api/chats/suche", params={"q": "kaution"}).json()
    ids = [x["id"] for x in r["results"]]
    # title hits first, then the chat with the answer
    assert ids == [b["id"], a["id"]]
    hit = r["results"][1]["hits"][0]
    assert hit["role"] == "assistant"
    s, e = hit["marks"][0]
    assert hit["snippet"][s:e] == "Kaution"
    title = r["results"][0]
    s, e = title["title_marks"][0]
    assert title["title"][s:e] == "Kaution"

    # ß/ss, several words (all must occur), nothing found
    assert [x["id"] for x in client.get("/api/chats/suche", params={"q": "STRASSE"}).json()["results"]] == [a["id"]]
    assert client.get("/api/chats/suche", params={"q": "kaution tomaten"}).json()["total"] == 1
    assert client.get("/api/chats/suche", params={"q": "zebra"}).json()["results"] == []
    # too short: no search
    assert client.get("/api/chats/suche", params={"q": "k"}).json()["results"] == []
    assert client.get("/api/chats/suche", params={"q": "x" * 201}).status_code == 422


def test_the_message_with_all_words_is_the_hit(tmp_path):
    store = ChatStore(tmp_path / "chats", tmp_path / "trash")
    store.dir.mkdir()
    chat = store.create()
    said = ["Wie schreibe ich an meinen Vermieter?", "Die Miete musst du nicht erwähnen.", "Was ist mit der Kaution?",
            "Vermieter und Kautionen: ein Thema für sich.", "Miete, dann lange nichts." + " Mehr dazu." * 40 + " Die Miete ist keine Kaution.", "Danke"]
    for number, text in enumerate(said):
        store.append(chat["id"], {"role": "assistant" if number % 2 else "user", "content": text})
    search = ChatSearch(store)
    found = search.search("Miete Kaution")["results"][0]
    # the whole words first, and only the messages with both of them count
    assert found["hit_count"] == 2
    assert [h["snippet"][-28:] for h in found["hits"]] == ["…Miete ist keine Kaution.", "utionen: ein Thema für sich."]
    # words that stand only in different messages still find the chat, whole words first
    apart = search.search("Miete Danke")["results"][0]
    assert apart["hit_count"] == 5 and "Vermieter" not in apart["hits"][0]["snippet"]


def test_search_cache_follows_file_changes(tmp_path):
    store = ChatStore(tmp_path / "chats", tmp_path / "chats" / "papierkorb")
    store.dir.mkdir(parents=True)
    search = ChatSearch(store)
    chat = store.create("Erster")
    store.append(chat["id"], {"role": "user", "content": "Hallo Welt"})
    assert search.search("welt")["total"] == 1
    store.append(chat["id"], {"role": "assistant", "content": "Guten Morgen"})
    assert search.search("morgen")["total"] == 1
    store.delete(chat["id"])
    assert search.search("welt")["total"] == 0


def test_search_skips_broken_chat_files(client, settings):
    (settings.chats_dir / ("ab" * 16 + ".json")).write_text("{kaputt", encoding="utf-8")
    assert client.get("/api/chats/suche", params={"q": "kaputt"}).json()["results"] == []


# ---- Pinning ----------------------------------------------------------------------------
def test_pin_and_unpin_keep_updated_at(client):
    chat = client.post("/api/chats").json()
    before = client.get(f"/api/chats/{chat['id']}").json()["updated_at"]
    r = client.patch(f"/api/chats/{chat['id']}", json={"pinned": True})
    assert r.status_code == 200 and r.json()["pinned"] is True
    listed = {c["id"]: c for c in client.get("/api/chats").json()}
    assert listed[chat["id"]]["pinned"] is True
    assert listed[chat["id"]]["updated_at"] == before
    # pinning twice changes nothing, unpinning removes the field
    assert client.patch(f"/api/chats/{chat['id']}", json={"pinned": True}).json()["pinned"] is True
    r = client.patch(f"/api/chats/{chat['id']}", json={"pinned": False})
    assert r.json()["pinned"] is False and "pinned_at" not in r.json()
    assert client.patch(f"/api/chats/{chat['id']}", json={"pinned": None}).status_code == 422
    assert client.patch("/api/chats/0123456789abcdef0123456789abcdef", json={"pinned": True}).status_code == 404


# ---- Documents: extraction ---------------------------------------------------------------
def test_extract_pdf_pages_with_umlauts():
    doc = extract("Mietvertrag.pdf", make_pdf(["Mietvertrag für die Wohnung", "Die Kaution beträgt 1.500 €.", "Unterschrift"]))
    assert doc["kind"] == "pdf" and doc["page_count"] == 3 and doc["pages_total"] == 3
    assert [p["n"] for p in doc["pages"]] == [1, 2, 3]
    assert "Kaution beträgt 1.500 €" in doc["pages"][1]["text"]
    assert doc["truncated"] is False and doc["tokens"] > 0


def test_extract_text_and_markdown():
    doc = extract("notizen.md", "# Titel\r\n\r\n\r\n\r\nText mit Ümlaut\x07".encode("utf-8"))
    assert doc["kind"] == "md" and doc["pages"][0]["text"] == "# Titel\n\nText mit Ümlaut"
    assert doc["page_count"] is None
    legacy = extract("alt.txt", "Grüße aus Köln".encode("cp1252"))
    assert legacy["pages"][0]["text"] == "Grüße aus Köln"


@pytest.mark.parametrize(
    "name,data,status,needle",
    [
        ("bild.png", b"\x89PNG\r\n\x1a\nxx", 415, "Tabellen (CSV) und Code"),
        ("falsch.pdf", b"kein pdf", 422, "kein PDF"),
        ("leer.txt", b"", 422, "leer"),
        ("leer.txt", b"   \n\n ", 422, "kein Text"),
        ("binaer.txt", b"abc\x00\x01\x02", 422, "Textdatei"),
        ("kaputt.pdf", b"%PDF-1.4\n garbage", 422, "PDF"),
    ],
)
def test_extract_rejects_with_german_reason(name, data, status, needle):
    with pytest.raises(DocumentError) as info:
        extract(name, data)
    assert info.value.status == status and needle in info.value.detail


def test_scanned_pdf_without_text_is_refused():
    with pytest.raises(DocumentError) as info:
        extract("scan.pdf", make_pdf(["", ""]))
    assert "Scan" in info.value.detail


def test_encrypted_pdf_is_refused():
    with pytest.raises(DocumentError) as info:
        extract("geheim.pdf", make_pdf(["Vertraulich"], encrypt=True))
    assert "Passwort" in info.value.detail


def test_long_pdf_keeps_whole_pages_and_says_so(monkeypatch):
    monkeypatch.setattr(documents, "MAX_DOC_CHARS", 100)
    pages = [f"Seite {i} " + "x" * 40 for i in range(1, 6)]
    doc = extract("lang.pdf", make_pdf(pages))
    assert doc["page_count"] == 2 and doc["pages_total"] == 5 and doc["truncated"] is True
    text = render_for_prompt(doc)
    assert "nur die Seiten 1–2 von 5" in text


TABLE = "Straße;Größe\r\nÄußere Allee 5;12,50 €\r\n"


@pytest.mark.parametrize("encoding", ["cp1252", "utf-8", "utf-8-sig", "utf-16"])
def test_a_table_from_german_excel_keeps_its_umlauts(encoding):
    doc = extract("Liste.CSV", TABLE.encode(encoding))
    assert doc["kind"] == "txt" and doc["pages"][0]["text"] == "Straße;Größe\nÄußere Allee 5;12,50 €"
    big_endian = b"\xfe\xff" + "\tJänner\r\nWien\t7\r\n".encode("utf-16-be")
    # the empty first cell stays: without it every number would stand under the wrong month
    assert extract("a.tsv", big_endian)["pages"][0]["text"] == "\tJänner\nWien\t7"


def test_code_and_other_text_files_are_plain_text(client):
    names = [f"a{ext}" for ext in sorted(documents.CHAT_TEXT_EXTENSIONS)] + ["Analyse.R"]
    for name in names:
        doc = extract(name, "if x:\n    y = 'ü'\n".encode())
        assert (doc["kind"], doc["pages"][0]["text"]) == ("txt", "if x:\n    y = 'ü'"), name
    page = "<script>alert(1)</script><p>Grüße</p>"
    r = upload(client, "seite.html", page.encode())
    assert r.status_code == 201 and r.json()["kind"] == "txt"
    # the source text for the model, and the file only as a download, never as a page
    base = f"/api/dokumente/{r.json()['id']}"
    assert page in render_for_prompt(client.get(base).json())
    original = client.get(f"{base}/original")
    assert original.headers["content-type"] == "application/octet-stream"
    assert original.headers["content-disposition"].startswith("attachment; ")


@pytest.mark.parametrize("data", [
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR", b"PK\x03\x04\x14\x00\x06\x00", b"G@\x00\x10\x00\x00\xb0",
    b"\xff\xfe\x00\x00a\x00\x00\x00", b"\xff\xfe\x00\xdc\x00\xdc", b"\xfe\xff\x00"])
def test_a_program_or_picture_with_the_name_of_a_text_is_refused(client, data):
    for name in ("Liste.csv", "film.ts", "daten.json"):
        r = upload(client, name, data)
        assert r.status_code == 422 and r.json()["detail"] == "Das sieht nicht nach einer Textdatei aus."


def test_a_script_with_an_archive_behind_it_is_refused(client, tmp_path):
    data = b"#!/bin/sh\n" + b"echo unpacking the archive below\n" * 300 + b"exit 0\n" + bytes(range(256)) * 80
    assert b"\x00" not in data[:8192]
    for name in ("installer.sh", "installer.txt"):
        r = upload(client, name, data)
        assert r.status_code == 422 and r.json()["detail"] == "Das sieht nicht nach einer Textdatei aus."
    # a folder of Knowledge keeps the texts it has
    path = tmp_path / "notes.txt"
    path.write_bytes(data)
    assert knowledge.read_text_file(path)


def test_the_page_offers_the_same_text_files():
    source = Path(documents.__file__).parents[3] / "web/src/components/ChatDocuments.tsx"
    listed = re.search(r"const TEXT_FILES = '([^']+)'", source.read_text(encoding="utf-8"))[1].split()
    assert sorted(listed) == sorted(e[1:] for e in (*documents.TEXT_EXTENSIONS, *documents.CHAT_TEXT_EXTENSIONS))
    # what the server says about files it cannot read only reaches the person if the page sends them
    listed = re.search(r"const SAVE_AS_FILES = '([^']+)'", (source.parents[1] / "lib/readFiles.ts").read_text(encoding="utf-8"))[1].split()
    assert sorted(listed) == sorted(e[1:] for e in documents.SAVE_AS)
    offered = re.search(r"const DOC_FILES = \[([^\]]+)\]", source.read_text(encoding="utf-8"))[1]
    assert all(f"'{ending[1:]}'" in offered for ending in documents.OFFICE_EXTENSIONS)
    # the folders of Knowledge take in documents and tables, no code
    assert set(knowledge.SUFFIXES) == {".pdf", ".docx", ".doc", ".rtf", ".xlsx", ".pptx", ".odt", ".ods", ".odp",
                                       ".txt", ".text", ".md", ".markdown", ".csv", ".tsv"}


def test_the_pages_of_a_scan_keep_their_numbers():
    """The text recognition puts the number of each page that has text before it (see workflows.py)."""
    found = "[1]\nKaufvertrag\n\n[3]\nSiehe Anmerkung\n\n[2]\nkeine Seite, eine Fußnote\n\n[9]\nauch"
    doc = documents.from_scan("scan.pdf", b"%PDF-", found, 4)
    assert [p["text"] for p in doc["pages"]] == [
        "Kaufvertrag", "", "Siehe Anmerkung\n\n[2]\nkeine Seite, eine Fußnote\n\n[9]\nauch", ""]
    assert (doc["kind"], doc["pages_total"], doc["truncated"]) == ("pdf", 4, False)
    prompt = render_for_prompt(doc)
    assert "=== Seite 2 ===\n(kein Text auf dieser Seite)" in prompt and "=== Seite 3 ===\nSiehe" in prompt
    assert documents.from_scan("a.pdf", b"", "ohne Nummer", 1)["pages"] == [{"n": 1, "text": "ohne Nummer"}]
    long = documents.from_scan("a.pdf", b"", "\n\n".join(f"[{n}]\n{'x' * 25_000}" for n in (1, 2, 3)), 3)
    assert (long["page_count"], long["truncated"]) == (2, True)


def test_long_text_is_cut_at_a_line():
    body = ("Zeile mit Text\n" * (MAX_DOC_CHARS // 10)).encode()
    doc = extract("lang.txt", body)
    assert doc["truncated"] is True and doc["chars"] <= MAX_DOC_CHARS
    assert doc["pages"][0]["text"].endswith("Zeile mit Text")


def test_a_table_of_numbers_is_cut_by_its_tokens():
    """Every digit is a token: 60,000 characters of them do not fit into a chat, prose does."""
    row = "2026-12-29;1048,57;-3,2;998877\n"
    doc = extract("messung.csv", (row * 4000).encode())
    assert doc["truncated"] and doc["chars"] > 40_000 and doc["pages"][0]["text"].endswith(row.strip())
    assert documents.MAX_DOC_TOKENS - 100 < doc["tokens"] <= documents.MAX_DOC_TOKENS
    assert documents.text_tokens("2026;17") == 7  # 2 0 2 6 ; 1 7
    prose = extract("text.txt", ("Die Sitzung beginnt um neun Uhr.\n" * 4000).encode())
    assert MAX_DOC_CHARS - 40 < prose["chars"] and prose["tokens"] == documents.estimate_tokens(prose["chars"])
    pages = documents.from_scan("a.pdf", b"", "\n\n".join(f"[{n}]\n{row * 900}" for n in (1, 2, 3)), 3)
    assert (pages["page_count"], pages["truncated"]) == (1, True)
    # the knowledge index reads everything
    assert extract("messung.csv", (row * 4000).encode(), 1_000_000)["truncated"] is False


def test_clean_name_strips_paths_and_controls():
    assert documents.clean_name("../../etc/pass\x07wd.txt") == "passwd.txt"
    assert documents.clean_name("C:\\Users\\x\\Bescheid 2025.pdf") == "Bescheid 2025.pdf"
    long = documents.clean_name("a" * 300 + ".pdf")
    assert len(long) <= documents.NAME_MAX and long.endswith(".pdf")


def test_prompt_puts_pages_before_the_question():
    doc = extract("Bescheid.pdf", make_pdf(["Einkommensteuer 2025", "Erstattung 412 €"]))
    text = message_text({"role": "user", "content": "Wie hoch ist die Erstattung?", "documents": [doc]})
    assert text.index("[Dokument: Bescheid.pdf · 2 Seiten]") < text.index("=== Seite 2 ===") < text.index("Wie hoch")
    assert "(S. 3)" in text  # the request to name pages
    # answers stay as they are
    assert message_text({"role": "assistant", "content": "x", "documents": [doc]}) == "x"


# ---- Documents: storage -------------------------------------------------------------------------
def test_store_is_private_and_prunes_old_uploads(tmp_path):
    store = DocumentStore(tmp_path / "dokumente")
    doc = store.add("a.txt", b"Hallo")
    path = tmp_path / "dokumente" / f"{doc['id']}.json"
    assert mode_is(path, 0o600)
    assert store.get(doc["id"])["pages"][0]["text"] == "Hallo"
    assert store.get("../../etc") is None
    old = time.time() - documents.STAGING_MAX_AGE - 10
    os.utime(path, (old, old))
    assert store.prune() == 1 and store.get(doc["id"]) is None


# ---- Documents through the API -----------------------------------------------------------------
def test_upload_send_and_read_document(client, fake_llm, settings):
    r = upload(client, "Mietvertrag.pdf", make_pdf(["Mietvertrag", "Die Kaution beträgt 1.500 €."]))
    assert r.status_code == 201, r.text
    meta = r.json()
    assert meta["name"] == "Mietvertrag.pdf" and meta["page_count"] == 2
    assert "pages" not in meta and "sha256" not in meta and meta["preview"].startswith("Mietvertrag")
    staged = settings.daten_dir / "dokumente" / f"{meta['id']}.json"
    assert staged.exists()

    chat = client.post("/api/chats").json()
    fake_llm.script = ["Die Kaution beträgt 1.500 € (S. 2)."]
    events = send(client, chat["id"], "Wie hoch ist die Kaution?", documents=[meta["id"]])
    assert events[-1][0] == "done"
    # Qwen got the text with page marks, the storage is free
    user = fake_llm.messages[-1][-1]
    assert user["role"] == "user" and "=== Seite 2 ===" in user["content"] and user["content"].endswith("Wie hoch ist die Kaution?")
    assert not staged.exists()

    view = client.get(f"/api/chats/{chat['id']}").json()
    sent = view["messages"][0]
    assert sent["documents"][0]["name"] == "Mietvertrag.pdf" and "pages" not in sent["documents"][0]
    full = client.get(f"/api/chats/{chat['id']}/dokumente/{meta['id']}").json()
    assert full["pages"][1]["text"].startswith("Die Kaution") and "sha256" not in full
    assert client.get(f"/api/chats/{chat['id']}/dokumente/ffffffffffffffff").status_code == 404

    # the search finds text in the document, with the page
    res = client.get("/api/chats/suche", params={"q": "1.500"}).json()["results"][0]
    doc_hits = [h for h in res["hits"] if h.get("document")]
    assert doc_hits and doc_hits[0]["document"]["page"] == 2

    # "Regenerate" and editing keep the document
    with client.stream("POST", f"/api/chats/{chat['id']}/regenerate", json={}) as r2:
        read_sse(r2)
    assert "=== Seite 1 ===" in fake_llm.messages[-1][-1]["content"]
    mid = view["messages"][0]["id"]
    with client.stream("POST", f"/api/chats/{chat['id']}/messages/{mid}/edit", json={"content": "Und die Miete?"}) as r3:
        read_sse(r3)
    last = fake_llm.messages[-1][-1]["content"]
    assert "=== Seite 2 ===" in last and last.endswith("Und die Miete?")

    # the Markdown export names the attachment
    raw = client.app.state.studio.chats.get(chat["id"]) if hasattr(client.app.state, "studio") else None
    if raw is not None:
        assert "_Angehängt: Mietvertrag.pdf (2 Seiten)_" in chat_markdown(raw)


def test_document_only_message_gets_a_default_question(client, fake_llm):
    meta = upload(client, "notiz.txt", "Einkaufsliste: Milch, Brot".encode()).json()
    chat = client.post("/api/chats").json()
    send(client, chat["id"], "  ", documents=[meta["id"]])
    msg = client.get(f"/api/chats/{chat['id']}").json()["messages"][0]
    assert msg["content"].startswith("Worum geht es?")
    assert msg["documents"][0]["kind"] == "txt"


def test_upload_errors_and_missing_documents(client):
    r = upload(client, "bild.png", b"\x89PNG\r\n\x1a\nxx")
    assert r.status_code == 415 and "Tabellen (CSV) und Code" in r.json()["detail"]
    assert client.post("/api/dokumente", content=b"x").status_code == 422  # name missing
    chat = client.post("/api/chats").json()
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", "documents": ["ffffffffffffffff"]})
    assert r.status_code == 404 and "neu an" in r.json()["detail"]
    too_many = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "x", "documents": ["a" * 16] * 6})
    assert too_many.status_code == 422
    # not sent: remove it again
    meta = upload(client, "a.md", b"# A").json()
    assert client.delete(f"/api/dokumente/{meta['id']}").status_code == 204
    assert client.delete(f"/api/dokumente/{meta['id']}").status_code == 404


def test_upload_body_limit_is_raised_only_for_documents():
    assert body_limit("/api/dokumente") > 20 * 1024 * 1024
    assert body_limit("/api/chats/x/messages") == 512 * 1024


def test_upload_larger_than_limit_is_refused(client, monkeypatch):
    big = b"%PDF-1.4\n" + b"0" * (documents.MAX_UPLOAD_BYTES + 70 * 1024)
    r = upload(client, "riesig.pdf", big)
    assert r.status_code == 413


def test_documents_that_do_not_fit_the_context_are_refused(client, fake_llm, monkeypatch):
    from studio_server import assistant

    monkeypatch.setattr(assistant, "CONTEXT_LIMIT", 6000)
    meta = upload(client, "lang.txt", ("Wort " * 9000).encode()).json()
    chat = client.post("/api/chats").json()
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "Und?", "documents": [meta["id"]]})
    assert r.status_code == 409 and "Anhänge" in r.json()["detail"] and "neuen Chat" not in r.json()["detail"]
    # the storage stays so that it works in a new chat
    assert client.get(f"/api/chats/{chat['id']}").json()["messages"] == []
    other = client.post("/api/chats").json()
    monkeypatch.setattr(assistant, "CONTEXT_LIMIT", 65536)
    send(client, other["id"], "Und?", documents=[meta["id"]])
