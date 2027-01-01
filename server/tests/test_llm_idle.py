"""Unloading the text model: after idle time, by button, for image jobs (memory rule)."""

import asyncio
import threading
import time
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from studio_server.assistant import Assistant
from studio_server.chats import ChatStore
from studio_server.config import load_settings
from studio_server.llm import BUSY_DETAIL, LLMBusy, LLMService
from studio_server.workbench import Holder, Workbench

from conftest import FakeLLM, read_sse, wait_for

# 0.002 min = 0.12 s: short enough for tests, long enough to check in between
IDLE = 0.002


class GatedLLM(FakeLLM):
    """FakeLLM whose unloading blocks at a barrier until `unload_gate` is set."""

    def __init__(self, log=None) -> None:
        super().__init__(log)
        self.unload_gate = threading.Event()
        self.unloading = threading.Event()

    def unload(self) -> None:
        self.unloading.set()
        self.unload_gate.wait(5)
        super().unload()


def make_service(fake=None, idle=IDLE, workbench=None):
    fake = fake or FakeLLM()
    wb = workbench or Workbench()
    snapshots: list[dict] = []
    svc = LLMService(fake, on_change=lambda: snapshots.append(svc.status()), idle_minutes=idle, workbench=wb)
    return svc, fake, wb, snapshots


def parse_iso(value: str) -> datetime:
    assert value.endswith("Z")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


