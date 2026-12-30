"""Films and pictures keep their shape, colours and length. Small synthetic media, no model, no network."""
import asyncio
import hashlib
import io
import json
import socket
import struct
import sys
import threading
import time
from dataclasses import replace
from fractions import Fraction
from types import SimpleNamespace

import av
import numpy as np
import pytest
import uvicorn
from fastapi import HTTPException
from PIL import Image, ImageCms, ImageDraw

from studio_server import creative, engine, film, films, guided, image_tools, lipsync, platform_support, temporal, wan_clips, workers

pytestmark = pytest.mark.usefixtures("on_mac")  # MLX and Draw Things; the PC path has its own tests

FLUX = "flux2-klein-4b-mlx"
LIP = "wav2lip-96"


def scene(size, step=0):
    """Bright picture with content up to its edges."""
    x, y = np.meshgrid(np.linspace(0, 1, size[0]), np.linspace(0, 1, size[1]))
    return Image.fromarray(np.stack([120+100*x, 130+90*y, np.full_like(x, 150+step)], -1).astype(np.uint8))


def write_clip(path, images, rate=30, first=0, tags=None, codec="mpeg4", pix="yuv420p", gop=12, **options):
    """Encode `images`. `first`: packets before this display index get negative times, as a trimmed copy has."""
    with av.open(str(path), "w", **options) as out:
        track = out.add_stream(codec, rate=rate)
        track.cctx.width, track.cctx.height = images[0].width, images[0].height
        track.cctx.pix_fmt, track.cctx.gop_size = pix, gop
        track.cctx.bit_rate = 8_000_000
        if tags:
            track.cctx.colorspace, track.cctx.color_primaries, track.cctx.color_trc, track.cctx.color_range = tags
        for i, image in enumerate(images):
            frame = image if isinstance(image, av.VideoFrame) else av.VideoFrame.from_image(image)
            frame.pts = i-first
            out.mux(track.encode(frame))
        out.mux(track.encode())
    return path


def play(path, target, pixels=512, exact=False, change=lambda image: image):
    movie = film.Movie(path, target, pixels, exact=exact)
    try:
        count = 0
        while item := movie.next():
            movie.push(change(item[0]), item[1])
            count += 1
        movie.finish()
        return movie, count
    finally:
        movie.stack.close()


def decode(path):
    with av.open(str(path)) as clip:
        return [f.to_image() for f in clip.decode(video=0)], clip.streams.video[0]


def body_bytes(content, **changes):
    header = json.dumps(dict({"kind": "image", "prompt": "blue", "consent": True}, **changes)).encode()
    return struct.pack("<I", len(header))+header+content


# ---- Length of a clip ---------------------------------------------------------------
def test_trimmed_clip_with_hidden_samples_plays_to_its_end(tmp_path):
    source = write_clip(tmp_path/"trimmed.mp4", [scene((192, 128), i) for i in range(48)], first=15)
    with av.open(str(source)) as clip:
        assert clip.streams.video[0].frames == 48  # the header counts the hidden samples too
        visible = len(list(clip.decode(video=0)))
    assert visible == 33
    movie, count = play(source, tmp_path/"out.mp4")
    assert count == movie.total == visible
    assert len(decode(tmp_path/"out.mp4")[0]) == visible


