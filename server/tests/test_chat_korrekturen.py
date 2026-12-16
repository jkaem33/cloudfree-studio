"""Nachbesserungen aus dem Review des Chat-Pakets: Prompt-Cache nach Stopp, Stopp beim
Zusammenfassen, Platz für Dokumente, Speicherprüfung des Helfer-Modells, Rechte der
Grundanweisung, Aufräumen der Dokument-Ablage und der abbrechbare PDF-Leser."""

from __future__ import annotations

import asyncio
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from studio_server import dokumente
from studio_server.chatkontext import SystemPromptStore
from studio_server.dokumente import DocumentError, DocumentStore, extract_isolated
from studio_server.helfer import HELPER_MEMORY_BYTES, TITLE_MEMORY_BYTES

from conftest import quiet_betrieb, read_sse, wait_for
from test_chat_grundlagen import FakeHelper
from test_chat_suche_dokumente import make_pdf


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


def send(client, chat_id, content, **extra):
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": content, **extra}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


# ---- Prompt-Cache nach „Stopp“ ----------------------------------------------------------------
def test_stopped_answer_does_not_commit_the_prompt_cache(client, fake_llm):
    chat = client.post("/api/chats").json()
    send(client, chat["id"], "Eins")
    commits_before = list(fake_llm.commits)

    fake_llm.script = [f"w{i} " for i in range(200)]
    fake_llm.token_delay = 0.01
    result = {}
    t = threading.Thread(target=lambda: result.setdefault("events", send(client, chat["id"], "Erzähl lange")))
    t.start()
    wait_for(lambda: fake_llm.yielded >= 10)
    assert client.post(f"/api/chats/{chat['id']}/stop").json() == {"stopped": True}
    t.join(5)
    assert result["events"][-1][1]["stats"]["finish_reason"] == "stopped"
    # Das Backend hat womöglich mehr Token gesehen, als gespeichert wurden: kein Bestätigen
    assert fake_llm.commits == commits_before

    # ohne Stopp wird wie gewohnt bestätigt
    fake_llm.token_delay = 0.0
    fake_llm.script = ["Ok"]
    send(client, chat["id"], "Weiter")
    assert len(fake_llm.commits) == len(commits_before) + 1


# ---- Zusammenfassen stoppen, während Qwen lädt ------------------------------------------------
def test_stopping_a_summary_while_loading_frees_the_chat(client, fake_llm):
    chat = client.post("/api/chats").json()
    send(client, chat["id"], "Wir bauen einen Parser.")
    assert client.post("/api/llm/unload").status_code in (200, 202, 204)
    wait_for(lambda: not fake_llm.loaded)

    gate = threading.Event()
    fake_llm.load_gate = gate
    result = {}

    def summarize():
        with client.stream("POST", f"/api/chats/{chat['id']}/summarize", json={}) as r:
            result["events"] = read_sse(r)

    t = threading.Thread(target=summarize)
    t.start()
    try:
        wait_for(lambda: "llm.load" in fake_llm.log[1:] or fake_llm.log.count("llm.load") >= 2)
        assert client.post(f"/api/chats/{chat['id']}/stop").json() == {"stopped": True}
        # sofort wieder frei: kein 409 „Qwen fasst diesen Chat gerade zusammen.“
        fake_llm.script = ["Gut"]
        r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "Doch nicht"})
        assert r.status_code == 200, r.text
    finally:
        gate.set()
        t.join(5)
    assert result["events"][-1][0] == "done" and result["events"][-1][1]["chat"] is None


# ---- Platz für Dokumente: ganzes Antwortbudget samt Grundanweisung ----------------------------
def upload(client, name, data):
    return client.post(f"/api/dokumente?name={name}", content=data,
                       headers={"Content-Type": "application/octet-stream"})


