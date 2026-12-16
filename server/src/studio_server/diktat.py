"""Diktieren mit lokalem Whisper (large-v3-turbo, 4 bit, ~1,6 GB), nur auf diesem Mac.

Ablauf: Der Browser nimmt auf dem Mac auf (localhost ist ein sicherer Kontext), dekodiert
die Aufnahme selbst, rechnet sie auf 16 kHz mono um und schickt ein WAV (16 bit PCM) an
`POST /api/diktat`. Studio prüft das WAV, erkennt Stille, und lässt den Text in einem
eigenen Prozess (`diktat_worker`) schreiben. Die Aufnahme wird nie gespeichert: Sie liegt
nur im Arbeitsspeicher und geht über die Pipe an den Prozess.

Speicherregel: wie das Helfer-Modell „klein darf parallel“ (keine Werkbank, eigener Prozess,
frische Speichermessung vor dem Laden). Ein Diktat dauert Sekundenbruchteile bis wenige
Sekunden (Labor: 0,5 s für 26 s Sprache). Nach `DIKTAT_IDLE_SECONDS` endet der Prozess.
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

from .helfer import LOAD_TIMEOUT, HelperError, SubprocessHelper

DIKTAT_MODEL_FOLDER = "whisper-large-v3-turbo-q4"
DIKTAT_NAME = "Whisper large-v3-turbo"
# Labor: Footprint 1,6 GB; plus Reserve
DIKTAT_MEMORY_BYTES = int(2.5 * 1024**3)
DIKTAT_IDLE_SECONDS = 120.0
SAMPLE_RATE = 16_000
MAX_SECONDS = 120
MIN_SECONDS = 0.3
# WAV-Kopf + 2 min × 16 kHz × 16 bit, etwas Luft
MAX_UPLOAD_BYTES = 44 + MAX_SECONDS * SAMPLE_RATE * 2 + 4096
TRANSCRIBE_TIMEOUT = 120.0
# Unter diesem Spitzenpegel (≈ −40 dBFS) ist es Stille: nichts schicken, nichts erfinden lassen
SILENCE_PEAK = 330
SPRACHEN = ("de", "en")

# Whisper „hört“ in Stille gern Abspanntexte aus seinen Trainingsdaten. Kommt nur so ein
# Satz heraus, ist das kein Diktat.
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


def read_wav(data: bytes) -> tuple[bytes, float]:
    """WAV (16 bit, 16 kHz, mono) -> (PCM-Bytes, Sekunden). DiktatError 413/415/422 sonst."""
    if len(data) > MAX_UPLOAD_BYTES:
        raise DiktatError(413, f"Die Aufnahme ist zu lang (höchstens {MAX_SECONDS // 60} Minuten).")
    if not data:
        raise DiktatError(422, "Die Aufnahme ist leer.")
    try:
        with wave.open(io.BytesIO(data), "rb") as w:
            channels, width, rate, frames = w.getnchannels(), w.getsampwidth(), w.getframerate(), w.getnframes()
            if channels != 1 or width != 2 or rate != SAMPLE_RATE:
                raise DiktatError(
                    415, "Cloudfree Studio erwartet ein WAV mit 16 kHz, mono, 16 bit. Lade die Seite neu und versuch es noch einmal."
                )
            pcm = w.readframes(frames)
    except DiktatError:
        raise
    except (wave.Error, EOFError, OSError, ValueError) as exc:
        raise DiktatError(415, "Die Aufnahme ist kein lesbares WAV.") from exc
    seconds = len(pcm) / (SAMPLE_RATE * 2)
    if seconds > MAX_SECONDS + 1:
        raise DiktatError(413, f"Die Aufnahme ist zu lang (höchstens {MAX_SECONDS // 60} Minuten).")
    if seconds < MIN_SECONDS:
        raise DiktatError(422, "Die Aufnahme ist zu kurz. Halte den Knopf etwas länger gedrückt.")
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
    """Leerzeichen glätten; reine Abspann-Halluzinationen verwerfen."""
    t = re.sub(r"\s+", " ", text or "").strip()
    folded = t.lower().strip(" .!…")
    if not folded:
        return ""
    if any(folded == h or (folded.startswith(h) and len(folded) < len(h) + 25) for h in _HALLUCINATIONS):
        return ""
    return t


class SubprocessWhisper(SubprocessHelper):
    """Wie das Helfer-Modell: eigener Prozess, JSON-Zeilen, Entladen = Prozess beenden."""

    MSG_NOT_RUNNING = "Das Diktat-Modell läuft nicht."
    MSG_ENDED = "Das Diktat-Modell hat sich beendet."
    MSG_TIMEOUT = "Das Diktat-Modell hat nicht rechtzeitig geantwortet."

    def __init__(self, model_dir: Path, argv: list[str] | None = None, env: dict[str, str] | None = None) -> None:
        super().__init__(
            model_dir,
            argv or [sys.executable, "-m", "studio_server.diktat_worker", str(Path(model_dir))],
            env,
        )

    def load(self) -> None:
        if self.loaded:
            return
        if not self.model_dir.is_dir():
            raise HelperError(f"Diktat-Modell fehlt: {self.model_dir.name}")
        self._start()
        answer = self._request({"cmd": "load"}, LOAD_TIMEOUT)
        if not answer.get("ok"):
            self._kill()
            raise HelperError(str(answer.get("error") or "Diktat-Modell ließ sich nicht laden."))
        self._ready = True

    def generate(self, messages: list[dict[str, str]], max_tokens: int) -> str:  # pragma: no cover
        raise HelperError("Das Diktat-Modell schreibt keine Antworten.")

    def transcribe(self, pcm: bytes, language: str | None) -> dict[str, Any]:
        self.load()
        payload = {"cmd": "transcribe", "pcm": base64.b64encode(pcm).decode("ascii"), "language": language}
        answer = self._request(payload, TRANSCRIBE_TIMEOUT)
        if "text" not in answer:
            raise HelperError(str(answer.get("error") or "Das Diktat-Modell hat keinen Text geliefert."))
        return {"text": str(answer["text"]), "seconds": answer.get("seconds")}
