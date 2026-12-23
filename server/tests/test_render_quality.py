"""Direct renders and queue jobs of other models: honest results, times and errors. Stand-in engine only."""
import asyncio
import base64
import errno
import hashlib
import io
import json
import os
import sys
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from studio_server import creative, engine, guided, image_tools, operations, platform_support
from studio_server.i18n import msg
from studio_server.timing import timing_key

pytestmark = pytest.mark.usefixtures("on_mac")  # MLX and Draw Things; the PC path has its own tests

FLUX = "flux-2-klein-4b-q8p-drawthings"


@pytest.fixture
def native(client, monkeypatch):
    """FLUX.2 with small stand-in files: (studio, request body, set what the engine paints)."""
    studio = client.app.state.studio
    manager = studio.models
    monkeypatch.setattr(platform_support, "IS_MACOS", True)
    entry = manager.cat.get(FLUX)
    root = manager.dirs.install_dir(entry)
    root.mkdir(exist_ok=True, parents=True)
    entry = replace(entry, files=tuple(replace(p, sha256=hashlib.sha256(p.path.encode()).hexdigest()) for p in entry.files))
    monkeypatch.setattr(manager, "cat", replace(manager.cat, entries=tuple(
        entry if e.id == FLUX else e for e in manager.cat.entries)))
    for part in entry.files:
        (root/part.path).write_bytes(part.path.encode())
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id == FLUX)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    monkeypatch.setattr(creative.shutil, "disk_usage", lambda path: SimpleNamespace(free=100*1024**3))
    studio.betrieb.memory_reader = None
    engine_does = {}

    async def run(argv, folder, output, progress, report, cancel):
        if error := engine_does.get("error"):
            raise engine.EngineError(error)
        for step in range(1, 5):
            progress.update(f"Sampling... {step} / 4", float(step))
            if report:
                report(progress)
        size = int(argv[argv.index("--width")+1]), int(argv[argv.index("--height")+1])
        colour = engine_does.get("colour")
        (Image.new("RGB", size, colour) if colour else Image.radial_gradient("L").resize(size).convert("RGB")).save(output)
        return 7., output
    monkeypatch.setattr(studio.engine, "_run", run)
    body = dict(name=FLUX, prompt="Haus", license=entry.license["name"], sha256=entry.files[0].sha256, consent=True,
                width=896, height=1216)
    return studio, body, engine_does


def queue(client, body, **changes):
    pin = {key: body[key] for key in ("name", "license", "sha256", "consent")}
    return client.post("/api/jobs", json=dict(dict(prompt="Haus", preset="entwurf", native=pin, width=896, height=1216),
                                              **changes))


@pytest.mark.parametrize("colour", ["black", "#808080"])
def test_an_unusable_picture_is_not_a_result(client, native, colour):
    studio, body, engine_does = native
    engine_does["colour"] = colour
    answer = client.post(creative.ENDPOINT, json={**body, "gallery": True})
    assert answer.status_code == 409 and answer.json()["detail"] != msg("creative.failed")
    assert studio.images.count() == 0 and FLUX not in studio.models.state.probes


def test_the_engine_error_reaches_the_person_and_the_log(client, native, caplog):
    _, body, engine_does = native
    engine_does["error"] = "Zeitlimit von 60 Minuten"
    with caplog.at_level("WARNING", logger="studio"):
        answer = client.post(creative.ENDPOINT, json=body)
    assert answer.status_code == 409 and answer.json()["detail"] == "Zeitlimit von 60 Minuten"
    assert any("Zeitlimit" in r.getMessage() for r in caplog.records)
    assert not any("Haus" in r.getMessage() for r in caplog.records)


def test_progress_of_a_direct_render_is_streamed(client, native, monkeypatch):
    studio, body, _ = native
    paint = studio.engine._run
    seen = []

    async def slow(*args):
        result = await paint(*args)
        seen.append(dict(studio.media_job))
        await asyncio.sleep(2.2)
        return result
    monkeypatch.setattr(studio.engine, "_run", slow)
    answer = client.post(creative.ENDPOINT, json={**body, "gallery": True}, headers={"accept": creative.STREAM})
    lines = answer.content.split(b"\n")
    steps = [json.loads(line) for line in lines[:2]]
    assert steps[0]["done"] == 0 and steps[1]["done"] == 3 and steps[1]["total"] == 4
    header = json.loads(lines[2])
    assert header["media"] == "image/png" and header["frames"] == 1 and header["sheet"].startswith("B-")
    data = answer.content[-header["size"]:]
    with Image.open(io.BytesIO(data)) as image:
        assert image.size == (896, 1216)
    assert seen[0]["done"] == 3 and studio.media_job is None and studio.workbench.holder is None
    assert studio.betrieb.last_engine_end is not None
    broken = client.post(creative.ENDPOINT, json={**body, "name": "missing"}, headers={"accept": creative.STREAM})
    assert json.loads(broken.content.splitlines()[-1])["error"]


