"""Prozess für das Diktat (Whisper über mlx-whisper): JSON-Zeilen auf stdin/stdout.

Befehle:
- `{"cmd": "load"}` → `{"ok": true}` oder `{"ok": false, "error": "…"}`
- `{"cmd": "transcribe", "pcm": "<base64, 16 bit, 16 kHz, mono>", "language": "de"}`
  → `{"text": "…", "seconds": 0.5}` oder `{"error": "…"}`
- `{"cmd": "quit"}` → Prozess endet

Das Audio kommt als Zahlenreihe (kein ffmpeg nötig, Labor 16.12.2026) und berührt die
Platte nie. Offline: `studio_server` setzt HF_HUB_OFFLINE & Co. beim Import; das Modell
kommt aus dem übergebenen lokalen Ordner, der Tokenizer aus den Paket-Dateien.
"""

from __future__ import annotations

import base64
import json
import sys
import time
from pathlib import Path
from typing import Any

import studio_server  # noqa: F401  - setzt die Offline-Variablen vor jedem HF-Import
from studio_server.helfer_worker import LineReader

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
        # Weniger Rückfall-Temperaturen und kein Weiterreichen des Vortexts: hält Whisper
        # bei Pausen davon ab, Sätze zu wiederholen oder zu erfinden.
        temperature=(0.0, 0.2, 0.4),
        condition_on_previous_text=False,
    )
    return {"text": str(result.get("text") or ""), "seconds": round(time.monotonic() - started, 2)}


def main(argv: list[str]) -> int:
    global _PROTO
    _PROTO = sys.stdout
    sys.stdout = sys.stderr
    if len(argv) != 1:
        _send({"ok": False, "error": "Aufruf: diktat_worker <modellordner>"})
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
                    _send({"ok": False, "error": f"Diktat-Modell fehlt: {model_dir.name}"})
                    continue
                try:
                    _load(model_dir)
                    loaded = True
                except Exception as exc:  # noqa: BLE001
                    _send({"ok": False, "error": f"Diktat-Modell ließ sich nicht laden: {exc}"})
                    continue
            _send({"ok": True})
            continue
        if cmd == "transcribe":
            if not loaded:
                _send({"error": "Diktat-Modell nicht geladen."})
                continue
            try:
                _send(_transcribe(model_dir, req))
            except Exception as exc:  # noqa: BLE001
                _send({"error": f"Fehler beim Abschreiben: {exc}"})
            continue
        _send({"error": "Unbekannter Befehl."})


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
