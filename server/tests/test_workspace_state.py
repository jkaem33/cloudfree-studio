"""Saved workspace content on disk (workspace_state.py) and the tolerant schedules file."""

import io
import json
import os
import sys
import time
from datetime import datetime, timedelta, timezone

import pytest
from PIL import Image

from studio_server import workspace_state
from studio_server.storage import read_json

PATH = "/api/workspace/state"


def png_bytes():
    out = io.BytesIO()
    Image.new("RGB", (4, 3)).save(out, "PNG")
    return out.getvalue()


def put(client, values, sync_id=None):
    return client.put(PATH, json={"id": sync_id or client.get(PATH).json()["id"], "values": values})


def test_values_survive_a_restart_and_windows_change_only_their_own_keys(client, settings):
    assert client.get(PATH).json()["values"] == {}
    flows = json.dumps([{"name": "Umlaute äöü", "steps": ["a"]}])
    assert put(client, {"studio.workflows": flows}).status_code == 200
    assert put(client, {"studio.theme": "dark"}).status_code == 200
    assert put(client, {"studio.theme": None}).status_code == 200
    # A new store reads the same file, like after a restart
    assert workspace_state.WorkspaceState(settings).read()["values"] == {"studio.workflows": flows, "studio.theme": None}
    if sys.platform != "win32":
        assert os.stat(settings.data_path("workspace")).st_mode & 0o777 == 0o600


@pytest.mark.parametrize("body", [
    {"values": {"studio.a": "x"}},
    {"id": "x", "values": {"other.key": "x"}},
    {"id": "x", "values": {"studio.": "x"}},
    {"id": "x", "values": {"studio.a/../b": "x"}},
    {"id": "x", "values": {"studio.a": 5}},
    {"id": "x", "values": {f"studio.k{i}": "x" for i in range(workspace_state.MAX_KEYS + 1)}},
])
def test_other_shapes_are_refused(client, body):
    assert client.put(PATH, json=body).status_code == 422
    assert client.get(PATH).json()["values"] == {}


def test_limits_name_the_problem_and_keep_the_old_content(client, monkeypatch):
    monkeypatch.setattr(workspace_state, "MAX_VALUE_BYTES", 100)
    monkeypatch.setattr(workspace_state, "MAX_TOTAL_BYTES", 150)
    assert put(client, {"studio.a": "x" * 90}).status_code == 200
    big = put(client, {"studio.a": "ä" * 51})
    assert (big.status_code, big.json()["code"]) == (413, "too_large")
    full = put(client, {"studio.b": "x" * 90})
    assert (full.status_code, full.json()["code"]) == (413, "full")
    assert client.get(PATH).json()["values"] == {"studio.a": "x" * 90}


def test_marks_of_removed_values_do_not_fill_the_store(client):
    for start in range(0, 400, 100):
        names = [f"studio.tool.t{i}" for i in range(start, start + 100)]
        assert put(client, dict.fromkeys(names, "{}")).status_code == 200
        assert put(client, dict.fromkeys(names, None)).status_code == 200
    assert len(client.get(PATH).json()["values"]) <= workspace_state.MAX_KEYS


def test_a_page_from_before_a_restore_cannot_overwrite_the_new_content(client, settings):
    old = client.get(PATH).json()["id"]
    assert put(client, {"studio.workflows": "old"}).status_code == 200
    settings.data_path("workspace").write_text(json.dumps(workspace_state.fresh({"studio.workflows": "restored"})))
    refused = put(client, {"studio.workflows": "old and more"}, old)
    assert (refused.status_code, refused.json()["code"]) == (409, "replaced")
    assert client.get(PATH).json()["values"] == {"studio.workflows": "restored"}


def test_a_list_changed_elsewhere_is_not_replaced_from_an_old_copy(client):
    """Two browsers know the same list and both add something."""
    sync_id = client.get(PATH).json()["id"]

    def save(value, base):
        return client.put(PATH, json={"id": sync_id, "values": {"studio.workflows": value}, "base": {"studio.workflows": base}})

    first = save("[1]", "").json()["tags"]["studio.workflows"]  # "": the page knows of no value
    assert client.get(PATH).json()["tags"] == {"studio.workflows": first}
    second = save("[1,2]", first)
    assert second.status_code == 200
    refused = save("[1,3]", first)
    assert (refused.status_code, refused.json()["code"], refused.json()["value"]) == (409, "changed", "[1,2]")
    assert refused.json()["tag"] == second.json()["tags"]["studio.workflows"]
    assert client.get(PATH).json()["values"] == {"studio.workflows": "[1,2]"}
    # The same text again, for example after an answer that got lost, is no conflict
    assert save("[1,2]", first).status_code == 200
    removed = save(None, refused.json()["tag"])
    assert removed.json()["tags"] == {"studio.workflows": ""}
    assert save("[4]", refused.json()["tag"]).json()["value"] is None
    # Without `base` the last one wins, for single choices and pages of an earlier build
    assert put(client, {"studio.workflows": "[5]"}).status_code == 200


@pytest.mark.parametrize("damage", ["{", "[]", '{"version":1,"id":"a","values":{"studio.a":1}}', ""])
def test_a_damaged_file_is_set_aside_and_reported(client, settings, damage):
    settings.data_path("workspace").write_text(damage)
    assert client.get(PATH).json()["values"] == {}
    notice, = client.get("/api/status").json()["betrieb"]["broken_files"]
    assert notice["file"] == settings.data_path("workspace").name
    assert (settings.home / notice["copy"]).read_text() == damage
    assert put(client, {"studio.a": "new"}).status_code == 200


