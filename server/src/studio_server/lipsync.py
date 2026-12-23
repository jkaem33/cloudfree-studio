"""Wav2Lip 96. Synchronize a selected face against mono audio on the source clock."""
import io
import json
import struct
from collections import deque
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

from . import film, onnx_vision, platform_support, temporal


def mel_edges():
    """Edges of the 80 bands on the Slaney scale: linear up to 1 kHz, logarithmic above."""
    def mel(f):
        return f*3/200 if f < 1000 else 15+27*np.log(f/1000)/np.log(6.4)
    m = np.linspace(mel(55), mel(7600), 82)
    return np.where(m < 15, m*200/3, 1000*np.exp((m-15)*np.log(6.4)/27))


def spectrogram(samples):
    """Mel features as Wav2Lip was trained on: 16 kHz, 80 frames/s, 80 bands, -100 dB floor,
    20 dB reference, range +-4. No level correction, the training data had none either."""
    if not samples.size or not samples.any():
        raise ValueError
    source = samples.astype(np.float32)/32768
    source[1:] -= .97*source[:-1]
    edges = mel_edges()
    f = np.arange(401)[None, :]*20
    a, b, c = edges[:-2, None], edges[1:-1, None], edges[2:, None]
    bank = np.maximum(0, np.minimum((f-a)/(b-a), (c-f)/(c-b)))*(2/(c-a))
    windows = np.lib.stride_tricks.sliding_window_view(np.pad(source, 400), 800)[::200]
    mel = np.empty((80, len(windows)+16), np.float32)
    mel.fill(-4)
    for start in range(0, len(windows), 512):
        block = windows[start:start+512]*np.hanning(801)[:-1]
        magnitude = np.abs(np.fft.rfft(block)).T
        # 8*((20*log10(x) - 20) + 100)/100 - 4
        mel[:, start:start+len(block)] = np.clip(1.6*np.log10(np.maximum(1e-5, bank@magnitude))+2.4, -4, 4)
    return mel


# Of the 12 x 12 fields around a head those that show it, not what is behind it
HEAD = np.hypot(*np.mgrid[-11:12:2, -11:12:2]/11) < 1


