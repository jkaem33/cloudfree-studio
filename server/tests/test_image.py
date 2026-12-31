"""Image package (2026-12-16): variants, formats, upscaling,
PNG metadata, favorites and search, Trash, templates, characters, editing and retouching.

Everything with the fake engine (conftest.FAKE_ENGINE); no real model.
"""

from __future__ import annotations

import io
import json
import os
import time
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import ExifTags, Image

from studio_server import image_tools, platform_support
from studio_server.engine import SIZES, UPSCALERS, RunOptions, build_argv, offline_violation
from studio_server.images import ImageStore

from conftest import wait_for, mode_is


# ---- Helpers -------------------------------------------------------------------
def job_state(client, job_id):
    return client.get(f"/api/jobs/{job_id}").json()["state"]


def run_job(client, payload):
    r = client.post("/api/jobs", json=payload)
    assert r.status_code == 201, r.text
    job = r.json()
    wait_for(lambda: job_state(client, job["id"]) in ("fertig", "fehler"))
    done = client.get(f"/api/jobs/{job['id']}").json()
    assert done["state"] == "fertig", done.get("error")
    return done


def draft(client, prompt="a watchmaker in his workshop", seed=42, **kw):
    return run_job(client, {"prompt": prompt, "preset": "entwurf", "width": 1216, "height": 896, "seed": seed, **kw})


def png_bytes(size=(64, 64), color=(10, 120, 200), mode="RGB") -> bytes:
    buf = io.BytesIO()
    Image.new(mode, size, color).save(buf, "PNG")
    return buf.getvalue()


def jpeg_with_gps(size=(300, 200)) -> bytes:
    im = Image.new("RGB", size, (200, 10, 10))
    exif = Image.Exif()
    exif[0x0112] = 6  # taken rotated by 90°
    exif[ExifTags.Base.GPSInfo] = {1: "N", 2: (52.0, 31.0, 12.0), 3: "E", 4: (13.0, 24.0, 0.0)}
    buf = io.BytesIO()
    im.save(buf, "JPEG", exif=exif)
    return buf.getvalue()


def upload(client, data: bytes, name="foto.jpg", zweck="foto"):
    return client.post(f"/api/vorlagen?name={name}&zweck={zweck}", content=data,
                       headers={"Content-Type": "application/octet-stream"})


def install_upscaler(fake_engine, factor=2):
    (fake_engine.models_dir / UPSCALERS[factor]).write_bytes(b"\0" * 2_000_000)


# ---- PNG metadata and file names ------------------------------------------------
def test_png_text_roundtrip_keeps_pixels():
    data = png_bytes((32, 16))
    tagged = image_tools.add_png_text(data, {"Description": "Ein Café – ünïcode", "parameters": "x\nSeed: 4"})
    texts = image_tools.read_png_text(tagged)
    assert texts["Description"] == "Ein Café – ünïcode" and "Seed: 4" in texts["parameters"]
    stripped = image_tools.strip_png_metadata(tagged)
    assert image_tools.read_png_text(stripped) == {}
    idat = lambda d: b"".join(b for k, b in image_tools.png_chunks(d) if k == b"IDAT")  # noqa: E731
    assert idat(stripped) == idat(data)
    with Image.open(io.BytesIO(tagged)) as im:
        assert im.size == (32, 16)


def test_download_name_is_speaking():
    meta = {"sheet": "B-0012", "preset": "final", "prompt": "A watchmaker in his workshop, warm light"}
    assert image_tools.download_name(meta) == "B-0012_final_watchmaker-his.png"
    assert image_tools.download_name({"sheet": "B-1", "preset": "entwurf", "prompt": "Über die Brücke"}) == \
        "B-1_entwurf_ueber-bruecke.png"
    assert image_tools.download_name({"sheet": "B-2", "art": "hochskalieren", "upscale": 4, "prompt": ""}) == \
        "B-2_x4_bild.png"


# ---- Formate -----------------------------------------------------------------
def test_new_formats_are_allowed_and_multiples_of_64(client):
    for name in ("vier-fuenf", "drei-zwei", "zwei-drei", "kino", "iphone"):
        w, h = SIZES[name]
        assert w % 64 == 0 and h % 64 == 0 and 0.9e6 < w * h < 1.25e6
        r = client.post("/api/jobs", json={"prompt": "x", "width": w, "height": h})
        assert r.status_code == 201, (name, r.text)
    bad = client.post("/api/jobs", json={"prompt": "x", "width": 1000, "height": 1000})
    assert bad.status_code == 422 and "960×1216" in bad.json()["detail"]
    sizes = {s["id"] for s in client.get("/api/presets").json()["sizes"]}
    assert {"kino", "iphone", "vier-fuenf"} <= sizes


# ---- Images of older versions ----------------------------------------------------
def test_a_draft_and_its_final_from_an_older_version_stay_a_pair(client):
    d = draft(client)
    store = client.app.state.studio.images
    final = store.save(png_bytes(), {"prompt": "x", "preset": "final", "art": "verfeinern", "steps": 24,
                                     "source_image_id": d["image_id"], "model_name": "Qwen Image 2.1"}, "B-0002")
    image = client.get(f"/api/images/{final['id']}").json()
    assert image["draft"]["id"] == d["image_id"] and image["model_name"] == "Qwen Image 2.1"
    assert client.get(f"/api/images/{d['image_id']}").json()["final_id"] == final["id"]
    stacked = client.get("/api/images?stapeln=true").json()
    assert [i["id"] for i in stacked["items"]] == [final["id"]] and stacked["total_all"] == 2
    assert stacked["counts"]["alle"] == 2 and stacked["counts"]["gestapelt"] == 1


def test_refining_a_draft_is_gone_and_says_why(client, fake_engine):
    d = draft(client)
    for r in (client.post(f"/api/jobs/{d['id']}/final", json={"strength": 0.4}),
              client.post("/api/jobs", json={"prompt": "x", "art": "verfeinern", "source_image_id": d["image_id"]})):
        assert r.status_code == 410 and "Qwen Image 2.1 Turbo" in r.json()["detail"]
    # An older client that still orders "final" from text gets the one way there is
    old = client.post("/api/jobs", json={"prompt": "x", "preset": "final"}).json()
    assert old["preset"] == "entwurf" and old["steps"] == 8


