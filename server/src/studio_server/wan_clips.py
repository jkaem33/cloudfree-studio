"""What Draw Things does to the clips of Wan 2.2 TI2V 5B, and how Studio puts it right.

The engine exchanges two pixels in every block of 2 x 2, the upper right and the lower left one: when it reads the
start picture, and again in every frame it writes. So it gets the start picture exchanged, and the frames are
exchanged back. A later engine may be repaired: every clip is measured, and the answer counts for the start picture
of the next one (`Order`).

A clip from a picture also turns dull and dark after its first frames, because the picture is only the template for all
of them. The engine can hold its colours (`HOLD_COLOURS`); `steady` takes back what is left and leads over at the joints.
For the same reason the first frame is not the picture but a new drawing of it, with other details: `led_over`. And fine
stripes come up that repeat in every cell of the model, and that the next clip takes over from its start picture: `plain`.
"""
import logging
from collections import deque
from fractions import Fraction

import numpy as np
from PIL import Image

from . import film, picture_film
from .storage import read_json, write_json

log = logging.getLogger("studio.wan_clips")
RIGHT = "X-Studio-Pixels"  # header of a clip whose pixels were looked at and are in order
HOLD_COLOURS = {"colorCalibration": "lab"}  # setting of the engine for a run with a start picture
SAMPLES = 8  # about so many frames are measured
EDGE = 24  # steps below this (8 levels a channel) say more about the video encoder than about the picture
MARGIN = 1.1  # so much smoother one order has to be than the other
BIT_RATE = 20_000_000  # about two bits a pixel: nobody sees the loss of this encoding
# How far a clip may drift before it counts as a change of light in the scene, which stays as it is
CONTRAST, BRIGHTNESS = .8, 24.  # logarithm of the contrast, levels
CELL = 16  # pixels of a picture that the model keeps as one, across and down
STRIPES = 20  # levels: what stands out more than this is something in the picture
LEAD = 24  # frames in which a clip leads over from the look of its start picture to its own


