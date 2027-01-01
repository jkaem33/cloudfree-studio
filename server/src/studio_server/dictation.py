"""Dictation with local Whisper: on the Mac large-v3-turbo with MLX (4 bit, ~1.6 GB), on Windows
and Linux Whisper Small or Turbo with sherpa-onnx on the processor (`ONNX_MODELS`).

Flow: the browser records (localhost is a secure context), decodes the recording
itself, converts it to 16 kHz mono and sends a WAV (16 bit PCM) to `POST /api/diktat`.
Studio checks the WAV, detects silence, and has the text written in a process of its own
(`dictation_worker`). The recording is never stored: it only lives in memory and goes through
the pipe to the process.

Memory rule: like the helper model, "small may run in parallel" (no workbench, own
process, fresh memory measurement before loading). On the Mac a dictation takes fractions of a
second to a few seconds (lab: 0.5 s for 26 s of speech); on a PC the processor decides (not measured). After `DIKTAT_IDLE_SECONDS` the process
ends. Error texts come from the catalog (`dictation.*`).
"""

from __future__ import annotations

import array
import base64
import io
import math
import re
import sys
import wave
from pathlib import Path
from typing import Any

from . import enterprise, i18n, platform_support
from .helper import HelperError, SubprocessHelper, _with_detail
from .i18n import msg

i18n.register({
    "dictation.too_long": {
        "en": "The recording is too long (at most {minutes} minutes).",
        "de": "Die Aufnahme ist zu lang (höchstens {minutes} Minuten).",
    },
    "dictation.empty": {"en": "The recording is empty.", "de": "Die Aufnahme ist leer."},
    "dictation.wrong_format": {
        "en": "Cloudfree Studio expects a WAV with 16 kHz, mono, 16 bit. Reload the page and try again.",
        "de": "Cloudfree Studio erwartet ein WAV mit 16 kHz, mono, 16 bit. Lade die Seite neu und versuch es noch einmal.",
    },
    "dictation.unreadable": {"en": "The recording is not a readable WAV.", "de": "Die Aufnahme ist kein lesbares WAV."},
    "dictation.too_short": {
        "en": "The recording is too short. Hold the button a little longer.",
        "de": "Die Aufnahme ist zu kurz. Halte den Knopf etwas länger gedrückt.",
    },
    "dictation.not_running": {"en": "The dictation model is not running.", "de": "Das Diktat-Modell läuft nicht."},
    "dictation.ended": {"en": "The dictation model has quit.", "de": "Das Diktat-Modell hat sich beendet."},
    "dictation.timeout": {
        "en": "The dictation model did not answer in time.",
        "de": "Das Diktat-Modell hat nicht rechtzeitig geantwortet.",
    },
    "dictation.missing": {"en": "Dictation model missing: {name}", "de": "Diktat-Modell fehlt: {name}"},
    "dictation.load_failed": {"en": "The dictation model could not be loaded.", "de": "Diktat-Modell ließ sich nicht laden."},
    "dictation.load_failed_detail": {
        "en": "The dictation model could not be loaded: {detail}",
        "de": "Diktat-Modell ließ sich nicht laden: {detail}",
    },
    "dictation.no_answers": {
        "en": "The dictation model does not write answers.",
        "de": "Das Diktat-Modell schreibt keine Antworten.",
    },
    "dictation.no_text": {"en": "The dictation model returned no text.", "de": "Das Diktat-Modell hat keinen Text geliefert."},
    "dictation.no_text_detail": {
        "en": "The dictation model returned no text: {detail}",
        "de": "Das Diktat-Modell hat keinen Text geliefert: {detail}",
    },
})

DIKTAT_MODEL_FOLDER = "whisper-large-v3-turbo-q4"
DIKTAT_NAME = "Whisper large-v3-turbo"
# lab: footprint 1.6 GB; plus reserve
DIKTAT_MEMORY_BYTES = int(2.5 * 1024**3)
# Windows and Linux: folder of the catalog model -> name. The first installed one is used until the
# person chooses: Small comes first, because it keeps up on an ordinary processor.
ONNX_MODELS = {"whisper-small-onnx": "Whisper Small", "whisper-turbo-onnx": "Whisper Turbo"}
DIKTAT_IDLE_SECONDS = 120.0
SAMPLE_RATE = 16_000
MAX_SECONDS = 120
MIN_SECONDS = 0.3
# WAV header + 2 min × 16 kHz × 16 bit, some room
MAX_UPLOAD_BYTES = 44 + MAX_SECONDS * SAMPLE_RATE * 2 + 4096
TRANSCRIBE_TIMEOUT = 120.0
# Two minutes of speech with the large model on a slow processor
ONNX_TRANSCRIBE_TIMEOUT = 300.0
# below this peak level (≈ −40 dBFS) it is silence: send nothing, let nothing be invented
SILENCE_PEAK = 330
SPRACHEN = ("de", "en")

