"""Data with values of another kind, mostly from a restored backup: one bad file or entry costs only itself, and the
start never stops. What cannot be read stays where it is."""
import errno
import hashlib
import json
import logging
import os
import re
import shutil
import time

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


# ---- What is left, and what the person hears --------------------------------------------------------------------------
def written(path, data):
    write_json(path, data)
    return path


def cut(path, after):
    """The file ends in the middle of the value of this text."""
    raw = path.read_text(encoding="utf-8")
    path.write_text(raw[:raw.index(after) + len(after)], encoding="utf-8")
    return raw


def test_what_stands_before_the_damage_can_be_read(tmp_path):
    path = tmp_path / "x.json"
    whole = {"a": 1, "list": [{"n": 1, "of": [1, 2]}, {"n": 2, "text": "ä {"}], "more": {"x": {"y": 1}, "z": 2}}
    left = lambda after: (written(path, whole), cut(path, after), storage.readable_part(path.read_bytes()))[2]  # noqa: E731
    assert left('"z": 2\n  }\n}') == whole
    assert left('"z"') == {**whole, "more": {"x": {"y": 1}}}
    assert left('"y": 1') == {"a": 1, "list": whole["list"], "more": {}}  # half an entry could mean something else
    assert left('"text": "ä') == {"a": 1, "list": whole["list"][:1]}
    assert left('"of": [\n') == {"a": 1, "list": []}
    assert left('"a": 1,\n') == {"a": 1}
    write_json(path, [{"n": 1}, {"n": 2, "m": 3}])
    cut(path, '"m"')
    assert storage.readable_part(path.read_bytes()) == [{"n": 1}]
    write_json(path, whole)
    raw = path.read_bytes()
    assert storage.readable_part(re.sub(rb'\{\s+"n": 2', lambda _: bytes(4), raw)) == {"a": 1, "list": whole["list"][:1]}
    assert storage.readable_part(raw + raw) == whole
    for nothing in (b"", b"{", b"\0" * 40, DEEP.encode(), b'{"a": 1, "b'):
        assert storage.readable_part(nothing) in (None, {})


def heard(client, lang="en"):
    said = client.get("/api/status", headers={"X-Cloudfree-Lang": lang}).json()["damaged"]
    return said["texts"] if said else []


def test_half_a_settings_file_costs_only_what_was_cut_off(studio, settings):
    path = written(settings.settings_file, {"language": "de", "standardformat": "breit", "papierkorb_tage": 30, "abkuehlen_minuten": 5})
    raw = cut(path, '"papierkorb_tage": 3')
    client = studio({})
    now = client.get("/api/einstellungen").json()
    assert (now["language"], now["standardformat"], now["papierkorb_tage"]) == ("de", "breit", None)
    assert heard(client, "de") == ["Deine Einstellungen ließen sich nicht ganz lesen. Was fehlte, steht wieder auf Anfang."]
    client.patch("/api/einstellungen", json={"papierkorb_tage": 14})
    copy, = settings.broken_dir.glob(f"{path.stem}.*.json")
    assert raw.startswith(copy.read_text(encoding="utf-8")) and read_json(path)["standardformat"] == "breit"


def test_a_settings_file_that_is_no_text_is_kept_before_it_is_written_anew(studio, settings):
    settings.ensure_dirs()
    settings.settings_file.write_bytes(b"\0" * 300)
    client = studio({})
    assert heard(client) == ["Your settings could not be read. They are back to how they were at the start."]
    copy, = settings.broken_dir.glob(f"{settings.settings_file.stem}.*.json")
    assert copy.read_bytes() == b"\0" * 300


