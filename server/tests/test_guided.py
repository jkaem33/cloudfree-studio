import asyncio
import hashlib
import io
import json
import wave
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image, ImageOps

from studio_server import audio_tools, catalog, creative, engine, film, guided, hub, singer

pytestmark = pytest.mark.usefixtures("on_mac")  # MLX and Draw Things; the PC path has its own tests

CANNY = "sd15-controlnet-canny"
TOKI = "diffsinger-toki-1.5"
FLUX = "flux-2-klein-4b-q8p-drawthings"
PATH = guided.ENDPOINT
SONG = {"model": TOKI, "tempo": 120, "lyrics": "sa ku ra", "notes": [60, 62, 0, 64], "consent": True}


def payload(content, **changes):
    header = json.dumps(dict({"model": CANNY, "kind": "image", "prompt": "blue", "consent": True},
                             **changes)).encode()
    return len(header).to_bytes(4, "little")+header+content


def setup(client, monkeypatch, model):
    studio = client.app.state.studio
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    monkeypatch.setattr(creative.shutil, "disk_usage", lambda path: SimpleNamespace(free=100*1024**3))
    manager = studio.models
    entry = manager.cat.get(model)
    root = manager.dirs.install_dir(entry)
    root.mkdir(exist_ok=True, parents=True)
    entry = replace(entry, files=tuple(replace(p, sha256=hashlib.sha256(p.path.encode()).hexdigest())
                                       for p in entry.files))
    monkeypatch.setattr(manager, "cat", replace(manager.cat, entries=tuple(
        entry if e.id == entry.id else e for e in manager.cat.entries)))
    for part in entry.files:
        (root/part.path).write_bytes(part.path.encode())
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id == model)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    return studio, root


@pytest.mark.parametrize("model", [CANNY, "sd15-controlnet-tile", "sd15-controlnet-ip2p", FLUX])
def test_transform_pinned(client, monkeypatch, model):
    studio, root = setup(client, monkeypatch, model)
    source = io.BytesIO()
    Image.new("RGB", (300, 240), "blue").save(source, "PNG")

    async def simulate(argv, folder, output, *args):
        assert not engine.offline_violation(argv)
        assert argv[argv.index("--models-dir")+1] != str(root)
        assert (folder/"prompt.txt").read_text() == "blue"
        if model != FLUX:
            ctrl, = json.loads(argv[argv.index("--config-json")+1])["controls"]
            mode = model.rsplit("-", 1)[1]
            assert ctrl["inputOverride"] == mode and ctrl["file"] == f"controlnet_{mode}_1.x_v1.1_f16.ckpt"
            assert ctrl["weight"] == .7 and ctrl["guidanceStart"] == .1 and ctrl["guidanceEnd"] == .8
        else:
            assert "--config-json" not in argv and argv[argv.index("--steps")+1] == "4"
        with Image.open(folder/"guide.png") as img:
            ImageOps.invert(img).save(output)
        return 1, output

    monkeypatch.setattr(studio.engine, "_run", simulate)
    data = payload(source.getvalue(), model=model, weight=.7, start=.1, end=.8)
    response = client.post(PATH, content=data)
    assert response.status_code == 200, response.text[:200]
    assert response.headers["X-Studio-Frames"] == "1"
    with Image.open(io.BytesIO(response.content)) as img:
        assert img.size == (512, 410) and img.getpixel((256, 200)) == (255, 255, 0)
    assert not studio.workbench.holder
    part = studio.models.cat.get(model).files[-1]
    (root/part.path).write_bytes(b"changed")
    assert client.post(PATH, content=data).status_code == 422
    assert not studio.workbench.holder


def test_rejects_bad_inputs_and_unapproved_models(client, monkeypatch):
    studio, _ = setup(client, monkeypatch, CANNY)
    for data in [b"{}", b"\xff"*5, payload(b"bad"), payload(b"x", consent=False), payload(b"x", start=1),
                 payload(b"x", end=.1, start=.2), payload(b"x", weight=200), payload(b"x", url="remote")]:
        assert client.post(PATH, content=data).status_code == 422
        assert not studio.workbench.holder
    monkeypatch.setattr(studio.models.state, "license_accepted", lambda e: False)
    assert client.post(PATH, content=payload(b"bad")).status_code == 409
    response = client.post(PATH, content=payload(b"bad"), headers={"accept": "application/x-studio-render"})
    assert json.loads(response.content.splitlines()[-1])["error"]
    assert not studio.workbench.holder