# In silence Whisper likes to "hear" the end of a programme from its training data. If only such a
# sentence comes out, it is not a dictation. Written as `_words` gives them.
_CREDITS = (  # a name or a year may follow
    "untertitel im auftrag des zdf",
    "untertitel der amara org community",
    "untertitelung des zdf",
    "untertitel von stephanie geiges",
    "copyright wdr",
)
_ENDINGS = {
    "vielen dank fürs zuschauen",
    "danke fürs zuschauen",
    "thanks for watching",
    "thank you for watching",
    "swr 2020",
}
# People dictate these too: they go only when nobody was speaking (`without_ghosts`)
_COMMON = {
    "vielen dank", "danke", "danke schön", "dankeschön", "vielen dank für ihre aufmerksamkeit",
    "vielen dank für die aufmerksamkeit", "bis zum nächsten mal", "tschüss",
    "thank you", "thank you very much", "thank you so much", "thanks", "bye", "bye bye", "you",
}


class DiktatError(Exception):
    def __init__(self, status: int, detail: str) -> None:
        super().__init__(detail)
        self.status = status
        self.detail = detail


def read_wav(data: bytes, *, max_seconds: int = MAX_SECONDS) -> tuple[bytes, float]:
    """WAV (16 bit, 16 kHz, mono) -> (PCM bytes, seconds). DiktatError 413/415/422 otherwise."""
    if len(data) > 44 + max_seconds * SAMPLE_RATE * 2 + 4096:
        raise DiktatError(413, msg("dictation.too_long", minutes=max_seconds // 60))
    if not data:
        raise DiktatError(422, msg("dictation.empty"))
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            if channels != 1 or width != 2 or rate != SAMPLE_RATE:
                raise DiktatError(415, msg("dictation.wrong_format"))
            pcm = w.readframes(frames)
    except DiktatError:
        raise
    except (wave.Error, EOFError, OSError, ValueError) as exc:
        raise DiktatError(415, msg("dictation.unreadable")) from exc
    seconds = len(pcm) / (SAMPLE_RATE * 2)
    if seconds > max_seconds + 1:
        raise DiktatError(413, msg("dictation.too_long", minutes=max_seconds // 60))
    if seconds < MIN_SECONDS:
        raise DiktatError(422, msg("dictation.too_short"))
    return pcm, round(seconds, 2)


def peak(pcm: bytes) -> int:
    samples = array.array("h")
    samples.frombytes(pcm[: len(pcm) - (len(pcm) % 2)])
    if sys.byteorder != "little":
        samples.byteswap()
    if not samples:
        return 0
    return max(max(samples), -min(samples))


def is_silent(pcm: bytes) -> bool:
    return peak(pcm) < SILENCE_PEAK


def voiced(pcm: bytes) -> bytes:
    """One byte for every 10 ms of the recording: 1 where a voice sounds, 0 for noise and silence."""
    return _tones(pcm)[0]


def _tones(pcm: bytes) -> tuple[bytes, Any]:
    """What `voiced` says, and for each of these moments the length of one cycle in samples.

    A voice repeats itself with every cycle of the vocal cords (60 to 400 Hz) and stands out from the
    quiet moments of the recording. Hiss, breath and rumble do not repeat, a hum is always the same, and
    a click is over before it fills a twentieth of a second."""
    import numpy as np

    size, step = SAMPLE_RATE // 20, SAMPLE_RATE // 100
    # The differences raise the high tones as much as a voice loses there
    samples = np.diff(np.frombuffer(pcm, dtype="<i2", count=len(pcm) // 2).astype(np.float32))
    if len(samples) < size:
        return b"", samples
    frames = np.lib.stride_tricks.sliding_window_view(samples, size)[::step]
    window = np.hanning(size)
    lags = slice(SAMPLE_RATE // 400, SAMPLE_RATE // 60)
    decay = np.correlate(window, window, "full")[size - 1:]
    tones = np.fft.rfftfreq(2 * size, 1 / SAMPLE_RATE)
    tones = (tones >= 200) & (tones <= 2500)
    power, repeats, cycles = [], [], []
    for part in np.array_split(frames, len(frames) // 1000 + 1):  # two minutes at once would take 300 MB
        same = np.fft.irfft(np.abs(np.fft.rfft(part * window, 2 * size)) ** 2 * tones)
        halves = np.square(part).reshape(len(part), 2, size // 2).sum(axis=2)
        power.append(same[:, 0])
        again = same[:, lags] / decay[lags]
        repeats.append((again.max(axis=1) * decay[0] > 0.5 * same[:, 0])
                       & (halves.min(axis=1) > 0.1 * halves.sum(axis=1)))
        cycles.append(again.argmax(axis=1) + lags.start)
    level = np.concatenate(power)
    return (np.concatenate(repeats) & (level > 3 * np.percentile(level, 10))).astype(np.uint8).tobytes(), np.concatenate(cycles)


# A short "Danke" holds this much in one piece
_VOICE = b"\1" * 3


def has_voice(pcm: bytes) -> bool:
    """Does somebody speak here? An instrument holds its notes, a voice glides: measured over 40 ms, the pitch of a calm
    melody stays the same in more than 70 % of the moments, that of 15 real talks in at most 48 %. Drums alone, vibrato,
    very fast notes and many dense chords pass as a voice."""
    import numpy as np

    if is_silent(pcm):
        return False
    sounds, cycles = _tones(pcm)
    if _VOICE not in sounds:
        return False
    here = np.frombuffer(sounds, np.uint8).astype(bool)
    both = here[4:] & here[:-4]
    held = both & (cycles[4:] == cycles[:-4])
    if both.sum() < 12 or held.sum() < .6*both.sum():
        return True
    # Music before or after the words: two seconds in which the pitch glides are enough
    return bool((np.convolve(.4*both-held, np.ones(200), "valid") > 5).any())


def _words(text: str) -> str:
    """Small letters without marks: "Für's Zuschauen!" -> "fürs zuschauen"."""
    return " ".join(re.findall(r"\w+", re.sub(r"['’‘`´]", "", text.lower())))


def _is_ending(words: str) -> bool:
    return words in _ENDINGS or any(words.startswith(c) and len(words) < len(c) + 25 for c in _CREDITS)


def _may_be_ghost(text: str) -> bool:
    """Only sentences Whisper likes to invent, also one of them again and again."""
    sentences = [_words(s) for s in re.split(r"[.!?…]\s", text)]
    return all(not s or s in _COMMON or _is_ending(s) for s in sentences)


def _measures(part: dict[str, Any]) -> tuple[float, ...]:
    """no_speech_prob, avg_logprob and compression_ratio. sherpa-onnx gives none: then nothing is in doubt."""
    found = (part.get("no_speech_prob"), part.get("avg_logprob"), part.get("compression_ratio"))
    return tuple(usual if value is None or math.isnan(value) else value
                 for value, usual in zip(found, (0.0, 0.0, 1.0)))


def without_ghosts(parts: list[dict[str, Any]], pcm: bytes) -> list[str]:
    """The texts of Whisper's segments or windows, without what it wrote although nobody spoke.

    `parts`: `text`, `start` and `end` in seconds, from mlx-whisper with its measures. What Whisper itself
    takes for silence goes. A sentence it likes to invent goes when the measures are in doubt or no voice
    sounds in its place, so somebody who really says "Vielen Dank." gets it. Any other text goes only when
    both are true, for the whole recording: loud noise. A whisper has no voice either, so without a doubt
    of Whisper the text stays."""
    # One measurement counts for up to 30 s: next to other words it says nothing about this sentence
    spoken = {_measures(part) for part in parts if not _may_be_ghost(part["text"])}
    sound = None
    texts = []
    for i, part in enumerate(parts):
        measures = no_speech, logprob, ratio = _measures(part)
        if no_speech > 0.6 and logprob < -1.0:
            continue
        doubt = no_speech > 0.3 or logprob < -0.8 or ratio > 2.4
        ghost = bool(part["text"].strip()) and _may_be_ghost(part["text"])
        if doubt or ghost:
            sound = voiced(pcm) if sound is None else sound
        if doubt and _VOICE not in sound:
            continue
        if ghost:
            if doubt and measures not in spoken:
                continue
            # Whisper's times are rough: up to the sentences before and after it, everything belongs to this one
            start = min(part["start"], parts[i - 1]["end"]) if i else 0
            end = max(part["end"], parts[i + 1]["start"]) if i + 1 < len(parts) else len(sound)
            if _VOICE not in sound[int(start * 100):int(end * 100)]:
                continue
        texts.append(part["text"])
    return texts


def clean_transcript(text: str) -> str:
    """Smooth whitespace; discard a text that is nothing but the end of a programme."""
    t = re.sub(r"\s+", " ", text or "").strip()
    return "" if not t.strip(" .!…") or _is_ending(_words(t)) else t


def windows_text(parts: list[dict[str, Any]], pcm: bytes) -> str:
    """sherpa-onnx reads window by window: an invented closing line can stand in any of them."""
    return " ".join(filter(None, map(clean_transcript, without_ghosts(parts, pcm))))


def onnx_files(folder: Path) -> tuple[Path, Path, Path] | None:
    """(encoder, decoder, tokens) of a Whisper model for sherpa-onnx; None if the folder holds none."""
    found = [next(iter(sorted(Path(folder).glob(pattern))), None)
             for pattern in ("*-encoder.int8.onnx", "*-decoder.int8.onnx", "*-tokens.txt")]
    return tuple(found) if all(found) else None  # type: ignore[return-value]


def whisper_folder(models_dir: Path) -> Path | None:
    """The installed dictation model this computer can run, or None."""
    runtime = platform_support.small_model_runtime()
    if runtime == "mlx":
        folder = Path(models_dir) / DIKTAT_MODEL_FOLDER
        return folder if folder.is_dir() and enterprise.usable(folder) else None
    if runtime == "cpu":
        for name in ONNX_MODELS:
            folder = Path(models_dir) / name
            if onnx_files(folder) and enterprise.usable(folder):
                return folder
    return None


class SubprocessWhisper(SubprocessHelper):
    """Like the helper model: own process, JSON lines, unload = end the process.

    The worker sees from the files in the folder whether it needs MLX or sherpa-onnx."""

    MSG_PREFIX = "dictation"

    def __init__(self, model_dir: Path, argv: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        super().__init__(
            model_dir,
            argv or [sys.executable, "-IB", "-m", "studio_server.dictation_worker", str(Path(model_dir))],
            env,
        )
        files = onnx_files(self.model_dir)
        self.onnx = files is not None
        self.model_name = ONNX_MODELS.get(self.model_dir.name, DIKTAT_NAME)
        # sherpa-onnx: the weights, half of them again while computing, and a reserve
        self.memory_bytes = (int(sum(f.stat().st_size for f in files) * 1.5 + 0.75 * 1024**3) if files
                             else DIKTAT_MEMORY_BYTES)

    def pids(self) -> list[int]:
        """For the network self-test: the process on Windows and Linux."""
        return [self.proc.pid] if self.onnx and self.proc is not None and self.proc.poll() is None else []

    def generate(self, messages: list[dict[str, str]], max_tokens: int) -> str:  # pragma: no cover
        raise HelperError(msg("dictation.no_answers"))

    def transcribe(self, pcm: bytes, language: str | None) -> dict[str, Any]:
        self.load()
        payload = {"cmd": "transcribe", "pcm": base64.b64encode(pcm).decode("ascii"), "language": language}
        answer = self._request(payload, ONNX_TRANSCRIBE_TIMEOUT if self.onnx else TRANSCRIBE_TIMEOUT)
        if "text" not in answer:
            raise HelperError(_with_detail("dictation.no_text", answer.get("error")))
        text = str(answer["text"])
        if isinstance(answer.get("parts"), list):
            text = windows_text(answer["parts"], pcm)
        elif isinstance(answer.get("segments"), list):
            text = "".join(without_ghosts(answer["segments"], pcm))
        return {"text": text, "seconds": answer.get("seconds")}