def test_a_damaged_picture_and_a_damaged_video_stay_in_their_lists(studio, settings):
    videos = settings.media_path("videos")
    for folder in (settings.images_dir, videos):
        folder.mkdir(parents=True)
    name = "20261231-120000-B-0012"
    Image.new("RGB", (30, 20)).save(settings.images_dir / f"{name}.png")
    (videos / f"{3:016x}.mp4").write_bytes(b"film")
    cut(written(settings.images_dir / f"{name}.json", {"prompt": "A bridge", "seed": 7, "file": f"{name}.png", "sheet": "B-0012"}), '"seed": 7,')
    cut(written(videos / f"{3:016x}.json", {**VIDEO, "suffix": ".mp4", "favorite": True}), '"prompt": "p"')
    cut(written(videos / f"{4:016x}.json", {**VIDEO, "state": "waiting", "title": "Later"}), '"prompt": "p"')
    client = studio({})
    picture, = client.get("/api/images").json()["items"]
    assert (picture["prompt"], picture["sheet"], picture["width"], picture["height"]) == ("A bridge", "B-0012", 30, 20)
    video, = client.get("/api/videos").json()["videos"]
    assert (video["title"], video["state"], video["kind"]) == ("Good", "done", "file") and video["url"]
    assert sorted(heard(client)) == [
        "The image B-0012 is still here, but not all of the details could be read, such as the description.",
        "The video “Good” is still here, but not all of the details could be read, such as the description.",
        "The video “Later” could not be read and is missing from the list."]
    assert (videos / f"{4:016x}.json").exists() and len(list(settings.broken_dir.glob("*.*-*.json"))) == 3


def test_half_a_storyboard_keeps_its_whole_shots(studio, settings):
    shots = [{"id": f"s-0000000{n}", "titel": f"Shot {n}", "prompt": "x"} for n in range(3)]
    path = written(settings.data_path("storyboards") / "sb-000000000004.json", {**BOARD, "id": "sb-000000000004", "titel": "Trip", "shots": shots})
    cut(path, '"Shot 2"')
    client = studio({})
    board = client.get("/api/storyboards/sb-000000000004").json()
    assert [shot["titel"] for shot in board["shots"]] == ["Shot 0", "Shot 1"]
    assert heard(client) == ["The storyboard “Trip” could not be read completely. What was readable is still here, the rest is missing."]


@pytest.mark.parametrize("name, rows", [
    ("notes", lambda n: {"version": 1, "notizen": n}), ("characters", lambda n: n), ("projects", lambda n: n)])
def test_half_a_list_keeps_its_whole_entries(studio, settings, name, rows):
    prefix, key = {"notes": ("n", "text"), "characters": ("f", "name"), "projects": ("p", "name")}[name]
    path = settings.data_path(name)
    route = {"notes": "/api/notizen", "characters": "/api/figuren", "projects": "/api/projekte"}[name]
    first = studio({})
    for text in ("Mia", "Tom"):
        assert first.post(route, json={key: text}).status_code == 201, prefix
    cut(path, '"Tom"' if path.read_text().index('"Mia"') < path.read_text().index('"Tom"') else '"Mia"')
    client = studio({})
    assert len(next(v for v in client.get(route).json().values() if isinstance(v, list))) == 1
    said, = heard(client)
    assert "could not be read completely" in said


def test_half_a_chat_goes_on_without_its_end(studio, settings):
    settings.chats_dir.mkdir(parents=True)
    said = [{"id": str(n), "role": "assistant" if n % 2 else "user", "content": f"Text {n}"} for n in range(4)]
    path = written(settings.chats_dir / f"{5:032x}.json", {**chat(5, title="Taxes", updated_at="2026-03-12T12:00:00.000Z"), "messages": said,
                                                           "condensed": []})
    raw = cut(path, '"Text 3"')
    client = studio({})
    row, = client.get("/api/chats").json()
    assert (row["title"], row["message_count"]) == ("Taxes", 3)
    assert heard(client) == ["The chat “Taxes” of March 12, 2026 could not be read completely. What was readable is still here, the rest is missing."]
    copy, = (settings.broken_dir / "chats").glob("*.json")
    assert raw.startswith(copy.read_text(encoding="utf-8"))
    # nobody can say any more what else was in it: programs that may run without asking ask again
    assert read_json(path)["foreign"] == "text" and read_json(path)["skilled"] is True
    again = studio({})
    assert len(heard(again)) == 1
    assert again.post("/api/self-check/understood").status_code == 204
    assert heard(again) == [] and again.get("/api/status").json()["betrieb"]["broken_chats"] == []
    assert heard(studio({})) == [] and copy.exists()


