"""The own models folder (STUDIO_MODELS_DIR) on a drive that is not connected."""

import json
import os
import subprocess
import sys
import time
from dataclasses import replace
from types import SimpleNamespace

import pytest

from fastapi.testclient import TestClient

from conftest import quiet_betrieb
from studio_server import hub, i18n, models, platform_support
from studio_server.app import create_app
from studio_server.config import ConfigError, load_settings, remember_models_drive
from studio_server.operations import KeepAwake
from test_model_lifecycle import install, shrink
from test_models import mac


@pytest.fixture(autouse=True)
def english():
    with i18n.use_lang("en"):
        yield


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """A "drive" at tmp_path/mount: `mounted` decides what the system says about it."""
    mount = tmp_path / "mount"
    (mount / "models").mkdir(parents=True)
    state = {"mounted": True}
    real = os.path.ismount
    monkeypatch.setattr(os.path, "ismount", lambda p: state["mounted"] if str(p) == str(mount.resolve()) else real(p))
    monkeypatch.setenv("STUDIO_MODELS_DIR", str(mount.resolve() / "models"))
    return mount, state


def test_a_wrong_setting_is_one_sentence(tmp_path, monkeypatch):
    for wrong in ("models", str(tmp_path / "file")):
        (tmp_path / "file").write_text("x")
        monkeypatch.setenv("STUDIO_MODELS_DIR", wrong)
        with pytest.raises(ConfigError, match="full path"):
            load_settings(home=tmp_path / "home")
    env = {**os.environ, "STUDIO_HOME": str(tmp_path / "home"), "STUDIO_MODELS_DIR": "models"}
    for module in ("studio_server", "studio_server.config", "studio_server.backup", "studio_server.model_setup"):
        args = {"studio_server.config": ["--shell"], "studio_server.backup": ["create", str(tmp_path / "x")],
                "studio_server.model_setup": ["--list"]}.get(module, [])
        done = subprocess.run([sys.executable, "-m", module, *args], env=env, capture_output=True, text=True, timeout=60)
        assert done.returncode in (1, 2) and "Traceback" not in done.stderr, (module, done.stderr)
        assert "STUDIO_MODELS_DIR" in done.stdout + done.stderr


def test_missing_folder_and_leftover_mount_point(tmp_path, drive):
    mount, state = drive
    settings = load_settings(home=tmp_path / "home")
    assert settings.models_missing is False
    remember_models_drive(settings)
    assert json.loads(settings.data_path("models_drive").read_text())["mount"] == str(mount.resolve())
    # The drive is gone, its empty folder is still there
    state["mounted"] = False
    assert settings.models_missing is True
    state["mounted"] = True
    assert settings.models_missing is False
    (mount / "models").rmdir()
    assert settings.models_missing is True


def test_a_folder_in_volumes_without_a_drive_is_a_missing_drive(monkeypatch):
    if not platform_support.IS_MACOS:
        pytest.skip("fixed place of drives on macOS")
    assert platform_support.unmounted("/Volumes/Studio-Test-Missing/models")
    assert not platform_support.unmounted("/Users/Shared")
    assert all(os.path.ismount(p) and not p.is_symlink() for p in platform_support.external_drives())
    out = ("/dev/disk3s3 on /Volumes/Recovery (apfs, local, nobrowse)\n"
           "/dev/disk4s1 on /Volumes/My on (1) disk (exfat, local, nodev)\n")
    monkeypatch.setattr(platform_support.subprocess, "run", lambda *a, **k: SimpleNamespace(stdout=out))
    assert platform_support._hidden_mounts() == {"/Volumes/Recovery"}


@pytest.fixture
def studio_client(tmp_path, drive, fake_llm, fake_engine):
    """Studio that starts while the drive is not connected."""
    mount, state = drive
    settings = load_settings(home=tmp_path / "home", layout="legacy")
    remember_models_drive(settings)
    state["mounted"] = False
    fake_engine.models_dir = settings.engine_models_dir
    app = create_app(settings, llm_backend=fake_llm, engine=fake_engine.make(settings.work_dir),
                     betrieb=quiet_betrieb(settings.home), keep_awake=KeepAwake(enabled=False))
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000),
                    headers={"X-Cloudfree-Lang": "en"}) as client:
        yield client


