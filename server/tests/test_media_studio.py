"""Contract tests with artificial waveforms, a fake tracker and no model weights."""
import asyncio
import io
import json
import struct
import sys
import wave
import zipfile
from dataclasses import replace
from fractions import Fraction
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from studio_server import audio_tools, catalog, compatibility, guided, lipsync, native_media, resident_worker, song_worker

pytestmark = pytest.mark.usefixtures("on_mac")  # MLX and Draw Things; the PC path has its own tests

ACE = "ace-step-1.5-turbo"
LIP = "wav2lip-96"
SR = "realesrgan"
SONG = dict(model=ACE, mode="song", caption="Jazz", lyrics="Komm mit", language="de", seconds=12, bpm=90, seed=3, consent=True)


def test_pinned_packages_have_no_executable_assets():
    cat = catalog.load()
    for eid, count in [(ACE, 12), (LIP, 1)]:
        entry = cat.get(eid)
        assert compatibility.adapter(entry).probe == "package"
        assert entry.bundle == "optional" and entry.license["requires_acceptance"]
        assert len(entry.files) == count
        for part in entry.files:
            assert not part.executable and not part.unpack and len(part.sha256) == 64
            assert len(part.url.split("/resolve/")[1].split("/")[0]) == 40
            assert cat.url_allowed(part.url)


def test_read_only_raw_silence_member(tmp_path):
    p = tmp_path/"silence.zip"
    with zipfile.ZipFile(p, "w") as archive:
        archive.writestr("store/data.pkl", b"never read as code")
        archive.writestr("store/data/0", np.arange(960000, dtype="<f4").tobytes())
    assert song_worker.silence(p)[123, 2] == 30123
    with zipfile.ZipFile(p, "w") as archive:
        archive.writestr("store/data/0", b"too short")
    with pytest.raises(ValueError):
        song_worker.silence(p)


@pytest.mark.parametrize("language,mode", [("en", "solo"), ("de", "song"), ("en", "instrumental")])
def test_stereo_score_and_chunk_boundaries(language, mode):
    prompts, calls = [], []

    def tokenize(text):
        prompts.append(text)
        return [1, 2, 3]

    def load(key):
        def run(**data):
            calls.append(key)
            if key.startswith("text"):
                assert data["input_ids"].shape == (1, 3)
                return dict(hidden_states=np.zeros((1, 3, 1024), np.float32))
            if key.startswith("condition"):
                assert data["refer_audio_acoustic_hidden_states_packed"].shape == (1, 750, 64)
                assert data["src_latents"].shape == (1, 300, 64)
                return dict(encoder_hidden_states=np.zeros((1, 7, 2048)), context_latents=np.zeros((1, 300, 128)))
            if key.startswith("dit"):
                return dict(velocity=data["hidden_states"]*.01)
            waveforms = np.repeat(data["latents"][:, :2], 1920, axis=-1)
            return dict(waveform=waveforms)
        return run

    spec = dict(SONG, language=language, mode=mode, lyrics="" if mode == "instrumental" else "la la")
    silent = np.zeros((750, 64), np.float32)
    raw = song_worker.generate(spec, tokenize, silent, load)
    assert ("[Instrumental]" if mode == "instrumental" else language) in prompts[1]
    assert calls.count("dit_decoder_fp16_v2") == 8
    assert calls.count("vae_decoder") == 2
    assert raw == song_worker.generate(spec, tokenize, silent, load)
    with wave.open(io.BytesIO(raw)) as audio:
        assert (audio.getnchannels(), audio.getframerate(), audio.getnframes()) == (2, 48000, 576000)
        pcm = np.frombuffer(audio.readframes(576000), dtype="<i2")
        assert pcm[0] == pcm[-1] == 0 and np.abs(pcm).max() > 0