async def until(predicate, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Zeitüberschreitung beim Warten")


async def drain(run) -> list[tuple[str, dict]]:
    events = []
    while True:
        item = await asyncio.wait_for(run.queue.get(), 5)
        if item is None:
            return events
        events.append(item)


# ---- Configuration ---------------------------------------------------------
def test_idle_minutes_from_environment(monkeypatch, tmp_path):
    monkeypatch.delenv("STUDIO_LLM_IDLE_MINUTES", raising=False)
    assert load_settings(home=tmp_path).llm_idle_minutes == 15
    for raw, expected in (("0", 0), ("5", 5), ("2,5", 2.5), ("-3", 0), ("abc", 15), ("", 15), ("nan", 15), ("1e10", 10080)):
        monkeypatch.setenv("STUDIO_LLM_IDLE_MINUTES", raw)
        assert load_settings(home=tmp_path).llm_idle_minutes == expected, raw


# ---- Service level ----------------------------------------------------------
@pytest.mark.anyio
async def test_auto_unload_after_idle():
    svc, fake, wb, snapshots = make_service()
    assert svc.status() == {"state": "unloaded", "idle_unload_minutes": IDLE, "unload_at": None, "last_unload_reason": None}
    before = datetime.now(timezone.utc)
    await svc.ensure_loaded()
    status = svc.status()
    assert status["state"] == "ready"
    planned = parse_iso(status["unload_at"])
    assert 0 < (planned - before).total_seconds() < 1
    await until(lambda: svc.state == "unloaded")
    assert fake.log == ["llm.load", "llm.unload"]
    assert svc.status() == {"state": "unloaded", "idle_unload_minutes": IDLE, "unload_at": None, "last_unload_reason": "leerlauf"}
    assert wb.state == "frei"
    # events: scheduled (unload_at set) ... unloaded with a reason
    assert any(s["state"] == "ready" and s["unload_at"] for s in snapshots)
    assert snapshots[-1]["state"] == "unloaded" and snapshots[-1]["last_unload_reason"] == "leerlauf"
    svc.shutdown()


@pytest.mark.anyio
async def test_use_cancels_and_restarts_the_clock():
    svc, fake, wb, _ = make_service(idle=0.005)  # 0,3 s
    await svc.ensure_loaded()
    first = parse_iso(svc.status()["unload_at"])
    await asyncio.sleep(0.15)
    with svc.in_use():
        assert svc.status()["unload_at"] is None
        await asyncio.sleep(0.3)  # past the original deadline
        assert svc.state == "ready"
    second = parse_iso(svc.status()["unload_at"])
    assert second > first
    await asyncio.sleep(0.1)
    assert svc.state == "ready"  # the clock restarted
    await until(lambda: svc.state == "unloaded")
    assert svc.last_unload_reason == "leerlauf"
    svc.shutdown()


@pytest.mark.anyio
async def test_no_unload_while_generating():
    svc, fake, wb, _ = make_service()
    fake.script = ["a", "b", "c", "d"]
    fake.token_delay = 0.1  # 0.4 s answer with a 0.12 s idle deadline
    await svc.ensure_loaded()
    tokens = []
    async for kind, data in svc.generate([{"role": "user", "content": "x"}], False, threading.Event()):
        if kind == "token":
            tokens.append(data)
            assert svc.state == "generating" and svc.status()["unload_at"] is None
    assert "".join(tokens) == "abcd"
    assert svc.state == "ready" and "llm.unload" not in fake.log
    assert svc.status()["unload_at"] is not None
    await until(lambda: svc.state == "unloaded")
    svc.shutdown()


@pytest.mark.anyio
async def test_no_unload_while_assistant_holds_the_model(tmp_path):
    svc, fake, wb, _ = make_service()
    fake.script = ["a", "b", "c", "d"]
    fake.token_delay = 0.1
    assistant = Assistant(llm=svc, workbench=wb, chats=ChatStore(tmp_path / "c", tmp_path / "t"))
    run = assistant.start_prompt_helper("Ein Fuchs")
    events = await drain(run)
    assert events[0][0] == "loading" and events[-1][0] == "done"
    assert fake.log == ["llm.load", "llm.generate"]
    assert svc.state == "ready" and wb.state == "frei"
    await until(lambda: svc.state == "unloaded")
    assert fake.log == ["llm.load", "llm.generate", "llm.unload"]
    svc.shutdown()


@pytest.mark.anyio
async def test_race_use_begins_in_the_same_tick_as_the_timer():
    svc, fake, wb, _ = make_service(idle=10)
    await svc.ensure_loaded()
    with svc.in_use():
        svc._fire()  # the clock callback was already on its way
        assert svc.state == "ready" and wb.state == "frei"
        assert svc.status()["unload_at"] is None
        await asyncio.sleep(0.05)
        assert "llm.unload" not in fake.log
    assert svc.status()["unload_at"] is not None  # rescheduled afterwards
    svc.shutdown()


@pytest.mark.anyio
async def test_race_chat_starts_right_after_timer_fired(tmp_path):
    svc, fake, wb, _ = make_service(idle=10)
    assistant = Assistant(llm=svc, workbench=wb, chats=ChatStore(tmp_path / "c", tmp_path / "t"))
    await svc.ensure_loaded()
    svc._fire()  # the clock runs out: workbench taken at once
    assert wb.state == "text" and wb.holder.label == "Das Chatmodell wird entladen."
    run = assistant.start_prompt_helper("Ein Fuchs")  # at the same moment
    events = await drain(run)
    kinds = [e for e, _ in events]
    assert kinds[0] == "waiting" and "loading" in kinds and kinds[-1] == "done"
    # unloaded, then loaded again for the new request; never at the same time
    assert fake.log == ["llm.load", "llm.unload", "llm.load", "llm.generate"]
    assert svc.state == "ready" and svc.last_unload_reason == "leerlauf" and wb.state == "frei"
    svc.shutdown()


@pytest.mark.anyio
async def test_timer_skips_when_workbench_is_busy():
    svc, fake, wb, _ = make_service(idle=10)
    await svc.ensure_loaded()
    image = Holder(kind="bild", label="Bildauftrag")
    assert wb.try_acquire(image)
    svc._fire()
    assert svc.state == "ready" and "llm.unload" not in fake.log
    assert svc.status()["unload_at"] is not None  # rescheduled
    wb.release()
    svc.shutdown()


@pytest.mark.anyio
async def test_manual_unload_states():
    fake = FakeLLM()
    fake.load_gate = threading.Event()
    svc, fake, wb, snapshots = make_service(fake=fake)
    assert await svc.unload_now() is False  # already unloaded: do nothing
    loader = asyncio.ensure_future(svc.ensure_loaded())
    await until(lambda: svc.state == "loading")
    with pytest.raises(LLMBusy) as err:
        await svc.unload_now()
    assert err.value.detail == BUSY_DETAIL
    fake.load_gate.set()
    await loader
    with svc.in_use():
        with pytest.raises(LLMBusy):
            await svc.unload_now()
    assert await svc.unload_now() is True
    assert svc.state == "unloaded" and svc.last_unload_reason == "manuell"
    assert svc.status()["unload_at"] is None and wb.state == "frei"
    assert snapshots[-1]["last_unload_reason"] == "manuell"
    svc.shutdown()


@pytest.mark.anyio
async def test_manual_unload_while_image_job_unloads_is_not_doubled():
    fake = GatedLLM()
    svc, fake, wb, _ = make_service(fake=fake, idle=0)
    await svc.ensure_loaded()
    assert wb.try_acquire(Holder(kind="bild", label="Bildauftrag"))
    job_unload = asyncio.ensure_future(svc.unload(reason="bild"))
    await until(fake.unloading.is_set)
    manual = asyncio.ensure_future(svc.unload_now())
    await asyncio.sleep(0.05)
    fake.unload_gate.set()
    assert await asyncio.wait_for(job_unload, 3) is True
    assert await asyncio.wait_for(manual, 3) is False
    assert fake.log.count("llm.unload") == 1
    assert svc.last_unload_reason == "bild"
    assert wb.state == "bild"  # the image job's lock stays untouched
    wb.release()
    svc.shutdown()


@pytest.mark.anyio
async def test_feature_off_keeps_model_loaded():
    svc, fake, wb, _ = make_service(idle=0)
    await svc.ensure_loaded()
    assert svc.status() == {"state": "ready", "idle_unload_minutes": 0, "unload_at": None, "last_unload_reason": None}
    await asyncio.sleep(0.2)
    assert svc.state == "ready" and svc._timer is None
    assert await svc.unload_now() is True  # the button still works
    svc.shutdown()


@pytest.mark.anyio
async def test_huge_idle_minutes_are_clamped():
    """Huge values (meant as "never") must not break the time arithmetic."""
    svc, fake, wb, _ = make_service(idle=1e10)
    assert svc.idle_minutes == 7 * 24 * 60
    assert await svc.ensure_loaded() is True
    assert svc.state == "ready" and svc.status()["unload_at"] is not None
    with svc.in_use():
        pass
    svc.shutdown()


@pytest.mark.anyio
async def test_shutdown_does_not_rearm_the_clock():
    svc, fake, wb, _ = make_service()
    await svc.ensure_loaded()
    with svc.in_use():
        svc.shutdown()
    assert svc._timer is None and svc.unload_at is None
    await asyncio.sleep(0.25)
    assert svc.state == "ready" and fake.log == ["llm.load"]


def test_mlx_unload_cleanup_errors_do_not_keep_weights_marked_loaded(monkeypatch, tmp_path):
    import sys
    import types

    from studio_server import llm as llm_mod

    mx = types.ModuleType("mlx.core")
    mx.clear_cache = lambda: (_ for _ in ()).throw(RuntimeError("Metal"))
    pkg = types.ModuleType("mlx")
    pkg.core = mx
    monkeypatch.setitem(sys.modules, "mlx", pkg)
    monkeypatch.setitem(sys.modules, "mlx.core", mx)
    backend = llm_mod.MlxBackend(tmp_path)
    backend.model = object()
    backend.unload()  # does not raise although the cleanup fails
    assert backend.model is None


# ---- API level -------------------------------------------------------------
def llm_status(client):
    return client.get("/api/status").json()["llm"]


def chat(client, text="Hallo"):
    c = client.post("/api/chats").json()
    with client.stream("POST", f"/api/chats/{c['id']}/messages", json={"content": text}) as r:
        return read_sse(r)


def record_status_events(app) -> list[dict]:
    studio = app.state.studio
    seen: list[dict] = []
    original = studio.bus.publish

    def publish(event, data):
        if event == "status":
            seen.append(data["llm"])
        original(event, data)

    studio.bus.publish = publish
    studio.bus._subscribers.add(asyncio.Queue())  # so that publish_status sends at all
    return seen


def test_api_auto_unload_and_reload_on_next_message(make_app, fake_llm):
    from fastapi.testclient import TestClient

    app = make_app(llm_idle_minutes=0.01)  # 0,6 s
    seen = record_status_events(app)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 1)) as client:
        chat(client)
        first = llm_status(client)
        assert first["state"] == "ready" and first["idle_unload_minutes"] == 0.01
        assert first["unload_at"] is not None and first["last_unload_reason"] is None
        time.sleep(0.1)
        chat(client, "Noch eine")  # use restarts the clock
        second = llm_status(client)
        assert parse_iso(second["unload_at"]) > parse_iso(first["unload_at"])
        wait_for(lambda: llm_status(client)["state"] == "unloaded")
        after = llm_status(client)
        assert after["unload_at"] is None and after["last_unload_reason"] == "leerlauf"
        assert client.get("/api/status").json()["workbench"] == "frei"
        events = chat(client, "Wieder da?")
        assert events[0][0] == "loading" and events[-1][0] == "done"
        assert fake_llm.log == ["llm.load", "llm.generate", "llm.generate", "llm.unload", "llm.load", "llm.generate"]
    assert any(s["state"] == "ready" and s["unload_at"] for s in seen)
    assert any(s["state"] == "unloaded" and s["last_unload_reason"] == "leerlauf" for s in seen)


