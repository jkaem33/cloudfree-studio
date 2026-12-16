"""Prozess für das Embedding-Modell (Qwen3-Embedding-0.6B, 8 bit): Texte zu Vektoren.

Befehle (JSON-Zeilen wie beim Helfer):
- `{"cmd": "load"}` → `{"ok": true}` oder `{"ok": false, "error": "…"}`
- `{"cmd": "embed", "texts": [...], "query": bool}` → `{"vectors": "<base64 float16>", "n": n, "dims": d}`
- `{"cmd": "quit"}` → Prozess endet

Labor 16.12.2026: Anfragen bekommen das Präfix `QUERY_PREFIX`, Dokumente keins;
`generate(...).text_embeds` ist schon normiert (Skalarprodukt = Kosinus). Stapel zu 16,
höchstens 512 Token je Text (Footprint ~2,4 GB). Offline: geladen wird nur aus dem
übergebenen Ordner (das Paket setzt HF_HUB_OFFLINE beim Import).
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path
from typing import Any

import studio_server  # noqa: F401  - setzt die Offline-Variablen vor jedem HF-Import

from .helfer_worker import LineReader

QUERY_PREFIX = "Instruct: Given a German question, retrieve the passage that answers it\nQuery: "
BATCH = 16
MAX_LENGTH = 512
MAX_TEXTS = 64
MAX_CHARS = 4000

_PROTO = sys.stdout


def _send(data: dict) -> None:
    import json

    _PROTO.write(json.dumps(data, ensure_ascii=False) + "\n")
    _PROTO.flush()


def _embed(model: Any, tokenizer: Any, texts: list[str], query: bool) -> dict[str, Any]:
    import mlx.core as mx
    import numpy as np
    from mlx_embeddings import generate

    items = [str(t)[:MAX_CHARS] for t in texts][:MAX_TEXTS]
    if query:
        items = [QUERY_PREFIX + t for t in items]
    parts = []
    for i in range(0, len(items), BATCH):
        out = generate(model, tokenizer, texts=items[i : i + BATCH], max_length=MAX_LENGTH)
        vecs = np.array(out.text_embeds.astype(mx.float32), dtype=np.float32)
        norms = np.linalg.norm(vecs, axis=1, keepdims=True)
        parts.append(vecs / np.maximum(norms, 1e-6))
        mx.clear_cache()
    arr = np.concatenate(parts, axis=0).astype(np.float16) if parts else np.zeros((0, 0), np.float16)
    return {"vectors": base64.b64encode(arr.tobytes()).decode("ascii"), "n": int(arr.shape[0]), "dims": int(arr.shape[1] if arr.ndim == 2 else 0)}


def main(argv: list[str]) -> int:
    global _PROTO
    _PROTO = sys.stdout
    sys.stdout = sys.stderr
    if len(argv) != 1:
        _send({"ok": False, "error": "Aufruf: einbettung_worker <modellordner>"})
        return 2
    model_dir = Path(argv[0])
    model = tokenizer = None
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
        if cmd == "stop":
            continue
        if cmd == "load":
            if model is None:
                if not model_dir.is_dir():
                    _send({"ok": False, "error": f"Embedding-Modell fehlt: {model_dir.name}"})
                    continue
                try:
                    from mlx_embeddings import load

                    model, tokenizer = load(str(model_dir))
                except Exception as exc:  # noqa: BLE001
                    _send({"ok": False, "error": f"Embedding-Modell ließ sich nicht laden: {exc}"})
                    continue
            _send({"ok": True})
            continue
        if cmd == "embed":
            if model is None:
                _send({"error": "Embedding-Modell nicht geladen."})
                continue
            texts = req.get("texts")
            if not isinstance(texts, list) or not texts:
                _send({"error": "Keine Texte."})
                continue
            try:
                _send(_embed(model, tokenizer, texts, bool(req.get("query"))))
            except Exception as exc:  # noqa: BLE001
                _send({"error": f"Fehler im Embedding-Modell: {exc}"})
            continue
        _send({"error": "Unbekannter Befehl."})


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
