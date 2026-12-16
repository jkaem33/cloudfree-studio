"""Korrekturen aus dem Review des Bild-Pakets (16.12.2026).

Abbruch während der Vorbereitung, Eingaben vor dem Entladen prüfen, Decompression-Bomb,
Aufräumen ohne Fehler beim Hochladen, Download ohne Metadaten für JPEG, „Erneut“ mit Art,
Eingabebildern und Figuren, Szenen-Prompt bei Bearbeitungen.
"""

from __future__ import annotations

import io
import struct
import threading
import time
import zlib

import pytest
from PIL import Image

from studio_server import bildwerk
from studio_server.jobs import JobError

from conftest import wait_for
from test_bild import draft, jpeg_with_gps, job_state, upload
from test_jobs import make_manager, new_job, wait_until


# ---- Ablauf im JobManager ----------------------------------------------------------
@pytest.mark.anyio
async def test_cancel_during_prepare_does_not_start_the_engine(settings, fake_llm, fake_engine, log):
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    d = new_job(mgr, seed=7)
    await mgr.process(d)
    assert d["state"] == "fertig"
    ref = mgr.promote(d["id"])
    started = threading.Event()
    original = mgr._prepare_inputs

    def slow_prepare(job):
        started.set()
        time.sleep(0.4)
        return original(job)

    mgr._prepare_inputs = slow_prepare
    task = asyncio_task(mgr.process(ref))
    await wait_until(started.is_set)
    mgr.cancel(ref["id"])
    await task
    assert ref["state"] == "abgebrochen" and ref.get("error") is None
    assert log.count("engine.run") == 1  # nur der Entwurf
    assert wb.state == "frei"
    assert not list(settings.arbeit_dir.glob("eingabe-*"))  # Eingabeordner aufgeräumt


@pytest.mark.anyio
async def test_cancel_while_prepare_fails_is_not_a_failure(settings, fake_llm, fake_engine, log):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    d = new_job(mgr)
    await mgr.process(d)
    ref = mgr.promote(d["id"])
    started = threading.Event()

    def failing_prepare(job):
        started.set()
        time.sleep(0.3)
        raise JobError(404, "Das Ausgangsbild gibt es nicht mehr (Papierkorb?).")

    mgr._prepare_inputs = failing_prepare
    task = asyncio_task(mgr.process(ref))
    await wait_until(started.is_set)
    mgr.cancel(ref["id"])
    await task
    assert ref["state"] == "abgebrochen" and ref.get("error") is None


@pytest.mark.anyio
async def test_missing_source_fails_before_the_text_model_is_unloaded(settings, fake_llm, fake_engine, log):
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    d = new_job(mgr)
    await mgr.process(d)
    ref = mgr.promote(d["id"])
    assert mgr.images.delete(d["image_id"])  # Ausgangsbild in den Papierkorb
    await llm.ensure_loaded()
    log.clear()
    await mgr.process(ref)
    assert ref["state"] == "fehler" and "Ausgangsbild" in ref["error"]
    assert "llm.unload" not in log and "engine.run" not in log
    assert llm.state != "unloaded"


def asyncio_task(coro):
    import asyncio

    return asyncio.get_running_loop().create_task(coro)


# ---- Hochladen ------------------------------------------------------------------
def forged_png(width: int, height: int) -> bytes:
    """Kleine PNG-Datei, deren Kopf ein riesiges Bild behauptet (Decompression-Bomb)."""
    def chunk(kind: bytes, body: bytes) -> bytes:
        return struct.pack(">I", len(body)) + kind + body + struct.pack(">I", zlib.crc32(kind + body) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(b"\0" * 64)) + chunk(b"IEND", b"")


def test_huge_png_header_is_refused_with_422(client):
    r = upload(client, forged_png(20000, 20000), name="riesig.png")
    assert r.status_code == 422 and "zu groß" in r.json()["detail"]
    m = upload(client, forged_png(20000, 20000), name="maske.png", zweck="maske")
    assert m.status_code == 422 and "zu groß" in m.json()["detail"]


def test_big_jpeg_is_decoded_reduced(client):
    im = Image.new("RGB", (5000, 3000), (30, 90, 160))
    buf = io.BytesIO()
    im.save(buf, "JPEG", quality=70)
    r = upload(client, buf.getvalue(), name="gross.jpg")
    assert r.status_code == 201, r.text
    assert max(r.json()["width"], r.json()["height"]) <= bildwerk.PHOTO_MAX_SIDE


def test_cleanup_error_never_fails_an_upload(client):
    studio = client.app.state.studio

    def broken(*_a, **_kw):
        raise RuntimeError("dictionary changed size during iteration")

    studio.vorlagen.prune = broken
    assert upload(client, jpeg_with_gps()).status_code == 201