def test_api_manual_unload(client, fake_llm):
    r = client.post("/api/llm/unload")
    assert r.status_code == 200
    assert r.json() == {
        "model": "Qwen3.6 35B-A3B",
        "guest": None,
        "state": "unloaded",
        "idle_unload_minutes": 15,
        "unload_at": None,
        "last_unload_reason": None,
        "vision": False,
        "tools": True,
        "mode": None,
        "backend": "custom",
        "cpu_reason": None,
    }
    chat(client)
    assert llm_status(client)["unload_at"] is not None
    r = client.post("/api/llm/unload", headers={"Origin": "http://localhost:8790"})
    assert r.status_code == 200
    body = r.json()
    assert body["state"] == "unloaded" and body["last_unload_reason"] == "manuell" and body["unload_at"] is None
    assert body == llm_status(client)
    assert fake_llm.log == ["llm.load", "llm.generate", "llm.unload"]
    # again: nothing to do, same shape
    r = client.post("/api/llm/unload")
    assert r.status_code == 200 and r.json() == body
    assert fake_llm.log.count("llm.unload") == 1


def test_api_manual_unload_while_generating_is_409(client, fake_llm):
    fake_llm.script = [f"t{i} " for i in range(8)]
    fake_llm.token_delay = 0.1
    c = client.post("/api/chats").json()
    result = {}

    def run():
        with client.stream("POST", f"/api/chats/{c['id']}/messages", json={"content": "Lang"}) as r:
            result["events"] = read_sse(r)

    t = threading.Thread(target=run)
    t.start()
    wait_for(lambda: llm_status(client)["state"] == "generating")
    r = client.post("/api/llm/unload")
    assert r.status_code == 409
    assert r.json() == {"detail": "Das Chatmodell ist gerade beschäftigt. Entladen geht, sobald die Antwort fertig ist."}
    t.join(10)
    assert result["events"][-1][0] == "done"
    assert llm_status(client)["state"] == "ready"
    assert "llm.unload" not in fake_llm.log


