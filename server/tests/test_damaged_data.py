"""Data with values of another kind, mostly from a restored backup: one bad file or entry costs only itself, and the
start never stops. What cannot be read stays where it is."""
import json
import logging

import pytest
from PIL import Image
from starlette.testclient import TestClient

from studio_server import backup, images, storage
from studio_server.storage import filled, fitting, parse_json, read_json, write_json

NOW, LATER = "2026-01-01T00:00:00.000Z", "2026-01-02T00:00:00.000Z"
DEEP = "[" * 600 + "]" * 600


@pytest.fixture
def studio(settings, make_app):
    """Writes the files, starts Studio and gives the client."""
    clients = []

    def start(files):
        for path, content in files.items():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content if isinstance(content, str) else json.dumps(content), encoding="utf-8")
        client = TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000))
        clients.append(client)
        return client.__enter__()

    yield start
    for client in clients:
        client.__exit__(None, None, None)


def chat(number, **more):
    return {"id": f"{number:032x}", "title": "T", "created_at": NOW, "updated_at": NOW,
            "messages": [{"id": "a", "role": "user", "content": "Hello"}], **more}


# ---- Reading ------------------------------------------------------------------------------------------------------
def test_content_no_answer_could_send_again_does_not_stay():
    assert parse_json(b'{"a": [1e999, -Infinity, NaN, 1' + b"0" * 400 + b'], "b": "x\\ud800y", "c": "\\ud83d\\ude00"}') == {
        "a": [None] * 4, "b": "x\ufffdy", "c": "\U0001f600"}
    for raw in (DEEP.encode(), b"[" * 100_000, b"{", b"\xff"):
        with pytest.raises(ValueError):
            parse_json(raw)


@pytest.mark.parametrize("wrap", [lambda inner: [inner], lambda inner: {"a": inner}, lambda inner: (inner,)])
def test_nothing_is_written_that_could_not_be_read_again(tmp_path, wrap):
    path = tmp_path / "file.json"
    data = 1
    for _ in range(storage.MAX_DEPTH - 1):
        data = wrap(data)
    write_json(path, data)
    before = path.read_bytes()
    assert parse_json(before) is not None
    with pytest.raises(ValueError):
        write_json(path, wrap(data))
    assert path.read_bytes() == before and list(tmp_path.iterdir()) == [path]


def test_a_value_of_another_kind_costs_only_itself():
    shape = {"name": str, "size": (int, float), "tags": [str], "parts": [{"n": int}]}
    good = {"name": "a", "size": 1.5, "tags": ["x"], "parts": [{"n": 1, "more": {}}], "unknown": [3], "nothing": None}
    assert fitting(good, shape) == good
    assert fitting({"name": 3, "size": True, "tags": ["x", 1], "parts": [{"n": "1"}, 4]}, shape) == {"tags": ["x"], "parts": [{}]}
    assert fitting([good], shape) is None
    assert filled({"a": None, "b": None, "c": 1}, {"a": "", "d": 0}) == {"a": "", "b": None, "c": 1, "d": 0}


# ---- Chats --------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("damage", [
    json.dumps({"id": f"{2:032x}", "replaced": {"messages": [{"id": "x"}]}}),
    {"replaced": {"messages": [{"id": "x"}, 3]}, "interrupted_edit": 5},
    {"replaced": {"messages": "x"}},
    {"updated_at": 5, "created_at": {}, "pinned_at": [], "summary_of": 3},
    {"messages": [{"id": "a", "role": "assistant", "content": "x", "partial": True, "stats": 3, "calls": [1], "documents": [{"pages": [{}]}]}]},
    {"more": json.loads(DEEP)}, DEEP, "[" * 100_000, "{",
])
def test_a_damaged_chat_costs_only_itself(studio, settings, damage):
    bad = damage if isinstance(damage, str) else chat(2, **damage)
    path = settings.chats_dir / f"{2:032x}.json"
    client = studio({settings.chats_dir / f"{1:032x}.json": chat(1), path: bad})
    assert f"{1:032x}" in [row["id"] for row in client.get("/api/chats").json()]
    assert client.get("/api/chats/suche", params={"q": "Hello"}).status_code == client.get("/api/bookmarks").status_code == 200
    assert client.get(f"/api/chats/{2:032x}").status_code in (200, 404, 409, 422)
    assert path.exists()