def test_clip_without_its_end_is_refused_before_rendering(tmp_path):
    noise = np.random.default_rng(1)
    source = write_clip(tmp_path/"full.mp4", [Image.fromarray(noise.integers(0, 256, (128, 192, 3), np.uint8))
                                              for _ in range(120)], options={"movflags": "faststart"})
    assert film.scan(source)[0] == 120
    cut = tmp_path/"cut.mp4"
    cut.write_bytes(source.read_bytes()[:source.stat().st_size//2])
    with pytest.raises(film.MediaError) as refused:
        film.Movie(cut, tmp_path/"out.mp4", 512)
    assert "unvollständig" in str(refused.value) or "incomplete" in str(refused.value)


def test_webm_without_a_frame_rate_and_uneven_60_fps(tmp_path):
    source = tmp_path/"recording.webm"
    with av.open(str(source), "w", format="webm") as out:
        track = out.add_stream("libvpx", rate=30)
        track.cctx.width, track.cctx.height = 192, 128
        track.cctx.time_base = Fraction(1, 1000)
        track.cctx.options = {"deadline": "realtime", "cpu-used": "8"}
        for i in range(60):
            frame = av.VideoFrame.from_image(scene((192, 128), i))
            frame.time_base, frame.pts = Fraction(1, 1000), round(i*1000/30)
            for packet in track.encode(frame):
                out.mux(packet)
        out.mux(track.encode())
    shown, rate = film.scan(source)
    assert shown == 60 and 29 < rate < 31.5
    uneven = write_clip(tmp_path/"uneven.mp4", [scene((192, 128), i) for i in range(30)], rate=Fraction(5400, 89))
    assert film.scan(uneven)[1] > 60


@pytest.mark.parametrize("size", [(640, 480), (1280, 720)])
def test_a_clip_that_grows_too_large_at_its_end_is_refused(tmp_path, monkeypatch, size):
    """The header and the first ten seconds are small. The first size is refused by `scan`, the second one
    (more than four times the limit) by the decoder itself."""
    source = tmp_path/"growing.webm"
    with av.open(str(source), "w", format="webm") as out:
        track = out.add_stream("libvpx", rate=10)
        track.cctx.width, track.cctx.height, track.cctx.pix_fmt = 64, 64, "yuv420p"
        large = av.CodecContext.create("libvpx", "w")
        large.width, large.height, large.pix_fmt, large.time_base = *size, "yuv420p", Fraction(1, 10)
        for encoder, shape, times in ((track.cctx, (64, 64), range(100)), (large, size, range(100, 105))):
            made = []
            for i in times:
                frame = av.VideoFrame.from_image(scene(shape, i))
                frame.pts, frame.time_base = i, Fraction(1, 10)
                made += encoder.encode(frame)
            for packet in (*made, *encoder.encode()):
                packet.stream = track
                out.mux(packet)
    assert film.scan(source)[0] == 105
    monkeypatch.setattr(film, "MAX_PIXELS", 100_000)
    with film.opened(source) as clip:
        assert clip.streams.video[0].cctx.width == 64
    with pytest.raises(film.MediaError):
        film.scan(source)


@pytest.mark.parametrize("seconds", [(3, 9), (9, 3), (3, 4)])
def test_a_longer_second_audio_track_is_no_missing_end(tmp_path, seconds):
    source = tmp_path/"two.webm"
    with av.open(str(source), "w", format="webm") as out:
        picture = out.add_stream("libvpx", rate=10)
        picture.cctx.width, picture.cctx.height, picture.cctx.pix_fmt = 192, 128, "yuv420p"
        voices = [out.add_stream("libopus", rate=48000) for _ in seconds]
        parts = [(picture, i/10, i) for i in range(30)]
        parts += [(voice, i*.02, i) for voice, length in zip(voices, seconds, strict=True) for i in range(length*50)]
        for track, _, i in sorted(parts, key=lambda part: part[1]):
            if track is picture:
                frame = av.VideoFrame.from_image(scene((192, 128), i))
                frame.pts = i
            else:
                frame = av.AudioFrame.from_ndarray(np.zeros((1, 960*2), np.int16), format="s16", layout="stereo")
                frame.sample_rate, frame.pts, frame.time_base = 48000, i*960, Fraction(1, 48000)
            out.mux(track.encode(frame))
        for track in (picture, *voices):
            out.mux(track.encode())
    assert film.scan(source)[0] == 30
    cut = tmp_path/"cut.webm"
    cut.write_bytes(source.read_bytes()[:source.stat().st_size//2])
    with pytest.raises(film.MediaError):
        film.scan(cut)


def test_rate_of_a_recording_without_any_timing(tmp_path, monkeypatch):
    """average_rate 0/0 as in Chromium's MediaRecorder files: measured from the packets."""
    packets = [SimpleNamespace(size=9, pts=i*33, duration=33, time_base=Fraction(1, 1000), is_discard=False,
                               is_corrupt=False, stream_index=0) for i in range(90)]
    track = SimpleNamespace(index=0, duration=None, start_time=0, time_base=Fraction(1, 1000), average_rate=None)
    source = SimpleNamespace(streams=SimpleNamespace(video=[track], audio=[]), start_time=0, duration=None,
                             demux=lambda *_: packets, seek=lambda *_: None, decode=lambda *_: [])
    monkeypatch.setattr(film, "opened", lambda path: film.contextmanager(lambda: iter([source]))())
    shown, rate = film.scan(tmp_path)
    assert shown == 90 and 30 < rate < 31


# ---- Shape --------------------------------------------------------------------------
@pytest.mark.parametrize("size", [(1920, 1080), (1500, 1000), (1216, 896), (1080, 1920), (1000, 1414), (2000, 500)])
@pytest.mark.parametrize("pixels", [512, 768, 1024])
def test_canvas_has_no_bars_and_the_result_keeps_the_shape(size, pixels):
    white = Image.new("RGB", size, "white")
    canvas = film.resolution(white, pixels)
    guide, box = film.prepare(white, canvas), film.content(size, canvas)
    assert guide.size == canvas and not canvas[0] % 64 and not canvas[1] % 64
    assert np.asarray(guide).min() == 255  # the engine never sees black bars
    result = guide.crop(box)
    assert max(result.size) == pixels and not result.width % 2 and not result.height % 2
    assert abs(result.width/result.height*size[1]/size[0]-1) < .01


@pytest.mark.parametrize("container", ["mp4", "webm"])
def test_film_has_the_shape_and_colours_of_the_source(tmp_path, container):
    patches = Image.new("RGB", (1280, 720))
    for i, colour in enumerate([(200, 40, 30), (30, 180, 40), (30, 50, 200), (240, 240, 240)]):
        patches.paste(colour, (320*i, 0, 320*(i+1), 720))
    frame = film.video_frame(patches)
    source = write_clip(tmp_path/"source.mp4", [frame]*3, tags=(1, 1, 1, 1), codec=platform_support.h264_encoder()[0])
    play(source, tmp_path/f"out.{container}")
    frames, track = decode(tmp_path/f"out.{container}")
    assert (track.cctx.width, track.cctx.height) == (512, 288)
    tags = track.cctx.colorspace, track.cctx.color_primaries, track.cctx.color_trc, track.cctx.color_range
    assert [int(tag) for tag in tags] == [5 if container == "webm" else 1, 1, 1, 1]
    for i in range(4):
        got, wanted = frames[0].getpixel((64+128*i, 144)), patches.getpixel((160+320*i, 360))
        assert max(abs(a-b) for a, b in zip(got, wanted, strict=True)) <= 5, (got, wanted)
    border = np.asarray(frames[0])
    assert border[:, 0].max(axis=-1).min() > 150 and border[0, :, :].max(axis=-1).min() > 150


def test_exact_path_adds_no_edges(tmp_path):
    source = write_clip(tmp_path/"wide.mp4", [Image.new("RGB", (1920, 800), "white")]*2)
    play(source, tmp_path/"out.mp4", 1024, exact=True)
    picture = np.asarray(decode(tmp_path/"out.mp4")[0][0])
    assert picture.shape[1] == 1024 and picture.min() > 245


def test_hdr_clip_becomes_an_ordinary_picture():
    """White on the left, pure BT.2020 red on the right, as an iPhone writes it (HLG)."""
    for transfer, white in ((film.HLG, .75), (film.PQ, .5806)):
        signal = np.zeros((64, 128, 3))
        signal[:, :64] = white
        signal[:, 64:, 0] = white
        frame = av.VideoFrame.from_ndarray((signal*65535).astype(np.uint16), format="rgb48le")
        hdr = frame.reformat(format="yuv420p10le", dst_colorspace="BT2020", dst_color_range="MPEG")
        hdr.color_trc, hdr.color_primaries = transfer, film.BT2020  # tags only: the values are HDR already
        image = film.picture(hdr)
        left, right = image.getpixel((20, 30)), image.getpixel((110, 30))
        assert min(left) > 200 and max(left)-min(left) <= 6, (transfer, left)
        assert right[0] > 180 and max(right[1:]) <= 12, (transfer, right)


def test_display_p3_video_becomes_bt709():
    """Red of sRGB (255, 0, 0) is (234, 51, 35) in Display P3."""
    pixels = np.zeros((64, 128, 3), np.uint8)
    pixels[:, :64], pixels[:, 64:] = (234, 51, 35), 200
    wide = film.video_frame(Image.fromarray(pixels))
    wide.color_primaries = 12
    image = film.picture(wide)
    assert image.getpixel((20, 30))[0] >= 250 and image.getpixel((20, 30))[2] < 40
    assert max(abs(v-200) for v in image.getpixel((110, 30))) <= 2


# ---- Photos ---------------------------------------------------------------------------
def p3_profile():
    """Display P3 as a matrix profile, built from sRGB's own by swapping the primaries."""
    data = bytearray(ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes())
    primaries = {b"rXYZ": (.51512, .2412, -.00105), b"gXYZ": (.29198, .69225, .04189), b"bXYZ": (.1571, .06657, .78407)}
    for i in range(struct.unpack(">I", data[128:132])[0]):
        tag, offset, _ = struct.unpack(">4sII", data[132+12*i:144+12*i])
        if tag in primaries:
            data[offset+8:offset+20] = struct.pack(">3i", *(round(v*65536) for v in primaries[tag]))
    return bytes(data)


def saved(image, kind="PNG", **options):
    buf = io.BytesIO()
    image.save(buf, kind, **options)
    return buf.getvalue()


def test_every_tool_reads_a_photo_the_same_way(tmp_path):
    def read(data):
        path = tmp_path/"source"
        path.write_bytes(data)
        return guided.load_image(path, 512)[0], image_tools.read_photo(path, 512, still=True)

    wide = saved(Image.new("RGB", (300, 200), (200, 60, 60)), icc_profile=p3_profile())
    clear = Image.new("RGBA", (300, 200), (255, 0, 0, 0))
    for data, wanted in ((wide, (217, 42, 52)), (saved(clear), (255, 255, 255))):
        for image in read(data):
            pixel = image.getpixel((100, 100))
            assert max(abs(a-b) for a, b in zip(pixel, wanted, strict=True)) <= 2, pixel
            assert not image.info
    first = Image.new("RGB", (300, 200), "blue")
    double = saved(first, "MPO", save_all=True, append_images=[Image.new("RGB", (300, 200), "red")])
    for image in read(double):
        assert image.getpixel((100, 100))[2] > 250
    moving = saved(first, "PNG", save_all=True, append_images=[Image.new("RGB", (300, 200), "red")])
    with pytest.raises(image_tools.BildwerkError):
        read(moving)
    ramp = Image.fromarray(np.tile(np.linspace(0, 65535, 300).astype(np.uint16), (200, 1)))
    for image in read(saved(ramp)):
        assert abs(np.asarray(image).mean()-127.5) < 2
    colours = scene((900, 600)).quantize(32)
    path = tmp_path/"palette"
    path.write_bytes(saved(colours))
    small = image_tools.read_photo(path, 300)
    wanted = colours.convert("RGB").resize(small.size, Image.Resampling.LANCZOS)
    assert np.abs(np.asarray(small, int)-np.asarray(wanted, int)).max() <= 1


def test_large_photo_is_scaled_and_a_narrow_one_named(tmp_path):
    path = tmp_path/"photo"
    path.write_bytes(saved(Image.new("RGB", (5712, 4284), "green"), "JPEG"))
    image, box = guided.load_image(path, 512)
    assert (box[2]-box[0], box[3]-box[1]) == (512, 384)
    path.write_bytes(saved(Image.new("RGB", (900, 200))))
    with pytest.raises(film.MediaError) as refused:
        guided.load_image(path, 512)
    assert "viermal" in str(refused.value) or "four times" in str(refused.value)


@pytest.mark.parametrize("tone", [30, 120, 200, 255])
def test_generated_borders_have_no_dark_frame(tmp_path, tone):
    plain = Image.new("RGB", (640, 512), (tone,)*3)
    plain.save(tmp_path/"source.png")
    plain.save(tmp_path/"result.png")
    image_tools.outpaint_canvas(tmp_path/"source.png", 640, 512, tmp_path)
    image_tools.blend_back(tmp_path/"original.png", tmp_path/"result.png", tmp_path/"maske.png", tmp_path/"out.png",
                           empty_outside=True)
    with Image.open(tmp_path/"out.png") as out:
        assert np.abs(np.asarray(out, int)-tone).max() <= 1


# ---- Running film ----------------------------------------------------------------------
def fake_flux(client, monkeypatch, script):
    studio = client.app.state.studio
    manager = studio.models
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    monkeypatch.setattr(type(manager), "platform", property(lambda _: "macos-arm64"))
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id == FLUX)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a: None)
    launch = asyncio.create_subprocess_exec

    async def dispatch(*args, **options):
        # A Mac ends its lines with \n, also when this test runs on Windows
        return await launch(sys.executable, "-IB", "-c", "import sys; sys.stdout.reconfigure(newline='\\n')\n"+script, **options)
    monkeypatch.setattr(workers.asyncio, "create_subprocess_exec", dispatch)
    return studio


ECHO = """
import shutil,sys
sys.stdin.buffer.readline()
for line in sys.stdin.buffer:
    shutil.copyfile('guide.png','result.png')
    print('ok',flush=True)
"""


def test_queue_pause_lets_the_film_finish(client, monkeypatch, tmp_path):
    studio = fake_flux(client, monkeypatch, ECHO)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128), i*5) for i in range(6)], rate=8)
    push = film.Movie.push

    def pause(self, image, at):
        studio.jobs.user_paused = True
        push(self, image, at)
    monkeypatch.setattr(film.Movie, "push", pause)
    data = body_bytes(source.read_bytes(), model=FLUX, kind="video", resume=True)
    response = client.post(guided.ENDPOINT, content=data)
    assert response.status_code == 200, response.text[:200]
    assert response.headers["X-Studio-Frames"] == "6"
    assert not list((studio.settings.data_dir/"render-cache-v1").glob("*"))
    assert studio.betrieb.last_engine_end is not None and studio.jobs._warm_start()
    # A new one does not start while the queue is paused
    assert client.post(guided.ENDPOINT, content=data).status_code == 409


