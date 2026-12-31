"""Queue, memory rule, progress, cancelling and calling the image engine."""

import asyncio
import dataclasses
import json
import os
from pathlib import Path

import pytest

from studio_server import jobs as jobs_module
from studio_server.engine import TURBO_MODEL
from studio_server.events import EventBus
from studio_server.images import ImageStore
from studio_server.jobs import JobError, JobManager
from studio_server.llm import LLMService
from studio_server.timing import Timing
from studio_server.workbench import Holder, Workbench

from conftest import FakeEngine, POSIX, posix_only, process_gone

pytestmark = pytest.mark.anyio


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def make_manager(settings, llm_backend, fake_engine: FakeEngine, clock=None, **kw):
    settings.ensure_dirs()
    bus = EventBus()
    wb = Workbench()
    llm = LLMService(llm_backend)
    clock = clock or Clock()
    mgr = JobManager(
        jobs_file=settings.jobs_file,
        broken_dir=settings.broken_dir,
        engine=fake_engine.make(settings.arbeit_dir, clock=clock),
        llm=llm,
        workbench=wb,
        images=ImageStore(settings.bilder_dir, settings.bilder_trash_dir),
        timing=Timing(settings.timing_file),
        bus=bus,
        clock=clock,
        retry_seconds=0.01,
        tick_seconds=0.01,
        **kw,
    )
    return mgr, bus, wb, llm


def new_job(mgr, **kw):
    args = dict(prompt="a red fox in snow", preset="entwurf", width=1216, height=896)
    args.update(kw)
    return mgr.create(**args)


async def wait_until(predicate, timeout=10.0):
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while loop.time() < deadline:
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("Zeitüberschreitung beim Warten")


def drain_job_events(q):
    out = []
    while not q.empty():
        ev, data = q.get_nowait()
        if ev == "job":
            out.append(data)
    return out


async def test_sheet_numbers_are_sequential_and_never_reused(settings, fake_llm, fake_engine):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    a = new_job(mgr)
    b = new_job(mgr)
    assert (a["sheet"], b["sheet"]) == ("B-0001", "B-0002")
    mgr.cancel(b["id"])
    assert 0 <= a["seed"] <= 2**32 - 1
    # Restart: the counter comes from jobs.json
    mgr2, *_ = make_manager(settings, fake_llm, fake_engine)
    assert new_job(mgr2)["sheet"] == "B-0003"


async def test_image_job_unloads_text_model_first(settings, fake_llm, fake_engine, log):
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    await llm.ensure_loaded()
    job = new_job(mgr, seed=42)
    with bus.subscribe() as q:
        await mgr.process(job)
        events = drain_job_events(q)
    states = [e["state"] for e in events]
    assert log == ["llm.load", "llm.unload", "engine.run"]
    assert llm.state == "unloaded"
    assert states[:2] == ["laedt_modell", "druckt"]
    assert events[0]["phase"] == "laedt_modell"
    assert states[-1] == "fertig"
    assert events[-1]["phase"] is None and events[-1]["progress"] == 1.0 and events[-1]["step"] == 8
    image = mgr.images.get(job["image_id"])
    assert image["seed"] == 42 and image["model"] == "qwen_image_2.1_turbo_i8x.ckpt"
    assert image["model_name"] == "Qwen Image 2.1 Turbo"
    assert image["sampler"] == "DDIM Trailing" and image["seed_mode"] == "Scale Alike"
    assert wb.state == "frei"
    # the image is RGB without alpha, the work folder is empty
    from PIL import Image

    with Image.open(settings.bilder_dir / image["file"]) as im:
        assert im.mode == "RGB" and im.size == (1216, 896)
    assert list(settings.arbeit_dir.iterdir()) == []