class Tracker:
    """Short-lived motion and appearance reference. Never persist face crops.

    Everything counts in steps of 1/25 s, so the frame rate of the clip makes no difference.
    """

    PATIENCE = 25  # steps without the face after which another one could be mistaken for it
    # Differences of the whole head from picture to picture (0 to 1), measured with drawn people:
    JUMP = .08     # a head at rest stays below this from one picture to the next
    SAME = .1      # after a jump or a gap: the same person is that close to the last sure picture
    FAST = .22     # and that close while it moves without a gap

    def __init__(self, point):
        self.point = point
        self.last = self.anchor = self.recent = None
        self.velocity = (0., 0.)
        self.last_at = None
        self.rival = False  # a similar face is next to the chosen one
        self.ambiguous = False
        self.sure = self.seen = None  # the head when it was last accepted, and at its place in the last picture
        self.steps = deque(maxlen=8)
        self.close = False  # any other face is next to the chosen one: they may be about to cross
        self.doubt = False  # the picture jumped at the face: from there on it may be another person

    def lost(self, at):
        """The face was gone for more than a second."""
        return self.last_at is not None and float(at-self.last_at)*25 > self.PATIENCE+.01

    @staticmethod
    def near(box, other):
        """The two faces touch or nearly do."""
        x, y, w, h = box
        a, b, c, d = other
        return abs(a+c/2-x-w/2) < .6*(w+c) and abs(b+d/2-y-h/2) < .6*(h+d)

    @staticmethod
    def patch(frame, box):
        x, y, w, h = box
        # Ignore the moving mouth and the background at the sides.
        bounds = ((x+.14*w)*frame.width, (y+.08*h)*frame.height,
                  (x+.86*w)*frame.width, (y+.63*h)*frame.height)
        patch = frame.resize((12, 10), Image.Resampling.BILINEAR, bounds)
        return np.asarray(patch, dtype=np.float32)/255

    @staticmethod
    def head(frame, box):
        """Hair, face and what is right next to it, without the mouth."""
        x, y, w, h = box
        left, top = max(0, (x-.1*w)*frame.width), max(0, (y-.3*h)*frame.height)
        right, bottom = min(frame.width, (x+1.1*w)*frame.width), min(frame.height, (y+.65*h)*frame.height)
        if right-left < 1 or bottom-top < 1:
            return np.zeros((12, 12, 3), np.float32)
        return np.asarray(frame.resize((12, 12), Image.Resampling.BILINEAR, (left, top, right, bottom)), dtype=np.float32)/255

    @staticmethod
    def apart(one, other):
        """The quarter that differs most counts: often only the hair or the skin is different."""
        parts = np.sort(np.abs(one-other).mean(axis=-1)[HEAD])
        return float(parts[-len(parts)//4:].mean())

    def follow_place(self, frame, looks):
        """Notice a sudden change at the face, also while the detector does not see it: a person who is
        replaced in front of the same background changes too little of the picture for a cut."""
        place = self.head(frame, self.last)
        step = min(self.apart(v, self.seen) for v in (place, *looks))
        usual = float(np.median(self.steps)) if self.steps else 0.
        if step > min(self.FAST, max(self.JUMP, 2.5*usual+.03)):
            self.doubt = True
        else:
            self.steps.append(step)
        self.seen = place

    def update(self, frame, boxes, at):
        if self.lost(at) or self.ambiguous:
            return None
        candidates = []
        gap = max(.01, float(at-self.last_at)*25) if self.last else 1.
        late = max(0., gap-1)
        px, py = self.point
        if self.last:
            x, y, w, h = self.last
            px, py = x+w/2+self.velocity[0]*min(gap, 4), y+h/2+self.velocity[1]*min(gap, 4)
        fits = []
        for box in boxes:
            a, b, c, d = box
            if not (0 <= a < a+c <= 1 and 0 <= b < b+d <= 1 and min(c*frame.width, d*frame.height) >= 24):
                continue
            if not self.last:
                if not (a <= px <= a+c and b <= py <= b+d):
                    continue
                distance = np.hypot((a+c/2-px)/c, (b+d/2-py)/d)
            else:
                distance = np.hypot((a+c/2-px)/w, (b+d/2-py)/h)
                if distance > min(1.6, .6+.18*late) or not (.55*w<c<1.8*w and .55*h<d<1.8*h):
                    continue
            fits.append((box, distance, self.head(frame, box)))
        if self.last:
            self.follow_place(frame, [look for *_, look in fits])
        for box, distance, look in fits:
            c, d = box[2:]
            cost = distance
            sample = self.patch(frame, box)
            if self.last:
                if self.apart(look, self.sure) > (self.SAME if self.doubt or self.close or late > .5 else self.FAST):
                    continue
                delta = np.mean(np.abs(sample-self.recent))
                drift = np.mean(np.abs(sample-self.anchor))
                if delta > (.15 if late > .5 else .23) or drift > .28:
                    continue
                cost = .32*distance + 2*delta + drift + .1*abs(np.log(c*d/(w*h)))
            candidates.append((cost, tuple(box), sample, look))
        candidates.sort(key=lambda v: v[0])
        # Two similar people met, or the face comes back and there are two: which one is it?
        # Changing the wrong mouth is worse than none, so this needs the person's decision.
        if self.last and (len(candidates) > 1 and late > .5 or not candidates and self.rival):
            self.ambiguous = True
            return None
        if not candidates or len(candidates)>1 and candidates[1][0]-candidates[0][0] < .11:
            return None
        _, box, sample, look = candidates[0]
        self.sure = self.seen = look
        self.doubt = False
        self.close = any(self.near(box, other) for other in boxes if tuple(other) != box)
        self.rival = any(self.near(box, other) and np.mean(np.abs(self.patch(frame, other)-sample)) < .23
                         for other in boxes if tuple(other) != box)
        if self.last:
            a, b, c, d = box
            self.velocity = ((a+c/2-x-w/2)/gap, (b+d/2-y-h/2)/gap)
            self.recent = .75*self.recent+.25*sample
        else:
            self.anchor = self.recent = sample
        self.last, self.last_at = box, at
        return box


class Follow:
    """Which face is changed at which time, and why others stay as they are.

    `targets`: [(seconds, point)], each chosen and allowed by the person. A cut, two people who
    cross or a face that is gone for over a second end a target. Nobody else takes its place.
    `voiced(at)`: is there speech at this moment? Without it the picture stays as it is.
    """

    def __init__(self, targets, voiced=None):
        self.targets = list(targets)
        self.voiced = voiced
        self.tracker = None
        self.state = "before_target"
        self.since = 0
        self.cuts = film.Cuts()
        self.synced = self.skipped = 0
        self.stopped_at = None
        self.segments = []
        self.silent = False  # the face was there at some time, but no speech with it

    async def step(self, frame, at, period, find):
        """Box of the chosen face in this frame or None. `find()` asks the face detector."""
        cut = self.cuts.add(frame)
        box = None
        if self.targets and at+period/2 >= self.targets[0][0]:
            self.tracker = Tracker(self.targets.pop(0)[1])
            self.state, self.since, self.stopped_at = "missing", at, None
        elif cut and self.tracker:
            self.stop("cut", at)
        if self.tracker:
            boxes = await find()
            box = self.tracker.update(frame, boxes, at)
            if box and self.voiced and not self.voiced(at):
                box, self.state, self.silent = None, "silent", True
            elif box:
                self.state = "synced"
            elif self.tracker.ambiguous:
                self.stop("ambiguous", at)
            elif self.tracker.lost(at):
                self.stop("stopped", at)
            elif not self.tracker.last and float(at-self.since)*25 > Tracker.PATIENCE:
                self.stop("missing", at)
            else:
                self.state = "missing"
        self.synced += box is not None
        self.skipped += box is None
        start, end = round(float(at), 2), round(float(at+period), 2)
        if self.state == "synced" and [part["state"] for part in self.segments[-2:]] == ["synced", "silent"] \
                and start-self.segments[-1]["from"] < 1:
            self.segments.pop()  # a breath between two words is counted, but is no passage of its own
        if self.segments and self.segments[-1]["state"] == self.state:
            self.segments[-1]["to"] = end
        elif len(self.segments) < 120:  # the list has to fit into one header line
            self.segments.append({"from": start, "to": end, "state": self.state})
        return box

    def stop(self, state, at):
        self.tracker, self.state, self.stopped_at = None, state, round(float(at), 2)

    @property
    def hopeless(self):
        """No face was ever found and no other target follows."""
        return not self.synced and not self.targets and not self.tracker and not self.silent

    def view(self):
        return {"synced": self.synced, "skipped": self.skipped, "stopped_at": self.stopped_at,
                "segments": self.segments}


def speech(mel, at):
    """The sound features that belong to this moment, or None: the voice has ended or is silent."""
    start = max(0, int(at*80))
    audio = mel[:, start:start+16]
    return None if audio.shape != (80, 16) or np.max(audio) <= -3.99 else audio


def apply(image, at, box, mel, session, strength):
    x, y, w, h = box
    left, top = max(0, round((x-.04*w)*image.width)), max(0, round((y-.08*h)*image.height))
    right = min(image.width, round((x+1.04*w)*image.width))
    bottom = min(image.height, round((y+1.12*h)*image.height))
    if min(right-left, bottom-top) < 24:
        return image
    audio = speech(mel, at)
    if audio is None:
        return image
    crop = image.crop((left, top, right, bottom))
    pixels = np.asarray(crop.resize((96, 96), Image.Resampling.LANCZOS), dtype=np.float32)[:, :, ::-1]/255.
    masked = pixels.copy()
    masked[48:] = 0
    face = np.concatenate((masked, pixels), axis=2).transpose(2, 0, 1)[None].copy()
    output = session.run(None, {"source": audio[None, None].copy(), "target": face})[0]
    if output.shape != (1, 3, 96, 96) or not np.isfinite(output).all():
        raise ValueError
    rgb = output[0, ::-1].transpose(1, 2, 0)
    generated = Image.fromarray(np.clip(rgb*255+.5, 0, 255).astype(np.uint8)).resize(crop.size, Image.Resampling.BICUBIC)
    v, u = np.mgrid[:96, :96]
    mask = ((u-48)/36)**2+((v-66)/21)**2 <= 1
    alpha = Image.fromarray((mask*255*strength).astype(np.uint8)).filter(ImageFilter.GaussianBlur(4))
    result = image.copy()
    result.paste(generated, (left, top), alpha.resize(crop.size))
    return result


def detector(manager=None):
    """The program `detect` talks to: Vision on a Mac, YuNet elsewhere (`manager` finds the model)."""
    if not platform_support.IS_MACOS:
        return onnx_vision.command(manager, "faces")
    helper = Path(__file__).with_name("studio-vision")
    return [str(helper), "faces"] if helper.is_file() else ["/usr/bin/swift", str(helper.with_name("vision.swift")), "faces"]


def load(path, source, soundtrack):
    import onnxruntime as ort
    mel = spectrogram(temporal.reference_audio(source) if soundtrack is None else soundtrack)
    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.add_session_config_entry("session.intra_op.allow_spinning", "0")
    return mel, ort.InferenceSession(path.read_bytes(), opts, providers=["CPUExecutionProvider"])


async def detect(proc, image):
    thumbnail = image.copy()
    thumbnail.thumbnail((768, 768))
    encoded = io.BytesIO()
    thumbnail.save(encoded, "JPEG", quality=94)
    data = encoded.getvalue()
    proc.stdin.write(struct.pack("<I", len(data))+data)
    await proc.stdin.drain()
    answer = await proc.stdout.readline()
    if not answer:
        raise BrokenPipeError
    return json.loads(answer)