def test_low_battery_holds_the_film_and_goes_on_with_power(monkeypatch):
    notes = []

    async def run():
        ops = SimpleNamespace(paused=True, disk_check_now=lambda: None)
        cancel = asyncio.Event()
        task = asyncio.create_task(guided.between_frames(SimpleNamespace(betrieb=ops), cancel,
                                                         lambda **more: notes.append(more["paused"])))
        await asyncio.sleep(.05)
        assert not task.done()
        ops.paused = False
        await asyncio.wait_for(task, 5)
        ops.paused = True
        cancel.set()
        with pytest.raises(guided.HTTPException):
            await guided.between_frames(SimpleNamespace(betrieb=ops), cancel, guided.nothing)
        # A full disk holds it as well; the text promises that it goes on
        room = [("platz", "full"), ("platz", "full"), None]
        ops = SimpleNamespace(paused=False, disk_check_now=lambda: room.pop(0) if room else None)
        said = []
        await asyncio.wait_for(guided.between_frames(SimpleNamespace(betrieb=ops), asyncio.Event(),
                                                     lambda **more: said.append(more["paused"])), 8)
        assert said == ["full", None] and not room
    asyncio.run(run())
    assert notes[0] and notes[-1] is None


def test_saved_frames_stay_until_the_film_is_delivered(client, monkeypatch, tmp_path):
    studio = fake_flux(client, monkeypatch, ECHO)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128), i*5) for i in range(6)], rate=8)
    data = body_bytes(source.read_bytes(), model=FLUX, kind="video", resume=True)
    cache = guided.ENDPOINT+"/cache"
    assert client.get(cache).json()["jobs"] == 0
    send = guided.FileResponse.__call__

    async def broken(*_):
        raise OSError("connection lost")
    monkeypatch.setattr(guided.FileResponse, "__call__", broken)
    with pytest.raises(OSError):
        client.post(guided.ENDPOINT, content=data)
    assert studio.workbench.holder is None and studio.media_job is None
    kept = client.get(cache).json()
    assert kept["jobs"] == 1 and kept["bytes"] > 1000 and kept["folder"].endswith("render-cache-v1")
    monkeypatch.setattr(guided.FileResponse, "__call__", send)
    assert client.post(guided.ENDPOINT, content=data).status_code == 200
    assert client.get(cache).json()["jobs"] == 0


@pytest.mark.parametrize("stream", [True, False])
def test_saved_frames_survive_a_client_that_leaves_during_the_delivery(make_app, monkeypatch, tmp_path, stream):
    """With the real server: it drops the data of a closed connection without any error."""
    app = make_app()
    studio = fake_flux(SimpleNamespace(app=app), monkeypatch, ECHO)
    finish = guided.finish
    size = 30_000_000

    def pad(manager, output, *more):  # a real film has some ten MB
        with output.open("ab") as file:
            file.write(bytes(size))
        finish(manager, output, *more)
    monkeypatch.setattr(guided, "finish", pad)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128), i*5) for i in range(6)], rate=8)
    data = body_bytes(source.read_bytes(), model=FLUX, kind="video", resume=True)
    head = (f"POST {guided.ENDPOINT} HTTP/1.1\r\nHost: localhost:8790\r\nConnection: close\r\n"
            f"Content-Type: application/octet-stream\r\nContent-Length: {len(data)}\r\n"
            + (f"Accept: {creative.STREAM}\r\n" if stream else "") + "\r\n").encode()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    thread = threading.Thread(target=server.run)
    thread.start()

    def transfer(limit):
        """Read up to `limit` bytes, leave, and count the frames that are still saved."""
        got = 0
        with socket.create_connection(server.servers[0].sockets[0].getsockname(), timeout=30) as connection:
            connection.sendall(head+data)
            while got < limit and (part := connection.recv(2**18)):
                got += len(part)
        end = time.monotonic()+20
        while studio.workbench.holder and time.monotonic() < end:
            time.sleep(.02)
        assert studio.workbench.holder is None and studio.media_job is None
        return got, len(list((studio.settings.data_dir/"render-cache-v1").glob("*/*.png")))
    try:
        while not server.started and thread.is_alive():
            time.sleep(.02)
        assert transfer(1_000_000)[1] == 6
        got, saved = transfer(2*size)
        assert got > size and saved == 0
    finally:
        server.should_exit = True
        thread.join(20)


