"""Score-driven synthesis for pinned Japanese DiffSinger exports, in a short-lived CPU worker."""
import hashlib
import io
import json
import re
import sys
import wave
from pathlib import Path

import numpy as np

RATE, HOP = 44100, 512
PHONES = "PAD AP N SP a b ch cl d e f g h i j k m n o p r s sh t ts u wa ya yo yu z".split()


class Unsingable(ValueError):
    """The text is the first syllable that cannot be sung."""


def syllable(text):
    """Phonemes of one romaji syllable."""
    word, text = text, text.lower().replace("l", "r")
    if text == "n":
        return ["N"]
    if text in ("wa", "ya", "yo", "yu"):
        return [text]
    if text == "wo":
        return ["o"]  # the particle is spoken like the vowel
    if m := re.fullmatch(r"([bghkmnpr])(y[aou])", text):
        return list(m.groups())
    m = re.fullmatch(r"(sh|ch|ts|[bdfghjkmnprstz])?([aeiou])", text)
    if not m:
        raise Unsingable(word)
    return list(filter(None, m.groups()))


def score(body):
    notes, bpm = body["notes"], body["tempo"]
    words = body["lyrics"].split()
    if not any(notes) or len(words) not in (1, sum(bool(n) for n in notes)):
        raise ValueError
    tokens, spans, f0, breath, voice = [], [], [], [], []
    word = 0
    last = None
    for lyric in words:
        if lyric != "-":
            syllable(lyric)
    ticks = body.get("ticks") or [48]*len(notes)
    elapsed = 0
    for i, note in enumerate(notes):
        elapsed += ticks[i]
        delay = 14/48 if body.get("swing") and not i%2 and i+1 < len(notes) else 0
        end = round((elapsed/48+delay)*30*RATE/(bpm*HOP))
        length = end - len(f0)
        if not note:
            phones = ["SP"]
        else:
            lyric = words[word % len(words)]
            phones = [last] if lyric == "-" and last else syllable(lyric)
            word += 1
        last = phones[-1] if note else None
        attack = min(6, length//3) if len(phones) > 1 else 0
        tokens.extend(PHONES.index(p) for p in phones)
        spans.extend([attack, length-attack] if attack else [length])
        seconds = np.arange(length) * HOP / RATE
        vibrato = body["vibrato"] * .36 * np.clip((seconds-.08)/.12, 0, 1) * np.sin(2*np.pi*5.4*seconds)
        pitch = 440 * 2**((note + vibrato - 69)/12)
        f0.extend(pitch if note else np.zeros(length))
        breath.extend([-18.0]*attack + [body["breath"] if note else -80.]*(length-attack))
        voice.extend([-24.0]*attack + [-5.0 if note else -80.]*(length-attack))
    return dict(tokens=np.array([tokens], np.int64), durations=np.array([spans], np.int64),
                f0=np.array([f0], np.float32), breathiness=np.array([breath], np.float32),
                voicing=np.array([voice], np.float32))


def render(body, acoustic, vocoder):
    plan = score(body)
    samples = []
    # Keep F0 continuous across unvoiced regions so the acoustic model never sees log(0).
    pitch = plan["f0"][0]
    voiced = pitch > 0
    positions = np.flatnonzero(voiced)
    pitch[~voiced] = pitch[positions[np.minimum(np.searchsorted(positions, np.flatnonzero(~voiced)), len(positions)-1)]]
    for boundary in np.cumsum(plan["durations"][0])[:-1]:
        if (boundary >= 2 and boundary+2 < len(pitch) and voiced[boundary-1] and voiced[boundary]
                and abs(pitch[boundary-1]-pitch[boundary]) > 1):
            pitch[boundary-2:boundary+2] = np.geomspace(pitch[boundary-2], pitch[boundary+1], 4)
    rng = np.random.default_rng(body["seed"])
    offset = 0
    # Bound attention memory by cutting on phoneme boundaries, with context on both sides.
    durations = plan["durations"][0]
    borders = np.r_[0, np.cumsum(durations)]
    while offset < len(durations):
        end = min(len(durations), int(np.searchsorted(borders, borders[offset]+768))-1)
        first, stop = max(0, offset-2), min(len(durations), end+2)
        data = {k: v[:, first:stop] if k in ("tokens", "durations") else v[:, borders[first]:borders[stop]]
                for k, v in plan.items()}
        pitch = data["f0"]
        data.update(gender=np.zeros_like(pitch), velocity=np.ones_like(pitch),
                    depth=np.array(.6, np.float32), steps=np.array(body["steps"], np.int64))
        for spec in acoustic.get_inputs():
            if spec.name == "noise":
                data["noise"] = rng.standard_normal((1, 1, 128, pitch.size), dtype=np.float32)
        mel = acoustic.run(None, data)[0]
        if mel.shape != (1, pitch.size, 128) or not np.isfinite(mel).all():
            raise ValueError
        raw = vocoder.run(None, {"mel": mel, "f0": pitch})[0].reshape(-1)
        if len(raw) != pitch.size*HOP or not np.isfinite(raw).all():
            raise ValueError
        samples.append(raw[(borders[offset]-borders[first])*HOP:(borders[end]-borders[first])*HOP])
        offset = end
    pcm = np.concatenate(samples)
    length = round(sum(body.get("ticks") or [48]*len(body["notes"]))*30*RATE/(48*body["tempo"]))
    pcm = np.pad(pcm[:length], (0, max(0, length-len(pcm))))
    envelope = np.repeat(voiced, HOP).astype(np.float32)
    # A short raised-cosine fade suppresses clicks at rests and phrase edges.
    fade = np.sin(np.linspace(0, np.pi/2, 220))**2
    for start in np.flatnonzero(voiced & ~np.r_[False, voiced[:-1]]):
        envelope[start*HOP:start*HOP+len(fade)] *= fade
    for end in np.flatnonzero(voiced & ~np.r_[voiced[1:], False])+1:
        envelope[end*HOP-len(fade):end*HOP] *= fade[::-1]
    pcm[:min(len(pcm), len(envelope))] *= envelope[:len(pcm)]
    if np.max(np.abs(pcm)) < 1e-6:
        raise ValueError
    pcm *= .96 / max(.1, np.max(np.abs(pcm)))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as target:
        target.setparams((1, 2, RATE, 0, "NONE", "NONE"))
        target.writeframes((pcm * 32767).astype("<i2").tobytes())
    return buf.getvalue()


def synthesize(body, files):
    import onnxruntime as ort

    opts = ort.SessionOptions()
    opts.intra_op_num_threads = 4
    opts.inter_op_num_threads = 1
    ort.set_seed(body["seed"])
    models = []
    for path, digest in zip(files, body["digests"], strict=True):
        # Load the verified bytes themselves. External tensor paths cannot be resolved.
        data = Path(path).read_bytes()
        if hashlib.sha256(data).hexdigest() != digest:
            raise ValueError
        models.append(ort.InferenceSession(data, sess_options=opts, providers=["CPUExecutionProvider"]))
    return render(body, *models)


if __name__ == "__main__":
    sys.stdout.buffer.write(synthesize(json.load(sys.stdin), sys.argv[3:]))
