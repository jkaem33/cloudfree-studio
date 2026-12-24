"""Backup and restore in the app (backup_api.py): choosing a place, running, and the restart."""

from pathlib import Path
from types import SimpleNamespace

import pytest

from conftest import wait_for
from test_backup import fill
from studio_server import backup, backup_api, i18n, platform_support, update_check
from studio_server.storage import read_json, write_json

PATH = "/api/backup"


@pytest.fixture(autouse=True)
def english():
    with i18n.use_lang("en"):
        yield


@pytest.fixture
def place(client, tmp_path):
    """A home folder with one folder for backups; Studio's own folder lies in it too."""
    client.headers["X-Cloudfree-Lang"] = "en"
    client.app.state.studio.wissen.folders.root = tmp_path
    folder = tmp_path / "Backups"
    folder.mkdir()
    return folder


def finish(client):
    wait_for(lambda: client.get(PATH).json()["running"] is None)
    return client.get(PATH).json()


def test_the_picker_shows_home_and_drives_but_no_hidden_or_own_folders(client, place, tmp_path, monkeypatch):
    (tmp_path / ".ssh").mkdir()
    drive = tmp_path.parent / (tmp_path.name + "-drive")
    (drive / "Photos").mkdir(parents=True)
    (drive / ".Trashes").mkdir()
    monkeypatch.setattr(platform_support, "external_drives", lambda: [drive])
    view = client.get(PATH + "/folders").json()
    names = [f["name"] for f in view["folders"]]
    assert "Backups" in names and ".ssh" not in names
    assert client.app.state.studio.settings.home.name not in names
    assert view["places"][-1] == {"name": drive.name, "path": str(drive.resolve())}
    view = client.get(PATH + "/folders", params={"path": str(drive)}).json()
    assert [f["name"] for f in view["folders"]] == ["Photos"] and view["parent"] is None
    for wrong in (str(tmp_path.parent), str(tmp_path / ".ssh"), str(tmp_path / "Backups/../.ssh"), str(client.app.state.studio.settings.home)):
        assert client.get(PATH + "/folders", params={"path": wrong}).status_code == 422, wrong
        assert client.post(PATH + "/create", json={"path": wrong}).status_code == 422, wrong
    link = tmp_path / "link"
    link.symlink_to(tmp_path.parent)
    assert client.get(PATH + "/folders", params={"path": str(link)}).status_code == 422


def test_create_verify_restore_restart_and_back(client, settings, place, monkeypatch):
    fill(settings, "old")
    plan = client.post(PATH + "/plan", json={"path": str(place)}).json()
    assert plan["files"] == len(backup.PARTS) + 1 and plan["bytes"] > 0 and plan["free"] > 0 and plan["same_drive"] is True
    assert client.post(PATH + "/create", json={"path": str(place)}).status_code == 202
    done = finish(client)["last"]
    assert done["ok"] is True and done["kind"] == "create" and done["files"] == plan["files"]
    copy = Path(done["path"])
    assert copy.parent == place and backup.is_backup(copy)

    assert client.post(PATH + "/verify", json={"path": str(copy)}).status_code == 202
    assert finish(client)["last"]["ok"] is True
    listing = client.get(PATH + "/folders", params={"path": str(place)}).json()
    assert [f["backup"] for f in listing["folders"]] == [True]

    fill(settings, "new")
    assert client.post(PATH + "/restore", json={"path": str(copy)}).status_code == 202
    state = finish(client)
    assert state["last"]["ok"] is True and state["pending"]["files"] == plan["files"] and state["restart"] == "manual"
    assert read_json(settings.data_path("notes")) == {"content": "new"}
    # Started by hand: Studio does not stop itself, because nobody would start it again
    manual = client.post(PATH + "/restart")
    assert manual.status_code == 409 and "start it again" in manual.json()["detail"]
    asked = []
    monkeypatch.setenv("CLOUDFREE_APP", "mac-app")
    monkeypatch.setattr(update_check, "shell_kind", lambda env=None: "mac-app")
    monkeypatch.setattr(platform_support, "request_shutdown", lambda: asked.append(1))
    assert client.post(PATH + "/restart").status_code == 202
    assert asked == [1] and update_check.restart_requested()
    update_check._set_restart(False)

    backup.apply_pending(settings)
    state = client.get(PATH).json()
    assert state["restored"]["ok"] is True and state["pending"] is None
    assert state["kept"][0]["path"] == state["restored"]["kept"] and state["kept"][0]["ready"] is False
    client.portal.call(client.app.state.studio.backups.finish_kept)
    assert client.get(PATH).json()["kept"][0]["ready"] is True
    assert client.post(PATH + "/seen").json()["restored"] is None
    # The kept content lies in Studio's own folder and may still be restored
    assert client.post(PATH + "/restore", json={"path": state["kept"][0]["path"]}).status_code == 202
    assert finish(client)["pending"] is not None
    assert client.post(PATH + "/cancel").json()["pending"] is None