@pytest.mark.parametrize("fails", [False, True])
def test_a_direct_render_without_a_stream_leaves_no_running_job(client, native, monkeypatch, fails):
    studio, body, _ = native
    paint = studio.engine._run
    seen = []

    async def run(*args):
        result = await paint(*args)
        seen.append(dict(studio.media_job))
        if fails:
            raise engine.EngineError("Abbruch")
        return result
    monkeypatch.setattr(studio.engine, "_run", run)
    assert client.post(creative.ENDPOINT, json=body).status_code == (409 if fails else 200)
    assert seen[0]["done"] == 3
    assert client.get("/api/status").json()["media_job"] is None and not studio._update_busy()


def test_other_models_have_their_own_times(client, native):
    from conftest import wait_for
    studio, body, _ = native
    created = queue(client, body, tuning={"detail": 0, "denoise": 0}).json()
    qwen = studio.jobs.expected_seconds("entwurf", 896, 1216)
    assert created["expected_seconds"] != qwen and not created.get("tuning")
    wait_for(lambda: client.get("/api/jobs/"+created["id"]).json()["state"] == "fertig")
    assert timing_key("native-"+FLUX, 896, 1216) in studio.timing.data
    assert "entwurf" not in studio.metrics.render and "native-"+FLUX in studio.metrics.render
    # Restarting reads the new keys back
    assert type(studio.timing)(studio.timing.path).data == studio.timing.data


def test_guidance_and_zero_sliders(client):
    studio = client.app.state.studio
    job = dict(preset="entwurf", width=1216, height=896, steps=40)
    plain = studio.jobs.expected_for(job)
    assert studio.jobs.expected_for({**job, "tuning": {"guidance": 4.0}}) == pytest.approx(2*plain, abs=.2)
    assert studio.jobs.expected_for({**job, "tuning": {"guidance": 1.0}}) == plain


def test_the_limit_of_a_model_is_named(client, native):
    _, body, _ = native
    long = queue(client, body, prompt="a"*3001)
    assert long.status_code == 422 and "3001" in long.json()["detail"]
    fixed = queue(client, body, tuning={"steps": 12})
    assert fixed.status_code == 422 and fixed.json()["detail"] == msg("creative.setting")


# ---- Model copies ---------------------------------------------------------------------------------
def test_copies_need_space_only_without_clones_and_stop_on_cancel(tmp_path, monkeypatch):
    root = tmp_path/"models"
    root.mkdir()
    parts = [SimpleNamespace(path=name, sha256=hashlib.sha256(name.encode()).hexdigest()) for name in ("a.ckpt", "b.ckpt")]
    for part in parts:
        (root/part.path).write_bytes(part.path.encode())
    item = SimpleNamespace(kind="image", file="a.ckpt", sha256=parts[0].sha256)
    entry = SimpleNamespace(files=parts)
    monkeypatch.setattr(creative.shutil, "disk_usage", lambda path: SimpleNamespace(free=8*1024**3+3))

    def stage(name, clone, cancel=None):
        (tmp_path/name).mkdir()
        monkeypatch.setattr(platform_support, "clone_file", clone)
        return creative.stage_models(root, tmp_path/name, item, entry, cancel=cancel)

    def clone(source, target):
        target.write_bytes(source.read_bytes())
        return True
    assert len(list(stage("one", clone).iterdir())) == 2
    with pytest.raises(creative.HTTPException) as full:
        stage("two", lambda *_: False)
    assert full.value.detail == msg("creative.space")
    cancel = asyncio.Event()

    def last(source, target):
        cancel.set()
        return clone(source, target)
    with pytest.raises(engine.EngineCancelled):
        stage("three", last, cancel)
    assert len(list((tmp_path/"three"/"image-models").iterdir())) == 1


