"""Films without a video model: pictures one after the other, with a slow camera, crossfades and music.

Also the joints of the video area: several clips behind each other as one, the last frame of a clip to go on
from, and the small picture that stands for a video in the list.
"""
from __future__ import annotations

from fractions import Fraction
from pathlib import Path
from typing import Any, Callable, Iterator

import numpy as np
from PIL import Image, ImageEnhance, ImageFilter, ImageOps

from . import film, i18n, image_tools, platform_support

FPS = 30
FADE = 0.8  # seconds two pictures overlap, less if they are shown only briefly
OUT = 1.5  # seconds the music needs to end
ZOOM = 0.09  # how much closer the camera gets during one picture
RATE = 48_000
SIZES = {"1920x1080": (1920, 1080), "1080x1920": (1080, 1920), "1080x1080": (1080, 1080)}
MAX_PICTURES = 60


class Cancelled(Exception):
    pass


def _writer(target: Any, size: tuple[int, int], fps: Fraction | int, bit_rate: int) -> Any:
    codec, settings = platform_support.h264_encoder()
    track = target.add_stream(codec, rate=fps)
    track.cctx.width, track.cctx.height = size
    track.cctx.pix_fmt = "yuv420p"
    # Which colours these are (BT.709, limited range); players guess otherwise
    track.cctx.color_primaries = track.cctx.color_trc = track.cctx.colorspace = track.cctx.color_range = 1
    track.cctx.bit_rate = bit_rate
    track.cctx.options = settings
    return track


