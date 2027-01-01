"""Controls (2026-12-16): jump to a sheet number (command palette) and bulk actions
for multiple selection in the gallery. Everything with the fake engine, no real model.
"""

from __future__ import annotations

import threading
from pathlib import Path

from studio_server.images import sheet_label, sheet_number

from conftest import wait_for


def run_draft(client, prompt="a lighthouse at dawn", seed=7):
    r = client.post("/api/jobs", json={"prompt": prompt, "preset": "entwurf", "width": 1216, "height": 896, "seed": seed})
    assert r.status_code == 201, r.text
    job = r.json()
    wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] in ("fertig", "fehler"))
    done = client.get(f"/api/jobs/{job['id']}").json()
    assert done["state"] == "fertig", done.get("error")
    return client.get(f"/api/images/{done['image_id']}").json()


# ---- Sheet numbers ---------------------------------------------------------------
def test_sheet_number_accepts_what_people_type():
    for text in ("B-0012", "b-0012", "B12", "b 12", "0012", "12", " B-12 "):
        assert sheet_number(text) == 12, text
    for text in ("", "B-", "B-12a", "Bild 12", "12 13", "-12", "B--12"):
        assert sheet_number(text) is None, text
    assert sheet_label(12) == "B-0012"
    assert sheet_label(12345) == "B-12345"


def test_jump_to_sheet(client):
    first = run_draft(client, seed=1)
    second = run_draft(client, seed=2)
    n = sheet_number(second["sheet"])
    for typed in (second["sheet"], f"b{n}", str(n), f"{n:06d}"):
        r = client.get(f"/api/images/blatt/{typed}")
        assert r.status_code == 200, (typed, r.text)
        assert r.json()["id"] == second["id"]
    assert client.get(f"/api/images/blatt/{first['sheet']}").json()["id"] == first["id"]


def test_jump_to_sheet_explains_missing_and_trashed(client):
    img = run_draft(client)
    r = client.get("/api/images/blatt/B-9999")
    assert r.status_code == 404 and r.json()["detail"] == "B-9999 gibt es nicht."
    assert client.delete(f"/api/images/{img['id']}").status_code == 204
    r = client.get(f"/api/images/blatt/{img['sheet']}")
    assert r.status_code == 404 and r.json()["detail"] == f"{img['sheet']} liegt im Papierkorb."
    r = client.get("/api/images/blatt/Leuchtturm")
    assert r.status_code == 422 and "Bildnummer" in r.json()["detail"]
    assert client.get("/api/images/blatt/" + "1" * 50).status_code == 422


# ---- Bulk actions ----------------------------------------------------------------
def test_bulk_favorite_and_unfavorite(client):
    a, b = run_draft(client, seed=1), run_draft(client, seed=2)
    r = client.post("/api/images/sammel", json={"ids": [a["id"], b["id"], a["id"]], "aktion": "favorit"})
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["ok"] == [a["id"], b["id"]] and body["fehlt"] == []
    assert all(i["favorit"] for i in body["images"])
    page = client.get("/api/images?favorit=true").json()
    assert {i["id"] for i in page["items"]} == {a["id"], b["id"]}
    assert page["counts"]["favoriten"] == 2
    r = client.post("/api/images/sammel", json={"ids": [a["id"]], "aktion": "kein_favorit"})
    assert r.json()["images"][0]["favorit"] is False
    assert client.get("/api/images").json()["counts"]["favoriten"] == 1


def test_bulk_trash_and_undo(client):
    a, b, c = run_draft(client, seed=1), run_draft(client, seed=2), run_draft(client, seed=3)
    r = client.post("/api/images/sammel", json={"ids": [a["id"], b["id"], "gibt-es-nicht"], "aktion": "papierkorb"})
    assert r.status_code == 200, r.text
    assert r.json()["ok"] == [a["id"], b["id"]] and r.json()["fehlt"] == ["gibt-es-nicht"]
    page = client.get("/api/images").json()
    assert [i["id"] for i in page["items"]] == [c["id"]]
    assert page["counts"]["papierkorb"] == 2
    # "Undo": the same (old) IDs come back
    r = client.post("/api/images/sammel", json={"ids": [a["id"], b["id"]], "aktion": "wiederherstellen"})
    assert r.status_code == 200, r.text
    assert {i["sheet"] for i in r.json()["images"]} == {a["sheet"], b["sheet"]}
    page = client.get("/api/images").json()
    assert len(page["items"]) == 3 and page["counts"]["papierkorb"] == 0


def test_bulk_rejects_nothing_known_and_bad_input(client):
    run_draft(client)
    r = client.post("/api/images/sammel", json={"ids": ["nope", "../etc"], "aktion": "papierkorb"})
    assert r.status_code == 404
    assert client.post("/api/images/sammel", json={"ids": [], "aktion": "favorit"}).status_code == 422
    assert client.post("/api/images/sammel", json={"ids": ["x"], "aktion": "loeschen"}).status_code == 422
    too_many = [f"id{i}" for i in range(201)]
    assert client.post("/api/images/sammel", json={"ids": too_many, "aktion": "favorit"}).status_code == 422
    # the gallery stayed as it was
    assert len(client.get("/api/images").json()["items"]) == 1


