# ruff: noqa: F811 - Fixtures aus test_wissen_leerlauf werden importiert und als Argumente benutzt
"""Paket „Wissen“, Review-Korrekturen: Index-Rennen, Speicherregel vor Qwen, Bildmodell-Fehlstarts,
Chat-Bilder ohne Chat, Pfadregeln ohne Groß/klein, Wärme der Leerlauf-Arbeit, Index im Speicher –
alles mit Fakes, kein echtes Modell."""

from __future__ import annotations

import asyncio
import os
import time

import numpy as np
import pytest

from studio_server.beschreiben import LOAD_FAILED_REASON, LOAD_FAILURES_MAX
from studio_server.wissen import (
    DATALESS_REASON,
    EMBED_BATCH,
    Folders,
    WissenError,
    WissenIndex,
    _within,
    chunk_text,
)

from conftest import read_sse
from test_wissen import FakeVisionLLM, png_bytes, upload_image
from test_wissen_leerlauf import (  # noqa: F401 - Fixtures (knowledge_home, wissen_app, low_threshold)
    FakeEmbedder,
    FakeSeher,
    add_image,
    idle,
    knowledge_home,
    low_threshold,
    open_client,
    run_until,
    wissen_app,
)

GB = 1024**3


# ---- Ordner-Index: Rennen mit „Neu durchsehen“ und Entfernen --------------------------------------
def _long_folder(home, n=2):
    for i in range(n):
        (home / "Dokumente" / f"lang{i}.md").write_text("\n\n".join(f"Absatz {j} über Miete." for j in range(400)), encoding="utf-8")


def test_rescan_while_a_file_is_embedded_does_not_crash(wissen_app, knowledge_home):
    _long_folder(knowledge_home)
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    wissen_app.emb.delay = 0.02

    async def main():
        idle(studio)
        await studio.wissen.step()  # Ordner durchsehen
        while studio.wissen.todo and not studio.wissen.todo[0]["name"].startswith("lang"):
            await studio.wissen.step()
        task = asyncio.create_task(studio.wissen.step())
        await asyncio.sleep(0.05)
        studio.wissen.wake(rescan=True)  # „Neu durchsehen“ mitten im Einbetten
        return await asyncio.wait_for(task, 10)

    assert asyncio.run(main()) == 0.0  # früher: AttributeError 'NoneType' object has no attribute 'pop'
    # die nächste Runde sieht neu durch
    run_until(studio, "fertig", steps=40)
    assert studio.wissen.index.stats()["errors"] == 0


def test_removed_folder_does_not_come_back_from_a_running_step(wissen_app, knowledge_home):
    _long_folder(knowledge_home, 1)
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    folder = studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    wissen_app.emb.delay = 0.02

    async def main():
        idle(studio)
        await studio.wissen.step()
        while studio.wissen.todo and not studio.wissen.todo[0]["name"].startswith("lang"):
            await studio.wissen.step()
        task = asyncio.create_task(studio.wissen.step())
        await asyncio.sleep(0.05)
        assert studio.wissen.remove_folder(folder["id"])
        await asyncio.wait_for(task, 10)

    asyncio.run(main())
    assert not any(e.get("ordner") == folder["id"] for e in studio.wissen.index.snapshot().values())
    assert list((studio.settings.daten_dir / "wissen" / "index").glob("*.json")) == []