def test_api_image_job_unload_reason_bild(client, fake_llm, log):
    chat(client)
    job = client.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896}).json()
    wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
    status = llm_status(client)
    assert status["state"] == "unloaded" and status["last_unload_reason"] == "bild" and status["unload_at"] is None
    assert log == ["llm.load", "llm.generate", "llm.unload", "engine.run"]
    assert client.post("/api/llm/unload").json()["last_unload_reason"] == "bild"  # no-op


def test_api_image_job_waits_for_running_idle_unload(make_app, settings, fake_engine, log):
    from fastapi.testclient import TestClient

    from conftest import quiet_betrieb
    from studio_server.app import create_app
    from studio_server.operations import KeepAwake

    gated = GatedLLM(log)
    app = create_app(
        settings,
        llm_backend=gated,
        engine=fake_engine.make(settings.arbeit_dir),
        retry_seconds=0.05,
        tick_seconds=0.05,
        llm_idle_minutes=0.003,
        betrieb=quiet_betrieb(settings.home),
        keep_awake=KeepAwake(enabled=False),
    )
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 1)) as client:
        chat(client)
        wait_for(gated.unloading.is_set)  # idle unloading runs and holds the workbench
        assert client.get("/api/status").json()["workbench"] == "text"
        job = client.post("/api/jobs", json={"prompt": "a fox", "preset": "entwurf", "width": 1216, "height": 896}).json()
        time.sleep(0.2)
        assert client.get(f"/api/jobs/{job['id']}").json()["state"] == "wartet"
        assert "engine.run" not in log
        gated.unload_gate.set()
        wait_for(lambda: client.get(f"/api/jobs/{job['id']}").json()["state"] == "fertig")
        # unloaded exactly once, before the engine; no deadlock
        assert log == ["llm.load", "llm.generate", "llm.unload", "engine.run"]
        status = client.get("/api/status").json()
        assert status["workbench"] == "frei"
        assert status["llm"]["last_unload_reason"] == "leerlauf"