def test_mistakes_and_cancel_are_shown(client, settings, place, monkeypatch):
    fill(settings)
    client.post(PATH + "/verify", json={"path": str(place)})
    last = finish(client)["last"]
    assert last["ok"] is False and "not a Studio backup" in last["detail"]
    client.post(PATH + "/restore", json={"path": str(place)})
    assert finish(client)["last"]["ok"] is False

    import threading
    copying = threading.Event()

    def slow(settings, target, control):
        copying.set()
        while True:
            control.tick()

    monkeypatch.setattr(backup, "create", slow)
    assert client.post(PATH + "/create", json={"path": str(place)}).json()["running"]["kind"] == "create"
    assert copying.wait(5)
    assert client.post(PATH + "/create", json={"path": str(place)}).status_code == 409
    assert client.app.state.studio._update_busy() is True
    state = client.post(PATH + "/cancel").json()
    assert state["running"] is None and "Canceled" in state["last"]["detail"]
    assert list(place.iterdir()) == []


def test_enterprise_keeps_the_data_on_its_volume(client, settings, place, monkeypatch):
    fill(settings)
    # Offline only cuts the network, its data lies in the normal folder
    monkeypatch.setattr(backup_api, "enterprise", SimpleNamespace(enabled=lambda: True, managed=lambda: False))
    assert client.get(PATH).json()["allowed"] is True
    monkeypatch.setattr(backup_api, "enterprise", SimpleNamespace(enabled=lambda: True, managed=lambda: True))
    assert client.get(PATH).json()["allowed"] is False
    assert client.get(PATH + "/folders").status_code == 403
    for action in ("plan", "create", "verify", "restore"):
        refused = client.post(f"{PATH}/{action}", json={"path": str(place)})
        assert refused.status_code == 403 and "encrypted" in refused.json()["detail"]


def test_storage_counts_frames_knowledge_and_kept_content(client, settings):
    for path in (settings.data_path("render_cache") / "job" / "0.png", settings.data_path("knowledge") / "index.bin",
                 settings.home / "before-restore-2026-01-01-000000" / "x"):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * 1_000_000)
    usage = client.get("/api/diagnose").json()["usage"]
    assert all(usage[key] >= 1_000_000 for key in ("render_cache", "knowledge", "kept")), usage


def test_storage_counts_every_data_folder(client, settings):
    """The parts add up to what lies on the drive, also for folders without a line of their own."""
    from studio_server.config import DATA_NAMES, MEDIA_NAMES

    client.app.state.studio._usage_cache = None
    before = client.get("/api/diagnose").json()["usage"]
    folders = [settings.data_path(name) for name, (legacy, _) in DATA_NAMES.items() if "." not in legacy]
    folders += [settings.media_path(name) for name in MEDIA_NAMES]
    for folder in folders:
        folder.mkdir(parents=True, exist_ok=True)
        (folder / "part.bin").write_bytes(b"x" * 1_048_576)
    client.app.state.studio._usage_cache = None
    usage = client.get("/api/diagnose").json()["usage"]
    assert usage["rest"] - before["rest"] >= 6 * 1_048_576, usage
    grown = sum(usage.values()) - sum(before.values())
    assert abs(grown - len(folders) * 1_048_576) < 200_000, (grown, len(folders))


def test_a_damaged_restore_note_does_not_break_the_page(client, settings):
    write_json(settings.data_path("restored"), ["x"])
    assert client.get(PATH).json()["restored"] is None