async def test_engine_argv_is_offline_and_exact(settings, fake_llm, fake_engine):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr, width=896, height=1216, seed=7, prompt="-starts with dash \"quoted\"")
    await mgr.process(job)
    assert job["state"] == "fertig", job["error"]
    call = fake_engine.calls[0]
    argv = call["argv"]
    assert argv[:4] == ["generate", "--local", "--offline", "--no-download-missing"]
    assert argv[argv.index("--models-dir") + 1] == str(fake_engine.models_dir)
    assert argv[argv.index("--model") + 1] == TURBO_MODEL
    assert (argv[argv.index("--width") + 1], argv[argv.index("--height") + 1]) == ("896", "1216")
    assert argv[argv.index("--seed") + 1] == "7"
    assert argv[argv.index("--negative-prompt") + 1] == ""
    assert "--prompt" not in argv and "--cloud-compute" not in argv and "--remote" not in argv
    # the prompt only through a private file
    assert call["prompt"] == job["prompt"] and (call["prompt_mode"] == "0o600" or not POSIX)
    assert not any(job["prompt"] in a for a in argv)
    # own process group, no foreign credentials in the environment
    assert call["own_session"] is True or not POSIX  # Windows: CREATE_NEW_PROCESS_GROUP, no sessions
    assert not any(k.startswith("DRAWTHINGS") for k in call["env"])
    cfg = json.loads(argv[argv.index("--config-json") + 1])
    assert cfg["steps"] == 8 and cfg["guidanceScale"] == 1 and cfg["sampler"] == 16
    assert cfg["shift"] == 6.5 and cfg["resolutionDependentShift"] is False and cfg["seedMode"] == 2
    assert cfg["hiresFix"] is False and cfg["upscaler"] == "" and cfg["tiledDiffusion"] is False
    out = argv[argv.index("-o") + 1]
    assert out.startswith(str(settings.arbeit_dir))


async def test_entwurf_config_and_negative_prompt_is_never_passed(settings, fake_llm, fake_engine):
    """Lab a: at CFG 1.0 the negative prompt has no effect. It is never passed, always empty."""
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr, negative_prompt="-blurry, text")
    assert job["negative_prompt"] == ""
    await mgr.process(job)
    call = fake_engine.calls[0]
    argv = call["argv"]
    assert argv[argv.index("--negative-prompt") + 1] == ""
    assert "--negative-prompt-file" not in argv
    assert call["negative_prompt"] == ""
    cfg = json.loads(argv[argv.index("--config-json") + 1])
    assert (cfg["steps"], cfg["shift"], cfg["resolutionDependentShift"], cfg["sampler"]) == (8, 6.5, False, 16)
    assert argv[argv.index("--model") + 1] == "qwen_image_2.1_turbo_i8x.ckpt"


async def test_no_unload_step_when_model_not_loaded(settings, fake_llm, fake_engine, log):
    mgr, bus, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    with bus.subscribe() as q:
        await mgr.process(job)
        states = [d["state"] for d in drain_job_events(q)]
    assert "laedt_modell" not in states
    assert log == ["engine.run"]


async def test_worker_runs_jobs_one_after_another(settings, fake_llm, fake_engine):
    fake_engine.configure(hold_at=1)
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    a, b = new_job(mgr), new_job(mgr, tuning={"steps": 40})
    worker = asyncio.create_task(mgr.run_worker())
    try:
        await wait_until(lambda: fake_engine.holding)
        assert a["state"] == "druckt" and b["state"] == "wartet"
        assert mgr.queue_status()["waiting"] == 1
        assert wb.state == "bild"
        fake_engine.configure(hold_at=None)
        fake_engine.release()
        await wait_until(lambda: b["state"] == "fertig")
        assert a["state"] == "fertig"
        steps = [json.loads(c["argv"][c["argv"].index("--config-json") + 1])["steps"] for c in fake_engine.calls]
        assert steps == [8, 40]
    finally:
        worker.cancel()


async def test_cancel_waiting_job_is_skipped(settings, fake_llm, fake_engine):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    a = new_job(mgr)
    mgr.cancel(a["id"])
    assert a["state"] == "abgebrochen" and a["finished_at"]
    worker = asyncio.create_task(mgr.run_worker())
    await asyncio.sleep(0.05)
    worker.cancel()
    assert fake_engine.calls == []
    with pytest.raises(JobError) as err:
        mgr.cancel(a["id"])
    assert err.value.status == 409


