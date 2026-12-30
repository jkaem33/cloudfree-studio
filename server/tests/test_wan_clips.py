"""Clips of Wan 2.2 from Draw Things: exchanged pixels are put right, and a clip from a picture does not turn dull."""
import asyncio
import base64
import io
import json
from types import SimpleNamespace

import numpy as np
import pytest
from conftest import wait_for
from PIL import Image

from studio_server import creative, film, guided, picture_film, platform_support, temporal, videos, wan_clips

pytestmark = pytest.mark.usefixtures("on_mac")
SIZE = 832, 512


def scene(size=SIZE, seed=1, contrast=1.):
    """Something with soft areas and clear edges, like a photo."""
    noise = np.random.default_rng(seed)
    rough = Image.fromarray(noise.integers(0, 256, (size[1]//32, size[0]//32, 3), np.uint8)).resize(size, Image.Resampling.BICUBIC)
    y, x = np.mgrid[:size[1], :size[0]]
    pixels = np.asarray(rough).astype(np.float32)*.5
    for _ in range(12):
        cx, cy, r = noise.integers(0, size[0]), noise.integers(0, size[1]), noise.integers(15, 60)
        pixels[(x-cx)**2+(y-cy)**2 < r*r] = noise.integers(0, 256, 3)
    return np.clip((pixels-128)*contrast+128, 0, 255).astype(np.uint8)


def moving(picture, frames):
    return [np.roll(picture, 2*i, axis=1) for i in range(frames)]


def mp4(path, frames, bit_rate=6_000_000):
    """x264 on every system, so that the pictures are the same everywhere."""
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(platform_support, "h264_encoder", lambda: ("libx264", {"preset": "veryfast"}))
        picture_film.write(frames, path, 24, bit_rate)
    return path


def read(path):
    return [np.asarray(film.picture(frame)) for frame in picture_film.frames(path)]


def off(a, b):
    """The mean difference of two pictures in levels."""
    return float(np.abs(a.astype(int)-b).mean())


@pytest.mark.parametrize("size", [(4, 4), (5, 4), (4, 5), (7, 3), (1, 1), (832, 512)])
def test_two_pixels_of_every_whole_block_are_exchanged(size):
    pixels = np.random.default_rng(0).integers(0, 256, (size[1], size[0], 3), np.uint8)
    expected = pixels.copy()
    for y in range(0, size[1]-1, 2) if size != SIZE else ():
        for x in range(0, size[0]-1, 2):
            expected[y, x+1], expected[y+1, x] = pixels[y+1, x], pixels[y, x+1]
    before, mixed = pixels.copy(), wan_clips.uncrossed(pixels)
    assert size == SIZE or (mixed == expected).all()
    assert (wan_clips.uncrossed(mixed) == pixels).all() and (pixels == before).all()


def test_the_order_is_measured_also_behind_a_video_encoder(tmp_path):
    for seed in range(4):
        right = moving(scene(seed=seed), 9)
        mixed = [wan_clips.uncrossed(frame) for frame in right]
        for bits in (6_000_000, 2_000_000):
            assert wan_clips.crossed(read(mp4(tmp_path/"a.mp4", right, bits))) is False
            assert wan_clips.crossed(read(mp4(tmp_path/"b.mp4", mixed, bits))) is True
    flat = np.full((512, 832, 3), 90, np.uint8)
    slope = np.broadcast_to((np.arange(832)*255//832).astype(np.uint8)[None, :, None], (512, 832, 3))
    noise = np.random.default_rng(0).integers(0, 256, (512, 832, 3), np.uint8)
    assert [wan_clips.crossed([picture]) for picture in (flat, slope, noise)] == [None]*3


def test_the_last_answer_counts_for_this_build_of_the_engine(tmp_path):
    binary = tmp_path/"cli"
    binary.write_bytes(b"one")
    right = [scene()]
    mixed = [wan_clips.uncrossed(right[0])]
    flat = [np.zeros((64, 64, 3), np.uint8)]
    order = wan_clips.Order(tmp_path, binary)
    assert order.crossed and order.judge(mixed) and order.judge(flat)
    assert not order.path.exists()  # nothing new was learned
    assert order.judge(right) is False and order.judge(flat) is False
    assert wan_clips.Order(tmp_path, binary).crossed is False
    binary.write_bytes(b"another build")
    assert wan_clips.Order(tmp_path, binary).crossed is True
    for broken in ("{", "[]", '{"crossed": false}'):
        order.path.write_text(broken)
        assert wan_clips.Order(tmp_path, binary).crossed is True
    assert wan_clips.Order(tmp_path, tmp_path/"gone").crossed is True


def contrast(frame):
    return float(frame.astype(float).std(axis=(0, 1)).mean())


def test_a_clip_from_a_picture_keeps_its_contrast_and_colour():
    start = scene()
    fade = np.interp(range(33), (0, 8), (1, .71))  # measured: 79 to 56 within eight frames
    dull = [np.clip((f-110.)*c+110-10*(1-c), 0, 255).astype(np.uint8) for f, c in zip(moving(start, 33), fade, strict=True)]
    fixed = wan_clips.steady(dull, start)
    assert contrast(dull[-1]) < .73*contrast(start)
    kept = [contrast(frame)/contrast(start) for frame in fixed]
    assert min(kept) > .9 and max(kept) < 1.05
    assert max(np.abs(np.diff(kept))) < .03  # no flicker
    assert off(fixed[0], dull[0]) < .6
    # nothing to do: the same frames
    calm = moving(start, 5)
    assert all(a is b for a, b in zip(wan_clips.steady(calm, start), calm, strict=True))


def test_a_change_of_light_in_the_scene_stays():
    start = scene()
    night = [(frame*level).astype(np.uint8) for frame, level in zip(moving(start, 49), np.linspace(1, .1, 49), strict=True)]
    shown = wan_clips.steady(night, start)
    light = [frame.mean() for frame in shown]
    assert light[-1] < .25*light[0] and max(np.diff(light)) < .5  # it only gets darker
    blink = [np.clip(frame*(1.2 if i % 2 else 1), 0, 255).astype(np.uint8) for i, frame in enumerate(moving(start, 20))]
    seen = [frame.mean() for frame in wan_clips.steady(blink, start)]
    assert np.abs(np.diff(seen))[3:-3].min() > .5*np.abs(np.diff([frame.mean() for frame in blink]))[3:-3].min()


def test_the_joint_of_two_parts_does_not_jump():
    start = scene()
    other = [np.clip(frame*.9+20, 0, 255).astype(np.uint8) for frame in moving(start, 49)]
    joined = wan_clips.steady(other, start)
    assert abs(joined[0].mean()-start.mean()) < 3 < abs(other[0].mean()-start.mean())
    assert abs(joined[-1].mean()-other[-1].mean()) < 1.5  # and later it looks as the model made it


class Engine:
    """Draw Things with Wan 2.2: the clip shows the start picture moving, and gets dull."""

    def __init__(self, faulty=True, dull=0.):
        self.faulty, self.dull, self.seen, self.made = faulty, dull, [], []

    async def __call__(self, argv, folder, output, *_):
        size = int(argv[argv.index("--width")+1]), int(argv[argv.index("--height")+1])
        turn = wan_clips.uncrossed if self.faulty else np.asarray
        picture = scene(size, 7)
        if "--image" in argv:
            with Image.open(argv[argv.index("--image")+1]) as start:
                picture = turn(np.asarray(start.convert("RGB")))
        self.seen.append(picture)
        frames = moving(picture, int(argv[argv.index("--frames")+1]))
        frames = [np.clip((f-120.)*(1-self.dull*min(1, i/8))+120, 0, 255).astype(np.uint8) for i, f in enumerate(frames)]
        mp4(output, [turn(frame) for frame in frames], 12_000_000)
        self.made.append(output.read_bytes())
        return 2, output


@pytest.fixture
def wan(client, monkeypatch):
    """The client with Wan 2.2 installed. `client.runs(engine)` says who renders."""
    studio = client.app.state.studio
    manager = studio.models
    monkeypatch.setattr(creative.platform_support, "IS_MACOS", True)
    monkeypatch.setattr(manager, "entry_verified", lambda e: e.id == "wan-2.2-ti2v-5b")
    monkeypatch.setattr(manager.state, "license_accepted", lambda e: e.role == "video")
    monkeypatch.setattr(creative, "stage_models", lambda root, folder, *args, **more: folder)
    monkeypatch.setattr(videos, "RETRY", (.05, .05, .05))

    def runs(engine):
        monkeypatch.setattr(studio.engine, "_run", engine)
        return engine
    client.runs = runs
    return client


def png(pixels):
    data = io.BytesIO()
    Image.fromarray(pixels).save(data, "PNG")
    return data.getvalue()


def render(client, tmp_path, image=None):
    item, = client.get(creative.ENDPOINT).json()
    body = dict(name=item["name"], sha256=item["sha256"], license=item["license"], consent=True, prompt="A meadow")
    if image is not None:
        body["image"] = base64.b64encode(png(image)).decode()
    answer = client.post(creative.ENDPOINT, json=body)
    assert answer.status_code == 200, answer.text
    path = tmp_path/"answer.mp4"
    path.write_bytes(answer.content)
    return answer, read(path)


def test_start_picture_and_frames_are_put_right(wan, tmp_path):
    start, engine = scene(), wan.runs(Engine(dull=.29))
    answer, frames = render(wan, tmp_path, start)
    assert off(engine.seen[0], start) == 0  # what the engine reads is the picture
    assert answer.headers[wan_clips.RIGHT] and len(frames) == 17
    for at in (0, 8, 16):
        assert off(frames[at], np.roll(start, 2*at, axis=1)) < 6 and wan_clips.crossed([frames[at]]) is False
    assert contrast(frames[-1]) > .9*contrast(start)
    # a frame of a clip from before the repair as the start picture: put right first
    render(wan, tmp_path, wan_clips.uncrossed(start))
    assert off(engine.seen[1], start) == 0


def test_a_repaired_engine_is_noticed_and_its_clip_stays_as_it_is(wan, tmp_path):
    engine = wan.runs(Engine(faulty=False))
    answer, _ = render(wan, tmp_path)
    assert answer.content == engine.made[0] and answer.headers[wan_clips.RIGHT]
    start = scene()
    _, frames = render(wan, tmp_path, start)
    assert off(engine.seen[1], start) == 0 and off(frames[0], start) < 6


def test_a_clip_nobody_can_read_is_not_lost(wan, tmp_path):
    async def broken(argv, folder, output, *_):
        output.write_bytes(b"0000ftypisom00000000")
        return 2, output
    wan.runs(broken)
    item, = wan.get(creative.ENDPOINT).json()
    answer = wan.post(creative.ENDPOINT, json=dict(name=item["name"], sha256=item["sha256"], license=item["license"], consent=True, prompt="x"))
    assert answer.content == b"0000ftypisom00000000" and wan_clips.RIGHT not in answer.headers


def ordered(client, **more):
    answer = client.post(videos.ENDPOINT, json={"prompt": "A meadow", "length": 1, **more})
    assert answer.status_code == 201, answer.text
    row = client.app.state.studio.videos.rows[answer.json()["id"]]
    assert wait_for(lambda: row["state"] in ("done", "failed"), 30) and row["state"] == "done", row
    return row


def test_a_new_clip_goes_on_from_an_old_one_that_is_still_wrong_on_the_disk(wan):
    studio, engine = wan.app.state.studio, wan.runs(Engine())
    first = ordered(wan)
    note = json.loads((studio.videos.root/f"{first['id']}.json").read_text(encoding="utf-8"))
    assert note["pixels_right"] is True
    path = studio.videos.film(first)
    last = read(path)[-1]
    second = ordered(wan, from_video=first["id"])
    assert off(engine.seen[1], last) < 1
    # the same clip the way an earlier version left it
    mp4(path, [wan_clips.uncrossed(frame) for frame in read(path)], 20_000_000)
    del first["pixels_right"]
    ordered(wan, from_video=first["id"])
    assert off(engine.seen[2], last) < 3 and wan_clips.crossed([engine.seen[2]]) is False
    # a flat one cannot be measured: what is known of its engine counts
    pixels = np.full((512, 832, 3), 90, np.uint8)
    pixels[100, 101] = 200
    mp4(path, [pixels]*9, 20_000_000)
    assert off(np.asarray(wan_clips.last_frame(path)), wan_clips.uncrossed(read(path)[-1])) == 0
    # and one that was made right is not touched, however it looks
    path = studio.videos.film(second)
    mp4(path, [wan_clips.uncrossed(frame) for frame in read(path)], 20_000_000)
    assert not studio.videos._crossed(second)


def test_a_reworked_clip_is_put_right_too(tmp_path):
    source = mp4(tmp_path/"source", moving(scene((512, 320)), 20))
    body = guided.Transform(model="wan-2.2-ti2v-5b", kind="video", prompt="x", consent=True, stability=0)
    engine, order = Engine(dull=.29), wan_clips.Order(tmp_path, tmp_path/"cli")

    async def paint(argv, target, size):
        await engine(argv, tmp_path, target)
    entry = SimpleNamespace(files=[SimpleNamespace(path="m")])
    done = asyncio.run(temporal.transform(source, tmp_path/"out.mp4", body, tmp_path, entry, SimpleNamespace(binary="cli"),
                                          guided.nothing, asyncio.Event(), paint, None, order))
    assert done == 20 and len(engine.seen) == 2
    before, after = read(source), read(tmp_path/"out.mp4")
    assert off(engine.seen[0], before[0]) < 1
    assert wan_clips.crossed(after) is False
    assert contrast(after[16]) > .9*contrast(before[16])