@pytest.mark.parametrize("thinking", [False, True])
def test_documents_check_reserves_the_whole_answer_budget(client, fake_llm, monkeypatch, thinking):
    from studio_server import assistant

    # ≈ 12k Token Dokument; früher reichten 20k (Reserve 4096), jetzt fehlen 8k bzw. 16k Antwort
    monkeypatch.setattr(assistant, "CONTEXT_LIMIT", 20000)
    meta = upload(client, "lang.txt", ("Wort " * 7680).encode()).json()
    chat = client.post("/api/chats").json()
    r = client.post(f"/api/chats/{chat['id']}/messages",
                    json={"content": "Und?", "documents": [meta["id"]], "thinking": thinking})
    assert r.status_code == 409 and "neuen Chat" in r.json()["detail"]
    monkeypatch.setattr(assistant, "CONTEXT_LIMIT", 40000)
    events = send(client, chat["id"], "Und?", documents=[meta["id"]], thinking=thinking)
    assert events[-1][0] == "done"


def test_documents_check_counts_notes_when_nothing_is_measured(client, fake_llm, monkeypatch):
    from studio_server import assistant

    meta = upload(client, "kurz.txt", ("Wort " * 3000).encode()).json()  # ≈ 4,7k Token
    monkeypatch.setattr(assistant, "CONTEXT_LIMIT", 16000)
    chat = client.post("/api/chats").json()
    # ohne Notizen passt es (16k - 8k - 1k - Grundanweisung > 4,7k) …
    for i in range(20):
        assert client.post("/api/notizen", json={"text": f"Notiz {i}: " + "x" * 480}).status_code in (200, 201)
    # … mit ≈ 3k Token Notizen nicht mehr
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "Und?", "documents": [meta["id"]]})
    assert r.status_code == 409


# ---- Helfer-Modell: frisch gemessener Speicher ------------------------------------------------
def test_title_gate_measures_memory_fresh(make_app, settings):
    readings = {"value": {"available": 20 * 1024**3, "total": 32 * 1024**3, "pressure": "normal"}}
    calls = []

    def reader():
        calls.append(1)
        return dict(readings["value"])

    app = make_app(helper_backend=FakeHelper(), betrieb=quiet_betrieb(settings.home, memory_reader=reader))
    studio = app.state.studio
    assert studio._title_gate() is None
    n = len(calls)
    readings["value"] = {"available": HELPER_MEMORY_BYTES - 1, "total": 32 * 1024**3, "pressure": "normal"}
    assert studio._title_gate() == "Zu wenig Arbeitsspeicher frei"
    assert len(calls) == n + 1  # nicht der Wert aus der 30-s-Abfrage
    # Titel sind Kür: neben geladenem Qwen3.6 (~6–8 GB frei) wartet der Titel (Smoke-Test 16.12.)
    readings["value"] = {"available": TITLE_MEMORY_BYTES - 1, "total": 32 * 1024**3, "pressure": "normal"}
    assert studio._title_gate() == "Zu wenig Arbeitsspeicher frei"
    readings["value"] = {"available": TITLE_MEMORY_BYTES, "total": 32 * 1024**3, "pressure": "normal"}
    assert studio._title_gate() is None
    readings["value"] = {"available": 20 * 1024**3, "total": 32 * 1024**3, "pressure": "erhoeht"}
    assert studio._title_gate() == "Speicherdruck erhöht"
    readings["value"] = {"available": 20 * 1024**3, "total": 32 * 1024**3, "pressure": "kritisch"}
    assert studio._title_gate() == "Speicherdruck kritisch"
    readings["value"] = {"available": None, "total": None, "pressure": None}
    assert studio._title_gate() == "Arbeitsspeicher nicht messbar"


def test_title_gate_without_reader_keeps_unknown_memory_open(make_app):
    app = make_app(helper_backend=FakeHelper())  # quiet_betrieb: kein Messer (Tests)
    assert app.state.studio._title_gate() is None