def test_a_preview_by_a_video_model_needs_the_video_tool(client, monkeypatch):
    allowed = {"image"}
    monkeypatch.setattr(guided.enterprise, "tool_allowed", lambda name: name in allowed)
    preview = payload(b"x", model="wan-2.2-ti2v-5b", kind="preview")
    assert client.post(PATH, content=preview).status_code == 403
    assert client.post(PATH, content=payload(b"x")).status_code != 403
    allowed.add("video")
    assert client.post(PATH, content=preview).status_code != 403


def test_motion_compensation_and_cuts():
    image = Image.new("RGB", (256, 256), "black")
    painted = Image.new("RGB", image.size, "blue")
    assert film.motion(image, ImageOps.invert(image), painted) is None
    match = film.motion(image, image, painted)
    assert film.blend(image, match, 1).getpixel((0, 0)) == (0, 0, 255)
    assert film.blend(image, match, 0) is image


@pytest.mark.parametrize("container", ["mp4", "webm"])
def test_movie_visits_every_frame_and_preserves_audio(client, monkeypatch, tmp_path, container):
    import av
    studio, _ = setup(client, monkeypatch, CANNY)
    path = tmp_path/"source.mp4"
    with av.open(str(path), "w") as out:
        v = out.add_stream("mpeg4", rate=10)
        v.cctx.width, v.cctx.height = 192, 128
        a = out.add_stream("aac", rate=48000)
        a.cctx.layout = "stereo"
        for i in range(6):
            frame = av.VideoFrame.from_image(Image.new("RGB", (192, 128), (30*i, 0, 20)))
            frame.pts = i
            out.mux(v.encode(frame))
            sound = np.sin(np.arange(4800)*.05).astype('float32')
            audio = av.AudioFrame.from_ndarray(np.stack([sound, sound]), format="fltp", layout="stereo")
            audio.sample_rate, audio.pts = 48000, i*4800
            out.mux(a.encode(audio))
        out.mux(v.encode())
        out.mux(a.encode())
    colors = []

    async def simulate(argv, folder, output, *args):
        with Image.open(folder/"guide.png") as img:
            colors.append(img.getpixel((200, 125))[0])
            ImageOps.invert(img).save(output)

    monkeypatch.setattr(studio.engine, "_run", simulate)
    preview = client.post(PATH, content=payload(path.read_bytes(), kind="preview"),
                          headers={"accept": "application/x-studio-render"})
    assert not studio.workbench.holder
    header, data = preview.content.split(b"\x89PNG", 1)
    final = json.loads(header.splitlines()[-1])
    assert final["frames"] == 1 and final["size"] == len(data)+4 and len(colors) == 1
    colors.clear()
    response = client.post(PATH, content=payload(path.read_bytes(), kind="video", stability=.35, container=container))
    assert response.status_code == 200, response.text[:150]
    assert len(colors) == len(set(colors)) == 6 and response.headers["X-Studio-Frames"] == "6"
    with av.open(io.BytesIO(response.content)) as clip:
        assert len(clip.streams.audio) == 1
        assert abs(clip.duration-600000) < 40000
        assert len(list(clip.decode(video=0))) == 6
    with av.open(io.BytesIO(response.content)) as clip:
        assert any(np.max(f.to_ndarray()) > .1 for f in clip.decode(audio=0))
    cancel = asyncio.Event()
    cancel.set()
    with pytest.raises(InterruptedError):
        asyncio.run(film.transform(path, tmp_path/"cancel.mp4", 512, .5, simulate, None, cancel))


def test_singing_score_phrase_boundaries_and_timing():
    body = audio_tools.Song(**SONG).model_dump()
    result = singer.score(body)
    assert result["tokens"].tolist() == [[21, 4, 15, 25, 3, 20, 4]]
    assert result["durations"].sum() == result["f0"].size == round(44100/512)
    assert result["f0"][0, 50] == 0
    body.update(notes=[64, 0]*32, lyrics="ra", swing=True)
    chunks = []

    class Acoustic:
        def get_inputs(self):
            return [SimpleNamespace(name="noise")]

        def run(self, _, data):
            frames = data["f0"].size
            assert data["noise"].shape == (1, 1, 128, frames)
            assert data["durations"].sum() == frames
            chunks.append(frames)
            return [np.zeros((1, frames, 128), dtype=np.float32)]

    class Vocoder:
        def run(self, _, data):
            return [np.ones(data["f0"].size*512, dtype=np.float32)]

    wav = singer.render(body, Acoustic(), Vocoder())
    assert len(chunks) > 1
    with wave.open(io.BytesIO(wav), "rb") as f:
        assert f.getframerate() == 44100
        assert f.getnframes() == 16*44100
        samples = np.frombuffer(f.readframes(f.getnframes()), dtype="<i2")
        assert samples[5000] > 0 and samples[19000] == 0


