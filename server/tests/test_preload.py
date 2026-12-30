# ruff: noqa: F811 - fixtures from other test files are imported and used as arguments
"""Loading the chat model while the person still types: order with image jobs, mode, gate, release."""

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import pytest

from studio_server import catalog, enterprise, guided, llm as llm_module
from studio_server.assistant import Assistant
from studio_server.backup_api import BackupService
from studio_server.chats import ChatStore
from studio_server.engine import EngineStatus
from studio_server.knowledge import EMBED_MEMORY_BYTES
from studio_server.llm import LLMService
from studio_server.update_check import UpdateManager
from studio_server.workbench import Holder, Workbench

from conftest import FakeLLM, quiet_betrieb, read_sse, wait_for
from test_knowledge import FakeVisionLLM
from test_knowledge_idle import knowledge_home, low_threshold, open_client, run_until, wissen_app  # noqa: F401
from test_llm_idle import drain, until
from test_models import make_manager, server  # noqa: F401

GB = 1024**3


class Qwen(FakeVisionLLM):
    """Loads and unloads only when the gates are open."""

    def __init__(self, log=None):
        super().__init__(log)
        self.load_gate = threading.Event()
        self.unload_gate = threading.Event()
        self.load_gate.set()
        self.unload_gate.set()

    def load(self, vision: bool = False):
        super().load(vision)
        if vision:
            self.load_gate.wait(5)

    def unload(self):
        self.log.append("unloading")
        self.unload_gate.wait(5)
        super().unload()


class Setup:
    """The real service, workbench and assistant around a fake model."""

    def __init__(self, tmp_path, *, idle=0.0, before_load=None, gate=None):
        self.log: list[str] = []
        self.qwen = Qwen(self.log)
        self.bench = Workbench()
        self.llm = LLMService(self.qwen, idle_minutes=idle, workbench=self.bench)
        self.chats = ChatStore(tmp_path / "chats", tmp_path / "trash")
        self.assistant = Assistant(llm=self.llm, workbench=self.bench, chats=self.chats, before_load=before_load,
                                   preload_gate=gate)

    def chat(self, *messages) -> str:
        chat_id = self.chats.create()["id"]
        for m in messages:
            self.chats.append(chat_id, m)
        return chat_id

    async def preload(self, chat_id=None, images=False) -> str:
        return (await self.assistant.start_preload(chat_id, images))["state"]

    async def image_job(self) -> None:
        """As JobManager and the workspace do it: unload only what is loaded, then render."""
        await self.bench.acquire(Holder("bild"))
        if self.llm.state != "unloaded":
            await self.llm.unload("bild")
        self.log.append("render")
        for _ in range(20):
            assert not self.qwen.loaded and self.llm.state == "unloaded"
            await asyncio.sleep(0.005)
        self.log.append("rendered")
        self.bench.release()

    async def end(self) -> None:
        await self.assistant.shutdown()
        self.llm.shutdown()


@pytest.fixture
def setup(tmp_path):
    return lambda **kw: Setup(tmp_path, **kw)


# ---- An image job arrives while the model loads -----------------------------------------------------
@pytest.mark.anyio
async def test_image_job_during_before_load_stops_the_preload(setup):
    entered, go = asyncio.Event(), asyncio.Event()

    async def before_load():
        entered.set()
        await go.wait()

    s = setup(before_load=before_load)
    assert await s.preload() == "started"
    await entered.wait()
    assert s.llm.state == "unloaded"  # the job would see nothing to unload
    job = asyncio.create_task(s.image_job())
    await until(lambda: s.bench.waiting)
    assert s.log == []
    go.set()
    await job
    assert s.log == ["render", "rendered"]
    assert s.bench.state == "frei" and not s.llm.busy
    await s.end()


