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


def untagged(path, frames):
    """As Draw Things writes it: BT.709, and the file does not say so."""
    with pytest.MonkeyPatch.context() as patch:
        plain = picture_film._writer

        def writer(target, size, fps, bit_rate):
            track = plain(target, size, fps, bit_rate)
            track.cctx.color_primaries = track.cctx.color_trc = track.cctx.colorspace = 2
            return track
        patch.setattr(picture_film, "_writer", writer)
        convert = film.video_frame

        def frame(image):
            made = convert(image)
            made.colorspace = made.color_trc = made.color_primaries = 2
            return made
        patch.setattr(film, "video_frame", frame)
        return mp4(path, frames, 12_000_000)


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


def test_a_film_of_two_half_pictures_is_left_alone(tmp_path):
    """An old camcorder: each frame holds two moments, in alternate lines. With a camera that tilts this looks smoother
    with exchanged pixels."""
    half = []
    for seed in range(4):
        first = scene((720, 576), seed)
        for down, right in ((8, 0), (3, 0), (0, 4), (0, 12), (5, 9), (8, 1)):
            film_frame = first.copy()
            film_frame[1::2] = np.roll(first, (down, right), (0, 1))[1::2]
            half.append(film_frame)
    assert not any(wan_clips.crossed([frame]) for frame in half)
    assert not any(wan_clips.crossed([frame]) for frame in read(mp4(tmp_path/"a.mp4", half)))
    images = [(Image.fromarray(frame), n/25) for n, frame in enumerate(half)]
    assert all(a is b for (a, _), (b, _) in zip(wan_clips.put_right(images), images, strict=True))
    assert wan_clips.straight(images[0][0]) is images[0][0]


@pytest.mark.parametrize("turned", [False, True])
def test_edges_in_one_direction_are_enough(turned):
    """A row of poles, or a horizon."""
    lines = np.repeat(np.random.default_rng(3).integers(0, 256, 120), 7)[:832].astype(np.uint8)
    poles = np.repeat(np.broadcast_to(lines[None, :, None], (832, 832, 1)), 3, axis=2)
    poles = poles.transpose(1, 0, 2).copy() if turned else poles
    assert wan_clips.crossed([poles]) is False and wan_clips.crossed([wan_clips.uncrossed(poles)]) is True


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


def test_stripes_that_repeat_in_every_cell_go_and_the_picture_stays():
    clip = moving(scene((840, 500)), 9)
    cell = Image.fromarray(np.random.default_rng(5).normal(0, 1, (8, 8)).astype(np.float32)).resize((16, 16), Image.Resampling.BICUBIC)
    lines = np.tile(np.asarray(cell), (32, 53))[:500, :840, None]
    y = np.arange(500)[:, None, None]
    striped = [np.clip(frame+lines*(1+y/250)*at/2+.5, 0, 255).astype(np.uint8) for at, frame in enumerate(clip)]

    def off(frames):
        return np.abs(np.stack(frames)[:, :496, :832].astype(float)-np.stack(clip)[:, :496, :832]).mean(axis=(1, 2, 3))
    assert (off(wan_clips.plain(striped))[2:] < off(striped)[2:]*.4).all()
    assert off(wan_clips.plain(clip)).max() < .1
    assert np.array_equal(wan_clips.plain(clip[:1])[0].shape, clip[0].shape)


