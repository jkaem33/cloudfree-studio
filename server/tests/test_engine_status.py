"""The one image engine: status.engine (version, readiness, estimate), metadata and timing."""

import json

import pytest
from fastapi.testclient import TestClient

from studio_server.events import EventBus
from studio_server.images import ImageStore
from studio_server.jobs import JobManager
from studio_server.llm import LLMService
from studio_server.timing import Timing
from studio_server.workbench import Workbench

from conftest import wait_for, mode_is


def local_client(app) -> TestClient:
    return TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000))


# ---- API ---------------------------------------------------------------------

def test_status_engine_reports_version_and_guide_estimates(client):
    engine = client.get("/api/status").json()["engine"]
    assert engine["id"] == "drawthings" and engine["label"] == "Draw Things Engine"
    assert engine["version"] == "v26.1128.0"
    assert engine["ready"] is True and engine["detail"] is None and engine["models_missing"] == []
    # Without own runs: explicitly reference values, not "measured"
    assert engine["estimates"] == {
        "entwurf": {"seconds": 45, "count": 0, "source": "Richtwert"},
    }


def test_status_engine_estimates_use_measured_runs_and_ignore_unknown_engines(make_app, settings):
    settings.ensure_dirs()
    settings.timing_file.write_text(json.dumps({
        "drawthings:entwurf@1.09": {"seconds": 44.0, "count": 3, "runs": [43.0, 44.5, 44.0], "last": 44.0},
        # A measurement from a former second engine: does not count
        "mflux:final@1.09": {"seconds": 350.0, "count": 2, "runs": [345.6, 352.0], "last": 352.0},
    }))
    with local_client(make_app()) as c:
        status = c.get("/api/status").json()
    assert status["engine"]["estimates"] == {
        "entwurf": {"seconds": 44, "count": 3, "source": "gemessen"},
    }
    assert status["estimates"]["entwurf"] == 44


def test_status_engine_not_ready_keeps_version_and_estimates(make_app, fake_engine):
    fake_engine.binary.unlink()
    with local_client(make_app()) as c:
        engine = c.get("/api/status").json()["engine"]
    assert engine["ready"] is False and engine["detail"].startswith("Bild-Engine nicht bereit")
    assert engine["version"] == "v26.1128.0"
    assert set(engine["estimates"]) == {"entwurf"}


def test_status_event_carries_engine_version_and_estimates(client):
    studio = client.app.state.studio
    with studio.bus.subscribe() as q:
        studio.publish_status()
        event, data = q.get_nowait()
    assert event == "status"
    assert data["engine"]["version"] == "v26.1128.0"
    assert data["engine"]["estimates"]["entwurf"] == {"seconds": 45, "count": 0, "source": "Richtwert"}


def test_settings_api_is_gone(client):
    assert client.get("/api/settings").status_code == 404
    r = client.patch("/api/settings", json={"image_engine": "drawthings"})
    assert r.status_code in (404, 405)


def test_running_job_and_image_report_engine(client, fake_engine):
    fake_engine.configure(hold_at=2)
    job = client.post("/api/jobs", json={"prompt": "ein Fuchs", "preset": "entwurf"}).json()
    assert job["engine"] == "drawthings" and job["engine_label"] == "Draw Things Engine"
    wait_for(lambda: fake_engine.holding)
    run = client.get("/api/status").json()["queue"]["running"]
    assert run["engine"] == "drawthings" and run["engine_label"] == "Draw Things Engine"
    fake_engine.release()
    wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig", timeout=10)
    image_id = client.get(f"/api/jobs/{job['id']}").json()["image_id"]
    image = client.get(f"/api/images/{image_id}").json()
    assert image["engine"] == "drawthings" and image["engine_label"] == "Draw Things Engine"
    assert image["engine_version"] == "v26.1128.0"


# ---- JobManager ----------------------------------------------------------------

class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make_manager(settings, fake_llm, fake_engine):
    settings.ensure_dirs()
    clock = Clock()
    return JobManager(
        jobs_file=settings.jobs_file,
        engine=fake_engine.make(settings.arbeit_dir, clock=clock),
        llm=LLMService(fake_llm),
        workbench=Workbench(),
        images=ImageStore(settings.bilder_dir, settings.bilder_trash_dir),
        timing=Timing(settings.timing_file),
        bus=EventBus(),
        clock=clock,
        retry_seconds=0.01,
        tick_seconds=0.01,
    )


@pytest.mark.anyio
async def test_gray_noise_keeps_file_access_hint(settings, fake_llm, fake_engine):
    fake_engine.configure(mode="gray")
    mgr = make_manager(settings, fake_llm, fake_engine)
    job = mgr.create(prompt="x", preset="entwurf", width=1216, height=896)
    await mgr.refresh_engine()
    await mgr.process(job)
    assert job["state"] == "fehler" and "graues Rauschen" in job["error"] and "darf sie nicht lesen" in job["error"]
    assert not settings.timing_file.exists()