@pytest.mark.anyio
async def test_image_job_during_a_load_waits_and_unloads(setup):
    s = setup()
    s.qwen.load_gate.clear()
    await s.preload()
    await until(lambda: s.log == ["llm.load"])
    job = asyncio.create_task(s.image_job())
    await until(lambda: s.bench.waiting)
    assert "render" not in s.log
    s.qwen.load_gate.set()
    await job
    assert s.log == ["llm.load", "unloading", "llm.unload", "render", "rendered"]
    await s.end()


@pytest.mark.anyio
async def test_image_job_between_unload_and_load_of_a_mode_change(setup, monkeypatch):
    s = setup()
    chat = s.chat({"role": "user", "content": "x" * 20_000}, {"role": "assistant", "content": "y"})
    await s.llm.ensure_loaded(vision=True)
    s.log.clear()
    s.qwen.unload_gate.clear()
    s.qwen.load_gate.clear()
    assert await s.preload(chat) == "started"
    await until(lambda: s.log == ["unloading"])
    job = asyncio.create_task(s.image_job())
    s.qwen.unload_gate.set()
    await until(lambda: "llm.load" in s.log)  # nothing was in memory for a moment
    assert "render" not in s.log and s.bench.waiting
    s.qwen.load_gate.set()
    await job
    assert s.log == ["unloading", "llm.unload", "llm.load", "unloading", "llm.unload", "render", "rendered"]
    await s.end()


@pytest.mark.anyio
async def test_image_job_during_the_enterprise_check(setup, monkeypatch):
    s = setup()
    checking, go = threading.Event(), threading.Event()

    def verify(_backend):
        checking.set()
        go.wait(5)

    monkeypatch.setattr(enterprise, "managed", lambda: True)
    monkeypatch.setattr(enterprise, "verify_chat", verify)
    await s.preload()
    await until(checking.is_set)
    job = asyncio.create_task(s.image_job())
    await until(lambda: s.bench.waiting)
    assert s.log == []
    go.set()
    await job
    assert s.log == ["llm.load", "unloading", "llm.unload", "render", "rendered"]
    await s.end()


# ---- A question arrives while the model loads -------------------------------------------------------
@pytest.mark.anyio
async def test_question_during_the_load_uses_it(setup):
    s = setup()
    s.qwen.load_gate.clear()
    await s.preload()
    await until(lambda: s.log == ["llm.load"])
    run = s.assistant.start_chat(s.chat(), "Hallo", False)
    await until(lambda: s.bench.waiting)
    s.qwen.load_gate.set()
    events = await drain(run)
    assert events[0] == ("waiting", {"reason": "Das Chatmodell lädt.", "seconds": None, "holder": "text"})
    assert events[-1][0] == "done" and s.log == ["llm.load", "llm.generate"]
    await s.end()


@pytest.mark.anyio
async def test_question_before_the_load_loads_once(setup):
    entered, go = asyncio.Event(), asyncio.Event()

    async def before_load():
        entered.set()
        await go.wait()

    s = setup(before_load=before_load)
    await s.preload()
    await entered.wait()
    run = s.assistant.start_chat(s.chat(), "Hallo", False)
    await until(lambda: s.bench.waiting)
    go.set()
    assert (await drain(run))[-1][0] == "done"
    assert s.log == ["llm.load", "llm.generate"]
    await s.end()


@pytest.mark.anyio
async def test_stop_while_waiting_for_the_load_works_at_once(setup):
    s = setup()
    s.qwen.load_gate.clear()
    await s.preload()
    await until(lambda: s.log == ["llm.load"])
    chat = s.chat()
    run = s.assistant.start_chat(chat, "Hallo", False)
    await until(lambda: s.bench.waiting)
    assert s.assistant.stop_chat(chat) and not s.assistant.is_generating(chat)
    events = await drain(run)
    assert events[-1][0] == "done" and events[-1][1]["stats"]["finish_reason"] == "stopped"
    assert s.llm.state == "loading"
    s.qwen.load_gate.set()
    await s.assistant.preload_ended()
    assert s.llm.state == "ready" and s.log == ["llm.load"] and s.bench.state == "frei"
    await s.end()