def test_studio_runs_without_the_drive_and_uses_it_when_it_is_back(drive, studio_client, fake_llm):
    (_mount, state), client = drive, studio_client
    studio = client.app.state.studio
    models = studio.settings.models_dir
    status = client.get("/api/status").json()
    assert status["models"]["drive_missing"] == str(models)
    assert status["models"]["needs_setup"] is False
    assert status["features"]["chat"]["available"] is False
    assert "not connected" in status["features"]["chat"]["detail"]
    # Every way that writes models refuses instead of filling the internal disk
    entry = next(m for m in client.get("/api/models").json()["models"]
                 if m["supported"] and not m["retired"] and not m["license"]["requires_acceptance"] and "chat" in m["roles"])
    refused = client.post(f"/api/models/{entry['id']}/download", json={})
    assert (refused.status_code, refused.json()["code"]) == (409, "drive_missing")
    if platform_support.IS_MACOS:
        style = client.post("/api/workspace/adapter", params={"name": "Test", "license": "MIT", "sha256": "0" * 64, "consent": True},
                            content=b"x", headers={"content-type": "application/octet-stream"})
        assert style.status_code == 409 and "not connected" in style.json()["detail"]
    assert list(models.iterdir()) == []

    state["mounted"] = True
    studio.settings.model_dir.mkdir()
    (studio.settings.model_dir / "config.json").write_text("{}")
    client.portal.call(studio.watch_models_drive)
    status = client.get("/api/status").json()
    assert status["models"]["drive_missing"] is None and status["models"]["needs_setup"] is False
    assert "not connected" not in (status["features"]["chat"]["detail"] or "")
    assert studio.llm.backend is not fake_llm  # made again now that the folder can be read


def test_no_model_leaves_the_list_while_the_drive_is_away(drive, studio_client):
    """Its files may be on the drive; nobody could remove them later."""
    (_mount, state), client = drive, studio_client
    manager = client.app.state.studio.models
    uid = hub.register_model(manager, hub.Artifact(repo="demo/x", revision="a" * 40, license="mit", size=1,
                                                   sha256="a" * 64, filename="x.gguf"))
    manager.accept_license(uid)
    manager.unusable = ["hf-old-entry"]
    for eid in (uid, "hf-old-entry"):
        refused = client.delete(f"/api/models/{eid}/registration")
        assert (refused.status_code, refused.json()["code"]) == (409, "drive_missing")
    assert hub.combined(manager.settings).get(uid) and uid in manager.state.licenses
    state["mounted"] = True
    assert client.delete(f"/api/models/{uid}/registration").status_code == 200


@pytest.mark.parametrize("only", [False, True], ids=["next to the usual ones", "only the chosen ones"])
def test_the_chosen_dictation_and_knowledge_models_are_used_when_the_drive_is_back(
        tmp_path, drive, fake_llm, fake_engine, monkeypatch, only):
    mount, state = drive
    settings = load_settings(home=tmp_path / "home", layout="legacy")
    remember_models_drive(settings)
    before = models.ModelManager(settings, detect=lambda: mac(32))
    usual = ["whisper-large-v3-turbo-mlx", "qwen3-embedding-0.6b-gguf"]
    contents = shrink(before, *usual)
    chosen = [replace(before.cat.get(eid), id=uid, name=uid, path=uid)
              for eid, uid in zip(usual, ("hf-whisper", "hf-embed-1"))]
    before.cat = replace(before.cat, entries=before.cat.entries + tuple(chosen))
    monkeypatch.setattr(hub, "combined", lambda settings: before.cat)
    for eid, e in zip(usual, chosen):
        install(before, e.id, contents[eid])
        before.accept_license(e.id)
        if not only:
            install(before, eid, contents[eid])
    before.state.active = {"dictation": "hf-whisper", "embedding": "hf-embed-1"}
    before.state.save()

    def plug(there):
        away = mount / "away"
        # Windows renames no folder while a background check reads a file in it
        for left in range(100, -1, -1):
            try:
                (away if there else mount / "models").rename(mount / "models" if there else away)
                break
            except PermissionError:
                if not left:
                    raise
                time.sleep(0.05)
        state["mounted"] = there

    plug(False)
    fake_engine.models_dir = settings.engine_models_dir
    app = create_app(settings, llm_backend=fake_llm, engine=fake_engine.make(settings.work_dir),
                     betrieb=quiet_betrieb(settings.home), keep_awake=KeepAwake(enabled=False))
    studio = app.state.studio
    studio.models.detect = lambda: mac(32)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as client:
        assert studio.diktat.backend is None and studio.einbettung.backend is None
        plug(True)
        client.portal.call(studio.watch_models_drive)
        assert studio.diktat.backend.model_dir == settings.models_dir / "hf-whisper"
        assert studio.wissen.embed_model_name == "hf-embed-1"
        assert (studio.diktat.name, studio.einbettung.name) == ("hf-whisper", "hf-embed-1")
        # The drive drops out for a moment while both are loaded: their processes are not lost
        loaded = []
        for service in (studio.diktat, studio.einbettung):
            service.backend = SimpleNamespace(loaded=True, model_dir=service.backend.model_dir, unload=lambda: None,
                                              model_name="hf-embed-1", backend_id="llamacpp")
            loaded.append(service.backend)
        for there in (False, True):
            plug(there)
            client.portal.call(studio.watch_models_drive)
        assert [studio.diktat.backend, studio.einbettung.backend] == loaded