@pytest.mark.anyio
async def test_image_metadata_records_engine(settings, fake_llm, fake_engine):
    mgr = make_manager(settings, fake_llm, fake_engine)
    job = mgr.create(prompt="x", preset="entwurf", width=1216, height=896)
    await mgr.refresh_engine()
    await mgr.process(job)
    image = mgr.images.get(job["image_id"])
    assert image["engine"] == "drawthings" and image["engine_label"] == "Draw Things Engine"
    assert image["engine_version"] == "v26.1128.0"
    assert image["sampler"] == "DDIM Trailing" and image["seed_mode"] == "Scale Alike"
    assert image["model"] == "qwen_image_2.1_turbo_i8x.ckpt" and image["shift"] == 6.5
    assert job["engine"] == "drawthings"


@pytest.mark.anyio
async def test_waiting_job_from_older_jobs_file_runs_on_drawthings(settings, fake_llm, fake_engine):
    """A job from an older jobs.json with another engine runs on the Draw Things engine."""
    settings.ensure_dirs()
    settings.jobs_file.write_text(json.dumps({"next_sheet": 2, "jobs": [{
        "id": "alt", "sheet": "B-0001", "prompt": "x", "negative_prompt": "", "preset": "entwurf",
        "width": 1216, "height": 896, "seed": 1, "state": "wartet", "phase": "wartet",
        "created_at": "2026-12-15T10:00:00", "expected_seconds": 73.0, "steps": 8, "engine": "mflux",
    }]}))
    mgr = make_manager(settings, fake_llm, fake_engine)
    job = mgr.jobs["alt"]
    # already switched to the Draw Things engine on load (in jobs.json too)
    assert job["engine"] == "drawthings" and job["expected_seconds"] == 45.0
    assert mgr.view(job)["engine_label"] == "Draw Things Engine"
    assert json.loads(settings.jobs_file.read_text())["jobs"][0]["engine"] == "drawthings"
    await mgr.refresh_engine()
    await mgr.process(job)
    assert job["state"] == "fertig" and job["engine"] == "drawthings"
    assert job["expected_seconds"] == 45.0
    assert mgr.view(job)["engine_label"] == "Draw Things Engine"


# ---- Timing ---------------------------------------------------------------------

def test_timing_migrates_old_keys_and_drops_unknown_engines(settings):
    settings.ensure_dirs()
    settings.timing_file.write_text(json.dumps({
        "entwurf@1.09": {"seconds": 50.0, "count": 3, "last": 52.0},
        "mflux:entwurf@1.09": {"seconds": 80.0, "count": 1, "runs": [80.0], "last": 80.0},
        "mflux:final@1.09": {"seconds": 350.0, "count": 2, "runs": [345.6, 352.0], "last": 352.0},
    }))
    t = Timing(settings.timing_file)
    # old key = Draw Things; only the last run is a pure measurement
    assert t.expected("entwurf", 1216, 896) == 52.0
    assert t.estimate("entwurf", 1216, 896, engine="drawthings") == {"seconds": 52, "count": 1, "source": "gemessen"}
    # unknown engines do not count and are dropped on the next write
    assert t.estimate("entwurf-bild", 1216, 896)["source"] == "Richtwert"
    assert set(t.data) == {"drawthings:entwurf@1.09"}
    v = t.record("entwurf-bild", 1216, 896, 250.0)
    assert v == pytest.approx(250.0)
    raw = json.loads(settings.timing_file.read_text())
    assert set(raw) == {"drawthings:entwurf@1.09", "drawthings:entwurf-bild@1.09"}
    assert raw["drawthings:entwurf@1.09"] == {"seconds": 52.0, "count": 1, "runs": [52.0], "last": 52.0}
    assert mode_is(settings.timing_file, 0o600)
    # an unknown engine falls back to the Draw Things engine's reference values
    assert Timing(settings.timing_file).start_value("entwurf", 1216, 896, engine="gibtsnicht") == pytest.approx(45.0)


def test_a_new_language_renews_the_engine_text_at_once(make_app, fake_engine):
    """The state keeps finished sentences: without a new check they stayed in the old language for up to 10 s."""
    fake_engine.binary.unlink()
    with local_client(make_app()) as client:
        texts = {}
        for language in ("de", "en"):
            # the header is still the old language in the moment of the change
            old = {"X-Cloudfree-Lang": "en" if language == "de" else "de"}
            assert client.patch("/api/einstellungen", json={"language": language}, headers=old).status_code == 200
            texts[language] = client.get("/api/status").json()["engine"]["detail"]
        assert "nicht bereit" in texts["de"] or "fehlt" in texts["de"]
        assert "missing" in texts["en"] and "fehlt" not in texts["en"]