async def test_a_cancelled_job_goes_back_to_its_place(settings, fake_llm, fake_engine):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    first, second, third = (new_job(mgr, prompt=p) for p in ("one", "two", "three"))
    mgr.set_paused(True)
    assert second["hold"] == "Du hast die Warteschlange angehalten."
    # all that still wait, whatever else the page still showed
    assert mgr.cancel_waiting([second["id"], third["id"], "gone", second["id"]]) == [second["id"], third["id"]]
    assert [j["id"] for j in mgr.waiting()] == [first["id"]]
    back = await mgr.restore_cancelled([third["id"], second["id"]])
    assert {j["id"] for j in back} == {second["id"], third["id"]}
    assert [j["id"] for j in mgr.waiting()] == [first["id"], second["id"], third["id"]]
    assert second["finished_at"] is None and second["hold_kind"] == "nutzer"
    with pytest.raises(JobError) as err:
        await mgr.restore_cancelled([second["id"]])
    assert err.value.status == 409
    mgr.set_paused(False)
    worker = asyncio.create_task(mgr.run_worker())
    try:
        await wait_until(lambda: third["state"] == "fertig")
    finally:
        worker.cancel()
    assert [c["prompt"] for c in fake_engine.calls] == ["one", "two", "three"]


async def test_undo_waits_for_the_check_the_cancel_stopped(settings, fake_llm, fake_engine):
    """A waiting job can already be in its check: that run ends first, or it would cancel the job again."""
    mgr, bus, wb, _ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    async with wb.hold(Holder(kind="text", label="Chat")):
        run = asyncio.create_task(mgr.process(job))
        await wait_until(lambda: job["id"] in mgr._runs)
        mgr.cancel(job["id"])
        undo = asyncio.create_task(mgr.restore_cancelled([job["id"]]))
        await asyncio.sleep(0.02)
        assert job["state"] == "abgebrochen"
    assert await run is False
    await undo
    assert job["state"] == "wartet" and mgr.waiting() == [job]


async def test_a_finished_picture_corrects_the_time_of_the_waiting_ones(settings, fake_llm, fake_engine):
    clock = Clock()
    mgr, bus, *_ = make_manager(settings, fake_llm, fake_engine, clock=clock)
    first, second = new_job(mgr), new_job(mgr)
    guide = second["expected_seconds"]
    generate = mgr.engine.generate

    async def slow(**kw):
        result = await generate(**kw)
        return dataclasses.replace(result, seconds=200.0)

    mgr.engine.generate = slow
    with bus.subscribe() as q:
        await mgr.process(first)
        assert first["state"] == "fertig" and guide != 200
        assert second["expected_seconds"] == 200
        assert [e["expected_seconds"] for e in drain_job_events(q) if e["id"] == second["id"]] == [200]


async def test_cancel_running_job_kills_engine_and_frees_workbench(settings, fake_llm, fake_engine, log):
    fake_engine.configure(hold_at=3)
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    nxt = new_job(mgr)
    worker = asyncio.create_task(mgr.run_worker())
    try:
        await wait_until(lambda: fake_engine.holding)
        pid = fake_engine.calls[0]["pid"]
        await wait_until(lambda: mgr.view(job)["step"] == 3)
        # leftovers the real engine leaves behind on a cancel
        leak = fake_engine.cli_temp / "0F6C2C77-1D2B-4C1E-9B7E-2A1B3C4D5E6F"
        leak.mkdir()
        (leak / "config.sqlite3").write_bytes(b"x")
        fake_engine.configure(hold_at=None)
        result = await mgr.cancel_and_wait(job["id"])
        assert result["state"] == "abgebrochen"
        assert mgr.view(job)["phase"] is None
        assert process_gone(pid)
        assert not leak.exists()
        # partial files gone, workbench free, the next job runs
        await wait_until(lambda: nxt["state"] == "fertig")
        assert job["image_id"] is None and mgr.images.count() == 1
        assert list(settings.arbeit_dir.iterdir()) == []
        assert wb.state == "frei"
    finally:
        worker.cancel()