# ---- Variants -----------------------------------------------------------------
def test_variants_are_four_single_jobs_with_consecutive_seeds(client, fake_engine):
    r = client.post("/api/jobs/varianten", json={"prompt": "a lighthouse", "seed": 4294967294, "anzahl": 4})
    assert r.status_code == 201
    body = r.json()
    jobs = body["jobs"]
    assert [j["seed"] for j in jobs] == [4294967294, 4294967295, 0, 1]
    assert {j["group"] for j in jobs} == {body["group"]} and [j["group_index"] for j in jobs] == [1, 2, 3, 4]
    assert len({j["sheet"] for j in jobs}) == 4
    for j in jobs:
        wait_for(lambda j=j: job_state(client, j["id"]) == "fertig")
    # every run on its own with batchCount 1 (the CLI ignores batchCount, lab d)
    assert all(json.loads(c["argv"][c["argv"].index("--config-json") + 1])["batchCount"] == 1
               for c in fake_engine.calls)
    group = client.get(f"/api/images?gruppe={body['group']}").json()
    assert group["total"] == 4 and {i["group_size"] for i in group["items"]} == {4}
    assert client.post("/api/jobs/varianten", json={"prompt": "x", "anzahl": 5}).status_code == 422


# ---- PNG metadata and download ------------------------------------------------------
def test_saved_png_has_metadata_and_download_can_strip_it(client, settings):
    d = draft(client, prompt="Uhrmacher in der Werkstatt")
    image = client.get(f"/api/images/{d['image_id']}").json()
    stored = (settings.bilder_dir / image["file"]).read_bytes()
    texts = image_tools.read_png_text(stored)
    assert texts["Description"] == "Uhrmacher in der Werkstatt"
    assert "Seed: 42" in texts["parameters"] and "Steps: 8" in texts["parameters"]
    assert "Qwen Image 2.1 Turbo" in texts["parameters"] and str(settings.home) not in stored.decode("latin-1")
    with_meta = client.get(f"/api/images/{image['id']}/download")
    assert with_meta.status_code == 200
    assert 'filename="B-0001_entwurf_uhrmacher-werkstatt.png"' in with_meta.headers["content-disposition"]
    assert image_tools.read_png_text(with_meta.content)["Description"] == "Uhrmacher in der Werkstatt"
    plain = client.get(f"/api/images/{image['id']}/download?metadaten=false")
    assert image_tools.read_png_text(plain.content) == {}
    assert "_ohne-metadaten.png" in plain.headers["content-disposition"]
    with Image.open(io.BytesIO(plain.content)) as a, Image.open(io.BytesIO(stored)) as b:
        assert a.tobytes() == b.tobytes()


def test_download_adds_metadata_to_older_images(tmp_path):
    store = ImageStore(tmp_path / "bilder", tmp_path / "papierkorb", tmp_path / "vorschau")
    rec = store.save(png_bytes(), {"prompt": "old", "preset": "entwurf", "width": 64, "height": 64, "seed": 3}, "B-0007")
    data = (store.dir / rec["file"]).read_bytes()
    assert image_tools.read_png_text(data) == {}
    added = image_tools.add_png_text(data, image_tools.metadata_items(rec))
    assert image_tools.read_png_text(added)["Title"] == "B-0007"


# ---- Favorites, stars, search, filters ----------------------------------------------------
def make_store(tmp_path, n=5):
    store = ImageStore(tmp_path / "bilder", tmp_path / "papierkorb", tmp_path / "vorschau")
    prompts = ["Brücke im Nebel", "a fox", "Café Luna sign", "a red fox at night", "Leuchtturm"]
    out = []
    for i in range(n):
        out.append(store.save(png_bytes(), {"prompt": prompts[i % len(prompts)], "preset": "final" if i % 2 else "entwurf",
                                             "width": 64, "height": 64, "seed": i}, f"B-{i + 1:04d}"))
        time.sleep(0.002)
    return store, out


def test_filters_and_search_work_across_pages(tmp_path):
    store, recs = make_store(tmp_path)
    # force different IDs (same second)
    ids = [r["id"] for r in recs]
    assert len(set(ids)) == 5
    store.update(ids[1], favorit=True)
    store.update(ids[3], favorit=True, sterne=4)
    page = store.list(limit=1, favorit=True)
    assert page["total"] == 2 and len(page["items"]) == 1 and page["next_cursor"]
    page2 = store.list(cursor=page["next_cursor"], limit=1, favorit=True)
    assert {page["items"][0]["id"], page2["items"][0]["id"]} == {ids[1], ids[3]} and page2["next_cursor"] is None
    assert store.list(q="FOX")["total"] == 2
    assert store.list(q="brucke")["total"] == 1  # found without the umlaut
    assert store.list(q="fox night")["total"] == 1
    assert store.list(preset="final")["total"] == 2
    assert store.list(sterne=3)["total"] == 1
    assert store.counts() == {"alle": 5, "gestapelt": 5, "entwurf": 3, "final": 2, "favoriten": 2, "sterne": 1, "papierkorb": 0}
    # the favorite is in the .json
    raw = json.loads((store.dir / f"{ids[3]}.json").read_text())
    assert raw["favorit"] is True and raw["sterne"] == 4 and "url" not in raw


def test_several_images_come_as_one_zip(client, settings):
    ids = [draft(client, prompt=prompt)["image_id"] for prompt in ("a fox", "a bridge", "a cake")]
    ask = lambda query: client.get(f"/api/images/zip?ids={','.join([ids[0], ids[1], ids[0], 'gone'])}{query}")  # noqa: E731
    r = ask("&lang=de")
    assert r.headers["content-type"] == "application/zip" and 'filename="Bilder aus Cloudfree Studio 2' in r.headers["content-disposition"]
    full = zipfile.ZipFile(io.BytesIO(r.content))
    single = client.get(f"/api/images/{ids[0]}/download")
    names = full.namelist()
    assert len(names) == 2 and f'"{names[0]}"' in single.headers["content-disposition"] and full.read(names[0]) == single.content
    share = zipfile.ZipFile(io.BytesIO(ask("&metadaten=false").content))
    assert "Description" not in image_tools.read_png_text(share.read(share.namelist()[1]))
    # one that cannot be read is named, the others are there
    (settings.bilder_dir / f"{ids[1]}.png").write_bytes(b"broken")
    left = zipfile.ZipFile(io.BytesIO(ask("&metadaten=false&lang=en").content))
    assert left.namelist() == [names[0], "README.txt"] and names[1][:-4] in left.read("README.txt").decode()
    assert client.get("/api/images/zip?ids=gone").status_code == 404


