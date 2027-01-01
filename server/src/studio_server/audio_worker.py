"""One offline inference job. Only pinned audio models enter this subprocess."""
import bz2
import contextlib
import io
import json
import mmap
import re
import sys
import tarfile
import tempfile
import time
import wave
import zlib
from pathlib import Path

VOICE_BYTES = 300 * 1024**2  # of an unpacked voice
# Fewer letters for each second of voice mean that Whisper may have left something out. Slow speech has fewer as well
LETTERS = 12
PATIENCE = 10  # seconds for a window with all that is read again


def voiced_part(x, rate):
    """The part that is surely vowel: (samples before it, samples after it), or None."""
    import numpy as np
    size, step = round(rate*.04), round(rate*.01)
    low, high = round(rate/400), round(rate/70)
    hits = []
    for pos in range(0, len(x)-size, step):
        frame = x[pos:pos+size]-np.mean(x[pos:pos+size])
        power = np.fft.irfft(np.abs(np.fft.rfft(frame, 2*size))**2)[:size]
        # A periodic frame repeats itself after one vocal fold cycle
        if power[0] > 1e-6*size and np.max(power[low:high]/(1-np.arange(low, high)/size)) > .6*power[0]:
            hits.append(pos)
    # The first and the last frame can still hold some of the consonant: leave it out of the held part,
    # a few milliseconds of it would become a tenth of a second on a long note
    if not hits or hits[-1] <= hits[0]+size:
        return None
    return hits[0]+size, len(x)-hits[-1]


def stretch(x, rate, size):
    """Sample in the spoken word for every sample of the note.

    Consonants before and after the vowel keep their length, so the vowel starts on the beat and
    only it is held. On a short note they shrink, but never more than the word as a whole.
    """
    import numpy as np
    found = voiced_part(x, rate)
    knots = ([0, size], [0, len(x)-1])
    if found:
        lead, tail = found
        ratio = size/len(x)
        first, last = (min(part, max(.3*size, part*ratio)) for part in (lead, tail))
        if first+last < .9*size:
            knots = ([0, first, size-last, size], [0, lead, len(x)-1-tail, len(x)-1])
    return lambda pos: float(np.interp(pos, *knots))


