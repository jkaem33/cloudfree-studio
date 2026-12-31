import hashlib

from fastapi.testclient import TestClient

from studio_server import audio_tools, creative, engine, hub


def test_scheduled_steps_permission_history_and_pause(client, settings, fake_llm):
    path = "/api/workspace/schedules"
    body = dict(name="Test", minutes=15, steps=["Read", "Write"], text="local")
    assert client.post(path, json=body).status_code == 422
    settings.model_dir.mkdir(parents=True, exist_ok=True)
    client.app.state.studio.models.needs_setup(refresh=True)
    row, = client.post(path, json=dict(body, approved=True)).json()
    task = client.app.state.schedules
    item = path + "/" + row["id"]

    def due():
        rows = task.read()
        rows[0]["next"] = 0
        task.save(rows)
        client.portal.call(task.tick)
        return client.get(path).json()[0]["history"]

    client.post(item + "/pause")
    assert due() == []
    client.post(item + "/resume")
    assert due()[0]["text"] == "Hallo Welt!"
    assert fake_llm.messages[-1][-1]["content"] == "Hallo Welt!"
    for _ in range(5):
        history = due()
    assert len(history) == 5
    assert client.post(item + "/remove").json() == []
    assert client.post(item + "/resume").status_code == 404


def test_status_names_the_voices_that_can_read_aloud(client, monkeypatch):
    manager = client.app.state.studio.models
    voices = lambda: [v["id"] for v in client.get("/api/status").json()["voices"]]  # noqa: E731
    assert voices() == []
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id in ("piper-thorsten", "piper-lessac"))
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: e.id != "piper-lessac")
    assert voices() == []  # checked once, but the file is gone
    monkeypatch.setattr(manager, "install", lambda e: ("complete", []))
    assert voices() == ["piper-thorsten"]


def test_audio_approval_and_output(client, monkeypatch):
    path = audio_tools.PREFIX
    body = dict(voice="piper-thorsten", text="Hallo")
    assert client.post(path+"tts", json=dict(body, voice="../model")).status_code == 422
    assert client.post(path+"speakers?count=55", content=b"").status_code == 422
    manager = client.app.state.studio.models
    monkeypatch.setattr(manager, "entry_verified", lambda e: True)
    assert client.post(path+"tts", json=body).status_code == 409
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    output = b"invalid"

    async def execute(request, action, files, data, count):
        assert action == "tts" and len(files) == 1
        return output

    monkeypatch.setattr(audio_tools, "execute", execute)
    assert client.post(path+"tts", json=body).status_code == 422
    output = b"RIFF1234WAVE"
    res = client.post(path+"tts", json=body)
    assert res.content == output and res.headers["cache-control"] == "no-store"


def test_import_adapter_verified(make_app, tmp_path, monkeypatch):
    backend = engine.DrawThingsEngine(binary=tmp_path/"cli", models_dir=tmp_path/"models", work_dir=tmp_path/"work")
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    monkeypatch.setattr(creative.model_download, "move_to_trash", lambda path: path.rename(tmp_path/"trash"))
    data = engine.SQLITE_MAGIC + b"test"
    digest = hashlib.sha256(data).hexdigest()
    api = creative.ADAPTER
    args = dict(name="Test", license="Test-license", sha256=digest)
    with TestClient(make_app(engine=backend), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        def upload(content):
            return c.post(api, params=args, content=content, headers={"Content-Type": "application/octet-stream"})
        assert upload(data).status_code == 422
        args["consent"] = "true"
        assert upload(engine.SQLITE_MAGIC + b"incorrect").status_code == 422
        assert upload(data).status_code == 200
        assert upload(data).status_code == 422
        assert c.get(creative.ENDPOINT).json()[0]["sha256"] == digest
        assert c.delete(api+"/"+digest).status_code == 200
        assert (tmp_path/"trash").read_bytes() == data
        assert c.get(creative.ENDPOINT).json() == []


def test_adapter_discovery(monkeypatch, settings):
    info = dict(sha="a"*40, tags=["lora"], cardData={"license": "mit", "base_model": "other"},
                siblings=[dict(rfilename=name, size=8192, lfs=dict(sha256="b"*64))
                          for name in ("style.ckpt", "run.py", "other.safetensors", "../evil.ckpt")])
    monkeypatch.setattr(hub, "fetch", lambda *a, **k: info)
    assert not hub.search("owner/model", "lora")["files"]
    info["cardData"]["base_model"] = "Qwen/Qwen-Image-2.1"
    item, = hub.search("owner/model", "lora")["files"]
    entry = item.entry(hub.combined(settings))
    assert entry.role == "lora" and entry.files[0].url.endswith("/"+info["sha"]+"/style.ckpt")
