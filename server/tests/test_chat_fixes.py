"""Fixes from the review of the chat package: prompt cache after stop, stop while
summarizing, room for documents, memory check of the helper model, permissions of the
base instruction, cleanup of the document storage and the cancellable PDF reader."""

from __future__ import annotations

import asyncio
import json
import os
import threading
import time

import pytest
from fastapi.testclient import TestClient

from studio_server import documents
from studio_server.chat_context import SystemPromptStore
from studio_server.documents import DocumentError, DocumentStore, extract_isolated
from studio_server.helper import HELPER_MEMORY_BYTES, TITLE_MEMORY_BYTES

from conftest import quiet_betrieb, read_sse, wait_for, mode_is
from test_chat_basics import FakeHelper
from test_chat_html import png_bytes
from test_chat_search_documents import make_pdf


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


def send(client, chat_id, content, **extra):
    with client.stream("POST", f"/api/chats/{chat_id}/messages", json={"content": content, **extra}) as r:
        assert r.status_code == 200, r.read()
        return read_sse(r)


# ---- Prompt cache after "Stop" ----------------------------------------------------------------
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
    # The backend may have seen more tokens than were stored: no commit
    assert fake_llm.commits == commits_before

    # without a stop it is committed as usual
    fake_llm.token_delay = 0.0
    fake_llm.script = ["Ok"]
    send(client, chat["id"], "Weiter")
    assert len(fake_llm.commits) == len(commits_before) + 1


# ---- Stop summarizing while Qwen loads ------------------------------------------------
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
        # free again at once: no 409 "Dieser Chat wird gerade zusammengefasst."
        fake_llm.script = ["Gut"]
        r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "Doch nicht"})
        assert r.status_code == 200, r.text
    finally:
        gate.set()
        t.join(5)
    assert result["events"][-1][0] == "done" and result["events"][-1][1]["chat"] is None


# ---- Room for documents: the whole answer budget including the base instruction ----------------------------
def upload(client, name, data):
    return client.post(f"/api/dokumente?name={name}", content=data,
                       headers={"Content-Type": "application/octet-stream"})


@pytest.mark.parametrize("thinking", [False, True])
def test_documents_check_reserves_the_whole_answer_budget(client, fake_llm, monkeypatch, thinking):
    from studio_server import assistant

    # ≈ 12k token document; 20k used to be enough (reserve 4096), now 8k or 16k for the answer are missing.
    # Without thinking the question gets the part of the document there is room for, with it not even that fits.
    monkeypatch.setattr(assistant, "CONTEXT_LIMIT", 20000)
    meta = upload(client, "lang.txt", ("Wort " * 7680).encode()).json()
    chat = client.post("/api/chats").json()
    r = client.post(f"/api/chats/{chat['id']}/messages",
                    json={"content": "Und?", "documents": [meta["id"]], "thinking": thinking})
    if thinking:
        assert r.status_code == 409 and "Anhänge" in r.json()["detail"] and "neuen Chat" not in r.json()["detail"]
        monkeypatch.setattr(assistant, "CONTEXT_LIMIT", 40000)
        events = send(client, chat["id"], "Und?", documents=[meta["id"]], thinking=thinking)
        assert events[-1][0] == "done"
    else:
        assert r.status_code == 200, r.text
        sent = client.get(f"/api/chats/{chat['id']}").json()["messages"][0]["documents"][0]
        budget = assistant.max_tokens_for("off") + assistant.DOCS_RESERVE_TOKENS
        assert 4_000 < sent["tokens"] < 20000 - budget and sent["chars"] < sent["chars_total"] and sent["by_question"]


def test_documents_check_counts_notes_when_nothing_is_measured(client, fake_llm, monkeypatch):
    from studio_server import assistant

    meta = upload(client, "kurz.txt", ("Wort " * 3000).encode()).json()  # ≈ 4,7k Token
    monkeypatch.setattr(assistant, "CONTEXT_LIMIT", 16000)
    chat = client.post("/api/chats").json()
    # without notes it fits (16k - 8k - 1k - base instruction > 4.7k) …
    for i in range(20):
        assert client.post("/api/notizen", json={"text": f"Notiz {i}: " + "x" * 480}).status_code in (200, 201)
    # … with ≈ 3k tokens of notes no longer
    r = client.post(f"/api/chats/{chat['id']}/messages", json={"content": "Und?", "documents": [meta["id"]]})
    assert r.status_code == 409


# ---- Helper model: freshly measured memory ------------------------------------------------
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
    assert len(calls) == n + 1  # not the value from the 30 s poll
    # Titles are optional: next to a loaded Qwen3.6 (~6–8 GB free) the title waits (smoke test 12-16)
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
    app = make_app(helper_backend=FakeHelper())  # quiet_betrieb: no meter (tests)
    assert app.state.studio._title_gate() is None


# ---- Base instruction readable only by the owner ------------------------------------------------
def test_system_prompt_file_is_private(tmp_path):
    path = tmp_path / "daten" / "grundanweisung.md"
    store = SystemPromptStore(path)
    store.ensure()
    assert mode_is(path, 0o600)
    store.write("Ich heiße Test und wohne in Hamburg.")
    assert mode_is(path, 0o600)
    assert "Hamburg" in path.read_text()
    # an older file with 0644 becomes private at startup
    path.chmod(0o644)
    store.ensure()
    assert mode_is(path, 0o600)
    assert not list(path.parent.glob(".*tmp"))