def test_what_the_model_drew_differently_comes_bit_by_bit_and_moves_along():
    """Measured on a Mac at the joints of a 6 second clip: a jump of 7.2 and 6.1 levels, between other frames 1.7."""
    start, size = scene((320, 192), 1), (320, 192)
    stamp = scene(size, 5)
    new = np.where(np.kron(np.random.default_rng(2).random((12, 20)) < .3, np.ones((16, 16)))[..., None] > 0, stamp, start).astype(np.uint8)
    clip = [np.roll(new, 2*i, axis=1) for i in range(33)]  # the same scene with other details, and it moves to the right
    steps = [off(a, b) for a, b in zip(clip, clip[1:], strict=False)]
    assert off(start, clip[0]) > 1.5*max(steps)
    shown = wan_clips.led_over(clip, start)
    assert off(shown[0], start) == 0 and len(shown) == len(clip)
    assert max(off(a, b) for a, b in zip(shown, shown[1:], strict=False)) < 1.35*max(steps)
    assert all(a is b for a, b in zip(shown[wan_clips.LEAD:], clip[wan_clips.LEAD:], strict=True))
    # halfway a detail of the start picture stands where it has moved to, and not where it was
    inner = slice(16, -16), slice(40, -16)
    moved, still = (np.abs(shown[6].astype(int)-other)[inner].mean() for other in (np.roll(start, 12, axis=1), start))
    assert moved < .5*still
    # the model draws a place anew: the detail of the start picture goes over some frames and not at once
    place = scene(size, 7)//2+60
    left = [off(shown, place) for shown in wan_clips.led_over([start//2+60]+[place]*5, start)]
    assert left[1] > 10 and left[2] > 4 and left[3] < 1
    # another scene right after the first frame: nothing of the start picture is left in it
    other = scene(size, 9)
    assert off(wan_clips.led_over([new]+[other]*3, start)[2], other) < 6


def test_what_only_the_start_picture_shows_stays_where_it_belongs():
    def wrong(shown, frame):
        return np.abs(shown.astype(int)-frame).mean(axis=2) > 20
    # something at the left edge that the clip has not, and the camera moves on: it is not drawn on into what comes into view,
    # nor does it stay there on sand, where nothing tells how far the camera has moved
    noise = np.random.default_rng(1)
    for cells, contrast in (((4, 8, 16), 20), ((2, 4), 6)):
        stones = sum(np.asarray(Image.fromarray(noise.integers(0, 256, (192//cell, 640//cell), np.uint8)).resize((640, 192), Image.Resampling.BICUBIC)).astype(float)
                     for cell in cells)
        stones = np.clip(150+(stones-stones.mean())/stones.std()*contrast, 0, 255).astype(np.uint8)
        wall = np.repeat(stones[..., None], 3, axis=2)
        clip = [wall[:, 300-6*i:620-6*i] for i in range(16)]
        start = clip[0].copy()
        start[60:130, :12] = (60, 40, 30)
        shown = wan_clips.led_over(clip, start)
        assert max(wrong(shown[i], clip[i])[:, :6*i-10].mean() for i in range(4, 16)) < .04
    # a red ball as light as the lawn rolls on. In the start picture it has a white stripe: that does not stay on the lawn
    y, x = np.mgrid[:192, :320]
    lawn = np.clip(np.array([70, 150, 60])+scene((320, 192), 3).mean(axis=2, keepdims=True)*.15-19, 0, 255)

    def frame(at, stripe):
        ball = (y-96)**2+(x-90-8*at)**2 < 30**2
        picture = np.where(ball[..., None], (200, 45, 45), lawn)
        return np.where((ball & (np.abs(x-90-8*at) < 9))[..., None] & stripe, 235, picture).astype(np.uint8), ball
    clip, balls = zip(*(frame(at, False) for at in range(16)), strict=True)
    shown = wan_clips.led_over(list(clip), frame(0, True)[0])
    assert max((wrong(shown[i], clip[i]) & ~balls[i]).sum() for i in range(1, 16)) < 60


class Engine:
    """Draw Things with Wan 2.2: the clip shows the start picture moving, and gets dull."""

    def __init__(self, faulty=True, dull=0.):
        self.faulty, self.dull, self.seen, self.made, self.settings = faulty, dull, [], [], []

    async def __call__(self, argv, folder, output, *_):
        size = int(argv[argv.index("--width")+1]), int(argv[argv.index("--height")+1])
        turn = wan_clips.uncrossed if self.faulty else np.asarray
        picture = scene(size, 7)
        if "--image" in argv:
            with Image.open(argv[argv.index("--image")+1]) as start:
                picture = turn(np.asarray(start.convert("RGB")))
        self.seen.append(picture)
        self.settings.append(json.loads(argv[argv.index("--config-json")+1]))
        frames = moving(picture, int(argv[argv.index("--frames")+1]))
        frames = [np.clip((f-120.)*(1-self.dull*min(1, i/8))+120, 0, 255).astype(np.uint8) for i, f in enumerate(frames)]
        untagged(output, [turn(frame) for frame in frames])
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


def test_only_a_clip_from_a_picture_holds_its_colours(wan, tmp_path):
    """Without this setting a bright picture lost 32 of 209 levels within eight frames (measured on a Mac)."""
    engine = wan.runs(Engine())
    render(wan, tmp_path)
    render(wan, tmp_path, scene())
    assert [made.get("colorCalibration") for made in engine.settings] == [None, "lab"]
    assert all(made["shift"] == 5 and made["resolutionDependentShift"] is False for made in engine.settings)


def test_the_colours_of_the_engine_are_read_as_it_wrote_them(wan, tmp_path):
    plain = np.zeros((512, 832, 3), np.uint8)
    for at, colour in enumerate([(200, 40, 40), (40, 160, 50), (40, 60, 190), (187, 187, 187)]):
        plain[:, at*208:] = colour
    clip = untagged(tmp_path/"clip.mp4", [plain]*5)
    assert off(read(clip)[0], plain) > 4  # what a reader takes it for that is not told
    order = wan_clips.Order(tmp_path, tmp_path/"cli")
    order.crossed = False
    made, right = wan_clips.mend(clip, tmp_path/"out.mp4", order, None)
    assert made == clip and right
    assert off(np.asarray(picture_film.last_frame(clip, engine=True)), plain) < 2
    start = tmp_path/"start.png"
    Image.fromarray(plain).save(start)
    made, right = wan_clips.mend(clip, tmp_path/"out.mp4", order, start)
    assert right and off(read(made)[0], plain) < 2.5 and off(read(made)[-1], plain) < 2.5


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
    file = studio.videos.root/f"{first['id']}.json"
    assert wait_for(lambda: json.loads(file.read_text(encoding="utf-8")).get("pixels_right") is True)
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
    assert engine.settings[0]["colorCalibration"] == "lab"
    before, after = read(source), read(tmp_path/"out.mp4")
    assert off(engine.seen[0], before[0]) < 1
    assert wan_clips.crossed(after) is False
    assert contrast(after[16]) > .9*contrast(before[16])


def test_an_old_clip_is_put_right_before_it_is_reworked(tmp_path):
    """From before the repair, still exchanged on the disk, and the canvas has another size than the clip."""
    right = moving(scene((640, 400)), 17)
    source = mp4(tmp_path/"source", [wan_clips.uncrossed(frame) for frame in right], 12_000_000)
    body = guided.Transform(model="wan-2.2-ti2v-5b", kind="video", prompt="x", consent=True, stability=0)
    engine, order = Engine(), wan_clips.Order(tmp_path, tmp_path/"cli")

    async def paint(argv, target, size):
        await engine(argv, tmp_path, target)
    entry = SimpleNamespace(files=[SimpleNamespace(path="m")])
    asyncio.run(temporal.transform(source, tmp_path/"out.mp4", body, tmp_path, entry, SimpleNamespace(binary="cli"),
                                   guided.nothing, asyncio.Event(), paint, None, order))
    size = engine.seen[0].shape[1::-1]
    wanted = film.prepare(Image.fromarray(right[0]), size)
    assert off(engine.seen[0], np.asarray(wanted)) < 3