def test_patch_image_via_api(client):
    d = draft(client)
    r = client.patch(f"/api/images/{d['image_id']}", json={"favorit": True, "sterne": 5})
    assert r.status_code == 200 and r.json()["favorit"] is True and r.json()["sterne"] == 5
    assert client.patch(f"/api/images/{d['image_id']}", json={"sterne": 6}).status_code == 422
    assert client.patch("/api/images/gibtsnicht", json={"favorit": True}).status_code == 404
    listing = client.get("/api/images?favorit=true").json()
    assert listing["total"] == 1 and listing["counts"]["favoriten"] == 1


# ---- Trash -------------------------------------------------------------------
def test_trash_lists_and_restores_under_the_same_id(client, settings):
    d = draft(client)
    image = client.get(f"/api/images/{d['image_id']}").json()
    client.patch(f"/api/images/{image['id']}", json={"favorit": True})
    assert client.delete(f"/api/images/{image['id']}").status_code == 204
    trash = client.get("/api/papierkorb").json()["items"]
    assert len(trash) == 1 and trash[0]["image_id"] == image["id"] and trash[0]["trashed_at"]
    assert client.get(trash[0]["thumb_url"]).status_code == 200
    assert client.get(trash[0]["url"]).status_code == 200
    assert client.get("/api/images").json()["counts"]["papierkorb"] == 1
    back = client.post(f"/api/papierkorb/{trash[0]['id']}/wiederherstellen")
    assert back.status_code == 200
    restored = back.json()
    assert restored["id"] == image["id"] and restored["favorit"] is True
    assert client.get("/api/papierkorb").json()["items"] == []
    assert client.get(restored["url"]).status_code == 200
    assert client.post(f"/api/papierkorb/{trash[0]['id']}/wiederherstellen").status_code == 404
    assert "trashed_at" not in json.loads((settings.bilder_dir / f"{image['id']}.json").read_text())


def test_the_trash_is_emptied_into_the_trash_of_the_computer(client, settings, tmp_path, monkeypatch):
    bin_ = tmp_path / "bin"
    monkeypatch.setenv("STUDIO_TRASH_DIR", str(bin_))
    for prompt in ("a fox", "a bridge", "a cake"):
        assert client.delete(f"/api/images/{draft(client, prompt=prompt)['image_id']}").status_code == 204
    rows = client.get("/api/papierkorb").json()["items"]
    assert all(r["bytes"] > 0 for r in rows)  # the question names the space, also for pictures of older versions
    files = {r["id"]: (settings.images_trash_dir / r["url"].rsplit("/", 1)[1]).read_bytes() for r in rows}
    assert client.get(rows[0]["thumb_url"]).status_code == 200 and rows[0]["bytes"] == len(files[rows[0]["id"]])
    # one, or all that the page named: the picture and its note go together
    assert client.post("/api/papierkorb/leeren", json={"ids": [rows[0]["id"]]}).json() == {"count": 1, "folder": None}
    assert {r["id"] for r in client.get("/api/papierkorb").json()["items"]} == {r["id"] for r in rows[1:]}
    assert client.get(rows[0]["thumb_url"]).status_code == 404
    left = [r["id"] for r in rows]
    assert client.post("/api/papierkorb/leeren", json={"ids": left}).json()["count"] == 2
    assert client.post("/api/papierkorb/leeren", json={"ids": left}).status_code == 404
    assert client.get("/api/images").json()["counts"]["papierkorb"] == 0
    assert len(list(bin_.iterdir())) == 2 and {p.read_bytes() for p in bin_.rglob("*.png")} == set(files.values())
    assert len(list(bin_.rglob("*.json"))) == 3
    assert not [p for p in settings.images_trash_dir.iterdir() if p.suffix in (".png", ".json") and p.name[0] != "."]


def test_emptying_the_trash_puts_everything_back_when_it_fails_and_says_where_it_went_without_one(tmp_path, monkeypatch):
    store, recs = make_store(tmp_path, 4)
    store.delete_many([r["id"] for r in recs])
    ids = [r["id"] for r in store.trash_list()]
    before = sorted(p.name for p in store.trash.iterdir())

    def refuse(path):
        raise PermissionError(path)

    with monkeypatch.context() as patch:
        patch.setattr(platform_support, "move_to_trash", refuse)
        with pytest.raises(OSError):
            store.hand_over(ids, "Images")
    assert sorted(p.name for p in store.trash.iterdir()) == before and store.trash_count() == 4
    # a drive without a Trash, and more than one folder may hold on Windows
    monkeypatch.setattr(platform_support, "move_to_trash", platform_support._trash_beside)
    size = max((store.trash / f"{i}.png").stat().st_size for i in ids)
    monkeypatch.setattr(platform_support, "RECYCLE_MAX_BYTES", size * 2.5)
    assert store.hand_over(ids, "Images") == (4, store.trash / ".trash")
    assert [len(list(p.glob("*.png"))) for p in (store.trash / ".trash").iterdir()] == [2, 2]
    assert store.trash_count() == 0


def test_restore_by_old_image_id_after_a_name_clash(tmp_path):
    store, recs = make_store(tmp_path, 1)
    rec = recs[0]
    store.trash.mkdir(parents=True, exist_ok=True)
    (store.trash / f"{rec['id']}.json").write_text("{}")  # name clash: the entry becomes <id>-2
    (store.trash / rec["file"]).write_bytes(b"alt")
    assert store.delete(rec["id"])
    restored = store.restore(rec["id"])
    assert restored is not None and restored["id"] == rec["id"]
    with Image.open(store.dir / restored["file"]) as im:
        assert im.size == (64, 64)