@pytest.mark.skipif(sys.platform != "darwin", reason="APFS")
def test_a_model_on_another_volume_is_no_clone_and_needs_space(tmp_path, monkeypatch):
    # The system volume is another file system with the same device number; `cp -c` copies without a word
    other = Path("/usr/share/dict/web2")
    if not other.is_file():
        pytest.skip("needs a file on the system volume")
    target = tmp_path/"copy"
    assert platform_support.clone_file(other, target) is False and not target.exists()
    here = tmp_path/"model"
    here.write_bytes(b"model")
    assert platform_support.clone_file(here, target) is True and target.read_bytes() == b"model"
    assert platform_support.clone_file(here, target) is False  # never over a file that is there
    monkeypatch.setattr(creative.shutil, "disk_usage", lambda path: SimpleNamespace(free=8*1024**3+1000))
    item = SimpleNamespace(kind="image", file=other.name, sha256=hashlib.sha256(other.read_bytes()).hexdigest())
    with pytest.raises(creative.HTTPException) as full:
        creative.stage_models(other.parent, tmp_path, item, None)
    assert full.value.detail == msg("creative.space") and not list((tmp_path/"image-models").iterdir())


def test_file_helpers_on_other_systems(tmp_path):
    source, target = tmp_path/"a", tmp_path/"b"
    source.write_bytes(b"model")
    with platform_support.simulate_os("linux"):
        assert platform_support.clone_file(source, target) is False and not target.exists()
        with source.open("rb") as stream:
            platform_support.read_past_cache(stream)
            assert stream.read() == b"model"


def test_style_import_without_hard_links_and_after_a_deletion(make_app, tmp_path, monkeypatch):
    backend = engine.DrawThingsEngine(binary=tmp_path/"cli", models_dir=tmp_path/"models", work_dir=tmp_path/"work")
    monkeypatch.setattr(platform_support, "IS_MACOS", True)

    def unsupported(*_):
        raise OSError(errno.ENOTSUP, "Operation not supported")
    monkeypatch.setattr(os, "link", unsupported)
    data = engine.SQLITE_MAGIC+b"style"
    digest = hashlib.sha256(data).hexdigest()
    with TestClient(make_app(engine=backend), base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as c:
        for _ in range(2):
            answer = c.post(creative.ADAPTER, params=dict(name="Test", license="Test", sha256=digest, consent="true"),
                            content=data, headers={"Content-Type": "application/octet-stream"})
            assert answer.status_code == 200, answer.text
            assert [row["sha256"] for row in c.get(creative.ENDPOINT).json()] == [digest]
            (tmp_path/"models"/f"style-{digest}.ckpt").unlink()


@pytest.fixture
def styles(make_app, tmp_path, monkeypatch):
    """An own style: (client, list of the styles, import it, its file, its digest)."""
    backend = engine.DrawThingsEngine(binary=tmp_path/"cli", models_dir=tmp_path/"models", work_dir=tmp_path/"work")
    monkeypatch.setattr(platform_support, "IS_MACOS", True)
    data = engine.SQLITE_MAGIC+b"style"
    digest = hashlib.sha256(data).hexdigest()
    app = make_app(engine=backend)
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000), raise_server_exceptions=False) as c:
        def add():
            return c.post(creative.ADAPTER, params=dict(name="Test", license="Test", sha256=digest, consent="true"),
                          content=data, headers={"Content-Type": "application/octet-stream"})
        yield c, app.state.studio.settings.data_dir/"local-adapters.json", add, tmp_path/"models"/f"style-{digest}.ckpt", digest


@pytest.mark.parametrize("damaged", ['[{"name": "x"}, "text", 7]', '{"a": 1}', "[{"])
def test_a_damaged_list_does_not_block_the_import_of_a_style(styles, damaged):
    c, storage, add, file, digest = styles
    storage.parent.mkdir(parents=True, exist_ok=True)
    storage.write_text(damaged, encoding="utf-8")
    assert c.delete(f"{creative.ADAPTER}/{digest}").status_code == 404
    answer = add()
    assert answer.status_code == 200, answer.text
    assert [row["sha256"] for row in c.get(creative.ENDPOINT).json()] == [digest] and file.is_file()
    rows = json.loads(storage.read_text(encoding="utf-8"))
    storage.write_text(json.dumps([{"name": "x"}, "text", *rows]), encoding="utf-8")
    assert c.delete(f"{creative.ADAPTER}/{digest}").status_code == 200
    assert c.get(creative.ENDPOINT).json() == [] and not file.exists()


