from studio_server import workflows


def test_step_private_and_stateless(client, fake_llm, settings):
    assert client.post("/api/workspace/step", json={"instruction": "Translate", "text": "Hi"}).status_code == 503
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    client.app.state.studio.models.needs_setup(refresh=True)
    res = client.post("/api/workspace/step", json={"instruction": "Translate", "text": "Hi"})
    assert res.status_code == 200, res.text
    assert res.json()["text"] == "Hallo Welt!"
    assert {"available_before", "available_after"}.issubset(res.json()["stats"])
    assert fake_llm.messages[-1][-1]["content"] == "Hi"
    assert client.get("/api/chats").json() == []
    assert client.get("/api/status").json()["local_api"]["active"] == 0
    assert client.get("/api/status").json()["local_api"]["enabled"] is False
    assert client.post("/api/workspace/step", json={"instruction": "", "text": ""}).status_code == 422


def test_vision_routes(client, monkeypatch):
    monkeypatch.setattr(workflows.platform_support, "IS_MACOS", True)
    def run(args, **opts):
        assert opts["input"] == b"picture"
        return workflows.subprocess.CompletedProcess(args, 0, stdout=b"output")
    monkeypatch.setattr(workflows.subprocess, "run", run)
    headers = {"Content-Type": "application/octet-stream"}
    path = "/api/workspace/vision/"
    assert client.post(path + "ocr", content=b"picture", headers=headers).json()["text"] == "output"
    assert client.post(path + "foreground", content=b"picture", headers=headers).content == b"output"
    assert client.post(path + "other", content=b"picture", headers=headers).status_code == 422

    def missing_subject(args, **opts):
        raise workflows.subprocess.CalledProcessError(2, args)

    monkeypatch.setattr(workflows.subprocess, "run", missing_subject)
    response = client.post(path + "foreground", content=b"picture", headers=headers)
    assert response.status_code == 422
    assert "Motiv" in response.text or "subject" in response.text


def test_backup_round_trip(settings, tmp_path):
    import pytest
    from studio_server import backup

    settings.chats_dir.mkdir(parents=True, exist_ok=True)
    (settings.chats_dir / "test.json").write_text("{}", encoding="utf-8")
    secret = settings.data_path("local_api")
    secret.write_text("test secret", encoding="utf-8")
    target = tmp_path / "copy"
    restored = tmp_path / "restore"
    (settings.data_dir / "schedules.json").write_text('[{"enabled":true}]', encoding="utf-8")
    backup.copy(settings, target)
    saved, _ = backup.verify(target)
    assert not saved.data_path("local_api").exists()
    backup.copy(saved, restored, restore=True)
    assert (restored / settings.chats_dir.relative_to(settings.home) / "test.json").read_bytes() == b"{}"
    import json
    schedule = restored / settings.data_dir.relative_to(settings.home) / "schedules.json"
    assert json.loads(schedule.read_text()) == [{"enabled": False}]
    with pytest.raises(FileExistsError):
        backup.copy(saved, restored, restore=True)
    (saved.chats_dir / "test.json").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError):
        backup.copy(saved, tmp_path / "damaged", restore=True)
    assert not (tmp_path / "damaged").exists()