async def test_cancel_during_text_model_unload(settings, fake_llm, fake_engine, log):
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    await llm.ensure_loaded()
    job = new_job(mgr)
    original = llm.unload

    async def slow_unload(*args, **kwargs):
        mgr.cancel(job["id"])  # while unloading
        return await original(*args, **kwargs)

    llm.unload = slow_unload
    await mgr.process(job)
    assert job["state"] == "abgebrochen"
    assert "engine.run" not in log
    assert wb.state == "frei"


async def test_orders_of_an_older_version_run_with_turbo(settings, fake_llm, fake_engine):
    """jobs.json from before 3.0: waiting finals run with Turbo, a refinement is cancelled with a reason."""
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    text, refine, done = (new_job(mgr, seed=n) for n in (1, 2, 3))
    text.update(preset="final", steps=40, tuning={"steps": 40, "guidance": 3.0, "detail": 20})
    refine.update(preset="final", art="verfeinern", steps=24, strength=0.55)
    done.update(preset="final", steps=40, state="abgebrochen")
    mgr._save()
    again, *_ = make_manager(settings, fake_llm, fake_engine)
    text, refine, done = (again.jobs[j["id"]] for j in (text, refine, done))
    assert (text["preset"], text["steps"], text["tuning"]) == ("entwurf", 8, {"detail": 20})
    assert text["state"] == "wartet" and text["expected_seconds"] == 45
    assert refine["state"] == "abgebrochen" and "Turbo" in refine["note"]
    assert done["preset"] == "final" and again.view(done)["steps"] == 40  # the past stays as it was
    # "Again" on both: the text one renders with Turbo, the refinement says why not
    assert again.retry(done["id"])["preset"] == "entwurf"
    with pytest.raises(JobError) as err:
        again.retry(refine["id"])
    assert err.value.status == 410
    await again.process(text)
    assert text["state"] == "fertig", text["error"]
    assert fake_engine.calls[-1]["argv"][fake_engine.calls[-1]["argv"].index("--model") + 1] == TURBO_MODEL


async def test_missing_models_keep_job_waiting_and_retry(settings, fake_llm, fake_engine):
    turbo = fake_engine.models_dir / "qwen_image_2.1_turbo_i8x.ckpt"
    hidden = turbo.with_name("versteckt")
    turbo.rename(hidden)
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    worker = asyncio.create_task(mgr.run_worker())
    try:
        await wait_until(lambda: job.get("note"))
        assert job["state"] == "wartet"
        assert "qwen_image_2.1_turbo_i8x.ckpt fehlt" in job["note"]
        status = mgr.engine_status.as_dict()
        assert status["ready"] is False and status["models_missing"] == ["qwen_image_2.1_turbo_i8x.ckpt"]
        assert "Bild-Engine nicht bereit" in status["detail"]
        assert fake_engine.calls == []
        hidden.rename(turbo)
        await wait_until(lambda: job["state"] == "fertig")
        assert job["note"] is None
        assert mgr.engine_status.ready is True
    finally:
        worker.cancel()


async def test_a_missing_model_blocks_only_its_own_jobs(settings, fake_llm, fake_engine):
    # An upscale without its upscaler is first in the queue: the image behind it must not wait for it
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    mgr.retry_seconds = 30.0
    blocked, image = new_job(mgr), new_job(mgr)
    real = jobs_module._blocking
    try:
        jobs_module._blocking = lambda status, job: "x.ckpt fehlt" if job["id"] == blocked["id"] else real(status, job)
        worker = asyncio.create_task(mgr.run_worker())
        await wait_until(lambda: image["state"] == "fertig", timeout=5)
        assert blocked["state"] == "wartet" and "x.ckpt" in blocked["note"]
        jobs_module._blocking = real
        nxt = new_job(mgr)  # the model is there: a new job wakes the worker, the waiting one runs first
        await wait_until(lambda: blocked["state"] == "fertig" and nxt["state"] == "fertig", timeout=5)
        assert blocked["note"] is None and blocked["finished_at"] <= nxt["finished_at"]
    finally:
        jobs_module._blocking = real
        worker.cancel()


