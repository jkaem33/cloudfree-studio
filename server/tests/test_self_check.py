"""The self-check: what it finds, what it repairs, and what it leaves to a click."""

import json
import os
import stat
import time
from dataclasses import replace
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from studio_server import platform_support, self_check
from test_models import FakeServer, mac, make_catalog


def check(client):
    r = client.get("/api/self-check")
    assert r.status_code == 200, r.text
    return r.json()


def found(client, prefix=""):
    return {f["id"]: f for f in check(client)["findings"] if f["id"].startswith(prefix)}


def repair(client, fix, status=200):
    r = client.post("/api/self-check/fix", json={"id": fix})
    assert r.status_code == status, r.text
    return r.json()


@pytest.fixture
def shop(make_app):
    """A Studio on a Mac whose catalog holds three small models from a fake server."""
    server = FakeServer()
    app = make_app(start_workers=False)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000),
                    headers={"X-Cloudfree-Lang": "en"}) as c:
        manager = app.state.studio.models
        manager.cat = make_catalog(server)
        manager.detect = lambda: mac(32)
        manager.client_factory = lambda: httpx.Client(transport=httpx.MockTransport(server.handler))
        manager.retry_delays = (0.0,)
        c.manager, c.server, c.studio = manager, server, app.state.studio
        yield c


def installed(client, eid):
    for _ in range(500):
        if client.get(f"/api/models/{eid}").json()["state"] == "installed":
            return
        time.sleep(0.01)
    raise AssertionError(client.get(f"/api/models/{eid}").json()["state"])


def test_every_part_is_named_and_a_missing_chat_model_is_a_problem(client):
    body = check(client)
    assert [c["id"] for c in body["checks"]] == [name for name, _ in self_check.CHECKS]
    states = {c["id"]: c["state"] for c in body["checks"]}
    assert states["chat"] == "problem" and states["folders"] == states["private"] == "ok"
    chat = next(f for f in body["findings"] if f["id"] == "chat")
    assert chat["fixes"][0]["open"] == "models" and not chat["fixes"][0]["harmless"]
    # problems first
    levels = [f["level"] for f in body["findings"]]
    assert levels == sorted(levels, reverse=True)
    # a page to open is no repair of the server
    repair(client, "open:models", 409)


@pytest.mark.skipif(platform_support.IS_WINDOWS, reason="no such modes")
def test_private_files_become_private_again(client, settings):
    client.post("/api/chats", json={})
    file = next(settings.chats_dir.glob("*.json"))
    os.chmod(file, 0o644)
    finding = found(client)["private"]
    assert finding["level"] == "problem" and finding["fixes"][0]["harmless"]
    assert file.name not in json.dumps(finding)
    body = repair(client, "private")
    assert "private" not in {f["id"] for f in body["findings"]}
    assert stat.S_IMODE(file.stat().st_mode) == 0o600
    repair(client, "private", 409)  # nothing left to repair


def test_damaged_files_are_named_with_the_way_to_the_backup(make_app, settings):
    settings.ensure_dirs()
    (settings.data_dir / "personas.json").write_text("{ no json")
    chat = settings.chats_dir / "11111111111111111111111111111111.json"
    chat.write_text("{")
    with TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        c.headers["X-Cloudfree-Lang"] = "en"
        c.get("/api/chats")
        findings = found(c)
        assert [f["open"] for f in findings["files"]["fixes"]] == [None, "backup"]
        assert "personas" in findings["files"]["detail"] and "A chat could not be read" in findings["files"]["detail"]
        repair(c, "understood")
        assert "files" not in found(c) and chat.exists() and list(settings.broken_dir.glob("personas.*.json"))


def test_a_folder_without_access_is_a_problem(client, monkeypatch):
    # root may write everywhere, so the answer of the system is replaced
    settings = client.app.state.studio.settings
    monkeypatch.setattr(self_check, "_writable", lambda folder: folder != settings.media_dir)
    finding = next(iter(found(client, "folder:").values()))
    assert finding["level"] == "problem" and finding["steps"] and not finding["fixes"]


def test_the_page_that_is_copied_for_others_holds_no_path(client, monkeypatch, tmp_path):
    studio = client.app.state.studio
    settings = studio.settings
    client.headers["X-Cloudfree-Lang"] = "en"
    monkeypatch.setattr(type(studio.backups.auto), "overdue", lambda self: True)
    studio.backups.auto.error = f"Could not write to {tmp_path}/Erikas Platte."
    late = found(client)["backup_late"]
    assert "stands with the backups" in late["detail"] and "Erika" not in json.dumps(late)
    studio.backups.auto.error = None  # overdue because its drive is away
    assert found(client)["backup_late"]["detail"] is None

    # the image engine names its program and its models with the whole path
    program = tmp_path / "Erikas Programme" / "draw-things-cli"
    monkeypatch.setattr(studio.engine, "binary", program, raising=False)
    features = studio.features_view()
    features["images"] |= {"supported": True, "available": False, "reason": "engine_missing",
                           "detail": f"{program} not found. Model folder is missing: {settings.models_dir}"}
    monkeypatch.setattr(studio, "features_view", lambda: features)
    detail = found(client)["image_engine"]["detail"]
    assert detail == f"draw-things-cli not found. Model folder is missing: {settings.models_dir.name}"

    # and a models folder of the person's own can lie anywhere
    monkeypatch.setattr(studio, "settings", replace(settings, models_root=tmp_path / "Erikas Platte" / "KI"))
    (tmp_path / "Erikas Platte" / "KI").mkdir(parents=True)
    monkeypatch.setattr(self_check, "_writable", lambda folder: False)
    names = set(found(client, "folder:"))
    assert "folder:KI" in names and f"folder:{settings.data_dir.name}" in names
    assert "Erika" not in json.dumps(check(client))


