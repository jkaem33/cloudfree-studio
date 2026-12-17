"""API end to end with fakes: jobs, status, memory rule, events."""

import threading

from conftest import read_sse, wait_for


def job_state(client, job_id):
    return client.get(f"/api/jobs/{job_id}").json()["state"]


def test_status_shape(client):
    s = client.get("/api/status").json()
    assert s["llm"] == {
        "model": "Qwen3.6 35B-A3B",
        "state": "unloaded",
        "idle_unload_minutes": 15,
        "unload_at": None,
        "last_unload_reason": None,
        "vision": False,
        "mode": None,
        # chat backend id (llm_backends): "mlx" | "llamacpp"; the test fake has none
        "backend": "custom",
    }
    assert s["engine"] == {
        "id": "drawthings",
        "label": "Draw Things Engine",
        "version": "v26.1128.0",
        "ready": True,
        "detail": None,
        "models_missing": [],
        "estimates": {
            "entwurf": {"seconds": 45, "count": 0, "source": "Richtwert"},
            "final": {"seconds": 257, "count": 0, "source": "Richtwert"},
        },
    }
    assert "drawthings" not in s
    assert s["queue"] == {"waiting": 0, "later": 0, "running": None, "paused": False}
    assert s["workbench"] == "frei"
    assert s["estimates"] == {"entwurf": 45, "final": 257, "final-verfeinern": 71, "entwurf-bild": 70,
                              "hochskalieren-x2": 15, "hochskalieren-x4": 25}
    assert s["images_total"] == 0


def test_presets_endpoint(client):
    body = client.get("/api/presets").json()
    ids = [p["id"] for p in body["presets"]]
    assert ids == ["entwurf", "final"]
    assert body["presets"][0]["expected_seconds"]["quer"] == 45
    assert [p["model_name"] for p in body["presets"]] == ["Qwen Image 2.1 Turbo", "Qwen Image 2.1"]
    assert {"id": "story", "width": 768, "height": 1344} in body["sizes"]


def test_job_validation(client):
    r = client.post("/api/jobs", json={"prompt": "x", "preset": "entwurf", "width": 1000, "height": 1000})
    assert r.status_code == 422 and r.json()["detail"].startswith("Ungültige Bildgröße")
    r = client.post("/api/jobs", json={"prompt": "x", "preset": "turbo", "width": 1216, "height": 896})
    assert r.status_code == 422 and "Qualität" in r.json()["detail"]
    r = client.post("/api/jobs", json={"prompt": "x", "preset": "final", "width": 1216, "height": 896, "seed": 2**32})
    assert r.status_code == 422 and r.json()["detail"] == "Ungültiger Wert für „Seed“."
    r = client.post("/api/jobs", json={"prompt": "  ", "preset": "final", "width": 1216, "height": 896})
    assert r.status_code == 422 and r.json()["detail"] == "Der Prompt ist leer."
    r = client.post("/api/jobs", content="kein json", headers={"content-type": "application/json"})
    assert r.status_code == 422 and "JSON" in r.json()["detail"]


def test_full_flow_memory_rule(client, fake_llm, fake_engine, log):
    chat = client.post("/api/chats").json()
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hi"}) as r:
        read_sse(r)
    assert client.get("/api/status").json()["llm"]["state"] == "ready"

    job = client.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896, "seed": 42})
    assert job.status_code == 201
    job = job.json()
    assert job["sheet"] == "B-0001" and job["state"] == "wartet" and job["seed"] == 42
    assert job["expected_seconds"] == 45 and job["steps"] == 8
    wait_for(lambda: job_state(client, job["id"]) == "fertig")
    done = client.get(f"/api/jobs/{job['id']}").json()
    assert done["progress"] == 1.0 and done["image_id"]
    # Memory rule: unload the text model before the image engine
    assert log == ["llm.load", "llm.generate", "llm.unload", "engine.run"]
    status = client.get("/api/status").json()
    assert status["llm"]["state"] == "unloaded"
    assert status["workbench"] == "frei"
    assert status["engine"]["ready"] is True
    image = client.get(f"/api/images/{done['image_id']}").json()
    assert image["prompt"] == "a fox" and image["seed"] == 42 and image["preset"] == "entwurf"
    assert image["model"] == "qwen_image_2.1_turbo_i8x.ckpt" and image["sheet"] == "B-0001"
    assert client.get(image["url"]).status_code == 200

    # Final from a draft: by default as a refinement (draft image as --image, strength 0.55, 24 steps)
    final = client.post(f"/api/jobs/{job['id']}/final")
    assert final.status_code == 201
    final = final.json()
    assert final["preset"] == "final" and final["seed"] == 42 and final["parent_id"] == job["id"]
    assert final["sheet"] == "B-0002" and final["art"] == "verfeinern" and final["strength"] == 0.55
    assert final["source_image_id"] == done["image_id"] and final["expected_seconds"] == 71
    wait_for(lambda: job_state(client, final["id"]) == "fertig")
    argv = fake_engine.calls[-1]["argv"]
    assert argv[argv.index("--model") + 1] == "qwen_image_2.1_i8x.ckpt"
    assert '"steps":24' in argv[argv.index("--config-json") + 1]
    assert argv[argv.index("--strength") + 1] == "0.55" and "--image" in argv

    # The chat loads the model again
    with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Noch da?"}) as r:
        events = read_sse(r)
    assert events[0][0] == "loading"
    listing = client.get("/api/jobs").json()
    assert [j["sheet"] for j in listing] == ["B-0002", "B-0001"]

    # A free final (40 steps, no input image) stays an option
    frei = client.post(f"/api/jobs/{job['id']}/final", json={"art": "text"}).json()
    assert frei["art"] == "text" and frei["steps"] == 40 and frei["source_image_id"] is None