# ---- Mode -------------------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_picture_attached_during_a_text_load(setup):
    s = setup()
    s.qwen.load_gate.clear()
    await s.preload()
    await until(lambda: s.log == ["llm.load"])
    assert await s.preload() == "started"  # more typing: still one load
    assert await s.preload(images=True) == "started"
    s.qwen.load_gate.set()
    await s.assistant.preload_ended()
    assert s.log == ["llm.load", "unloading", "llm.unload", "llm.load.vision"]
    assert s.llm.mode == "vision" and s.bench.state == "frei"
    await s.end()


@pytest.mark.anyio
async def test_picture_attached_but_somebody_waits(setup):
    s = setup()
    s.qwen.load_gate.clear()
    await s.preload()
    await until(lambda: s.log == ["llm.load"])
    await s.preload(images=True)
    job = asyncio.create_task(s.image_job())
    await until(lambda: s.bench.waiting)
    s.qwen.load_gate.set()
    await job
    assert "llm.load.vision" not in s.log
    await s.end()


@pytest.mark.anyio
async def test_mode_follows_the_chat(setup):
    s = setup()
    picture = {"role": "user", "content": "Was ist das?", "images": [{"id": "x"}]}
    assert await s.preload(s.chat(picture)) == "started"
    await s.assistant.preload_ended()
    assert s.log == ["llm.load.vision"]
    # a short text chat keeps the image mode, as the answer does
    assert await s.preload(s.chat({"role": "user", "content": "kurz"})) == "ready"
    assert await s.preload() == "ready"
    long = s.chat({"role": "user", "content": "x" * 20_000})
    assert await s.preload(long) == "started"
    await s.assistant.preload_ended()
    assert s.llm.mode == "text"
    s.qwen.vision_available = lambda: False
    assert await s.preload(s.chat(picture), images=True) == "ready"
    await s.end()


# ---- Failure and end --------------------------------------------------------------------------------
@pytest.mark.anyio
async def test_a_failed_load_is_reported_by_the_question(setup, caplog):
    s = setup()
    s.qwen.fail_load = RuntimeError("kaputt")
    assert await s.preload() == "started"
    await s.assistant.preload_ended()
    assert s.llm.state == "unloaded" and s.bench.state == "frei" and not s.llm.busy
    assert "could not be loaded ahead" in caplog.text
    events = await drain(s.assistant.start_chat(s.chat(), "Hallo", False))
    assert events[-1][0] == "error" and "kaputt" in events[-1][1]["detail"]
    await s.end()


@pytest.mark.anyio
async def test_shutdown_during_a_load(setup):
    s = setup()
    s.qwen.load_gate.clear()
    await s.preload()
    await until(lambda: s.log == ["llm.load"])
    started = time.monotonic()
    await s.end()
    assert time.monotonic() - started < 2 and not s.assistant._tasks
    s.qwen.load_gate.set()


@pytest.mark.anyio
@pytest.mark.parametrize("first, then", [(0, 1), (1, 0)])
async def test_two_requests_during_the_measurement_load_once(setup, first, then):
    """The newer request decides, whichever measurement ends first."""
    measuring: list[asyncio.Event] = []

    async def gate(_vision, _text, _knowledge):
        measuring.append(asyncio.Event())
        await measuring[-1].wait()

    s = setup(gate=gate)
    requests = asyncio.gather(s.preload(), s.preload(images=True))
    await until(lambda: len(measuring) == 2)
    measuring[first].set()
    measuring[then].set()
    assert await requests == ["started", "started"]
    await s.assistant.preload_ended()
    assert s.log == ["llm.load.vision"]
    await s.end()