def test_composition_consent_and_dispatch(client, monkeypatch):
    path = audio_tools.PREFIX+"compose"
    studio = client.app.state.studio
    assert client.post(path, json=SONG).status_code == 409
    manager = studio.models
    monkeypatch.setattr(type(manager), "platform", property(lambda _: "macos-arm64"))
    monkeypatch.setattr(manager, "entry_verified", lambda e: True)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: False)
    assert client.post(path, json=SONG).status_code == 409
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *args: None)
    # Not offered: with the real files it gave only silence or a hum (song_worker.generate)
    entry = manager.cat.get(ACE)
    assert entry.retired and client.post(path, json=SONG).status_code == 409
    monkeypatch.setitem(vars(entry), "retired", False)
    for extra in [dict(consent=False), dict(language="xx"), dict(seconds=22), dict(lyrics=" "),
                  dict(mode="instrumental"), dict(caption=""), dict(model="piper-thorsten")]:
        assert client.post(path, json=SONG|extra).status_code == 422

    async def execute(request, action, files, data, count):
        assert action == "acestep"
        assert len(json.loads(data)["digests"]) == len(files) == 12
        return b"RIFF1234WAVE"+bytes(44)
    monkeypatch.setattr(audio_tools, "execute", execute)
    assert client.post(path, json=SONG).content.startswith(b"RIFF")
    assert client.post(path, json=SONG|dict(mode="instrumental", lyrics="")).status_code == 200


def test_face_selection_mel_and_local_blending():
    image = Image.new("RGB", (192, 192), "green")
    boxes = [[.2, .2, .2, .4], [.7, .3, .15, .3]]
    track = lipsync.Tracker((.78, .5))
    assert track.update(image, boxes, 0) == tuple(boxes[1])
    assert track.update(image, boxes[:1], .04) is None and track.update(image, [], .08) is None
    mel = lipsync.spectrogram((26000*np.sin(np.arange(32000)*.17)).astype(np.int16))
    assert mel.shape == (80, 177) and mel.min() >= -4 and mel.max() <= 4
    with pytest.raises(ValueError):
        lipsync.spectrogram(np.zeros(128))

    def run(_, inputs):
        assert inputs["source"].shape == (1, 1, 80, 16)
        face = inputs["target"]
        assert face.shape == (1, 6, 96, 96) and not face[:, :3, 48:].any()
        assert face[:, 3:, 48:].any()
        return [np.ones((1, 3, 96, 96))]
    result = lipsync.apply(image, .4, (.1, .1, .8, .8), mel, SimpleNamespace(run=run), .9)
    assert result.getpixel((96, 135))[0] > 170
    assert result.getpixel((96, 30)) == image.getpixel((96, 30))
    assert lipsync.apply(image, 3, (.1, .1, .8, .8), mel, None, 1) == image


@pytest.mark.parametrize("scale", [2, 4])
def test_resident_tiling_odd_dimensions(scale):
    image = np.random.default_rng(42).integers(0, 256, (83, 137, 3), dtype=np.uint8)

    def repeat(data):
        return np.repeat(np.repeat(data, scale, axis=1), scale, axis=0)
    assert np.array_equal(resident_worker.tiled(image, scale, repeat, tile=32, halo=8), repeat(image))


def test_external_voice_and_size_limits(tmp_path):
    p = tmp_path/"input"
    p.write_bytes(b"clip"+bytes([1, 0, 2, 0]))
    assert native_media.split_audio(p, 4).tolist() == [1, 2]
    assert p.read_bytes() == b"clip"
    for length in (1, 6):
        with pytest.raises(ValueError):
            native_media.split_audio(p, length)
    for extra in [dict(pcm_bytes=8), dict(focus=(3, 0)), dict(zoom=3)]:
        with pytest.raises(ValueError):
            guided.Transform(model=SR, kind="image", prompt="restore", consent=True, **extra)