def test_chat_waits_while_image_runs(client, fake_llm, fake_engine, log):
    fake_engine.configure(hold_at=2)
    job = client.post("/api/jobs", json={"prompt": "a fox", "preset": "final", "width": 1216, "height": 896}).json()
    wait_for(lambda: fake_engine.holding)
    queued = client.post("/api/jobs", json={"prompt": "two", "preset": "entwurf", "width": 1216, "height": 896}).json()

    status = client.get("/api/status").json()
    assert status["workbench"] == "bild"
    assert status["queue"]["waiting"] == 1
    running = status["queue"]["running"]
    assert running["id"] == job["id"] and running["state"] == "druckt"
    assert running["phase"] == "rechnet" and running["step"] == 2 and running["steps"] == 40
    assert running["progress"] == 0.025 and running["estimated"] is False

    chat = client.post("/api/chats").json()
    result = {}

    def run():
        with client.stream("POST", f"/api/chats/{chat['id']}/messages", json={"content": "Hallo"}) as r:
            result["events"] = read_sse(r)

    t = threading.Thread(target=run)
    t.start()
    wait_for(lambda: client.get(f"/api/chats/{chat['id']}").json()["generating"])
    assert client.delete(f"/api/jobs/{queued['id']}").json()["state"] == "abgebrochen"
    fake_engine.release()
    t.join(10)
    events = result["events"]
    assert events[0][0] == "waiting"
    waiting = events[0][1]
    assert waiting["holder"] == "bild" and "B-0001" in waiting["reason"]
    assert isinstance(waiting["seconds"], int) and 0 <= waiting["seconds"] <= 257
    assert [e for e, _ in events][1] == "loading"
    assert events[-1][0] == "done"
    assert log.index("engine.run") < log.index("llm.load")
    assert job_state(client, queued["id"]) == "abgebrochen"
    assert client.delete("/api/jobs/gibtsnicht").status_code == 404
    # finished jobs: 409
    r = client.delete(f"/api/jobs/{job['id']}")
    assert r.status_code == 409 and r.json()["detail"] == "Der Auftrag ist schon beendet."


def test_cancel_running_job_via_api(client, fake_engine, settings):
    fake_engine.configure(hold_at=3)
    job = client.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896}).json()
    wait_for(lambda: fake_engine.holding)
    pid = fake_engine.calls[0]["pid"]
    r = client.delete(f"/api/jobs/{job['id']}")
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "abgebrochen" and body["phase"] is None and body["image_id"] is None
    import os

    try:
        os.kill(pid, 0)
        alive = True
    except ProcessLookupError:
        alive = False
    assert not alive
    status = client.get("/api/status").json()
    assert status["workbench"] == "frei" and status["queue"]["running"] is None
    assert list(settings.arbeit_dir.iterdir()) == []
    assert client.get("/api/images").json()["total"] == 0


def test_status_reports_missing_engine(make_app, fake_engine):
    fake_engine.binary.unlink()
    from fastapi.testclient import TestClient

    with TestClient(make_app(), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        engine = c.get("/api/status").json()["engine"]
    assert engine["ready"] is False and engine["models_missing"] == []
    assert engine["detail"].startswith("Bild-Engine nicht bereit – Bild-Engine fehlt")


def test_events_stream_starts_with_status(client):
    with client.stream("GET", "/api/events") as r:
        assert r.headers["content-type"].startswith("text/event-stream")
        lines = []
        for line in r.iter_lines():
            if line == "" and lines:
                break
            lines.append(line)
    assert lines[0] == "event: status"
    assert '"workbench": "frei"' in lines[1]


def test_job_with_unknown_parent_is_accepted(client):
    # Gallery -> "Render as final" points to the draft; it may already have dropped out
    # of jobs.json. The reference is still taken over.
    r = client.post(
        "/api/jobs",
        json={"prompt": "x", "preset": "final", "width": 1216, "height": 896, "seed": 7, "parent_id": "gibtesnicht"},
    )
    assert r.status_code == 201
    assert r.json()["parent_id"] == "gibtesnicht"