@pytest.mark.anyio
async def test_workbench_taken_during_the_measurement(setup):
    async def gate(_vision, _text, _knowledge):
        assert s.bench.try_acquire(probe)

    given_way = []
    probe = Holder("text", give_way=lambda: given_way.append(1))
    s = setup(gate=gate)
    assert await s.assistant.start_preload(None) == {"state": "skipped", "reason": "busy"}
    assert s.bench.holder is probe and not given_way and s.log == []
    await s.end()


# ---- Unused, it goes quickly ------------------------------------------------------------------------
@pytest.mark.anyio
@pytest.mark.parametrize("idle", [0, 15])
async def test_unused_preload_goes_after_a_short_time(setup, monkeypatch, idle):
    assert llm_module.PRELOAD_SECONDS == 180
    monkeypatch.setattr(llm_module, "PRELOAD_SECONDS", 0.1)
    s = setup(idle=idle)
    await s.preload()
    await s.assistant.preload_ended()
    assert s.llm.status()["unload_at"]
    await until(lambda: s.llm.state == "unloaded")
    assert s.llm.last_unload_reason == "leerlauf" and s.bench.state == "frei"
    await s.end()


@pytest.mark.anyio
async def test_a_question_makes_it_a_normal_model(setup):
    s = setup(idle=15)
    await s.preload()
    await s.assistant.preload_ended()
    assert s.llm._idle_seconds() == 180
    await drain(s.assistant.start_chat(s.chat(), "Hallo", False))
    await until(lambda: not s.llm.busy)
    assert s.llm._idle_seconds() == 15 * 60
    first = s.llm.unload_at
    await asyncio.sleep(0.01)
    assert await s.preload() == "ready"  # a model in use only gets its normal time again
    assert s.llm._idle_seconds() == 15 * 60 and s.llm.unload_at > first
    s.llm.set_idle_minutes(0)
    assert s.llm.unload_at is None
    await s.end()


@pytest.mark.anyio
async def test_a_mode_change_of_a_used_model_keeps_the_normal_time(setup):
    s = setup(idle=15)
    await s.llm.ensure_loaded()
    await s.preload(images=True)
    await s.assistant.preload_ended()
    assert s.llm.mode == "vision" and s.llm._idle_seconds() == 15 * 60
    await s.end()


# ---- Model manager ----------------------------------------------------------------------------------
@pytest.mark.anyio
@pytest.mark.usefixtures("on_mac")
async def test_model_change_waits_for_the_preload(setup, settings, server, monkeypatch):
    s = setup()
    manager = make_manager(settings, server, studio=SimpleNamespace(llm=s.llm, assistant=s.assistant))
    async def as_it_is(**_kw):
        pass

    monkeypatch.setattr(manager, "_use_startup_chat", as_it_is)  # the new model is not chosen by itself
    manager.download("tiny-mlx")
    await until(lambda: manager.entry_view(manager.cat.get("tiny-mlx"))["state"] == "installed")
    s.qwen.load_gate.clear()
    await s.preload()
    await until(lambda: s.log == ["llm.load"])
    other = FakeLLM()
    monkeypatch.setattr(manager, "_chat_backend", lambda _entry: other)
    change = asyncio.create_task(manager.set_active("chat", "tiny-mlx"))
    await asyncio.sleep(0.05)
    assert not change.done()
    s.qwen.load_gate.set()
    assert (await change)["active"]["chat"] == "tiny-mlx"
    assert s.llm.backend is other and s.log[-1] == "llm.unload" and s.llm.state == "unloaded"
    await s.end()


# ---- Gate and route ---------------------------------------------------------------------------------
@pytest.fixture
def app(make_app, settings):
    settings.model_dir.mkdir(parents=True)
    return make_app(start_workers=False)


def skipped(client) -> str | None:
    r = client.post("/api/llm/preload", json={})
    assert r.status_code == 202
    return r.json()["reason"] if r.json()["state"] == "skipped" else None


