"""The film of the timeline: its clips, sound, looks and captions as one MP4.

The preview in the window (`web/src/lib/timelineStage.ts`, `timeline.ts`) and this file show the same film: same
places, movements, transitions, colors and volumes. The captions arrive as pictures the window has drawn, so that
they look the same in every script and font.
"""
from __future__ import annotations

import math
from contextlib import ExitStack
from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Literal

import numpy as np
from PIL import Image
from pydantic import BaseModel, Field, model_validator

from . import film, i18n, picture_film

RATE = picture_film.RATE
FPS = Fraction(30)
MAX_CLIPS, MAX_CAPTIONS = 12, 200
BLACK = (17, 17, 17)  # behind and between the clips
NEAR = .005  # a picture whose time comes within these seconds is due


class Key(BaseModel):
    time: float = Field(ge=0, le=film.LONGEST)
    x: float = Field(ge=-100, le=100)
    y: float = Field(ge=-100, le=100)
    zoom: float = Field(ge=.1, le=5)
    opacity: float = Field(ge=0, le=1)


class Motion(BaseModel):
    keys: list[Key] = Field(default=[], max_length=100)
    transition: Literal["fade", "wipe"] = "fade"
    seconds: float = Field(default=0, ge=0, le=30)
    effect: str = "none"


class Edit(BaseModel):
    """One clip: which part of a source is seen or heard, and when."""
    source: int = Field(ge=0, lt=MAX_CLIPS)
    video: bool
    sound: bool = True
    start: float = Field(ge=0, le=film.LONGEST)
    end: float = Field(gt=0, le=film.LONGEST)
    at: float = Field(ge=0, le=film.LONGEST)
    gain: float = Field(default=1, ge=0, le=3)
    fade: float = Field(default=0, ge=0, le=30)
    pan: float = Field(default=0, ge=-1, le=1)
    cutIn: bool = False
    cutOut: bool = False
    motion: Motion = Motion()

    @model_validator(mode="after")
    def _length(self) -> Edit:
        if self.end <= self.start:
            raise ValueError("a clip without a length")
        return self


class Caption(BaseModel):
    """When a picture with a line of text is shown, and how far below the upper edge."""
    start: float = Field(ge=0, le=film.LONGEST)
    end: float = Field(gt=0, le=film.LONGEST)
    top: int = Field(ge=0, le=4096)


class Cut(BaseModel):
    width: int = Field(ge=2, le=4096, multiple_of=2)
    height: int = Field(ge=2, le=4096, multiple_of=2)
    duration: float = Field(gt=0, le=film.LONGEST)
    filter: str = "none"
    edits: list[Edit] = Field(min_length=1, max_length=MAX_CLIPS)
    captions: list[Caption] = Field(default=[], max_length=MAX_CAPTIONS)

    @model_validator(mode="after")
    def _shape(self) -> Cut:
        if self.width * self.height > film.MAX_PIXELS:
            raise ValueError("too many pixels")
        if not any(edit.video for edit in self.edits):
            raise ValueError("nothing to see")
        for name in (self.filter, *(edit.motion.effect for edit in self.edits)):
            look(name)
        return self


# ---- colors ---------------------------------------------------------------------------------------
GRAY = (.2126, .7152, .0722) * 3
SEPIA = (.393, .769, .189, .349, .686, .168, .272, .534, .131)
LUMA = (.213, .715, .072) * 3


def _mixed(full: tuple[float, ...], amount: float) -> list[float]:
    """From the full effect at amount 1 to the unchanged color at 0."""
    return [value for row in range(3) for value in (*((row == i) * (1 - amount) + full[row * 3 + i] * amount for i in range(3)), 0.)]


def _turned(degrees: float) -> list[float]:
    c, s = math.cos(math.radians(degrees)), math.sin(math.radians(degrees))
    return [.213 + .787 * c - .213 * s, .715 - .715 * c - .715 * s, .072 - .072 * c + .928 * s, 0,
            .213 - .213 * c + .143 * s, .715 + .285 * c + .14 * s, .072 - .072 * c - .283 * s, 0,
            .213 - .213 * c - .787 * s, .715 - .715 * c + .715 * s, .072 + .928 * c + .072 * s, 0]


def _contrast(value: float) -> list[float]:
    middle = 255 * (.5 - value / 2)
    return [value, 0, 0, middle, 0, value, 0, middle, 0, 0, value, middle]


