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

# In silence Whisper likes to "hear" closing credits from its training data. If only such a
# sentence comes out, it is not a dictation.
_HALLUCINATIONS = (
    "untertitel im auftrag des zdf",
    "untertitel der amara.org-community",
    "untertitelung des zdf",
    "untertitel von stephanie geiges",
    "vielen dank fürs zuschauen",
    "vielen dank für's zuschauen",
    "danke fürs zuschauen",
    "thanks for watching",
    "thank you for watching",
    "copyright wdr",
    "swr 2020",
)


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


def clean_transcript(text: str) -> str:
    """Smooth whitespace; discard pure closing-credit hallucinations."""
    t = re.sub(r"\s+", " ", text or "").strip()
    folded = t.lower().strip(" .!…")
    if not folded:
        return ""
    if any(folded == h or (folded.startswith(h) and len(folded) < len(h) + 25) for h in _HALLUCINATIONS):
        return ""
    return t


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
            # sherpa-onnx reads window by window: an invented closing line can stand in any of them
            text = " ".join(filter(None, (clean_transcript(str(part)) for part in answer["parts"])))
        return {"text": text, "seconds": answer.get("seconds")}