def test_stopped_file_resumes_where_it_stopped(wissen_app, knowledge_home):
    (knowledge_home / "Dokumente" / "lang.md").write_text("\n\n".join(f"Absatz {j} " + "Miete " * 140 for j in range(200)), encoding="utf-8")
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    emb = wissen_app.emb
    emb.delay = 0.05

    async def main():
        idle(studio)
        await studio.wissen.step()
        while studio.wissen.todo and studio.wissen.todo[0]["name"] != "lang.md":
            await studio.wissen.step()
        emb.calls.clear()
        task = asyncio.create_task(studio.wissen.step())
        await asyncio.sleep(0.3)
        with studio.llm.in_use():
            await asyncio.wait_for(task, 10)
        first = len(emb.calls)
        assert studio.wissen.todo[0]["name"] == "lang.md" and "_progress" in studio.wissen.todo[0]
        emb.delay = 0.0
        idle(studio)
        await studio.wissen.step()
        return first, len(emb.calls)

    first, total = asyncio.run(main())
    chunks = [e for e in studio.wissen.index.snapshot().values() if e["name"] == "lang.md"][0]["n_chunks"]
    batches = -(-chunks // EMBED_BATCH)
    # nach dem Stopp nicht von vorn: insgesamt genau so viele Stapel wie die Datei hat
    assert 0 < first < batches and total == batches


# ---- Index im Speicher -----------------------------------------------------------------------------
def test_index_keeps_no_texts_or_vectors_until_a_search(tmp_path):
    index = WissenIndex(tmp_path / "index")
    vecs = np.eye(4, 8, dtype=np.float32)
    meta = {"name": "a.md", "rel": "D/a.md", "pfad": "/x/a.md", "ordner": "o-1",
            "chunks": [{"text": f"Text {i}", "seite": None, "zeile": i + 1} for i in range(4)]}
    index.put("a" * 24, meta, vecs)
    head = index.snapshot()["a" * 24]
    assert "chunks" not in head and head["n_chunks"] == 4
    assert index._matrix is None
    hits = index.top(np.eye(1, 8, 2, dtype=np.float32)[0], k=2, min_score=0.5)
    assert [h["text"] for h in hits] == ["Text 2"] and hits[0]["zeile"] == 3
    mat, keys, rows = index._matrix
    assert mat.dtype == np.float16 and mat.shape == (4, 8) and keys == ["a" * 24] * 4
    index.put("b" * 24, {**meta, "name": "b.md"}, vecs)
    assert index._matrix is None  # wird bei der nächsten Suche neu gelesen
    # neu eingelesen: dieselben Kopfdaten
    again = WissenIndex(tmp_path / "index")
    assert again.stats() == {"files": 0, "chunks": 0, "errors": 0}  # noch nicht geladen
    again.ensure_loaded()
    assert again.stats()["chunks"] == 8
    # halb geschriebene Vektordatei eines Absturzes
    (tmp_path / "index" / f".{'c' * 24}.dead.npy").write_bytes(b"x")
    assert again.clean_partial() == 1


def test_chunk_lines_are_counted_quickly():
    text = "\n\n".join(f"Zeile {i}" for i in range(120_000))  # ~1 Mio. Zeichen kurzer Absätze
    started = time.monotonic()
    chunks = chunk_text(text, None, track_lines=True)
    assert time.monotonic() - started < 2.0
    assert chunks[0]["zeile"] == 1 and chunks[1]["zeile"] == 1 + 2 * chunks[0]["text"].count("\n\n") + 2


def test_icloud_placeholders_and_big_files_are_not_read(wissen_app, knowledge_home, monkeypatch):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    import studio_server.wissen as w

    read = []
    monkeypatch.setattr(w, "read_file", lambda *a: read.append(a) or [])
    base = {"pfad": str(knowledge_home / "Dokumente" / "x.txt"), "name": "x.txt", "rel": "Dokumente/x.txt", "ordner": "o-00000000",
            "kind": "text", "mtime_ns": 1, "size": 10}
    assert asyncio.run(studio.wissen.index_file({**base, "key": "d" * 24, "dataless": True}))
    assert asyncio.run(studio.wissen.index_file({**base, "key": "e" * 24, "size": 6 * 1024 * 1024}))
    entries = studio.wissen.index.snapshot()
    assert entries["d" * 24]["fehler"] == DATALESS_REASON and entries["d" * 24]["dataless"] is True
    assert entries["e" * 24]["fehler"].startswith("zu groß")
    assert read == []


# ---- Pfadregeln ohne Groß/klein ------------------------------------------------------------------------
def test_folder_rules_ignore_case(tmp_path, knowledge_home):
    studio_home = knowledge_home / "Projekte" / "studio"
    (studio_home / "daten").mkdir(parents=True)
    (knowledge_home / "Library" / "Caches").mkdir(parents=True)
    (knowledge_home / ".ssh" / "keys").mkdir(parents=True)
    f = Folders(tmp_path / "ordner.json", knowledge_home, [studio_home / "daten"])
    assert _within(knowledge_home / "library" / "Caches", knowledge_home / "Library")
    assert not _within(knowledge_home / "Librarything", knowledge_home / "Library")
    case_insensitive = (knowledge_home / "library").exists()
    for raw in (knowledge_home / "library" / "Caches", knowledge_home / "projekte" / "studio" / "DATEN"):
        with pytest.raises(WissenError) as err:
            f.check(str(raw))
        # auf einem Mac (APFS ohne Groß/klein) gibt es den Ordner: dann greift die Regel
        assert err.value.status == (422 if case_insensitive else 404)
    for raw in (knowledge_home / ".ssh", knowledge_home / "Library", knowledge_home / "Library" / "Caches", studio_home / "daten"):
        with pytest.raises(WissenError):
            f.browse(str(raw))
    # iCloud Drive bleibt erreichbar, „hoch“ führt zum Benutzerordner
    cloud = knowledge_home / "Library" / "Mobile Documents" / "com~apple~CloudDocs"
    cloud.mkdir(parents=True)
    listing = f.browse(str(cloud))
    assert listing["anzeige"] == "~/iCloud Drive" and listing["eltern"] == str(knowledge_home.resolve())


# ---- Bildbeschreibung: Fehlstart des Modells ist kein Fehler des Bildes -----------------------------------
class BrokenSeher(FakeSeher):
    def __init__(self):
        super().__init__()
        self.loads = 0

    def load(self):
        self.loads += 1
        raise RuntimeError("mlx-vlm kann das Modell nicht laden")


def test_describer_backs_off_when_the_model_does_not_start(wissen_app):
    seher = BrokenSeher()
    app = wissen_app(start_workers=False, seher_backend=seher)
    studio = app.state.studio
    images = [add_image(studio) for _ in range(5)]

    async def main():
        idle(studio)
        pauses = []
        for _ in range(6):
            pauses.append(await studio.describer.step())
        return pauses

    pauses = asyncio.run(main())
    assert seher.loads == LOAD_FAILURES_MAX  # nicht 2 je Bild
    assert pauses[0] < pauses[1] and pauses[LOAD_FAILURES_MAX - 1] is None
    assert studio.describer.state == "fehlt" and studio.describer.reason == LOAD_FAILED_REASON
    assert studio.describer.failures == {}  # kein Bild ausgelassen
    assert all("beschreibung" not in studio.images.get(i["id"]) for i in images)


def test_finished_with_skipped_images_says_so(wissen_app):
    app = wissen_app(start_workers=False, seher_backend=FakeSeher(answer="Weiß ich nicht."))
    studio = app.state.studio
    add_image(studio)

    async def main():
        idle(studio)
        for _ in range(3):
            await studio.describer.step()

    asyncio.run(main())
    assert studio.describer.state == "fertig" and studio.describer.reason == "1 Bild ließ sich nicht beschreiben"


class LateStopSeher(FakeSeher):
    """Die Antwort ist fertig, dann kommt der Stopp (z. B. ein Chat in derselben halben Sekunde)."""

    def stream(self, messages, max_tokens, on_delta, stop=None):
        result = super().stream(messages, max_tokens, on_delta, stop)
        if stop is not None:
            stop.set()
        return result


def test_finished_description_survives_a_late_stop(wissen_app):
    app = wissen_app(start_workers=False, seher_backend=LateStopSeher())
    studio = app.state.studio
    img = add_image(studio)

    async def main():
        idle(studio)
        await studio.describer.step()

    asyncio.run(main())
    assert studio.images.get(img["id"])["beschreibung"].startswith("Ein Leuchtturm")


def test_leftover_describe_copies_are_removed_at_start(wissen_app, settings):
    work = settings.daten_dir / "leerlauf"
    work.mkdir(parents=True, exist_ok=True)
    (work / "beschreiben-abc123.jpg").write_bytes(b"jpeg")
    wissen_app(start_workers=False)
    assert not (work / "beschreiben-abc123.jpg").exists()


# ---- Wärme ----------------------------------------------------------------------------------------------
def test_idle_work_waits_for_the_cooldown_and_rests_after_a_minute(wissen_app):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    gate = studio.idle_gate
    idle(studio)
    assert gate.reason() is None
    studio.betrieb.cooldown_seconds = 180.0
    studio.betrieb.engine_finished()
    assert gate.busy_reason() == "Abkühlpause nach dem Render"
    studio.betrieb.last_engine_end = studio.betrieb.clock() - 200
    idle(studio)
    assert gate.reason() is None
    gate.worked(30)
    assert gate.reason() is None
    gate.worked(31)
    assert gate.reason() == "Kurze Abkühlpause"
    gate._rest_until = 0.0
    assert gate.reason() is None


# ---- Speicherregel: kleine Modelle gehen, bevor Qwen lädt ------------------------------------------------
class LoggingSeher(FakeSeher):
    def __init__(self, log):
        super().__init__()
        self.log = log

    def unload(self):
        if self._loaded:
            self.log.append("seher.unload")
        super().unload()


class LoggingEmbedder(FakeEmbedder):
    def __init__(self, log):
        super().__init__()
        self.log = log

    def unload(self):
        if self._loaded:
            self.log.append("einbettung.unload")
        super().unload()


def test_small_models_unload_before_qwen_loads(make_app, log, knowledge_home):
    seher, emb = LoggingSeher(log), LoggingEmbedder(log)
    app = make_app(seher_backend=seher, embed_backend=emb, wissen_root=knowledge_home)
    seher._loaded = True
    emb._loaded = True
    with open_client(app) as c:
        chat = c.post("/api/chats", json={}).json()
        with c.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo"}) as r:
            assert read_sse(r)[-1][0] == "done"
    i = log.index("llm.load")
    assert "seher.unload" in log[:i] and "einbettung.unload" in log[:i]


def test_dictation_and_search_free_idle_models_when_memory_is_short(wissen_app, knowledge_home, settings):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    run_until(studio, "fertig")
    studio.einbettung.backend.unload()
    wissen_app.seher._loaded = True  # die Bildbeschreibung hält ihr Modell noch
    studio.betrieb.memory_reader = lambda: {
        "available": (2 if wissen_app.seher.loaded else 20) * GB, "total": 32 * GB, "pressure": "normal"
    }
    found, note = asyncio.run(studio.find_knowledge("Kaltmiete"))
    assert note is None and found and not wissen_app.seher.loaded


def test_text_chat_in_vision_mode_reloads_text_for_long_chats(make_app, settings, log, fake_engine):
    from studio_server.app import create_app
    from studio_server.betrieb import KeepAwake

    from conftest import quiet_betrieb

    llm = FakeVisionLLM(log)
    app = create_app(settings, llm_backend=llm, engine=fake_engine.make(settings.arbeit_dir), betrieb=quiet_betrieb(settings.home),
                     keep_awake=KeepAwake(enabled=False), seher_backend=None, embed_backend=None, helper_backend=None)
    with open_client(app) as c:
        img = upload_image(c, png_bytes()).json()
        a = c.post("/api/chats").json()
        with c.stream("POST", f"/api/chats/{a['id']}/messages", json={"content": "Was siehst du?", "images": [img["id"]]}) as r:
            read_sse(r)
        assert llm.mode == "vision"
        b = c.post("/api/chats").json()
        # kurzer Text-Chat: bleibt im Bildmodus (Umladen lohnt nicht)
        with c.stream("POST", f"/api/chats/{b['id']}/messages", json={"content": "Kurz?"}) as r:
            read_sse(r)
        assert llm.mode == "vision"
        # langer Verlauf: zurück auf mlx-lm mit Prompt-Cache
        with c.stream("POST", f"/api/chats/{b['id']}/messages", json={"content": "Lang " * 3000}) as r:
            assert read_sse(r)[-1][0] == "done"
        assert llm.mode == "text" and "cache" in llm.calls[-1]
        assert log[-3:] == ["llm.unload", "llm.load", "llm.generate"]


# ---- Chat-Bilder: nicht gesendet bei Fehlern, weg ohne Chat ------------------------------------------------
def test_images_of_a_refused_message_stay_removable(make_app, settings, log, fake_engine):
    from studio_server.app import create_app
    from studio_server.betrieb import KeepAwake

    from conftest import quiet_betrieb

    llm = FakeVisionLLM(log)
    app = create_app(settings, llm_backend=llm, engine=fake_engine.make(settings.arbeit_dir), betrieb=quiet_betrieb(settings.home),
                     keep_awake=KeepAwake(enabled=False), seher_backend=None, embed_backend=None)
    studio = app.state.studio
    with open_client(app) as c:
        img = upload_image(c, png_bytes()).json()
        chat = c.post("/api/chats").json()
        # Kontext voll: 409, die Nachricht entsteht nicht
        studio.chats.append(chat["id"], {"role": "user", "content": "x"})
        studio.chats.append(chat["id"], {"role": "assistant", "content": "y", "stats": {"context_tokens": 10**6}})
        r = c.post(f"/api/chats/{chat['id']}/messages", json={"content": "Und?", "images": [img["id"]]})
        assert r.status_code == 409
        assert studio.chat_images.get(img["id"])["sent"] is False
        assert c.delete(f"/api/chatbilder/{img['id']}").status_code == 204
        assert c.post("/api/chats/gibtsnicht/messages", json={"content": "x"}).status_code == 404


def test_sent_images_go_when_no_chat_shows_them(make_app, settings, log, fake_engine):
    from studio_server.app import create_app
    from studio_server.betrieb import KeepAwake

    from conftest import quiet_betrieb

    llm = FakeVisionLLM(log)
    app = create_app(settings, llm_backend=llm, engine=fake_engine.make(settings.arbeit_dir), betrieb=quiet_betrieb(settings.home),
                     keep_awake=KeepAwake(enabled=False), seher_backend=None, embed_backend=None)
    studio = app.state.studio
    folder = settings.daten_dir / "chatbilder"
    with open_client(app) as c:
        img = upload_image(c, png_bytes()).json()
        chat = c.post("/api/chats").json()
        with c.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Was?", "images": [img["id"]]}) as r:
            read_sse(r)
        later = time.time() + 7200
        assert studio.prune_chat_images(now=later) == 0  # der Chat zeigt es
        assert c.delete(f"/api/chats/{chat['id']}").status_code == 204
        assert studio.prune_chat_images(now=later) == 0  # im Papierkorb der Chats: bleibt
        for path in settings.chats_trash_dir.glob("*.json"):
            os.unlink(path)  # Papierkorb geleert
        assert studio.prune_chat_images(now=time.time()) == 0  # gerade erst gesendet: noch nicht
        assert studio.prune_chat_images(now=later) == 1
    assert not (folder / f"{img['id']}.jpg").exists() and not (folder / f"{img['id']}.json").exists()


def test_render_retries_freeing_small_models(make_app, settings):
    """Ein Modell, das beim ersten Versuch noch beschäftigt war, geht beim nächsten (jede Runde)."""
    from studio_server.jobs import JobManager

    calls = []

    async def free():
        calls.append(1)
        return len(calls) >= 3

    app = make_app(start_workers=False)
    jobs: JobManager = app.state.studio.jobs
    jobs.free_small_models = free
    readings = iter([("speicher", "knapp")] * 3 + [None])
    jobs.ops.memory_gate = lambda preset: next(readings)
    jobs.ops.memory_poll = 0.01

    class _Run:
        cancel = asyncio.Event()

    job = {"id": "j1", "sheet": "B-0001", "preset": "entwurf", "state": "laeuft"}
    jobs._cancelled_now = lambda job, run: False  # type: ignore[method-assign]
    assert asyncio.run(jobs._preflight(job, _Run())) is None
    assert len(calls) == 3