def uncrossed(pixels):
    """The two pixels of every whole block exchanged. Done twice, the picture is the same again."""
    height, width = (side//2*2 for side in pixels.shape[:2])
    right = pixels.copy()
    right[0:height:2, 1:width:2] = pixels[1:height:2, 0:width:2]
    right[1:height:2, 0:width:2] = pixels[0:height:2, 1:width:2]
    return right


def _steps(light):
    """The edges from block to block, to the right and down. Those inside a block are the same in both orders."""
    across, down = np.abs(light[:, 2::2]-light[:, 1:-1:2]), np.abs(light[2::2]-light[1:-1:2])
    return np.array([np.maximum(across-EDGE, 0).sum(), np.maximum(down-EDGE, 0).sum()], np.int64)


def crossed(frames):
    """Are the pixels exchanged? A picture is smoother in the right order. None if it cannot be told (a flat one).

    An exchange makes edges in both directions. The film of an old camcorder shows two moments in alternate lines: that
    looks alike, but only from line to line."""
    now = right = np.zeros(2, np.int64)
    size = 0
    for frame in frames:
        light = frame.sum(axis=2, dtype=np.int32)
        now, right, size = now+_steps(light), right+_steps(uncrossed(light)), size+light.size
    both, (now, right) = (now > right).all(), (now.sum(), right.sum())
    if max(now, right) < .05*size:
        return None
    return True if both and now > right*MARGIN else False if right > now*MARGIN else None


def straight(image):
    """A picture for the start of a clip. A frame of a clip from before this repair is put right first."""
    pixels = np.asarray(image.convert("RGB"))
    return Image.fromarray(uncrossed(pixels)) if crossed([pixels]) else image


def start_picture(image, crossed):
    """The start picture the way the engine wants it."""
    return Image.fromarray(uncrossed(np.asarray(image.convert("RGB")))) if crossed else image


class Order:
    """Does this build of the engine exchange pixels? The last answer that was measured, until then yes, as in the
    version of the catalog."""

    def __init__(self, folder, binary):
        self.path = folder/"pixel-order.json"
        try:
            stat = binary.stat()
            self.build = [str(binary), stat.st_size, stat.st_mtime_ns]
        except OSError:
            self.build = [str(binary)]
        saved = read_json(self.path)
        known = isinstance(saved, dict) and saved.get("build") == self.build
        self.crossed = not (known and saved.get("crossed") is False)

    def judge(self, frames):
        """Is this clip exchanged? What cannot be told goes by what is known."""
        found = crossed(frames[::max(1, len(frames)//SAMPLES)])
        if found is not None and found != self.crossed:
            self.crossed = found
            log.info("Draw Things %s pixels in clips", "exchanges" if found else "no longer exchanges")
            try:
                write_json(self.path, {"build": self.build, "crossed": found})
            except OSError as exc:
                log.warning("%s could not be written: %s", self.path.name, type(exc).__name__)
        return self.crossed


def _look(pixels):
    """(brightness, logarithm of the contrast) of each channel."""
    part = pixels[::2, ::2].reshape(-1, 3).astype(np.float32)
    return np.stack([part.mean(axis=0), np.log(part.std(axis=0)+1)])


def steady(frames, start=None):
    """The frames without the drift of brightness, contrast and colour that sets in after the first one.

    With `start`, the picture the clip came from, the first second also leads over from its look: nothing jumps where
    two parts meet. A small drift is taken back almost whole, a large one not at all: that is the scene.
    """
    looks = np.stack([_look(frame) for frame in frames])
    wanted = np.broadcast_to(looks[0], looks.shape).copy()
    if start is not None:
        wanted += (_look(start)-looks[0])*np.maximum(0, 1-np.arange(len(frames))/LEAD)[:, None, None]
    drift = wanted-looks
    limit = np.array([BRIGHTNESS, CONTRAST])[:, None]
    drift *= np.exp(-(drift/limit)**2)
    result = []
    for at, frame in enumerate(frames):
        # The mean of the neighbours: no flicker. At both ends nothing is there to lean on
        reach = min(4, at, len(frames)-1-at)
        shift, contrast = drift[at-reach:at+reach+1].mean(axis=0)
        if max(np.abs(shift).max(), 100*np.abs(contrast).max()) < .5:
            result.append(frame)
            continue
        levels = np.arange(256)[:, None]
        table = np.clip((levels-looks[at, 0])*np.exp(contrast)+looks[at, 0]+shift+.5, 0, 255).astype(np.uint8)
        result.append(np.stack([table[:, channel][frame[..., channel]] for channel in range(3)], axis=2))
    return result


def _around(field, reach):
    """The mean of each cell and those around it, as far as there are any."""
    for axis in (0, 1):
        size = field.shape[axis]
        total = np.concatenate([np.zeros_like(field.take([0], axis)), field.cumsum(axis)], axis)
        low, high = np.maximum(np.arange(size)-reach, 0), np.minimum(np.arange(size)+reach+1, size)
        field = (total.take(high, axis)-total.take(low, axis))/(high-low).reshape((-1, 1) if axis else (-1, 1, 1))
    return field


def _stripes(frame):
    """What repeats in every cell of this frame, place by place. In a photo next to nothing does."""
    down, across = (side//CELL for side in frame.shape[:2])
    light = frame[:down*CELL, :across*CELL].astype(np.float32)
    rest = np.stack([channel-_box(channel, CELL//2) for channel in light.transpose(2, 0, 1)], axis=2)
    cells = rest.reshape(down, CELL, across, CELL, 3).swapaxes(1, 2).reshape(down, across, -1)
    # a smooth cell says more about them than one full of leaves
    weight = 1/((cells**2).mean(axis=2, keepdims=True)+9)
    total = _around(weight, 3)
    part = np.clip(cells, -STRIPES, STRIPES)
    shared = _around(weight*part, 3)/total
    # the mean of a few cells is never quite nothing: only what is more than such a chance counts
    chance = (_around(weight*(part-shared)**2, 3)/total).mean(axis=2, keepdims=True)*_around(weight**2, 3)/total**2/49
    shared *= np.clip(1-2*chance/np.maximum((shared**2).mean(axis=2, keepdims=True), 1e-6), 0, 1)
    # and only as much of it as this place shows
    found, whole = (_around((each*shared).sum(axis=2, keepdims=True), 1) for each in (part, shared))
    shared *= np.clip(found/np.maximum(whole, 1e-6), 0, 1)
    return shared.reshape(down, across, CELL, CELL, 3).swapaxes(1, 2).reshape(light.shape)


def plain(frames):
    """The frames without the stripes of the model. They change slowly, so the neighbours help to tell them."""
    near, result = deque(maxlen=7), []
    for at in range(len(frames)+3):
        if at < len(frames):
            near.append(_stripes(frames[at]))
        elif len(near) > 1:
            near.popleft()
        if at >= 3:
            frame, stripes = frames[at-3], sum(near)/len(near)
            if np.abs(stripes).max() >= .5:
                frame = frame.copy()
                part = frame[:stripes.shape[0], :stripes.shape[1]]
                part[:] = np.clip(part-stripes+.5, 0, 255)
            result.append(frame)
    return result


def _box(field, reach):
    """The mean of the square around each place."""
    padded = np.pad(field, ((reach+1, reach), (reach+1, reach)), mode="edge").astype(np.float64).cumsum(0).cumsum(1)
    side = 2*reach+1
    return ((padded[side:, side:]-padded[:-side, side:]-padded[side:, :-side]+padded[:-side, :-side])/side**2).astype(np.float32)


def _resized(field, size):
    return np.asarray(Image.fromarray(field.astype(np.float32)).resize((size[1], size[0]), Image.Resampling.BILINEAR))


def _taken(field, flow, soft=True):
    """`field` read where each place was before (`flow`: how far away, down and right), between the pixels too.

    `soft` mixes the two next to it, which is quick but takes fine detail away. Otherwise four count (Catmull-Rom)."""
    places = []
    for way, side, place in zip(flow, field.shape[:2], np.indices(field.shape[:2], np.float32)):
        place = (place+way).clip(0, side-1)
        whole = np.minimum(place.astype(np.int32), side-2)
        x = (place-whole).reshape(place.shape+(1,)*(field.ndim-2))
        parts = ((0, 1-x), (1, x)) if soft else ((-1, ((2-x)*x-1)*x/2), (0, ((3*x-5)*x*x+2)/2), (1, ((4-3*x)*x+1)*x/2), (2, (x-1)*x*x/2))
        places.append([((whole+step).clip(0, side-1), share) for step, share in parts])
    return sum(up*sum(across*field[down, right] for right, across in places[1]) for down, up in places[0])


def _followed(first, now, flow):
    """Where each place of `now` was in `first` (light at half the size), beginning with the answer for the frame before."""
    for scale in (8, 4, 2, 1):
        size = tuple(max(8, side//scale) for side in first.shape)
        before, after = _resized(first, size), _resized(now, size)
        part = np.stack([_resized(way, size)/scale for way in flow])
        for _ in range(2):
            moved = _taken(before, part)
            down, right = np.gradient(moved)
            rest = after-moved
            a, b, c = _box(down*down, 3)+4, _box(right*right, 3)+4, _box(down*right, 3)
            y, x = _box(down*rest, 3), _box(right*rest, 3)
            whole = a*b-c*c
            part += np.clip(np.stack([(b*y-c*x)/whole, (a*x-c*y)/whole]), -1, 1)
        part = np.stack([_box(way, 2) for way in part])
        flow = np.stack([_resized(way, first.shape)*scale for way in part])
    return flow


def led_over(frames, start):
    """The frames of a clip that begins as exactly this picture: what the model drew differently comes bit by bit.

    The difference moves along with what is seen in the clip, and ends where something new comes into view."""
    size = frames[0].shape[:2]
    half = tuple(side//2 for side in size)
    looks = [np.stack([_resized(channel, half) for channel in frame.transpose(2, 0, 1)], axis=2) for frame in frames[:LEAD]]
    first = frames[0].astype(np.float32)
    missing = start.astype(np.float32)-first
    flow, trust = np.zeros((2, *half), np.float32), np.ones(half, np.float32)
    result = [start]
    for at in range(1, min(LEAD, len(frames))):
        flow = _followed(looks[0].mean(axis=2), looks[at].mean(axis=2), flow)
        # all colours count: a red ball can be as light as the lawn. Where all is alike, in the dark or on sand, a few
        # levels tell the most. And beyond the edge of the picture nothing is known
        unlike, light = _taken(looks[0], flow)-looks[at], looks[at].mean(axis=2)
        unlike = _box(np.abs(unlike-np.median(unlike, axis=(0, 1))).mean(axis=2), 2)  # the light of all of it may change
        varied = np.sqrt(np.maximum(_box(light**2, 4)-_box(light, 4)**2, 0))
        seen = [(place+way > -1) & (place+way < side) for place, way, side in zip(np.indices(half), flow, half)]
        like = np.exp(-(unlike/np.minimum(2+.3*varied, 12))**2)
        # a rock that loses its cracks from one frame to the next is seen: that takes three
        trust = np.minimum(trust, _box(np.maximum(like, trust-1/3)*seen[0]*seen[1], 2))
        whole = np.stack([_resized(way, size)*2 for way in flow])
        share = _resized(trust, size)*(1+np.cos(np.pi*at/LEAD))/2
        shown = frames[at]+_taken(missing, whole, soft=False)*share[..., None]
        result.append(np.clip(shown+.5, 0, 255).astype(np.uint8))
    return result+list(frames[LEAD:])


def put_right(frames):
    """(picture or sound, time) of a film as it is read. A clip from before this repair is put right on the way,
    before anybody changes its size. The first picture tells."""
    mixed = None
    for frame, at in frames:
        if isinstance(frame, Image.Image):
            if mixed is None:
                mixed = crossed([np.asarray(frame)])
            if mixed:
                frame = Image.fromarray(uncrossed(np.asarray(frame)))
        yield frame, at


def pictures(images, order):
    """The pictures of one run, for a film that takes its frames from them."""
    frames = [np.asarray(image) for image in images]
    if order.judge(frames):
        frames = [uncrossed(frame) for frame in frames]
    return [Image.fromarray(frame) for frame in steady(frames)]


def mend(clip, output, order, start=None):
    """Writes the repaired clip of one run to `output`: (the file that counts, is it right now).

    A clip that needs nothing stays the file of the engine. What cannot be read is no reason to lose it: a player
    may still like it."""
    from av.error import FFmpegError
    try:
        with film.opened(clip) as source:
            fps = source.streams.video[0].average_rate or Fraction(24)
        made = [np.asarray(film.picture(frame, engine=True)) for frame in picture_film.frames(clip)]
        if not made:
            raise ValueError("no picture in this clip")
        mixed = order.judge(made)
        if not mixed and start is None:
            return clip, True
        frames = [uncrossed(frame) for frame in made] if mixed else made
        if start is not None:
            with Image.open(start) as image:
                picture = np.asarray(image.convert("RGB"))
            frames = led_over(steady(plain(frames), picture), picture)
        picture_film.write(frames, output, fps, BIT_RATE)
        return output, True
    except (ValueError, OSError, FFmpegError) as exc:
        log.warning("A clip could not be repaired: %s", type(exc).__name__)
        return clip, False


def last_frame(path):
    """The last frame of a clip that was made before this repair, in the right order."""
    end = deque(picture_film.frames(path), SAMPLES)
    if not end:
        raise ValueError("no picture in this video")
    frames = [np.asarray(film.picture(frame, engine=True)) for frame in end]
    return Image.fromarray(frames[-1] if crossed(frames) is False else uncrossed(frames[-1]))