@pytest.mark.parametrize("tone", [0, 128])
def test_unusable_model_output_is_an_error(client, monkeypatch, tone):
    studio = fake_flux(client, monkeypatch, f"""
import sys
from PIL import Image
sys.stdin.buffer.readline()
for line in sys.stdin.buffer:
    with Image.open('guide.png') as guide: Image.new('RGB',guide.size,({tone},)*3).save('result.png')
    print('ok',flush=True)
""")
    response = client.post(guided.ENDPOINT, content=body_bytes(saved(scene((300, 200))), model=FLUX))
    assert response.status_code == 409 and "Prüfe" not in response.json()["detail"][:6]
    assert FLUX not in studio.models.state.probes
    # A plain white page may come back plain, but proves nothing about the model
    plain = body_bytes(saved(Image.new("RGB", (300, 200), "white")), model=FLUX)
    assert client.post(guided.ENDPOINT, content=plain).status_code == 200
    assert FLUX not in studio.models.state.probes


def test_crashed_worker_leaves_a_log_entry_without_the_prompt(client, monkeypatch, caplog):
    fake_flux(client, monkeypatch, "import sys;sys.stdin.buffer.readline();raise RuntimeError('SECRET prompt')")
    with caplog.at_level("WARNING", logger="studio"):
        response = client.post(guided.ENDPOINT, content=body_bytes(saved(scene((300, 200))), model=FLUX, prompt="SECRET"))
    assert response.status_code == 422
    logged = "\n".join(r.getMessage() for r in caplog.records)
    assert "code 1 (RuntimeError)" in logged and "SECRET" not in logged


@pytest.mark.parametrize("stream", [True, False])
def test_ffmpeg_errors_end_with_a_reason(client, monkeypatch, tmp_path, stream):
    fake_flux(client, monkeypatch, ECHO)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128))]*3)

    async def broken(*_):
        raise av.error.ExternalError(-1, "external library")
    monkeypatch.setattr(film, "transform", broken)
    headers = {"accept": "application/x-studio-render"} if stream else {}
    response = client.post(guided.ENDPOINT, content=body_bytes(source.read_bytes(), model=FLUX, kind="video"),
                           headers=headers)
    if stream:
        assert json.loads(response.content.splitlines()[-1])["error"]
    else:
        assert response.status_code == 422
    assert not client.app.state.studio.workbench.holder


def test_worker_holds_off_the_sleep(tmp_path):
    calls = []
    studio = SimpleNamespace(
        keep_awake=SimpleNamespace(for_pid=lambda pid, reason: calls.append((pid, reason)) or "handle",
                                   release=lambda handle: calls.append(handle)),
        betrieb=SimpleNamespace(engine_finished=lambda: calls.append("finished")))

    async def run(fail):
        async with workers.running(studio, "Test", [sys.executable, "-c", "input()"], tmp_path) as proc:
            assert calls[-1] == (proc.pid, "bild")
            if fail:
                raise ValueError
        return proc
    proc = asyncio.run(run(False))
    assert proc.returncode is not None and calls[-2:] == ["handle", "finished"]
    with pytest.raises(ValueError):
        asyncio.run(run(True))
    assert calls[-2:] == ["handle", "finished"] and len(calls) == 6


def test_work_folder_of_a_transformation_goes_at_the_next_start(client, monkeypatch, settings):
    fake_flux(client, monkeypatch, ECHO)
    seen = []

    async def crash(studio, body, folder, *_):
        seen.append(folder)
        raise guided.HTTPException(409, "stop")
    monkeypatch.setattr(guided, "checked", crash)
    client.post(guided.ENDPOINT, content=body_bytes(b"clip", model=FLUX))
    left = settings.work_dir/seen[0].name
    left.mkdir()
    (left/"source").write_bytes(b"face and voice")
    backend = client.app.state.studio.engine
    engine.ImageEngine.clean_work_dir(SimpleNamespace(work_dir=getattr(backend, "work_dir", settings.work_dir)))
    assert not left.exists()


def test_people_who_leave_the_picture_do_not_end_the_film(client, monkeypatch, tmp_path):
    from test_guided import setup
    from studio_server import workflows
    model = "sd15-controlnet-openpose"
    studio, _ = setup(client, monkeypatch, model)
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a: None)
    source = write_clip(tmp_path/"clip.mp4", [scene((256, 256), i*10) for i in range(8)], rate=8)
    seen, guides = [], []

    def vision(data, action):
        seen.append(action)
        if len(seen) in (1, 4):
            raise guided.HTTPException(422, guided.i18n.msg("workspace.subject"))
        return SimpleNamespace(body=saved(Image.new("RGB", (512, 512), (len(seen)*20, 0, 0))))

    async def simulate(argv, folder, output, *_):
        assert argv[argv.index("--strength")+1] == "1"
        with Image.open(folder/"guide.png") as image:
            guides.append(image.getpixel((0, 0))[0])
        scene((512, 512), len(guides)).save(output)
    monkeypatch.setattr(workflows, "vision", vision)
    monkeypatch.setattr(studio.engine, "_run", simulate)
    if sys.platform == "darwin":
        response = client.post(guided.ENDPOINT, content=body_bytes(source.read_bytes(), model=model, kind="video", stability=0),
                               headers={"accept": "application/x-studio-render"})
        last = json.loads(next(line for line in response.content.splitlines() if b'"frames"' in line))
        assert last["frames"] == 8 and last["unposed"] == 2
        assert guides == [40, 60, 60, 100, 120, 140, 160]
        monkeypatch.setattr(workflows, "vision", lambda *_: vision(None, seen.clear()))
        response = client.post(guided.ENDPOINT, content=body_bytes(source.read_bytes(), model=model, kind="video"))
        assert response.status_code == 422 and response.json()["detail"] == guided.i18n.msg("guided.pose")
    monkeypatch.setattr(workflows, "vision", lambda *_: vision(None, seen.clear()))
    still = client.post(guided.ENDPOINT, content=body_bytes(saved(scene((256, 256))), model=model))
    assert still.status_code == 422


def test_wan_segments_check_the_result_and_drop_the_bars(tmp_path, monkeypatch):
    source = write_clip(tmp_path/"source", [scene((320, 180), i) for i in range(6)], rate=24, format="mp4")
    body = guided.Transform(model="wan-2.2-ti2v-5b", kind="video", prompt="x", consent=True, stability=0)
    assert body.strength == 1.  # a lower value would show source and result on top of each other
    entry = SimpleNamespace(files=[SimpleNamespace(path="m")])
    backend = SimpleNamespace(binary="cli")
    tones = []

    async def paint(argv, target, size):
        assert size == (512, 320)
        image = Image.new("RGB", size, "black") if tones else scene(size)
        temporal.write_input(tmp_path, [(image, 0)], 17, None)
        (tmp_path/"reference.mp4").replace(target)

    async def render():
        return await temporal.transform(source, tmp_path/"out.mp4", body, tmp_path, entry, backend, guided.nothing,
                                        asyncio.Event(), paint, None, wan_clips.Order(tmp_path, tmp_path/"cli"))
    assert asyncio.run(render()) == 6
    assert decode(tmp_path/"out.mp4")[0][0].size == (512, 288)
    tones.append(0)
    with pytest.raises(engine.EngineError):
        asyncio.run(render())