# ---- Storyboards, night shifts, videos, pictures --------------------------------------------------------------------
BOARD = {"id": "sb-000000000001", "titel": "Good", "anzahl": 4, "state": "bereit", "shots": [], "created_at": NOW, "updated_at": LATER}


@pytest.mark.parametrize("damage", [
    {"updated_at": 5}, {"updated_at": None, "titel": {}}, {"anzahl": "x", "shots": [3, {}, {"id": "s-00000001", "prompt": 4}]}, {"shots": None}, DEEP])
def test_a_damaged_storyboard_costs_only_itself(studio, settings, damage):
    root = settings.data_path("storyboards")
    bad = damage if isinstance(damage, str) else {**BOARD, "id": "sb-000000000002", **damage}
    client = studio({root / "sb-000000000001.json": BOARD, root / "sb-000000000002.json": bad})
    assert client.get("/api/storyboards").json()["storyboards"][0]["titel"] == "Good"
    assert client.get("/api/storyboards/sb-000000000002").status_code in (200, 404)
    assert (root / "sb-000000000002.json").exists()


SHIFT = {"id": "ns-000000000001", "titel": "Good", "phase": "fertig", "created_at": LATER, "entwuerfe": [], "prompts": []}


@pytest.mark.parametrize("damage", [
    {"created_at": 5}, {"entwuerfe": [3, {"job_id": [], "prompt_index": 9}], "prompts": "x"},
    {"phase": "entwuerfe", "entwuerfe": [{"job_id": 3}, {}], "width": "x"},
    {"phase": ["x"], "bewertung": 3, "final_auftraege": 4}, {"entwuerfe": None}, DEEP])
def test_a_damaged_night_shift_costs_only_itself(studio, settings, damage):
    root = settings.data_path("night_shift")
    bad = damage if isinstance(damage, str) else {**SHIFT, "id": "ns-000000000002", **damage}
    client = studio({root / "ns-000000000001.json": SHIFT, root / "ns-000000000002.json": bad})
    answer = client.get("/api/nachtschicht")
    assert answer.status_code == 200 and "Good" in answer.text
    client.portal.call(client.app.state.studio.nachtschicht.step)
    assert (root / "ns-000000000002.json").exists()


VIDEO = {"kind": "clip", "state": "done", "title": "Good", "prompt": "p", "size": "832x512", "created_at": NOW, "images": []}


@pytest.mark.parametrize("damage", [
    {"suffix": [".mp4"]}, {"state": None}, {"state": "failed", "images": ["own:"], "size": 3}, {"state": "failed", "images": ["own:x"]},
    {"kind": {}}, {"title": {}, "seconds": "x", "created_at": 5}, {"state": "waiting", "images": [3, "own:../../x"], "length": -1}, DEEP])
def test_a_damaged_video_costs_only_itself(studio, settings, damage):
    root = settings.media_path("videos")
    bad = damage if isinstance(damage, str) else {**VIDEO, **damage}
    client = studio({root / f"{1:016x}.json": VIDEO, root / f"{2:016x}.json": bad})
    answer = client.get("/api/videos")
    assert answer.status_code == 200 and "Good" in answer.text
    assert (root / f"{2:016x}.json").exists()


@pytest.mark.parametrize("damage", [{"prompt": None}, {"prompt": {}}, {"prompt": 3, "width": "x", "figuren": [1], "created_at": 5}, DEEP])
def test_the_page_gets_a_text_as_the_prompt_of_every_picture(studio, settings, damage):
    root = settings.images_dir
    root.mkdir(parents=True, exist_ok=True)
    for name in ("a", "b"):
        Image.new("RGB", (8, 8)).save(root / f"{name}.png")
    good = {"id": "a", "file": "a.png", "prompt": "A bridge", "created_at": NOW, "width": 8, "height": 8}
    client = studio({root / "a.json": good, root / "b.json": damage if isinstance(damage, str) else {**good, "id": "b", "file": "b.png", **damage}})
    shown = client.get("/api/images").json()["items"]
    assert "A bridge" in [picture["prompt"] for picture in shown]
    assert all(isinstance(picture["prompt"], str) for picture in shown)


def test_names_of_characters_and_projects_are_texts(studio, settings):
    client = studio({
        settings.data_path("characters"): [{"id": "f-000000000001", "name": {}, "seed": 1}, {"id": "f-000000000002", "name": "Mia", "seed": 1}, 3],
        settings.data_path("projects"): [{"id": "p-0000000001", "name": {}, "stil": 3}, {"id": "p-0000000002", "name": "Garden"}, 3]})
    assert [f["name"] for f in client.get("/api/figuren").json()["figuren"]] == ["?", "Mia"]
    assert [p["name"] for p in client.get("/api/projekte").json()["projekte"]] == ["?", "Garden"]