@pytest.mark.parametrize("left_by", ["a full disk", "Studio 4.0.1"])
def test_a_damaged_chat_is_shortened_only_when_its_copy_is_whole(studio, settings, monkeypatch, left_by):
    settings.chats_dir.mkdir(parents=True)
    said = [{"id": str(n), "role": "assistant" if n % 2 else "user", "content": f"Text {n}"} for n in range(6)]
    path = written(settings.chats_dir / f"{5:032x}.json", {**chat(5), "messages": said})
    raw = path.read_bytes().replace(b'"Text 2"', b"\0")
    path.write_bytes(raw)
    copies = settings.broken_dir / "chats"

    if left_by == "a full disk":
        def full(source, target, *_):
            target.write(source.read(20))
            raise OSError(errno.ENOSPC, "No space left on device")

        with monkeypatch.context() as patched:
            patched.setattr(shutil, "copyfileobj", full)
            assert studio({}).get("/api/chats").json() == []
        assert path.read_bytes() == raw and not [*copies.iterdir()]
    else:
        copies.mkdir(parents=True)
        short = copies / f"{path.stem}.20261221-231500.{hashlib.sha256(raw).hexdigest()[:12]}.json"
        short.write_bytes(raw[:20])
        assert short.stat().st_mtime >= path.stat().st_mtime

    row, = studio({}).get("/api/chats").json()
    assert row["message_count"] == 2
    assert raw in [copy.read_bytes() for copy in copies.iterdir()]


def test_a_notice_about_a_chat_ends_after_two_weeks(studio, settings):
    client = studio({settings.chats_dir / f"{6:032x}.json": "{"})
    client.get("/api/chats")
    assert heard(client) == ["A chat could not be read and is missing from the list."]
    copy, = (settings.broken_dir / "chats").glob("*.json")
    name, stamp, rest = copy.name.split(".", 2)
    copy.rename(copy.with_name(f"{name}.20200101-120000.{rest}"))
    client = studio({})
    client.get("/api/chats")
    assert heard(client) == [] and (settings.chats_dir / f"{6:032x}.json").read_text() == "{"


@pytest.mark.parametrize("name, missing", [
    ("notes", "Your notes could not be read"), ("settings", "Your settings could not be read"), ("jobs", "Your orders in the image queue could not be read"),
    ("storyboards", "A storyboard could not be read"), ("chats", "A chat could not be read")])
def test_a_file_that_is_empty_once_more_is_named_once_more(studio, settings, name, missing):
    settings.ensure_dirs()
    path = {"chats": settings.chats_dir / f"{8:032x}.json", "storyboards": settings.data_path("storyboards") / "sb-000000000008.json",
            "jobs": settings.jobs_file}.get(name) or settings.data_path(name)
    path.parent.mkdir(exist_ok=True)
    broken = settings.broken_dir / "chats" if name == "chats" else settings.broken_dir

    def start():
        client = studio({})
        client.get("/api/chats")
        return client

    def emptied(minutes):
        path.write_bytes(b"")
        os.utime(path, (time.time() + 60 * minutes,) * 2)
        said, = heard(client := start())
        assert said.startswith(missing)
        assert client.post("/api/self-check/understood").status_code == 204
        assert heard(client) == heard(start()) == []

    emptied(-60)
    # some weeks later: else both copies would have the name of this second
    copy, = broken.glob(f"{path.stem}.*")
    stamp, seen = copy.name.split(".")[1], settings.broken_dir / storage.NOTICES
    copy.rename(copy.with_name(copy.name.replace(stamp, "20200101-120000")))
    seen.write_text(seen.read_text().replace(stamp, "20200101-120000"))
    emptied(-30)
    assert len(list(broken.glob(f"{path.stem}.*"))) == 2


def test_files_of_a_lost_message_stay_as_long_as_its_copy(studio, settings):
    picture = "cb-" + "a" * 16
    path = written(settings.chats_dir / f"{7:032x}.json", {**chat(7), "messages": [
        {"id": "a", "role": "user", "content": "Hello"}, {"id": "b", "role": "user", "content": "Look", "images": [{"id": picture}], "x": 1}]})
    cut(path, picture + '"')
    client = studio({})
    assert client.get("/api/chats").json()[0]["message_count"] == 1
    assert picture in client.app.state.studio.file_ids_in_use()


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
