"""Frame-by-frame diffusion with motion-compensated feedback, timed MP4 or WebM, and local audio."""
import asyncio
from collections import OrderedDict, deque
import hashlib
from contextlib import contextmanager
from fractions import Fraction

import numpy as np
from PIL import Image

from . import i18n, image_tools, platform_support

i18n.register({
    "film.shape": {
        "en": "This picture is too narrow. Its long side may be at most four times the short side.",
        "de": "Dieses Bild ist zu schmal. Die lange Seite darf höchstens viermal so lang sein wie die kurze.",
    },
    "film.rate": {
        "en": "This video has more than 60 frames per second. Export it with 60 or fewer.",
        "de": "Dieses Video hat mehr als 60 Bilder pro Sekunde. Exportiere es mit höchstens 60.",
    },
    "film.length": {
        "en": "This video is longer than 10 minutes. Split it into shorter parts.",
        "de": "Dieses Video ist länger als 10 Minuten. Teile es in kürzere Abschnitte.",
    },
    "film.pixels": {
        "en": "This video has too many pixels. Export it in 4K or smaller.",
        "de": "Dieses Video hat zu viele Pixel. Exportiere es in 4K oder kleiner.",
    },
    "film.cut_off": {
        "en": "This video file is incomplete: its end is missing. Export or copy it again.",
        "de": "Diese Videodatei ist unvollständig: Das Ende fehlt. Exportiere oder kopiere sie noch einmal.",
    },
    "film.damaged": {
        "en": "This video file is damaged. Export or copy it again.",
        "de": "Diese Videodatei ist beschädigt. Exportiere oder kopiere sie noch einmal.",
    },
    "film.container": {
        "en": "This file is not a video that Studio can read. Export it as MP4, MOV or WebM.",
        "de": "Diese Datei ist kein Video, das Studio lesen kann. Exportiere es als MP4, MOV oder WebM.",
    },
    "film.no_picture": {
        "en": "This file has sound, but no moving picture. Choose a video.",
        "de": "Diese Datei enthält Ton, aber kein bewegtes Bild. Wähle ein Video.",
    },
    "film.no_sound": {
        "en": "This video has no sound. Choose a video with speech, or add a voice track.",
        "de": "Dieses Video hat keinen Ton. Wähle ein Video mit Sprache oder füge eine Sprachspur hinzu.",
    },
})

CLOCK = Fraction(1, 90000)
MAX_SECONDS = 600
CACHE_VERSION = "film-v5"  # frames saved by a build with another canvas or other colours do not fit
MAX_PIXELS = 9_000_000
MAX_RATE = 61  # 60 fps clips with uneven timestamps average slightly more
LONGEST = MAX_SECONDS+1  # the sound of a film of exactly ten minutes ends a moment later than its picture
SOUND_RATES = 4_000, 768_000
# No other protocol than the file itself, and no reference to another file
SAFE = {"protocol_whitelist": "file", "enable_drefs": "0", "use_absolute_path": "0"}
# How sound files begin -> FFmpeg's reader for them
SOUNDS = {b"fLaC": "flac", b"OggS": "ogg", b"caff": "caf", b"\x1aE\xdf\xa3": "matroska", b"\x30\x26\xb2\x75": "asf",
          b"#!AM": "amr", b"ADIF": "aac", b".snd": "au", b"wvpk": "wv", b"MAC ": "ape"}
# HDR transfer functions and the light level that becomes SDR white (ITU-R BT.2408)
HLG, PQ, BT2020 = 18, 16, 9
WIDE = (BT2020, 11, 12)  # BT.2020 and Display P3 without HDR
SDR_WHITE = 203.


class MediaError(ValueError):
    """The input cannot be used; the text is for the person."""