async def test_cancel_while_saving_result_is_honoured(settings, fake_llm, fake_engine):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    original = mgr.engine.generate

    async def generate_then_cancel(**kw):
        result = await original(**kw)
        mgr.cancel(job["id"])  # the cancel comes during "speichert"
        return result

    mgr.engine.generate = generate_then_cancel
    await mgr.process(job)
    assert job["state"] == "abgebrochen" and job["image_id"] is None
    assert mgr.images.count() == 0
    assert list(settings.arbeit_dir.iterdir()) == []
    with pytest.raises(JobError) as err:
        mgr.cancel(job["id"])
    assert err.value.status == 409


async def test_cancel_during_engine_precheck_is_not_requeued(settings, fake_llm, fake_engine):
    from studio_server.engine import EngineUnavailable

    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)

    async def unavailable(**kw):
        mgr.cancel(job["id"])
        raise EngineUnavailable("Bild-Engine nicht bereit – qwen_image_2.1_turbo_i8x.ckpt fehlt.")

    mgr.engine.generate = unavailable
    assert await mgr.process(job) is False
    assert job["state"] == "abgebrochen"
    assert mgr.waiting() == []


async def test_late_cancel_of_finished_job_is_409(settings, fake_llm, fake_engine):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    await mgr.process(job)
    assert job["state"] == "fertig"
    with pytest.raises(JobError) as err:
        await mgr.cancel_and_wait(job["id"])
    assert err.value.status == 409


async def test_missing_binary_is_status_not_crash(settings, fake_llm, fake_engine):
    fake_engine.binary.unlink()
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    assert await mgr.process(job) is True
    assert job["state"] == "wartet"
    assert "Bild-Engine fehlt" in job["note"]
    assert mgr.engine_status.ready is False


async def test_failure_exit_code_marks_job_failed(settings, fake_llm, fake_engine):
    fake_engine.configure(mode="fail")
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    await mgr.process(job)
    assert job["state"] == "fehler"
    # The person sees what the engine said; everything else reads only Studio's own words
    assert mgr.view(job)["error"] == "Die Bild-Engine meldet einen Fehler (Code 1): Something went wrong in the sampler"
    assert "error_detail" not in mgr.view(job)
    assert job["error"] == "Die Bild-Engine meldet einen Fehler (Code 1): …"
    assert list(settings.arbeit_dir.iterdir()) == []
    assert mgr.workbench.state == "frei"


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("unresolved", "findet das Bildmodell nicht"),
        ("missing", "Modelldateien fehlen: qwen_image_2.1_turbo_i8x.ckpt."),
        ("crash", "ist abgestürzt (SIGTRAP)"),
        ("no_output", "hat kein Bild geschrieben"),
        ("gray", "graues Rauschen"),
        ("black", "hat nur eine Farbe"),
        ("white", "hat nur eine Farbe"),
    ],
)
async def test_engine_failures_have_german_messages(settings, fake_llm, fake_engine, mode, expected):
    fake_engine.configure(mode=mode)
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    await mgr.process(job)
    assert job["state"] == "fehler"
    assert expected in mgr.view(job)["error"]
    assert mgr.images.count() == 0
    assert list(settings.arbeit_dir.iterdir()) == []
    assert not settings.timing_file.exists()


async def test_restart_requeues_interrupted_job_and_kills_engine(settings, fake_llm, fake_engine):
    fake_engine.configure(hold_at=2)
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    task = asyncio.create_task(mgr.process(job))
    await wait_until(lambda: fake_engine.holding)
    saved = json.loads(settings.jobs_file.read_text())
    assert saved["jobs"][0]["state"] == "druckt"
    pid = fake_engine.calls[0]["pid"]
    task.cancel()  # the server is shut down
    with pytest.raises(asyncio.CancelledError):
        await task
    assert process_gone(pid)
    assert list(settings.arbeit_dir.iterdir()) == []
    assert job["state"] == "wartet"
    mgr2, *_ = make_manager(settings, fake_llm, fake_engine)
    again = mgr2.get(job["id"])
    assert again["state"] == "wartet"


