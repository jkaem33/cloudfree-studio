import sys
import threading
import time

import pytest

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
    def output(command, data, cancel):
        assert data == b"picture"
        return b"output"
    monkeypatch.setattr(workflows, "output", output)
    headers = {"Content-Type": "application/octet-stream"}
    path = "/api/workspace/vision/"
    assert client.post(path + "ocr", content=b"picture", headers=headers).json()["text"] == "output"
    assert client.post(path + "foreground", content=b"picture", headers=headers).content == b"output"
    assert client.post(path + "other", content=b"picture", headers=headers).status_code == 422

    def missing_subject(command, data, cancel):
        raise workflows.subprocess.CalledProcessError(2, command)

    monkeypatch.setattr(workflows, "output", missing_subject)
    response = client.post(path + "foreground", content=b"picture", headers=headers)
    assert response.status_code == 422
    assert "Motiv" in response.text or "subject" in response.text


def test_the_program_of_a_mac_ends_when_nobody_waits_any_more():
    """Apple's Vision runs in a program of its own (vision.swift)."""
    def run(code, data=b"", **options):
        return workflows.output([sys.executable, "-c", "import sys, time; " + code], data, **options)

    data = b"x" * 3_000_000  # more than fits in a pipe, both ways
    # Swift compiles before it reads. Python 3.13.0 to 3.13.9 lost what was not yet read after a timeout
    assert run("time.sleep(1); d = sys.stdin.buffer.read(); time.sleep(.5); sys.stdout.buffer.write(d)", data) == data
    with pytest.raises(workflows.subprocess.CalledProcessError) as caught:
        run("sys.exit(2)", data)
    assert caught.value.returncode == 2
    cancel = threading.Event()
    threading.Timer(.3, cancel.set).start()
    for options in ({"cancel": cancel}, {"limit": .3}):
        began = time.monotonic()
        with pytest.raises(workflows.subprocess.TimeoutExpired):
            run("time.sleep(60)", data, **options)
        assert time.monotonic() - began < 10


def test_a_mac_that_needs_too_long_says_so(client, monkeypatch):
    """Not 422: the file is fine, so the chat keeps the button to try again."""
    monkeypatch.setattr(workflows.platform_support, "IS_MACOS", True)
    whole = workflows.output
    monkeypatch.setattr(workflows, "output", lambda command, data, cancel: whole(
        [sys.executable, "-c", "import time; time.sleep(60)"], data, cancel, limit=.3))
    for lang, words in (("en", "longer than the time limit"), ("de", "länger gedauert als erlaubt")):
        answer = client.post("/api/workspace/vision/ocr", content=b"%PDF", headers={"X-Cloudfree-Lang": lang})
        assert answer.status_code == 504 and words in answer.json()["detail"]


def test_backup_round_trip(settings, tmp_path):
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
    import json
    # A new place has no proof that it made the backup
    assert json.loads((restored / settings.chats_dir.relative_to(settings.home) / "test.json").read_text()) == {"foreign": "text"}
    schedule = restored / settings.data_dir.relative_to(settings.home) / "schedules.json"
    assert json.loads(schedule.read_text()) == [{"enabled": False}]
    with pytest.raises(FileExistsError):
        backup.copy(saved, restored, restore=True)
    (saved.chats_dir / "test.json").write_text("changed", encoding="utf-8")
    with pytest.raises(ValueError):
        backup.copy(saved, tmp_path / "damaged", restore=True)
    assert not (tmp_path / "damaged").exists()
