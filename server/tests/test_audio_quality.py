"""Speech, vocals and transcription: natural pauses, held notes, workers that end and explain. No model."""
import asyncio
import io
import json
import os
import signal
import subprocess
import sys
import threading
import time
import wave
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest

from studio_server import audio_tools, audio_worker, singer
from studio_server.i18n import msg

RATE = 16000
VOICE = "piper-thorsten"


def voice(seconds):
    """A tone that glides up and down, as a voice does and an instrument does not."""
    t = np.arange(round(seconds*RATE))/RATE
    return .4*np.sin(2*np.pi*(220*t + 4*np.sin(2*np.pi*1.3*t)))


def words_and_gaps(seconds, word=.4, gap=.1):
    """Tone words with short pauses: (samples, True where a word sounds)."""
    sounding = (np.arange(seconds*RATE)/RATE % (word+gap)) < word
    return (voice(seconds)*sounding).astype(np.float32), sounding


class Recognizer:
    def __init__(self, texts=None, lang="en"):
        self.lengths, self.texts, self.lang, self.options = [], texts, lang, {}

    def create_stream(self):
        stream = SimpleNamespace(result=SimpleNamespace(text="", lang=self.lang), set_option=self.options.__setitem__)

        def accept(rate, samples):
            self.lengths.append(len(samples))
            stream.result.text = self.texts(samples) if callable(self.texts) else self.texts[len(self.lengths)-1] if self.texts else f"part{len(self.lengths)}"
        stream.accept_waveform = accept
        return stream

    def decode_stream(self, stream):
        pass


def fake_sherpa(recognizer):
    return SimpleNamespace(OfflineRecognizer=SimpleNamespace(from_whisper=lambda **_: recognizer))


# ---- Transcription ----------------------------------------------------------------------
@pytest.fixture(autouse=True)
def few_words_are_fine(monkeypatch):
    """The invented recognizers here write one word for a whole window."""
    monkeypatch.setattr(audio_worker, "LETTERS", 0)


def test_transcription_cuts_only_in_pauses():
    samples, sounding = words_and_gaps(100, word=.55, gap=.25)
    recognizer = Recognizer()
    result = audio_worker.transcribe(fake_sherpa(recognizer), "abc", samples)
    assert result["text"] == "part1 part2 part3 part4"
    assert sum(recognizer.lengths) == len(samples) and max(recognizer.lengths) <= 27*RATE
    borders = np.cumsum(recognizer.lengths)[:-1]
    assert not sounding[borders].any()
    # Pauses shorter than the search window still win over the middle of a word
    _, tight = words_and_gaps(60)
    borders = [end for _, end in audio_worker.pauses(words_and_gaps(60)[0])][:-1]
    assert len(borders) == 2 and not tight[borders].any()
    assert audio_worker.pauses(samples[:27*RATE]) == [(0, 27*RATE)]


def test_whisper_may_write_as_many_words_as_were_said_and_does_not_hide_that_it_failed():
    samples, files = words_and_gaps(5)[0], ["tiny-decoder.onnx", "tiny-encoder.int8.onnx", "tokens.txt"]
    recognizer = Recognizer()
    assert audio_worker.transcribe(fake_sherpa(recognizer), files, samples)["text"] == "part1"
    # sherpa-onnx 2 allows 6 tokens a second by itself; both have to be words, a number raises there
    assert recognizer.options == {"max_tokens_per_second": "50", "max_context_tokens": "-1"}
    # nobody spoke: the language is there, the text is not
    assert audio_worker.transcribe(fake_sherpa(Recognizer([""])), files, samples)["text"] == ""
    with pytest.raises(RuntimeError):
        audio_worker.transcribe(fake_sherpa(Recognizer([""], lang="")), files, samples)
    english = ["tiny.en-decoder.onnx", "tiny.en-encoder.onnx", "tokens.txt"]  # names no language
    assert audio_worker.transcribe(fake_sherpa(Recognizer([""], lang="")), english, samples)["text"] == ""