async def test_engine_pid_is_recorded_and_cleared(settings, fake_llm, fake_engine):
    fake_engine.configure(hold_at=2)
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    task = asyncio.create_task(mgr.process(job))
    try:
        await wait_until(lambda: fake_engine.holding)
        pid_file = settings.arbeit_dir / "engine.pid"
        await wait_until(pid_file.exists)
        data = json.loads(pid_file.read_text())
        assert data["pid"] == fake_engine.calls[0]["pid"] and data["lstart"]
        fake_engine.release()
        await task
        assert job["state"] == "fertig"
        assert not pid_file.exists()
    finally:
        fake_engine.release()
        if not task.done():
            task.cancel()


@posix_only
async def test_orphaned_engine_is_killed_on_start(settings, fake_llm, fake_engine):
    """Server killed hard (SIGHUP/SIGKILL): the engine keeps running and must end at startup."""
    import subprocess
    import sys as _sys

    settings.ensure_dirs()
    # grandchild process in its own session whose parent is already gone (as after SIGHUP)
    code = "import os, time; os.setsid(); time.sleep(60)"
    out = subprocess.run(
        ["/bin/sh", "-c", f"'{_sys.executable}' -c '{code}' >/dev/null 2>&1 & echo $!"],
        capture_output=True, text=True, check=True)
    pid = int(out.stdout.strip())
    try:
        await asyncio.sleep(0.2)  # wait for setsid
        engine = fake_engine.make(settings.arbeit_dir)
        engine._record_pid(pid)
        assert engine.pid_file.exists()
        assert engine.kill_orphan(grace_seconds=2.0) is True
        with pytest.raises(ProcessLookupError):
            os.kill(pid, 0)
        assert not engine.pid_file.exists()
    finally:
        try:
            os.kill(pid, 9)
        except ProcessLookupError:
            pass


async def test_stale_pid_file_with_reused_pid_kills_nothing(settings, fake_llm, fake_engine):
    import subprocess
    import sys as _sys

    settings.ensure_dirs()
    other = subprocess.Popen([_sys.executable, "-c", "import time; time.sleep(60)"])
    try:
        engine = fake_engine.make(settings.arbeit_dir)
        engine.pid_file.write_text(json.dumps(
            {"pid": other.pid, "lstart": "Thu Jan  1 00:00:00 1970", "binary": "draw-things-cli"}))
        assert engine.kill_orphan(grace_seconds=0.5) is False
        assert other.poll() is None  # a foreign process with the same PID stays
        assert not engine.pid_file.exists()
    finally:
        other.kill()
        other.wait()


# ---- Estimate and real progress -----------------------------------------

async def test_timing_start_values_scale_with_pixels(settings):
    settings.ensure_dirs()
    t = Timing(settings.timing_file)
    assert t.expected("entwurf", 1216, 896) == pytest.approx(45.0)
    assert t.expected("entwurf", 1024, 1024) == pytest.approx(45.0 * 1024 * 1024 / (1216 * 896))


async def test_timing_learns_exponential_mean_and_persists(settings):
    settings.ensure_dirs()
    t = Timing(settings.timing_file)
    assert t.estimate("entwurf", 1216, 896) == {"seconds": 45, "count": 0, "source": "Richtwert"}
    v = t.record("entwurf", 1216, 896, 55.0)
    assert v == pytest.approx(55.0)  # first measurement: the reference value does not count
    assert t.estimate("entwurf", 1216, 896) == {"seconds": 55, "count": 1, "source": "gemessen"}
    v2 = t.record("entwurf", 1216, 896, 65.0)
    assert v2 == pytest.approx(0.3 * 65 + 0.7 * 55)
    again = Timing(settings.timing_file)
    assert again.expected("entwurf", 1216, 896) == pytest.approx(round(v2, 2))
    assert again.estimate("entwurf", 1216, 896) == {"seconds": round(v2), "count": 2, "source": "gemessen"}
    raw = json.loads(settings.timing_file.read_text())["drawthings:entwurf@1.09"]
    assert raw["runs"] == [55.0, 65.0] and raw["count"] == 2 and raw["last"] == 65.0
    # another size of the same preset: seconds per megapixel, but as a reference value
    assert again.expected("entwurf", 1024, 1024) == pytest.approx(round(v2, 2) / 1.09 * 1.05)
    assert again.estimate("entwurf", 1024, 1024)["source"] == "Richtwert"
    # only the last MAX_RUNS runs stay, the number of runs keeps counting
    for _ in range(25):
        again.record("entwurf", 1216, 896, 50.0)
    raw = json.loads(settings.timing_file.read_text())["drawthings:entwurf@1.09"]
    assert len(raw["runs"]) == 20 and raw["count"] == 27