def resolution(image, long_edge):
    """Size of the engine canvas: multiples of 64 with room for the whole picture."""
    w, h = image.size
    if not w or not h or max(w/h, h/w) > 4:
        raise MediaError(i18n.msg("film.shape"))
    return tuple(max(256, -(-round(v*long_edge/max(w, h))//64)*64) for v in (w, h))


def content(source, size):
    """The picture's own rectangle on the canvas. Even numbers, because yuv420p needs them."""
    scale = min(size[0]/source[0], size[1]/source[1])
    w, h = (min(limit, max(2, round(v*scale/2)*2)) for v, limit in zip(source, size, strict=True))
    x, y = (size[0]-w)//4*2, (size[1]-h)//4*2
    return x, y, x+w, y+h


def prepare(image, size):
    """Picture centered on the engine canvas. Its edge pixels fill the rest, never black bars:
    the engine would paint those into the picture. `content` says what to cut out afterwards."""
    rgb = image_tools.flat_rgb(image)
    left, top, right, bottom = content(rgb.size, size)
    fitted = np.asarray(rgb.resize((right-left, bottom-top), Image.Resampling.LANCZOS))
    return Image.fromarray(np.pad(fitted, ((top, size[1]-bottom), (left, size[0]-right), (0, 0)), mode="edge"))


def motion(previous, current, painted):
    """Match 32-pixel blocks on quarter-size luma and reject cuts and occlusions."""
    w, h = current.size
    def luma(image):
        return np.asarray(image.convert("L").resize((w//4, h//4)), dtype=np.float32)
    src, dst = luma(previous), luma(current)
    rows, cols = h//32, w//32
    padded = np.pad(src, 6, mode="edge")
    cost = np.full((rows, cols), 256., dtype=np.float32)
    offsets = np.zeros((2, rows, cols), np.float32)
    for dy in range(-6, 7):
        for dx in range(-6, 7):
            block = padded[6+dy:6+dy+h//4, 6+dx:6+dx+w//4]
            err = np.abs(block-dst).reshape(rows, 8, cols, 8).mean(axis=(1, 3)) + .3*(abs(dx)+abs(dy))
            better = err < cost
            offsets[0][better], offsets[1][better] = dy*4, dx*4
            cost[better] = err[better]
    if np.median(cost) > 25:
        return None
    def expand(array):
        return np.asarray(Image.fromarray(array).resize((w, h), Image.Resampling.BILINEAR))
    y, x = np.indices((h, w))
    iy, ix = (y+expand(offsets[0]).round().astype(int)).clip(0, h-1), (x+expand(offsets[1]).round().astype(int)).clip(0, w-1)
    prior = np.asarray(previous).astype(np.float32)[iy, ix]
    mismatch = np.abs(prior-np.asarray(current)).mean(axis=-1)
    confidence = np.clip(1-mismatch/55, 0, 1)*np.clip(1-expand(cost)/38, 0, 1)
    return Image.fromarray(np.asarray(painted)[iy, ix]), Image.fromarray((confidence*255).astype('uint8'))


def blend(image, match, amount):
    if match is None or not amount:
        return image
    warped, confidence = match
    return Image.composite(warped, image, confidence.point(lambda v: v*amount))


def media_type(path):
    with path.open("rb") as stream:
        magic = stream.read(12)
    if magic[4:8] == b"ftyp":
        return "mov"
    if magic[:4] == b"\x1aE\xdf\xa3":
        return "matroska"
    raise MediaError(i18n.msg("film.container"))


def sound_type(stream):
    """FFmpeg's reader for a sound file, by its first bytes. What is none of these can only be an MP3: that
    reader looks for the sound itself and refuses a file without any."""
    head = stream.read(12)
    for _ in range(9):  # titles and a cover can stand in front of every kind
        if head[:3] != b"ID3" or len(head) < 10:
            break
        size = sum((byte & 127) << shift for byte, shift in zip(head[6:10], (21, 14, 7, 0), strict=True))
        stream.seek(size-2+(10 if head[5] & 16 else 0), 1)
        head = stream.read(12)
    stream.seek(0)
    if head[:4] in (b"RIFF", b"RF64", b"BW64") and head[8:] == b"WAVE":
        return "wav"
    if head[:4] == b"FORM" and head[8:] in (b"AIFF", b"AIFC"):
        return "aiff"
    if head[4:8] in (b"ftyp", b"moov", b"mdat", b"free", b"skip", b"wide"):
        return "mov"
    if head[:1] == b"\xff" and head[1:2] and head[1] & 0xf6 == 0xf0:
        return "aac"
    return SOUNDS.get(head[:4], "mp3")


def check_sound(frame):
    """One frame with a rate of a few samples a second would become gigabytes when it is converted."""
    low, high = SOUND_RATES
    if not low <= frame.sample_rate <= high or frame.samples > 60*frame.sample_rate:
        raise MediaError(i18n.msg("film.damaged"))


@contextmanager
def sound(path):
    """A song or another sound file. The first bytes choose the reader: a list of files must not open others."""
    import av
    from av.error import FFmpegError
    try:
        with path.open("rb") as stream, av.open(stream, format=sound_type(stream), options=SAFE) as source:
            if not source.streams.audio:
                raise MediaError(i18n.msg("film.no_sound"))
            rate = source.streams.audio[0].cctx.sample_rate
            if rate and not SOUND_RATES[0] <= rate <= SOUND_RATES[1]:
                raise MediaError(i18n.msg("film.damaged"))
            yield source
    except FFmpegError as exc:
        raise MediaError(i18n.msg("film.damaged")) from exc


def has_index(path):
    """Is the index (moov) of an MP4 there as a whole? A copy that broke off often ends before it."""
    size = path.stat().st_size
    with path.open("rb") as stream:
        at = 0
        while at+8 <= size:
            stream.seek(at)
            head = stream.read(16)
            length = int.from_bytes(head[:4])
            if length == 1:
                length = int.from_bytes(head[8:16])
            elif not length:
                length = size-at
            if head[4:8] == b"moov":
                return at+length <= size
            if length < 8:
                break
            at += length
    return False


@contextmanager
def opened(path):
    import av
    from av.error import InvalidDataError
    from contextlib import ExitStack
    kind = media_type(path)
    with ExitStack() as stack:
        stream = stack.enter_context(path.open("rb"))
        try:
            source = stack.enter_context(av.open(stream, format=kind, options=SAFE))
        except InvalidDataError as exc:
            missing = kind == "mov" and not has_index(path)
            raise MediaError(i18n.msg("film.cut_off" if missing else "film.damaged")) from exc
        if not source.streams.video:
            raise MediaError(i18n.msg("film.no_picture"))
        if (source.duration or 0) > LONGEST*av.time_base:
            raise MediaError(i18n.msg("film.length"))
        size = source.streams.video[0].cctx
        if size.width*size.height > MAX_PIXELS:
            raise MediaError(i18n.msg("film.pixels"))
        # The size can change on the way: `scan` and `packets` refuse such a frame, and the decoder does
        # not even unpack one that is far larger
        size.options = {"max_pixels": str(4*MAX_PIXELS)}
        yield source


def scan(path):
    """Read all packet headers once, before anything is rendered: (visible frames, frames per second).

    The sample count of the file header is no measure: a trimmed clip keeps samples that its edit
    list hides. A file whose end is missing or damaged is refused here and not after hours of rendering.
    """
    import av
    from av.error import ArgumentError, InvalidDataError
    with opened(path) as source:
        track = source.streams.video[0]
        shown, video_end, end = 0, None, None
        # Every stream: the length of a WebM or Matroska file is that of its longest track
        for packet in source.demux():
            if packet.is_corrupt:  # the index names bytes that the file does not have
                raise MediaError(i18n.msg("film.cut_off"))
            if not packet.size or packet.pts is None:
                continue
            stop = (packet.pts+(packet.duration or 0))*packet.time_base
            end = stop if end is None else max(end, stop)
            if packet.stream_index == track.index:
                video_end = stop if video_end is None else max(video_end, stop)
                shown += not packet.is_discard
        if not shown:
            raise ValueError
        start = Fraction(source.start_time or 0, av.time_base)
        if track.duration:
            missing = (track.start_time or 0)*track.time_base + track.duration*track.time_base - video_end
        elif source.duration:
            missing = start + Fraction(source.duration, av.time_base) - end
        else:
            missing = 0  # a live recording does not know its own length
        if missing > .5:
            raise MediaError(i18n.msg("film.cut_off"))
        rate = track.average_rate
        if not rate or not 0 < rate <= MAX_RATE:
            # Browser recordings (WebM) carry no frame rate at all
            seconds = video_end-start
            rate = Fraction(shown/seconds).limit_denominator(1001) if seconds > 0 else 0
            if rate > MAX_RATE:
                raise MediaError(i18n.msg("film.rate"))
        try:
            # The last second is where a broken copy or transfer shows; everything else stays unread here
            source.seek(max(0, round((video_end-1)*av.time_base)))
            for frame in source.decode(track):
                if frame.width*frame.height > MAX_PIXELS:
                    raise MediaError(i18n.msg("film.pixels"))
        except (InvalidDataError, ArgumentError) as exc:  # the second one: far too large for `max_pixels`
            raise MediaError(i18n.msg("film.damaged")) from exc
        return shown, rate or Fraction(30)


def standard_range(frame):
    """HDR frame (HLG or PQ, BT.2020) -> the same scene as an ordinary BT.709 picture."""
    # No target size is larger than 2048 pixels; fewer pixels make the arithmetic affordable
    scale = min(1., 2048/max(frame.width, frame.height))
    signal = frame.to_ndarray(format="rgb48le", width=round(frame.width*scale/2)*2, height=round(frame.height*scale/2)*2,
                              src_colorspace="BT2020", interpolation="LANCZOS").astype(np.float32)/65535
    if int(frame.color_trc) == PQ:
        root = signal**(1/78.84375)
        nits = 10000*(np.maximum(root-.8359375, 0)/(18.8515625-18.6875*root))**(1/.1593017578125)
    else:
        scene = np.where(signal <= .5, signal**2/3, (np.exp((signal-.55991073)/.17883277)+.28466892)/12)
        luma = scene@np.array([.2627, .678, .0593], np.float32)
        nits = 1000*scene*np.maximum(luma, 1e-6)[..., None]**.2  # system gamma of a 1000-nit display
    light = nits/SDR_WHITE@np.array([[1.6605, -.1246, -.0182], [-.5876, 1.1329, -.1006], [-.0728, -.0083, 1.1187]],
                                    np.float32)
    light = np.maximum(light, 0)
    # Keep everything up to 75 % as it is and roll the highlights off, all channels alike
    top = np.maximum(light.max(axis=-1, keepdims=True), 1e-6)
    light *= np.where(top > .75, 1-.25*np.exp(-(top-.75)/.25), top)/top
    pixels = np.where(light <= .0031308, light*12.92, 1.055*np.maximum(light, 1e-6)**(1/2.4)-.055)
    return Image.fromarray((np.clip(pixels, 0, 1)*255+.5).astype(np.uint8))


def picture(frame, aspect=None, engine=False):
    """Decoded frame -> upright sRGB picture with square pixels (`aspect`: shape of the stored ones).
    `engine`: Draw Things wrote it, in BT.709 at every size, and does not say so."""
    if int(frame.color_trc) in (HLG, PQ):
        image = standard_range(frame)
    else:
        # Untagged HD video is BT.709 by convention; the converter would assume BT.601
        tags = {}
        if int(frame.colorspace) in (0, 2) and (engine or min(frame.width, frame.height) >= 720):
            tags["src_colorspace"] = "ITU709"
        if int(frame.color_primaries) in WIDE:
            tags["dst_color_primaries"] = 1
        image = (frame.reformat(format="rgb24", **tags) if tags else frame).to_image()
    if aspect and aspect != 1 and .25 <= aspect <= 4:
        image = image.resize((round(image.width*aspect), image.height), Image.Resampling.LANCZOS)
    return image.rotate(frame.rotation, expand=True)


def packets(container, source):
    import av
    frames = 0
    start = Fraction(container.start_time or 0, av.time_base)
    streams = [source, *list(container.streams.audio)[:1]]
    for packet in container.demux(*streams):
        for frame in packet.decode():
            if frame.pts is None:
                raise ValueError
            timestamp = frame.pts * frame.time_base - start
            if timestamp > LONGEST or timestamp < -1:
                raise ValueError
            if isinstance(frame, av.VideoFrame):
                frames += 1
                if frames > LONGEST*MAX_RATE or frame.width*frame.height > MAX_PIXELS:
                    raise ValueError
                frame = picture(frame, source.sample_aspect_ratio)
            else:
                check_sound(frame)
            yield frame, max(0, timestamp)
    if not frames:
        raise ValueError


def first_frame(path, pixels):
    """First picture on the engine canvas, and its rectangle there."""
    with opened(path) as source:
        track = source.streams.video[0]
        for image, _ in packets(source, track):
            if isinstance(image, Image.Image):
                size = resolution(image, pixels)
                return prepare(image, size), content(image.size, size)
    raise ValueError


def fitted(size, pixels):
    """Even size with at most `pixels` on the long side; never larger than the source."""
    ratio = min(1., pixels/max(size))
    return tuple(max(2, round(v*ratio/2)*2) for v in size)


def frame_at(path, at, pixels):
    """The picture that is visible at `at` seconds, and its own time."""
    import av
    with opened(path) as source:
        track = source.streams.video[0]
        if at > 0:
            source.seek(round(at*av.time_base)+(source.start_time or 0))
        found = None
        for image, time in packets(source, track):
            if not isinstance(image, Image.Image):
                continue
            if found and time > at+.0005:
                break
            found = image, time
    if not found:
        raise ValueError
    image, time = found
    return image.resize(fitted(image.size, pixels), Image.Resampling.LANCZOS), time


class Cuts:
    """Hard cuts, judged against the motion of the last frames: an own class because it needs those.

    A shaking or panning camera moves the whole picture, which looks like a cut when two frames are
    compared as they are. So the last frame is moved to where it fits best, and what then still
    differs decides (`rest`). `parts`: also a sudden change of one part, for example another person
    in the same room.
    """
    SIZE, REACH = (64, 48), (10, 7)  # how far the picture may have moved: a sixth of its size

    def __init__(self, parts=False):
        self.last, self.recent = None, deque(maxlen=8)
        self.areas = deque(maxlen=8) if parts else None

    @staticmethod
    def area(differs, side):
        """The largest mean change of a square, about a sixth of the picture's width."""
        total = np.pad(differs.mean(axis=-1).cumsum(0).cumsum(1), ((1, 0), (1, 0)))
        return float((total[side:, side:]-total[:-side, side:]-total[side:, :-side]+total[:-side, :-side]).max())/side**2

    @classmethod
    def aligned(cls, last, thumb):
        """The difference of two frames where they overlap best."""
        (width, height), (x, y) = cls.SIZE, cls.REACH
        before, now = (part.sum(axis=-1, dtype=np.int16) for part in (last, thumb))
        places = np.lib.stride_tricks.sliding_window_view(before, (height-2*y, width-2*x))
        rest = np.abs(places-now[y:height-y, x:width-x]).mean(axis=(2, 3))
        down, right = (int(place) for place in np.unravel_index(rest.argmin(), rest.shape))
        down, right = down-y, right-x
        here = thumb[max(0, -down):height-max(0, down), max(0, -right):width-max(0, right)]
        there = last[max(0, down):height+min(0, down), max(0, right):width+min(0, right)]
        return np.abs(there-here)

    def add(self, image):
        """True if this frame starts a new shot."""
        thumb = np.asarray(image.resize(self.SIZE), dtype=np.int16)
        last, self.last = self.last, thumb
        if last is None:
            return False
        differs = np.abs(last-thumb)
        change = rest = float(differs.mean())
        area = most = self.area(differs, 10) if self.areas is not None else 0
        if change > 4:
            moved = self.aligned(last, thumb)
            rest = min(rest, float(moved.mean()))
            if area > 24:
                area = min(area, self.area(moved, 10))
        if self.recent:
            cut = change > 18 and rest > 14 and rest > 2.8*float(np.median(self.recent))+8
        else:
            cut = change > 52 and rest > 20
        if self.areas is not None:
            cut = cut or area > 24 and len(self.areas) > 0 and area > 3*float(np.median(self.areas))+8
            self.areas.append(most)
        if cut:
            self.recent.clear()
            if self.areas:
                self.areas.clear()
            return True
        self.recent.append(rest)
        return False


def video_frame(image, matrix="ITU709"):
    """yuv420p in BT.709, tagged as such. from_image alone would use the BT.601 matrix."""
    import av
    return av.VideoFrame.from_image(image).reformat(format="yuv420p", dst_colorspace=matrix, dst_color_range="MPEG",
                                                    dst_color_trc=1, dst_color_primaries=1)


class Movie:
    def __init__(self, path, output, pixels, scale=1, soundtrack=None, exact=False):
        import av
        from contextlib import ExitStack
        self.total, speed = scan(path)
        self.stack = ExitStack()
        try:
            self.file = self.stack.enter_context(opened(path))
            track = self.file.streams.video[0]
            self.scale, self.soundtrack, self.exact = scale, soundtrack, exact
            self.audio_pos, self.period = 0, 1/speed
            self.hdr = int(self.file.streams.video[0].cctx.color_trc) in (HLG, PQ)  # converted to normal colours
            self.frames = packets(self.file, track)
            webm = output.suffix == ".webm"
            codec, settings = platform_support.h264_encoder()
            self.dest = self.stack.enter_context(av.open(str(output), mode="w", format="webm" if webm else "mp4"))
            self.video = self.dest.add_stream("libvpx" if webm else codec, rate=speed)
            self.video.cctx.time_base = CLOCK
            self.video.cctx.pix_fmt = "yuv420p"
            # Say which colours these are (BT.709, limited range); players guess otherwise
            self.video.cctx.color_primaries = self.video.cctx.color_trc = self.video.cctx.color_range = 1
            # VP8 knows only the BT.601 matrix; decoders take that whatever the container says
            self.matrix = "ITU601" if webm else "ITU709"
            self.video.cctx.colorspace = 5 if webm else 1
            self.video.cctx.bit_rate = 6_000_000
            self.video.cctx.options = {"deadline": "realtime", "cpu-used": "4"} if webm else settings
            self.pixels, self.size, self.box, self.last = pixels, None, None, -1
            self.audio = None
            self.waiting = []
            if self.file.streams.audio or soundtrack is not None:
                self.audio = self.dest.add_stream("libopus" if webm else "aac", rate=48000)
                self.audio.cctx.layout = "stereo"
                self.resample = av.AudioResampler(format="flt" if webm else "fltp", layout="stereo", rate=48000)
        except BaseException:
            self.stack.close()
            raise

    def next(self):
        for frame, at in self.frames:
            if isinstance(frame, Image.Image):
                if not self.size:
                    if self.exact:
                        self.size = fitted(frame.size, self.pixels)
                        self.box = (0, 0, *self.size)
                    else:
                        self.size = resolution(frame, self.pixels)
                        self.box = content(frame.size, self.size)
                    w, h = self.box[2]-self.box[0], self.box[3]-self.box[1]
                    self.video.cctx.width, self.video.cctx.height = w*self.scale, h*self.scale
                    if self.exact:
                        self.video.cctx.bit_rate = min(48_000_000, max(6_000_000, w*h*self.scale**2*6))
                    for part in self.waiting:
                        self.dest.mux(self.audio.encode(part))
                    self.waiting.clear()
                if self.exact:
                    return frame.resize(self.size, Image.Resampling.LANCZOS), at
                return prepare(frame, self.size), at
            if self.soundtrack is not None:
                continue
            frame.pts = round(at/frame.time_base)
            for part in self.resample.resample(frame):
                if self.size:
                    self.dest.mux(self.audio.encode(part))
                elif len(self.waiting) < 500:
                    self.waiting.append(part)
                else:
                    raise ValueError
        return None

    def push(self, image, at):
        if not self.exact:
            image = image.crop(self.box)
        frame = video_frame(image, self.matrix)
        self.last = max(self.last+1, round(at/CLOCK))
        frame.time_base, frame.pts = CLOCK, self.last
        self.dest.mux(self.video.encode(frame))

        if self.soundtrack is not None:
            self.write_audio(min(MAX_SECONDS, at+self.period))

    def write_audio(self, end):
        import av
        stop = round(end*16000)
        while self.audio_pos < stop:
            start = self.audio_pos
            self.audio_pos = min(start+2048, stop)
            values = np.zeros((1, self.audio_pos-start), dtype=np.int16)
            chunk = self.soundtrack[start:self.audio_pos]
            values[0, :len(chunk)] = chunk
            frame = av.AudioFrame.from_ndarray(values, format="s16", layout="mono")
            frame.sample_rate, frame.time_base, frame.pts = 16000, Fraction(1, 16000), start
            for part in self.resample.resample(frame):
                self.dest.mux(self.audio.encode(part))

    def finish(self):
        self.dest.mux(self.video.encode())
        if self.audio:
            for part in self.resample.resample(None):
                self.dest.mux(self.audio.encode(part))
            self.dest.mux(self.audio.encode())


def cached_frame(cache, index, image, size=None):
    path = cache/f"{index}.png"
    if path.is_file() and not path.is_symlink() and path.stat().st_size < (54_000_000 if size else 16_000_000):
        try:
            with Image.open(path, formats=("PNG",)) as saved:
                if saved.size == (size or image.size):
                    return saved.convert("RGB")
        except (OSError, ValueError, Image.DecompressionBombError):
            pass
    return None


def checkpoint(cache, index, image):
    import tempfile
    from pathlib import Path
    with tempfile.NamedTemporaryFile(dir=cache, delete=False) as pending:
        image.save(pending, "PNG", compress_level=2)
    Path(pending.name).replace(cache/f"{index}.png")


async def transform(path, output, pixels, stability, render, report, cancel, cache=None):
    movie = await asyncio.to_thread(Movie, path, output, pixels)
    if movie.hdr:
        report(hdr=True)
    prev = painted = None
    # Cache only identical effective inputs inside one job. Different motion histories
    # can produce different inputs even when the source frame repeats.
    recent = OrderedDict()
    count = 0
    try:
        while not cancel.is_set():
            item = await asyncio.to_thread(movie.next)
            if item is None:
                await asyncio.to_thread(movie.finish)
                return count
            frame, at = item
            report(count, movie.total)
            saved = await asyncio.to_thread(cached_frame, cache, count, frame) if cache else None
            if saved is not None:
                painted = saved
            elif prev is None or frame != prev:
                match = await asyncio.to_thread(motion, prev, frame, painted) if prev and stability else None
                guide = blend(frame, match, stability*.45)
                key = hashlib.sha256(guide.tobytes()).digest()
                if key in recent:
                    edited = recent.pop(key)
                else:
                    edited = await render(guide)
                recent[key] = edited
                if len(recent) > 6:
                    recent.popitem(last=False)
                painted = blend(edited, match, stability*.5)
                if cache:
                    await asyncio.to_thread(checkpoint, cache, count, painted)
            await asyncio.to_thread(movie.push, painted, at)
            prev = frame
            count += 1
        raise InterruptedError
    finally:
        await asyncio.to_thread(movie.stack.close)