def test_sentences_whisper_left_out_are_found_in_the_halves(monkeypatch):
    monkeypatch.setattr(audio_worker, "LETTERS", 12)
    samples, sounding = words_and_gaps(16, word=.55, gap=.25)
    a, b, c, d = ("Im Sommer wollen wir alle zusammen an die Ostsee fahren.", "Der Arzt hat heute nur bis zwölf Uhr Sprechstunde.",
                  "Kannst du bitte noch Milch und zwei Brote mitbringen?", "Wir haben gestern lange nach dem Hund gesucht.")

    def heard(*texts):
        recognizer = Recognizer(list(texts))
        return audio_worker.hear(recognizer, samples, True), recognizer.lengths
    # everything is there: nothing is read twice
    assert heard(f"{a} {b} {c} {d}") == (f"{a} {b} {c} {d}", [len(samples)])
    # only the last sentence came; the first half is still short of some words and is halved again
    text, lengths = heard(d, "Im Sommer.", f"{b} {c} {d}", a[:25], a[26:])
    assert text == f"{a} {b} {c} {d}"
    assert lengths[1] + lengths[2] == len(samples) and lengths[3] + lengths[4] == lengths[1]
    assert not sounding[lengths[1]] and not sounding[lengths[3]]
    # the halves say nothing more, but one of their halves does
    text, all_lengths = heard(d, "", d, a, b, "", "Hund.")
    assert text == f"{a} {b} {d}" and all_lengths[:5] == lengths and sum(all_lengths[5:]) == lengths[2]
    # slow speech has few words: nothing says more, so the whole stays, and so it does if a half only repeats itself
    assert heard("Ja. Gut so.", "Ja.", "Gut, so.", "", "Ja.", "Gut.", "so.") == ("Ja. Gut so.", all_lengths)
    assert heard("Ja. Gut so.", "Ja.", "[Spring] " * 30, *[""]*4)[0] == "Ja. Gut so."
    # nor does a name for a sound count as a word
    assert heard("Ja. Gut so.", "Ja. Gut so.", "(upbeat music) [Musik] *traurige Musik* ♪♪", *[""]*4)[0] == "Ja. Gut so."
    # what a small model writes again and again stands there once; people may repeat themselves
    for said, kept in (("Nein. " + "9. "*13, "Nein. 9."), ("Ja, "*7 + "ja!", "Ja, "*7 + "ja!"), ("[Musik] "*9, "[Musik]"),
                       ("Hol den Hund. "*4, "Hol den Hund. "*4), ("Gut. " + "Hol den Hund. "*5 + "Ja.", "Gut. Hol den Hund. Ja.")):
        assert audio_worker.once(said) == kept.strip()
    # and a slow computer does not read again
    with monkeypatch.context() as slow:
        clock = iter(range(0, 99, 4))  # 4 s for each reading: two more do not fit into 10 s
        slow.setattr(audio_worker.time, "monotonic", lambda: next(clock))
        assert heard(d) == (d, [len(samples)])
    # nothing is asked about a half without a voice
    samples[int(5.3*RATE):] = 0
    text, lengths = heard("Ja.", "Ja. Gut so.", *[""]*6)
    assert text == "Ja. Gut so." and sum(lengths[2:4]) == lengths[1] < 11*RATE
    # nor about one with somebody's breath or a melody, for which Whisper invents a sentence. A short word is read
    t = np.arange(len(samples)-int(5.3*RATE))/RATE
    breath = np.random.default_rng(1).normal(0, .02, len(t)) * np.sin(np.pi*t/2.5)**2
    melody = .3*np.sin(2*np.pi*220*2**((t//.3*5 % 12)//1/12)*t)*np.exp(-(t % .3)*6)
    for sound, text in ((breath, "Ja. Gut so."), (melody, "Ja. Gut so."), (breath + voice(len(t)/RATE)*(np.abs(t-9) < .15), "Ja. Gut so. Nein.")):
        samples[int(5.3*RATE):] = sound

        def writes(part, whole=len(samples)):
            loud = np.count_nonzero(np.abs(part) > .2)/RATE
            return "Ja." if len(part) == whole or .5 < loud < 2 else "Ja. Gut so." if loud > 2 else "Nein." if loud > .1 else "I invent this."
        assert audio_worker.hear(Recognizer(writes), samples, True) == text
    samples = words_and_gaps(16, word=.55, gap=.25)[0]
    # and noise is no voice
    noise = np.random.default_rng(1).normal(0, .01, len(samples)).astype(np.float32)
    assert audio_worker.voiced_seconds(samples + noise) == pytest.approx(11, abs=.5) == audio_worker.voiced_seconds(samples)
    assert audio_worker.letters("Ab 3!") == 3 and audio_worker.letters("\u4f60\u597d\u3002") == 6


def test_a_talk_after_a_jingle_counts_as_a_voice():
    from studio_server.dictation import has_voice
    def pcm(sound):
        return (sound*32767).astype("<i2").tobytes()

    def tones(pitch):
        phase = 2*np.pi*np.cumsum(pitch)/RATE
        return .2*sum(np.sin(n*phase)/n for n in range(1, 6))
    t = np.arange(8*RATE)/RATE
    jingle = tones(220*2**((t//.3*5 % 12)//1/12))*np.exp(-(t % .3)*3)
    talk = tones(140+35*np.sin(2*np.pi*1.3*t)+15*np.sin(2*np.pi*3.1*t))*(np.sin(2*np.pi*2*t) > -.6)
    assert not has_voice(pcm(jingle))
    for sound in (talk, np.append(jingle, talk[:3*RATE]), np.append(talk[:3*RATE], jingle)):
        assert has_voice(pcm(sound))



@pytest.mark.parametrize("name, note, languages", [("small_en", b"0", True), ("small.en", b"1", False), ("small", b"", False), ("tiny.en", b"", True)])
def test_a_whisper_model_says_itself_whether_it_knows_english_only(tmp_path, name, note, languages):
    encoder = tmp_path/f"{name}-encoder.int8.onnx"
    encoder.write_bytes(bytes(999) + (b"r\x14\n\x0fis_multilingual\x12\x01" + note + b"r\x0c\n\x07n_audio" if note else b""))
    assert audio_worker.multilingual(encoder) is not languages


def test_people_are_numbered_in_the_order_they_speak():
    turns = [SimpleNamespace(start=0, end=1, speaker=2), SimpleNamespace(start=1, end=2, speaker=0), SimpleNamespace(start=2, end=3, speaker=2)]
    whatever = SimpleNamespace(validate=lambda: True, process=lambda _: SimpleNamespace(sort_by_start_time=lambda: turns))
    sherpa = SimpleNamespace(**{name: lambda *_, **__: whatever for name in (
        "OfflineSpeakerSegmentationPyannoteModelConfig", "OfflineSpeakerDiarizationConfig", "OfflineSpeakerSegmentationModelConfig",
        "SpeakerEmbeddingExtractorConfig", "FastClusteringConfig", "OfflineSpeakerDiarization")})
    found = audio_worker.detect(sherpa, ["a", "b"], np.zeros(3*RATE, np.float32), 0)["turns"]
    assert [t["speaker"] for t in found] == [1, 2, 1]


def test_a_voice_stops_after_a_paragraph_and_after_each_entry_of_a_list(monkeypatch, tmp_path):
    read = []
    voice = SimpleNamespace(language="de", sample_rate=RATE, generate=lambda text, speed: read.append(text) or SimpleNamespace(samples=np.ones(RATE)))
    monkeypatch.setattr(audio_worker, "Voice", lambda *_: voice)
    (tmp_path/"voice.onnx").touch()

    def said(text, speed=1):
        """What the voice reads in one go, and the seconds of silence between that."""
        read.clear()
        with wave.open(io.BytesIO(audio_worker.synthesize(None, None, {"text": text, "speed": speed, "unpacked": str(tmp_path)}))) as wav:
            sound = np.frombuffer(wav.readframes(wav.getnframes()), "<i2")
        edges = np.flatnonzero(np.diff(np.concatenate([[0], sound != 0, [0]])))
        return list(read), [round(float(gap), 2) for gap in (edges[2::2]-edges[1:-1:2])/RATE]

    # Each paragraph on its own: before an empty line a question would lose its mark, and with it the tone
    text = "Kommst du mit?\n\nIch freue mich! Sehr.  \n \n\nEin Titel\n\n---\n\nBis\ndann."
    paragraphs = ["Kommst du mit?", "Ich freue mich! Sehr.", "Ein Titel", "Bis\ndann."], [.4, .4, .4]
    assert said(text) == said(text.replace("\n", "\r\n")) == said(f"\n{text}\n\n") == paragraphs
    # the text is written out as a person would read it, and a list is read entry by entry
    assert said("Einkauf:\n- 6 Decken\n- am 14. Juni", speed=2) == (["Einkauf:\n6 Decken.", "am vierzehnten Juni."], [.1])
    assert said("Er rief „Komm!“\nUnd ging.\n\n") == (["Er rief „Komm!“", "Und ging."], [.2])


def test_silence_and_invented_closing_lines_are_left_out(client, monkeypatch):
    samples = np.concatenate([words_and_gaps(20)[0], np.zeros(60*RATE, np.float32)])
    recognizer = Recognizer(["Hallo", "Vielen Dank fürs Zuschauen.", "Untertitel im Auftrag des ZDF"])
    parts = audio_worker.transcribe(fake_sherpa(recognizer), "abc", samples)["parts"]
    assert parts == [{"text": "Hallo", "start": 0, "end": parts[0]["end"]}] and len(recognizer.lengths) == 1

    approve(client, monkeypatch)

    async def execute(*_):
        return json.dumps({"text": "x", "parts": [{"text": text, "start": i/2, "end": (i+1)/2} for i, text in enumerate(texts)]}).encode()
    monkeypatch.setattr(audio_tools, "execute", execute)
    voice, still = wav_bytes(words_and_gaps(2)[0]), wav_bytes(np.random.default_rng(1).normal(0, .02, 2*RATE))
    for texts, sound, written in (
            (["Hallo", "Vielen Dank fürs Zuschauen.", "Welt"], voice, "Hallo Welt"), ([], voice, ""),
            (["Vielen Dank."], voice, "Vielen Dank."), (["Vielen Dank."], still, "")):
        assert client.post(audio_tools.PREFIX+"transcribe", content=sound).json() == {"text": written}


def wav_bytes(samples):
    buf = io.BytesIO()
    with wave.open(buf, "wb") as out:
        out.setparams((1, 2, RATE, 0, "NONE", ""))
        out.writeframes((samples*32767).astype("<i2").tobytes())
    return buf.getvalue()


# ---- Singing with a spoken voice --------------------------------------------------------------
def syllable(rate, consonant=.1, vowel=.35):
    noise = np.random.default_rng(4).normal(0, .12, round(rate*consonant))
    t = np.arange(round(rate*vowel))/rate
    return np.concatenate([noise, .5*sum(np.sin(2*np.pi*170*k*t)/k for k in range(1, 12))])


def tone(samples, rate, start, length=.2):
    part = samples[round(start*rate):round((start+length)*rate)]
    spectrum = np.abs(np.fft.rfft(part*np.hanning(len(part)), 2*rate))
    return (np.argmax(spectrum[100:3000])+100)/2


@pytest.mark.parametrize("seconds", [1, 2, 4])
def test_vowel_starts_on_the_beat(seconds):
    rate = 22050
    out = audio_worker.pitched(syllable(rate), rate, seconds*rate, 57, 0, -60, np.random.default_rng(1))
    step = rate//100
    onset = None
    for i in range(0, len(out)-4*step, step):
        frame = out[i:i+4*step]
        power = np.fft.irfft(np.abs(np.fft.rfft(frame, 2*len(frame)))**2)
        lag = round(rate/220)
        if power[0] > 0 and power[lag-3:lag+4].max() > .55*power[0]:
            onset = i/rate
            break
    assert onset is not None and onset < .15
    assert abs(tone(out, rate, seconds/2)-220) < 2 or abs(tone(out, rate, seconds/2)/220 % 1) < .02


def test_consonants_do_not_eat_a_short_note():
    rate = 22050
    x = syllable(rate)
    source = audio_worker.stretch(x, rate, rate//4)
    assert source(0) == 0 and source(rate//4) == len(x)-1
    # The consonant may shrink with the word, but not more
    assert source(rate//4*.1/.45*.9) <= rate*.11


def song(**changes):
    return audio_tools.Song(**dict(dict(model=VOICE, tempo=120, lyrics="Lie -", notes=[57, 69], vibrato=0,
                                        breath=-60, consent=True), **changes)).model_dump()


def sing(body, rate=22050):
    calls = []

    def generate(word, speed):
        calls.append(word)
        t = np.arange(rate//2)/rate
        return SimpleNamespace(sample_rate=rate, samples=.4*sum(np.sin(2*np.pi*180*k*t)/k for k in range(1, 8)))
    data = audio_worker.perform_score(SimpleNamespace(sample_rate=rate, generate=generate), body)
    with wave.open(io.BytesIO(data)) as clip:
        return calls, np.frombuffer(clip.readframes(clip.getnframes()), "<i2").astype(float)


def test_a_word_is_held_over_several_notes():
    calls, samples = sing(song(ticks=[96, 96]))
    assert calls == ["Lie"]
    for start, pitch in ((.3, 220), (.75, 440)):
        found = tone(samples, 22050, start)
        assert min(abs(found/pitch-k) for k in (1, 2, 3)) < .02, (start, found)
    middle = samples[round(.48*22050):round(.52*22050)]
    assert np.abs(middle).max() > 1000  # one sound, no gap at the border
    for lyrics, notes in (("- Lie", [57, 69]), ("Lie -", [57, 0, 69])):
        with pytest.raises(ValueError):
            sing(song(lyrics=lyrics, notes=notes))


@pytest.mark.parametrize("rate,tempo,ticks,size", [
    (16000, 64, [50], 7813), (22050, 66, [96, 96, 96, 96, 12], 82688), (22050, 136, [48]*17, 82688)])
def test_every_timed_score_fits_its_buffer(rate, tempo, ticks, size):
    # Two ways to round the end of the last note gave two lengths
    _, samples = sing(song(lyrics="la", notes=[60]*len(ticks), tempo=tempo, ticks=ticks), rate)
    assert abs(len(samples)-size) <= 1


def approve(client, monkeypatch):
    studio = client.app.state.studio
    monkeypatch.setattr(studio.models, "entry_verified", lambda e: True)
    monkeypatch.setattr(studio.models.state, "license_accepted", lambda e: True)
    return studio


def test_the_wrong_syllable_is_named(client, monkeypatch):
    approve(client, monkeypatch)

    async def execute(*_):
        return b"RIFF1234WAVE"+bytes(80)
    monkeypatch.setattr(audio_tools, "execute", execute)

    def post(model, lyrics, notes=(60, 62)):
        return client.post(audio_tools.PREFIX+"sing", json=dict(model=model, tempo=120, lyrics=lyrics, notes=list(notes),
                                                                consent=True))
    toki = "diffsinger-toki-1.5"
    for lyrics in ("Lie -", "Hallo Welt"):
        assert post(VOICE, lyrics).status_code == 200
    for lyrics in ("kyo ryu", "wo wo", "kya -"):
        assert post(toki, lyrics).status_code == 200
    for model, lyrics, bad in ((VOICE, "3 4", "3"), (VOICE, "ling 2", "2"), (VOICE, "- la", "-"),
                               (toki, "sa xyz", "xyz"), (toki, "- sa", "-")):
        answer = post(model, lyrics)
        assert answer.status_code == 422 and f"„{bad}“" in answer.json()["detail"]
    assert post(VOICE, "la -", (60, 0, 62)).status_code == 422
    assert singer.syllable("Kyo") == ["k", "yo"] and singer.syllable("shi") == ["sh", "i"]


# ---- Workers ----------------------------------------------------------------------------------
def worker(monkeypatch, tmp_path, code):
    """Real processes through the real host, with another script."""
    script = tmp_path/"audio_worker.py"
    script.write_text(code, encoding="utf-8")
    launch = asyncio.create_subprocess_exec
    started = []

    async def dispatch(*argv, **options):
        argv = [str(script) if str(a).endswith("audio_worker.py") else a for a in argv]
        proc = await launch(*argv, **options)
        started.append(proc)
        return proc
    monkeypatch.setattr(audio_tools.workers.asyncio, "create_subprocess_exec", dispatch)
    return started


def speak(client):
    return client.post(audio_tools.PREFIX+"tts", json={"voice": VOICE, "text": "geheimer Satz"})


def test_a_crash_and_a_timeout_leave_a_trace(client, monkeypatch, tmp_path):
    studio = approve(client, monkeypatch)
    worker(monkeypatch, tmp_path, "import sys\nsys.stderr.write(sys.stdin.read()+'\\nKeyError: geheimer Satz\\n')\nsys.exit(3)")
    crashed = speak(client)
    assert crashed.status_code == 422 and crashed.json()["detail"] == msg("audio.crashed")
    noted = json.dumps(studio.errors.items(), ensure_ascii=False)
    assert "tts" in noted and "code 3 (KeyError)" in noted and VOICE in noted and "geheimer" not in noted
    worker(monkeypatch, tmp_path, "import time\ntime.sleep(60)")
    monkeypatch.setattr(audio_tools.asyncio, "timeout", lambda _: _timeout(.3))
    slow = speak(client)
    assert slow.status_code == 422 and slow.json()["detail"] == msg("audio.time") != crashed.json()["detail"]
    assert "was stopped" in json.dumps(studio.errors.items())


_timeout = asyncio.timeout


def test_the_unpacked_voice_goes_with_the_job(client, monkeypatch, tmp_path):
    studio = approve(client, monkeypatch)
    log = tmp_path/"where"
    started = worker(monkeypatch, tmp_path, f"""
import os,pathlib,time
pathlib.Path('voice').mkdir(); pathlib.Path('voice/model.onnx').write_bytes(bytes(1000))
pathlib.Path({str(log)!r}).write_text(os.getcwd())
time.sleep(60)
""")
    monkeypatch.setattr(audio_tools.asyncio, "timeout", lambda _: _timeout(1.5))
    assert speak(client).status_code == 422
    folder = Path(log.read_text())
    assert folder.parent.samefile(studio.settings.work_dir) and folder.name.startswith("eingabe-")
    assert not folder.exists() and started[0].returncode is not None


def test_a_voice_is_unpacked_once(client, monkeypatch, tmp_path):
    studio = approve(client, monkeypatch)
    log = tmp_path/"calls"
    worker(monkeypatch, tmp_path, f"""
import json,pathlib,sys
data = json.load(sys.stdin)
ready = data.get('unpacked')
if not ready:
    pathlib.Path('voice/deep').mkdir(parents=True)
    pathlib.Path('voice/deep/model.onnx').write_bytes(b'voice')
model = pathlib.Path(ready or 'voice')/'deep/model.onnx'
with open({str(log)!r}, 'a') as out: out.write(('ready ' if ready else 'unpacked ')+model.read_text()+chr(10))
sys.stdout.buffer.write(b'RIFF1234WAVE')
""")
    files = [studio.models.dirs.target(e, e.files[0]) for e in (studio.models.cat.get(VOICE),)]
    files[0].parent.mkdir(parents=True, exist_ok=True)
    files[0].write_bytes(b"archive")

    def calls():
        assert speak(client).status_code == 200
        return log.read_text().splitlines()
    kept = lambda: list(studio.settings.work_dir.glob("eingabe-*"))  # noqa: E731
    assert calls() == ["unpacked voice"] and calls()[1:] == ["ready voice"] and len(kept()) == 1
    # A file that was changed on the disk is not used: neither content nor an additional file
    model, = kept()[0].rglob("model.onnx")
    model.write_bytes(b"other")
    assert calls()[2:] == ["unpacked voice"] and not model.exists()
    (kept()[0]/"voice/new.onnx").write_bytes(b"x")
    assert calls()[3:] == ["unpacked voice"]
    # Installed again, or gone
    files[0].write_bytes(b"new archive")
    assert calls()[4:] == ["unpacked voice"] and len(kept()) == 1
    files[0].unlink()
    studio.voices.sweep()
    assert not kept()


def test_only_the_last_voices_stay(tmp_path):
    voices = audio_tools.Voices(tmp_path)
    for name in "abc":
        (tmp_path/name).write_text(name)
        job = tmp_path/f"job-{name}"
        (job/"voice").mkdir(parents=True)
        (job/"voice/tokens.txt").write_text(name)
        voices.keep(tmp_path/name, job)
    assert voices.find(tmp_path/"a") is None
    assert [(voices.find(tmp_path/name)/"tokens.txt").read_text() for name in "bc"] == ["b", "c"]
    voices.clear()
    assert not list(tmp_path.glob("eingabe-*"))


def test_the_worker_reads_a_voice_that_is_already_unpacked(tmp_path, monkeypatch):
    import tarfile
    (tmp_path/"in").mkdir()
    for name in ("model.onnx", "tokens.txt"):
        (tmp_path/"in"/name).write_text(name)
    archive = tmp_path/"voice.tar.bz2"
    with tarfile.open(archive, "w:bz2") as tar:
        tar.add(tmp_path/"in", "vits-piper")
    paths = []
    fake = SimpleNamespace(
        OfflineTtsVitsModelConfig=lambda **o: paths.append(Path(o["model"])),
        OfflineTtsModelConfig=lambda **_: None,
        OfflineTtsConfig=lambda **_: SimpleNamespace(validate=lambda: True),
        GenerationConfig=SimpleNamespace,
        OfflineTts=lambda _: SimpleNamespace(sample_rate=RATE, lang="de", generate=lambda _, config: SimpleNamespace(
            sample_rate=RATE, samples=np.zeros(len(config.phoneme_codepoints[0])))))
    monkeypatch.setattr("studio_server.phonemes.phonemize", lambda text, language, root: [text])
    job = tmp_path/"job"
    job.mkdir()
    text = {"text": "a", "speed": 1}
    first = audio_worker.synthesize(fake, archive, text, job)
    assert paths == [job/"voice/vits-piper/model.onnx"] and [p.name for p in job.iterdir()] == ["voice"]
    monkeypatch.setattr(audio_worker, "unpack", None)
    assert audio_worker.synthesize(fake, archive, text | {"unpacked": str(job/"voice")}, tmp_path/"job") == first
    assert paths[1] == paths[0]


def test_voices_left_by_older_builds_are_removed(client):
    manager = client.app.state.studio.models
    entry = manager.cat.get(VOICE)
    root = manager.dirs.target(entry, entry.files[0]).parent
    left, own = root/"tmpab12_xyz", root/"tmp-notes"
    for folder in (left/"voice", own):
        folder.mkdir(parents=True)
        (folder/"tokens.txt").write_text("a")
    (root/"tmpzzzzzzzz").symlink_to(own)
    audio_tools.clean_old_voices(manager)
    assert not left.exists() and (own/"tokens.txt").exists() and (root/"tmpzzzzzzzz").is_symlink()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows uses the job object")
def test_a_worker_ends_with_its_server(tmp_path):
    script = tmp_path/"sleep.py"
    script.write_text("import time\nprint('ready',flush=True)\ntime.sleep(60)")
    host = Path(audio_tools.__file__).with_name("worker_host.py")
    parent = subprocess.Popen([sys.executable, "-c", "import subprocess,sys,time\n"
                               f"p=subprocess.Popen([sys.executable,'-IB',{str(host)!r},{str(script)!r}],stdout=subprocess.PIPE)\n"
                               "print(p.pid,p.stdout.readline().decode(),flush=True);time.sleep(60)"], stdout=subprocess.PIPE)
    child, ready = parent.stdout.readline().split()
    child = int(child)
    assert ready == b"ready"
    try:
        os.kill(child, 0)
        parent.send_signal(signal.SIGKILL)
        parent.wait()
        until = time.monotonic()+5
        while time.monotonic() < until:
            try:
                os.kill(child, 0)
            except ProcessLookupError:
                return
            time.sleep(.1)
        pytest.fail("the worker still runs")
    finally:
        for pid in (parent.pid, child):
            try:
                os.kill(pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
        parent.stdout.close()


def test_vocals_do_not_hold_the_workbench_while_another_job_runs(client, monkeypatch):
    studio = approve(client, monkeypatch)
    running, go = threading.Event(), threading.Event()

    async def execute(request, action, files, data, count):
        running.set()
        assert studio.media_job["name"] == VOICE and studio._update_busy()
        while not go.is_set():
            await asyncio.sleep(.01)
        return b"RIFF1234WAVE"
    monkeypatch.setattr(audio_tools, "execute", execute)
    answers = []
    first = threading.Thread(target=lambda: answers.append(speak(client).status_code))
    first.start()
    try:
        assert running.wait(5)
        refused = client.post(audio_tools.PREFIX+"sing", json=dict(model=VOICE, tempo=120, lyrics="la", notes=[60], consent=True))
        assert refused.status_code == 409 and refused.json()["detail"] == msg("creative.busy")
        assert studio.workbench.holder is None
        assert client.get("/api/status").json()["media_job"]["name"] == VOICE
    finally:
        go.set()
        first.join(10)
    assert answers == [200] and studio.media_job is None and not studio._update_busy()


def test_all_routes_check_memory_and_updates_and_promise_nothing(client, monkeypatch):
    studio = approve(client, monkeypatch)

    async def execute(*_):
        pytest.fail("must not start")
    monkeypatch.setattr(audio_tools, "execute", execute)
    sound = wav_bytes(words_and_gaps(2)[0])
    routes = {"tts": dict(json={"voice": VOICE, "text": "Hallo"}), "transcribe": dict(content=sound),
              "speakers": dict(content=sound), "music": dict(content=bytes(44100*4)),
              "sing": dict(json=dict(model=VOICE, tempo=120, lyrics="la", notes=[60], consent=True))}
    for memory in ({"available": 10**8, "pressure": "normal"}, {"available": 10**11, "pressure": "kritisch"}):
        monkeypatch.setattr(studio.betrieb, "memory_reader", lambda memory=memory: memory)
        for route, body in routes.items():
            answer = client.post(audio_tools.PREFIX+route, **body)
            assert answer.status_code == 409, (route, answer.text)
            assert "speicher" in answer.json()["detail"].lower() and not answer.json()["detail"].startswith("Wartet")
    monkeypatch.setattr(studio.betrieb, "memory_reader", None)
    monkeypatch.setattr(studio, "update_locked", lambda: True)
    for route, body in routes.items():
        assert client.post(audio_tools.PREFIX+route, **body).status_code == 409
    assert studio.workbench.holder is None


def voice_archive(path, *members):
    import tarfile
    with tarfile.open(path, "w:bz2", format=tarfile.PAX_FORMAT) as tar:
        for name, data, change in members:
            info = tarfile.TarInfo(name)
            info.size = len(data)
            for key, value in change.items():
                setattr(info, key, value)
            tar.addfile(info, io.BytesIO(data))
    return path


@pytest.mark.parametrize("bad", ["large", "headers", "negative", "link"])
def test_a_voice_archive_cannot_unpack_more_than_the_limit(tmp_path, monkeypatch, bad):
    import bz2
    import tarfile
    monkeypatch.setattr(audio_worker, "VOICE_BYTES", 4 * 1024**2)
    good = ("voice/model.onnx", b"model", {})
    audio_worker.unpack(voice_archive(tmp_path/"good", good), tmp_path/"fine")
    assert (tmp_path/"fine/voice/model.onnx").read_bytes() == b"model"
    archive = tmp_path/"bad"
    if bad == "large":
        voice_archive(archive, good, ("voice/big", bytes(5 * 1024**2), {}))
    elif bad == "headers":  # sizes that no member shows
        voice_archive(archive, good, ("voice/a", b"a", {"pax_headers": {"comment": "x" * 24 * 1024**2}}))
    elif bad == "link":
        voice_archive(archive, good, ("voice/a", b"", {"type": tarfile.SYMTYPE, "linkname": "/etc"}))
    else:  # a folder with a size below zero makes room for more
        folder = tarfile.TarInfo("voice/dir")
        folder.type, folder.size = tarfile.DIRTYPE, -8 * 1024**2
        archive.write_bytes(bz2.compress(folder.tobuf(tarfile.GNU_FORMAT) + bytes(10240)))
    with pytest.raises((ValueError, tarfile.TarError)):
        audio_worker.unpack(archive, tmp_path/"out")
    assert not list((tmp_path/"out").rglob("*"))