# The looks of the timeline (web/src/lib/cutProject.ts) as color matrices, like the CSS filter functions of these names
LOOKS: dict[str, list[list[float]]] = {
    "none": [],
    "grayscale(1)": [_mixed(GRAY, 1)],
    "sepia(.6)": [_mixed(SEPIA, .6)],
    "contrast(1.15) saturate(1.25)": [_contrast(1.15), _mixed(LUMA, -.25)],
    "hue-rotate(15deg) saturate(.8)": [_turned(15), _mixed(LUMA, .2)],
    "sepia(.25) saturate(1.1)": [_mixed(SEPIA, .25), _mixed(LUMA, -.1)],
}


def look(name: str) -> list[list[float]]:
    if name not in LOOKS:
        raise ValueError("unknown look")
    return LOOKS[name]


# ---- places ---------------------------------------------------------------------------------------
def moment(keys: list[Key], time: float) -> tuple[float, float, float, float]:
    """x, y, zoom and opacity at this moment of a clip."""
    if not keys:
        return 0, 0, 1, 1
    before = next((key for key in reversed(keys) if key.time <= time), keys[0])
    after = next((key for key in keys if key.time >= time), keys[-1])
    share = (time - before.time) / ((after.time - before.time) or 1)
    return tuple(getattr(before, name) + (getattr(after, name) - getattr(before, name)) * share for name in ("x", "y", "zoom", "opacity"))


def place(edit: Edit, size: tuple[int, int], picture: tuple[int, int], time: float) -> tuple[float, float, float, float, float, float]:
    """Left, top, width and height of a picture in the film, how opaque it is, and how much of the film is wiped free."""
    x, y, zoom, opacity = moment(edit.motion.keys, time)
    ratio = min(size[0] / picture[0], size[1] / picture[1]) * zoom
    width, height = picture[0] * ratio, picture[1] * ratio
    share = max(0., min(1., (time - edit.start) / edit.motion.seconds)) if edit.motion.seconds else 1.
    fades = edit.motion.transition == "fade"
    return ((size[0] - width) / 2 + size[0] * x / 100, (size[1] - height) / 2 + size[1] * y / 100, width, height,
            opacity * (share if fades else 1), 1 if fades else share)


def paint(canvas: Image.Image, picture: Image.Image, spot: tuple[float, float, float, float, float, float]) -> None:
    x, y, width, height, alpha, wipe = spot
    left, top = max(0, round(x)), max(0, round(y))
    right, bottom = min(round(canvas.width * wipe), round(x + width)), min(canvas.height, round(y + height))
    if right <= left or bottom <= top or alpha <= 0:
        return
    across, down = picture.width / width, picture.height / height

    def inside(value: float, most: int) -> float:
        return max(0., min(float(most), value))
    box = (inside((left - x) * across, picture.width), inside((top - y) * down, picture.height),
           inside((right - x) * across, picture.width), inside((bottom - y) * down, picture.height))
    if box[2] - box[0] < .01 or box[3] - box[1] < .01:
        return
    # The part of the picture this rectangle shows, also between two pixels: a slow zoom does not tremble
    part = picture.resize((right - left, bottom - top), Image.Resampling.BICUBIC, box=box, reducing_gap=2.)
    if alpha < 1:
        part = Image.blend(canvas.crop((left, top, right, bottom)), part, alpha)
    canvas.paste(part, (left, top))


# ---- sources --------------------------------------------------------------------------------------
class Shown:
    """The pictures of one clip in order: which one is seen at a moment."""

    def __init__(self, path: Path, edit: Edit) -> None:
        import av
        self.edit, self.stack = edit, ExitStack()
        try:
            self.source = self.stack.enter_context(film.opened(path))
            self.track = self.source.streams.video[0]
            self.track.cctx.thread_type = "AUTO"
            self.begin = Fraction(self.source.start_time or 0, av.time_base)
            if edit.start > 0:
                self.source.seek(round(edit.start * av.time_base) + (self.source.start_time or 0))
        except BaseException:
            self.close()
            raise
        self.now: Any = None
        self.made: tuple[Any, Image.Image] | None = None
        self.frames = self._frames()
        self.next = next(self.frames, None)

    def _frames(self) -> Any:
        from av.error import FFmpegError
        try:
            for frame in self.source.decode(self.track):
                if frame.width * frame.height > film.MAX_PIXELS:
                    raise film.MediaError(i18n.msg("film.pixels"))
                if frame.pts is not None:
                    yield frame, float(frame.pts * frame.time_base - self.begin)
        except FFmpegError as exc:
            raise film.MediaError(i18n.msg("film.damaged")) from exc

    def at(self, time: float) -> Any:
        """The frame of this moment; before the first one that, after the last one the last."""
        while self.next and (self.now is None or self.next[1] <= time + NEAR):
            self.now, self.next = self.next[0], next(self.frames, None)
        if self.now is None:
            raise film.MediaError(i18n.msg("film.damaged"))
        return self.now

    def picture(self, frame: Any) -> Image.Image:
        """The frame as an upright picture. One that is seen for longer is converted once."""
        if self.made is None or self.made[0] is not frame:
            self.made = frame, film.picture(frame, self.track.sample_aspect_ratio)
        return self.made[1]

    def straight(self, frame: Any, size: tuple[int, int]) -> Any | None:
        """The frame as it goes into the film if it fills it and nothing is changed about it. That is most of a film, and
        a lot faster than through a picture."""
        aspect = self.track.sample_aspect_ratio
        if int(frame.color_trc) in (film.HLG, film.PQ) or int(frame.color_primaries) in film.WIDE or frame.rotation or aspect and aspect != 1:
            return None
        ratio = min(size[0] / frame.width, size[1] / frame.height)
        if (round(frame.width * ratio), round(frame.height * ratio)) != size:
            return None
        # What is not said about the colors is judged as in `film.picture`
        source = {"src_colorspace": "ITU709"} if int(frame.colorspace) in (0, 2) and min(frame.width, frame.height) >= 720 else {}
        return frame.reformat(*size, format="yuv420p", dst_colorspace="ITU709", dst_color_range="MPEG", dst_color_trc=1, dst_color_primaries=1,
                              interpolation="BICUBIC", **source)

    def close(self) -> None:
        self.stack.close()


