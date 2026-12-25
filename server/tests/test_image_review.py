"""Fixes from the review of the image package (2026-12-16).

Cancelling during preparation, checking inputs before unloading, decompression bomb,
cleanup without errors on upload, download without metadata for JPEG, "Again" with kind,
input images and characters, scene prompt for edits.
"""

from __future__ import annotations

import io
import json
import struct
import threading
import time
import zlib

import pytest
from PIL import Image

from studio_server import image_tools
from studio_server.jobs import JobError

from conftest import wait_for
from test_image import draft, jpeg_with_gps, job_state, upload
from test_knowledge import png_bytes
from test_jobs import make_manager, new_job, wait_until


def edit_of(mgr, done):
    """An order that needs the finished image of `done` as its source."""
    return mgr.create(prompt="make it night", preset="entwurf", width=0, height=0, art="bearbeiten",
                      source_image_id=done["image_id"], anweisung="make it night")


# ---- Flow in the JobManager ----------------------------------------------------------
@pytest.mark.anyio
async def test_cancel_during_prepare_does_not_start_the_engine(settings, fake_llm, fake_engine, log):
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    d = new_job(mgr, seed=7)
    await mgr.process(d)
    assert d["state"] == "fertig"
    ref = edit_of(mgr, d)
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
    assert log.count("engine.run") == 1  # only the source image
    assert wb.state == "frei"
    assert not list(settings.arbeit_dir.glob("eingabe-*"))  # input folder cleaned up


@pytest.mark.anyio
async def test_cancel_while_prepare_fails_is_not_a_failure(settings, fake_llm, fake_engine, log):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    d = new_job(mgr)
    await mgr.process(d)
    ref = edit_of(mgr, d)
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
    ref = edit_of(mgr, d)
    assert mgr.images.delete(d["image_id"])  # source image into the Trash
    await llm.ensure_loaded()
    log.clear()
    await mgr.process(ref)
    assert ref["state"] == "fehler" and "Ausgangsbild" in ref["error"]
    assert "llm.unload" not in log and "engine.run" not in log
    assert llm.state != "unloaded"


def asyncio_task(coro):
    import asyncio

    return asyncio.get_running_loop().create_task(coro)


# ---- Uploading ------------------------------------------------------------------
def forged_png(width: int, height: int) -> bytes:
    """Small PNG file whose header claims a huge image (decompression bomb)."""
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
    assert max(r.json()["width"], r.json()["height"]) <= image_tools.PHOTO_MAX_SIDE


def test_cleanup_error_never_fails_an_upload(client):
    studio = client.app.state.studio

    def broken(*_a, **_kw):
        raise RuntimeError("dictionary changed size during iteration")

    studio.vorlagen.prune = broken
    assert upload(client, jpeg_with_gps()).status_code == 201


# ---- Download without metadata -------------------------------------------------------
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
        assert im.size == (200, 300)  # rotated according to EXIF, then saved without EXIF
        assert not im.getexif() and "icc_profile" not in im.info


# ---- "Again" ------------------------------------------------------------------------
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
    # A finished job cannot be started "again"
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


# ---- Scene prompt for edits ---------------------------------------------------
def test_edited_image_keeps_the_scene_prompt_for_retouch(client, fake_engine):
    d = draft(client, prompt="a watchmaker in his workshop")
    job = client.post(f"/api/images/{d['image_id']}/aendern", json={"anweisung": "make it night"}).json()
    wait_for(lambda: job_state(client, job["id"]) == "fertig")
    edited_id = client.get(f"/api/jobs/{job['id']}").json()["image_id"]
    edited = client.get(f"/api/images/{edited_id}").json()
    assert edited["prompt_scene"] == "a watchmaker in his workshop" and edited["anweisung"] == "make it night"
    # Edit of an edit: the scene stays that of the original
    again = client.post(f"/api/images/{edited_id}/aendern", json={"anweisung": "add snow"}).json()
    assert again["prompt_scene"] == "a watchmaker in his workshop"


# ---- Files of a restored backup ---------------------------------------------------------
def test_damaged_metadata_does_not_break_the_gallery(client, settings):
    images = client.app.state.studio.images
    ids = [images.save(png_bytes(), {"prompt": "p", "preset": "entwurf"}, f"B-{i:04d}")["id"] for i in range(1, 5)]
    for image_id, change in zip(ids, ({"sterne": "viele"}, {"sterne": 1e999}, {"job_id": [], "parent_id": {}, "tags": 4},
                                      {"sheet": 7, "figuren": 1, "trashed_at": 3}), strict=True):
        path = settings.images_dir / f"{image_id}.json"
        path.write_text(json.dumps({**json.loads(path.read_text()), **change}))
    images._mtime = None
    page = client.get("/api/images", params={"q": "p"}).json()
    assert {i["id"] for i in page["items"]} == set(ids) and {i["sterne"] for i in page["items"]} <= {0, 5}
    assert images.by_sheet(99) == (None, False)
    assert images.delete_many(ids) == ids and len(images.trash_list()) == 4


def test_only_gallery_formats_are_decoded(client, settings):
    images = client.app.state.studio.images
    out = io.BytesIO()
    Image.new("RGB", (600, 400)).save(out, "BMP")
    file = images.save(out.getvalue(), {}, "B-0001")["file"]
    assert images.thumb_path(file) == settings.images_dir / file  # no preview: the file as it is
    with pytest.raises(OSError):
        image_tools.fit_cover(settings.images_dir / file, 64, 64, settings.images_dir / "x.png")


def test_compressed_png_text_is_unpacked_up_to_a_limit():
    def text(body):
        chunk = b"Description\x00\x01\x00\x00\x00" + body
        plain = image_tools.png_chunks(png_bytes())
        return image_tools.read_png_text(image_tools.build_png([plain[0], (b"iTXt", chunk), *plain[1:]]))

    assert text(zlib.compress("Füchse".encode())) == {"Description": "Füchse"}
    assert len(text(zlib.compress(bytes(50_000_000)))["Description"]) == image_tools.MAX_TEXT_BYTES
    assert text(b"no zlib") == {}
