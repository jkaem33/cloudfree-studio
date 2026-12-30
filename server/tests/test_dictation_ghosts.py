"""Sentences Whisper writes although nobody spoke, and the same sentences when somebody did. No model."""
import base64
import json
import math
import sys
from types import SimpleNamespace

import numpy as np
import pytest

from studio_server import dictation_worker
from studio_server.dictation import (
    SAMPLE_RATE,
    SubprocessWhisper,
    clean_transcript,
    voiced,
    windows_text,
    without_ghosts,
)

SURE = {"no_speech_prob": 0.02, "avg_logprob": -0.3, "compression_ratio": 0.7}


def pcm(samples) -> bytes:
    return np.clip(samples, -32768, 32767).astype("<i2").tobytes()


def noise(seconds, level=400.0):
    return np.random.default_rng(3).normal(0, level, round(seconds * SAMPLE_RATE))


def spoken(seconds=0.6, pitch=120.0):
    """A vowel with a falling pitch, like the "a" of "Dank"."""
    t = np.arange(round(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    phase = np.cumsum(pitch * (1 - 0.2 * t / seconds)) / SAMPLE_RATE
    vowel = sum(np.sin(2 * np.pi * k * phase) / (1 + ((k * pitch - 700) / 300) ** 2) for k in range(1, 25))
    return 4000 * vowel * np.hanning(len(t))


def clicks(seconds):
    """The mouse: a bang of a few milliseconds with its echo in the case."""
    rng = np.random.default_rng(5)
    x, t = noise(seconds, 20), np.arange(1600)
    for start in (800, len(x) // 2, len(x) - 4000):
        for tone in rng.uniform(200, 4000, 6):
            x[start:start + 1600] += 2500 * np.sin(2 * np.pi * tone * t / SAMPLE_RATE) * np.exp(-t / 60)
    return x


def hum(seconds):
    t = np.arange(round(seconds * SAMPLE_RATE)) / SAMPLE_RATE
    return noise(seconds, 60) + sum(1500 / k * np.sin(2 * np.pi * 50 * k * t + k) for k in range(1, 12))


NOISES = {"hiss": noise(3), "clicks": clicks(3), "hum": hum(3)}


def segment(text, start=0.0, end=2.0, **measures):
    return {"text": text, "start": start, "end": end, **measures}


@pytest.mark.parametrize("name", NOISES)
@pytest.mark.parametrize("measures", [SURE, {}], ids=["mlx-whisper", "sherpa-onnx"])
def test_thanks_out_of_noise_are_no_dictation(name, measures):
    for text in (" Vielen Dank.", " Thank you.", " Vielen Dank. Vielen Dank!", " Untertitel im Auftrag des ZDF, 2021"):
        assert without_ghosts([segment(text, **measures)], pcm(NOISES[name])) == [], text


@pytest.mark.parametrize("pitch", [85, 120, 220])
@pytest.mark.parametrize("measures", [SURE, {}], ids=["mlx-whisper", "sherpa-onnx"])
def test_who_says_thanks_gets_it(pitch, measures):
    sound = noise(4, 200)
    sound[2 * SAMPLE_RATE:2 * SAMPLE_RATE + len(spoken())] += spoken(pitch=pitch)
    # Whisper's times are rough: here it puts the word before it was said
    for text in (" Vielen Dank.", " Danke!", " Thank you."):
        assert without_ghosts([segment(text, 0, 1.5, **measures)], pcm(sound)) == [text]


@pytest.mark.parametrize("measures", [
    {"no_speech_prob": 0.45, "avg_logprob": -0.5, "compression_ratio": 0.7},
    {"no_speech_prob": 0.0, "avg_logprob": -0.95, "compression_ratio": 0.7},
    {"no_speech_prob": 0.0, "avg_logprob": -0.2, "compression_ratio": 5.0},
])
def test_thanks_whisper_itself_doubts_go_and_other_words_stay(measures):
    sound = pcm(np.concatenate([noise(1, 100), spoken(), noise(1, 100)]))
    assert without_ghosts([segment(" Vielen Dank.", **measures)], sound) == []
    assert without_ghosts([segment(" Schreib Anna.", **measures)], sound) == [" Schreib Anna."]
    # The measures count for the whole window: next to other words the sound decides
    assert len(without_ghosts([segment(" Schreib Anna.", 0, 0.5, **measures), segment(" Vielen Dank.", 0.5, 2, **measures)], sound)) == 2


@pytest.mark.parametrize("measures", [
    {"no_speech_prob": 0.45, "avg_logprob": -0.5, "compression_ratio": 0.7},
    {"no_speech_prob": 0.0, "avg_logprob": -0.95, "compression_ratio": 0.7},
])
def test_a_sentence_out_of_loud_noise_goes_when_whisper_doubts_it_too(measures):
    made_up, loud = " This is a great idea of the", noise(4, 6000)
    for sound in (loud, NOISES["clicks"], NOISES["hum"]):
        assert without_ghosts([segment(made_up, **measures)], pcm(sound)) == []
        # a whisper sounds like noise too: without a doubt it stays, on a PC there are no measures
        for sure in (SURE, {}):
            assert without_ghosts([segment(made_up, **sure)], pcm(sound)) == [made_up]
    # one voice anywhere in the recording is enough, Whisper's times are rough
    loud[3 * SAMPLE_RATE:3 * SAMPLE_RATE + len(spoken())] += 6 * spoken()
    assert without_ghosts([segment(made_up, 0, 1, **measures)], pcm(loud)) == [made_up]
    quiet = np.concatenate([noise(1, 4), spoken() / 10, noise(1, 4)])
    assert without_ghosts([segment(" Schreib Anna.", **measures)], pcm(quiet)) == [" Schreib Anna."]


def test_segments_whisper_calls_silence_are_left_out():
    sound = pcm(spoken())
    silent = {"no_speech_prob": 0.7, "avg_logprob": -1.2, "compression_ratio": 1.0}
    assert without_ghosts([segment(" Das ist es.", **silent), segment(" Hallo.", **SURE)], sound) == [" Hallo."]
    for kept in ({**silent, "avg_logprob": -0.4}, {**silent, "no_speech_prob": 0.5}, {**silent, "no_speech_prob": math.nan}, {}):
        assert without_ghosts([segment(" Das ist es.", **kept)], sound) == [" Das ist es."]


def test_thanks_in_the_pause_after_a_dictation_go():
    sound = pcm(np.concatenate([noise(0.5, 100), spoken(1.5), noise(3, 100)]))
    parts = [segment(" Schreib Anna.", 0.4, 2.1, **SURE), segment(" Vielen Dank.", 2.1, 4, **SURE)]
    assert without_ghosts(parts, sound) == [" Schreib Anna."]
    assert windows_text([{**p, "text": p["text"].strip()} for p in parts], sound) == "Schreib Anna."


def test_two_minutes_are_checked_quickly_and_a_blink_does_no_harm():
    assert len(voiced(pcm(noise(120)))) > 11_900
    assert voiced(b"") == voiced(b"\0" * 300) == b""


@pytest.mark.parametrize("text", [
    "Vielen Dank fürs Zuschauen und bis morgen", "Danke fürs Zuschauen, Anna!", "Thanks for watching the kids",
    "Thank you for watching my dog.", "SWR 2020 war ein Umbruch", "Vielen Dank.", "Danke", "Thank you.", "?",
])
def test_sentences_that_only_begin_like_a_ghost_stay(text):
    assert clean_transcript(text) == text


@pytest.mark.parametrize("text", [
    "Vielen Dank fürs Zuschauen!", "vielen dank für's  zuschauen", "Danke für’s Zuschauen …", "Thanks for watching!",
    "♪ Thank you for watching. ♪", "Untertitel der Amara.org-Community", "Untertitel im Auftrag des ZDF für funk, 2017",
    "Copyright WDR 2021", "SWR 2020", " … ",
])
def test_the_end_of_a_programme_is_no_dictation(text):
    assert clean_transcript(text) == ""


def test_the_mac_worker_hands_on_the_segments_with_their_measures(monkeypatch, tmp_path):
    found = {"text": " Hallo. Vielen Dank.", "language": "de", "segments": [
        {"id": 0, "seek": 0, "tokens": [1], "temperature": 0.0, **segment(" Hallo.", 0, 1, **SURE)},
        {"id": 1, "seek": 0, "tokens": [2], "temperature": 0.0, **segment(" Vielen Dank.", 1, np.float64(3), **{**SURE, "no_speech_prob": math.nan})},
    ]}
    monkeypatch.setitem(sys.modules, "mlx_whisper", SimpleNamespace(transcribe=lambda audio, **_: found))
    sound = pcm(np.concatenate([spoken(1), noise(2, 60)]))
    answer = json.loads(json.dumps(dictation_worker._transcribe(tmp_path, {"pcm": base64.b64encode(sound).decode()})))
    assert answer["text"] == found["text"] and [s["avg_logprob"] for s in answer["segments"]] == [-0.3, -0.3]

    whisper = SubprocessWhisper(tmp_path, ["unused"])
    monkeypatch.setattr(whisper, "load", lambda: None)
    monkeypatch.setattr(whisper, "_request", lambda *_: answer)
    assert whisper.transcribe(sound, "de")["text"] == " Hallo."