# ---- Lip sync --------------------------------------------------------------------------
def published_mel(samples):
    """The front end as published with Wav2Lip, written down independently of the code under test."""
    signal = np.append(samples[0], samples[1:]-.97*samples[:-1])
    padded = np.pad(signal, 400)
    window = .5-.5*np.cos(2*np.pi*np.arange(800)/800)
    columns = []
    corners = []
    for m in np.linspace(55*3/200, 15+27*np.log(7.6)/np.log(6.4), 82):
        corners.append(m*200/3 if m < 15 else 1000*np.exp(np.log(6.4)/27*(m-15)))
    freqs = np.arange(401)*20.
    for start in range(0, len(padded)-799, 200):
        magnitude = np.abs(np.fft.rfft(padded[start:start+800]*window))
        column = []
        for lo, mid, hi in zip(corners, corners[1:], corners[2:]):
            weights = np.clip(np.minimum((freqs-lo)/(mid-lo), (hi-freqs)/(hi-mid)), 0, None)*2/(hi-lo)
            level = 20*np.log10(max(1e-5, float(weights@magnitude)))-20
            column.append(np.clip(8*(level+100)/100-4, -4, 4))
        columns.append(column)
    return np.array(columns).T


@pytest.mark.parametrize("peak", [.2, .9])
def test_mel_features_follow_the_published_front_end(peak):
    t = np.arange(16000)/16000
    voice = sum(np.sin(2*np.pi*140*k*t)/k for k in range(1, 25))
    samples = (voice/np.abs(voice).max()*peak*32767).astype(np.int16)
    ours, theirs = lipsync.spectrogram(samples), published_mel(samples/32768)
    assert np.abs(ours[:, :theirs.shape[1]]-theirs).max() < .02


def test_full_strength_shows_only_the_new_mouth():
    image = Image.new("RGB", (192, 192), "blue")
    red = np.zeros((1, 3, 96, 96), np.float32)
    red[:, 2] = 1  # the model speaks BGR
    mel = np.zeros((80, 100), np.float32)
    session = SimpleNamespace(run=lambda *_: [red])
    centre = lipsync.apply(image, 0, (.1, .1, .8, .8), mel, session, 1.).getpixel((96, 128))
    assert centre == (255, 0, 0)
    assert guided.Transform(model=LIP, kind="video", prompt="x", consent=True).strength == 1.
    assert guided.Transform(model=LIP, kind="video", prompt="x", consent=True, strength=.5).strength == .5
    assert guided.Transform(model=FLUX, kind="video", prompt="x", consent=True).strength == .6


def follow(frames, boxes, targets, rate=25):
    async def run():
        who, found = lipsync.Follow(targets), []
        for i, (frame, box) in enumerate(zip(frames, boxes, strict=True)):
            async def find(box=box):
                return box
            found.append(await who.step(frame, Fraction(i, rate), Fraction(1, rate), find))
        return who, found
    return asyncio.run(run())


@pytest.mark.parametrize("rate", [24, 30, 60])
def test_a_gap_does_not_depend_on_the_frame_rate(rate):
    frame = Image.new("RGB", (512, 512), "gray")

    def run(present, seconds, targets=((0, (.5, .5)),)):
        count = rate*seconds
        boxes = [[[.4, .4, .2, .2]] if present(i/rate) else [] for i in range(count)]
        who, _ = follow([frame]*count, boxes, targets, rate)
        return who.view()
    short = run(lambda at: not 1 <= at < 1.5, 4)
    assert short["stopped_at"] is None and short["synced"] == 3.5*rate
    assert [(s["from"], s["to"], s["state"]) for s in short["segments"]] == [
        (0, 1, "synced"), (1, 1.5, "missing"), (1.5, 4, "synced")]
    # Gone for longer: the rest stays as it is until the person chooses again
    long = run(lambda at: not 1 <= at < 3, 4)
    assert long["segments"][-1]["state"] == "stopped" and abs(long["stopped_at"]-2) < .1 and long["synced"] == rate
    again = run(lambda at: not 1 <= at < 3, 4, ((0, (.5, .5)), (3, (.5, .5))))
    assert again["stopped_at"] is None and again["segments"][-1] == {"from": 3, "to": 4, "state": "synced"}
    later = run(lambda at: at >= 2, 4, ((2, (.5, .5)),))
    assert [s["state"] for s in later["segments"]] == ["before_target", "synced"]


def portrait(skin, hair, x, background):
    """Two people drawn differently or alike on a plain ground."""
    image = Image.new("RGB", (512, 512), background)
    draw = ImageDraw.Draw(image)
    draw.ellipse((x*512, .3*512, (x+.25)*512, .65*512), fill=skin)
    draw.rectangle((x*512, .3*512, (x+.25)*512, .37*512), fill=hair)
    return image


def test_another_person_after_a_cut_needs_a_new_choice():
    box = [[.4, .3, .25, .35]]
    frames = [portrait("#d8a080", "#402010", .4, "#304050")]*40+[portrait("#c89070", "#302018", .4, "#d0c8b0")]*40
    who, found = follow(frames, [box]*80, [(0, (.5, .5))])
    assert all(found[:40]) and not any(found[40:])
    assert who.view()["segments"][1] == {"from": 1.6, "to": 3.2, "state": "cut"} and who.stopped_at == 1.6
    _, found = follow(frames, [box]*80, [(0, (.5, .5)), (1.6, (.5, .5))])
    assert all(found)


@pytest.mark.parametrize("merged", [False, True])
def test_two_similar_people_who_cross_end_the_target(merged):
    frames, boxes = [], []
    for i in range(60):
        left, right = .05+i*.012, .75-i*.012
        image = Image.new("RGB", (512, 512), "gray")
        for x in (left, right):
            image.paste("#d8a080", (round(x*512), 200, round((x+.15)*512), 300))
        frames.append(image)
        pair = [[left, .39, .15, .2], [right, .39, .15, .2]]
        boxes.append([] if merged and abs(left-right) < .12 else pair)
    who, found = follow(frames, boxes, [(0, (.12, .5))])
    after = [i for i in range(60) if .05+i*.012 > .75-i*.012]
    assert found[0] and not any(found[i] for i in after)
    assert who.state == "ambiguous"


def lip_setup(client, monkeypatch, boxes):
    studio = client.app.state.studio
    manager = studio.models
    entry = manager.cat.get(LIP)
    for part in entry.files:
        target = manager.dirs.target(entry, part)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b"unit")
    pin = dict(size=4, sha256=hashlib.sha256(b"unit").hexdigest())
    copy = replace(entry, files=tuple(replace(part, **pin) for part in entry.files))
    monkeypatch.setattr(manager, "cat", replace(manager.cat, entries=tuple(
        copy if e.id == LIP else e for e in manager.cat.entries)))
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id == LIP)
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: True)
    monkeypatch.setattr(studio.betrieb, "memory_gate", lambda *a: None)
    monkeypatch.setattr(lipsync, "detector", lambda _: [sys.executable, "-c", "import sys;sys.stdin.read()"])
    monkeypatch.setattr(lipsync, "load", lambda *_: (None, None))
    monkeypatch.setattr(lipsync, "speech", lambda *_: True)
    monkeypatch.setattr(lipsync, "apply", lambda image, at, *_: Image.new("RGB", image.size, "red"))
    calls = []

    async def detect(proc, image):
        calls.append(1)
        return boxes(len(calls)-1)
    monkeypatch.setattr(lipsync, "detect", detect)
    return calls