def test_trash_restore_of_old_entries_without_trash_file(tmp_path):
    store, recs = make_store(tmp_path, 1)
    rec = recs[0]
    store.trash.mkdir(parents=True, exist_ok=True)
    # this is how the Trash looked before 12-16: file and .json simply moved
    os.replace(store.dir / rec["file"], store.trash / rec["file"])
    os.replace(store.dir / f"{rec['id']}.json", store.trash / f"{rec['id']}.json")
    assert [e["id"] for e in store.trash_list()] == [rec["id"]]
    assert store.restore(rec["id"])["id"] == rec["id"]
    assert store.get(rec["id"]) is not None


# ---- Templates (own photos) ---------------------------------------------------------
def test_photo_upload_strips_exif_and_gps_and_rotates(client, settings):
    r = upload(client, jpeg_with_gps())
    assert r.status_code == 201, r.text
    meta = r.json()
    assert (meta["width"], meta["height"]) == (200, 300)  # rotated according to EXIF
    stored = settings.daten_dir / "vorlagen" / f"{meta['id']}.png"
    assert mode_is(stored, 0o600)
    assert mode_is(settings.daten_dir / "vorlagen", 0o700)
    data = stored.read_bytes()
    with Image.open(io.BytesIO(data)) as im:
        assert not im.getexif() and "exif" not in im.info
    assert b"GPS" not in data and image_tools.read_png_text(data) == {}
    assert client.get(meta["url"]).status_code == 200


def test_heic_photo_is_accepted(client):
    import pillow_heif

    buf = io.BytesIO()
    pillow_heif.from_pillow(Image.new("RGB", (320, 240), (0, 200, 0))).save(buf, quality=80)
    r = upload(client, buf.getvalue(), name="IMG_0001.HEIC")
    assert r.status_code == 201, r.text
    assert (r.json()["width"], r.json()["height"]) == (320, 240)


def test_bad_uploads_are_refused_in_german(client):
    assert upload(client, b"not an image").status_code == 422
    assert upload(client, png_bytes((16, 16))).json()["detail"].startswith("Das Bild ist zu klein")
    assert upload(client, b"x", zweck="unsinn").status_code == 422


def test_photo_as_canvas_and_as_reference(client, fake_engine):
    v = upload(client, jpeg_with_gps((900, 600))).json()
    run_job(client, {"prompt": "as an oil painting", "preset": "entwurf", "width": 1216, "height": 896,
                     "vorlage": {"id": v["id"], "rolle": "ausgang", "staerke": 0.9}})
    call = fake_engine.calls[-1]
    assert call["image_sizes"] == [[1216, 896]] and call["strength"] == 0.9
    # reference: a different aspect ratio than the output, otherwise it would become canvas
    run_job(client, {"prompt": "a man in a café", "preset": "entwurf", "width": 1024, "height": 1024,
                     "vorlage": {"id": v["id"], "rolle": "referenz"}})
    call = fake_engine.calls[-1]
    assert call["image_sizes"] == [[768, 1024]] and call["strength"] == 1.0
    bad = client.post("/api/jobs", json={"prompt": "x", "vorlage": {"id": v["id"], "rolle": "ausgang", "staerke": 0.1}})
    assert bad.status_code == 422
    gone = client.post("/api/jobs", json={"prompt": "x", "vorlage": {"id": "v-0000000000000000"}})
    assert gone.status_code == 422


def test_unused_templates_are_pruned_after_a_day(client, settings):
    studio = client.app.state.studio
    a = upload(client, jpeg_with_gps()).json()
    b = upload(client, jpeg_with_gps()).json()
    studio.figuren.create({"name": "Mia", "vorlage_id": b["id"]})
    removed = studio.prune_vorlagen(now=time.time() + 2 * 24 * 3600)
    assert removed == 1
    assert studio.vorlagen.get(a["id"]) is None and studio.vorlagen.get(b["id"]) is not None


# ---- Characters ----------------------------------------------------------------------
def test_figures_expand_in_prompt_and_add_their_reference(client, fake_engine):
    v = upload(client, jpeg_with_gps((800, 800))).json()
    r = client.post("/api/figuren", json={"name": "Mia", "beschreibung": "a woman with red curly hair", "vorlage_id": v["id"]})
    assert r.status_code == 201
    assert client.post("/api/figuren", json={"name": "mia"}).status_code == 409
    assert client.post("/api/figuren", json={"name": "zwei Wörter"}).status_code == 422
    done = run_job(client, {"prompt": "@Mia reads in a café, @Unbekannt waves", "preset": "entwurf",
                            "width": 1216, "height": 896})
    call = fake_engine.calls[-1]
    assert call["prompt"] == "Mia (a woman with red curly hair) reads in a café, @Unbekannt waves"
    assert call["image_sizes"] == [[1024, 1024]]
    image = client.get(f"/api/images/{done['image_id']}").json()
    assert image["figuren"] == ["Mia"]
    client.post("/api/figuren", json={"name": "Tom"})
    client.post("/api/figuren", json={"name": "Ole"})
    three = client.post("/api/jobs", json={"prompt": "@Mia @Tom @Ole"})
    assert three.status_code == 422
    listing = client.get("/api/figuren").json()["figuren"]
    assert [f["name"] for f in listing] == ["Mia", "Tom", "Ole"] and listing[0]["bild_url"]
    assert client.delete(f"/api/vorlagen/{v['id']}").status_code == 409


# ---- Similar pictures ------------------------------------------------------------------
def similar(client, image_id: str) -> dict:
    r = client.post(f"/api/images/{image_id}/aehnliche")
    assert r.status_code == 201, r.text
    return r.json()


def finish(client, job: dict) -> dict:
    wait_for(lambda: job_state(client, job["id"]) in ("fertig", "fehler"))
    done = client.get(f"/api/jobs/{job['id']}").json()
    assert done["state"] == "fertig", done["error"]
    return client.get(f"/api/images/{done['image_id']}").json()