# ---- Grundanweisung nur für den Besitzer lesbar ------------------------------------------------
def test_system_prompt_file_is_private(tmp_path):
    path = tmp_path / "daten" / "grundanweisung.md"
    store = SystemPromptStore(path)
    store.ensure()
    assert path.stat().st_mode & 0o777 == 0o600
    store.write("Ich heiße Test und wohne in Hamburg.")
    assert path.stat().st_mode & 0o777 == 0o600
    assert "Hamburg" in path.read_text()
    # ältere Datei mit 0644 wird beim Start privat
    path.chmod(0o644)
    store.ensure()
    assert path.stat().st_mode & 0o777 == 0o600
    assert not list(path.parent.glob(".*tmp"))


# ---- Dokument-Ablage: Aufräumen ohne Neustart --------------------------------------------------
def test_stale_staging_is_pruned_without_restart(make_app, settings):
    app = make_app()
    studio = app.state.studio
    with open_client(app) as client:
        meta = upload(client, "a.txt", b"Hallo").json()
        path = settings.daten_dir / "dokumente" / f"{meta['id']}.json"
        assert path.exists()
        assert studio.prune_documents() == 0
        assert studio.prune_documents(now=time.time() + dokumente.STAGING_MAX_AGE + 60) == 1
        assert not path.exists()

        # jedes Hochladen räumt vorher kurz auf
        meta = upload(client, "b.txt", b"Hallo").json()
        old = settings.daten_dir / "dokumente" / f"{meta['id']}.json"
        stamp = time.time() - dokumente.STAGING_MAX_AGE - 10
        os.utime(old, (stamp, stamp))
        upload(client, "c.txt", b"Hallo")
        assert not old.exists()
    assert "studio-dokumente" in studio.health


# ---- PDF-Leser im eigenen Prozess ---------------------------------------------------------------
def test_pdf_extraction_runs_in_a_child_process_and_is_killed_on_timeout(monkeypatch):
    procs = []
    real = asyncio.create_subprocess_exec

    async def spy(*args, **kw):
        proc = await real(*args, **kw)
        procs.append(proc)
        return proc

    monkeypatch.setattr(asyncio, "create_subprocess_exec", spy)
    pdf = make_pdf(["Mietvertrag", "Die Kaution beträgt 1.500 €."])

    doc = asyncio.run(extract_isolated("Mietvertrag.pdf", pdf))
    assert doc["kind"] == "pdf" and doc["page_count"] == 2 and "Kaution" in doc["pages"][1]["text"]
    assert len(procs) == 1 and procs[0].returncode == 0

    with pytest.raises(DocumentError) as err:
        asyncio.run(extract_isolated("Mietvertrag.pdf", pdf, timeout=0.001))
    assert err.value.status == 422 and "zu lange" in err.value.detail
    # der Kindprozess ist beendet, er rechnet nicht im Hintergrund weiter
    assert procs[-1].returncode is not None


def test_pdf_errors_from_the_child_keep_their_german_reason():
    with pytest.raises(DocumentError) as err:
        asyncio.run(extract_isolated("x.pdf", b"%PDF-1.4\nkaputt"))
    assert err.value.status == 422 and "PDF" in err.value.detail
    with pytest.raises(DocumentError) as err:
        asyncio.run(extract_isolated("geheim.pdf", make_pdf(["Geheim"], encrypt=True)))
    assert "Passwort" in err.value.detail


def test_upload_timeout_leaves_nothing_in_the_staging(make_app, settings, monkeypatch):
    from studio_server import app as app_module

    monkeypatch.setattr(app_module, "EXTRACT_TIMEOUT", 0.001)
    app = make_app()
    with open_client(app) as client:
        r = upload(client, "a.pdf", make_pdf(["Seite eins"]))
        assert r.status_code == 422 and "zu lange" in r.json()["detail"]
    staging = settings.daten_dir / "dokumente"
    assert not staging.exists() or not list(staging.glob("*.json"))


def test_document_store_save_writes_private_file(tmp_path):
    store = DocumentStore(tmp_path / "d")
    doc = store.save(dokumente.extract("a.md", b"# Titel"))
    path = tmp_path / "d" / f"{doc['id']}.json"
    assert path.stat().st_mode & 0o777 == 0o600 and store.get(doc["id"])["name"] == "a.md"