# ---- Document storage: cleanup without a restart --------------------------------------------------
def test_stale_staging_is_pruned_without_restart(make_app, settings):
    app = make_app()
    studio = app.state.studio
    with open_client(app) as client:
        meta = upload(client, "a.txt", b"Hallo").json()
        path = settings.daten_dir / "dokumente" / f"{meta['id']}.json"
        assert path.exists()
        assert studio.prune_documents() == 0
        assert studio.prune_documents(now=time.time() + documents.STAGING_MAX_AGE + 60) == 1
        assert not path.exists()

        # every upload cleans up briefly first
        meta = upload(client, "b.txt", b"Hallo").json()
        old = settings.daten_dir / "dokumente" / f"{meta['id']}.json"
        stamp = time.time() - documents.STAGING_MAX_AGE - 10
        os.utime(old, (stamp, stamp))
        upload(client, "c.txt", b"Hallo")
        assert not old.exists()
    assert "studio-dokumente" in studio.health


def test_files_of_an_unsent_message_are_not_cleaned_up(make_app, settings):
    app = make_app()
    studio = app.state.studio
    with open_client(app) as client:
        kept, left = (upload(client, name, b"Hallo").json() for name in ("a.txt", "b.txt"))
        shown, loose = (studio.chat_images.save(png_bytes((80, 80)), name) for name in ("a.png", "b.png"))
        state = client.get("/api/workspace/state").json()
        drafts = {"studio.text.files.documents.chat.new": json.dumps([kept]),
                  "studio.text.files.images.chat.abc": json.dumps([{"id": shown["id"]}]),
                  "studio.text.files.images.chat.odd": "no list", "studio.text.chat.new": left["id"]}
        assert client.put("/api/workspace/state", json={"id": state["id"], "values": drafts}).status_code == 200
        later = time.time() + 40 * 24 * 3600
        assert studio.prune_documents(now=later) == 1 and studio.prune_chat_images(now=later) == 1
        assert studio.documents._path(kept["id"]).exists() and not studio.documents._path(left["id"]).exists()
        assert studio.chat_images.get(shown["id"]) and studio.chat_images.get(loose["id"]) is None
        # sent or taken off again: nothing names them any more
        client.put("/api/workspace/state", json={"id": state["id"], "values": dict.fromkeys(drafts)})
        assert studio.prune_documents(now=later) == 1 and studio.prune_chat_images(now=later) == 1


def test_the_reason_of_a_failed_answer_survives_a_reload(client, fake_llm):
    chat = client.post("/api/chats").json()["id"]

    def last():
        return client.get(f"/api/chats/{chat}").json()["messages"][-1]
    fake_llm.fail_load = RuntimeError("Metal: out of memory")
    detail = send(client, chat, "Frage")[-1][1]["detail"]
    assert last()["role"] == "user" and last()["answer_error"] == detail
    # it says nothing about the next try
    fake_llm.fail_load = None
    with client.stream("POST", f"/api/chats/{chat}/regenerate", json={}) as r:
        assert read_sse(r)[-1][0] == "done"
    messages = client.get(f"/api/chats/{chat}").json()["messages"]
    assert [m["role"] for m in messages] == ["user", "assistant"] and "answer_error" not in messages[0]


# ---- PDF reader in its own process ---------------------------------------------------------------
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
    # the child process has ended, it does not keep computing in the background
    assert procs[-1].returncode is not None


def test_pdf_errors_from_the_child_keep_their_german_reason():
    with pytest.raises(DocumentError) as err:
        asyncio.run(extract_isolated("x.pdf", b"%PDF-1.4\nkaputt"))
    assert err.value.status == 422 and "PDF" in err.value.detail
    with pytest.raises(DocumentError) as err:
        asyncio.run(extract_isolated("geheim.pdf", make_pdf(["Geheim"], encrypt=True)))
    assert "Passwort" in err.value.detail


def test_pdf_child_writes_utf8_whatever_the_locale():
    """The child runs with -I (PYTHONUTF8 ignored); on Windows stdout would be cp1252.

    A Latin-1 locale stands in for that: the JSON must still be UTF-8 bytes.
    """
    import json
    import subprocess
    import sys

    env = {k: v for k, v in os.environ.items() if not k.startswith("LC_") and k not in ("LANG", "PYTHONUTF8", "PYTHONIOENCODING")}
    env.update({"LC_ALL": "de_DE.ISO8859-1", "LANG": "de_DE.ISO8859-1"})
    pdf = make_pdf(["Kaution: 1.500 € fällig"])
    for data in (b'{"name": "x.pdf"}\n%PDF-1.4 kaputt', b'{"name": "m.pdf"}\n' + pdf):
        out = subprocess.run(
            [sys.executable, "-I", "-m", "studio_server.documents", "20", "1000", "de"],
            input=data, capture_output=True, env=env, timeout=60, check=True,
        ).stdout
        payload = json.loads(out.decode("utf-8"))
        if "error" in payload:
            assert "ließ" in payload["error"]["detail"]
        else:
            assert "fällig" in payload["doc"]["pages"][0]["text"]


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
    doc = store.save(documents.extract("a.md", b"# Titel"))
    path = tmp_path / "d" / f"{doc['id']}.json"
    assert mode_is(path, 0o600) and store.get(doc["id"])["name"] == "a.md"