def rate(cut: Cut, sources: list[Path]) -> Fraction:
    """Pictures a second: those of the clips if they all have the same, so that none is shown twice; or else 30."""
    found = []
    for number in {edit.source for edit in cut.edits if edit.video}:
        with film.opened(sources[number]) as source:
            found.append(Fraction(source.streams.video[0].average_rate or FPS))
    first = found[0]
    alike = 12 <= first <= film.MAX_RATE and all(abs(other - first) < first / 200 for other in found)
    return first.limit_denominator(1001) if alike else FPS


# ---- sound ----------------------------------------------------------------------------------------
def _volume(edit: Edit, cut: Cut, places: np.ndarray, whole: int) -> np.ndarray:
    """How loud each sample of a clip is. `places` counts from the beginning of the clip, `whole` is its length."""
    loud = np.full(places.shape, edit.gain, np.float32)
    fade = edit.fade * RATE
    if fade:
        if not edit.cutIn:
            loud *= np.minimum(1, places / fade)
        if not edit.cutOut:
            loud *= np.clip((whole - places - 1) / fade, 0, 1)
    left = round((cut.duration - edit.at) * RATE)
    if not edit.video and whole > left + RATE // 100:  # the song is longer than the film: it gets quiet, as in a film from pictures
        tail = min(left, round(picture_film.OUT * RATE))
        loud *= np.clip((left - places) / max(1, tail), 0, 1) ** 1.5
    return loud


def _add(mix: np.ndarray, cut: Cut, edit: Edit, path: Path, cancelled: Callable[[], bool]) -> bool:
    import av
    from av.error import FFmpegError
    begin, whole, target = round(edit.start * RATE), round((edit.end - edit.start) * RATE), round(edit.at * RATE)
    whole = min(whole, mix.shape[1] - target + RATE)  # what comes after the end of the film is not heard
    full = round((edit.end - edit.start) * RATE)
    heard = False
    with (film.opened if edit.video else film.sound)(path) as source:
        if not source.streams.audio:
            return False
        track = source.streams.audio[0]
        zero = Fraction(source.start_time or 0, av.time_base)
        # A single channel is as loud on both sides as it was, instead of a little quieter
        one = track.cctx.layout.nb_channels == 1
        resample = av.AudioResampler(format="fltp", layout="mono" if one else "stereo", rate=RATE)
        at: int | None = None

        def write(parts: Any) -> bool:
            """False once the end of the clip is reached."""
            nonlocal at, heard
            for part in parts:
                samples = part.to_ndarray()
                first, last = max(at, begin), min(at + samples.shape[1], begin + whole)
                if last > first:
                    places = np.arange(first - begin, last - begin)
                    loud = _volume(edit, cut, places, full)
                    stop = min(mix.shape[1], target + last - begin)
                    count = stop - (target + first - begin)
                    if count > 0:
                        piece = samples[:, first - at:first - at + count] * loud[:count]
                        for side, share in enumerate((min(1, 1 - edit.pan), min(1, 1 + edit.pan))):
                            mix[side, stop - count:stop] += piece[side if len(piece) > 1 else 0] * share
                        heard = True
                at += samples.shape[1]
            return at < begin + whole
        try:
            for frame in source.decode(track):
                film.check_sound(frame)
                if cancelled():
                    raise picture_film.Cancelled
                if frame.pts is not None:
                    due = round((frame.pts * frame.time_base - zero) * RATE)
                    if at is None or abs(due - at) > RATE // 10:  # a gap in the file
                        at = due
                elif at is None:
                    at = 0
                if not write(resample.resample(frame)):
                    break
            else:
                if at is not None:
                    write(resample.resample(None))
        except FFmpegError as exc:
            raise film.MediaError(i18n.msg("film.damaged")) from exc
    return heard