FACE = [[.3, .2, .4, .6]]


def test_lip_sync_says_what_it_skipped_and_takes_a_second_target(client, monkeypatch, tmp_path):
    calls = lip_setup(client, monkeypatch, lambda i: [] if 30 <= i < 62 else FACE)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128))]*100, rate=25)

    def post(kind="video", stream=True, **options):
        calls.clear()
        body = body_bytes(source.read_bytes(), model=LIP, kind=kind, **options)
        return client.post(guided.ENDPOINT, content=body, headers={"accept": creative.STREAM} if stream else {})
    lines = post(rights=True).content.splitlines()
    result = json.loads(next(line for line in lines if b'"frames"' in line))
    assert result["frames"] == 100 and result["tracking"]["synced"] == 30 and result["tracking"]["skipped"] == 70
    assert [s["state"] for s in result["tracking"]["segments"]] == ["synced", "missing", "stopped"]
    assert 2.1 < result["tracking"]["stopped_at"] < 2.4

    monkeypatch.setattr(lipsync, "detect", lambda *_: detect_at())
    seen = iter(range(1000))

    async def detect_at():
        # Detection rests between the lost and the second target: only the time decides
        next(seen)
        return FACE
    two = [dict(at=0, point=[.5, .5], rights=True), dict(at=2.48, point=[.5, .5], rights=True)]
    answer = post(stream=False, targets=two)
    assert answer.status_code == 200 and json.loads(answer.headers["X-Studio-Tracking"])["synced"] == 100
    two[1]["rights"] = False
    assert post(stream=False, targets=two).status_code == 422
    two[1].update(rights=True, at=0)
    assert post(stream=False, targets=two).status_code == 422
    assert post(stream=False).status_code == 422  # no rights confirmed at all

    faces = post("faces", stream=False, at=2).json()
    assert faces["faces"] == FACE and faces["at"] == 2
    checked = post("track", stream=False, rights=True).json()
    assert checked["tracking"]["synced"] == checked["frames"] == 100 and "media" not in checked


def test_a_wrong_face_position_ends_the_job_after_a_second(client, monkeypatch, tmp_path):
    calls = lip_setup(client, monkeypatch, lambda i: [])
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128))]*100, rate=25)
    response = client.post(guided.ENDPOINT, content=body_bytes(source.read_bytes(), model=LIP, kind="video", rights=True))
    assert response.status_code == 422 and response.json()["detail"] == guided.i18n.msg("guided.face")
    assert len(calls) <= 27