def test_similar_pictures_keep_photo_strength_and_project(client, fake_engine):
    project = client.post("/api/projekte", json={"name": "Garten", "stil": "watercolor painting"}).json()
    photo = upload(client, png_bytes((900, 1200), (120, 80, 60))).json()
    image = finish(client, client.post("/api/jobs", json={
        "prompt": "Eine Rose", "seed": 7, "projekt_id": project["id"],
        "vorlage": {"id": photo["id"], "rolle": "ausgang", "staerke": 0.4}}).json())
    assert image["vorlage"] == {"id": photo["id"], "rolle": "ausgang", "staerke": 0.4}
    made = similar(client, image["id"])
    assert made["photo_kept"] is True and [j["seed"] for j in made["jobs"]] == [8, 9, 10, 11]
    for job in made["jobs"]:
        assert job["art"] == "vorlage" and job["strength"] == 0.4 and job["vorlage"]["id"] == photo["id"]
        assert job["projekt_id"] == project["id"] and "watercolor painting" in job["prompt"]
    again = finish(client, made["jobs"][0])
    assert again["projekt_id"] == project["id"] and fake_engine.calls[-1]["strength"] == 0.4

    # Studio keeps its copy of a photo for a day. After that the picture made from it is the start
    for job in made["jobs"][1:]:
        client.delete(f"/api/jobs/{job['id']}")
    assert client.delete(f"/api/vorlagen/{photo['id']}").status_code == 204
    later = similar(client, image["id"])
    assert later["photo_kept"] is False
    assert all(j["art"] == "vorlage" and j["strength"] == 0.4 and j["vorlage"]["id"] != photo["id"] for j in later["jobs"])


def test_similar_pictures_without_their_project_keep_its_style(client):
    project = client.post("/api/projekte", json={"name": "Garten", "stil": "watercolor painting"}).json()
    image = finish(client, client.post("/api/jobs", json={"prompt": "Eine Rose", "projekt_id": project["id"]}).json())
    client.delete(f"/api/projekte/{project['id']}")
    jobs = similar(client, image["id"])["jobs"]
    assert all(j["prompt"] == image["prompt"] and "watercolor" in j["prompt"] and not j.get("projekt_id") for j in jobs)


def test_similar_pictures_of_a_cut_picture_have_its_shape(client):
    source = finish(client, client.post("/api/jobs", json={"prompt": "Eine Rose"}).json())
    buf = io.BytesIO()
    Image.effect_noise((900, 300), 80).convert("RGB").save(buf, "PNG")
    client.post(f"/api/workspace/picture?source_image_id={source['id']}", content=buf.getvalue(),
                headers={"Content-Type": "image/png"}).raise_for_status()
    cut = client.get("/api/images").json()["items"][0]
    # The description and where it came from stay with the copy from the image editor
    assert cut["prompt"] == "Eine Rose" and cut["source"]["id"] == source["id"] and cut["art"] == "werkzeug"
    jobs = similar(client, cut["id"])["jobs"]
    assert {(j["width"], j["height"]) for j in jobs} == {image_tools.working_size(900, 300)}
    assert client.post("/api/images/nope/aehnliche").status_code == 404


# ---- Editing and retouching ---------------------------------------------------------
def test_edit_by_instruction_uses_turbo_strength_one(client, fake_engine):
    d = draft(client)
    r = client.post(f"/api/images/{d['image_id']}/aendern", json={"anweisung": "Schild sagt Café Luna"})
    assert r.status_code == 201
    job = r.json()
    assert job["art"] == "bearbeiten" and job["seed"] == 42 and job["width"] == 1216
    wait_for(lambda: job_state(client, job["id"]) == "fertig")
    call = fake_engine.calls[-1]
    argv = call["argv"]
    assert argv[argv.index("--model") + 1] == "qwen_image_2.1_turbo_i8x.ckpt"
    assert call["strength"] == 1.0 and call["image_sizes"] == [[1216, 896]]
    assert call["prompt"] == "Schild sagt Café Luna. Keep everything else in the picture exactly the same."
    image = client.get(f"/api/images/{client.get(f'/api/jobs/{job['id']}').json()['image_id']}").json()
    assert image["art"] == "bearbeiten" and image["source"]["id"] == d["image_id"]
    assert image["anweisung"] == "Schild sagt Café Luna"


def test_masked_retouch_keeps_everything_outside_the_mask(client, fake_engine, settings):
    d = draft(client)
    source = client.get(f"/api/images/{d['image_id']}").json()
    mask = Image.new("RGBA", (1216, 896), (0, 0, 0, 0))
    for x in range(500, 700):
        for y in range(300, 500):
            mask.putpixel((x, y), (255, 0, 0, 255))
    buf = io.BytesIO()
    mask.save(buf, "PNG")
    m = upload(client, buf.getvalue(), name="maske.png", zweck="maske").json()
    assert m["zweck"] == "maske" and 0.03 < m["anteil"] < 0.04
    # The engine returns a different image than the original (rotated gradient)
    fake_engine.configure(mode="invert")
    job = client.post(f"/api/images/{d['image_id']}/aendern", json={"anweisung": "a sign", "mask_id": m["id"]}).json()
    assert job["art"] == "retusche"
    wait_for(lambda: job_state(client, job["id"]) == "fertig")
    fake_engine.configure(mode="ok")
    done = client.get(f"/api/jobs/{job['id']}").json()
    call = fake_engine.calls[-1]
    assert call["image_modes"] == ["RGBA"] and call["strength"] == 1.0
    # Retouch: the instruction plus the original's scene
    assert call["prompt"] == "a sign\n\na watchmaker in his workshop"
    result = client.get(f"/api/images/{done['image_id']}").json()
    with Image.open(settings.bilder_dir / source["file"]) as a, Image.open(settings.bilder_dir / result["file"]) as b:
        orig, new = a.convert("RGB"), b.convert("RGB")
        # outside the mask and its soft edge: bit-identical with the original
        changed = np.argwhere((np.asarray(orig) != np.asarray(new)).any(axis=2))
        assert changed.min(axis=0).tolist() >= [298, 498] and (changed.max(axis=0) <= [501, 701]).all()
        # in the middle of the mask: the new result
        assert orig.getpixel((600, 400)) != new.getpixel((600, 400))
    empty = upload(client, png_bytes((1216, 896), (0, 0, 0, 0), "RGBA"), name="leer.png", zweck="maske").json()
    r = client.post(f"/api/images/{d['image_id']}/aendern", json={"anweisung": "x", "mask_id": empty["id"]})
    assert r.status_code == 422 and "leer" in r.json()["detail"]