def pitched(samples, rate, size, midi, vibrato, breath, rng):
    """Resynthesize the moving VITS spectral envelope with a score-driven excitation.

    `midi`: one note, or the note of every sample when a syllable is held over several.
    """
    import numpy as np
    x = np.asarray(samples, dtype=np.float64)
    if not len(x) or not np.isfinite(x).all():
        raise ValueError
    live = np.flatnonzero(np.abs(x) > max(.0001, .02*np.max(np.abs(x))))
    if not len(live):
        raise ValueError
    x = x[max(0, live[0]-rate//60):live[-1]+rate//60]
    source = stretch(x, rate, size)
    width = 2**int(np.ceil(np.log2(rate*.04)))
    hop = width//4
    window = np.hanning(width)
    padded = np.pad(x, width)
    t = np.arange(size+2*width)/rate
    if np.ndim(midi):
        # The excitation runs half a window ahead of the note
        midi = np.asarray(midi, dtype=np.float64)[np.clip(np.arange(len(t))-width//2, 0, size-1)]
    phase = np.cumsum(440*2**((midi-69+.35*vibrato*np.sin(t*34))/12)/rate)
    excitation = np.diff(np.floor(phase), prepend=0)
    excitation -= np.diff(phase, prepend=0)
    excitation += rng.normal(0, 10**(breath/20)*.2, len(excitation))
    out = np.zeros(size+width)
    weights = np.zeros_like(out)
    # Retain fricatives and consonant attacks. Smooth harmonic peaks in the cepstrum.
    cutoff = max(4, round(rate*.0016))
    for pos in range(0, size+hop, hop):
        center = width+round(source(pos))
        grain = padded[center-width//2:center+width//2]
        if len(grain) != width:
            continue
        spec = np.abs(np.fft.rfft(grain*window))
        cep = np.fft.irfft(np.log(spec+1e-6))
        cep[cutoff:-cutoff] = 0
        env = np.exp(np.fft.rfft(cep).real)
        env[:max(1, round(55*width/rate))] = 0
        singing = np.fft.irfft(np.fft.rfft(excitation[pos:pos+width]*window)*env)
        singing *= np.linalg.norm(grain*window)/max(1e-6, np.linalg.norm(singing))
        unvoiced = np.clip((spec[int(len(spec)*.32):].sum()/(spec.sum()+1e-6)-.12)*3, 0, 1)
        n = min(width, len(out)-pos)
        out[pos:pos+n] += ((singing*(1-unvoiced)+grain*window*unvoiced)*window)[:n]
        weights[pos:pos+n] += window[:n]**2
    result = (out/np.maximum(weights, .01))[width//2:width//2+size]
    fade = np.linspace(0, 1, min(rate//120, size//2))
    result[:len(fade)] *= fade
    result[-len(fade):] *= fade[::-1]
    return result


def perform_score(voice, payload):
    import numpy as np
    cache = {}
    rate = voice.sample_rate
    notes = payload["notes"]
    beat = 30*rate/payload["tempo"]
    words = iter(payload["lyrics"].split()*len(notes) if len(payload["lyrics"].split()) == 1
                 else payload["lyrics"].split())
    rng = np.random.default_rng(payload["seed"])
    ticks = payload.get("ticks") or [48]*len(notes)
    # [word, start, [(end, note), ...]]; "-" holds the word before it over one more note
    phrases = []
    elapsed = start = end = 0
    for i, midi in enumerate(notes):
        delay = 14/48 if payload["swing"] and i%2 == 0 and i+1 < len(notes) else 0
        elapsed += ticks[i]
        end = round((elapsed/48+delay)*beat)
        if midi:
            word = next(words)
            if word == "-":
                if not phrases or phrases[-1][2][-1][0] != start:
                    raise ValueError
                phrases[-1][2].append((end, midi))
            else:
                phrases.append([word, start, [(end, midi)]])
        start = end
    out = np.zeros(end, dtype=np.float32)
    for word, start, held in phrases:
        if word not in cache:
            audio = voice.generate(word, speed=.9)
            if len(audio.samples) > rate*10 or audio.sample_rate != rate:
                raise ValueError
            cache[word] = np.asarray(audio.samples, dtype=np.float32)
            if len(cache)>32:
                del cache[next(iter(cache))]
        stop, midi = held[-1]
        if len(held) > 1:
            borders = [start, *(end for end, _ in held)]
            midi = np.repeat([float(note) for _, note in held], np.diff(borders))
            # Glide for 40 ms between the notes: a jump inside a vowel clicks
            glide = max(1, round(rate*.04))
            midi = np.convolve(np.pad(midi, (glide//2, glide-1-glide//2), mode="edge"), np.ones(glide)/glide, "valid")
        out[start:stop] = pitched(cache[word], rate, stop-start, midi, payload["vibrato"], payload["breath"], rng)
    peak = np.max(np.abs(out))
    if peak < 1e-6 or not np.isfinite(peak):
        raise ValueError
    buf = io.BytesIO()
    with wave.open(buf, "wb") as target:
        target.setparams((1, 2, rate, 0, "NONE", ""))
        target.writeframes((out*(31000/peak)).astype("<i2").tobytes())
    return buf.getvalue()


def unpack(archive, folder):
    # The sizes in the headers are only what the archive says about itself, and long names and other extra
    # headers count nowhere. So the plain bytes are counted first, before tarfile reads any of them.
    with tempfile.TemporaryFile(dir=folder.parent) as plain:
        with bz2.open(archive) as source:
            while block := source.read(1024**2):
                if plain.tell() + len(block) > VOICE_BYTES + 16 * 1024**2:  # headers and padding on top
                    raise ValueError("Invalid voice archive")
                plain.write(block)
        plain.seek(0)
        with tarfile.open(fileobj=plain, mode="r:") as tar:
            members = []
            total = 0
            for member in tar:
                total += member.size
                if (len(members) >= 4000 or member.size < 0 or total > VOICE_BYTES or member.issparse()
                        or not (member.isfile() or member.isdir())):
                    raise ValueError("Invalid voice archive")
                members.append(member)
            tar.extractall(folder, members=members, filter="data")


class Voice:
    """A Piper voice. sherpa-onnx 2 takes phonemes and no longer makes them from the text itself."""

    def __init__(self, s, root, model):
        vits = s.OfflineTtsVitsModelConfig(model=str(model), tokens=str(root / "tokens.txt"))
        config = s.OfflineTtsConfig(model=s.OfflineTtsModelConfig(vits=vits, num_threads=2))
        if not config.validate():
            raise ValueError("Voice configuration")
        self.sherpa, self.root = s, root
        self.tts = s.OfflineTts(config)
        self.sample_rate, self.language = self.tts.sample_rate, self.tts.lang

    def generate(self, text, speed):
        from studio_server.phonemes import phonemize
        config = self.sherpa.GenerationConfig()
        config.speed = speed
        config.phoneme_codepoints = [[ord(char) for char in sentence]
                                     for sentence in phonemize(text, self.language, self.root)]
        return self.tts.generate("", config)


def breaths(text):
    """(text, seconds of silence after it) for each paragraph and each line that ends a sentence, such as an entry of a list.

    A voice leaves less than 0.2 s between two sentences, whatever stands between them. In one piece with the next
    paragraph, a question would also lose its mark and its tone (`phonemes.clause_end`).
    """
    text = re.sub(r"(?m)^[ \t]*(?:[-*_=~][ \t]*){3,}$", "", text)  # a line across the page
    parts = re.split(r"([ \t]*\n[ \t]*\n\s*|(?:(?<=[.!?…])|(?<=[.!?…][\"”“»)]))[ \t]*\n\s*)", text.strip())
    return [(part, 0 if not gap else .4 if gap.count("\n") > 1 else .2) for part, gap in zip(parts[::2], [*parts[1::2], ""], strict=True)]


def synthesize(s, archive, payload, work=None):
    """`work`: folder of this job for the unpacked voice; the server removes it if this process is stopped.

    `payload["unpacked"]`: the voice from an earlier job, checked by the server. Without it the voice
    stays in `work/voice` for the server to keep (audio_tools.Voices).
    """
    import numpy as np

    from studio_server.spoken import spoken

    with tempfile.TemporaryDirectory(dir=work) as temp:
        ready = payload.get("unpacked")
        folder = Path(ready or Path(work or temp)/"voice")
        if not ready and "digests" in payload:
            import hashlib
            with archive.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != payload["digests"][0]:
                    raise ValueError
        if not ready:
            unpack(archive, folder)
        model, = folder.rglob("*.onnx")
        voice = Voice(s, model.parent, model)
        if "notes" in payload:
            return perform_score(voice, payload)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            wav.setparams((1, 2, voice.sample_rate, 0, "NONE", ""))
            for text, silence in breaths(spoken(payload["text"], voice.language)):
                output = voice.generate(text, speed=payload["speed"])
                wav.writeframes((np.clip(output.samples, -1, 1) * 32767).astype("<i2").tobytes())
                wav.writeframes(bytes(2*int(silence/payload["speed"]*voice.sample_rate)))
        del voice
        return buf.getvalue()


def separate(s, files, samples):
    """Split stereo 44.1 kHz PCM in bounded windows with context on both sides.

    Each window also begins and ends with a little silence: the way back from the spectrum makes a loud click of the
    first samples, and no window before them hides it at the start of a song.
    """
    import numpy as np
    import zipfile

    cfg = s.OfflineSourceSeparationSpleeterModelConfig(vocals=files[0], accompaniment=files[1])
    model = s.OfflineSourceSeparationModelConfig(spleeter=cfg, num_threads=2)
    config = s.OfflineSourceSeparationConfig(model=model)
    if not config.validate():
        raise ValueError("Invalid source separation model")
    separator = s.OfflineSourceSeparation(config)
    rate = 44100
    total, edge = samples.shape[1], 4096
    stems = [io.BytesIO(), io.BytesIO()]
    for start in range(0, total, rate * 15):
        end = min(start + rate * 15, total)
        left = max(0, start - rate)
        window = samples[:, left:end + rate]
        window = np.pad(window, ((0, 0), (edge, max(rate * 2 - window.shape[1], 0) + edge)))
        result = separator.process(sample_rate=rate, samples=np.ascontiguousarray(window))
        if result.sample_rate != rate or len(result.stems) != 2:
            raise ValueError("Unexpected output")
        for stem, buf in zip(result.stems, stems):
            chunk = np.asarray(stem.data)[:, edge+start-left:edge+end-left]
            if chunk.shape != (2, end-start) or not np.isfinite(chunk).all():
                raise ValueError("Invalid samples")
            buf.write((np.clip(chunk.T, -1, 1) * 32767).astype("<i2").tobytes())
    result = io.BytesIO()
    with zipfile.ZipFile(result, "w") as archive:
        for name, buf in zip(("vocals.wav", "accompaniment.wav"), stems):
            data = io.BytesIO()
            with wave.open(data, "wb") as wav:
                wav.setparams((2, 2, rate, 0, "NONE", ""))
                wav.writeframes(buf.getvalue())
            archive.writestr(name, data.getvalue())
    return result.getvalue()


def detect(s, files, samples, count):
    seg = s.OfflineSpeakerSegmentationPyannoteModelConfig(model=files[0])
    config = s.OfflineSpeakerDiarizationConfig(
        segmentation=s.OfflineSpeakerSegmentationModelConfig(pyannote=seg, num_threads=2),
        embedding=s.SpeakerEmbeddingExtractorConfig(model=files[1], num_threads=2),
        clustering=s.FastClusteringConfig(num_clusters=count or -1, threshold=0.5))
    if not config.validate():
        raise ValueError("Speaker configuration")
    diarizer = s.OfflineSpeakerDiarization(config)
    result = diarizer.process(samples)
    turns, names = [], {}  # numbered in the order they speak: the numbers of the model begin anywhere in a short recording
    for segment in result.sort_by_start_time():
        start, end = max(0, round(segment.start * 16000)), min(len(samples), round(segment.end * 16000))
        if end > start:
            turns.append(dict(start=start, end=end, speaker=names.setdefault(segment.speaker, len(names) + 1)))
    return {"turns": turns}


def energies(samples, size):
    """The energy of each piece of `size` samples."""
    import numpy as np
    return np.square(np.asarray(samples[:len(samples)//size*size], dtype=np.float64)).reshape(-1, size).sum(axis=1)


def calm(samples, first, last, rate=16000):
    """Where to cut between two places: the quietest 0.2 s, and in there the quietest moment, because a pause between two
    words can be shorter than that."""
    import numpy as np
    hop, quiet = rate//100, 20
    energy = energies(samples[first:last], hop)
    start = int(np.argmin(np.convolve(energy, np.ones(quiet), "valid")))
    moment = np.convolve(energy[start:start+quiet], np.ones(5), "valid")
    return first+(start+int(np.argmin(moment))+2)*hop + hop//2


def pauses(samples, rate=16000, limit=27, search=3):
    """Cut a recording into windows Whisper can read (30 s at most), in pauses and not inside words: in the last `search`
    seconds before the limit."""
    start, windows = 0, []
    while len(samples)-start > limit*rate:
        cut = calm(samples, start+(limit-search)*rate, start+limit*rate, rate)
        windows.append((start, cut))
        start = cut
    return [*windows, (start, len(samples))]


def voiced_seconds(samples, rate=16000):
    """How long somebody speaks, without the pauses and above the noise of the room."""
    import numpy as np
    energy = energies(samples, rate//50)
    return np.count_nonzero(energy > max(.01*np.percentile(energy, 90), 4*np.percentile(energy, 10)))/50 if len(energy) else 0


def letters(text):
    """Letters and digits. A Chinese or Japanese sign stands for about three."""
    return sum(3 if ord(char) >= 0x2E80 else 1 for char in text if char.isalnum())


def looping(text):
    """Whether the model wrote the same again and again, with the measure Whisper itself has for it."""
    data = text.encode()
    return len(text) > 40 and len(data) > 2.4*len(zlib.compress(data))


def once(text):
    """Without what stands there again and again: a small model writes "9. 9. 9. 9. ..." for a short "Nein.". Somebody may say
    a word seven times in a row and a sentence four times."""
    text = re.sub(r"(?<!\w)([^\w\s]?\w.{0,11}?\W+)\1{7,}", r"\1", text+" ")
    return re.sub(r"(?<!\w)([^\w\s]?\w.{11,119}?\W+)\1{4,}", r"\1", text).strip()


def hear(recognizer, window, multilingual, rate=16000):
    """What Whisper writes down for one window.

    A small model sometimes leaves out whole sentences of fast speech and does not say so. If there are few words for so much
    voice, both halves are read again, and they count if they have clearly more. If they have not, their halves are tried,
    and that is all. Nobody waits for this on a computer that needs long for one window.
    """
    import numpy as np
    started = time.monotonic()
    whole = decode(recognizer, window, multilingual, rate)
    took = time.monotonic() - started

    def read(part):
        """A half, or None if nobody speaks in it. Whisper invents sentences for noise and music, and next to real words
        nobody would notice them any more."""
        from studio_server.dictation import has_voice, windows_text
        pcm = (np.clip(part, -1, 32767/32768)*32768).astype("<i2").tobytes()
        if not has_voice(pcm):
            return None
        # "[Music]", "(upbeat music)", "*sad music*": nobody said that
        text = re.sub(r"\[[^\]]{0,60}\]|\([^)]{0,60}\)|\*[^*]{0,60}\*|[♪♫]+", " ", decode(recognizer, part, multilingual, rate))
        return "" if looping(text) else windows_text([{"text": text, "start": 0, "end": len(part)/rate}], pcm)

    def complete(part, text, tries):
        if text is None:
            return ""
        if len(part) <= 5*rate or letters(text) >= LETTERS*voiced_seconds(part, rate) or \
                time.monotonic() - started + 2*took > PATIENCE:
            return text
        cut = calm(part, len(part)//3, len(part)*2//3, rate)
        halves = [(half, read(half)) for half in (part[:cut], part[cut:])]
        if not more(sum(letters(found or "") for _, found in halves), text):
            tries -= 1
        if tries:
            halves = [(half, complete(half, found, tries)) for half, found in halves]
        found = " ".join(filter(None, (found for _, found in halves)))
        return found if more(letters(found), text) else text

    def more(count, text):
        return count > 1.15*letters(text)
    return complete(window, whole, 2)


def decode(recognizer, window, multilingual, rate=16000):
    stream = recognizer.create_stream()
    # Otherwise sherpa-onnx 2 stops after 6 tokens for each second: in the middle of a short or a fast sentence
    stream.set_option("max_tokens_per_second", "50")
    stream.set_option("max_context_tokens", "-1")
    stream.accept_waveform(rate, window)
    recognizer.decode_stream(stream)
    text = stream.result.text.strip()
    # After an error in the model the result stays empty, without an exception. The language is always there otherwise
    if not text and multilingual and not stream.result.lang:
        raise RuntimeError("Whisper gave no result")
    return once(text)


def multilingual(encoder):
    """A model for English alone names no language. It says so itself, in the notes at the end of the file, where sherpa-onnx
    looks as well; `tiny.en` in the name is only a habit."""
    note = b"is_multilingual\x12\x01"
    with contextlib.suppress(OSError, ValueError), open(encoder, "rb") as file, mmap.mmap(file.fileno(), 0, access=mmap.ACCESS_READ) as data:
        if (at := data.rfind(note)) >= 0:
            return data[at + len(note):at + len(note) + 1] != b"0"
    return not re.search(r"\.en\b", Path(encoder).name)


def transcribe(s, files, samples):
    """`parts` are the windows: the server drops invented sentences one by one (`dictation.windows_text`)."""
    import numpy as np
    recognizer = s.OfflineRecognizer.from_whisper(encoder=files[1], decoder=files[0], tokens=files[2],
                                                 language="", task="transcribe", num_threads=2)
    parts = []
    for start, end in pauses(samples):
        window = samples[start:end]
        if not len(window) or np.max(np.abs(window)) < 330/32768:
            continue  # like dictation.is_silent: Whisper invents text for silence
        parts.append({"text": hear(recognizer, window, multilingual(files[1])), "start": start/16000, "end": end/16000})
    return {"text": " ".join(part["text"] for part in parts).strip(), "parts": parts}


if __name__ == "__main__":
    import numpy as np
    import sherpa_onnx as sherpa

    action, count, *files = sys.argv[1:]
    data = sys.stdin.buffer.read()
    if action == "music":
        samples = np.frombuffer(data, dtype="<i2").reshape(-1, 2).T.astype(np.float32) / 32768
        result = separate(sherpa, files, samples)
    elif action == "tts":
        result = synthesize(sherpa, Path(files[0]), json.loads(data), Path.cwd())
    else:
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768
        output = (detect(sherpa, files, samples, int(count)) if action == "diarization"
                  else transcribe(sherpa, files, samples))
        result = json.dumps(output).encode()
    sys.stdout.buffer.write(result)