# ---- Shots, pixels, limits ------------------------------------------------------------------
def test_cut_rule():
    dark, bright = scene((320, 180)).point(lambda v: v//4), scene((320, 180))
    cuts = film.Cuts()
    similar = Image.blend(bright, Image.new("RGB", bright.size, "#506070"), .35)
    marks = [cuts.add(image) for image in [bright]*5+[similar]*5+[dark]*5]
    assert [i for i, cut in enumerate(marks) if cut] == [5, 10]
    pan = film.Cuts()
    wide = Image.linear_gradient("L").rotate(90).resize((2000, 180)).convert("RGB")
    assert not any(pan.add(wide.crop((i*30, 0, i*30+320, 180))) for i in range(50))


def shaking(image, frames, seed, size=(320, 180)):
    """A hand-held camera on a picture: jumps of up to 8 % of the width between two frames."""
    moves = np.random.default_rng(seed).integers(-13, 14, (frames, 2))
    return [image.crop((60+x, 40+y, 60+x+size[0], 40+y+size[1])) for x, y in moves.tolist()]


@pytest.mark.parametrize("parts", [False, True])
def test_a_shaking_camera_is_no_cut_and_hides_none(parts):
    noise = np.random.default_rng(3)
    first, second = (Image.fromarray(noise.integers(0, 256, (13, 22, 3), np.uint8)).resize((440, 260), Image.Resampling.BICUBIC)
                     for _ in range(2))
    for seed in range(4):
        cuts = film.Cuts(parts=parts)
        frames = shaking(first, 12, seed)+shaking(second, 12, seed+9)
        assert [i for i, frame in enumerate(frames) if cuts.add(frame)] == [12]


@pytest.mark.parametrize("voice", [True, False])
def test_a_cut_inside_a_segment_shows_only_the_new_shot(tmp_path, monkeypatch, voice):
    first, second = Image.new("RGB", (512, 320), "#203040"), Image.new("RGB", (512, 320), "#e0d0c0")
    source = write_clip(tmp_path/"source", [first]*10+[second]*10, rate=24, format="mp4")
    body = guided.Transform(model="hf-h3", kind="video", prompt="x", consent=True, strength=1, audio_guide=voice)
    monkeypatch.setattr(temporal, "reference_audio", lambda path: np.ones(16000*5, "<i2"))
    monkeypatch.setattr(temporal, "write_input", lambda folder, frames, count, audio: shown.append((frames, count)) or [])
    shown = []

    async def paint(argv, target, size):
        target.write_bytes(b"clip")

    def read(path, count, size):
        frames, _ = shown[-1]
        start = frames[0][1]
        # The engine shows its one picture (voice) or follows the film
        return [frames[0][0] if voice else max((f for f in frames if (f[1]-start)*24 <= j), key=lambda f: f[1])[0]
                for j in range(count)]
    monkeypatch.setattr(temporal, "read_output", read)
    entry = SimpleNamespace(files=[SimpleNamespace(path="m")])
    count = asyncio.run(temporal.transform(source, tmp_path/"out.mp4", body, tmp_path, entry, SimpleNamespace(binary="cli"),
                                           guided.nothing, asyncio.Event(), paint, None))
    assert count == 20 and [len(frames) for frames, _ in shown] == [10, 10]  # no window holds both shots
    frames = decode(tmp_path/"out.mp4")[0]
    assert all(frame.getpixel((250, 150))[0] < 90 for frame in frames[:10])
    assert all(frame.getpixel((250, 150))[0] > 190 for frame in frames[10:])


def test_clip_with_wide_pixels_keeps_its_shape(tmp_path):
    source = tmp_path/"anamorphic.mp4"
    with av.open(str(source), "w") as out:
        track = out.add_stream("mpeg4", rate=10)
        track.cctx.width, track.cctx.height, track.cctx.sample_aspect_ratio = 192, 192, Fraction(2)
        for i in range(3):
            frame = av.VideoFrame.from_image(scene((192, 192)))
            frame.pts = i
            out.mux(track.encode(frame))
        out.mux(track.encode())
    _, box = film.first_frame(source, 512)
    assert (box[2]-box[0])/(box[3]-box[1]) == 2


def test_damaged_webm_and_fast_clips_name_the_reason(tmp_path):
    noise = np.random.default_rng(1)
    pictures = [Image.fromarray(noise.integers(0, 256, (128, 192, 3), np.uint8)) for _ in range(50)]
    source = write_clip(tmp_path/"full.webm", pictures, rate=25, codec="libvpx", format="webm")
    assert film.scan(source)[0] == 50
    cut = tmp_path/"cut.webm"
    cut.write_bytes(source.read_bytes()[:int(source.stat().st_size*.65)])
    fast = write_clip(tmp_path/"fast.mp4", pictures[:20], rate=120)
    for path, key in ((cut, "film.cut_off"), (fast, "film.rate")):
        with pytest.raises(film.MediaError) as refused:
            film.scan(path)
        assert str(refused.value) == guided.i18n.msg(key)


HAIR, SKIN = ("#1c1818", "#523626", "#c4a068", "#96948f"), ("#f3d4be", "#e5b899", "#cd9874", "#ac7652", "#7a4e34", "#523528")
HEAD = [.4, .3, .2, .45]


def room(skin, hair, x=.4, noise=0):
    """The same room every time, another person in it."""
    image = Image.new("RGB", (640, 360), "#465460")
    draw = ImageDraw.Draw(image)
    draw.rectangle((0, 288, 640, 360), fill="#5a4632")
    left, top, w, h = x*640, .3*360, .2*640, .45*360
    draw.ellipse((left-.12*w, top-.3*h, left+1.12*w, top+.95*h), fill=hair)
    draw.ellipse((left+.02*w, top-.05*h, left+.98*w, top+1.08*h), fill=skin)
    draw.rectangle((left+.02*w, top-.12*h, left+.98*w, top+.12*h), fill=hair)
    grain = np.random.default_rng(noise).integers(-4, 5, (360, 640, 3))
    return Image.fromarray(np.clip(np.asarray(image, np.int16)+grain, 0, 255).astype(np.uint8))


def test_another_person_in_the_same_room_is_never_changed():
    """Jump cut or short gap, same background: too small a change for a cut of the whole picture."""
    people = [(skin, hair) for skin in SKIN for hair in HAIR[::2]]
    for gap in (0, 6):
        wrong = total = 0
        for i, one in enumerate(people):
            for other in people[i+1:]:
                frames = [room(*one, noise=n) for n in range(4)]+[room(*other, noise=n) for n in range(4, 8)]
                boxes = [[HEAD]]*4+[[HEAD]]*4
                if gap:
                    empty = Image.new("RGB", (640, 360), "#465460")
                    frames[4:4], boxes[4:4] = [empty]*gap, [[]]*gap
                _, found = follow(frames, boxes, [(0, (.5, .5))])
                assert all(found[:4])
                total += 1
                wrong += any(found[4:])
        assert wrong == 0, (gap, wrong, total)


def test_the_same_person_stays_chosen_while_moving_and_after_a_gap():
    jitter = np.random.default_rng(5)

    def near(x):
        dx, dy, dw, dh = jitter.normal(0, .015, 4)
        return [x+dx*.2, .3+dy*.45, .2*(1+dw), .45*(1+dh)]
    places = [.4+.1*np.sin(i/8) for i in range(100)]
    frames = [room(SKIN[2], HAIR[1], x, i) for i, x in enumerate(places)]
    boxes = [[near(x)] for x in places]
    who, found = follow(frames, boxes, [(0, (.5, .5))])
    assert sum(map(bool, found)) >= 97 and who.stopped_at is None
    boxes[60:68] = [[]]*8
    who, found = follow(frames, boxes, [(0, (.5, .5))])
    assert not any(found[60:68]) and sum(map(bool, found)) >= 88 and all(found[75:]) and who.stopped_at is None


def test_frames_without_speech_are_not_counted_as_changed(client, monkeypatch, tmp_path):
    frame = Image.new("RGB", (512, 512), "gray")

    async def run():
        who = lipsync.Follow([(0, (.5, .5))], lambda at: at < 1.5)

        async def find():
            return [[.4, .4, .2, .2]]
        boxes = [await who.step(frame, Fraction(i, 25), Fraction(1, 25), find) for i in range(100)]
        return who, boxes
    who, boxes = asyncio.run(run())
    assert who.synced == sum(map(bool, boxes)) == 38 and who.skipped == 62 and not who.hopeless
    assert [s["state"] for s in who.view()["segments"]] == ["synced", "silent"]
    # A breath counts as skipped, but does not fill the list with passages
    who = lipsync.Follow([(0, (.5, .5))], lambda at: at % 1 < .7)

    async def talk():
        async def find():
            return [[.4, .4, .2, .2]]
        for i in range(100):
            await who.step(frame, Fraction(i, 25), Fraction(1, 25), find)
    asyncio.run(talk())
    assert who.skipped == 28 and [s["state"] for s in who.segments] == ["synced", "silent"]
    mel = lipsync.spectrogram((26000*np.sin(np.arange(24000)*.17)).astype(np.int16))
    assert lipsync.speech(mel, .4) is not None and lipsync.speech(mel, 3) is None


def test_a_voice_track_without_speech_at_the_face_names_that(client, monkeypatch, tmp_path):
    lip_setup(client, monkeypatch, lambda i: FACE)
    monkeypatch.setattr(lipsync, "speech", lambda *_: None)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128))]*10, rate=25)
    response = client.post(guided.ENDPOINT, content=body_bytes(source.read_bytes(), model=LIP, kind="video", rights=True))
    assert response.status_code == 422 and response.json()["detail"] == guided.i18n.msg("guided.silent")


def test_one_part_of_the_picture_can_be_a_cut():
    first, second = [room(SKIN[1], HAIR[0], noise=n) for n in range(5)], [room(SKIN[4], HAIR[2], noise=n) for n in range(5)]
    whole, parts = film.Cuts(), film.Cuts(parts=True)
    assert not any(whole.add(frame) for frame in first+second)
    assert [i for i, frame in enumerate(first+second) if parts.add(frame)] == [5]
    # Something large moves from the first frame on
    sweep = film.Cuts(parts=True)
    moving = [Image.new("RGB", (320, 180), "#465460") for _ in range(8)]
    for i, frame in enumerate(moving):
        ImageDraw.Draw(frame).rectangle((i*30, 40, i*30+90, 150), fill="white")
    assert not any(sweep.add(frame) for frame in moving)
    pan = film.Cuts(parts=True)
    wide = scene((2000, 180))
    assert not any(pan.add(wide.crop((i*10, 0, i*10+320, 180))) for i in range(50))


def test_every_unusable_video_gets_its_own_reason(tmp_path):
    noise = np.random.default_rng(1)
    pictures = [Image.fromarray(noise.integers(0, 256, (128, 192, 3), np.uint8)) for _ in range(50)]
    source = write_clip(tmp_path/"full.mp4", pictures, rate=25)
    data = source.read_bytes()
    assert film.scan(source)[0] == 50 and film.has_index(source)
    quick = write_clip(tmp_path/"quick.mp4", pictures, rate=25, options={"movflags": "faststart"}).read_bytes()
    sound = tmp_path/"sound.mp4"
    with av.open(str(sound), "w") as out:
        track = out.add_stream("aac", rate=48000)
        part = av.AudioFrame.from_ndarray(np.zeros((2, 1024), np.float32), format="fltp", layout="stereo")
        part.sample_rate, part.pts = 48000, 0
        out.mux(track.encode(part))
        out.mux(track.encode())
    cases = {"film.cut_off": [data[:-200], quick[:-30]], "film.container": [b"", b"just text", b"RIFF1234AVI LIST"],
             "film.no_picture": [sound.read_bytes()]}
    for key, files in cases.items():
        for content in files:
            path = tmp_path/"case"
            path.write_bytes(content)
            with pytest.raises(film.MediaError) as refused:
                film.scan(path)
            assert str(refused.value) == guided.i18n.msg(key), (key, len(content))
    with pytest.raises(film.MediaError) as refused:
        temporal.reference_audio(source)
    assert str(refused.value) == guided.i18n.msg("film.no_sound")