# ---- Download ohne Metadaten -------------------------------------------------------
def test_download_without_metadata_for_jpeg_gallery_images(client):
    studio = client.app.state.studio
    rec = studio.images.save(jpeg_with_gps(), {"prompt": "old import", "preset": "entwurf", "width": 300,
                                                "height": 200, "seed": 1}, "B-0099")
    assert rec["file"].endswith(".jpg")
    keep = client.get(f"/api/images/{rec['id']}/download")
    assert keep.status_code == 200 and keep.content[:2] == b"\xff\xd8"
    plain = client.get(f"/api/images/{rec['id']}/download?metadaten=false")
    assert plain.status_code == 200 and plain.headers["content-type"] == "image/png"
    assert "_ohne-metadaten.png" in plain.headers["content-disposition"]
    assert b"GPS" not in plain.content and b"Exif" not in plain.content
    with Image.open(io.BytesIO(plain.content)) as im:
        assert im.size == (200, 300)  # nach EXIF gedreht, dann ohne EXIF gespeichert
        assert not im.getexif() and "icc_profile" not in im.info


# ---- „Erneut“ ------------------------------------------------------------------------
def fail_next(fake_engine):
    fake_engine.configure(mode="fail")


def test_retry_of_an_edit_keeps_prompt_instruction_and_kind(client, fake_engine):
    d = draft(client)
    fail_next(fake_engine)
    job = client.post(f"/api/images/{d['image_id']}/aendern", json={"anweisung": "Schild sagt Café Luna"}).json()
    wait_for(lambda: job_state(client, job["id"]) == "fehler")
    fake_engine.configure(mode="ok")
    r = client.post(f"/api/jobs/{job['id']}/erneut")
    assert r.status_code == 201, r.text
    again = r.json()
    assert again["id"] != job["id"] and again["sheet"] != job["sheet"]
    assert (again["art"], again["prompt"], again["anweisung"], again["seed"]) == (
        "bearbeiten", job["prompt"], "Schild sagt Café Luna", job["seed"])
    assert again["prompt"].count("Keep everything else") == 1
    wait_for(lambda: job_state(client, again["id"]) == "fertig")
    assert fake_engine.calls[-1]["prompt"] == job["prompt"]
    # Ein fertiger Auftrag lässt sich nicht „erneut“ starten
    assert client.post(f"/api/jobs/{again['id']}/erneut").status_code == 409


def test_retry_keeps_photo_reference_and_figure(client, fake_engine):
    v = upload(client, jpeg_with_gps((800, 800))).json()
    client.post("/api/figuren", json={"name": "Mia", "beschreibung": "a woman with red hair", "vorlage_id": v["id"]})
    photo = upload(client, jpeg_with_gps((900, 600))).json()
    fail_next(fake_engine)
    job = client.post("/api/jobs", json={"prompt": "@Mia in a café", "preset": "entwurf", "width": 1216,
                                         "height": 896, "vorlage": {"id": photo["id"], "rolle": "referenz"}}).json()
    assert job["prompt_raw"] == "@Mia in a café" and len(job["references"]) == 2
    wait_for(lambda: job_state(client, job["id"]) == "fehler")
    fake_engine.configure(mode="ok")
    again = client.post(f"/api/jobs/{job['id']}/erneut").json()
    assert again["prompt"] == "Mia (a woman with red hair) in a café"
    assert sorted(r["art"] for r in again["references"]) == ["figur", "foto"]
    wait_for(lambda: job_state(client, again["id"]) == "fertig")
    assert len(fake_engine.calls[-1]["image_sizes"]) == 2
    image = client.get(f"/api/images/{client.get(f'/api/jobs/{again['id']}').json()['image_id']}").json()
    assert image["prompt_raw"] == "@Mia in a café"


def test_retry_refuses_when_the_source_is_gone(client, fake_engine):
    d = draft(client)
    fail_next(fake_engine)
    job = client.post(f"/api/images/{d['image_id']}/aendern", json={"anweisung": "Nacht"}).json()
    wait_for(lambda: job_state(client, job["id"]) == "fehler")
    fake_engine.configure(mode="ok")
    assert client.delete(f"/api/images/{d['image_id']}").status_code == 204
    r = client.post(f"/api/jobs/{job['id']}/erneut")
    assert r.status_code == 409 and "Ausgangsbild" in r.json()["detail"]


# ---- Szenen-Prompt bei Bearbeitungen ---------------------------------------------------
def test_edited_image_keeps_the_scene_prompt_for_final_and_retouch(client, fake_engine):
    d = draft(client, prompt="a watchmaker in his workshop")
    job = client.post(f"/api/images/{d['image_id']}/aendern", json={"anweisung": "make it night"}).json()
    wait_for(lambda: job_state(client, job["id"]) == "fertig")
    edited_id = client.get(f"/api/jobs/{job['id']}").json()["image_id"]
    edited = client.get(f"/api/images/{edited_id}").json()
    assert edited["prompt_scene"] == "a watchmaker in his workshop" and edited["anweisung"] == "make it night"
    # Final aus der Bearbeitung: Szene statt Anweisung als Prompt, Bild als Ausgang
    final = client.post(f"/api/jobs/{job['id']}/final").json()
    assert final["art"] == "verfeinern" and final["prompt"] == "a watchmaker in his workshop"
    assert final["source_image_id"] == edited_id
    # Bearbeitung einer Bearbeitung: Szene bleibt die des Originals
    again = client.post(f"/api/images/{edited_id}/aendern", json={"anweisung": "add snow"}).json()
    assert again["prompt_scene"] == "a watchmaker in his workshop"
