"""What Draw Things does to the clips of Wan 2.2 TI2V 5B, and how Studio puts it right.

The engine exchanges two pixels in every block of 2 x 2, the upper right and the lower left one: when it reads the
start picture, and again in every frame it writes. So it gets the start picture exchanged, and the frames are
exchanged back. A later engine may be repaired: every clip is measured, and the answer counts for the start picture
of the next one (`Order`).

A clip from a picture also turns dull and dark after its first frames, because the picture is only the template for all
of them. The engine can hold its colours (`HOLD_COLOURS`); `steady` takes back what is left and leads over at the joints.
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
                frames = steady(frames, np.asarray(image.convert("RGB")))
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