def test_a_job_is_visible_before_its_first_frame(client, monkeypatch, tmp_path):
    fake_flux(client, monkeypatch, ECHO)
    studio, seen = client.app.state.studio, []
    run = guided.run

    async def watched(*args):
        seen.append(dict(studio.media_job))
        assert studio.status()["workbench_clip"] is True
        return await run(*args)
    monkeypatch.setattr(guided, "run", watched)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128))]*3)
    for headers in ({}, {"accept": creative.STREAM}):
        assert client.post(guided.ENDPOINT, content=body_bytes(source.read_bytes(), model=FLUX, kind="video"),
                           headers=headers).status_code == 200
    assert [job["done"] for job in seen] == [0, 0] and studio.media_job is None


def test_two_people_who_cross_never_swap_the_chosen_one():
    """The front person hides the other one: for some frames the detector sees one face only."""
    for one, other in (((SKIN[0], HAIR[2]), (SKIN[1], HAIR[2])), ((SKIN[1], HAIR[2]), (SKIN[0], HAIR[3])),
                       ((SKIN[2], HAIR[1]), (SKIN[3], HAIR[0]))):
        frames, boxes, places = [], [], []
        for i in range(60):
            a, b = .12+.56*i/60, .68-.56*i/60
            frame = room(*one, a, i)
            mask = Image.new("L", frame.size)
            ImageDraw.Draw(mask).ellipse((b*640-.12*128, .3*360-.3*162, b*640+1.12*128, .3*360+1.08*162), fill=255)
            frame.paste(room(*other, b, i), mask=mask)
            frames.append(frame)
            boxes.append(([] if abs(a-b) < .11 else [[a, .3, .2, .45]])+[[b, .3, .2, .45]])
            places.append((a, b))
        who, found = follow(frames, boxes, [(0, (.22, .5))])
        assert all(found[:15])
        assert not [i for i, box in enumerate(found) if box and abs(box[0]-places[i][1]) < abs(box[0]-places[i][0])]


def test_a_converted_hdr_clip_is_named(client, monkeypatch, tmp_path):
    import av
    hevc = "hevc_videotoolbox" if "hevc_videotoolbox" in av.codecs_available else "libx265"
    fake_flux(client, monkeypatch, ECHO)
    for tags, hdr in (((9, 9, 18, 1), True), ((1, 1, 1, 1), None)):
        source = write_clip(tmp_path/"clip.mp4", [scene((192, 128))]*3, codec=hevc, tags=tags)
        response = client.post(guided.ENDPOINT, content=body_bytes(source.read_bytes(), model=FLUX, kind="video"),
                               headers={"accept": creative.STREAM})
        result = json.loads(next(line for line in response.content.splitlines() if b'"frames"' in line))
        assert result.get("hdr") is hdr


def test_a_finished_film_waits_until_the_window_confirms(client, monkeypatch, tmp_path):
    studio = fake_flux(client, monkeypatch, ECHO)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128), i*5) for i in range(3)], rate=8).read_bytes()
    answer = client.post(guided.ENDPOINT, content=body_bytes(source, model=FLUX, kind="video"),
                         headers={"accept": creative.STREAM})
    end = answer.content.index(b"\n", answer.content.index(b'"size"'))
    head, data = json.loads(answer.content[answer.content.rfind(b"\n", 0, end)+1:end]), answer.content[end+1:]
    root = studio.settings.data_path("films")
    # The window said nothing yet: it is there, complete, and can be asked for as often as needed
    film, = client.get(films.ENDPOINT).json()["films"]
    assert film["id"] == head["kept"] and film["size"] == len(data) == head["size"]
    for _ in range(2):
        again = client.get(f"{films.ENDPOINT}/{head['kept']}")
        assert again.content == data and again.headers["content-type"] == "video/mp4"
    assert client.delete(f"{films.ENDPOINT}/{head['kept']}").json() == {"removed": True}
    assert client.get(films.ENDPOINT).json() == {"films": []} and list(root.iterdir()) == []
    assert client.get(f"{films.ENDPOINT}/{head['kept']}").status_code == 404


def test_only_real_films_are_kept_and_only_three(settings, tmp_path):
    header = {"media": "video/mp4", "frames": 1}
    outside = tmp_path/"outside"
    outside.mkdir()
    (outside/"film.mp4").write_bytes(b"x")
    ids = []
    for i in range(5):
        path = tmp_path/f"{i}.mp4"
        path.write_bytes(bytes([i]))
        token, place = films.shelve(settings, path, header, f"Film {i}")
        assert not path.exists() and place.read_bytes() == bytes([i])
        assert token not in [f["id"] for f in films.waiting(settings)]  # still on its way
        films.sent(token)
        note = settings.data_path("films")/token/films.NOTE
        note.write_text(json.dumps({**json.loads(note.read_text()), "at": f"2026-01-0{i+1}T00:00:00"}))
        ids.append(token)
    assert [f["id"] for f in films.waiting(settings)] == ids[:1:-1]
    (settings.data_path("films")/("0"*16)).symlink_to(outside)
    for bad in ("0"*16, "..", "../chats", "x"):
        with pytest.raises(HTTPException):
            films._folder(settings, bad)
    assert not films.is_film({"media": "image/png"}) and (outside/"film.mp4").exists()


def test_a_full_disk_does_not_cost_the_film(client, monkeypatch, tmp_path):
    fake_flux(client, monkeypatch, ECHO)

    def full(*_):
        raise OSError(28, "No space left on device")
    monkeypatch.setattr(films, "write_json", full)
    source = write_clip(tmp_path/"clip.mp4", [scene((192, 128))]*3, rate=8).read_bytes()
    answer = client.post(guided.ENDPOINT, content=body_bytes(source, model=FLUX, kind="video"),
                         headers={"accept": creative.STREAM})
    assert b'"size"' in answer.content and b'"kept"' not in answer.content and b"ftyp" in answer.content
    assert client.get(films.ENDPOINT).json() == {"films": []}


@pytest.mark.parametrize("system,codec", [("macos", "h264_videotoolbox"), ("windows", "libx264"), ("linux", "libx264")])
def test_the_encoder_of_each_system_writes_a_playable_clip(tmp_path, monkeypatch, system, codec):
    import av
    if system == "macos" and sys.platform != "darwin":
        pytest.skip("hardware encoder of the Mac")
    with platform_support.simulate_os(system):
        chosen = platform_support.h264_encoder()
    assert chosen[0] == codec
    source = write_clip(tmp_path/"source.mp4", [scene((320, 192), n) for n in range(5)], codec="mpeg4")
    monkeypatch.setattr(platform_support, "h264_encoder", lambda: chosen)
    movie = film.Movie(source, tmp_path/"out.mp4", 320)
    while item := movie.next():
        movie.push(*item)
    movie.finish()
    movie.stack.close()
    with av.open(str(tmp_path/"out.mp4")) as result:
        assert result.streams.video[0].codec_context.name == "h264"
        assert len(list(result.decode(video=0))) == 5