@pytest.mark.parametrize("lip", [True, False])
def test_native_clip_and_replacement_audio(client, monkeypatch, tmp_path, lip):
    import av
    import hashlib
    monkeypatch.setattr(lipsync.platform_support, "IS_MACOS", True)  # the face detector of the system
    studio = client.app.state.studio
    m = studio.models
    eid = LIP if lip else SR
    entry = m.cat.get(eid)
    src = tmp_path/"pattern.mp4"
    with av.open(str(src), "w") as out:
        track = out.add_stream("mpeg4", rate=8)
        track.cctx.width, track.cctx.height = 192, 128
        for i in range(8):
            f = av.VideoFrame.from_image(Image.new("RGB", (192, 128), (30*i, 60, 120)))
            f.pts = i
            out.mux(track.encode(f))
        out.mux(track.encode())
    for part in entry.files:
        target = m.dirs.target(entry, part)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"unit")
    copy = replace(entry, files=tuple(replace(p, size=4, sha256=hashlib.sha256(b"unit").hexdigest()) for p in entry.files))
    monkeypatch.setattr(m, "cat", replace(m.cat, entries=tuple(copy if e.id == eid else e for e in m.cat.entries)))
    monkeypatch.setattr(m, "entry_verified", lambda e: e.id == eid)
    monkeypatch.setattr(m.state, "license_accepted", lambda e: True)
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a: None)
    launches = []
    calls = []

    async def launch(*args, **kwargs):
        launches.append(args)
        return SimpleNamespace(kill=lambda: None, communicate=lambda: asyncio.sleep(0), pid=0, returncode=0,
                               wait=lambda: asyncio.sleep(0))

    async def resize(proc, image, scale):
        calls.append(scale)
        return image.resize((image.width*scale, image.height*scale))

    async def faces(proc, image):
        calls.append(1)
        return [[.2, .1, .6, .7]]
    monkeypatch.setattr(native_media.asyncio, "create_subprocess_exec", launch)
    monkeypatch.setattr(native_media, "enlarge", resize)
    monkeypatch.setattr(lipsync, "detect", faces)
    monkeypatch.setattr(lipsync, "load", lambda p, s, a: (lipsync.spectrogram(a), None))
    monkeypatch.setattr(lipsync, "apply", lambda image, *rest: image)
    sound = (12000*np.sin(np.arange(16000)*.31)).astype("<i2").tobytes() if lip else b""

    def post(rights):
        data = json.dumps(dict(model=eid, consent=True, prompt="restore", kind="video", rights=rights,
                               resume=True, pcm_bytes=len(sound))).encode()
        return client.post(guided.ENDPOINT, content=struct.pack("<I", len(data))+data+src.read_bytes()+sound)
    if lip:
        assert post(False).status_code == 422
    response = post(True)
    assert response.status_code == 200, response.text[:160]
    assert len(launches) == 1 and len(calls) == 8
    with av.open(io.BytesIO(response.content)) as clip:
        assert len(clip.streams.audio) == int(lip)
        frames = list(clip.decode(video=0))
        assert len(frames) == 8 and frames[0].width == (192 if lip else 384)
    if lip:
        out = tmp_path/"dub.mp4"
        out.write_bytes(response.content)
        assert np.any(lipsync.temporal.reference_audio(out))
    assert not list((studio.settings.data_dir/"render-cache-v1").glob("*"))


def test_follow_target_across_misses_and_swaps():
    track = lipsync.Tracker((.2, .4))
    now = iter(range(100))

    def step(red, blue):
        img = Image.new("RGB", (512, 512))
        boxes = []
        for x, color in [(blue, "blue"), (red, "red")]:
            if x is None:
                continue
            boxes.append([x, .3, .2, .2])
            img.paste(color, (round(x*512), 153, round((x+.2)*512), 256))
        return track.update(img, boxes, Fraction(next(now), 25))
    assert step(.1, .7)[0] == .1
    assert step(.19, .56)[0] == .19
    assert step(None, .28) is None
    assert step(None, None) is None
    assert step(.46, .2)[0] == .46
    assert step(.55, .1)[0] == .55
    for _ in range(25):
        assert step(None, None) is None
    assert step(.55, .1) is None
    frame = Image.new("RGB", (512, 512))
    assert lipsync.Tracker((.5,.5)).update(frame, [[.3,.3,.3,.3],[.4,.4,.3,.3]], 0) is None
    assert lipsync.Tracker((.5,.5)).update(frame, [[.7,.3,.2,.3]], 0) is None


