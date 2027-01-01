"""Documents too long for one question: each question gets the parts of them that fit (long_documents.py)."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import numpy as np
import pytest

from studio_server import documents, long_documents
from studio_server.documents import DocumentStore, extract, message_text, text_tokens
from studio_server.long_documents import Room, choose, parts_of

from test_chat_search_documents import make_pdf, send, upload

FILLER = ("Beachten Sie die Angaben auf dem Typenschild und die Hinweise in diesem Abschnitt. Der Betrieb ist nur mit den "
          "mitgelieferten Teilen zulässig, bei Fragen hilft der Fachbetrieb in Ihrer Nähe gern weiter.\n")
TOPICS = {
    7: "Lieferumfang\nIm Karton liegen das Gerät, zwei Schläuche und ein Filtersieb.",
    23: "Aufstellung\nDer Abstand zur Wand muss mindestens 15 Zentimeter betragen.",
    48: "Filterwechsel\nDer Filter wird alle sechs Monate getauscht. Drehen Sie dazu den Deckel nach links.",
    49: "Setzen Sie den neuen Einsatz ein und notieren Sie das Datum.",
    80: "Entsorgung\nBringen Sie das Altgerät zum Wertstoffhof, es gehört nicht in den Hausmüll.",
    101: "Fehlercode E17\nDie Pumpe ist blockiert. Ziehen Sie den Netzstecker und warten Sie zehn Minuten.",
    118: "Garantie\nDie Garantie gilt drei Jahre ab dem Kaufdatum.",
}


def manual_pages(count: int = 120) -> list[str]:
    return [("Bedienungsanleitung Wärmepumpe WP 300\n" if n == 1 else "") + TOPICS.get(n, f"Abschnitt {n}") + "\n" + FILLER * 11
            for n in range(1, count + 1)]


@pytest.fixture(scope="module")
def manual() -> bytes:
    return make_pdf(manual_pages())


def parts(count: int = 120):
    return parts_of("pdf", "a.pdf", [{"n": n, "text": t} for n, t in enumerate(manual_pages(count), 1)])


def complete(chosen) -> set[int]:
    return {n for n, (_, whole) in chosen.items() if whole}


# ---- What is chosen ------------------------------------------------------------------------------
@pytest.mark.parametrize(("question", "page"), [
    ("Wie oft muss ich den Filter wechseln?", 48),
    ("Was bedeutet der Fehlercode E17?", 101),
    ("Wie lange habe ich Garantie?", 118),
    ("Wohin mit dem alten Gerät, wie entsorge ich es?", 80),
    ("Was steht auf Seite 80?", 80),
    ("Erklär mir S. 23", 23),
])
def test_a_question_gets_the_page_with_the_answer(question, page):
    room = Room(documents.MAX_DOC_CHARS, documents.MAX_DOC_TOKENS)
    chosen = choose(parts(), question, room)
    assert {1, page} <= complete(chosen)
    assert sum(len(t) for t, _ in chosen.values()) <= documents.MAX_DOC_CHARS and room.chars >= 0 and room.tokens >= 0
    assert list(chosen) == sorted(chosen)


def test_an_answer_goes_on_over_the_end_of_a_page():
    assert {48, 49} <= complete(choose(parts(), "Wie wechsle ich den Filter?", Room(60_000, 40_000)))


@pytest.mark.parametrize("question", ["Worum geht es? Fasse das Wichtigste kurz zusammen.", "Give me an overview", "Hallo?"])
def test_a_question_about_the_whole_gets_something_of_every_page(question):
    chosen = choose(parts(), question, Room(60_000, 40_000))
    assert len(chosen) == 120 and "Fehlercode E17" in chosen[101][0] and chosen[101][0].endswith("[…]")
    # too many pages for that: they are spread over the whole document
    few = choose(parts(), question, Room(6_000, 40_000))
    assert 15 < len(few) < 40 and max(few) > 100


def test_a_later_question_gets_only_what_it_asks_for():
    room = lambda: Room(long_documents.FOLLOW_CHARS, long_documents.FOLLOW_TOKENS)  # noqa: E731
    assert complete(choose(parts(), "Und wie lange gilt die Garantie?", room(), follow=True)) == {118}
    for other in ("Danke!", "Schreib das kürzer.", "Fass das zusammen", "Schreib mir daraus eine E-Mail an meine Schwester Petra",
                  "Übersetze das auf Englisch"):
        assert choose(parts(), other, room(), follow=True) == {}, other
    # what the model has already does not come twice
    assert choose(parts(), "Und wie lange gilt die Garantie?", room(), follow=True, known={118}) == {}
    assert len(choose(parts(), "Fass das ganze Dokument zusammen", Room(60_000, 40_000), follow=True)) == 120


def test_a_table_keeps_the_names_of_its_columns():
    rows = "".join(f"| {n:05d} | Ware {n} | {n * 3} |\n" for n in range(6000)).replace("Ware 4711 ", "Kaffeemühle ")
    text = "# Umsatz\n| Nummer | Artikel | Betrag |\n" + rows
    blocks = parts_of("xlsx", "Umsatz.xlsx", [{"n": 1, "text": text}])
    assert "\n".join(b.text for b in blocks) == text.strip("\n")
    chosen = choose(blocks, "Was kostet die Kaffeemühle?", Room(20_000, 30_000))
    [page] = long_documents._pages("xlsx", blocks, chosen)
    at = page["text"].index("Kaffeemühle")
    head = page["text"].rindex("[…]\n# Umsatz\n| Nummer | Artikel | Betrag |\n", 0, at)
    assert "[…]" not in page["text"][head + 3:at]
    csv = "Nummer;Artikel;Betrag\n" + "".join(f"{n};Ware {n};{n * 3}\n" for n in range(6000))
    assert parts_of("txt", "liste.csv", [{"n": 1, "text": csv}])[5].head == "Nummer;Artikel;Betrag"


def test_a_part_that_is_too_long_gives_its_best_place():
    pages = [{"n": 1, "text": "Titel"}, {"n": 2, "text": FILLER * 300 + "Die Kündigungsfrist beträgt drei Monate. " + FILLER * 300}]
    chosen = choose(parts_of("pdf", "a.pdf", pages), "Welche Kündigungsfrist gilt?", Room(9_000, 9_000))
    text, whole = chosen[2]
    assert not whole and "drei Monate" in text and len(text) <= 9_000


# ---- Kept beside the original ------------------------------------------------------------------------
def test_the_whole_text_stays_and_goes_with_the_document(tmp_path, manual):
    store = DocumentStore(tmp_path)
    doc = store.add("Anleitung.pdf", manual)
    assert doc["by_question"] and doc["truncated"] and doc["pages_total"] == 120
    assert doc["chars"] <= documents.MAX_DOC_CHARS < doc["chars_total"]
    assert [p["n"] for p in store.whole(doc["id"])] == list(range(1, 121))
    short = store.add("kurz.txt", b"Hallo")
    assert store.whole(short["id"]) is None and "by_question" not in short
    # not needed while it is staged; afterwards both files go together
    assert store.forget([doc["id"]]) == 0
    store.discard(doc["id"])
    assert store.sent() == {doc["id"]}
    assert store.forget([doc["id"]]) == 1 and [p.name for p in tmp_path.iterdir() if doc["id"] in p.name] == []


def test_a_file_beyond_what_studio_reads_says_where_that_ends(tmp_path, monkeypatch):
    monkeypatch.setattr(documents, "MAX_PDF_PAGES", 60)
    doc = DocumentStore(tmp_path).add("Anleitung.pdf", make_pdf(manual_pages(90)))
    assert (doc["pages_total"], doc["searched"]) == (90, 60)
    text = extract("lang.txt", b"Zeile\n" * 50_000, 100_000)
    assert documents.cut_to_fit(text)[0]["searched"] == 0


# ---- In the chat ---------------------------------------------------------------------------------------
def ask(client, fake_llm, chat, question, **extra) -> str:
    assert send(client, chat["id"], question, **extra)[-1][0] == "done"
    return fake_llm.messages[-1][-1]["content"]


def test_a_chat_reads_a_long_document_as_a_whole(client, fake_llm, manual):
    meta = upload(client, "Anleitung.pdf", manual).json()
    assert meta["by_question"] is True and meta["pages_total"] == 120
    assert len(client.get(f"/api/dokumente/{meta['id']}").json()["pages"]) == 120
    chat = client.post("/api/chats").json()
    prompt = ask(client, fake_llm, chat, "Was bedeutet der Fehlercode E17?", documents=[meta["id"]])
    assert "=== Seite 101 ===\nFehlercode E17" in prompt and "zu lang, um es auf einmal zu lesen" in prompt
    assert "drei Jahre" not in prompt and prompt.endswith("Was bedeutet der Fehlercode E17?")

    # another part of it, for a later question
    prompt = ask(client, fake_llm, chat, "Wie lange gilt die Garantie?")
    assert prompt.startswith("[Weiteres aus dem Dokument Anleitung.pdf") and "=== Seite 118 ===" in prompt
    assert "=== Seite 101 ===" not in prompt
    # then it is there, and other questions bring nothing
    assert ask(client, fake_llm, chat, "Und die Garantie ab wann?") == "Und die Garantie ab wann?"
    assert ask(client, fake_llm, chat, "Danke!") == "Danke!"

    view = client.get(f"/api/chats/{chat['id']}").json()["messages"]
    assert 101 in view[0]["documents"][0]["read"] and 118 not in view[0]["documents"][0]["read"]
    assert view[2]["document_parts"] == [
        {"id": meta["id"], "name": "Anleitung.pdf", "kind": "pdf", "pages_total": 120, "read": [118], "original": True}]
    full = client.get(f"/api/chats/{chat['id']}/dokumente/{meta['id']}").json()
    assert {101, 118} <= set(full["read"]) and [p["n"] for p in full["pages"]] == sorted(p["n"] for p in full["pages"])

    # a changed question gets its own pages
    url = f"/api/chats/{chat['id']}/messages/{view[0]['id']}/edit"
    with client.stream("POST", url, json={"content": "Wohin zur Entsorgung?"}) as r:
        r.read()
    prompt = fake_llm.messages[-1][-1]["content"]
    assert "=== Seite 80 ===" in prompt and "Fehlercode E17" not in prompt


def test_two_long_documents_share_one_question(client, fake_llm, manual):
    other = make_pdf([t.replace("sechs Monate", "zwölf Monate") for t in manual_pages(100)])
    ids = [upload(client, name, data).json()["id"] for name, data in (("A.pdf", manual), ("B.pdf", other), ("C.txt", b"Kurz."))]
    chat = client.post("/api/chats").json()
    prompt = ask(client, fake_llm, chat, "Wie oft wird der Filter in beiden getauscht?", documents=ids)
    assert "alle sechs Monate" in prompt and "alle zwölf Monate" in prompt and "Kurz." in prompt
    assert len(prompt) < documents.MAX_MESSAGE_DOC_CHARS + 5_000


def test_documents_that_are_long_only_together_are_shared_out(client, fake_llm, settings):
    text = [f"Vertrag {n}\n" + FILLER * 260 + f"\nDie Kündigungsfrist beträgt {n} Wochen.\n" for n in (3, 5)]
    ids = [upload(client, f"{n}.txt", t.encode()).json()["id"] for n, t in enumerate(text)]
    whole = settings.data_path("documents")
    assert not list(whole.glob("*.whole"))
    chat = client.post("/api/chats").json()
    prompt = ask(client, fake_llm, chat, "Welche Kündigungsfrist gilt?", documents=ids)
    assert "beträgt 3 Wochen" in prompt and "beträgt 5 Wochen" in prompt
    assert len(list(whole.glob("*.whole"))) == 2


def test_a_small_context_gets_less_instead_of_a_refusal(client, fake_llm, manual, monkeypatch):
    from studio_server.llm import LLMService

    monkeypatch.setattr(LLMService, "context_limit", property(lambda self: 16_384))
    meta = upload(client, "Anleitung.pdf", manual).json()
    chat = client.post("/api/chats").json()
    prompt = ask(client, fake_llm, chat, "Was bedeutet der Fehlercode E17?", documents=[meta["id"]])
    assert "Fehlercode E17" in prompt and text_tokens(prompt) < 8_000


def test_a_long_document_from_an_older_version_is_searched_too(client, fake_llm, manual):
    """4.0.1 kept only its first pages, and the file."""
    meta = upload(client, "Anleitung.pdf", manual).json()
    chat = client.post("/api/chats").json()
    ask(client, fake_llm, chat, "Was bedeutet der Fehlercode E17?", documents=[meta["id"]])
    studio = client.app.state.studio
    stored = studio.chats.get(chat["id"])
    old = documents.extract("Anleitung.pdf", manual)
    doc = stored["messages"][0]["documents"][0]
    doc.update(pages=old["pages"], page_count=old["page_count"], chars=old["chars"])
    for key in ("by_question", "read"):
        del doc[key]
    studio.chats._write(stored)
    studio.documents._path(meta["id"], documents.WHOLE).unlink()
    assert "=== Seite 118 ===" in ask(client, fake_llm, chat, "Wie lange gilt die Garantie?")
    assert studio.documents.whole(meta["id"])


# ---- By meaning ------------------------------------------------------------------------------------------
class Meaning:
    """Stands in for the model of the knowledge search: "Gewährleistung" and "warranty" are close to "Garantie"."""

    model_name = "test"
    memory_bytes = 0
    loaded = True
    delay = 0.0

    def load(self):
        pass

    def unload(self):
        pass

    def pids(self):
        return []

    def embed(self, texts, query=False):
        time.sleep(self.delay)
        same = ("garantie", "gewährleistung", "warranty")
        return np.array([[1.0, 0.0] if any(w in t.casefold() for w in same) else [0.0, 1.0] for t in texts], np.float32)


def test_other_words_and_another_language_find_the_page(client, fake_llm, manual, monkeypatch):
    from studio_server.helper import HelperService

    model = Meaning()
    studio = client.app.state.studio
    monkeypatch.setattr(studio.wissen, "service", HelperService(model, name="test"))
    monkeypatch.setattr(studio.wissen, "memory_gate", None)
    meta = upload(client, "Anleitung.pdf", manual).json()
    chat = client.post("/api/chats").json()
    assert "=== Seite 118 ===" in ask(client, fake_llm, chat, "How long is the warranty?", documents=[meta["id"]])
    # a slow computer goes on with the words alone
    monkeypatch.setattr(long_documents, "MEANING_WAIT", 0.05)
    studio.long_documents.forget([meta["id"]])
    model.delay = 0.2
    started = time.monotonic()
    prompt = ask(client, fake_llm, chat, "Wo ist der Abstand zur Wand genannt?")
    assert "=== Seite 23 ===" in prompt and time.monotonic() - started < 5


# ---- On the way into the chat ------------------------------------------------------------------------------
@pytest.fixture
def searching(client, monkeypatch):
    """The search for the parts of a document takes as long as the test wants."""
    began, goes_on = threading.Event(), threading.Event()

    async def by_meaning(self, docs, question):
        began.set()
        while not goes_on.is_set():
            await asyncio.sleep(0.01)
        return {}

    monkeypatch.setattr(long_documents.LongDocuments, "_by_meaning", by_meaning)
    with ThreadPoolExecutor() as pool:
        yield SimpleNamespace(began=began, goes_on=goes_on, post=lambda *args, **kw: pool.submit(client.post, *args, **kw),
                              get=lambda *args: pool.submit(client.get, *args))
        goes_on.set()


def test_a_question_is_stopped_while_studio_looks_through_the_document(client, fake_llm, manual, searching):
    meta = upload(client, "Anleitung.pdf", manual).json()
    url = f"/api/chats/{client.post('/api/chats').json()['id']}"
    question = {"content": "Wie lange gilt die Garantie?", "documents": [meta["id"]]}
    sent = searching.post(f"{url}/messages", json=question)
    assert searching.began.wait(10)
    chat = client.get(url).json()  # also a page that was reloaded meanwhile sees what is going on
    assert chat["generating"] and [m["content"] for m in chat["messages"]] == [question["content"]]
    assert chat["messages"][0]["documents"][0]["name"] == "Anleitung.pdf" and "id" not in chat["messages"][0]
    assert client.post(f"{url}/messages", json={"content": "Hallo?"}).json()["code"] == "busy"

    assert client.post(f"{url}/stop").json() == {"stopped": True}
    answer = sent.result(10)
    assert answer.status_code == 409 and answer.json()["code"] == "stopped"
    chat = client.get(url).json()
    assert not chat["generating"] and chat["messages"] == [] and not fake_llm.messages
    # nothing is lost: the same question goes out again with its document
    searching.goes_on.set()
    assert "=== Seite 118 ===" in ask(client, fake_llm, chat, question["content"], documents=question["documents"])


def test_a_stopped_edit_leaves_the_chat_as_it_was(client, fake_llm, manual, searching):
    searching.goes_on.set()
    meta = upload(client, "Anleitung.pdf", manual).json()
    chat = client.post("/api/chats").json()
    ask(client, fake_llm, chat, "Was bedeutet der Fehlercode E17?", documents=[meta["id"]])
    url = f"/api/chats/{chat['id']}"
    before = client.get(url).json()["messages"]
    searching.goes_on.clear()
    searching.began.clear()
    sent = searching.post(f"{url}/messages/{before[0]['id']}/edit", json={"content": "Wohin zur Entsorgung?"})
    assert searching.began.wait(10)
    assert [m["content"] for m in client.get(url).json()["messages"]] == ["Wohin zur Entsorgung?"]
    client.post(f"{url}/stop")
    assert sent.result(10).json()["code"] == "stopped"
    assert client.get(url).json()["messages"] == before


def test_a_reloaded_page_follows_the_answer_that_is_to_come(client, fake_llm, manual, searching):
    meta = upload(client, "Anleitung.pdf", manual).json()
    url = f"/api/chats/{client.post('/api/chats').json()['id']}"
    sent = searching.post(f"{url}/messages", json={"content": "Wie lange gilt die Garantie?", "documents": [meta["id"]]})
    assert searching.began.wait(10)
    follows = searching.get(f"{url}/stream")
    searching.goes_on.set()
    assert sent.result(10).status_code == 200 and "event: done" in follows.result(10).text
    chat = client.get(url).json()
    assert [m["role"] for m in chat["messages"]] == ["user", "assistant"] and not chat["generating"]


def test_message_text_of_an_old_chat_is_as_before():
    doc = {"name": "a.pdf", "kind": "pdf", "pages_total": 9, "truncated": True, "pages": [{"n": 1, "text": "x"}]}
    assert "nur die Seiten 1–1 von 9" in message_text({"role": "user", "content": "?", "documents": [doc]})