@pytest.mark.parametrize("left", [engine.SQLITE_MAGIC+b"style", b"half a copy"])
def test_a_style_file_without_a_row_is_adopted(styles, monkeypatch, left):
    """Studio ended between the file and its row, or a restore brought back an older list."""
    c, storage, add, file, digest = styles
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_bytes(left)
    write = creative.write_json

    def full(*_, **__):
        raise OSError(errno.ENOSPC, "No space left on device")
    monkeypatch.setattr(creative, "write_json", full)
    assert add().status_code == 422 and file.is_file()  # it was there before
    file.unlink()
    assert add().status_code == 422 and not file.exists()
    file.write_bytes(left)
    monkeypatch.setattr(creative, "write_json", write)
    assert add().status_code == 200 and hashlib.sha256(file.read_bytes()).hexdigest() == digest
    assert [row["sha256"] for row in c.get(creative.ENDPOINT).json()] == [digest]
    # A style that is in the list stays as it is
    assert add().status_code == 422 and file.is_file() and len(json.loads(storage.read_text(encoding="utf-8"))) == 1


def test_the_start_picture_of_a_clip_keeps_its_colours(tmp_path):
    clear = io.BytesIO()
    Image.new("RGBA", (900, 500), (255, 0, 0, 0)).save(clear, "PNG")
    (tmp_path/"wan.ckpt").write_bytes(b"wan")
    body = creative.Render(name="wan", prompt="x", license="l", sha256=hashlib.sha256(b"wan").hexdigest(), consent=True,
                           image=base64.b64encode(clear.getvalue()).decode())
    item = creative.Checkpoint(name="wan", kind="video", file="wan.ckpt", license="l", sha256=body.sha256)
    if platform_support.disk_free(tmp_path) < 9*1024**3:
        pytest.skip("needs 9 GB of free space")
    creative.command(SimpleNamespace(models_dir=tmp_path, binary="cli"), item, body, tmp_path)
    with Image.open(tmp_path/"start.png") as start:
        assert start.size == (832, 512) and start.getpixel((300, 200)) == (255, 255, 255)


# ---- Gallery ------------------------------------------------------------------------------------------
def test_tool_results_can_go_into_the_gallery(client, native):
    studio, body, _ = native
    picture = io.BytesIO()
    Image.radial_gradient("L").convert("RGB").resize((600, 400)).save(picture, "PNG")
    spec = json.dumps(dict(model=FLUX, kind="image", prompt="Garten", consent=True, gallery=True, seed=5)).encode()
    answer = client.post(guided.ENDPOINT, content=len(spec).to_bytes(4, "little")+spec+picture.getvalue())
    assert answer.status_code == 200, answer.text
    record, _ = studio.images.by_sheet(int(answer.headers["X-Studio-Sheet"][2:]))
    assert record["prompt"] == "Garten" and record["seed"] == 5 and record["art"] == "werkzeug" and record["model_name"]
    with Image.open(io.BytesIO(answer.content)) as image:
        assert (record["width"], record["height"]) == image.size == (512, 342)
    saved = client.post(creative.PICTURE, content=picture.getvalue())
    assert saved.status_code == 200, saved.text
    record, _ = studio.images.by_sheet(int(saved.json()["sheet"][2:]))
    assert (record["width"], record["height"]) == (600, 400)
    stored = (studio.settings.images_dir/record["file"]).read_bytes()
    assert Image.open(io.BytesIO(stored)).size == (600, 400) and image_tools.read_png_text(stored)
    assert client.post(creative.PICTURE, content=b"\x89PNG\r\n\x1a\nbroken").status_code == 422
    assert studio.images.count() == 2


def test_wording_of_a_request_that_does_not_wait():
    ops = operations.Betrieb.__new__(operations.Betrieb)
    ops.memory_needed = {"entwurf": 10**10}
    for memory in ({"available": 10**9}, {"available": 10**11, "pressure": "kritisch"}):
        ops.memory_reader = lambda memory=memory: memory
        waiting, refused = ops.memory_gate("entwurf"), ops.memory_gate("entwurf", None, False)
        assert waiting[1].startswith("Wartet") and not refused[1].startswith("Wartet")


def test_the_log_never_quotes_the_engine():
    failure = engine.EngineError("Fehler 1: Error: prompt 'geheim'")
    failure.code = 1
    assert engine.log_reason(failure) == "exit code 1"
    assert engine.log_reason(engine.EngineError("Zeitlimit")) == "Zeitlimit"
    assert engine.log_reason(ValueError("geheim")) == "ValueError"