def test_api_feature_off(make_app):
    from fastapi.testclient import TestClient

    app = make_app(llm_idle_minutes=0)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 1)) as client:
        chat(client)
        status = llm_status(client)
        assert status["idle_unload_minutes"] == 0 and status["unload_at"] is None
        time.sleep(0.2)
        assert llm_status(client)["state"] == "ready"


def test_api_unload_needs_same_origin(client):
    assert client.post("/api/llm/unload", headers={"Origin": "http://evil.example"}).status_code == 403
    assert client.post("/api/llm/unload", headers={"Sec-Fetch-Site": "cross-site"}).status_code == 403
    assert client.post("/api/llm/unload", headers={"Origin": "http://localhost:8790"}).status_code == 200

@pytest.mark.anyio
async def test_a_running_pause_gets_shorter_when_memory_runs_low_or_the_power_goes():
    svc, _, _, snapshots = make_service(idle=30)
    svc.resources = SimpleNamespace(on_battery=False, memory={"pressure": "normal"})
    await svc.ensure_loaded()

    def left():
        return (parse_iso(svc.status()["unload_at"])-datetime.now(timezone.utc)).total_seconds()
    assert left() > 1700
    svc.resources.on_battery = True
    svc.resources_changed()
    assert 170 < left() < 181 and snapshots[-1]["unload_at"] == svc.status()["unload_at"]
    svc.resources.memory["pressure"] = "kritisch"
    svc.resources_changed()
    assert 20 < left() < 31
    # Never longer again: the rest of the pause stays short
    svc.resources = SimpleNamespace(on_battery=False, memory={"pressure": "normal"})
    svc.resources_changed()
    assert left() < 31
    # Measured from the last use: a pause that already took that long ends now
    svc._idle_since -= 60
    svc.resources.memory["pressure"] = "kritisch"
    svc.resources_changed()
    await until(lambda: svc.state == "unloaded")
    svc.resources_changed()  # nothing runs any more
    svc.shutdown()