def test_bulk_trash_publishes_one_event_per_image(make_app):
    from fastapi.testclient import TestClient

    app = make_app()
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as client:
        a, b = run_draft(client, seed=1), run_draft(client, seed=2)
        studio = app.state.studio
        seen: list[tuple[str, object]] = []
        original = studio.bus.publish

        def spy(kind, data):
            seen.append((kind, data))
            return original(kind, data)

        studio.bus.publish = spy
        try:
            r = client.post("/api/images/sammel", json={"ids": [a["id"], b["id"]], "aktion": "papierkorb"})
            assert r.status_code == 200
        finally:
            studio.bus.publish = original
        deleted = [d["id"] for k, d in seen if k == "image_deleted"]
        assert deleted == [a["id"], b["id"]]


# ---- Review-Korrekturen ---------------------------------------------------------
def _fill_gallery(store, n: int) -> list[str]:
    """Create n images directly in medien/bilder (small files, no engine)."""
    store.dir.mkdir(parents=True, exist_ok=True)
    ids = []
    png = b"\x89PNG\r\n\x1a\n" + b"\0" * 32
    for i in range(n):
        image_id = f"20261216-120000-B-{i:05d}"
        (store.dir / f"{image_id}.png").write_bytes(png)
        (store.dir / f"{image_id}.json").write_text(
            '{"file": "%s.png", "sheet": "B-%05d", "prompt": "p %d", "preset": "entwurf"}' % (image_id, i, i)
        )
        ids.append(image_id)
    return ids


def test_bulk_trash_reads_gallery_once(tmp_path, monkeypatch):
    from studio_server import images
    from studio_server.images import ImageStore

    # Count the .json reads instead of measuring time (CI runners are too slow and uneven
    # for a wall-clock bound). Before the fix every delete re-read all .json files of the
    # gallery: 200 deletes x 1000 files.
    reads: list[str] = []
    real_read_json = images.read_json

    def counting_read_json(path, *args, **kwargs):
        reads.append(Path(path).name)
        return real_read_json(path, *args, **kwargs)

    monkeypatch.setattr(images, "read_json", counting_read_json)
    store = ImageStore(tmp_path / "bilder", tmp_path / "papierkorb")
    ids = _fill_gallery(store, 1000)
    assert store.count() == 1000
    picked = ids[::5]  # 200
    reads.clear()
    done = store.delete_many(picked)
    assert done == picked
    assert store.count() == 800
    assert len(reads) <= 1000, len(reads)  # at most one pass over the gallery
    # The index matches the folder, also after a fresh read
    fresh = ImageStore(tmp_path / "bilder", tmp_path / "papierkorb")
    assert {m["id"] for m in fresh.all()} == {m["id"] for m in store.all()}
    # Undo in one go, under the old IDs
    reads.clear()
    back = store.restore_many(picked)
    assert len(reads) <= 800 + 200, len(reads)  # gallery and Trash each read once at most
    assert [asked for asked, _ in back] == picked
    assert [img["id"] for _, img in back] == picked
    assert store.count() == 1000 and store.trash_count() == 0
    # Unknown IDs drop out silently
    assert store.delete_many(["gibt-es-nicht", "../x"]) == []
    assert store.restore_many(["gibt-es-nicht"]) == []



def test_moving_into_a_project_reads_the_gallery_once(tmp_path, monkeypatch):
    from studio_server import images

    store = images.ImageStore(tmp_path / "bilder", tmp_path / "papierkorb")
    ids = _fill_gallery(store, 300)
    reads: list[str] = []
    real = images.read_json
    monkeypatch.setattr(images, "read_json", lambda path: (reads.append(path.name), real(path))[1])
    assert [m["id"] for m in store.set_project(ids[:100], "p-0123456789")] == ids[:100]
    assert store.project_counts() == {"p-0123456789": 100} and len(reads) == 300
    assert images.ImageStore(store.dir, store.trash).project_counts() == {"p-0123456789": 100}


def test_a_gallery_read_at_the_same_time_does_not_bring_the_old_project_back(tmp_path, monkeypatch):
    """The list of projects counts the pictures in a thread while the event loop still moves them."""
    from studio_server import images

    store = images.ImageStore(tmp_path / "bilder", tmp_path / "papierkorb")
    first, second = _fill_gallery(store, 2)
    has_read, goes_on = threading.Event(), threading.Event()
    real_read, real_write = images.read_json, images.write_json
    reads: list[Path] = []
    counting = threading.Thread(target=store.project_counts)

    def read(path):
        note = real_read(path)
        if threading.current_thread() is counting:
            reads.append(path)
            if len(reads) == 2:  # it knows the old state of both and is not done yet
                has_read.set()
                goes_on.wait(5)
        return note

    def write(path, record):
        real_write(path, record)
        if path.stem == second:
            goes_on.set()
            counting.join(5)

    monkeypatch.setattr(images, "read_json", read)
    monkeypatch.setattr(images, "write_json", write)
    counting.start()
    assert has_read.wait(5)
    store.set_project([first, second], "p-0123456789")
    assert not counting.is_alive() and store.project_counts() == {"p-0123456789": 2}