@pytest.mark.parametrize("language,words", [("de", "Geh mit"), ("en", "Stay here")])
def test_controlled_score_timing_and_pitch(language, words):
    from studio_server import audio_worker
    rate = 24000
    spec = audio_tools.Song(model="piper-"+language, notes=[69,0,72], lyrics=words, tempo=120,
                            ticks=[96,24,48], vibrato=0, breath=-60, consent=True)
    inputs = []

    def generate(word, speed):
        inputs.append(word)
        t = np.arange(rate)/rate
        return SimpleNamespace(sample_rate=rate, samples=.4*np.sin(2*np.pi*220*t))
    data = audio_worker.perform_score(SimpleNamespace(generate=generate, sample_rate=rate), spec.model_dump())
    assert inputs == words.split()
    with wave.open(io.BytesIO(data)) as wav:
        assert wav.getnframes() == 21000
        out = np.frombuffer(wav.readframes(21000), "<i2")
        assert not out[12000:15000].any()
        for segment, pitch in [(out[:12000], 440), (out[15000:],523.25)]:
            power = np.abs(np.fft.rfft(segment*np.hanning(len(segment))))
            peak = np.argmax(power)*rate/len(segment)
            assert abs(peak-pitch) < 5


@pytest.mark.parametrize("base", [False, True])
def test_single_flux_session(tmp_path, base):
    from studio_server import flux_worker
    calls = []

    def load(**kw):
        assert kw["download"] is False and kw["evict_transformer"] is False
        calls.append("load")

        def edit(prompt, paths, **options):
            assert prompt == "test" and options["steps"] == (50 if base else 4)
            assert options["guidance"] == (4 if base else 1)
            calls.append("frame")
            return Image.new("RGB", (options["width"],options["height"]), "red")
        return SimpleNamespace(edit=edit)
    name = "flux2-klein-base-4b" if base else "flux2-klein-4b"
    entry = catalog.load().get(name+"-mlx")
    assert compatibility.adapter(entry).probe == "package"
    assert len(entry.files) == 16 and all(entry.source["revision"] in part.url for part in entry.files)
    Image.new("RGB", (256, 384)).save(tmp_path/"guide.png")
    replies = io.BytesIO()
    flux_worker.serve(dict(variant=name, root=str(tmp_path), prompt="test", seed=3),
                      io.BytesIO(b"edit\n"*7), replies, load, tmp_path)
    assert calls == ["load"]+["frame"]*7
    assert replies.getvalue() == b"ok\n"*7
    with Image.open(tmp_path/"result.png") as img:
        assert img.size == (256,384)


def test_reject_extra_flux_weights(tmp_path):
    import hashlib
    from studio_server import flux_worker
    manifest = {}
    for folder in ("tokenizer", "transformer", "vae", "text_encoder"):
        (tmp_path/folder).mkdir()
        path = folder+"/fixture"
        (tmp_path/path).write_bytes(b"fixture")
        manifest[path] = hashlib.sha256(b"fixture").hexdigest()
    flux_worker.verify(tmp_path, manifest)
    (tmp_path/"vae"/"extra.safetensors").write_bytes(b"extra")
    with pytest.raises(ValueError):
        flux_worker.verify(tmp_path, manifest)