def memory(studio, available=None, pressure="normal"):
    studio.betrieb.memory_reader = lambda: {"available": available, "pressure": pressure}


def queue(studio, m, *jobs, problems=None):
    m.setattr(studio.jobs, "waiting", lambda: [{"preset": "entwurf", **j} for j in jobs])
    m.setattr(studio.jobs, "engine_status", EngineStatus(ready=not problems, problems=problems or {}))


def broken_reader():
    raise OSError


@pytest.mark.parametrize(("reason", "change"), [
    ("update", lambda s, m: m.setattr(UpdateManager, "locked", property(lambda _: True))),
    ("backup", lambda s, m: m.setattr(BackupService, "running", property(lambda _: True))),
    ("engine_check", lambda s, m: m.setattr(s.betrieb, "engine_check_pid", lambda: 1)),
    ("load_blocked", lambda s, m: m.setattr(s.models, "load_block", lambda: "changed")),
    ("load_blocked", lambda s, m: m.setattr(s.models, "needs_setup", lambda *_: True)),
    ("image_job", lambda s, m: m.setattr(s, "media_job", {"id": "x"})),
    ("image_job", lambda s, m: m.setattr(s.jobs, "running", lambda: {"id": "x"})),
    ("image_job", lambda s, m: queue(s, m, {"spaeter": "nacht"}, {})),
    # one file is missing, but this job does not need it
    ("image_job", lambda s, m: queue(s, m, {"native": True}, problems={"model.ckpt": "missing"})),
    ("busy", lambda s, m: m.setattr(s.workbench, "holder", Holder("text"))),
    ("busy", lambda s, m: m.setattr(s.llm, "_holds", 1)),
    ("busy", lambda s, m: m.setattr(s.llm, "_unloads", 1)),
    ("busy", lambda s, m: m.setattr(s.llm, "_guest", ("other", FakeLLM()))),
    ("battery", lambda s, m: s.betrieb.power.update(source="akku")),
    ("memory", lambda s, m: memory(s, 100 * GB, "erhoeht")),
    ("memory", lambda s, m: memory(s, 100 * GB, "kritisch")),
    ("memory", lambda s, m: memory(s, 5 * GB)),
    ("memory", lambda s, m: memory(s, None)),
    ("memory", lambda s, m: setattr(s.betrieb, "memory_reader", broken_reader)),
    (None, lambda s, m: queue(s, m, {"spaeter": "nacht"})),
    # nothing of this can start now: a queue paused by hand, a missing image engine
    (None, lambda s, m: (queue(s, m, {}), m.setattr(s.jobs, "user_paused", True))),
    (None, lambda s, m: queue(s, m, {}, {"native": True}, problems={"_engine": "missing"})),
    (None, lambda s, m: memory(s, 100 * GB)),
    (None, lambda s, m: None),  # no reader: unknown is allowed
])
def test_gate(app, fake_llm, monkeypatch, reason, change):
    with open_client(app) as c:
        with monkeypatch.context() as m:
            change(app.state.studio, m)
            assert skipped(c) == reason
        if reason is None:
            wait_for(lambda: app.state.studio.llm.state == "ready")
        assert fake_llm.log == ([] if reason else ["llm.load"])


def test_update_that_starts_during_the_measurement(app, fake_llm, monkeypatch):
    studio = app.state.studio
    locked = []
    monkeypatch.setattr(UpdateManager, "locked", property(lambda _: bool(locked)))

    def reader():
        assert not studio._update_busy()  # so the update may start right now
        locked.append(True)
        return {"available": 100 * GB, "pressure": "normal"}

    with open_client(app) as c:
        studio.betrieb.memory_reader = reader
        assert skipped(c) == "update"
    assert locked and fake_llm.log == []