def sound(cut: Cut, sources: list[Path], cancelled: Callable[[], bool]) -> np.ndarray | None:
    """All sound of the film as stereo at 48 kHz (230 MB for ten minutes). None: silence."""
    mix = np.zeros((2, max(1, round(cut.duration * RATE))), np.float32)
    heard = False
    for edit in cut.edits:
        if edit.sound and edit.gain:
            heard = _add(mix, cut, edit, sources[edit.source], cancelled) or heard
    if not heard:
        return None
    peak = max(float(mix.max()), -float(mix.min()))
    if peak > 1:
        mix /= peak
    return mix


# ---- the film -------------------------------------------------------------------------------------
def make(cut: Cut, sources: list[Path], captions: list[Path], output: Path, *,
         cancelled: Callable[[], bool], progress: Callable[[int, int], None]) -> None:
    """Writes the film as an MP4."""
    import av
    size, fps = (cut.width, cut.height), rate(cut, sources)
    total = max(1, round(cut.duration * fps))
    heard = sound(cut, sources, cancelled)
    texts: dict[int, Image.Image] = {}
    shown: dict[int, Shown] = {}

    def picture(at: float) -> Any:
        """One picture of the film."""
        visible = [(number, edit, at - edit.at + edit.start) for number, edit in enumerate(cut.edits)
                   if edit.video and edit.at <= at < edit.at + edit.end - edit.start]
        for number in [number for number in shown if all(number != other for other, _, _ in visible)]:
            shown.pop(number).close()
        for number, edit, _ in visible:
            if number not in shown:
                shown[number] = Shown(sources[edit.source], edit)
        text = next((number for number, caption in enumerate(cut.captions) if caption.start <= at < caption.end), None)
        frames = [(shown[number], edit, time, shown[number].at(time)) for number, edit, time in visible]
        if len(frames) == 1 and text is None and cut.filter == "none" and frames[0][1].motion.effect == "none":
            source, edit, time, frame = frames[0]
            still = place(edit, size, size, time) == (0, 0, *size, 1, 1)
            if still and (straight := source.straight(frame, size)) is not None:
                return straight
        canvas = Image.new("RGB", size, BLACK)
        for source, edit, time, frame in frames:
            image = source.picture(frame)
            spot = place(edit, size, image.size, time)
            matrices = look(cut.filter) + look(edit.motion.effect)
            if matrices:
                small = (min(image.width, max(1, round(spot[2]))), min(image.height, max(1, round(spot[3]))))
                image = image.resize(small, Image.Resampling.BICUBIC, reducing_gap=2.) if small != image.size else image
                for matrix in matrices:
                    image = image.convert("RGB", tuple(matrix))
            paint(canvas, image, spot)
        if text is not None:
            if text not in texts:
                texts.clear()
                with Image.open(captions[text], formats=("PNG",)) as drawn:
                    texts[text] = drawn.convert("RGBA")
            canvas.paste(texts[text], (0, cut.captions[text].top), texts[text])
        return film.video_frame(canvas)

    try:
        with av.open(str(output), mode="w", format="mp4", options={"movflags": "+faststart"}) as target:
            track = picture_film._writer(target, size, fps, min(48_000_000, max(6_000_000, size[0] * size[1] * 5)))
            audio = None
            if heard is not None:
                audio = target.add_stream("aac", rate=RATE)
                audio.cctx.layout = "stereo"
                audio.cctx.bit_rate = 192_000
            done = 0
            for number in range(total):
                if cancelled():
                    raise picture_film.Cancelled
                frame = picture(float(number / fps))
                frame.pts, frame.time_base = number, 1 / fps
                target.mux(track.encode(frame))
                if audio is not None and number % 24 == 23:
                    done = picture_film._hear(target, audio, heard, done, min(heard.shape[1], round((number + 1) * RATE / fps)))
                if number % 6 == 5:
                    progress(number + 1, total)
            target.mux(track.encode())
            if audio is not None:
                picture_film._hear(target, audio, heard, done, heard.shape[1])
                target.mux(audio.encode())
            progress(total, total)
    finally:
        for source in shown.values():
            source.close()
