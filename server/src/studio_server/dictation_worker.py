"""Process for dictation (Whisper via mlx-whisper): JSON lines on stdin/stdout.

Commands:
- `{"cmd": "load"}` → `{"ok": true}` or `{"ok": false, "error": "…"}`
- `{"cmd": "transcribe", "pcm": "<base64, 16 bit, 16 kHz, mono>", "language": "de"}`
  → `{"text": "…", "seconds": 0.5}` or `{"error": "…"}`
- `{"cmd": "quit"}` → the process ends

The audio comes as a sequence of numbers (no ffmpeg needed, lab 2026-12-16) and never
touches the disk. Offline: `studio_server` sets HF_HUB_OFFLINE and friends on import; the
model comes from the given local folder, the tokenizer from the package files. Error texts
are plain English; the server puts a translated headline in front of them.
"""

from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path
from typing import Any

import studio_server  # noqa: F401  - sets the offline variables before any HF import
from studio_server.helper_worker import LineReader

_PROTO = sys.stdout


def _send(data: dict) -> None:
    _PROTO.write(json.dumps(data, ensure_ascii=False) + "\n")
    _PROTO.flush()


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
    return {"text": str(result.get("text") or ""), "seconds": round(time.monotonic() - started, 2)}


def main(argv: list[str]) -> int:
    global _PROTO
    _PROTO = sys.stdout
    sys.stdout = sys.stderr
    if len(argv) != 1:
        _send({"ok": False, "error": "Aufruf: dictation_worker <modellordner>"})
        return 2
    model_dir = Path(argv[0])
    loaded = False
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
                _send(_transcribe(model_dir, req))
            except Exception as exc:  # noqa: BLE001
                _send({"error": f"Transcription failed: {exc}"})
            continue
        _send({"error": "Unknown command."})


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
