"""What Draw Things does to the clips of Wan 2.2 TI2V 5B, and how Studio puts it right.

The engine exchanges two pixels in every block of 2 x 2, the upper right and the lower left one: when it reads the
start picture, and again in every frame it writes. So it gets the start picture exchanged, and the frames are
exchanged back. A later engine may be repaired: every clip is measured, and the answer counts for the start picture
of the next one (`Order`).

A clip from a picture also turns dull and dark after its first frames, because the picture is only the template for all
of them. The engine can hold its colours (`HOLD_COLOURS`); `steady` takes back what is left and leads over at the joints.
For the same reason the first frame is not the picture but a new drawing of it, with other details: `led_over`.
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


def _box(field, reach):
    """The mean of the square around each place."""
    padded = np.pad(field, ((reach+1, reach), (reach+1, reach)), mode="edge").astype(np.float64).cumsum(0).cumsum(1)
    side = 2*reach+1
    return ((padded[side:, side:]-padded[:-side, side:]-padded[side:, :-side]+padded[:-side, :-side])/side**2).astype(np.float32)


def _resized(field, size):
    return np.asarray(Image.fromarray(field.astype(np.float32)).resize((size[1], size[0]), Image.Resampling.BILINEAR))


def _taken(field, flow):
    """`field` read where each place was before (`flow`: how far away, down and right), between the pixels too."""
    height, width = field.shape[:2]
    down, right = np.indices((height, width), np.float32)
    down, right = (down+flow[0]).clip(0, height-1), (right+flow[1]).clip(0, width-1)
    top, left = np.minimum(down.astype(np.int32), height-2), np.minimum(right.astype(np.int32), width-2)
    down, right = down-top, right-left
    if field.ndim == 3:
        down, right = down[..., None], right[..., None]
    return ((field[top, left]*(1-right)+field[top, left+1]*right)*(1-down)
            + (field[top+1, left]*(1-right)+field[top+1, left+1]*right)*down)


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
    lights = [_resized(frame.mean(axis=2), half) for frame in frames[:LEAD]]
    first = frames[0].astype(np.float32)
    missing = start.astype(np.float32)-first
    flow, trust = np.zeros((2, *half), np.float32), np.ones(half, np.float32)
    result = [start]
    for at in range(1, min(LEAD, len(frames))):
        flow = _followed(lights[0], lights[at], flow)
        unlike = _box(np.abs(_taken(lights[0], flow)-lights[at]), 2)
        trust = np.minimum(trust, _box(np.exp(-(unlike/12)**2), 2))
        whole = np.stack([_resized(way, size)*2 for way in flow])
        share = _resized(trust, size)*(1+np.cos(np.pi*at/LEAD))/2
        shown = frames[at]+_taken(missing, whole)*share[..., None]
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
            frames = led_over(steady(frames, picture), picture)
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