def test_song_api_consent_and_validation(client, monkeypatch):
    path = "/api/workspace/audio/sing"
    studio, _ = setup(client, monkeypatch, TOKI)

    async def execute(request, action, files, data, count):
        assert action == "singing"
        assert json.loads(data)["digests"] == [hashlib.sha256(p.read_bytes()).hexdigest() for p in files]
        return b"RIFF1234WAVE"+bytes(80)

    monkeypatch.setattr(audio_tools, "execute", execute)
    assert client.post(path, json=SONG).status_code == 200
    for changes in [dict(consent=False), dict(notes=[0]), dict(notes=[125]), dict(lyrics="sa ku"),
                    dict(lyrics="-"), dict(lyrics="abc"), dict(model=CANNY), dict(tempo=0)]:
        assert client.post(path, json={**SONG, **changes}).status_code == 422
    monkeypatch.setattr(studio.models.state, "license_accepted", lambda e: False)
    assert client.post(path, json=SONG).status_code == 409
    assert not studio.workbench.holder


def test_singer_hub_requires_pinned_pair(client, monkeypatch):
    singer = catalog.load().get(TOKI)
    info = {"sha": "c"*40, "cardData": {"license": "cc-by-nc-sa-4.0"},
            "siblings": [{"rfilename": part.url.split("/"+singer.raw["source"]["revision"]+"/")[1],
                          "size": part.size, "lfs": {"sha256": part.sha256}} for part in singer.files]}
    monkeypatch.setattr(hub, "fetch", lambda *a, **k: info)
    model, = hub.search("demo/toki", "auto", metadata=info)["files"]
    assert model.entry(catalog.load()).role == "singing"
    body = model.model_dump()
    assert client.post("/api/models/hub/register", json=body).status_code == 200
    info["siblings"][0]["lfs"]["sha256"] = "0"*64
    assert client.post("/api/models/hub/register", json=body).status_code == 409
    assert hub.search("demo/toki", "auto", metadata=info)["files"] == []


def test_multi_control_validates_all_components(client, monkeypatch):
    models = [CANNY, "sd15-controlnet-tile", "sd15-controlnet-depth"]
    for model in models:
        studio, root = setup(client, monkeypatch, model)
    monkeypatch.setattr(studio.models, "entry_verified", lambda e: e.id in models)
    source = io.BytesIO()
    Image.new("RGB", (192, 128), "red").save(source, "PNG")
    guides = [dict(model=m, weight=.4, start=.15, end=.6) for m in models[1:]]

    async def simulate(argv, folder, output, *args):
        assert not engine.offline_violation(argv)
        config = json.loads(argv[argv.index("--config-json")+1])
        assert [c["inputOverride"] for c in config["controls"]] == ["canny", "tile", "depth"]
        assert config["controls"][1]["weight"] == .4
        assert (folder/"image-models"/"depth_anything_v2.0_f16.ckpt").exists()
        with Image.open(folder/"guide.png") as img:
            img.save(output)
    monkeypatch.setattr(studio.engine, "_run", simulate)
    data = payload(source.getvalue(), guides=guides)
    assert client.post(PATH, content=data).status_code == 200
    assert client.post(PATH, content=payload(source.getvalue(), guides=guides*2)).status_code == 422
    assert client.post(PATH, content=payload(source.getvalue(), guides=[guides[0]]*2)).status_code == 422
    assert client.post(PATH, content=payload(source.getvalue(), guides=[dict(model=FLUX, weight=1)])).status_code == 409
    (root/"depth_anything_v2.0_f16.ckpt").write_bytes(b"corrupt")
    assert client.post(PATH, content=data).status_code == 422
    monkeypatch.setattr(studio.models.state, "license_accepted", lambda e: e.id == CANNY)
    assert client.post(PATH, content=data).status_code == 409