def canvas(path: Path, size: tuple[int, int]) -> Image.Image:
    """The picture with the shape of the film. One of another shape is shown whole, in front of itself out of focus."""
    longest = round(max(size) * (1 + ZOOM) * 1.05)
    photo = image_tools.read_photo(path, longest * 2)
    ratio, wanted = photo.width / photo.height, size[0] / size[1]
    grown = tuple(round(side * (1 + ZOOM)) for side in size)
    if max(ratio / wanted, wanted / ratio) < 1.25:
        return ImageOps.fit(photo, grown, Image.Resampling.LANCZOS)
    small = ImageOps.fit(photo, (grown[0] // 12, grown[1] // 12), Image.Resampling.BILINEAR)
    back = ImageEnhance.Brightness(small.filter(ImageFilter.GaussianBlur(4))).enhance(.55).resize(grown, Image.Resampling.BICUBIC)
    front = ImageOps.contain(photo, grown, Image.Resampling.LANCZOS)
    back.paste(front, ((grown[0] - front.width) // 2, (grown[1] - front.height) // 2))
    return back


def view(picture: Image.Image, size: tuple[int, int], at: float, turn: int, motion: bool) -> Image.Image:
    """What the camera sees of a picture `at` (0 to 1) its time: slowly closer, or away in every second picture."""
    near = (at if turn % 2 == 0 else 1 - at) if motion else 0.5
    width = picture.width - (picture.width - size[0]) * near
    height = picture.height - (picture.height - size[1]) * near
    # and a little to one side, so that two pictures in a row do not move the same way
    side = 0.5 + ((-1) ** (turn // 2) * 0.35 * (at - 0.5) if motion else 0)
    left, top = (picture.width - width) * side, (picture.height - height) * 0.5
    return picture.transform(size, Image.Transform.EXTENT, (left, top, left + width, top + height), Image.Resampling.BICUBIC)


def _music(path: Path, seconds: float) -> np.ndarray:
    """The song as stereo at 48 kHz, as long as the film: repeated or cut, and quiet at the end."""
    import av
    wanted = round(seconds * RATE)
    parts, have = [], 0
    with film.sound(path) as source:
        resample = av.AudioResampler(format="fltp", layout="stereo", rate=RATE)
        for frame in source.decode(source.streams.audio[0]):
            film.check_sound(frame)
            for part in resample.resample(frame):
                parts.append(part.to_ndarray())
                have += parts[-1].shape[1]
            if have >= wanted:
                break
    if have < RATE // 10:
        raise ValueError("no sound in this file")
    sound = np.concatenate(parts, axis=1)
    if have < wanted:
        sound = np.tile(sound, -(-wanted // have))
    sound = sound[:, :wanted].astype(np.float32)
    tail = min(wanted, round(OUT * RATE))
    sound[:, wanted - tail:] *= np.linspace(1, 0, tail, dtype=np.float32) ** 1.5
    return np.ascontiguousarray(np.clip(sound, -1, 1))


def _timing(seconds: float, fade: bool) -> tuple[int, int]:
    """Frames of a picture, and how many of them it shares with the next one: at most half, or three would overlap."""
    each = round(seconds * FPS)
    return each, min(round(FADE * FPS), each // 2) if fade else 0


def length(pictures: int, seconds: float, fade: bool) -> float:
    each, overlap = _timing(seconds, fade)
    return (each * pictures - overlap * (pictures - 1)) / FPS


def make(pictures: list[Path], output: Path, *, size: tuple[int, int], seconds: float, motion: bool, fade: bool,
         music: Path | None, cancelled: Callable[[], bool], progress: Callable[[int, int], None]) -> None:
    """Writes the film as an MP4."""
    import av
    each, overlap = _timing(seconds, fade)
    step = each - overlap
    total = step * len(pictures) + overlap
    sound = _music(music, total / FPS) if music else None

    def shown(at: int, turn: int, picture: Image.Image) -> Image.Image:
        return view(picture, size, at / max(1, each - 1), turn, motion)

    with av.open(str(output), mode="w", format="mp4", options={"movflags": "+faststart"}) as target:
        track = _writer(target, size, FPS, 12_000_000)
        audio = None
        if sound is not None:
            audio = target.add_stream("aac", rate=RATE)
            audio.cctx.layout = "stereo"
            audio.cctx.bit_rate = 192_000
        done = heard = 0
        before: tuple[int, Image.Image] | None = None
        for turn, path in enumerate(pictures):
            picture = canvas(path, size)
            last = turn == len(pictures) - 1
            for at in range(each if last else step):
                if cancelled():
                    raise Cancelled
                image = shown(at, turn, picture)
                if before and at < overlap:
                    image = Image.blend(shown(step + at, turn - 1, before[1]), image, (at + 1) / (overlap + 1))
                frame = film.video_frame(image)
                frame.pts = done
                target.mux(track.encode(frame))
                done += 1
                if audio is not None and done % FPS == 0:
                    heard = _hear(target, audio, sound, heard, done * RATE // FPS)
                if done % 6 == 0:
                    progress(done, total)
            before = (turn, picture)
        target.mux(track.encode())
        if audio is not None:
            _hear(target, audio, sound, heard, sound.shape[1])
            target.mux(audio.encode())
        progress(total, total)


def _hear(target: Any, audio: Any, sound: np.ndarray, start: int, stop: int) -> int:
    import av
    while start < stop:
        end = min(start + 1024, stop)
        frame = av.AudioFrame.from_ndarray(np.ascontiguousarray(sound[:, start:end]), format="fltp", layout="stereo")
        frame.sample_rate, frame.time_base, frame.pts = RATE, Fraction(1, RATE), start
        target.mux(audio.encode(frame))
        start = end
    return start


def frames(path: Path) -> Iterator[Any]:
    from av.error import FFmpegError
    try:
        with film.opened(path) as source:
            for at, frame in enumerate(source.decode(source.streams.video[0])):
                if frame.width * frame.height > film.MAX_PIXELS:
                    raise film.MediaError(i18n.msg("film.pixels"))
                if at >= film.LONGEST * film.MAX_RATE:  # the header can say less than the file holds
                    raise film.MediaError(i18n.msg("film.length"))
                yield frame
    except FFmpegError as exc:
        raise film.MediaError(i18n.msg("film.damaged")) from exc


def write(pictures: list[np.ndarray], output: Path, fps: Fraction | int, bit_rate: int) -> None:
    """Pictures of one size (height, width, RGB) behind each other as an MP4 without sound."""
    import av
    with av.open(str(output), mode="w", format="mp4", options={"movflags": "+faststart"}) as target:
        track = _writer(target, (pictures[0].shape[1], pictures[0].shape[0]), fps, bit_rate)
        for at, pixels in enumerate(pictures):
            frame = film.video_frame(Image.fromarray(pixels))
            frame.pts = at
            target.mux(track.encode(frame))
        target.mux(track.encode())


def join(clips: list[Path], output: Path) -> None:
    """Clips that each go on from the last frame of the one before, as one. That frame is there only once."""
    import av
    with film.opened(clips[0]) as first:
        source = first.streams.video[0]
        size, fps = (source.cctx.width, source.cctx.height), source.average_rate or Fraction(24)
        colours = {name: int(getattr(source.cctx, name)) for name in ("color_primaries", "color_trc", "colorspace", "color_range")}
    done = 0
    with av.open(str(output), mode="w", format="mp4", options={"movflags": "+faststart"}) as target:
        track = _writer(target, size, fps, 8_000_000)
        for name, value in colours.items():  # the pixels stay as they are, so what they mean must too
            setattr(track.cctx, name, value)
        for turn, clip in enumerate(clips):
            for at, frame in enumerate(frames(clip)):
                if turn and not at:
                    continue
                frame = frame.reformat(width=size[0], height=size[1], format="yuv420p")
                frame.pts, frame.time_base = done, 1 / fps
                target.mux(track.encode(frame))
                done += 1
        target.mux(track.encode())


def last_frame(path: Path, engine: bool = False) -> Image.Image:
    """`engine`: a clip Studio made (`film.picture`)."""
    found = None
    for found in frames(path):
        pass
    if found is None:
        raise ValueError("no picture in this video")
    return film.picture(found, engine=engine)


def step(path: Path) -> float:
    """How long one picture of a video is shown, in seconds."""
    with film.opened(path) as source:
        return 1 / float(source.streams.video[0].average_rate or FPS)


def facts(path: Path) -> dict[str, Any]:
    """Size and length of a finished video; refuses a file that is none (film.MediaError)."""
    shown, rate = film.scan(path)
    with film.opened(path) as source:
        track = source.streams.video[0]
        width, height = track.cctx.width, track.cctx.height
    return {"width": width, "height": height, "duration": round(float(shown / rate), 2)}


def poster(path: Path, output: Path, duration: float) -> None:
    """A frame from a little way in: a film can begin black."""
    image, _ = film.frame_at(path, min(duration * .25, 1.0), 640)
    image.convert("RGB").save(output, "JPEG", quality=84)