def blend(folder, orig, new, mask, **more):
    for name, pixels in (("o.png", orig), ("n.png", new), ("m.png", mask)):
        Image.fromarray(np.clip(np.rint(pixels), 0, 255).astype(np.uint8)).save(folder / name)
    image_tools.blend_back(folder / "o.png", folder / "n.png", folder / "m.png", folder / "out.png", **more)
    with Image.open(folder / "out.png") as out:
        return np.asarray(out.convert("RGB"), int)


def test_blend_back_stays_inside_the_mask(tmp_path):
    orig = np.full((128, 128, 3), (10, 20, 30))
    new = np.full((128, 128, 3), (200, 100, 50))
    mask = np.zeros((128, 128))
    mask[48:80, 48:80] = 255
    out = blend(tmp_path, orig, new, mask)
    assert (out[64, 64] == (200, 100, 50)).all()
    changed = (out != orig).any(axis=2)
    changed[46:82, 46:82] = False
    assert not changed.any()
    # soft, and most of it inside: no step from one pixel to the next over a fifth of the difference
    edge = out[64, 40:64, 0]
    assert (np.diff(edge) >= 0).all() and np.diff(edge).max() <= 0.2 * 190 + 1
    assert edge[7] < 10 + 190 * 0.35 and edge[14] > 10 + 190 * 0.9