@pytest.mark.parametrize("kind", ["lineart", "openpose", "seedvr2-3b"])
def test_input_adapter(client, monkeypatch, kind):
    restore = kind == "seedvr2-3b"
    model = kind if restore else "sd15-controlnet-"+kind
    studio, _ = setup(client, monkeypatch, model)
    source = io.BytesIO()
    Image.new("RGB", (256, 256), "white").save(source, "PNG")

    async def simulate(argv, folder, output, *args):
        if restore:
            assert argv[argv.index("--steps")+1] == "1"
        else:
            spec, = json.loads((folder/"image-models"/"custom_controlnet.json").read_text())
            assert spec["modifier"] == "tile" and (folder/"image-models"/spec["file"]).is_file()
            ctrl, = json.loads(argv[argv.index("--config-json")+1])["controls"]
            assert ctrl["file"] == spec["file"]
        with Image.open(folder/"guide.png") as img:
            assert img.getpixel((0, 0)) == ((0, 0, 0) if kind == "lineart" else (255, 255, 255))
            img.save(output)
    monkeypatch.setattr(studio.engine, "_run", simulate)
    data = payload(source.getvalue(), model=model, prepared=not restore, pixels=1536 if restore else 512)
    response = client.post(PATH, content=data)
    assert response.status_code == 200
    assert Image.open(io.BytesIO(response.content)).width == (1536 if restore else 512)


def test_control_metadata_pins_and_substitution():
    entry = catalog.load().get("sd15-controlnet-depth")
    part = entry.files[-1]
    row = {"rfilename": part.path, "lfs": {"sha256": part.sha256}, "size": part.size}
    info = {"sha": "a"*40, "cardData": {"license": "openrail"}, "siblings": [row]}
    hit, = hub.search("demo/test", "auto", metadata=info)["files"]
    resolved = hit.entry(catalog.load())
    assert resolved.files[:-1] == entry.files[:-1] and resolved.license == entry.license
    assert resolved.files[-1].url.endswith("/"+info["sha"]+"/"+part.path)
    row["lfs"]["sha256"] = "b"*64
    assert not hub.search("demo/test", "auto", metadata=info)["files"]


@pytest.mark.parametrize("links", [True, False])
def test_local_sha_import(client, monkeypatch, links):
    if not links:
        import errno

        def unsupported(*_):
            raise OSError(errno.ENOTSUP, "no hard links")

        monkeypatch.setattr("studio_server.models.os.link", unsupported)
    manager = client.app.state.studio.models
    data = b"fixture-data"
    model = hub.Artifact(repo="testing/local", revision="f"*40, license="TEST", size=len(data),
                         sha256=hashlib.sha256(data).hexdigest(), filename="tiny.gguf")
    uid = hub.register_model(manager, model)
    assert manager.entry_view(manager.cat.get(uid))["can_import"]
    path = "/api/models/import/"+uid+"/0"
    target = manager.dirs.install_dir(manager.cat.get(uid))/"model.gguf"
    assert client.post(path, content=data).status_code == 409
    manager.accept_license(uid)
    assert client.post(path, content=data[:-1]).status_code == 422
    assert client.post(path, content=b"x"*len(data)).status_code == 422
    assert not target.exists()
    monkeypatch.setattr(manager, "verify", lambda key: {"id": key})
    result = client.post(path, content=data)
    assert result.status_code == 200, result.text
    assert target.read_bytes() == data
    assert client.post(path, content=data).status_code == 422
    assert client.post(path[:-1]+"1", content=data).status_code == 422


