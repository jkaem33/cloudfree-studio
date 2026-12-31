"""Clips, chosen models, styles, guided pictures and films with stable-diffusion.cpp (Windows, Linux).

The whole way through the API with the fake sd-cli (fake_sd.py) and the entries of the real catalog,
whose files are tiny here. Nothing is downloaded; real weights are not part of these tests.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
import re
import struct
from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace

import av
import numpy as np
import pytest
from fastapi import HTTPException, Response
from fastapi.testclient import TestClient
from PIL import Image

from conftest import wait_for
from studio_server import (catalog, compatibility, creative, engine, film, guided, hardware, i18n, image_sdcpp, platform_support,
                           sdcpp_session, videos, workflows)
from studio_server.image_sdcpp import SdCppEngine
from test_sdcpp import POSIX, configure, fake_log, gpu_hw, install_fake

WAN, SMALL_WAN = "wan-2.2-ti2v-5b-sdcpp", "wan-2.1-t2v-1.3b-sdcpp"
KLEIN, ZIMAGE = "flux.2-klein-4b-sdcpp", "z-image-turbo-sdcpp"
CANNY, DEPTH, POSE = (f"sd15-controlnet-{kind}-sdcpp" for kind in ("canny", "depth", "openpose"))
UPSCALE = "realesrgan-sdcpp"
GUIDED = guided.ENDPOINT


def content(path: str) -> bytes:
    return b"test " + path.encode()


def small_catalog() -> catalog.Catalog:
    """The real catalog; the model files of stable-diffusion.cpp are a few bytes with matching checksums."""
    full = catalog.load()

    def shrink(entry):
        if entry.backend != "sdcpp" or entry.is_engine:
            return entry
        return replace(entry, files=tuple(replace(f, size=len(content(f.path)), sha256=hashlib.sha256(content(f.path)).hexdigest())
                                          for f in entry.files))
    return replace(full, entries=tuple(shrink(e) for e in full.entries))


@pytest.fixture
def pc(make_app, settings, tmp_path, monkeypatch):
    """(client, studio, install, fake): a Studio whose image engine is the fake sd-cli."""
    monkeypatch.delenv("STUDIO_SDCPP_ARGS", raising=False)
    monkeypatch.delenv("STUDIO_SDCPP_BIN", raising=False)
    cat = small_catalog()
    fake = install_fake(tmp_path / "fakesd")
    configure(fake, log=True)
    app = make_app(engine=SdCppEngine(settings=settings, catalog=cat, binary=fake, hw=gpu_hw(0)))
    with TestClient(app, base_url="http://localhost:8790", client=("127.0.0.1", 50000)) as client:
        studio = client.app.state.studio
        manager = studio.models
        monkeypatch.setattr(manager, "cat", cat)
        installed, accepted = set(), set()

        def install(*ids, accept=True):
            for eid in ids:
                entry = cat.get(eid)
                folder = manager.dirs.install_dir(entry)
                folder.mkdir(parents=True, exist_ok=True)
                for part in entry.files:
                    (folder / part.path).write_bytes(content(part.path))
                installed.add(eid)
                if accept:
                    accepted.add(eid)
        monkeypatch.setattr(manager, "entry_verified", lambda e: e.id in installed)
        monkeypatch.setattr(manager.state, "license_accepted", lambda e: e.id in accepted)
        yield client, studio, install, fake


def png(size=(300, 240), mode="photo") -> bytes:
    y, x = np.indices((size[1], size[0]))
    pixels = np.stack([x*255//size[0], y*255//size[1], (x//24+y//24) % 2*200], axis=-1).astype(np.uint8)
    out = io.BytesIO()
    Image.fromarray(pixels).save(out, "PNG")
    return out.getvalue()


def movie(count=4, size=(320, 256), rate=12) -> bytes:
    out = io.BytesIO()
    with av.open(out, "w", format="webm") as target:
        track = target.add_stream("libvpx", rate=rate)
        track.cctx.width, track.cctx.height, track.cctx.pix_fmt = *size, "yuv420p"
        base = np.asarray(Image.open(io.BytesIO(png(size))).convert("RGB"))
        for index in range(count):
            target.mux(track.encode(av.VideoFrame.from_ndarray(np.roll(base, index*8, axis=1), format="rgb24")))
        target.mux(track.encode())
    return out.getvalue()


def frames(data: bytes):
    with av.open(io.BytesIO(data)) as source:
        track = source.streams.video[0]
        return track.codec_context.name, track.average_rate, [f.to_image().size for f in source.decode(track)]


def order(client, name, **changes):
    option = next(o for o in client.get(creative.ENDPOINT).json() if o["name"] == name)
    return dict({k: option[k] for k in ("name", "license", "sha256")}, prompt="A cloud", consent=True, **changes)


def after(argv, flag):
    return argv[argv.index(flag) + 1]


def transform(source, **changes):
    head = json.dumps(dict(dict(model=KLEIN, kind="image", prompt="make it blue", consent=True), **changes)).encode()
    return len(head).to_bytes(4, "little") + head + source


def error_of(response):
    """The reason, also when it arrives in a stream."""
    return response.json()["detail"]


# ---- catalog and availability ------------------------------------------------------------------
def test_entries_name_their_parts():
    cat = catalog.load()
    for eid in (WAN, "wan-2.2-ti2v-5b-sdcpp-q8", SMALL_WAN):
        e = cat.get(eid)
        assert e.role == "video" and set(e.platforms) == set(image_sdcpp.SDCPP_PLATFORMS) and compatibility.adapter(e)
        assert e.license["id"] == "apache-2.0" and e.sdcpp["presets"]["entwurf"]["flow_shift"] == 3.0
        assert e.sdcpp["video"]["text_only"] == (eid == SMALL_WAN)
    for eid in (CANNY, DEPTH, POSE):
        e = cat.get(eid)
        assert e.role == "control" and compatibility.adapter(e) and e.license["requires_acceptance"]
        assert e.sdcpp["components"]["control_net"] == e.files[-1].path and guided.mode(e) in sdcpp_session.CONTROLS
    for eid in ("minimax-h3-ref2va", "seedvr2-3b"):
        assert cat.get(eid).platforms == ("macos-arm64",) and "Mac" in cat.get(eid).description["en"]
    # Every replacement that a message can name exists and runs on a PC
    for eid in set(sdcpp_session.SAME_WORK.values()):
        assert cat.get(eid).backend == "sdcpp"
    # The new roles never become the image model that renders ordinary jobs
    assert not {WAN, CANNY} & {e.id for e in catalog.load().entries if e.role == "image"}


def test_options_need_files_and_license(pc):
    client, studio, install, _ = pc
    assert client.get(creative.ENDPOINT).json() == []
    install(WAN, SMALL_WAN, KLEIN, ZIMAGE, CANNY, UPSCALE)
    found = {o["name"]: o for o in client.get(creative.ENDPOINT).json()}
    assert set(found) == {WAN, SMALL_WAN, KLEIN, ZIMAGE}
    assert not found[WAN]["text_only"] and found[SMALL_WAN]["text_only"]
    assert found[KLEIN]["edit"] and not found[ZIMAGE]["edit"] and found[ZIMAGE]["steps"] > 0
    assert found[KLEIN]["file"] == "flux-2-klein-4b-Q8_0.gguf"


@pytest.mark.parametrize("name,expected,version,problem", [
    ("windows", "x64", "10 (19045)", None), ("linux", "x64", "6.8", None), ("linux", "arm64", "6.8", None),
    ("linux", "riscv64", "6.8", "sdcpp.no_build"),
    ("windows", "arm64", "11 (26200)", None), ("windows", "arm64", "10 (19045)", "sdcpp.system_old"),
    ("macos", "x64", "26.7.3", None), ("macos", "x64", "15.7", "sdcpp.system_old")])
def test_reason_is_the_true_one(pc, monkeypatch, name, expected, version, problem):
    _, studio, _, _ = pc
    monkeypatch.setattr(studio.engine, "_explicit", None)
    with platform_support.simulate_os(name):
        monkeypatch.setattr(image_sdcpp, "local_platform", lambda: f"{name}-{expected}")
        monkeypatch.setattr(hardware, "system_version", lambda: version)
        caps = studio.engine.capabilities()
        assert caps["supported"] == (problem is None) and caps["detail"] == (problem and i18n.msg(problem))
        text = sdcpp_session.unavailable(studio, "sd15-controlnet-canny")
        if problem:
            assert text == i18n.msg(problem)
        else:
            assert text == i18n.msg("guided.install_named", name=studio.models.cat.get(CANNY).name)
            assert "Mac" not in text


def test_an_intel_mac_renders_on_the_processor(pc, monkeypatch, tmp_path):
    """Every kind of run: a picture, a tool of the workspace and an enlargement."""
    _, studio, install, _ = pc
    install(ZIMAGE, UPSCALE)
    sd, cat = studio.engine, studio.models.cat
    out = tmp_path/"out.png"
    shots = [image_sdcpp.Shot(entry=cat.get(ZIMAGE), prompt="x", output=out, width=512, height=512, seed=1),
             image_sdcpp.Shot(entry=cat.get(UPSCALE), prompt="", output=out, width=64, height=64, seed=1, init=out, upscale=4)]
    ask = dict(preset="entwurf", width=512, height=512, seed=1, prompt_file=out, negative_prompt_file=None, output=out)
    for apple in (False, True):
        monkeypatch.setattr(platform_support, "apple_silicon", lambda: apple)
        with platform_support.simulate_os("macos"):
            runs = [sd.build_command(**ask), *map(sd.shot_command, shots)]
        assert [argv[1:3] == ["--backend", "cpu"] for argv in runs] == [not apple]*3
    with platform_support.simulate_os("windows"):
        assert "--backend" not in sd.build_command(**ask)


def test_a_mac_takes_the_depth_map_from_the_catalog(monkeypatch):
    """Vision has none. Everything else stays with Vision."""
    asked = []
    monkeypatch.setattr(workflows, "elsewhere", lambda data, action, *_: asked.append(action))
    monkeypatch.setattr(workflows, "output", lambda *_: b"text")
    with platform_support.simulate_os("macos"):
        for action in ("depth", "ocr", "pose"):
            workflows.vision(b"", action)
    assert asked == ["depth"]


# ---- clips ---------------------------------------------------------------------------------------
@pytest.mark.usefixtures("pc_command")
@pytest.mark.parametrize("model,count,size,picture", [
    (WAN, 17, "832x512", False), (WAN, 33, "384x640", True), (SMALL_WAN, 17, "512x512", False)])
def test_clip(pc, model, count, size, picture):
    client, studio, install, fake = pc
    install(model)
    body = order(client, model, frames=count, video_size=size, seed=7)
    if picture:
        body["image"] = base64.b64encode(png()).decode()
    result = client.post(creative.ENDPOINT, json=body)
    assert result.status_code == 200, result.text
    assert result.headers["content-type"] == "video/mp4" and result.content[4:8] == b"ftyp"
    entry = studio.models.cat.get(model)
    width, height = creative.VIDEO_SIZES[size]
    codec, rate, shown = frames(result.content)
    assert codec == "h264" and rate == entry.sdcpp["video"]["fps"] and shown == [(width, height)] * count
    run, = fake_log(fake)
    argv, folder = run["argv"], studio.models.dirs.install_dir(entry)
    parts = [str(folder / part.path) for part in entry.files]
    work = Path(after(argv, "--prompt-file")).parent
    assert argv == [
        "-M", "vid_gen", "--diffusion-model", parts[0], "--vae", parts[2], "--t5xxl", parts[1],
        "--prompt-file", str(work / "prompt.txt"), "--negative-prompt-file", str(work / "negativ.txt"),
        "-W", str(width), "-H", str(height), "--seed", "7", "--steps", "20", "--cfg-scale", "6",
        "--sampling-method", "euler", "--flow-shift", "3", "--video-frames", str(count), "--fps", str(round(float(rate))),
        *(["--init-img", str(work / "start.png")] if picture else []),
        "--disable-image-metadata", "-o", "bild-%04d.png"]
    assert run["prompt_len"] == len("A cloud") and run["negative_len"] == len(image_sdcpp.WAN_NEGATIVE)
    assert Path(run["cwd"]).resolve() == work.resolve() and not work.exists()
    assert studio.workbench.holder is None and studio.media_job is None
    assert studio.models.state.probes[model]["result"] == "passed"


def test_clip_refusals(pc):
    client, _, install, fake = pc
    install(WAN, SMALL_WAN)
    picture = base64.b64encode(png()).decode()
    good = order(client, WAN)
    for wrong in ({"frames": 18}, {"video_size": "1024x1024"}, {"references": [picture]}, {"gallery": True},
                  {"image": "broken"}, {"sha256": "0" * 64}):
        assert client.post(creative.ENDPOINT, json={**good, **wrong}).status_code == 422, wrong
    assert client.post(creative.ENDPOINT, json=order(client, SMALL_WAN, image=picture)).status_code == 422
    assert not fake_log(fake)


@pytest.mark.parametrize("setup,part", [
    ({"frames_short": 4}, "nicht vollständig"), ({"no_output": True}, None), ({"blank": True}, None),
    ({"fail_code": 1, "fail_text": "unknown tensor"}, "unknown tensor")])
def test_clip_failures_have_a_reason(pc, setup, part):
    client, studio, install, fake = pc
    install(WAN)
    configure(fake, log=True, **setup)
    result = client.post(creative.ENDPOINT, json=order(client, WAN))
    assert result.status_code == 409, result.text
    assert part is None or part in error_of(result)
    assert studio.workbench.holder is None and WAN not in studio.models.state.probes
    assert not list(studio.settings.work_dir.glob("eingabe-*"))


@POSIX
def test_clip_crash(pc):
    client, _, install, fake = pc
    install(WAN)
    configure(fake, crash_after_step=2)
    result = client.post(creative.ENDPOINT, json=order(client, WAN))
    # nobody but the system ends it: that is what happens when the memory is full
    assert result.status_code == 409 and "Speicher reicht für diesen Clip nicht" in error_of(result) and "SIGKILL" not in error_of(result)


@pytest.mark.parametrize("setup,why,words", [
    ({"fail_code": 1, "fail_text": "vk::Device::allocateMemory: ErrorOutOfDeviceMemory"}, "memory", "kleineres Format"),
    ({"no_output": True}, "empty", "Speicherplatz"), ({"fail_code": 1, "fail_text": "unknown tensor"}, None, "unknown tensor")])
def test_a_failed_clip_says_what_helps_with_a_clip(pc, setup, why, words):
    client, studio, install, fake = pc
    install(WAN)
    configure(fake, **setup)
    order = client.post(videos.ENDPOINT, json={"prompt": "A lake", "length": 1}).json()["id"]
    assert wait_for(lambda: studio.videos.rows[order]["state"] == "failed", 30)
    row = next(v for v in client.get(videos.ENDPOINT).json()["videos"] if v["id"] == order)
    assert row["why"] == why and words in row["error"] and "Bildmodell" not in row["error"]


def test_how_a_program_that_died_is_told(pc):
    reason = pc[1].engine.error_reason
    assert [reason(code, []) for code in (0xC0000005, 0xC0000135, 1)] == ["crashed", "", ""]
    if os.name == "posix":  # Windows has no signals that end a program
        assert [reason(code, []) for code in (-9, 137, -11, 139)] == ["memory"] * 2 + ["crashed"] * 2


def test_the_rough_time_of_a_clip_is_known_before_there_is_a_model(pc):
    client, studio, _, _ = pc
    guide = client.get(videos.ENDPOINT).json()["guide"]
    entry = studio.models.cat.get(WAN)
    assert set(guide) == {WAN, SMALL_WAN} | {e.id for e in studio.models.cat.entries if e.role == "video" and e.backend == "sdcpp" and not e.retired}
    # 4 seconds are two parts of 49 frames
    assert guide[WAN]["4"] * 832 * 512 == pytest.approx(2 * studio.engine.clip_seconds(entry, 832, 512, 49)) and "3" not in guide[WAN]
    assert set(guide[SMALL_WAN]) == {"1", "2", "3"}


def test_streamed_clip_reports_steps_and_an_estimate(pc):
    client, studio, install, fake = pc
    install(WAN)
    configure(fake, step_delay=.15)  # longer than the two seconds between two lines
    result = client.post(creative.ENDPOINT, json=order(client, WAN, frames=33), headers={"Accept": creative.STREAM})
    notes = []
    for line in result.content.split(b"\n"):  # one note per line; after the one with the size comes the file itself
        notes.append(json.loads(line))
        if "size" in notes[-1]:
            break
    assert notes[-1]["media"] == "video/mp4" and notes[-1]["frames"] == 33
    # 33 of 17 frames, 832 x 512, on the processor
    assert round(studio.engine.shot_seconds(studio.models.cat.get(WAN)) * 33 / 17) in {note.get("estimate") for note in notes}
    assert any(note.get("total") == 20 and note["done"] > 0 for note in notes)


def test_cancelled_clip_ends_the_program(pc, monkeypatch):
    """Nobody waits any more: the process ends, the files go, Studio is free again."""
    client, studio, install, fake = pc
    install(WAN)
    configure(fake, log=True, hold_at_step=1)

    async def leave(request, event):
        import asyncio
        while not (fake.parent / "fake-sd.holding").exists():
            await asyncio.sleep(.02)
        event.set()
    monkeypatch.setattr(creative, "monitor", leave)
    assert client.post(creative.ENDPOINT, json=order(client, WAN)).status_code == 499
    pid = fake_log(fake)[0]["pid"]
    wait_for(lambda: not platform_support.process_alive(pid) if hasattr(platform_support, "process_alive") else True)
    assert studio.workbench.holder is None and not studio.engine.pid_file.exists()
    assert not list(studio.settings.work_dir.glob("eingabe-*"))


def test_a_clip_that_never_fits_ends_and_lets_the_next_one_go(pc, monkeypatch):
    client, studio, install, _ = pc
    install(WAN, SMALL_WAN)
    monkeypatch.setattr(videos, "RETRY", (.02,))
    monkeypatch.setattr(SdCppEngine, "shot_memory", lambda self, entry, extra=0: (9 if entry.id == WAN else 2) * 1024**3)
    monkeypatch.setattr(studio.betrieb, "memory_reader", lambda: {"available": 5 * 1024**3, "pressure": "normal"})
    unloaded, unload = [], studio.llm.unload

    async def spy(reason=None):
        unloaded.append(reason)
        return await unload(reason)
    monkeypatch.setattr(studio.llm, "unload", spy)
    ids = [client.post(videos.ENDPOINT, json={"prompt": "A lake", "model": model, "length": 1}).json()["id"] for model in (WAN, SMALL_WAN)]

    def states():
        return [client.app.state.studio.videos.rows[i]["state"] for i in ids]
    assert wait_for(lambda: states() == ["failed", "done"], 30), states()
    assert "5,0 GB frei, 9,0 GB nötig" in studio.videos.rows[ids[0]]["error"]
    assert unloaded == ["bild"]  # only for the one that fits


def test_could_fit_reckons_with_the_models_in_memory():
    def studio(loaded, size=4, chat="chat", parked=False):
        gb = 1024**3
        services = {name: SimpleNamespace(loaded=False) for name in ("helper", "diktat", "seher", "einbettung")}
        return SimpleNamespace(
            betrieb=SimpleNamespace(memory={"available": 2 * gb}), llm=SimpleNamespace(guest_id=None, loaded=loaded, parked=parked),
            models=SimpleNamespace(active_chat=chat, cat={"chat": SimpleNamespace(runtime_bytes=size * gb)}), _memory_need=lambda s: 3 * gb,
            **{**services, "helper": SimpleNamespace(loaded=size == 5)})
    assert not creative.could_fit(studio(False), 9 * 1024**3)
    assert not creative.could_fit(studio(True), 9 * 1024**3)
    assert creative.could_fit(studio(True, size=5), 9 * 1024**3)  # with the helper model
    assert creative.could_fit(studio(True, chat="own"), 9 * 1024**3)  # how big it is, nobody knows
    assert creative.could_fit(studio(False, parked=True), 9 * 1024**3) and creative.could_fit(studio(False), None)


def test_clip_encoder_of_each_system(tmp_path):
    for index in range(5):
        (tmp_path / image_sdcpp.FRAME.format(index)).write_bytes(png((128, 64)))
    with platform_support.simulate_os("linux"):
        sdcpp_session.clip(tmp_path, 5, (128, 64), 16, tmp_path / "clip.mp4")
    assert frames((tmp_path / "clip.mp4").read_bytes()) == ("h264", 16, [(128, 64)] * 5)
    with pytest.raises(ValueError):
        sdcpp_session.clip(tmp_path, 5, (64, 64), 16, tmp_path / "other.mp4")


@pytest.mark.anyio
async def test_time_limit_of_a_clip(settings, tmp_path, monkeypatch):
    """The longest clip on a processor is expected to take longer than the usual limit for clips."""
    backend = SdCppEngine(settings=settings, catalog=catalog.load(), binary=install_fake(tmp_path / "fakesd"), hw=gpu_hw(0))
    limits, usual = [], backend.timeout_seconds

    async def run(*args):
        limits.append(backend.timeout_seconds)
        return 1.0, None
    monkeypatch.setattr(backend, "_run", run)
    monkeypatch.setattr(backend, "verify_models", lambda *args: None)
    for count in (17, 49):
        await backend.shoot(image_sdcpp.Shot(entry=catalog.load().get(WAN), output=tmp_path / "bild-0000.png",
                                             width=832, height=512, prompt="x", frames=count))
    assert limits[0] == max(image_sdcpp.VIDEO_TIMEOUT_SECONDS, 3 * backend.shot_seconds(catalog.load().get(WAN)))
    assert limits[1] > 3 * backend.shot_seconds(catalog.load().get(WAN)) and backend.timeout_seconds == usual


def test_memory_flags_of_a_clip(settings, tmp_path):
    """Small card: the parts wait in RAM and the frames are decoded in tiles. Large card: neither."""
    fake = install_fake(tmp_path / "fakesd")
    (fake.parent / "ggml-vulkan.so").write_bytes(b"x")
    entry = catalog.load().get(WAN)
    for vram, flags in ((8, ["--offload-to-cpu", "--vae-tiling"]), (14, ["--vae-tiling"]), (24, [])):
        backend = SdCppEngine(settings=settings, catalog=catalog.load(), binary=fake, hw=gpu_hw(vram))
        out = tmp_path / str(vram)
        out.mkdir()
        argv = backend.shot_command(image_sdcpp.Shot(entry=entry, output=out / "bild-0000.png", width=832, height=512,
                                                     prompt="x", frames=17))
        assert argv[argv.index("-o") + 2:] == flags
        assert backend.offline_problem(argv) is None
        need = backend.shot_memory(entry)
        assert need == image_sdcpp.GPU_RUN_RAM_BYTES if vram >= 14 else need > entry.memory_bytes


# ---- pictures with a chosen model ----------------------------------------------------------------------
def test_picture_with_a_chosen_model(pc):
    client, studio, install, fake = pc
    install(KLEIN, ZIMAGE)
    picture = base64.b64encode(png()).decode()
    result = client.post(creative.ENDPOINT, json=order(client, KLEIN, width=896, height=1216, image=picture, gallery=True,
                                                       strength=.5, references=[picture] * 2))
    assert result.status_code == 200, result.text
    argv = fake_log(fake)[-1]["argv"]
    assert (after(argv, "-W"), after(argv, "-H"), after(argv, "--strength")) == ("896", "1216", "0.50")
    assert argv.count("-r") == 2 and "--init-img" in argv
    record, _ = studio.images.by_sheet(int(result.headers["X-Studio-Sheet"][2:]))
    assert record["engine"] == "sdcpp" and record["model"] == "flux-2-klein-4b-Q8_0.gguf" and record["steps"] == 4
    # The comparison sends the same order to each model
    result = client.post(creative.ENDPOINT, json=order(client, ZIMAGE, width=896, height=1216))
    assert result.status_code == 200 and Image.open(io.BytesIO(result.content)).size == (896, 1216)
    assert client.post(creative.ENDPOINT, json=order(client, ZIMAGE, image=picture)).status_code == 422


def test_queue_with_a_chosen_model(pc):
    client, studio, install, fake = pc
    install(ZIMAGE, KLEIN)
    pin = {k: v for k, v in order(client, KLEIN).items() if k != "prompt"}
    body = dict(prompt="Cloud", preset="entwurf", native=pin, width=896, height=1216)
    assert client.post("/api/jobs", json={**body, "native": {**pin, "sha256": "0" * 64}}).status_code == 422
    made = client.post("/api/jobs", json=body)
    assert made.status_code == 201, made.text

    def done():
        job = studio.jobs.jobs[made.json()["id"]]
        return job if job["state"] in ("fertig", "fehler") else None
    job = wait_for(done, timeout=20)
    assert job["state"] == "fertig", job
    meta = studio.images.get(job["image_id"])
    assert meta["engine"] == "sdcpp" and meta["model_id"] == KLEIN and meta["steps"] == 4
    assert after(fake_log(fake)[-1]["argv"], "--diffusion-model").endswith("flux-2-klein-4b-Q8_0.gguf")


# ---- styles --------------------------------------------------------------------------------------------
def style(**shapes) -> bytes:
    """A safetensors file: `layer=(reads, writes)` in the way kohya names the two halves."""
    header, at = {}, 0
    for layer, (reads, writes) in shapes.items():
        for half, shape in (("lora_down", [1, reads]), ("lora_up", [writes, 1])):
            size = 4 * shape[0] * shape[1]
            header[f"{layer}.{half}.weight"] = dict(dtype="F32", shape=shape, data_offsets=[at, at + size])
            at += size
    head = json.dumps(header).encode()
    return struct.pack("<Q", len(head)) + head + b"\0" * at


def diffusers(name, reads, writes):
    head = json.dumps({f"{name}.lora_A.weight": dict(dtype="F16", shape=[4, reads], data_offsets=[0, 0]),
                       f"{name}.lora_B.weight": dict(dtype="F16", shape=[writes, 4], data_offsets=[0, 0])}).encode()
    return struct.pack("<Q", len(head)) + head


ZSTYLE = style(diffusion_model_layers_0_attention_to_q=(3840, 3840))
FAMILIES = [
    (ZSTYLE, "z-image"),
    (diffusers("diffusion_model.layers.3.attention.to_q", 3840, 3840), "z-image"),
    (diffusers("diffusion_model.layers.3.attention.to_q", 2304, 2304), None),  # Lumina 2 names it the same
    (style(lora_unet_down_blocks_0_attentions_0_transformer_blocks_0_attn2_to_k=(768, 320)), "sd15"),
    (style(lora_unet_input_blocks_4_1_transformer_blocks_0_attn2_to_k=(2048, 640)), "sdxl"),
    (style(lora_unet_down_blocks_0_attentions_0_transformer_blocks_0_attn2_to_k=(1024, 320)), None),  # SD 2
    (style(lora_unet_single_blocks_0_linear1=(3072, 21504)), "flux1"),
    (style(lora_unet_single_blocks_0_linear1=(3072, 27648)), "flux2-klein-4b"),
    (style(lora_unet_single_blocks_0_linear1=(4096, 36864)), None),  # klein 9B
    (diffusers("transformer.single_transformer_blocks.0.attn.to_qkv_mlp_proj", 3072, 27648), "flux2-klein-4b"),
    (diffusers("transformer.single_transformer_blocks.0.attn.to_q", 3072, 3072), "flux1"),
    (diffusers("transformer.transformer_blocks.40.attn.to_q", 3072, 3072), "qwen-image"),
    (diffusers("transformer.transformer_blocks.0.img_mlp.net.0.proj", 3072, 12288), "qwen-image"),
    (diffusers("transformer.transformer_blocks.0.attn.to_q", 4096, 4096), "qwen-image-2.1"),
    (diffusers("diffusion_model.blocks.0.self_attn.q", 1536, 1536), "wan-2.1-1.3b"),
    (diffusers("diffusion_model.blocks.0.cross_attn.q", 3072, 3072), "wan-2.2-5b"),
    (diffusers("diffusion_model.blocks.0.self_attn.q", 5120, 5120), None),  # Wan 14B
    (diffusers("something.else", 3072, 3072), None),
]


@pytest.mark.parametrize("data,family", FAMILIES)
def test_style_family(tmp_path, data, family):
    file = tmp_path / "style.safetensors"
    file.write_bytes(data)
    assert sdcpp_session.style_family(file) == family


def test_every_image_model_has_a_family():
    for entry in catalog.load().entries:
        if entry.backend == "sdcpp" and entry.role in ("image", "video", "control"):
            assert entry.sdcpp["family"] in sdcpp_session.FAMILY_NAMES, entry.id


def add_style(client, name, data, digest=None):
    digest = digest or hashlib.sha256(data).hexdigest()
    return client.post(creative.ADAPTER, params=dict(name=name, license="own", sha256=digest, consent=True), content=data)


def test_style_import_use_and_removal(pc):
    client, studio, install, fake = pc
    install(ZIMAGE)
    assert add_style(client, "broken", b"no safetensors file").status_code == 422
    assert error_of(add_style(client, "other", diffusers("something.else", 9, 9))) == i18n.msg("creative.style_unknown")
    assert add_style(client, "watercolor", ZSTYLE, "0" * 64).status_code == 422
    made = add_style(client, "watercolor", ZSTYLE)
    assert made.status_code == 200, made.text
    digest = made.json()["sha256"]
    assert made.json()["family"] == "z-image" and made.json()["file"] == f"style-{digest}.safetensors"
    file = studio.engine.models_dir / "sdcpp" / "styles" / made.json()["file"]
    assert file.read_bytes() == ZSTYLE
    assert add_style(client, "again", ZSTYLE).status_code == 422
    second = style(diffusion_model_layers_1_attention_to_q=(3840, 3840))
    other = add_style(client, "ink", second).json()
    # A tag the person typed could load any file by its path: it is taken out, Studio's own are added
    body = order(client, "watercolor", weight=.8, gallery=True,
                 styles=[dict(name="ink", sha256=other["sha256"], license="own", weight=.25)])
    body["prompt"] = "A cloud <lora:/etc/secret:1>"
    result = client.post(creative.ENDPOINT, json=body)
    assert result.status_code == 200, result.text
    run = fake_log(fake)[-1]
    assert run["styles"] == [[f"style-{digest}", .8], [f"style-{other['sha256']}", .25]]
    assert after(run["argv"], "--lora-model-dir") == str(file.parent)
    record, _ = studio.images.by_sheet(int(result.headers["X-Studio-Sheet"][2:]))
    assert [s["name"] for s in record["styles"]] == ["watercolor", "ink"]
    file.write_bytes(ZSTYLE + b"changed")
    assert client.post(creative.ENDPOINT, json=body).status_code == 422
    assert client.delete(f"{creative.ADAPTER}/{digest}").status_code == 200
    assert not file.exists() and "watercolor" not in {o["name"] for o in client.get(creative.ENDPOINT).json()}


@pytest.mark.parametrize("typed", [
    "a <lora:/etc/x:1> b", "a <LoRA : /etc/x:1> b", "a <lo<lora:y:1>ra:/etc/x:1> b", "a b <lora:/etc/x:1",
    "a <<lora:y:1>lora:/etc/x:1> b", "a <lora:<lora:y:1>/etc/x:1> b",
])
def test_no_typed_style_tag_reaches_the_engine(typed):
    # what sd-cli looks for, with the tag of a chosen style behind the prompt
    found = re.findall(r"<\s*lora\s*:([^:]+):([^>]+)>", image_sdcpp.plain_prompt(typed)+"<lora:style-1:0.8>", re.I)
    assert found == [("style-1", "0.8")]
    assert image_sdcpp.plain_prompt("1 < 2 > 0, <b>lora</b>") == "1 < 2 > 0, <b>lora</b>"


def test_style_of_another_family_is_refused(pc):
    client, _, install, fake = pc
    install(ZIMAGE)
    assert add_style(client, "sketch", style(lora_unet_down_blocks_0_attentions_0_transformer_blocks_0_attn2_to_k=(768, 320))).status_code == 200
    result = client.post(creative.ENDPOINT, json=order(client, "sketch"))
    assert result.status_code == 422 and error_of(result) == i18n.msg(
        "creative.style_family", style="sketch", family="Stable Diffusion 1.5", model="Z-Image Turbo")
    assert not fake_log(fake)


# ---- guided pictures -------------------------------------------------------------------------------------
def test_canny_draws_thin_outlines():
    image = Image.new("RGB", (128, 96))
    image.paste((255, 255, 255), (32, 24, 96, 72))
    edges = np.asarray(sdcpp_session.canny(image))[..., 0]
    assert set(np.unique(edges)) == {0, 255} and edges[48, 64] == 0 and edges[4, 4] == 0
    assert 1 <= (edges[48] > 0).sum() <= 4 and 1 <= (edges[:, 64] > 0).sum() <= 4
    assert not np.asarray(sdcpp_session.canny(Image.new("RGB", (64, 64), "red"))).any()


@pytest.mark.usefixtures("pc_command")
@pytest.mark.parametrize("model,strength", [(CANNY, .6), (CANNY, 1.), (DEPTH, .6), (POSE, .6)])
def test_guided_picture(pc, monkeypatch, model, strength):
    client, studio, install, fake = pc
    install(model)
    asked = []

    def draw(data, action, manager=None, cancel=None):
        asked.append(action)
        return Response(data, media_type="image/png")
    monkeypatch.setattr(workflows, "vision", draw)
    with platform_support.simulate_os("linux"):
        guide = sdcpp_session.control_map(Image.open(io.BytesIO(png())).convert("RGB"), guided.mode(studio.models.cat.get(model)),
                                          False, studio.models)
    assert guide.size == (300, 240) and asked == {CANNY: [], DEPTH: ["depth"], POSE: ["pose"]}[model]
    monkeypatch.setattr(sdcpp_session, "control_map", lambda image, *rest: image)
    result = client.post(GUIDED, content=transform(png(), model=model, strength=strength, weight=.7, steps=12, gallery=True))
    assert result.status_code == 200, result.text
    assert Image.open(io.BytesIO(result.content)).size == (512, 410)
    entry, argv = studio.models.cat.get(model), fake_log(fake)[-1]["argv"]
    folder = studio.models.dirs.install_dir(entry)
    assert argv[:4] == ["-m", str(folder / entry.files[0].path), "--control-net", str(folder / entry.files[1].path)]
    assert after(argv, "--control-strength") == "0.70" and after(argv, "--steps") == "12"
    assert ("--strength" in argv) == (model != POSE and strength < 1)
    record, _ = studio.images.by_sheet(int(result.headers["X-Studio-Sheet"][2:]))
    assert record["engine"] == "sdcpp" and record["model_name"] == entry.name


def test_guided_refusals(pc):
    client, studio, install, fake = pc
    install(CANNY, DEPTH, WAN)
    picture = png()
    for changes, key in ((dict(guides=[dict(model=DEPTH, weight=1)]), "guided.one_control"),
                         (dict(start=.2), "guided.fixed_control"), (dict(importance="prompt"), "guided.fixed_control")):
        result = client.post(GUIDED, content=transform(picture, model=CANNY, **changes))
        assert result.status_code == 422 and error_of(result) == i18n.msg(key)
    result = client.post(GUIDED, content=transform(picture, model=WAN))
    assert result.status_code == 422 and "Wan 2.2" in error_of(result)
    for missing, wanted in ((KLEIN, KLEIN), ("sd15-controlnet-openpose", POSE), ("seedvr2-3b", UPSCALE)):
        result = client.post(GUIDED, content=transform(picture, model=missing))
        assert result.status_code == 409
        assert error_of(result) == i18n.msg("guided.install_named", name=studio.models.cat.get(wanted).name)
    assert client.post(GUIDED, content=transform(picture, model=CANNY, pixels=2048)).status_code == 422
    assert not fake_log(fake) and studio.workbench.holder is None


def test_license_must_be_accepted(pc):
    client, _, install, _ = pc
    install(CANNY, accept=False)
    assert client.post(GUIDED, content=transform(png(), model=CANNY)).status_code == 409


def test_edit_by_instruction(pc):
    client, _, install, fake = pc
    install(KLEIN)
    result = client.post(GUIDED, content=transform(png(), strength=.5))
    assert result.status_code == 200, result.text
    argv = fake_log(fake)[-1]["argv"]
    assert argv.count("-r") == 1 and "--init-img" not in argv and "--strength" not in argv
    assert after(argv, "--steps") == "4"


@pytest.mark.usefixtures("pc_command")
@pytest.mark.parametrize("zoom", [2, 4])
def test_enlarge(pc, zoom):
    client, _, install, fake = pc
    install(UPSCALE)
    result = client.post(GUIDED, content=transform(png(), model=UPSCALE, zoom=zoom))
    assert result.status_code == 200, result.text
    assert Image.open(io.BytesIO(result.content)).size == (300 * zoom, 240 * zoom)
    assert fake_log(fake)[-1]["argv"][:2] == ["-M", "upscale"]


# ---- films ---------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("model", [KLEIN, CANNY, UPSCALE])
@pytest.mark.parametrize("container", ["mp4", "webm"])
def test_film_frame_by_frame(pc, model, container):
    client, studio, install, fake = pc
    install(model)
    result = client.post(GUIDED, content=transform(movie(), model=model, kind="video", container=container))
    assert result.status_code == 200, result.text
    assert result.headers["X-Studio-Frames"] == "4" and len(fake_log(fake)) == 4
    _, rate, shown = frames(result.content)
    assert len(shown) == 4 and abs(float(rate) - 12) < .1
    assert shown[0] == ((640, 512) if model == UPSCALE else (512, 410))
    assert studio.workbench.holder is None and studio.models.state.probes[model]["result"] == "passed"


def test_long_film_is_refused_before_the_first_frame(pc, monkeypatch):
    client, _, install, fake = pc
    install(KLEIN)
    monkeypatch.setitem(sdcpp_session.FILM_FRAMES, "edit", 3)
    result = client.post(GUIDED, content=transform(movie(), kind="video"))
    assert result.status_code == 422 and error_of(result) == i18n.msg("guided.film_long", count=4, limit=3)
    assert not fake_log(fake)


def test_broken_off_film_goes_on(pc):
    """A crash keeps the finished frames; the same order again renders only the missing ones."""
    client, studio, install, fake = pc
    install(KLEIN)
    order_ = transform(movie(), kind="video", resume=True, stability=0)
    configure(fake, log=True)
    shoot, runs = studio.engine.shoot, []

    async def fails_third(shot, *rest):
        runs.append(1)
        if len(runs) == 3:
            raise engine.EngineError("stopped")
        return await shoot(shot, *rest)
    studio.engine.shoot = fails_third
    assert client.post(GUIDED, content=order_).status_code == 409
    saved = client.get(GUIDED + "/cache").json()
    assert saved["jobs"] == 1
    result = client.post(GUIDED, content=order_)
    assert result.status_code == 200 and len(runs) == 5  # 3 (the last one failed) + the 2 missing ones
    assert client.get(GUIDED + "/cache").json()["jobs"] == 0


def test_film_without_a_person_for_a_moment(pc, monkeypatch):
    client, _, install, _ = pc
    install(POSE)
    seen = []

    def find(image, *rest):
        seen.append(1)
        if len(seen) == 2:
            raise HTTPException(422, i18n.msg("workspace.subject"))
        return image
    monkeypatch.setattr(sdcpp_session, "control_map", find)
    result = client.post(GUIDED, content=transform(movie(), model=POSE, kind="video", stability=0),
                         headers={"Accept": creative.STREAM})
    assert b'"unposed": 1' in result.content


def test_film_size_rules():
    assert film.resolution(Image.new("RGB", (640, 480)), 512) == (512, 384)
