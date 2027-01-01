"""Package "Knowledge", part two: image descriptions while idle, knowledge from own folders (RAG),
discussing an image in the chat and image critique - all with fakes, no real model."""

from __future__ import annotations

import asyncio
import io
import json
import os
import re
import time
import zlib
from pathlib import Path

import numpy as np
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from PIL import Image
from pypdf import PdfWriter

from studio_server import i18n, knowledge, onnx_vision, platform_support, workflows
from studio_server.describe import parse_description
from studio_server.knowledge import (
    CHUNK_MAX,
    Folders,
    WissenError,
    chunk_text,
    render_passages,
)
from studio_server.workbench import Holder

from conftest import quiet_betrieb, read_sse, mode_is

GB = 1024**3


def png_bytes(size=(320, 240), color=(30, 120, 200)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, "PNG")
    return buf.getvalue()


def open_client(app):
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


# ---- Fakes ---------------------------------------------------------------------------------------
class FakeSeher:
    """Helper with an image encoder: answers with JSON; remembers what it has seen."""

    def __init__(self, answer=None, pieces: int = 1, delay: float = 0.0):
        self.answer = answer or json.dumps(
            {"beschreibung": "Ein Leuchtturm im Nebel an einer felsigen Küste.", "tags": ["Leuchtturm", "Nebel", "#küste", "Nebel"]}
        )
        self.pieces = pieces
        self.delay = delay
        self._loaded = False
        self.seen: list[dict] = []

    @property
    def loaded(self):
        return self._loaded

    def load(self):
        self._loaded = True

    def generate(self, messages, max_tokens):
        self.load()
        return self.answer

    def stream(self, messages, max_tokens, on_delta, stop=None):
        self.load()
        user = messages[-1]
        path = Path(user["images"][0])
        with Image.open(path) as im:
            self.seen.append({"exists": path.is_file(), "size": im.size, "format": im.format, "exif": bool(im.info.get("exif")),
                              "private": mode_is(path, 0o600), "prompt": user["content"]})
        step = max(1, len(self.answer) // self.pieces)
        text = ""
        for i in range(0, len(self.answer), step):
            if stop is not None and stop.is_set():
                return {"text": text, "tokens": 1, "stopped": True}
            if self.delay:
                time.sleep(self.delay)
            piece = self.answer[i : i + step]
            text += piece
            on_delta(piece)
        return {"text": text, "tokens": 40, "stopped": False}

    def unload(self):
        self._loaded = False


def bow(text: str, dims: int = 1024) -> np.ndarray:
    v = np.zeros(dims, np.float32)
    for w in re.findall(r"\w+", text.lower()):
        v[zlib.crc32(w.encode()) % dims] += 1.0
    n = np.linalg.norm(v)
    return v / n if n else v


class FakeEmbedder:
    """Bag of words instead of Qwen3-Embedding: same words = similar vectors."""

    def __init__(self):
        self._loaded = False
        self.calls: list[tuple[int, bool]] = []
        self.delay = 0.0

    @property
    def loaded(self):
        return self._loaded

    def load(self):
        self._loaded = True

    def generate(self, messages, max_tokens):  # pragma: no cover
        raise AssertionError("nie benutzt")

    def embed(self, texts, query=False):
        self.load()
        self.calls.append((len(texts), query))
        if self.delay:
            time.sleep(self.delay)
        # compare queries without the prefix (as in the real model, only for the query)
        return np.stack([bow(t.split(":\n", 1)[-1]) for t in texts])

    def unload(self):
        self._loaded = False


@pytest.fixture(autouse=True)
def low_threshold(monkeypatch):
    """The fakes' bag of words is less similar than Qwen3-Embedding: lower threshold."""
    import studio_server.knowledge as w

    monkeypatch.setattr(w, "MIN_SCORE", 0.1)


@pytest.fixture
def knowledge_home(tmp_path):
    home = tmp_path / "benutzer"
    (home / "Dokumente" / "Verträge").mkdir(parents=True)
    (home / "Dokumente" / "Verträge" / "mietvertrag.md").write_text(
        "# Mietvertrag\n\nDie Kaltmiete beträgt 840 Euro im Monat.\n\nDie Kaution beträgt drei Monatsmieten.\n", encoding="utf-8"
    )
    (home / "Dokumente" / "rezepte.txt").write_text("Für den Apfelkuchen brauchst du sechs Äpfel und Zimt.\n", encoding="utf-8")
    (home / "Dokumente" / ".geheim.txt").write_text("Kaltmiete geheim", encoding="utf-8")
    (home / "Dokumente" / "bild.png").write_bytes(b"\x89PNG")
    (home / "Dokumente" / ".versteckt").mkdir()
    (home / "Dokumente" / ".versteckt" / "notiz.md").write_text("Kaltmiete versteckt", encoding="utf-8")
    (home / "Library").mkdir()
    (home / "Bilder").mkdir()
    outside = tmp_path / "draussen.txt"
    outside.write_text("Kaltmiete draußen", encoding="utf-8")
    os.symlink(outside, home / "Dokumente" / "link.txt")
    return home


@pytest.fixture
def wissen_app(make_app, knowledge_home):
    seher = FakeSeher()
    emb = FakeEmbedder()

    def factory(**kw):
        kw.setdefault("seher_backend", seher)
        kw.setdefault("embed_backend", emb)
        kw.setdefault("wissen_root", knowledge_home)
        return make_app(**kw)

    factory.seher = seher  # type: ignore[attr-defined]
    factory.emb = emb  # type: ignore[attr-defined]
    return factory


def add_image(studio, prompt="A lighthouse in thick fog", **meta):
    return studio.images.save(
        png_bytes((1600, 1200)), {"prompt": prompt, "preset": "entwurf", "width": 1600, "height": 1200, "seed": 1, **meta}, f"B-{len(studio.images.all()) + 1:04d}"
    )


def idle(studio):
    """Skip the rest period after the last work."""
    studio.idle_gate.idle_after = 0.0
    studio.idle_gate.touch()


# ---- Reading the model's answer ----------------------------------------------------------------------
@pytest.mark.parametrize("given, kept", [
    (["Motiv", "Stil", "FARBEN", "hund", "Strand"], ["hund", "strand"]),
    (["subject", "Style", "colors", "dog"], ["dog"]),
    (["Stil: Aquarell", "Farben : blau", "**Style:** watercolor", "Motiv:", "10:15 Uhr"], ["aquarell", "blau", "watercolor", "10:15 uhr"]),
    # only the whole tag counts, and what can be true of a picture stays
    (["Stilleben", "Farbenfroh", "Motivwagen", "lifestyle", "Tiere", "Tag", "people"],
     ["stilleben", "farbenfroh", "motivwagen", "lifestyle", "tiere", "tag", "people"]),
    # nothing of the kind, and several behind one name
    (["Personen: keine", "People: none", "Tiere: Nichts.", "keine", "None", "nonne", "boot"], ["nonne", "boot"]),
    (["Farben: rot, blau; grün", "Ort: Berlin", "**Colors:** #red, none"], ["rot", "blau", "grün", "berlin", "red"]),
    # the list of the prompt, word for word
    (["Gegenstände", "Personen", "Tiere", "Ort", "Farben", "Stil", "boot"], ["boot"]),
    (["objects", "people", "animals", "place", "colors", "style"], []),
])
def test_names_of_categories_are_no_tags(given, kept):
    text = json.dumps({"beschreibung": "Ein Hund am Strand.", "tags": given})
    assert parse_description(text) == ("Ein Hund am Strand.", kept)
    assert parse_description("Beschreibung: Ein Hund am Strand.\nTags: " + ", ".join(given)) == ("Ein Hund am Strand.", kept)


def test_only_behind_the_name_of_a_category_an_entry_is_a_list():
    given = ["Berlin, Mitte", "Farben: " + ", ".join(f"ton{n} von vielen" for n in range(3))]
    assert parse_description(json.dumps({"beschreibung": "Ein Hund am Strand.", "tags": given}))[1] == [
        "berlin, mitte", "ton0 von vielen", "ton1 von vielen", "ton2 von vielen"]


def test_names_of_categories_do_not_use_up_the_room():
    given = ["Motiv", "Stil", *(f"wort{n}" for n in range(14))]
    assert parse_description(json.dumps({"beschreibung": "Ein Hund am Strand.", "tags": given}))[1] == [f"wort{n}" for n in range(12)]


def test_parse_description_json_fences_and_fallback():
    desc, tags = parse_description('```json\n{"beschreibung": "Ein roter Bus vor einem Café.", "tags": ["Bus", "rot", "#Café", "bus"]}\n```')
    assert desc == "Ein roter Bus vor einem Café." and tags == ["bus", "rot", "café"]
    desc, tags = parse_description("Hier:\nBeschreibung: Eine Katze auf dem Sofa.\nTags: katze, sofa; wohnzimmer")
    assert desc == "Eine Katze auf dem Sofa." and tags == ["katze", "sofa", "wohnzimmer"]
    assert parse_description("Ich kann das Bild nicht sehen.") is None
    assert parse_description('{"beschreibung": "kurz"}') is None  # under 8 characters
    long = parse_description(json.dumps({"beschreibung": "Satz eins ist da. " * 30, "tags": ["x" * 40, "ok"]}))
    assert long is not None and len(long[0]) <= 282 and long[1] == ["ok"]


# ---- Idle ----------------------------------------------------------------------------------------
def test_idle_gate_reasons(make_app, settings):
    app = make_app(betrieb=quiet_betrieb(settings.home), start_workers=False)
    studio = app.state.studio
    gate = studio.idle_gate
    gate.idle_after = 60.0
    gate.touch()
    assert gate.reason() == "Kurze Pause nach der letzten Arbeit"
    gate.idle_after = 0.0
    assert gate.reason() is None
    assert studio.workbench.try_acquire(Holder(kind="bild", label="x"))
    assert gate.reason() == "Bildauftrag läuft"
    studio.workbench.release()
    with studio.llm.in_use():
        assert gate.reason() == "Das Chatmodell arbeitet"
    studio.betrieb.power = {"source": "akku", "percent": 80, "has_battery": True}
    assert gate.reason() == "Der Computer läuft auf Akku"
    # what the person asked for waits only for the work of Studio
    assert gate.reason(asked=True) is None
    gate.idle_after = 60.0
    gate.touch()
    assert gate.reason(asked=True) is None
    with studio.llm.in_use():
        assert gate.reason(asked=True) == "Das Chatmodell arbeitet"
    gate.idle_after = 0.0
    studio.betrieb.power = {"source": "netzteil", "percent": 100, "has_battery": True}
    assert gate.reason() is None


# ---- Image descriptions ---------------------------------------------------------------------------------
def test_describer_writes_german_description_and_gallery_finds_it(wissen_app):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    img = add_image(studio)

    async def main():
        idle(studio)
        return await studio.describer.step()

    assert asyncio.run(main()) == 0.0
    meta = studio.images.get(img["id"])
    assert meta["beschreibung"] == "Ein Leuchtturm im Nebel an einer felsigen Küste."
    assert meta["tags"] == ["leuchtturm", "nebel", "küste"]
    assert meta["beschreibung_modell"].startswith("Qwen3.5 4B")
    on_disk = json.loads((studio.settings.bilder_dir / f"{img['id']}.json").read_text())
    assert on_disk["tags"] == meta["tags"] and "url" not in on_disk
    seen = wissen_app.seher.seen[0]
    # the model saw a downscaled JPEG copy without metadata, which is gone afterwards
    assert seen["format"] == "JPEG" and max(seen["size"]) == 1024 and not seen["exif"] and seen["private"]
    assert "A lighthouse in thick fog" in seen["prompt"]
    assert list((studio.settings.daten_dir / "leerlauf").iterdir()) == []
    # gallery search in German, with and without umlaut
    with open_client(app) as c:
        assert c.get("/api/images", params={"q": "leuchtturm küste"}).json()["total"] == 1
        assert c.get("/api/images", params={"q": "kueste"}).json()["total"] == 1
        st = c.get("/api/status").json()["leerlauf"]["beschreiben"]
        assert st["described"] == 1 and st["total"] == 1 and st["available"] is True
        assert asyncio.run(studio.describer.step()) == 30.0
        assert studio.describer.state == "fertig"


def test_upscaled_image_copies_description_without_model(wissen_app):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    src = add_image(studio)
    studio.images.annotate(src["id"], beschreibung="Ein Leuchtturm im Nebel.", tags=["leuchtturm"], model="Qwen3.5 4B")
    big = add_image(studio, art="hochskalieren", source_image_id=src["id"])

    async def main():
        idle(studio)
        return await studio.describer.step()

    asyncio.run(main())
    assert studio.images.get(big["id"])["beschreibung"] == "Ein Leuchtturm im Nebel."
    assert wissen_app.seher.seen == []


def test_describer_stops_when_a_render_starts(wissen_app):
    seher = FakeSeher(pieces=40, delay=0.03)
    app = wissen_app(start_workers=False, seher_backend=seher)
    studio = app.state.studio
    img = add_image(studio)

    async def main():
        idle(studio)
        task = asyncio.create_task(studio.describer.step())
        await asyncio.sleep(0.25)
        assert studio.describer.state == "arbeitet"
        assert studio.workbench.try_acquire(Holder(kind="bild", label="B-0009"))
        pause = await asyncio.wait_for(task, 5)
        studio.workbench.release()
        return pause

    assert asyncio.run(main()) > 0
    assert "beschreibung" not in studio.images.get(img["id"])
    assert studio.describer.state == "wartet"


def test_describer_pauses_and_bad_answers_are_retried_then_skipped(wissen_app):
    app = wissen_app(start_workers=False, seher_backend=FakeSeher(answer="Das weiß ich nicht."))
    studio = app.state.studio
    img = add_image(studio)
    with open_client(app) as c:
        assert c.patch("/api/einstellungen", json={"bilder_beschreiben": "ja"}).status_code == 422
        r = c.patch("/api/einstellungen", json={"bilder_beschreiben": False})
        assert r.status_code == 200 and r.json()["bilder_beschreiben"] is False
    # the client shut Studio down; open it again for the steps below
    from concurrent.futures import ThreadPoolExecutor

    studio.seher._closed = False
    studio.seher._executor = ThreadPoolExecutor(max_workers=1)

    async def main():
        idle(studio)
        assert await studio.describer.step() is None
        assert studio.describer.state == "aus"
        studio.einstellungen.update({"bilder_beschreiben": True})
        await studio.describer.step()
        await studio.describer.step()
        return await studio.describer.step()

    assert asyncio.run(main()) == 30.0
    assert studio.describer.failures[img["id"]] == 2
    assert studio.describer.state == "fertig"  # skipped after two unusable answers


def test_forget_description_endpoint(wissen_app):
    app = wissen_app()
    studio = app.state.studio
    img = add_image(studio)
    studio.images.annotate(img["id"], beschreibung="Ein Leuchtturm im Nebel.", tags=["leuchtturm"])
    with open_client(app) as c:
        r = c.delete(f"/api/images/{img['id']}/beschreibung")
        assert r.status_code == 200 and "beschreibung" not in r.json()
        assert c.delete("/api/images/gibtsnicht/beschreibung").status_code == 404
    assert "tags" not in studio.images.get(img["id"])


def test_annotate_skips_images_that_left_the_gallery(wissen_app):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    img = add_image(studio)
    meta = studio.images.get(img["id"])
    (studio.settings.bilder_dir / meta["file"]).unlink()
    assert studio.images.annotate(img["id"], beschreibung="Ein Bild ohne Datei.", tags=[]) is None


# ---- Folders ------------------------------------------------------------------------------------------------
def test_folder_rules(tmp_path, knowledge_home):
    studio_home = knowledge_home / "Projekte" / "studio"
    (studio_home / "daten").mkdir(parents=True)
    (studio_home / "material").mkdir()
    f = Folders(tmp_path / "ordner.json", knowledge_home, [studio_home / "daten"])
    with pytest.raises(WissenError, match="ganzer Benutzerordner"):
        f.add(str(knowledge_home))
    with pytest.raises(WissenError, match="weiteren Platte lassen"):
        f.add(str(tmp_path))
    with pytest.raises(WissenError, match="Versteckte"):
        f.add(str(knowledge_home / "Dokumente" / ".versteckt"))
    with pytest.raises(WissenError, match="Library"):
        f.add(str(knowledge_home / "Library"))
    with pytest.raises(WissenError, match="eigene Daten"):
        f.add(str(studio_home / "daten"))
    with pytest.raises(WissenError, match="gibt es nicht"):
        f.add(str(knowledge_home / "fehlt"))
    item = f.add("~/Dokumente".replace("~", str(knowledge_home)))
    assert item["name"] == "Dokumente" and mode_is(tmp_path / "ordner.json", 0o600)
    with pytest.raises(WissenError, match="schon freigegeben"):
        f.add(str(knowledge_home / "Dokumente"))
    with pytest.raises(WissenError, match="liegt schon in"):
        f.add(str(knowledge_home / "Dokumente" / "Verträge"))
    assert f.add(str(studio_home / "material"))["name"] == "material"
    # read in again, everything stays
    assert [i["name"] for i in Folders(tmp_path / "ordner.json", knowledge_home, []).items] == ["Dokumente", "material"]
    listing = f.browse(None)
    names = [e["name"] for e in listing["ordner"]]
    assert "Library" not in names and "Dokumente" in names and listing["eltern"] is None and listing["anzeige"] == "~"
    assert listing["waehlbar"] is False
    sub = f.browse(str(knowledge_home / "Dokumente"))
    assert [e["name"] for e in sub["ordner"]] == ["Verträge"] and sub["waehlbar"] is True
    with pytest.raises(WissenError):
        f.browse(str(tmp_path))
    assert [s["name"] for s in f.shortcuts()] == []


def test_chunks_keep_pages_and_lines():
    text = "Erster Absatz.\n\nZweiter Absatz mit mehr Text.\n\n" + ("Ein langer Satz. " * 200)
    chunks = chunk_text(text, None, track_lines=True)
    assert chunks[0]["zeile"] == 1 and "Zweiter Absatz" in chunks[0]["text"]
    assert all(len(c["text"]) <= CHUNK_MAX for c in chunks)
    assert len(chunks) >= 4 and chunks[1]["zeile"] == 5
    pdf = chunk_text("Seite drei.", 3)
    assert pdf == [{"text": "Seite drei.", "seite": 3, "zeile": None}]


def test_render_passages_for_qwen():
    block = render_passages([
        {"n": 1, "rel": "Dokumente/Verträge/mietvertrag.pdf", "seite": 3, "text": "Kaltmiete 840 Euro"},
        {"n": 2, "rel": "Dokumente/notizen.md", "zeile": 12, "text": "Kaution"},
    ])
    assert "[W1] Dokumente/Verträge/mietvertrag.pdf, S. 3\nKaltmiete 840 Euro" in block
    assert "[W2] Dokumente/notizen.md, ab Zeile 12" in block and "Erfinde keine Quellen" in block
    assert render_passages([]) == ""


# ---- Indexing and searching ----------------------------------------------------------------------------------
def run_until(studio, state, steps=20):
    async def main():
        idle(studio)
        for _ in range(steps):
            await studio.wissen.step()
            if studio.wissen.state == state:
                return
        raise AssertionError(studio.wissen.state)

    asyncio.run(main())


def test_index_search_update_and_remove(wissen_app, knowledge_home):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    index_dir = studio.settings.daten_dir / "wissen" / "index"
    with open_client(app) as c:
        r = c.post("/api/wissen/ordner", json={"pfad": str(knowledge_home / "Dokumente")})
        assert r.status_code == 201, r.text
        folder_id = r.json()["id"]
        assert c.post("/api/wissen/ordner", json={"pfad": str(knowledge_home)}).status_code == 422
        listing = c.get("/api/wissen/durchsuchen", params={"pfad": str(knowledge_home / "Dokumente")}).json()
        assert [e["name"] for e in listing["ordner"]] == ["Verträge"]
        run_until(studio, "fertig")
        stats = studio.wissen.index.stats()
        # a hidden file, a link to the outside and the PNG stay out
        assert stats["files"] == 2 and stats["errors"] == 0
        names = {e["name"] for e in studio.wissen.index.snapshot().values()}
        assert names == {"mietvertrag.md", "rezepte.txt"}
        assert all(mode_is(p, 0o600) for p in index_dir.iterdir())

        hits = asyncio.run(studio.wissen.search("Wie hoch ist die Kaltmiete im Monat?"))
        assert hits[0]["name"] == "mietvertrag.md" and hits[0]["rel"] == "Dokumente/Verträge/mietvertrag.md"
        assert hits[0]["zeile"] == 1 and hits[0]["n"] == 1
        query = {"frage": "Wie hoch ist die Kaltmiete im Monat?", "folder": folder_id}
        assert c.post("/api/wissen/suche", json=query).json()["treffer"]
        assert not c.post("/api/wissen/suche", json={**query, "folder": "absent"}).json()["treffer"]
        for ids, expected in (([folder_id, "missing"], True), (["missing"], False)):
            res = c.post("/api/wissen/suche", json={"frage": query["frage"], "folders": ids})
            assert bool(res.json()["treffer"]) is expected
        assert c.post("/api/wissen/suche", json={"frage": query["frage"], "folders": []}).status_code == 422
        assert (1, True) in wissen_app.emb.calls  # the question embedded as a query

        # a changed file is processed again, a deleted one drops out
        time.sleep(0.01)
        (knowledge_home / "Dokumente" / "rezepte.txt").write_text("Für den Zwetschgenkuchen brauchst du Zwetschgen.\n", encoding="utf-8")
        (knowledge_home / "Dokumente" / "Verträge" / "mietvertrag.md").unlink()
        studio.wissen.wake(rescan=True)
        run_until(studio, "fertig")
        names = {e["name"] for e in studio.wissen.index.snapshot().values()}
        assert names == {"rezepte.txt"}
        assert "Zwetschgen" in asyncio.run(studio.wissen.search("Zwetschgenkuchen"))[0]["text"]

        view = c.get("/api/wissen").json()
        assert view["ordner"][0]["dateien"] == 1 and view["status"]["chunks"] >= 1
        probe = c.post("/api/wissen/suche", json={"frage": "Zwetschgenkuchen"}).json()
        assert probe["treffer"][0]["name"] == "rezepte.txt"
        assert c.delete(f"/api/wissen/ordner/{folder_id}").status_code == 204
        assert c.delete(f"/api/wissen/ordner/{folder_id}").status_code == 404
    assert studio.wissen.index.snapshot() == {}
    assert list(index_dir.iterdir()) == []


def test_a_new_folder_is_read_right_away_and_a_later_file_on_request(wissen_app, knowledge_home):
    app = wissen_app(start_workers=False)
    studio, wissen = app.state.studio, app.state.studio.wissen
    studio.idle_gate.idle_after = 3600.0  # never quiet long enough
    studio.betrieb.power = {"source": "akku", "percent": 80, "has_battery": True}
    folder = knowledge_home / "Dokumente"

    async def steps(n):
        for _ in range(n):
            await wissen.step()

    def row():
        return wissen.folders_view()[0]

    with open_client(app) as c:
        assert c.post("/api/wissen/ordner", json={"pfad": str(folder)}).status_code == 201
        assert (row()["gelesen"], row()["offen"]) == (0, None)
        with studio.llm.in_use():  # an answer still goes first, and Studio looks again soon
            assert asyncio.run(wissen.step()) <= 1.0 and wissen.state == "wartet"
        asyncio.run(steps(1))
        assert (row()["gelesen"], row()["offen"]) == (1, 1)
        found, note = asyncio.run(studio.find_knowledge("Zwetschgenknödel"))
        assert found == [] and "Eine Datei ist noch nicht gelesen" in note
        asyncio.run(steps(2))
        assert wissen.state == "fertig" and not wissen.asked and row()["offen"] == 0
        assert asyncio.run(studio.find_knowledge("Zwetschgenknödel"))[1] == "In deinen Ordnern stand nichts Passendes."

        # a file that comes later waits for a quiet time, unless somebody asks for it
        (folder / "knoedel.txt").write_text("Zwetschgenknödel brauchen Kartoffelteig.\n", encoding="utf-8")
        wissen.wake(rescan=True)
        asyncio.run(steps(3))
        assert wissen.state == "wartet" and row()["dateien"] == 2 and row()["offen"] is None
        assert c.post("/api/wissen/neu-indizieren").json() == {"ok": True}
        assert c.get("/api/status").json()["leerlauf"]["wissen"]["asked"] is True
        asyncio.run(steps(2))
        assert row()["dateien"] == 3 and wissen.unread() == 0

        # switching reading off stops what somebody asked for, too
        for name in ("a.txt", "b.txt"):
            (folder / name).write_text(f"Notiz {name}\n", encoding="utf-8")
        wissen.wake(rescan=True, asked=True)
        asyncio.run(steps(1))
        assert row()["dateien"] == 4
        assert c.patch("/api/einstellungen", json={"wissen_indizieren": False}).status_code == 200
        asyncio.run(steps(2))
        assert row()["dateien"] == 4 and wissen.state == "aus" and not wissen.asked
        # ... and a click still reads the rest
        assert c.post("/api/wissen/neu-indizieren").status_code == 202
        asyncio.run(steps(2))
        assert row()["dateien"] == 5 and wissen.state == "aus" and not wissen.asked


def test_found_passages_say_that_more_is_not_read_yet(wissen_app, knowledge_home):
    """Passages from one folder must not look as if Studio had searched the new one as well."""
    app = wissen_app(start_workers=False)
    studio, wissen = app.state.studio, app.state.studio.wissen
    first = wissen.add_folder(str(knowledge_home / "Dokumente"))["id"]
    run_until(studio, "fertig")
    new = knowledge_home / "Neu"
    new.mkdir()
    for name in ("a.txt", "b.txt", "c.txt"):
        (new / name).write_text(f"Notiz {name}\n", encoding="utf-8")

    def note(question="Kaltmiete", folders=None):
        return asyncio.run(studio.find_knowledge(question, folders))[1]

    assert note() is None
    wissen.add_folder(str(new))  # Studio has not looked into it yet
    assert note().startswith("Ein Ordner war beim Suchen noch nicht gelesen.")
    assert note("Zwetschgenknödel").endswith("Ein Ordner ist noch nicht gelesen.")
    assert note(folders=[first]) is None
    asyncio.run(wissen.step())
    assert note().startswith("2 Dateien waren beim Suchen noch nicht gelesen.") and note(folders=[first]) is None
    asyncio.run(wissen.step())
    assert note().startswith("Eine Datei war beim Suchen noch nicht gelesen.")
    run_until(studio, "fertig")
    assert note() is None and note("Zwetschgenknödel") == "In deinen Ordnern stand nichts Passendes."


def test_folders_are_read_before_images_are_described(wissen_app, knowledge_home):
    seher = FakeSeher(pieces=60, delay=0.05)
    app = wissen_app(start_workers=False, seher_backend=seher)
    studio = app.state.studio
    add_image(studio)
    add_image(studio, prompt="Two boats")

    async def main():
        idle(studio)
        describing = asyncio.create_task(studio.describer.step())
        deadline = time.monotonic() + 10
        while studio.describer.state != "arbeitet" and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
        # the image that is being described makes room at once ...
        assert await studio.wissen.step() <= 1.0
        assert (await asyncio.wait_for(describing, 5)) and studio.describer.state == "wartet"
        assert "Ordner" in studio.describer.reason
        # ... and no other one begins before the folder is read
        while studio.wissen.state != "fertig":
            await studio.wissen.step()
            if studio.wissen.state == "arbeitet":
                assert await studio.describer.step() and studio.describer.state == "wartet"
        assert studio.wissen.index.stats()["files"] == 2
        assert not any(i.get("beschreibung") for i in studio.images.all())
        seher.delay = 0
        assert await studio.describer.step() == 0.0
        assert any(i.get("beschreibung") for i in studio.images.all())

    asyncio.run(main())


def test_indexing_stops_when_qwen_is_needed(wissen_app, knowledge_home):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    for i in range(3):
        # long enough for many embedding batches (0.1 s each), so a batch is still in flight when
        # Qwen gets busy even on slow CI runners (with ~2 batches the file could finish first)
        (knowledge_home / "Dokumente" / f"lang{i}.md").write_text("\n\n".join(f"Absatz {j} über Miete." for j in range(30000)))
    studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    wissen_app.emb.delay = 0.1

    async def main():
        idle(studio)
        await studio.wissen.step()  # look through the folder
        while studio.wissen.todo and not studio.wissen.todo[0]["name"].startswith("lang"):
            await studio.wissen.step()
        task = asyncio.create_task(studio.wissen.step())
        # wait until the file is really being embedded (a fixed sleep was too short on slow
        # CI runners: the step had not started, saw Qwen busy and returned 0.0 at once)
        deadline = time.monotonic() + 10
        while studio.wissen.todo[0].get("_progress") is None and not task.done() and time.monotonic() < deadline:
            await asyncio.sleep(0.01)
        assert not task.done()
        with studio.llm.in_use():  # a batch is in flight now
            pause = await asyncio.wait_for(task, 10)
        return pause

    pause = asyncio.run(main())
    assert pause and pause > 0 and studio.wissen.state == "wartet"
    # the half-done file is not in the index, it comes up again later
    assert studio.wissen.todo and studio.wissen.todo[0]["name"].startswith("lang")
    assert not any(e["name"] == studio.wissen.todo[0]["name"] for e in studio.wissen.index.snapshot().values())


def test_chat_with_knowledge_cites_passages(wissen_app, knowledge_home, fake_llm):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    with open_client(app) as c:
        run_until(studio, "fertig")
        chat = c.post("/api/chats", json={}).json()
        with c.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Wie hoch ist die Kaltmiete?", "wissen": True}) as r:
            assert r.status_code == 200
            events = read_sse(r)
        assert events[-1][0] == "done"
        first = [e for e in events if e[0] == "wissen"][0][1]
        assert first["wissen"][0]["name"] == "mietvertrag.md" and first["hinweis"] is None
        saved = c.get(f"/api/chats/{chat['id']}").json()["messages"][0]
        assert saved["wissen"][0]["name"] == "mietvertrag.md" and saved["wissen"][0]["n"] == 1
        assert "Kaltmiete beträgt 840 Euro" in saved["wissen"][0]["text"]
        sent = fake_llm.messages[-1][-1]["content"]
        assert "[W1] Dokumente/Verträge/mietvertrag.md, ab Zeile 1" in sent and sent.endswith("Wie hoch ist die Kaltmiete?")

        # question changed: passages searched again
        with c.stream("POST", f"/api/chats/{chat['id']}/messages/{saved['id']}/edit", json={"content": "Apfelkuchen mit Zimt?"}) as r:
            read_sse(r)
        edited = c.get(f"/api/chats/{chat['id']}").json()["messages"][0]
        assert edited["wissen"][0]["name"] == "rezepte.txt"

        # A removed or unavailable collection must never fall back to every folder on edit.
        scoped = c.post("/api/chats", json={}).json()
        path = f"/api/chats/{scoped['id']}"
        body = {"content": "Kaltmiete?", "wissen": True, "folders": ["removed"]}
        with c.stream("POST", path + "/messages", json=body) as r:
            assert read_sse(r)[-1][0] == "done"
        limited = c.get(path).json()["messages"][0]
        assert limited["wissen"] == []
        with c.stream("POST", path + f"/messages/{limited['id']}/edit", json={"content": "Apfelkuchen?"}) as r:
            assert read_sse(r)[-1][0] == "done"
        assert c.get(path).json()["messages"][0]["wissen"] == []

        # without folders: a hint instead of passages, the question still goes to Qwen
        folder = studio.wissen.folders.items[0]["id"]
        studio.wissen.remove_folder(folder)
        chat2 = c.post("/api/chats", json={}).json()
        with c.stream("POST", f"/api/chats/{chat2['id']}/messages", json={"content": "Kaltmiete?", "wissen": True}) as r:
            assert read_sse(r)[-1][0] == "done"
        msg = c.get(f"/api/chats/{chat2['id']}").json()["messages"][0]
        assert msg["wissen"] == [] and "keine Ordner" in msg["wissen_hinweis"]


def test_knowledge_search_respects_memory(wissen_app, knowledge_home, settings):
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    run_until(studio, "fertig")
    studio.einbettung.backend.unload()
    studio.betrieb.memory_reader = lambda: {"available": 1 * GB, "total": 32 * GB, "pressure": "normal"}
    found, note = asyncio.run(studio.find_knowledge("Kaltmiete"))
    assert found == [] and "Zu wenig Arbeitsspeicher" in note


def test_status_and_memory_show_idle_models(wissen_app):
    app = wissen_app()
    with open_client(app) as c:
        st = c.get("/api/status").json()["leerlauf"]
        assert st["wissen"]["state"] in ("leer", "wartet") and st["wissen"]["available"] is True
        assert st["beschreiben"]["enabled"] is True
    from studio_server import memory_usage

    view = memory_usage.view(memory={"total": 32 * GB, "available": 10 * GB}, llm_state="unloaded", engine_pid=None,
                         helper_pid=None, idle_pids={"Embedding": 4242}, measure=lambda pid: 2 * GB if pid else None, own_pid=1)
    assert view["leerlauf"] == {"bytes": 2 * GB, "models": ["Embedding"]}


# ---- Worker arguments ------------------------------------------------------------------------------------
# (the MLX embedding worker is gone; knowledge runs on llama.cpp, tested in test_embedding_llamacpp.py)
def test_worker_arguments(capsys):
    from studio_server import helper_worker

    assert helper_worker.main(["a", "b", "--sehen"]) == 2
    with pytest.raises(ModuleNotFoundError):
        __import__("studio_server.embedding_worker")


# ---- Discussing an image in the chat, image critique -------------------------------------------------------------------
def test_discuss_and_critique_image(make_app, settings, log, fake_engine):
    from test_knowledge import FakeVisionLLM

    llm = FakeVisionLLM(log)
    from studio_server.app import create_app
    from studio_server.operations import KeepAwake

    app = create_app(settings, llm_backend=llm, engine=fake_engine.make(settings.arbeit_dir), betrieb=quiet_betrieb(settings.home),
                     keep_awake=KeepAwake(enabled=False), seher_backend=None, embed_backend=None)
    studio = app.state.studio
    img = add_image(studio, prompt='A shop sign reading "Uhrmacherei Brenner"', prompt_raw='A shop sign reading "Uhrmacherei Brenner"')
    with open_client(app) as c:
        plain = c.post(f"/api/images/{img['id']}/besprechen", json={}).json()
        assert plain["frage"] is None and plain["bild"]["id"].startswith("cb-") and plain["sheet"] == img["sheet"]
        crit = c.post(f"/api/images/{img['id']}/besprechen", json={"kritik": True}).json()
        assert "Uhrmacherei Brenner" in crit["frage"] and "Sprache prompt" in crit["frage"] and "buchstabengenau" in crit["frage"]
        assert c.post("/api/images/gibtsnicht/besprechen", json={}).status_code == 404
        chat = c.post("/api/chats", json={}).json()
        with c.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": crit["frage"], "images": [crit["bild"]["id"]]}) as r:
            assert read_sse(r)[-1][0] == "done"
        assert "llm.load.vision" in log
    with open_client(make_app()) as c2:
        assert c2.post(f"/api/images/{img['id']}/besprechen", json={}).status_code == 409


def test_pdf_pages_are_cited(wissen_app, knowledge_home):
    from test_chat_search_documents import make_pdf

    (knowledge_home / "Dokumente" / "Bescheid.pdf").write_bytes(
        make_pdf(["Einkommensteuer 2025", "Die Erstattung betraegt 412 Euro.", "Rechtsbehelf"])
    )
    (knowledge_home / "Dokumente" / "kaputt.pdf").write_bytes(b"%PDF-1.4 kaputt")
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    with open_client(app):
        run_until(studio, "fertig", steps=40)
        hits = asyncio.run(studio.wissen.search("Wie hoch ist die Erstattung in Euro?"))
        assert hits[0]["name"] == "Bescheid.pdf" and hits[0]["seite"] == 2
        assert [e["name"] for e in studio.wissen.errors_view()] == ["kaputt.pdf"]


def scanned_pdf(pages=2):
    data = io.BytesIO()
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(200, 200)
    writer.write(data)
    return data.getvalue()


def test_scans_in_a_folder_are_read_with_the_text_recognition(wissen_app, knowledge_home, monkeypatch):
    app = wissen_app(start_workers=False)
    studio, wissen = app.state.studio, app.state.studio.wissen
    folder = knowledge_home / "Dokumente" / "Bescheide"
    folder.mkdir()
    (folder / "Bescheid Scan.pdf").write_bytes(scanned_pdf())
    (folder / "Ordner.pdf").write_bytes(scanned_pdf(26))
    entry = studio.models.cat.get(onnx_vision.MODELS["ocr"])
    ready, asked = [], []
    monkeypatch.setattr(platform_support, "IS_MACOS", False)
    monkeypatch.setattr(onnx_vision, "installed", lambda manager, e: bool(ready))

    def recognize(data, action, manager=None, cancel=None, progress=None):
        asked.append(action)
        if len(asked) == 1:  # too little memory at first: the scan stays in the list
            raise HTTPException(409, "Zu wenig Speicher")
        if len(asked) == 2:  # somebody needs the recognition, or Studio, meanwhile
            assert cancel.wait(5)
            raise HTTPException(499)
        return {"text": "[1]\nDie Vorauszahlung beträgt 95 Euro.\n\n[2]\nEinspruch bis 12. Mai"}

    monkeypatch.setattr(workflows, "vision", recognize)

    async def until(state, n=12):
        for _ in range(n):
            await wissen.step()
            if wissen.state == state:
                return
        raise AssertionError((wissen.state, wissen.reason))

    with open_client(app) as c:
        assert c.post("/api/wissen/ordner", json={"pfad": str(folder)}).status_code == 201
        asyncio.run(until("fertig"))
        view = c.get("/api/wissen").json()
        why = {e["name"]: e["grund"] for e in view["fehler"]}
        assert why["Bescheid Scan.pdf"] == "Vermutlich ein Scan: Die Seiten sind Bilder ohne Text."
        assert "höchstens 25 Seiten, und dieses PDF hat 26" in why["Ordner.pdf"]
        assert view["scans"] == {"count": 1, "model": {"id": entry.id, "size_bytes": entry.size}}
        assert not asked

        # the recognition is there: the next look reads the scan without anybody asking
        ready.append(True)
        assert c.get("/api/wissen").json()["scans"] is None
        wissen.wake(rescan=True)
        idle(studio)
        asyncio.run(until("wartet"))
        assert wissen.reason == "Zu wenig Speicher"

        async def interrupted():
            reading = asyncio.create_task(wissen.step())
            deadline = time.monotonic() + 5
            while len(asked) < 2 and time.monotonic() < deadline:
                await asyncio.sleep(0.01)
            studio.vision_wanted += 1
            await asyncio.wait_for(reading, 5)
            studio.vision_wanted -= 1

        asyncio.run(interrupted())
        assert wissen.state == "wartet" and len(wissen.todo) == 1
        idle(studio)
        asyncio.run(until("fertig"))
        hit = asyncio.run(wissen.search("Wie hoch ist die Vorauszahlung?"))[0]
        assert (hit["name"], hit["seite"]) == ("Bescheid Scan.pdf", 1)
        assert [e["name"] for e in c.get("/api/wissen").json()["fehler"]] == ["Ordner.pdf"]
    assert asked == ["ocr"] * 3


def test_reasons_written_for_the_chat_are_put_differently_for_a_folder(wissen_app):
    """Also those an older version left in the index; it did not try to read a scan."""
    old = "In diesem PDF steht kein lesbarer Text, vermutlich ist es ein Scan. Im Workspace erkennt „Text aus Bild oder PDF“ den Text"
    for stored in (old, *i18n.all_langs("docs.scan_mac"), *i18n.all_langs("docs.password"), *i18n.all_langs("docs.office_locked")):
        shown = knowledge.reason_text(stored)
        assert "Workspace" not in shown and "häng" not in shown.casefold(), shown
    assert "Speichere es hier ohne Passwort" in knowledge.reason_text(i18n.msg("docs.password", "en"))
    wissen = wissen_app(start_workers=False).state.studio.wissen
    assert wissen._again({"fehler": old, "size": 1000}, retry=False)
    assert not wissen._again({"fehler": i18n.msg("docs.password", "de")}, retry=False)


def test_folder_names_like_the_finder(tmp_path):
    root = tmp_path / "ich"
    (root / "Documents" / "Verträge").mkdir(parents=True)
    cloud = root / "Library" / "Mobile Documents" / "com~apple~CloudDocs" / "Notizen"
    cloud.mkdir(parents=True)
    f = Folders(tmp_path / "ordner.json", root, [])
    assert f.display(root / "Documents" / "Verträge") == "~/Dokumente/Verträge"
    assert f.display(cloud) == "~/iCloud Drive/Notizen"
    assert f.add(str(root / "Documents"))["name"] == "Dokumente"
    assert f.add(str(cloud))["name"] == "Notizen"
    assert [e["name"] for e in f.browse(None)["ordner"]] == ["Dokumente"]
    assert f.browse(str(root / "Documents"))["anzeige"] == "~/Dokumente"


def test_markdown_export_lists_sources():
    from studio_server.export import chat_markdown

    md = chat_markdown({"title": "Miete", "messages": [
        {"role": "user", "content": "Miete?", "wissen": [{"n": 1, "rel": "Verträge/miete.pdf", "seite": 3, "text": "x"}]},
        {"role": "assistant", "content": "840 Euro [W1]."},
        {"role": "user", "content": "Was heißt [W1]?"},
        {"role": "assistant", "content": "Das ist [W1]."},
    ]})
    assert "_Fundstellen: [1] Verträge/miete.pdf, S. 3_" in md and "840 Euro [1]." in md
    assert "Was heißt [W1]?" in md and "Das ist [W1]." in md  # this question had no passages


def test_marks_of_passages_become_plain_numbers_outside_code():
    from studio_server.export import numbered

    passages = [{"n": 1, "rel": "a.pdf"}, {"n": 2, "rel": "nie.pdf"}, {"n": 3, "rel": "c.md"}]
    text, named = numbered("A ([W1]), B [W1, W3], C [W9], D [W3; 9], (E [W1])\n\n- ```\n  list[W1]\n  ```\n`x[W1]` und [W1]", passages)
    assert text == "A [1], B [1] [3], C [W9], D [3] [W9], (E [1])\n\n- ```\n  list[W1]\n  ```\n`x[W1]` und [1]"
    assert [p["rel"] for p in named] == ["a.pdf", "c.md"]
    assert numbered("A [W1]", []) == ("A [W1]", [])


# ---- Embedding backends (2.0): the index knows its model ---------------------------------------
class NamedEmbedder(FakeEmbedder):
    """FakeEmbedder that tells its model like the real backends (`model_name`, `backend_id`)."""

    def __init__(self, model_name: str, backend_id: str = "llamacpp"):
        super().__init__()
        self.model_name = model_name
        self.backend_id = backend_id


def test_index_records_the_model_and_reembeds_after_a_backend_switch(wissen_app, knowledge_home):
    from studio_server.knowledge import EMBED_GGUF_NAME, LEGACY_MLX_EMBED_NAME

    # the index of a Mac install up to 2.1.0: built by the MLX worker
    mlx = NamedEmbedder(LEGACY_MLX_EMBED_NAME, "mlx")
    app = wissen_app(start_workers=False, embed_backend=mlx)
    studio = app.state.studio
    with open_client(app) as c:
        assert c.post("/api/wissen/ordner", json={"pfad": str(knowledge_home / "Dokumente")}).status_code == 201
        run_until(studio, "fertig")
        assert {e["model"] for e in studio.wissen.index.snapshot().values()} == {LEGACY_MLX_EMBED_NAME}
        before = len(mlx.calls)

        # the update: knowledge runs on llama.cpp with the GGUF model (another model name)
        gguf = NamedEmbedder(EMBED_GGUF_NAME)
        studio.einbettung.backend = gguf
        # until the files are embedded again, the search ignores vectors of the old model
        assert asyncio.run(studio.wissen.search("Wie hoch ist die Kaltmiete im Monat?")) == []
        run_until(studio, "fertig")
        assert {e["model"] for e in studio.wissen.index.snapshot().values()} == {EMBED_GGUF_NAME}
        assert len(gguf.calls) >= 2 and len(mlx.calls) == before
        hits = asyncio.run(studio.wissen.search("Wie hoch ist die Kaltmiete im Monat?"))
        assert hits and hits[0]["name"] == "mietvertrag.md"
        status = c.get("/api/wissen").json()["status"]
        assert status["backend"] == "llamacpp" and status["model"] == EMBED_GGUF_NAME

        # nothing changed: a rescan embeds nothing again
        calls = len(gguf.calls)
        studio.wissen.wake(rescan=True)
        run_until(studio, "fertig")
        assert len(gguf.calls) == calls


def test_mlx_index_on_disk_is_embedded_again_after_the_update(wissen_app, knowledge_home):
    """A Mac updated from 2.1.0: the index on disk was built by MLX, the new start uses llama.cpp."""
    from studio_server.knowledge import EMBED_GGUF_NAME, EMBED_NAME, LEGACY_MLX_EMBED_NAME

    assert EMBED_NAME == EMBED_GGUF_NAME != LEGACY_MLX_EMBED_NAME
    mlx = NamedEmbedder(LEGACY_MLX_EMBED_NAME, "mlx")
    app = wissen_app(start_workers=False, embed_backend=mlx)
    studio = app.state.studio
    with open_client(app) as c:
        assert c.post("/api/wissen/ordner", json={"pfad": str(knowledge_home / "Dokumente")}).status_code == 201
        run_until(studio, "fertig")
        files = len(studio.wissen.index.snapshot())
        assert files >= 2 and {e["model"] for e in studio.wissen.index.snapshot().values()} == {LEGACY_MLX_EMBED_NAME}

    # restart after the update: same data folder, llama.cpp backend
    gguf = NamedEmbedder(EMBED_GGUF_NAME)
    app = wissen_app(start_workers=False, embed_backend=gguf)
    studio = app.state.studio
    with open_client(app):
        assert {e["model"] for e in studio.wissen.index.snapshot().values()} == {LEGACY_MLX_EMBED_NAME}
        run_until(studio, "fertig")
        snap = studio.wissen.index.snapshot()
        assert len(snap) == files and {e["model"] for e in snap.values()} == {EMBED_GGUF_NAME}
        assert len(gguf.calls) >= files
        hits = asyncio.run(studio.wissen.search("Wie hoch ist die Kaltmiete im Monat?"))
        assert hits and hits[0]["name"] == "mietvertrag.md"


def test_fake_embedder_without_a_name_counts_as_the_gguf_model(wissen_app, knowledge_home):
    from studio_server.knowledge import EMBED_NAME

    app = wissen_app(start_workers=False)
    studio = app.state.studio
    with open_client(app) as c:
        assert c.post("/api/wissen/ordner", json={"pfad": str(knowledge_home / "Dokumente")}).status_code == 201
        run_until(studio, "fertig")
        # FakeEmbedder tells no name: EMBED_NAME (the GGUF model)
        assert {e["model"] for e in studio.wissen.index.snapshot().values()} == {EMBED_NAME}
        status = c.get("/api/wissen").json()["status"]
        assert status["backend"] is None and status["model"] == studio.einbettung.name == EMBED_NAME


def test_index_entries_without_model_count_as_mlx(tmp_path):
    from studio_server.knowledge import EMBED_NAME, LEGACY_MLX_EMBED_NAME, WissenIndex, index_model

    # entries without the key are from the MLX model of 2.0 and older: embedded again by llama.cpp
    assert index_model({}) == LEGACY_MLX_EMBED_NAME != EMBED_NAME and index_model({"model": "X"}) == "X"
    idx = WissenIndex(tmp_path / "index")
    vec = bow("Kaltmiete 840 Euro")
    base = {"pfad": "/a", "name": "a.md", "rel": "a.md", "ordner": "o-00000000", "kind": "text", "mtime_ns": 1, "size": 1}
    idx.put("a" * 24, {**base, "chunks": [{"text": "Kaltmiete 840 Euro"}]}, vec[None, :])
    idx.put("b" * 24, {**base, "name": "b.md", "chunks": [{"text": "Kaltmiete 840 Euro"}], "model": "Other (GGUF)"},
            vec[None, :])
    assert [h["name"] for h in idx.top(vec, min_score=0.1, model=LEGACY_MLX_EMBED_NAME)] == ["a.md"]
    assert idx.top(vec, min_score=0.1, model=EMBED_NAME) == []
    assert [h["name"] for h in idx.top(vec, min_score=0.1, model="Other (GGUF)")] == ["b.md"]
    assert {h["name"] for h in idx.top(vec, min_score=0.1)} == {"a.md", "b.md"}


def test_windows_folder_rules(tmp_path, monkeypatch):
    from studio_server import platform_support
    from studio_server.knowledge import _fold, _within

    home = tmp_path / "home"
    for rel in ("AppData/Roaming/x", "Documents/Verträge", "Desktop"):
        (home / rel).mkdir(parents=True)
    with monkeypatch.context() as m:
        m.setattr(os, "sep", "\\")
        assert _fold("C:\\Users\\Jan\\Documents\\") == "c:/users/jan/documents"
        assert _within("C:\\Users\\Jan\\Documents\\A", "c:\\users\\jan")  # type: ignore[arg-type]
        assert not _within("C:\\Users\\Janine", "C:\\Users\\Jan")  # type: ignore[arg-type]
    f = Folders(tmp_path / "ordner.json", home, [])
    with platform_support.simulate_os("windows"):
        with pytest.raises(WissenError) as info:
            f.check(str(home / "AppData" / "Roaming"))
        assert info.value.status == 422 and "AppData" in info.value.detail
        with pytest.raises(WissenError):
            f.browse(str(home / "AppData"))
        names = [e["name"] for e in f.browse(None)["ordner"]]
        assert "AppData" not in names and {"Documents", "Dokumente"} & set(names)
        from studio_server import i18n

        with i18n.use_lang("de"):
            # Explorer says "Desktop" in German, Finder says "Schreibtisch"
            assert f.display(home / "Desktop") == "~/Desktop" and f.display(home / "Documents") == "~/Dokumente"
        assert [s["pfad"] for s in f.shortcuts()] == [str(home / "Documents"), str(home / "Desktop")]
    with platform_support.simulate_os("macos"):
        from studio_server import i18n

        with i18n.use_lang("de"):
            assert f.display(home / "Desktop") == "~/Schreibtisch"


def test_linux_shortcuts_follow_the_xdg_user_folders(tmp_path):
    from studio_server import i18n, platform_support

    home = tmp_path / "home"
    for rel in ("Dokumente", "Schreibtisch", "Downloads", ".config"):
        (home / rel).mkdir(parents=True)
    (home / ".config" / "user-dirs.dirs").write_text(
        '# written by xdg-user-dirs-update\nXDG_DESKTOP_DIR="$HOME/Schreibtisch"\nXDG_DOCUMENTS_DIR="$HOME/Dokumente"\n'
        'XDG_DOWNLOAD_DIR="$HOME/Downloads"\nXDG_MUSIC_DIR="/elsewhere/Musik"\n', encoding="utf-8")
    f = Folders(tmp_path / "ordner.json", home, [])
    with platform_support.simulate_os("linux"), i18n.use_lang("en"):
        shortcuts = f.shortcuts()
    assert [s["name"] for s in shortcuts] == ["Dokumente", "Schreibtisch", "Downloads"]
    assert shortcuts[0]["pfad"] == str(home / "Dokumente")