def test_saving_still_works_while_an_update_waits_for_the_restart(client):
    """The Mac app sends the last changes right before the restart that ends the update."""
    sync_id = client.get(PATH).json()["id"]
    updates = client.app.state.studio.updates
    updates.apply_state = {**updates._idle_apply(), "state": "done", "restart_needed": True}
    assert updates.locked and client.post("/api/chats", json={}).status_code == 409
    assert put(client, {"studio.a": "x"}, sync_id).status_code == 200


# ---- Schedules file ---------------------------------------------------------------------
SCHEDULES = "/api/workspace/schedules"
BODY = {"name": "Test", "minutes": 15, "steps": ["Read"], "text": "local", "approved": True}


@pytest.mark.parametrize("damage", [
    {"name": "Kaputt", "enabled": True, "next": 0}, "text", None, 5, {}, {"id": "x"},
])
def test_one_damaged_schedule_disables_only_itself(client, settings, fake_llm, damage):
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    client.app.state.studio.models.needs_setup(refresh=True)
    good, = client.post(SCHEDULES, json=BODY).json()
    task = client.app.state.schedules
    task.path.write_text(json.dumps([damage, {**good, "next": 0}]), encoding="utf-8")
    client.portal.call(task.tick)
    broken, ran = client.get(SCHEDULES).json()
    assert ran["history"][0]["text"] == "Hallo Welt!"
    assert broken["enabled"] is False and broken["damaged"] == damage
    assert client.post(f"{SCHEDULES}/{broken['id']}/resume").status_code == 409
    left = client.post(f"{SCHEDULES}/{broken['id']}/remove").json()
    assert [row["id"] for row in left] == [good["id"]]


def test_a_damaged_schedules_file_is_set_aside(client, settings):
    path = settings.data_path("schedules")
    path.write_text('[{"id":', encoding="utf-8")
    assert client.get(SCHEDULES).json() == []
    notice, = client.get("/api/status").json()["betrieb"]["broken_files"]
    assert notice["file"] == "schedules.json"
    assert (settings.home / notice["copy"]).read_text(encoding="utf-8") == '[{"id":'
    assert len(client.post(SCHEDULES, json=BODY).json()) == 1


def test_a_nested_draft_does_not_stop_the_start(settings, make_app):
    settings.ensure_dirs()
    settings.data_path("workspace").write_text(json.dumps({"version": 1, "id": "x", "values": {
        "studio.text.files.documents.a": "[" * 100_000,
        "studio.text.files.documents.b": '[{"id": "d1"}]',
    }}), encoding="utf-8")
    assert workspace_state.drafted_ids(settings, "documents") == {"d1"}
    make_app(start_workers=False)


def test_the_files_of_a_waiting_message_are_kept(settings):
    settings.ensure_dirs()
    settings.data_path("workspace").write_text(json.dumps({"version": 1, "id": "x", "values": {
        "studio.text.queue.documents.chat.a": '[{"id": "d1"}, {"id": "d2"}]',
        "studio.text.queue.images.chat.a": '[{"id": "cb-1"}]',
        "studio.text.queue.images.chat.b": None,
    }}), encoding="utf-8")
    assert workspace_state.drafted_ids(settings, "documents") == {"d1", "d2"}
    assert workspace_state.drafted_ids(settings, "images") == {"cb-1"}


def test_the_words_and_strokes_of_a_change_go_a_day_after_their_picture(client, settings):
    studio = client.app.state.studio
    kept, trashed, gone = (studio.images.save(png_bytes(), {}, f"B-{i}")["id"] for i in (1, 2, 3))
    names = {f"studio.text.change.{part}{image}" for image in (kept, trashed, gone) for part in ("", "area.")}
    assert put(client, {**dict.fromkeys(names, "x"), "studio.text.change": "x", "studio.text.chat.a": "x"}).status_code == 200

    def left():
        return {key for key, value in client.get(PATH).json()["values"].items() if value is not None}

    def of(*images):
        return {key for key in names if key.endswith(images)} | {"studio.text.change", "studio.text.chat.a"}

    studio.images.delete(trashed)
    for path in settings.images_dir.glob(f"{gone}*"):
        path.unlink()
    now = time.time_ns() + 10**9  # the clock of Windows is too coarse to tell this from the lines above
    os.utime(settings.images_dir, ns=(now, now))
    studio.prune_unfinished()
    assert left() == of(kept, trashed)  # "Undo" brings it back with everything
    studio.prune_unfinished(datetime.now(timezone.utc) + timedelta(hours=25))
    assert left() == of(kept)
    # null, not missing: the browser would send its own copy again
    assert client.get(PATH).json()["values"][f"studio.text.change.{gone}"] is None


@pytest.mark.parametrize("raw", [b"[" * 100_000, b"\xff\xfe{}", b"{"])
def test_a_file_that_is_no_json_reads_as_the_default(tmp_path, raw):
    path = tmp_path / "x.json"
    path.write_bytes(raw)
    assert read_json(path, "default") == "default"


def test_a_damaged_projects_file_is_set_aside(client, settings):
    path = settings.data_path("projects")
    path.write_text('[{"id": "p-0123456789", "name": "Alt"', encoding="utf-8")
    assert client.post("/api/projekte", json={"name": "Neu"}).status_code in (200, 201)
    assert [p["name"] for p in json.loads(path.read_text(encoding="utf-8"))] == ["Neu"]
    notice, = client.get("/api/status").json()["betrieb"]["broken_files"]
    assert notice["file"] == path.name
    assert "Alt" in (settings.home / notice["copy"]).read_text(encoding="utf-8")