@pytest.mark.parametrize("fail", [False, True])
def test_resident_flux_movie_protocol_and_failure(client, monkeypatch, tmp_path, fail):
    import av
    import subprocess
    from studio_server import flux_session

    studio = client.app.state.studio
    manager = studio.models
    eid = "flux2-klein-4b-mlx"
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id == eid)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a: None)
    src = tmp_path/"fixture.mp4"
    with av.open(str(src), "w") as out:
        track = out.add_stream("mpeg4", rate=8)
        track.cctx.width, track.cctx.height = 192, 128
        for i in range(8):
            # A picture with content: a plain one coming back plain proves nothing about the model
            shade = Image.linear_gradient("L").resize((192, 128))
            f = av.VideoFrame.from_image(Image.merge("RGB", [shade.point(lambda v: v*(i+1)//8), shade, shade]))
            f.pts = i
            out.mux(track.encode(f))
        out.mux(track.encode())
    launches = []
    launch = asyncio.create_subprocess_exec
    log = tmp_path/"calls.txt"
    fake = """
import json,sys,shutil
sys.stdout.reconfigure(newline='\\n')  # as on a Mac, also when this test runs on Windows
req=json.loads(sys.stdin.buffer.readline())
assert req['prompt']=='edit' and req['variant']=='flux2-klein-4b'
for line in sys.stdin.buffer:
    assert line==b'edit\\n'
    with open(sys.argv[1],'a') as log:
        log.write('1')
    if sys.argv[2]=='True':sys.exit(1)
    shutil.copyfile('guide.png','result.png')
    print('ok',flush=True)
"""

    async def dispatch(*args, **kw):
        assert args[-1].endswith("flux_worker.py")
        assert kw["stdin"] == subprocess.PIPE
        proc = await launch(sys.executable, "-IB", "-c", fake, str(log), str(fail), **kw)
        launches.append(proc)
        return proc
    monkeypatch.setattr(flux_session.asyncio, "create_subprocess_exec", dispatch)
    data = json.dumps(dict(model=eid, consent=True, prompt="edit", kind="video", resume=True)).encode()
    response = client.post(guided.ENDPOINT, content=struct.pack("<I", len(data))+data+src.read_bytes())
    assert len(launches) == 1 and launches[0].returncode is not None
    if fail:
        assert response.status_code == 422 and log.read_text() == "1"
        assert eid not in manager.state.probes
    else:
        assert response.status_code == 200 and log.read_text() == "1"*8
        with av.open(io.BytesIO(response.content)) as clip:
            assert len(list(clip.decode(video=0))) == 8
        assert manager.state.probes[eid]["result"] == "passed"
        assert not list((studio.settings.data_dir/"render-cache-v1").glob("*"))


def test_repeated_non_adjacent_guides_use_job_cache(monkeypatch):
    from studio_server import film
    requests = []
    output = []

    def fixture(*args):
        sequence = iter((Image.new("RGB", (256, 256), (v, 0, 0)), i) for i, v in enumerate([20, 40, 20, 40, 50]))
        return SimpleNamespace(next=lambda: next(sequence, None), total=5, hdr=False,
                               push=lambda img, t: output.append((img.getpixel((0, 0))[0], t)),
                               finish=lambda: None, stack=SimpleNamespace(close=lambda: None))

    async def paint(image):
        requests.append(image.getpixel((0, 0))[0])
        return image.copy()
    monkeypatch.setattr(film, "Movie", fixture)
    for _ in range(2):
        assert asyncio.run(film.transform(None, None, 512, 0, paint, lambda *args: None, asyncio.Event())) == 5
    assert requests == [20, 40, 50]*2
    assert output == [(20, 0), (40, 1), (20, 2), (40, 3), (50, 4)]*2


def test_reject_score_that_does_not_match_the_melody(client):
    song = dict(model="piper-lessac", lyrics="yes", tempo=115, consent=True, notes=[72,0])
    for ticks in [[48], [48,0], [1,48], [48.5,72], [False,72], [48,385]]:
        assert client.post("/api/workspace/audio/sing", json=song|dict(ticks=ticks)).status_code == 422
    assert client.post("/api/workspace/audio/sing", json=song|dict(ticks=[48,24],swing=True)).status_code == 422