def test_gate_leaves_room_for_the_knowledge_search(app, monkeypatch):
    studio = app.state.studio
    entry = max((e for e in studio.models.cat.entries if "chat" in e.roles and not e.retired), key=lambda e: e.runtime_bytes)
    studio.models.active_chat = entry.id
    beside = entry.runtime_bytes + studio._memory_need(studio.einbettung, EMBED_MEMORY_BYTES)

    def gate(free, knowledge=True):
        memory(studio, free)
        return asyncio.run(studio._preload_gate(False, False, knowledge))

    assert gate(beside - 1) is None  # no folder: nothing will be searched
    monkeypatch.setattr(type(studio.wissen), "available", property(lambda _: True))
    monkeypatch.setattr(studio.wissen.folders, "items", [{"id": "x"}])
    assert gate(beside - 1) == "memory" and gate(beside) is None and gate(beside - 1, knowledge=False) is None


def test_gate_measures_against_the_active_model(app):
    studio = app.state.studio
    chats = [e for e in studio.models.cat.entries if "chat" in e.roles and not e.retired]
    small, large = min(chats, key=lambda e: e.runtime_bytes), max(chats, key=lambda e: e.runtime_bytes)

    def gate(entry, free, vision=False):
        studio.models.active_chat = entry.id
        memory(studio, free)
        return asyncio.run(studio._preload_gate(vision))

    need = catalog.entry_fit(small, studio.models.hw)["needed_bytes"]
    assert need < 14 * GB
    assert gate(small, int(0.7 * need) + 1) is None and gate(small, int(0.7 * need) - 1) == "memory"
    assert gate(large, int(0.7 * need) + 1) == "memory"


def test_gate_counts_the_text_model_that_makes_room_for_the_image_mode(make_app, settings, fake_engine):
    from studio_server.app import create_app
    from studio_server.operations import KeepAwake

    settings.model_dir.mkdir(parents=True)
    qwen = FakeVisionLLM()
    app = create_app(settings, llm_backend=qwen, betrieb=quiet_betrieb(settings.home), keep_awake=KeepAwake(enabled=False),
                     engine=fake_engine.make(settings.arbeit_dir), start_workers=False)
    studio = app.state.studio
    memory(studio, 1 * GB)

    async def main():
        assert await studio._preload_gate(True) == "memory"
        await studio.llm.ensure_loaded()
        assert await studio._preload_gate(False) is None  # there already: nothing to measure
        assert await studio._preload_gate(True) is None
        studio.llm.shutdown()

    asyncio.run(main())


def test_route(app, fake_llm):
    fake_llm.load_gate = threading.Event()
    with open_client(app) as c:
        chat = c.post("/api/chats", json={}).json()["id"]
        assert c.post("/api/llm/preload", json={"chat_id": "nope"}).status_code == 404
        r = c.post("/api/llm/preload", json={"chat_id": chat, "images": False})
        assert (r.status_code, r.json()) == (202, {"state": "started", "reason": None})
        wait_for(lambda: c.get("/api/status").json()["llm"]["state"] == "loading")
        fake_llm.load_gate.set()
        wait_for(lambda: c.get("/api/status").json()["llm"]["state"] == "ready")
        assert c.post("/api/llm/preload", json={}).json() == {"state": "ready", "reason": None}
        assert c.post("/v1/llm/preload", json={}).status_code == 404
    assert fake_llm.log.count("llm.load") == 1


def test_real_image_job_waits_for_the_load(make_app, settings, fake_llm, log):
    settings.model_dir.mkdir(parents=True)
    fake_llm.load_gate = threading.Event()
    with open_client(make_app()) as c:
        assert c.post("/api/llm/preload", json={}).json()["state"] == "started"
        wait_for(lambda: log == ["llm.load"])
        job = c.post("/api/jobs", json={"prompt": "x", "preset": "entwurf", "width": 1216, "height": 896})
        assert job.status_code < 300, job.text
        time.sleep(0.2)
        assert log == ["llm.load"]
        fake_llm.load_gate.set()
        wait_for(lambda: "engine.run" in log, timeout=15)
    assert log[:3] == ["llm.load", "llm.unload", "engine.run"]