@pytest.mark.parametrize("wide", [1, 4, 8])
def test_blend_back_takes_a_thin_stroke_whole(tmp_path, wide):
    mask = np.zeros((128, 128))
    mask[60:60 + wide, 20:100] = 255
    out = blend(tmp_path, np.full((128, 128, 3), 20), np.full((128, 128, 3), 220), mask)
    assert out[60 + wide // 2, 60, 0] >= 215
    assert (np.delete(out, slice(54, 66 + wide), axis=0) == 20).all()


@pytest.mark.parametrize("shift", [(18, -12, 9), (-40, -40, -40), (0, 0, 0)])
def test_blend_back_matches_the_surroundings(tmp_path, shift):
    """The engine's picture is a little brighter or more red everywhere: the edge must not show."""
    noise = np.random.default_rng(7).normal(0, 2, (300, 400, 1))
    sky = np.linspace(90, 190, 400)[None, :, None] + noise + (0, 10, 25)
    new = sky + shift
    new[130:170, 180:220] = (230, 40, 30)  # what the person asked for
    new[95:108, 200:260] = (250, 250, 250)  # and a piece of it beyond the mask
    mask = np.zeros((300, 400))
    mask[100:200, 140:260] = 255
    out = blend(tmp_path, sky, new, mask)
    seam = np.abs(out - np.rint(sky))[96:204, 136:264]
    seam[:12, 60:] = seam[34:74, 44:84] = 0  # the two new things
    assert seam.max() <= 2
    assert np.abs(out[150, 200] - np.clip(np.subtract((230, 40, 30), shift), 0, 255)).max() <= 2


def test_blend_back_measures_nothing_where_the_pictures_differ(tmp_path):
    orig, new, mask = np.full((200, 200, 3), 200), np.full((200, 200, 3), 60), np.zeros((200, 200))
    mask[60:140, 60:140] = 255
    assert (blend(tmp_path, orig, new, mask)[100, 100] == 60).all()
    # a mask over everything has no surroundings
    assert (blend(tmp_path, orig, orig - 20, np.full((200, 200), 255))[100, 100] == 180).all()


# ---- Upscaling --------------------------------------------------------------
def test_upscale_needs_the_file_and_doubles_the_size(client, fake_engine):
    d = draft(client)
    missing = client.post(f"/api/images/{d['image_id']}/hochskalieren", json={"faktor": 2})
    assert missing.status_code == 409 and "realesrgan_x2plus_f16.ckpt" in missing.json()["detail"]
    install_upscaler(fake_engine)
    assert client.get("/api/presets").json()["hochskalieren"] == [2]
    job = client.post(f"/api/images/{d['image_id']}/hochskalieren", json={"faktor": 2}).json()
    assert job["art"] == "hochskalieren" and job["steps"] == 0 and job["expected_seconds"] == 15
    wait_for(lambda: job_state(client, job["id"]) == "fertig")
    call = fake_engine.calls[-1]
    cfg = json.loads(call["argv"][call["argv"].index("--config-json") + 1])
    assert cfg["upscaler"] == "realesrgan_x2plus_f16.ckpt" and cfg["upscalerScaleFactor"] == 2
    assert call["strength"] == 0.0 and call["image_sizes"] == [[1216, 896]]
    done = client.get(f"/api/jobs/{job['id']}").json()
    image = client.get(f"/api/images/{done['image_id']}").json()
    assert (image["width"], image["height"]) == (2432, 1792) and image["upscale"] == 2
    assert image["model_name"] == "Qwen Image 2.1 Turbo" and image["steps"] == 8 and image["preset"] == "entwurf"
    again = client.post(f"/api/images/{image['id']}/hochskalieren", json={"faktor": 2})
    assert again.status_code == 422
    # An enlarged picture can be changed too: the engine works in its usual size, and because all of it
    # is new, the result has that size as well
    edit = client.post(f"/api/images/{image['id']}/aendern", json={"anweisung": "x"})
    assert edit.status_code == 201 and (edit.json()["width"], edit.json()["height"]) == (1216, 896)
    wait_for(lambda: job_state(client, edit.json()["id"]) == "fertig")
    changed = client.get(f"/api/images/{client.get(f'/api/jobs/{edit.json()['id']}').json()['image_id']}").json()
    assert (changed["width"], changed["height"]) == (1216, 896)


def saved_picture(client, picture: Image.Image) -> dict:
    """A picture from the image editor: any size, and clear where something was cut out."""
    buf = io.BytesIO()
    picture.save(buf, "PNG")
    client.post("/api/workspace/picture", content=buf.getvalue(),
                headers={"Content-Type": "image/png"}).raise_for_status()
    return client.get("/api/images").json()["items"][0]


def change(client, source: dict, mask: Image.Image | str | None = None) -> dict:
    body = {"anweisung": "a sign"}
    if isinstance(mask, str):
        body["mask_id"] = mask
    elif mask is not None:
        buf = io.BytesIO()
        mask.save(buf, "PNG")
        body["mask_id"] = upload(client, buf.getvalue(), name="maske.png", zweck="maske").json()["id"]
    r = client.post(f"/api/images/{source['id']}/aendern", json=body)
    assert r.status_code == 201, r.text
    wait_for(lambda: job_state(client, r.json()["id"]) in ("fertig", "fehler"), timeout=30)
    done = client.get(f"/api/jobs/{r.json()['id']}").json()
    assert done["state"] == "fertig", done["error"]
    return client.get(f"/api/images/{done['image_id']}").json()


def marked(size: tuple[int, int], box: tuple[int, int, int, int]) -> Image.Image:
    mask = Image.new("RGBA", size, (0, 0, 0, 0))
    mask.paste((255, 0, 0, 255), box)
    return mask


@pytest.mark.parametrize("size", [(100, 70), (1000, 700), (640, 1600)])
def test_a_cut_picture_keeps_its_size_when_it_is_changed(client, fake_engine, settings, size):
    source = saved_picture(client, Image.effect_noise(size, 80).convert("RGB"))
    result = change(client, source)
    assert (result["width"], result["height"]) == size
    with Image.open(settings.images_dir / result["file"]) as im:
        assert im.size == size
    assert fake_engine.calls[-1]["image_sizes"] == [list(image_tools.working_size(*size))]


@pytest.mark.parametrize("size", [(100, 70), (1216, 896), (1080, 1350), (4864, 3584), (6144, 512), (300, 6144)])
def test_the_working_size_is_one_the_models_render(size):
    w, h = image_tools.working_size(*size)
    assert w % 64 == h % 64 == 0 and 0.75e6 < w * h < 1.25e6
    ratio = min(4, max(1 / 4, size[0] / size[1]))
    assert abs(w / h / ratio - 1) < 0.07


def test_a_marked_area_of_an_enlarged_picture_leaves_the_rest_untouched(client, fake_engine, settings):
    source = saved_picture(client, Image.effect_noise((2432, 1792), 60).convert("RGB"))
    fake_engine.configure(mode="invert")
    # The interface draws its mask on at most 2048 pixels
    result = change(client, source, marked((1216, 896), (900, 600, 1000, 700)))
    with Image.open(settings.images_dir / source["file"]) as a, Image.open(settings.images_dir / result["file"]) as b:
        assert b.size == a.size == (2432, 1792)
        orig, new = np.asarray(a.convert("RGB")), np.asarray(b.convert("RGB"))
    ys, xs = np.nonzero((orig != new).any(axis=2))
    assert 1190 <= ys.min() and ys.max() <= 1410 and 1790 <= xs.min() and xs.max() <= 2010
    assert (orig[1300, 1900] != new[1300, 1900]).any()


def test_a_marked_area_of_a_cut_out_motif_keeps_the_clear_background(client, fake_engine, settings):
    motif = Image.new("RGBA", (900, 900), (10, 200, 30, 0))
    motif.paste((40, 60, 200, 255), (200, 200, 700, 700))
    source = saved_picture(client, motif)
    fake_engine.configure(mode="invert")
    result = change(client, source, marked((900, 900), (400, 400, 500, 500)))
    with Image.open(settings.images_dir / result["file"]) as im:
        assert im.size == (900, 900) and im.getpixel((50, 50))[3] == 0
        assert im.getpixel((250, 250)) == (40, 60, 200, 255) and im.getpixel((450, 450)) != (40, 60, 200, 255)


def test_a_cut_out_motif_reaches_the_engine_on_white(client, fake_engine, tmp_path):
    motif = Image.new("RGBA", (1216, 896), (10, 200, 30, 0))
    motif.save(tmp_path / "motif.png")
    image_tools.fit_for_change(tmp_path / "motif.png", 1216, 896, tmp_path)
    with Image.open(tmp_path / "ausgang.png") as im:
        assert im.mode == "RGB" and im.getpixel((9, 9)) == (255, 255, 255)
    assert image_tools.needs_refit(tmp_path / "motif.png", 1216, 896)


def test_more_around_a_picture_of_any_size_keeps_its_shape(client, fake_engine, settings):
    result = change(client, saved_picture(client, Image.effect_noise((1000, 700), 60).convert("RGB")), "outpaint")
    assert abs(result["width"] / result["height"] - 1000 / 700) < 0.01


def test_a_cut_out_motif_stays_cut_out_when_it_is_enlarged(client, fake_engine, settings):
    install_upscaler(fake_engine)
    motif = Image.new("RGBA", (128, 64), (10, 200, 30, 0))
    motif.paste((40, 60, 200, 255), (0, 0, 64, 64))
    source = saved_picture(client, motif)
    job = client.post(f"/api/images/{source['id']}/hochskalieren", json={"faktor": 2}).json()
    wait_for(lambda: job_state(client, job["id"]) in ("fertig", "fehler"))
    done = client.get(f"/api/jobs/{job['id']}").json()
    image = client.get(f"/api/images/{done['image_id']}").json()
    with Image.open(settings.images_dir / image["file"]) as im:
        assert im.size == (256, 128) and im.getpixel((20, 20))[3] == 255 and im.getpixel((240, 20))[3] == 0


def test_a_picture_of_any_size_can_be_upscaled(client, fake_engine):
    """The image editor saves free sizes; the engines work only in steps of 64 pixels."""
    install_upscaler(fake_engine)
    source = saved_picture(client, Image.effect_noise((100, 70), 80).convert("RGB"))
    assert (source["width"], source["height"]) == (100, 70)
    job = client.post(f"/api/images/{source['id']}/hochskalieren", json={"faktor": 2}).json()
    wait_for(lambda: job_state(client, job["id"]) in ("fertig", "fehler"))
    done = client.get(f"/api/jobs/{job['id']}").json()
    assert done["state"] == "fertig", done["error"]
    assert fake_engine.calls[-1]["image_sizes"] == [[128, 128]]
    image = client.get(f"/api/images/{done['image_id']}").json()
    assert (image["width"], image["height"]) == (200, 140)


def test_the_added_edge_repeats_the_picture(tmp_path):
    from studio_server.engine import _pad_canvas

    picture = Image.new("RGB", (3, 2), (0, 0, 0))
    picture.putpixel((2, 0), (200, 0, 0))
    picture.putpixel((2, 1), (0, 200, 0))
    picture.save(tmp_path / "in.png")
    _pad_canvas(tmp_path / "in.png", tmp_path / "out.png", 64, 64)
    with Image.open(tmp_path / "out.png") as out:
        assert out.size == (64, 64) and out.getpixel((0, 0)) == (0, 0, 0)
        assert out.getpixel((63, 0)) == (200, 0, 0) and out.getpixel((63, 63)) == (0, 200, 0)


def test_engine_argv_with_images_stays_offline(tmp_path):
    argv = build_argv(binary=tmp_path / "cli", models_dir=tmp_path, preset="entwurf", width=1216, height=896, seed=1,
                      prompt_file=tmp_path / "p", negative_prompt_file=None, output=tmp_path / "o.png",
                      options=RunOptions(images=[tmp_path / "a.png", tmp_path / "b.png"], strength=0.55, steps=24))
    assert offline_violation(argv) is None
    assert argv.count("--image") == 2 and argv[argv.index("--strength") + 1] == "0.55"
    assert argv[argv.index("--negative-prompt") + 1] == ""
    assert argv.index("--image") < argv.index("-o")
    plain = build_argv(binary=tmp_path / "cli", models_dir=tmp_path, preset="entwurf", width=1216, height=896, seed=1,
                       prompt_file=tmp_path / "p", negative_prompt_file=None, output=tmp_path / "o.png")
    assert "--image" not in plain and "--strength" not in plain


def test_template_path_traversal_is_refused(client):
    assert client.get("/api/vorlagen/..%2F..%2Fdaten/bild").status_code == 404
    assert client.get("/media/papierkorb/..%2Fbilder%2Fx.png").status_code == 404
    assert client.post("/api/papierkorb/..%2Fx/wiederherstellen").status_code in (404, 405)


@pytest.mark.parametrize("bad", [{"prompt": "x", "art": "bearbeiten"}, {"prompt": "x", "art": "retusche"}])
def test_job_art_validation(client, bad):
    r = client.post("/api/jobs", json=bad)
    assert r.status_code == 422


def test_engine_upscaler_problem(fake_engine, settings, tmp_path):
    engine = fake_engine.make(settings.arbeit_dir)
    assert "fehlt" in engine.upscaler_problem(2)
    install_upscaler(fake_engine, 4)
    assert engine.upscaler_problem(4) is None
    assert engine.upscaler_problem(3) == "Vergrößern geht nur mit 2× oder 4×."
    small = Path(fake_engine.models_dir / UPSCALERS[2])
    small.write_bytes(b"0")
    assert "unvollständig" in engine.upscaler_problem(2)


def test_outpaint_scales_center_and_renders_edges(client, fake_engine, settings):
    original = draft(client)
    path = "/api/images/" + original["image_id"]
    source = client.get(path).json()
    fake_engine.configure(mode="invert")
    job = client.post(path + "/aendern", json={"anweisung": "Extend the scene", "mask_id": "outpaint"}).json()
    wait_for(lambda: job_state(client, job["id"]) == "fertig")
    done = client.get("/api/jobs/" + job["id"]).json()
    result = client.get("/api/images/" + done["image_id"]).json()
    with Image.open(settings.images_dir / source["file"]) as a, Image.open(settings.images_dir / result["file"]) as b:
        center = a.convert("RGB").resize((912, 672), Image.Resampling.LANCZOS)
        assert b.size == a.size == (1216, 896)
        assert b.convert("RGB").getpixel((400, 400)) == center.getpixel((248, 288))
        assert b.convert("RGB").getpixel((20, 20)) != (0, 0, 0)


def test_tuned_render_and_metadata(client, tmp_path):
    opts = {"steps": 26, "guidance": 2.5, "detail": 25, "denoise": 40}
    payload = {"prompt": "technical fixture", "preset": "entwurf", "tuning": opts}
    done = run_job(client, payload)
    assert done["steps"] == 26 and done["tuning"] == opts
    image = client.get("/api/images/"+done["image_id"]).json()
    assert image["tuning"] == opts and image["guidance_scale"] == 2.5
    assert json.loads(image_tools.metadata_items(image)["studio"])["tuning"] == opts
    argv = build_argv(binary=tmp_path/"cli", models_dir=tmp_path, preset="entwurf", width=1216,
                      height=896, seed=2, prompt_file=tmp_path/"p", negative_prompt_file=None,
                      output=tmp_path/"out.png", options=RunOptions(steps=26, tuning=opts))
    config = json.loads(argv[argv.index("--config-json")+1])
    assert config["steps"] == 26 and config["guidanceScale"] == 2.5
    for bad in ({"steps": 1000}, {"detail": -1}, {"guidance": 12}, {"custom": "x"}):
        assert client.post("/api/jobs", json={**payload, "tuning": bad}).status_code == 422


def test_luminance_detail_edges_and_color():
    import numpy as np

    rng = np.random.default_rng(42)
    flat = np.full((256, 256), 80)
    flat[:, 128:] = 160
    rgb = np.uint8((flat+rng.integers(-4, 5, size=flat.shape))[:, :, None]+[20, 0, -30])
    source = Image.fromarray(rgb)
    assert image_tools.enhance_details(source, 0, 0) is source
    result = np.asarray(image_tools.enhance_details(source, 40, 65)).astype(int)
    assert result[:, :120, 1].std() < rgb[:, :120, 1].std()*0.7
    assert np.all(result[:, :, 0]-result[:, :, 1] == 20)
    assert np.all(result[:, :, 1]-result[:, :, 2] == 30)
    assert result[:, 127, 1].max() <= 84 and result[:, 128, 1].min() >= 156
    assert result.min() >= rgb.min() and result.max() <= rgb.max()


def test_normalize_photo_icc_alpha_and_invalid_profile():
    import io
    from PIL import ImageCms
    profile = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    for data in (profile, b"broken"):
        buf = io.BytesIO()
        source = Image.new("RGBA", (64, 64), (20, 40, 60, 255))
        source.putpixel((1, 1), (255, 0, 0, 0))
        source.save(buf, "PNG", icc_profile=data)
        photo, _, _ = image_tools.normalize_photo(buf.getvalue())
        with Image.open(io.BytesIO(photo)) as result:
            assert "icc_profile" not in result.info
            assert result.getpixel((1, 1)) == (255, 255, 255)
            assert result.getpixel((0, 0)) == (20, 40, 60)