async def test_timing_migrates_prior_seeded_entries_to_their_last_run(settings):
    """Old entries started at the reference value; only "last" is a pure measurement."""
    settings.ensure_dirs()
    settings.timing_file.write_text(json.dumps({
        "drawthings:entwurf@1.09": {"seconds": 47.01, "count": 9, "last": 44.1},
        "drawthings:entwurf-bild@1.09": {"seconds": 218.35, "count": 2},  # without a pure measurement
        "kaputt": "x",
    }))
    t = Timing(settings.timing_file)
    assert t.estimate("entwurf", 1216, 896) == {"seconds": 44, "count": 1, "source": "gemessen"}
    assert t.estimate("entwurf-bild", 1216, 896) == {"seconds": 70, "count": 0, "source": "Richtwert"}
    assert t.record("entwurf", 1216, 896, 50.0) == pytest.approx(0.3 * 50 + 0.7 * 44.1)


async def test_timing_uses_studio_wall_clock_not_engine_self_report(settings, fake_llm, fake_engine):
    """Measured with the wall clock from process start to the end."""
    fake_engine.configure(total=60.0)  # draw-things-cli's own report: ignored

    class Ticking:
        t = 1000.0

        def __call__(self):
            self.t += 0.5  # every query half a second later
            return self.t

    mgr, *_ = make_manager(settings, fake_llm, fake_engine, clock=Ticking())
    job = new_job(mgr)
    await mgr.process(job)
    seconds = mgr.images.get(job["image_id"])["seconds"]
    assert seconds != 60.0 and seconds > 1
    entry = json.loads(settings.timing_file.read_text())["drawthings:entwurf@1.09"]
    assert entry["runs"] == [pytest.approx(seconds, abs=0.06)] and entry["count"] == 1


async def test_real_progress_is_published_while_running(settings, fake_llm, fake_engine):
    fake_engine.configure(hold_at=4)
    clock = Clock()
    mgr, bus, *_ = make_manager(settings, fake_llm, fake_engine, clock=clock)
    job = new_job(mgr, tuning={"steps": 40})
    with bus.subscribe() as q:
        task = asyncio.create_task(mgr.process(job))
        await wait_until(lambda: fake_engine.holding)
        await wait_until(lambda: mgr.view(job)["step"] == 4)
        v = mgr.view(job)
        assert v["state"] == "druckt" and v["phase"] == "rechnet"
        assert v["steps"] == 40 and v["step"] == 4 and v["step_estimate"] == 4
        assert v["progress"] == pytest.approx(3 / 40, abs=1e-4)
        assert v["estimated"] is False
        await asyncio.sleep(0.05)
        events = drain_job_events(q)
        fake_engine.release()
        await task
    running = [e for e in events if e["state"] == "druckt"]
    assert len(running) >= 2
    assert any(e["phase"] == "rechnet" for e in running)
    assert all(0.0 <= e["progress"] <= 0.99 for e in running)
    assert mgr.view(job)["progress"] == 1.0 and mgr.view(job)["phase"] is None


async def test_chat_waits_for_running_image_job(settings, fake_llm, fake_engine):
    fake_engine.configure(hold_at=1)
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    job = new_job(mgr)
    task = asyncio.create_task(mgr.process(job))
    await wait_until(lambda: fake_engine.holding)
    infos = []
    chat = asyncio.create_task(wb.acquire(Holder("text"), on_wait=infos.append))
    await asyncio.sleep(0.01)
    assert infos and infos[0]["holder"] == "bild"
    # short and without the engine name (the pill and the footer already name it)
    assert infos[0]["reason"] == "Bildauftrag B-0001 entsteht gerade"
    assert infos[0]["seconds"] == 45
    fake_engine.release()
    await task
    await chat
    assert wb.state == "text"
    wb.release()