def test_workspace_job_waits_for_the_load(app, fake_llm):
    fake_llm.load_gate = threading.Event()
    with open_client(app) as c, ThreadPoolExecutor() as pool:
        assert c.post("/api/llm/preload", json={}).json()["state"] == "started"
        wait_for(lambda: fake_llm.log == ["llm.load"])
        job = pool.submit(c.post, guided.ENDPOINT, content=b"x")
        time.sleep(0.2)
        assert not job.done()
        fake_llm.load_gate.set()
        assert job.result(5).status_code == 422  # past the workbench: the body is no job
        assert app.state.studio.workbench.state == "frei"


@pytest.mark.anyio
async def test_update_waits_for_the_load(setup, tmp_path, monkeypatch):
    s = setup()
    updates = UpdateManager(logs_dir=tmp_path / "logs", busy=lambda: s.llm.busy or s.bench.holder is not None)
    updates.before_busy = s.assistant.preload_ended
    updates.check = {"state": "ok", "tag": "v9.0.0", "newer": True}

    async def install(refresh=False):
        return {"can_apply": True, "head": "x"}

    async def apply(_tag):
        s.log.append("update")

    monkeypatch.setattr(updates, "install", install)
    monkeypatch.setattr(updates, "_apply", apply)
    s.qwen.load_gate.clear()
    await s.preload()
    await until(lambda: s.log == ["llm.load"])
    start = asyncio.create_task(updates.start_apply("v9.0.0"))
    await asyncio.sleep(0.05)
    assert not start.done() and not updates.running
    s.qwen.load_gate.set()
    await start
    await until(lambda: s.log == ["llm.load", "update"])
    await s.end()


# ---- Knowledge search -------------------------------------------------------------------------------
@pytest.mark.parametrize("room", [True, False])
def test_first_question_still_gets_its_passages(wissen_app, settings, knowledge_home, fake_llm, room):
    """Without room for the search model beside it, the unused chat model makes room once more."""
    settings.model_dir.mkdir(parents=True)
    app = wissen_app(start_workers=False)
    studio = app.state.studio
    studio.wissen.add_folder(str(knowledge_home / "Dokumente"))
    with open_client(app) as c:
        run_until(studio, "fertig")
        assert c.post("/api/llm/preload", json={}).json()["state"] == "started"
        wait_for(lambda: studio.llm.state == "ready")
        studio.einbettung.backend.unload()
        studio.betrieb.memory_reader = lambda: {
            "available": 30 * GB if room or not fake_llm.loaded else 1 * GB, "pressure": "normal"}
        chat = c.post("/api/chats", json={}).json()["id"]
        with c.stream("POST", f"/api/chats/{chat}/messages", json={"content": "Wie hoch ist die Kaltmiete?", "wissen": True}) as r:
            events = read_sse(r)
    assert events[-1][0] == "done"
    found = next(data for name, data in events if name == "wissen")
    assert found["wissen"][0]["name"] == "mietvertrag.md" and found["hinweis"] is None
    assert fake_llm.log == (["llm.load", "llm.generate"] if room else ["llm.load", "llm.unload", "llm.load", "llm.generate"])


@pytest.mark.anyio
async def test_a_question_during_a_model_change_waits_for_the_new_model(setup):
    s = setup()
    await s.llm.ensure_loaded()
    s.qwen.unload_gate.clear()
    new = Qwen(s.log)
    change = asyncio.create_task(s.llm.set_backend(new))
    await until(lambda: "unloading" in s.log)
    question = asyncio.create_task(drain(s.assistant.start_chat(s.chat(), "Q", False)))
    await until(lambda: s.bench.waiting)
    s.qwen.unload_gate.set()
    await change
    assert (await question)[-1][0] == "done" and new.loaded
    await s.end()