def test_vits_score_time_pitch_and_silence():
    from studio_server.audio_worker import perform_score
    rate = 22050
    calls = []

    def generate(text, speed):
        calls.append(text)
        return SimpleNamespace(sample_rate=rate, samples=np.sin(np.arange(rate//3)*2*np.pi*200/rate))
    body = audio_tools.Song(**dict(SONG, lyrics="ja ja yes", notes=[69, 69, 0, 69], vibrato=0, breath=-60)).model_dump()
    result = perform_score(SimpleNamespace(sample_rate=rate, generate=generate), body)
    assert calls == ["ja", "yes"]
    with wave.open(io.BytesIO(result)) as sound:
        assert sound.getframerate() == rate and sound.getnframes() == rate
        samples = np.frombuffer(sound.readframes(rate), "<i2")
        assert not np.any(samples[rate//2+1:rate*3//4-1])
        spectrum = np.abs(np.fft.rfft(samples[500:5000], n=rate))
        assert abs(spectrum.argmax()-440) <= 3


def test_cache_safety(tmp_path):
    source = Image.new("RGB", (64, 64), "green")
    film.checkpoint(tmp_path, 0, source)
    assert film.cached_frame(tmp_path, 0, source) == source
    assert film.cached_frame(tmp_path, 0, Image.new("RGB", (128, 128))) is None
    (tmp_path/"0.png").write_bytes(b"short")
    assert film.cached_frame(tmp_path, 0, source) is None


@pytest.mark.parametrize("audio,wan", [(True, False), (False, False), (False, True)])
def test_temporal_multisegment(client, monkeypatch, tmp_path, audio, wan):
    import av
    import shutil
    model = "wan-2.2-ti2v-5b" if wan else "minimax-h3-ref2va"
    studio, _ = setup(client, monkeypatch, model)
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *args: None)
    path = tmp_path/"movie.mp4"
    with av.open(str(path), "w") as out:
        track = out.add_stream("mpeg4", rate=24)
        track.cctx.width, track.cctx.height = 192, 128
        sound = out.add_stream("aac", rate=48000)
        sound.cctx.layout = "stereo"
        for i in range(52):
            frame = av.VideoFrame.from_image(Image.new("RGB", (192, 128), (i*4, 20, 40)))
            frame.pts = i
            out.mux(track.encode(frame))
            signal = np.sin(np.arange(2000)*.05).astype('float32')
            item = av.AudioFrame.from_ndarray(np.stack([signal, signal]), format="fltp", layout="stereo")
            item.sample_rate, item.pts = 48000, i*2000
            out.mux(sound.encode(item))
        out.mux(track.encode())
        out.mux(sound.encode())
    calls = []

    async def fake(argv, folder, output, *args):
        from studio_server import temporal
        assert not engine.offline_violation(argv)
        assert ("--audio" in argv) == audio and ("--video" in argv) == (not audio and not wan)
        if wan:
            assert argv[argv.index("--strength")+1] == "0.75"
            assert (argv[argv.index("--width")+1], argv[argv.index("--height")+1]) == ("832", "576")
            assert argv[argv.index("--cfg")+1] == "5"
            assert (folder/"prompt.txt").read_text() == "blue"
        else:
            assert (folder/"image-models"/"custom.json").is_file()
        count = int(argv[argv.index("--frames")+1])
        calls.append(count)
        if len(calls) == 2:
            raise ValueError
        if audio or wan:
            with Image.open(folder/("anchor.png" if wan else "portrait.png")) as img:
                temporal.write_input(folder, [(img, 0)], count, None)
        shutil.copyfile(folder/"reference.mp4", output)

    monkeypatch.setattr(studio.engine, "_run", fake)
    data = payload(path.read_bytes(), model=model, kind="video", resume=True, audio_guide=audio, **({"pixels": 832} if wan else {}))
    hw = studio.models.hw
    monkeypatch.setattr(hw, "ram_bytes", 32*1024**3)
    if wan:
        for extra in [dict(audio_guide=True), dict(pixels=1024), dict(pixels=768), dict(kind="image")]:
            invalid = payload(path.read_bytes(), model=model, **({"kind": "video"} | extra))
            assert client.post(PATH, content=invalid).status_code == 422
    else:
        assert client.post(PATH, content=payload(path.read_bytes(), model=model, kind="video", pixels=832)).status_code == 422
        assert client.post(PATH, content=data).status_code == 409
        monkeypatch.setattr(hw, "ram_bytes", 128*1024**3)
        monkeypatch.setattr(studio.betrieb, "memory", {"available": 80*1024**3})
    assert not calls
    assert client.post(PATH, content=data).status_code == 422
    result = client.post(PATH, content=data)
    assert result.status_code == 200, result.text[:130]
    assert calls == ([17]*5 if wan else [39, 22, 22])
    with av.open(io.BytesIO(result.content)) as clip:
        assert len(clip.streams.audio) == 1
        assert len(list(clip.decode(video=0))) == 52
    assert client.delete(PATH+"/cache").status_code == 200


def test_mlx_cache_invalidates_and_releases(tmp_path, monkeypatch):
    from studio_server.llm import MlxBackend, LLMService
    a, b = tmp_path/"a", tmp_path/"b"
    for folder in (a, b):
        folder.mkdir()
        (folder/"test").write_text("1")
    unloaded = []
    monkeypatch.setattr(MlxBackend, "unload", lambda self: unloaded.append(self.model_dir))

    async def run():
        service = LLMService(MlxBackend(a))
        service.resources = SimpleNamespace(on_battery=False, memory={"available": 20*1024**3})
        try:
            first = service.backend
            service._set("ready")
            await service.set_backend(MlxBackend(b))
            assert service._warm[0] is first
            service._set("ready")
            await service.set_backend(MlxBackend(a))
            assert service.backend is first and service.loaded
            (b/"test").write_text("changed")
            await service.set_backend(MlxBackend(b))
            assert not service.loaded
            await service.unload("bild")
            await service._run(lambda: None)
            assert service._warm is None and set(unloaded) == {a, b}
        finally:
            service.shutdown()
    asyncio.run(run())