async def test_image_job_waits_for_running_chat(settings, fake_llm, fake_engine, log):
    mgr, bus, wb, llm = make_manager(settings, fake_llm, fake_engine)
    await llm.ensure_loaded()
    await wb.acquire(Holder("text"))
    job = new_job(mgr)
    task = asyncio.create_task(mgr.process(job))
    await wait_until(lambda: job.get("note"))
    assert job["state"] == "wartet"
    assert "Chat" in job["note"]
    assert "llm.unload" not in log
    wb.release()
    await task
    assert job["state"] == "fertig"
    assert log == ["llm.load", "llm.unload", "engine.run"]


# ---- jobs.json from elsewhere (a restored backup) ----------------------------------------
@pytest.mark.parametrize("change", [
    {"id": ["x"]}, {"id": "../../x"}, {"created_at": 5}, {"state": None}, {"state": "x"}, {"preset": None}, {"preset": []},
    {"art": {}}, {"references": [1]}, {"expected_seconds": float("inf")}, {"model": "../fremd.ckpt"}, {"model": "--help"},
    {"native": {}}, {"tuning": 3}, {"error": 7},
])
async def test_a_damaged_stored_job_goes_alone_and_leaves_a_copy(settings, fake_llm, fake_engine, change):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    good, bad = new_job(mgr), new_job(mgr)
    raw = json.loads(settings.jobs_file.read_text())
    raw["jobs"][1].update(change)
    settings.jobs_file.write_text(json.dumps(raw))
    again, *_ = make_manager(settings, fake_llm, fake_engine)
    assert list(again.jobs) == [good["id"]]
    assert [job["id"] for job in again.list()] == [good["id"]] and again.queue_status()["waiting"] == 1
    copy, = settings.broken_dir.glob("jobs.*.json")
    assert bad["sheet"] in copy.read_text()


@pytest.mark.parametrize("text", ['{"jobs": 5}', '{"jobs": [' + "[" * 100_000, "[]", b"\xff\xfe"])
async def test_a_damaged_jobs_file_never_stops_the_start(settings, fake_llm, fake_engine, text):
    settings.ensure_dirs()
    settings.jobs_file.write_bytes(text if isinstance(text, bytes) else text.encode())
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    assert mgr.list() == [] and len(list(settings.broken_dir.glob("jobs.*.json"))) == 1


async def test_an_unreadable_jobs_file_is_kept_and_pauses_the_queue(settings, fake_llm, fake_engine, monkeypatch):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    old = new_job(mgr)
    before = settings.jobs_file.read_bytes()
    read = Path.read_bytes

    def refuse(path):
        if path == settings.jobs_file:
            raise PermissionError(13, "no")
        return read(path)

    monkeypatch.setattr(Path, "read_bytes", refuse)
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    assert mgr.user_paused and mgr.list() == []
    monkeypatch.undo()
    assert settings.jobs_file.read_bytes() == before  # nothing written yet: the next start finds everything
    new = new_job(mgr)
    aside, = settings.broken_dir.glob("jobs.*.json")
    assert aside.read_bytes() == before and old["id"] in aside.read_text()
    assert [job["id"] for job in json.loads(settings.jobs_file.read_text())["jobs"]] == [new["id"]]


async def test_an_old_stored_error_loses_the_words_of_the_engine(settings, fake_llm, fake_engine):
    mgr, *_ = make_manager(settings, fake_llm, fake_engine)
    whole = "The image engine reports an error (code 1): cannot tokenize MARKER-4711\nMARKER-4711"
    new_job(mgr).update(state="fehler", error=whole)
    mgr._save()
    again, *_ = make_manager(settings, fake_llm, fake_engine)
    job, = again.jobs.values()
    assert job["error"] == "The image engine reports an error (code 1): …"
    assert again.view(job)["error"] == whole