def test_a_file_that_is_left_out_is_named_once(studio, settings, caplog):
    path = settings.data_path("storyboards") / "sb-000000000003.json"
    client = studio({path: "{"})
    with caplog.at_level(logging.WARNING):
        client.get("/api/storyboards"), client.get("/api/storyboards")
    assert sum(path.name in record.getMessage() for record in caplog.records) <= 1
    assert path in storage._named and path.read_text(encoding="utf-8") == "{"


# ---- Previews ------------------------------------------------------------------------------------------------------
def test_a_picture_with_too_many_pixels_gets_no_preview(studio, settings, monkeypatch):
    settings.images_dir.mkdir(parents=True, exist_ok=True)
    Image.new("RGB", (900, 900)).save(settings.images_dir / "a.png")
    client = studio({settings.images_dir / "a.json": {"id": "a", "file": "a.png", "prompt": "x", "created_at": NOW}})
    store = client.app.state.studio.images
    monkeypatch.setattr(images, "PHOTO_MAX_PIXELS", 800 * 800)
    assert store.thumb_path("a.png") == settings.images_dir / "a.png"
    monkeypatch.setattr(images, "PHOTO_MAX_PIXELS", 1000 * 1000)
    monkeypatch.setattr(images, "LARGE_PIXELS", 800 * 800)
    preview = store.thumb_path("a.png")
    assert preview.suffix == ".webp" and Image.open(preview).size == (512, 512) and not store._large.locked()


# ---- Workspace -----------------------------------------------------------------------------------------------------
def test_a_restored_workspace_that_is_too_large_can_be_saved_again(studio, settings, monkeypatch):
    from studio_server import workspace_state

    monkeypatch.setattr(workspace_state, "MAX_VALUE_BYTES", 1000)
    monkeypatch.setattr(workspace_state, "MAX_TOTAL_BYTES", 1500)
    monkeypatch.setattr(workspace_state, "MAX_KEYS", 4)
    values = {"studio.big": "x" * 1200, "studio.half": "y" * 900, "studio.other": "z" * 800, **{f"studio.k{n}": str(n) for n in range(3)}}
    path = settings.data_path("workspace")
    client = studio({path: {"version": 1, "id": "x", "values": values}})
    kept = client.get("/api/workspace/state").json()["values"]
    assert "studio.big" not in kept and "studio.half" not in kept and kept["studio.other"] and len(kept) == 4
    assert client.put("/api/workspace/state", json={"id": "x", "values": {"studio.k0": "new"}}).status_code == 200
    copy, = [p for p in settings.broken_dir.iterdir() if p.name.startswith(path.stem)]
    assert read_json(copy)["values"] == values


# ---- The whole way ---------------------------------------------------------------------------------------------------
def test_studio_starts_after_the_restore_of_a_damaged_backup(studio, settings, tmp_path):
    write_json(settings.chats_dir / f"{1:032x}.json", chat(1))
    backup.create(settings, tmp_path / "copy")
    manifest = read_json(tmp_path / "copy" / backup.MANIFEST)
    bad = {"chats": f"/{2:032x}.json", "storyboards": "/sb-000000000002.json", "night_shift": "/ns-000000000002.json", "jobs": "", "videos": f"/{2:016x}.json",
           "characters": "", "projects": "", "settings": "", "timing": "", "schedules": "", "workspace": "", "personas": "", "notes": "", "skills": "",
           "manners": "", "model_state": "", "hub_models": "", "knowledge_folders": "", "adapters": ""}
    for part, name in bad.items():
        path = tmp_path / "copy" / (backup.part_name(settings, part) + name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"version": 1, "id": 5, "values": [1], "jobs": 3, "messages": "x", "more": ' + DEEP + "}", encoding="utf-8")
        manifest["files"][path.relative_to(tmp_path / "copy").as_posix()] = backup.checksum(path)
    write_json(tmp_path / "copy" / backup.MANIFEST, manifest)
    backup.stage_restore(settings, tmp_path / "copy")
    backup.apply_pending(settings)
    client = studio({})
    assert read_json(settings.data_path("restored"))["ok"] is True
    assert [row["id"] for row in client.get("/api/chats").json()] == [f"{1:032x}"]
    assert client.get("/api/status").status_code == 200
