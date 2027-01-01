"""Process for dictation: JSON lines on stdin/stdout.

Whisper runs with mlx-whisper on the Mac and with sherpa-onnx on the processor on Windows and
Linux; the files in the model folder decide (`dictation.onnx_files`).

Commands:
- `{"cmd": "load"}` → `{"ok": true}` or `{"ok": false, "error": "…"}`
- `{"cmd": "transcribe", "pcm": "<base64, 16 bit, 16 kHz, mono>", "language": "de"}`
  → `{"text": "…", "seconds": 0.5}` or `{"error": "…"}`; sherpa-onnx adds `"parts"`, the windows
  it read, mlx-whisper `"segments"` (`dictation.without_ghosts`)
- `{"cmd": "quit"}` → the process ends

The audio comes as a sequence of numbers (no ffmpeg needed, lab 2026-12-16) and never
touches the disk. Offline: `studio_server` sets HF_HUB_OFFLINE and friends on import; the
model comes from the given local folder, the tokenizer from the package files. Error texts
are plain English; the server puts a translated headline in front of them.
"""

from __future__ import annotations

import base64
import json
import os
import sys
import time
from pathlib import Path
from typing import Any

import studio_server  # noqa: F401  - sets the offline variables before any HF import
from studio_server.dictation import SAMPLE_RATE, SILENCE_PEAK, onnx_files
from studio_server.helper_worker import LineReader

_PROTO = sys.stdout


def _send(data: dict) -> None:
    _PROTO.write(json.dumps(data, ensure_ascii=False) + "\n")
    _PROTO.flush()


def threads() -> int:
    """Half of the logical processors (about the real cores), at most 8: the browser stays quick."""
    return max(1, min(8, (os.cpu_count() or 2) // 2))


class OnnxWhisper:
    """Whisper with sherpa-onnx, in windows of at most 27 s (`audio_worker.pauses`)."""

    def __init__(self, files: tuple[Path, Path, Path]) -> None:
        import sherpa_onnx

        from studio_server.audio_worker import multilingual

        encoder, decoder, tokens = map(str, files)
        self.multilingual = multilingual(encoder)
        self.recognizer = sherpa_onnx.OfflineRecognizer.from_whisper(
            encoder=encoder, decoder=decoder, tokens=tokens, language="", task="transcribe",
            num_threads=threads(), provider="cpu")

    def _set_language(self, language: str) -> None:
        """Without loading the model again. Empty: Whisper finds the language itself."""
        config = self.recognizer.config
        if config.model_config.whisper.language != language:
            config.model_config.whisper.language = language
            self.recognizer.recognizer.set_config(config)

    def transcribe(self, req: dict[str, Any]) -> dict[str, Any]:
        import numpy as np

        from studio_server.audio_worker import hear, pauses

        raw = base64.b64decode(req.get("pcm") or "", validate=True)
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768
        started = time.monotonic()
        self._set_language(req.get("language") or "")
        parts = []
        for start, end in pauses(samples, SAMPLE_RATE):
            window = samples[start:end]
            if not len(window) or np.max(np.abs(window)) < SILENCE_PEAK / 32768:
                continue  # Whisper invents text for silence
            text = hear(self.recognizer, window, self.multilingual, SAMPLE_RATE)
            parts.append({"text": text, "start": start / SAMPLE_RATE, "end": end / SAMPLE_RATE})
        return {"text": " ".join(part["text"] for part in parts).strip(), "parts": parts,
                "seconds": round(time.monotonic() - started, 2)}


def _load(model_dir: Path) -> None:
    import mlx.core as mx
    from mlx_whisper.transcribe import ModelHolder

    ModelHolder.get_model(str(model_dir), mx.float16)


def _transcribe(model_dir: Path, req: dict[str, Any]) -> dict[str, Any]:
    import numpy as np
    from mlx_whisper import transcribe

    raw = base64.b64decode(str(req.get("pcm") or ""), validate=True)
    audio = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    language = req.get("language") or None
    started = time.monotonic()
    result = transcribe(
        audio,
        path_or_hf_repo=str(model_dir),
        language=language,
        fp16=True,
        verbose=None,
        # fewer fallback temperatures and no passing on of the previous text: keeps Whisper
        # from repeating or inventing sentences during pauses.
        temperature=(0.0, 0.2, 0.4),
        condition_on_previous_text=False,
    )
    measures = ("start", "end", "no_speech_prob", "avg_logprob", "compression_ratio")
    segments = [{"text": str(segment["text"]), **{name: float(segment[name]) for name in measures}}
                for segment in result["segments"]]
    return {"text": str(result.get("text") or ""), "segments": segments, "seconds": round(time.monotonic() - started, 2)}


def main(argv: list[str]) -> int:
    global _PROTO
    _PROTO = sys.stdout
    if hasattr(_PROTO, "reconfigure"):
        _PROTO.reconfigure(encoding="utf-8")  # Windows writes to a pipe in the old code page otherwise
    sys.stdout = sys.stderr
    if len(argv) != 1:
        _send({"ok": False, "error": "Aufruf: dictation_worker <modellordner>"})
        return 2
    model_dir = Path(argv[0])
    loaded = False
    onnx: OnnxWhisper | None = None
    reader = LineReader(sys.stdin.fileno())
    while True:
        req = reader.next(None)
        if req is None:
            if reader.eof:
                return 0
            continue
        cmd = req.get("cmd")
        if cmd == "quit":
            return 0
        if cmd == "load":
            if not loaded:
                if not model_dir.is_dir():
                    _send({"ok": False, "error": f"Model folder missing: {model_dir.name}", "code": "missing", "name": model_dir.name})
                    continue
                try:
                    files = onnx_files(model_dir)
                    if files:
                        onnx = OnnxWhisper(files)
                    else:
                        _load(model_dir)
                    loaded = True
                except Exception as exc:  # noqa: BLE001
                    _send({"ok": False, "error": f"{exc}"})
                    continue
            _send({"ok": True})
            continue
        if cmd == "transcribe":
            if not loaded:
                _send({"error": "Model not loaded."})
                continue
            try:
                _send(onnx.transcribe(req) if onnx else _transcribe(model_dir, req))
            except Exception as exc:  # noqa: BLE001
                _send({"error": f"Transcription failed: {exc}"})
            continue
        _send({"error": "Unknown command."})


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