def test_a_folder_every_account_of_windows_can_read_is_named(client, settings, monkeypatch):
    monkeypatch.setattr(platform_support, "open_to_all_accounts", lambda folder: False)
    assert "open_folder" not in found(client)
    asked = []
    monkeypatch.setattr(platform_support, "open_to_all_accounts", lambda folder: asked.append(folder) or True)
    finding = found(client)["open_folder"]
    assert asked == [settings.data_dir]
    assert finding["check"] == "private" and finding["level"] == "hint" and finding["steps"] and not finding["fixes"]


def test_half_download_can_be_finished_or_removed(shop, settings):
    folder = settings.models_dir / "Tiny-MLX"
    folder.mkdir(parents=True)
    (folder / "config.json.part").write_bytes(b"x" * 100)
    finding = found(shop)["half:tiny-mlx"]
    assert [f["id"] for f in finding["fixes"]] == ["download:tiny-mlx", "clean:tiny-mlx"]
    assert finding["fixes"][1]["ask"] and not any(f["harmless"] for f in finding["fixes"])
    assert shop.server.requests == []  # looking never downloads
    repair(shop, "clean:tiny-mlx")
    assert not list(folder.glob("*.part")) and "half:tiny-mlx" not in found(shop)
    good = next(data for url, data in shop.server.files.items() if url.endswith("/config.json"))
    (folder / "config.json.part").write_bytes(good[:100])
    repair(shop, "download:tiny-mlx")
    installed(shop, "tiny-mlx")
    assert found(shop, "half") == {} and shop.server.requests


def test_a_changed_file_can_only_be_downloaded_again(shop, settings):
    shop.post("/api/models/tiny-mlx/download")
    installed(shop, "tiny-mlx")
    assert found(shop, "changed") == {}
    file = settings.models_dir / "Tiny-MLX" / "config.json"
    good = file.read_bytes()
    file.write_bytes(good[:-10])
    finding = found(shop)["changed:tiny-mlx"]
    assert finding["level"] == "problem" and finding["fixes"][0]["id"] == "download:tiny-mlx"
    repair(shop, "download:tiny-mlx")
    installed(shop, "tiny-mlx")
    assert file.read_bytes() == good and found(shop, "changed") == {}


def test_an_unchecked_model_is_checked_by_the_harmless_repair(shop, settings):
    shop.post("/api/models/tiny-gguf/download")
    installed(shop, "tiny-gguf")
    shop.manager.state.verified = {}
    shop.studio.manifest.entries = {}
    shop.manager._quick_verified = True
    finding = found(shop)["unchecked:tiny-gguf"]
    assert finding["level"] == "hint" and finding["fixes"][0]["harmless"]
    before = len(shop.server.requests)
    repair(shop, "verify:tiny-gguf")
    for _ in range(300):
        if shop.get("/api/models/tiny-gguf").json()["verified"]:
            break
        time.sleep(0.01)
    assert "unchecked:tiny-gguf" not in found(shop) and len(shop.server.requests) == before


def test_an_old_engine_is_named_and_offered(shop, settings, monkeypatch):
    root = settings.engine_root / "llama.cpp"
    (root / "b0").mkdir(parents=True)
    monkeypatch.setattr(self_check, "current_build", lambda folder, names: "b0" if folder == root else None)
    finding = found(shop)["engine:llamacpp"]
    assert "b0" in finding["detail"] and "b1" in finding["detail"] and finding["fixes"][0]["id"] == "download:llama.cpp-test"


def test_no_download_is_offered_where_studio_has_no_network(shop, settings, monkeypatch):
    folder = settings.models_dir / "Tiny-MLX"
    folder.mkdir(parents=True)
    (folder / "config.json.part").write_bytes(b"x" * 100)
    offline = SimpleNamespace(enabled=lambda: True, managed=lambda: False, downloads=lambda: [])
    monkeypatch.setattr(self_check, "enterprise", offline)
    assert [f["id"] for f in found(shop)["half:tiny-mlx"]["fixes"]] == ["clean:tiny-mlx"]
    repair(shop, "download:tiny-mlx", 409)


def test_a_paused_queue_is_continued_only_by_its_own_button(client):
    jobs = client.app.state.studio.jobs
    jobs.set_paused(True)
    assert "queue_paused" not in found(client)  # nothing waits
    assert client.post("/api/jobs", json={"prompt": "Ein Haus"}).status_code == 201
    finding = found(client)["queue_paused"]
    assert finding["fixes"][0]["id"] == "queue" and not finding["fixes"][0]["harmless"]
    repair(client, "queue")
    assert jobs.user_paused is False


def test_one_broken_part_does_not_stop_the_others(client, monkeypatch):
    def broken(studio, slow):
        raise RuntimeError("boom")

    monkeypatch.setattr(self_check, "CHECKS", (("disk", broken), *(c for c in self_check.CHECKS if c[0] == "chat")))
    body = check(client)
    assert [f["id"] for f in body["findings"]] == ["chat", "failed:disk"]
    assert "boom" not in json.dumps(body)


def test_disk_and_backup(client, monkeypatch):
    studio = client.app.state.studio
    studio.betrieb.disk = {"free": studio.betrieb.disk_min_free - 1, "total": 10**12}
    assert found(client)["disk"]["level"] == "problem"
    assert "backup_none" not in found(client)
    for _ in range(5):
        client.post("/api/chats", json={})
    assert found(client)["backup_none"]["fixes"][0]["open"] == "backup"
    monkeypatch.setattr(type(studio.backups.auto), "overdue", lambda self: True)
    assert found(client)["backup_late"]["level"] == "problem"
